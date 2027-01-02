"""Models for integration data."""

import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils import timezone


class LastFMHistoryImportStatus(models.TextChoices):
    """History import states for Last.fm backfills."""

    IDLE = "idle", "Idle"
    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    FAILED = "failed", "Failed"
    COMPLETED = "completed", "Completed"


class PlexAccount(models.Model):
    """Store Plex authentication and cached library data for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="plex_account",
    )
    plex_token = models.CharField(max_length=255)
    plex_username = models.CharField(max_length=255)
    plex_account_id = models.CharField(max_length=255, blank=True, null=True)
    server_name = models.CharField(max_length=255, blank=True, null=True)
    machine_identifier = models.CharField(max_length=255, blank=True, null=True)
    sections = models.JSONField(default=list, blank=True)
    sections_refreshed_at = models.DateTimeField(blank=True, null=True)
    section_settings = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Per-library import settings keyed by '<machine_identifier>::"
            "<section_id>', e.g. {'abc::3': {'content_kind': 'audiobook'}}"
        ),
    )
    watchlist_sync_enabled = models.BooleanField(
        default=False,
        help_text="Whether recurring Plex watchlist sync is enabled",
    )
    watchlist_last_synced_at = models.DateTimeField(blank=True, null=True)
    watchlist_last_error = models.TextField(
        blank=True,
        default="",
        help_text="Last Plex watchlist sync error",
    )
    watchlist_last_error_at = models.DateTimeField(blank=True, null=True)
    mark_watched_sync_enabled = models.BooleanField(
        default=False,
        help_text=(
            "Whether recurring Plex history polling for manually marked "
            "watched items is enabled"
        ),
    )
    mark_watched_checkpoint = models.DateTimeField(
        blank=True,
        null=True,
        help_text="Newest Plex history viewedAt already polled",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Plex account"
        verbose_name_plural = "Plex accounts"

    def __str__(self):
        """Readable representation."""
        return f"PlexAccount({self.plex_username})"

    @property
    def is_connected(self):
        """Return True when we have a token stored."""
        return bool(self.plex_token)

    @staticmethod
    def library_key(machine_identifier, section_id):
        """Return the '<machine>::<section>' key used to address a library.

        Matches the value the import form posts as `library` and the key the
        Plex webhook builds from Server.uuid + Metadata.librarySectionID.
        """
        if not machine_identifier or section_id in (None, ""):
            return None
        return f"{machine_identifier}::{section_id}"

    def store_sections(self, sections):
        """Persist freshly listed sections and follow any address change."""
        previous = self.sections
        self.sections = sections
        self.sections_refreshed_at = timezone.now()
        self.save(update_fields=["sections", "sections_refreshed_at"])
        self.follow_server_addresses(previous)

    def follow_server_addresses(self, previous):
        """Point cached collection copies at each server's current address."""
        from app.models import CollectionEntry

        current = {
            section.get("machine_identifier"): section.get("uri")
            for section in self.sections or []
            if isinstance(section, dict)
        }
        moves = {
            section.get("uri"): current.get(section.get("machine_identifier"))
            for section in previous or []
            if isinstance(section, dict) and section.get("uri")
        }
        for old, new in moves.items():
            if new and new != old:
                CollectionEntry.objects.filter(
                    user_id=self.user_id,
                    plex_uri=old,
                ).update(plex_uri=new)

    def content_kind(self, machine_identifier, section_id):
        """Return how a library should be imported: auto, music or audiobook."""
        from integrations.imports.plex_audiobooks import (
            CONTENT_KIND_AUTO,
            CONTENT_KINDS,
        )

        key = self.library_key(machine_identifier, section_id)
        settings_map = self.section_settings or {}
        kind = (settings_map.get(key) or {}).get("content_kind")
        return kind if kind in CONTENT_KINDS else CONTENT_KIND_AUTO

    def set_content_kind(self, machine_identifier, section_id, kind):
        """Persist how a library should be imported. Returns True when changed."""
        from integrations.imports.plex_audiobooks import CONTENT_KINDS

        key = self.library_key(machine_identifier, section_id)
        if not key or kind not in CONTENT_KINDS:
            return False
        settings_map = dict(self.section_settings or {})
        entry = dict(settings_map.get(key) or {})
        if entry.get("content_kind") == kind:
            return False
        entry["content_kind"] = kind
        settings_map[key] = entry
        self.section_settings = settings_map
        return True


class PlexWebhookShare(models.Model):
    """Share one user's Plex webhook with another Floppy user."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="plex_webhook_shares",
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="received_plex_webhook_shares",
    )
    plex_username = models.CharField(max_length=255)
    allowed_libraries = models.JSONField(
        null=True,
        blank=True,
        default=None,
        help_text="Plex library keys accepted for this share; null means all libraries.",
    )
    recipient_enabled = models.BooleanField(
        default=False,
        help_text="Whether the recipient has opted into this shared webhook.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Plex webhook share"
        verbose_name_plural = "Plex webhook shares"
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "recipient"],
                name="integrations_plexwebhookshare_unique_owner_recipient",
            ),
        ]
        indexes = [
            models.Index(
                fields=["owner", "recipient_enabled"],
                name="plexshare_owner_enabled_idx",
            ),
        ]

    def __str__(self):
        """Return a readable representation."""
        return f"PlexWebhookShare({self.owner.username} -> {self.recipient.username})"

    @property
    def all_libraries(self):
        """Return whether this share accepts every Plex library."""
        return self.allowed_libraries is None


class PlexWatchlistSyncItem(models.Model):
    """Persist the last-known Plex watchlist state for a user/item pair."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="plex_watchlist_sync_items",
    )
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="plex_watchlist_sync_items",
    )
    source_username = models.CharField(max_length=255, blank=True, default="")
    source_account_id = models.CharField(max_length=255, blank=True, default="")
    source_server_id = models.CharField(max_length=255, blank=True, default="")
    plex_rating_key = models.CharField(max_length=50, blank=True, default="")
    plex_guid = models.CharField(max_length=255, blank=True, default="")
    tmdb_id = models.CharField(max_length=32, blank=True, default="")
    tvdb_id = models.CharField(max_length=32, blank=True, default="")
    imdb_id = models.CharField(max_length=32, blank=True, default="")
    created_by_sync = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    removed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        """Model options."""

        verbose_name = "Plex watchlist sync item"
        verbose_name_plural = "Plex watchlist sync items"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "item", "source_username", "source_server_id"],
                name="integrations_plexwatchlistsyncitem_unique_user_item_server",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "is_active"]),
            models.Index(fields=["user", "source_username"]),
            models.Index(fields=["user", "source_server_id"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"PlexWatchlistSyncItem({self.user.username}, {self.item_id})"


class PlexWatchedPush(models.Model):
    """One watched mark Floppy sent to Plex.

    The audit trail of what Floppy changed, and the echo filter: the mark lands
    in Plex history, and the history importer skips it rather than recording
    a second play.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="plex_watched_pushes",
    )
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="plex_watched_pushes",
    )
    machine_identifier = models.CharField(max_length=255)
    rating_key = models.CharField(max_length=50)
    plex_user_uuid = models.CharField(max_length=64, blank=True, default="")
    plex_user_title = models.CharField(max_length=255, blank=True, default="")
    pushed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        """Model options."""

        verbose_name = "Plex watched push"
        verbose_name_plural = "Plex watched pushes"
        indexes = [
            models.Index(fields=["user", "machine_identifier", "rating_key"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"PlexWatchedPush({self.user_id}, {self.rating_key})"


class PocketCastsAccount(models.Model):
    """Store Pocket Casts authentication tokens for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="pocketcasts_account",
    )
    access_token = models.TextField(
        blank=True,
        null=True,
        help_text="Encrypted JWT access token (cached from login)",
    )
    refresh_token = models.TextField(
        blank=True,
        null=True,
        help_text="Encrypted refresh token (cached from login)",
    )
    email = models.TextField(
        blank=True,
        null=True,
        help_text="Encrypted email address for login",
    )
    password = models.TextField(
        blank=True,
        null=True,
        help_text="Encrypted password for login",
    )
    token_expires_at = models.DateTimeField(null=True, blank=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(
        default=False,
        help_text="True if connection is broken (refresh failed) but credentials are preserved",
    )
    history_server_modified = models.BigIntegerField(
        default=0,
        help_text="Listening-history marker last received from Pocket Casts",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Pocket Casts account"
        verbose_name_plural = "Pocket Casts accounts"

    def __str__(self):
        """Readable representation."""
        return f"PocketCastsAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when we have a valid connection.

        A connection is valid if:
        - We have email AND password (can always re-login), OR
        - We have an access token (and it's not expired, or we have refresh token to renew it)
        - Connection is not marked as broken
        """
        # If we have credentials (email and password), we can always reconnect
        has_credentials = bool(self.email and self.password)

        # If connection is marked as broken and we don't have credentials, not connected
        if self.connection_broken and not has_credentials:
            return False

        # If we have credentials, we're connected (can always re-login)
        if has_credentials:
            return True

        # Legacy: check for access token
        if not self.access_token:
            return False

        # If connection is marked as broken, not connected
        if self.connection_broken:
            return False

        # If token is not expired, we're connected
        if not self.is_token_expired:
            return True

        # An expired token is still usable while a refresh token exists.
        return bool(self.refresh_token)

    @property
    def is_token_expired(self):
        """Return True if the token is expired."""
        if not self.token_expires_at:
            return False
        return timezone.now() >= self.token_expires_at


class GPodderAccount(models.Model):
    """Store GPodder connection settings and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="gpodder_account",
    )
    server_url = models.TextField(
        help_text="Encrypted GPodder-compatible server URL",
    )
    username = models.TextField(
        help_text="Encrypted username for HTTP Basic authentication",
    )
    password = models.TextField(
        help_text="Encrypted password or app password for HTTP Basic authentication",
    )
    device_id = models.CharField(
        max_length=255,
        help_text="Floppy-managed GPodder device identifier",
    )
    device_filter = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Optional upstream device filter for imported actions",
    )
    episode_actions_since = models.BigIntegerField(
        null=True,
        blank=True,
        help_text="Last successfully imported GPodder episode actions cursor",
    )
    subscription_since = models.BigIntegerField(
        null=True,
        blank=True,
        help_text="Reserved for future incremental subscription sync",
    )
    last_full_resync_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Last time a full (non-incremental) GPodder history resync ran",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "GPodder account"
        verbose_name_plural = "GPodder accounts"

    def __str__(self):
        """Readable representation."""
        return f"GPodderAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return (
            bool(self.server_url and self.username and self.password)
            and not self.connection_broken
        )


class AudiobookshelfAccount(models.Model):
    """Store Audiobookshelf connection settings and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="audiobookshelf_account",
    )
    base_url = models.URLField(help_text="Audiobookshelf server URL")
    api_token = models.TextField(help_text="Encrypted Audiobookshelf API token")
    sync_finished = models.BooleanField(
        default=True,
        help_text="Import finished items as completed entries",
    )
    create_missing = models.BooleanField(
        default=True,
        help_text="Create Floppy items when ABS items cannot be matched",
    )
    last_sync_ms = models.BigIntegerField(
        null=True,
        blank=True,
        help_text="Last imported Audiobookshelf progress timestamp (milliseconds)",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    abs_user_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Audiobookshelf user id, used to scope a sync binding.",
    )
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Audiobookshelf account"
        verbose_name_plural = "Audiobookshelf accounts"

    def __str__(self):
        """Readable representation."""
        return f"AudiobookshelfAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.base_url and self.api_token) and not self.connection_broken


class ReadingServerAccount(models.Model):
    """Connection settings and sync state shared by the self-hosted servers."""

    SYNC_INTERVAL_CHOICES = (5, 15, 30, 60)

    base_url = models.URLField(help_text="Server URL")
    api_key = models.TextField(help_text="Encrypted API key")
    create_missing = models.BooleanField(
        default=True,
        help_text="Create Floppy items when server items cannot be matched",
    )
    sync_interval_minutes = models.PositiveSmallIntegerField(
        default=15,
        help_text="How often reading progress is synced",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        abstract = True

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.base_url and self.api_key) and not self.connection_broken


class KomgaAccount(ReadingServerAccount):
    """Store Komga connection settings and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="komga_account",
    )
    libraries = models.JSONField(
        default=list,
        blank=True,
        help_text="The server's libraries and what each one holds",
    )

    class Meta:
        """Model options."""

        verbose_name = "Komga account"
        verbose_name_plural = "Komga accounts"

    def __str__(self):
        """Readable representation."""
        return f"KomgaAccount({self.user.username})"


class KomgaBookLink(models.Model):
    """Remember which Floppy item a Komga book was matched to for a user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="komga_book_links",
    )
    # A Komga book id, or "series:<id>" for a manga or comic series.
    komga_book_id = models.CharField(max_length=64)
    cover_checked_at = models.DateTimeField(null=True, blank=True)
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="komga_book_links",
    )
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options."""

        verbose_name = "Komga book link"
        verbose_name_plural = "Komga book links"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "komga_book_id"],
                name="integrations_komgabooklink_unique_user_book",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"KomgaBookLink({self.user.username}, {self.komga_book_id})"


class BookOrbitAccount(ReadingServerAccount):
    """Store BookOrbit connection settings and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="bookorbit_account",
    )

    class Meta:
        """Model options."""

        verbose_name = "BookOrbit account"
        verbose_name_plural = "BookOrbit accounts"

    def __str__(self):
        """Readable representation."""
        return f"BookOrbitAccount({self.user.username})"


class TubeHausAccount(models.Model):
    """One user's connection to a self-hosted TubeHaus server."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tubehaus_account",
    )
    base_url = models.URLField(help_text="Server URL")
    username = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Empty for a server without sign-in",
    )
    password = models.TextField(blank=True, default="", help_text="Encrypted password")
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    failure_count = models.PositiveIntegerField(default=0)
    last_failed_at = models.DateTimeField(null=True, blank=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    # {video id: [resume position, unix time]} as of the last reading.
    # A third element, True, identifies a rejected mark or implausible end.
    seen = models.JSONField(default=dict, blank=True)
    # For a server that records sittings: {"since": unix time, "counted":
    # {"<video id>:<start>": [seconds, end]}}. Null for one that doesn't.
    sittings = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "TubeHaus account"
        verbose_name_plural = "TubeHaus accounts"

    def __str__(self):
        """Readable representation."""
        return f"TubeHausAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.base_url) and not self.connection_broken


class BookOrbitBookLink(models.Model):
    """Remember a BookOrbit book's Floppy item and what was last imported."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="bookorbit_book_links",
    )
    bookorbit_book_id = models.CharField(
        max_length=255,
        help_text="Server URL and the book's id on that server",
    )
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="bookorbit_book_links",
    )
    remote_state = models.TextField(blank=True, default="")
    details_state = models.TextField(
        blank=True,
        default="",
        help_text="Which cover and series were last taken from BookOrbit",
    )
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options."""

        verbose_name = "BookOrbit book link"
        verbose_name_plural = "BookOrbit book links"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "bookorbit_book_id"],
                name="integrations_bookorbitbooklink_unique_user_book",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"BookOrbitBookLink({self.user.username}, {self.bookorbit_book_id})"


class VestigoAccount(ReadingServerAccount):
    """Store Vestigo connection settings and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="vestigo_account",
    )

    class Meta:
        """Model options."""

        verbose_name = "Vestigo account"
        verbose_name_plural = "Vestigo accounts"

    def __str__(self):
        """Readable representation."""
        return f"VestigoAccount({self.user.username})"


class VestigoGameLink(models.Model):
    """Remember a Vestigo game's Floppy item and what was last imported."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="vestigo_game_links",
    )
    vestigo_game_id = models.CharField(
        max_length=255,
        help_text="Server URL and the game's id on that server",
    )
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="vestigo_game_links",
    )
    remote_state = models.TextField(blank=True, default="")
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options."""

        verbose_name = "Vestigo game link"
        verbose_name_plural = "Vestigo game links"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "vestigo_game_id"],
                name="integrations_vestigogamelink_unique_user_game",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"VestigoGameLink({self.user.username}, {self.vestigo_game_id})"


class RommAccount(ReadingServerAccount):
    """Store RomM connection settings and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="romm_account",
    )

    class Meta:
        """Model options."""

        verbose_name = "RomM account"
        verbose_name_plural = "RomM accounts"

    def __str__(self):
        """Readable representation."""
        return f"RommAccount({self.user.username})"


class RommGameLink(models.Model):
    """Remember which Floppy item a RomM game was matched to for a user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="romm_game_links",
    )
    romm_rom_key = models.CharField(
        max_length=255,
        help_text="Server address and RomM game id",
    )
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="romm_game_links",
    )
    imported = models.BooleanField(
        default=False,
        help_text="Set once a sync has saved this game, not only matched it",
    )

    class Meta:
        """Model options."""

        verbose_name = "RomM game link"
        verbose_name_plural = "RomM game links"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "romm_rom_key"],
                name="integrations_rommgamelink_unique_user_game",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"RommGameLink({self.user.username}, {self.romm_rom_key})"


class RommPlaySession(models.Model):
    """A RomM play session already imported, so it is logged only once.

    Keyed by RomM game id and start time, not by server address, so it
    survives reconnecting the same RomM library elsewhere.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="romm_play_sessions",
    )
    rom_id = models.PositiveBigIntegerField()
    started_at = models.DateTimeField()

    class Meta:
        """Model options."""

        constraints = [
            models.UniqueConstraint(
                fields=["user", "rom_id", "started_at"],
                name="integrations_rommplaysession_unique_user_start",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"RommPlaySession({self.user.username}, {self.started_at})"


class KavitaAccount(ReadingServerAccount):
    """Store Kavita connection settings and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="kavita_account",
    )

    class Meta:
        """Model options."""

        verbose_name = "Kavita account"
        verbose_name_plural = "Kavita accounts"

    def __str__(self):
        """Readable representation."""
        return f"KavitaAccount({self.user.username})"


class KavitaLink(models.Model):
    """Remember which Floppy item a Kavita series or chapter was matched to."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="kavita_links",
    )
    # "series:<id>" for manga and books, "chapter:<id>" for comic issues.
    kavita_key = models.CharField(max_length=64)
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="kavita_links",
    )
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options."""

        verbose_name = "Kavita link"
        verbose_name_plural = "Kavita links"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "kavita_key"],
                name="integrations_kavitalink_unique_user_key",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"KavitaLink({self.user.username}, {self.kavita_key})"


class LastFMAccount(models.Model):
    """Store Last.fm username and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="lastfm_account",
    )
    lastfm_username = models.CharField(max_length=255)
    last_fetch_timestamp_uts = models.IntegerField(
        null=True,
        blank=True,
        help_text="Unix timestamp (seconds) of last successful poll",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(
        default=False,
        help_text="True if connection is broken (invalid username or persistent errors)",
    )
    failure_count = models.IntegerField(
        default=0,
        help_text="Number of consecutive failures",
    )
    last_error_code = models.CharField(
        max_length=10,
        blank=True,
        help_text="Last.fm API error code (e.g., '29' for rate limit)",
    )
    last_error_message = models.TextField(
        blank=True,
        help_text="Human-readable error message",
    )
    last_failed_at = models.DateTimeField(null=True, blank=True)
    history_import_status = models.CharField(
        max_length=20,
        choices=LastFMHistoryImportStatus.choices,
        default=LastFMHistoryImportStatus.IDLE,
        help_text="Current Last.fm history import state",
    )
    history_import_cutoff_uts = models.IntegerField(
        null=True,
        blank=True,
        help_text="Upper timestamp bound for the current history import",
    )
    history_import_next_page = models.PositiveIntegerField(
        default=1,
        help_text="Next Last.fm history page to import",
    )
    history_import_total_pages = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Total page count reported by Last.fm for the current history import",
    )
    history_import_started_at = models.DateTimeField(null=True, blank=True)
    history_import_completed_at = models.DateTimeField(null=True, blank=True)
    history_import_last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Last.fm account"
        verbose_name_plural = "Last.fm accounts"

    def __str__(self):
        """Readable representation."""
        return f"LastFMAccount({self.lastfm_username})"

    @property
    def is_connected(self):
        """Return True when we have a valid connection."""
        return bool(self.lastfm_username) and not self.connection_broken

    @property
    def history_import_is_active(self):
        """Return True when a history backfill is queued or running."""
        return self.history_import_status in {
            LastFMHistoryImportStatus.QUEUED,
            LastFMHistoryImportStatus.RUNNING,
        }

    @property
    def history_import_can_start(self):
        """Return True when the user can start or rerun a history backfill."""
        return self.history_import_status in {
            LastFMHistoryImportStatus.IDLE,
            LastFMHistoryImportStatus.FAILED,
            LastFMHistoryImportStatus.COMPLETED,
        }

    def reset_history_import(self, cutoff_uts: int):
        """Prepare state for a fresh history backfill."""
        self.history_import_status = LastFMHistoryImportStatus.QUEUED
        self.history_import_cutoff_uts = cutoff_uts
        self.history_import_next_page = 1
        self.history_import_total_pages = None
        self.history_import_started_at = None
        self.history_import_completed_at = None
        self.history_import_last_error_message = ""


class MALFullSyncStatus(models.TextChoices):
    """Lifecycle of a manual full sync to MyAnimeList."""

    IDLE = "idle", "Not started"
    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    COMPLETED = "completed", "Completed"
    FAILED = "failed", "Failed"


# Progress (full_sync_processed/results) is saved after every entry, so
# updated_at is a live heartbeat while a sync genuinely runs. A queued/running
# row this quiet means the worker died mid-sync (e.g. the container
# restarted), not that the sync is merely slow.
STALE_FULL_SYNC_AGE = timedelta(minutes=15)


class MALAccount(models.Model):
    """Store a user's MyAnimeList OAuth connection for private imports and sync.

    Outgoing status/progress/score sync is separately opt-in through
    ``sync_enabled``. A full sync can also adopt higher MAL progress and
    missing ratings locally, when enabled (pull_higher_progress_enabled,
    pull_ratings_enabled).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mal_account",
    )
    mal_username = models.CharField(max_length=255, blank=True, default="")
    access_token = models.TextField()
    refresh_token = models.TextField()
    token_expires_at = models.DateTimeField()
    sync_enabled = models.BooleanField(default=True)
    connection_broken = models.BooleanField(
        default=False,
        help_text="True once MyAnimeList rejects the refresh token, until reconnected",
    )
    last_error_message = models.TextField(blank=True, default="")
    last_failed_at = models.DateTimeField(null=True, blank=True)
    per_item_sync_enabled = models.BooleanField(
        default=True,
        help_text="Push status/progress/score to MyAnimeList as each entry is edited",
    )
    sync_filter_completed = models.BooleanField(
        default=True,
        help_text="Include Completed entries in a full sync to MyAnimeList",
    )
    sync_filter_in_progress = models.BooleanField(
        default=True,
        help_text="Include In Progress entries in a full sync to MyAnimeList",
    )
    sync_filter_dropped = models.BooleanField(
        default=True,
        help_text="Include Dropped entries in a full sync to MyAnimeList",
    )
    sync_filter_planning = models.BooleanField(
        default=False,
        help_text="Include Planning entries in a full sync to MyAnimeList",
    )
    sync_filter_paused = models.BooleanField(
        default=False,
        help_text="Include Paused entries in a full sync to MyAnimeList",
    )
    sync_filter_rated_only = models.BooleanField(
        default=False,
        help_text="Only include entries that have a score set in a full sync to MyAnimeList",
    )
    sync_ratings_enabled = models.BooleanField(
        default=True,
        help_text="Include the score/rating when pushing status to MyAnimeList",
    )
    pull_higher_progress_enabled = models.BooleanField(
        default=True,
        help_text="Adopt MyAnimeList's progress locally when it's ahead of Floppy's own record",
    )
    pull_ratings_enabled = models.BooleanField(
        default=True,
        help_text="Adopt a MyAnimeList rating locally when Floppy doesn't have one recorded",
    )
    full_sync_status = models.CharField(
        max_length=16,
        choices=MALFullSyncStatus,
        default=MALFullSyncStatus.IDLE,
    )
    full_sync_total = models.PositiveIntegerField(default=0)
    full_sync_processed = models.PositiveIntegerField(default=0)
    full_sync_succeeded = models.PositiveIntegerField(default=0)
    full_sync_failed = models.PositiveIntegerField(default=0)
    full_sync_results = models.JSONField(default=list, blank=True)
    full_sync_started_at = models.DateTimeField(null=True, blank=True)
    full_sync_completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Meta options for MALAccount."""

        verbose_name = "MyAnimeList account"

    def __str__(self):
        """Return a readable representation of the connection."""
        return f"{self.user}'s MyAnimeList connection"

    @property
    def is_connected(self):
        """Return True when we have a token stored and the connection isn't broken."""
        return bool(self.access_token) and not self.connection_broken

    @property
    def full_sync_is_active(self):
        """Return True while a manual full sync is queued or running."""
        return self.full_sync_status in {
            MALFullSyncStatus.QUEUED,
            MALFullSyncStatus.RUNNING,
        }

    @property
    def full_sync_is_stale(self):
        """True once an active sync's heartbeat has gone quiet too long to be alive."""
        if not self.full_sync_is_active:
            return False
        return self.updated_at < timezone.now() - STALE_FULL_SYNC_AGE


class KoitoAccount(models.Model):
    """Store Koito connection settings and sync state for a user.

    Receive-only: Floppy polls Koito for listens and never submits back to it.
    Reuses LastFMHistoryImportStatus for the backfill state machine since the
    states are identical.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="koito_account",
    )
    base_url = models.URLField(help_text="Koito server URL")
    api_key = models.TextField(help_text="Encrypted Koito API key")
    last_fetch_timestamp_uts = models.IntegerField(
        null=True,
        blank=True,
        help_text="Unix timestamp (seconds) of last successful poll",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(
        default=False,
        help_text="True if connection is broken (invalid key or persistent errors)",
    )
    failure_count = models.IntegerField(
        default=0,
        help_text="Number of consecutive failures",
    )
    last_error_message = models.TextField(blank=True, default="")
    last_failed_at = models.DateTimeField(null=True, blank=True)
    history_import_status = models.CharField(
        max_length=20,
        choices=LastFMHistoryImportStatus.choices,
        default=LastFMHistoryImportStatus.IDLE,
        help_text="Current Koito history import state",
    )
    history_import_started_at = models.DateTimeField(null=True, blank=True)
    history_import_completed_at = models.DateTimeField(null=True, blank=True)
    history_import_last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Koito account"
        verbose_name_plural = "Koito accounts"

    def __str__(self):
        """Readable representation."""
        return f"KoitoAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.base_url and self.api_key) and not self.connection_broken

    @property
    def history_import_is_active(self):
        """Return True when a history backfill is queued or running."""
        return self.history_import_status in {
            LastFMHistoryImportStatus.QUEUED,
            LastFMHistoryImportStatus.RUNNING,
        }

    @property
    def history_import_can_start(self):
        """Return True when the user can start or rerun a history backfill."""
        return self.history_import_status in {
            LastFMHistoryImportStatus.IDLE,
            LastFMHistoryImportStatus.FAILED,
            LastFMHistoryImportStatus.COMPLETED,
        }

    def reset_history_import(self):
        """Prepare state for a fresh history backfill."""
        self.history_import_status = LastFMHistoryImportStatus.QUEUED
        self.history_import_started_at = None
        self.history_import_completed_at = None
        self.history_import_last_error_message = ""



class ListenBrainzAccount(models.Model):
    """A hosted listenbrainz.org account Floppy reads listens from.

    Receive-only. Unrelated to the ListenBrainz-compatible API Floppy serves for
    scrobblers. The token is optional: recent listens are public by user name,
    but the full-history export needs it.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="listenbrainz_account",
    )
    username = models.CharField(max_length=255, help_text="ListenBrainz user name")
    token = models.TextField(
        blank=True, default="", help_text="Encrypted ListenBrainz user token"
    )
    auto_sync = models.BooleanField(
        default=True, help_text="Check for new listens on a schedule"
    )
    last_fetch_timestamp_uts = models.BigIntegerField(
        null=True,
        blank=True,
        help_text="listened_at of the newest listen read so far",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(
        default=False, help_text="True when ListenBrainz rejected the token"
    )
    failure_count = models.IntegerField(default=0)
    last_error_message = models.TextField(blank=True, default="")
    last_failed_at = models.DateTimeField(null=True, blank=True)
    history_import_status = models.CharField(
        max_length=20,
        choices=LastFMHistoryImportStatus.choices,
        default=LastFMHistoryImportStatus.IDLE,
    )
    # Names the one task chain allowed to work on the import. Cancelling or
    # restarting changes it, so an older chain stops at its next step.
    history_import_token = models.CharField(max_length=32, blank=True, default="")
    history_export_id = models.BigIntegerField(null=True, blank=True)
    history_import_stage = models.CharField(max_length=20, blank=True, default="")
    history_import_heartbeat_at = models.DateTimeField(null=True, blank=True)
    history_import_completed_at = models.DateTimeField(null=True, blank=True)
    history_import_last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # An import that has not reported for this long died with its worker.
    HISTORY_IMPORT_STALE_AFTER = timedelta(hours=5)

    class Meta:
        """Model options."""

        verbose_name = "ListenBrainz account"
        verbose_name_plural = "ListenBrainz accounts"

    def __str__(self):
        """Readable representation."""
        return f"ListenBrainzAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.username) and not self.connection_broken

    @property
    def history_import_is_active(self):
        """Return True while a live task chain is importing the history."""
        return (
            self.history_import_status
            in {LastFMHistoryImportStatus.QUEUED, LastFMHistoryImportStatus.RUNNING}
            and self.history_import_heartbeat_at is not None
            and timezone.now() - self.history_import_heartbeat_at
            < self.HISTORY_IMPORT_STALE_AFTER
        )

    @property
    def history_import_can_start(self):
        """Return True when a full import can be requested."""
        return bool(self.token) and self.is_connected and not self.history_import_is_active


class RadarrInstance(models.Model):
    """Store connection settings and sync state for one Radarr instance.

    A user may connect more than one Radarr server (e.g. a 4K instance and
    an anime instance), so this is a ForeignKey rather than a OneToOne like
    the other single-account integrations in this file.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="radarr_instances",
    )
    name = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Optional label to distinguish multiple instances, e.g. '4K' or 'Anime'",
    )
    base_url = models.URLField(help_text="Radarr server URL")
    api_key = models.TextField(help_text="Encrypted Radarr API key")
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Radarr instance"
        verbose_name_plural = "Radarr instances"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "base_url"],
                name="integrations_radarrinstance_unique_user_base_url",
            ),
        ]

    def __str__(self):
        """Return a readable label for this radarr instance."""
        return f"{self.display_name} ({self.user})"

    @property
    def display_name(self):
        """Return the instance's label, falling back to a generic name."""
        return self.name or "Radarr"

    def is_connected(self):
        """Return True when the instance appears connected."""
        return bool(self.base_url and self.api_key) and not self.connection_broken


class SonarrInstance(models.Model):
    """Store connection settings and sync state for one Sonarr instance.

    A user may connect more than one Sonarr server (e.g. a 4K instance and
    an anime instance), so this is a ForeignKey rather than a OneToOne like
    the other single-account integrations in this file.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sonarr_instances",
    )
    name = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Optional label to distinguish multiple instances, e.g. '4K' or 'Anime'",
    )
    base_url = models.URLField(help_text="Sonarr server URL")
    api_key = models.TextField(help_text="Encrypted Sonarr API key")
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Sonarr instance"
        verbose_name_plural = "Sonarr instances"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "base_url"],
                name="integrations_sonarrinstance_unique_user_base_url",
            ),
        ]

    def __str__(self):
        """Return a readable label for this sonarr instance."""
        return f"{self.display_name} ({self.user})"

    @property
    def display_name(self):
        """Return the instance's label, falling back to a generic name."""
        return self.name or "Sonarr"

    def is_connected(self):
        """Return True when the instance appears connected."""
        return bool(self.base_url and self.api_key) and not self.connection_broken


class MylarInstance(models.Model):
    """Store connection settings and sync state for one Mylar3 instance.

    Mylar3 keys its series and issues by Comic Vine id, so a sync can mark
    Floppy's Comic Vine comic issues as owned without title matching.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mylar_instances",
    )
    name = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Optional label to distinguish multiple instances",
    )
    base_url = models.URLField(help_text="Mylar3 server URL")
    api_key = models.TextField(help_text="Encrypted Mylar3 API key")
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Mylar3 instance"
        verbose_name_plural = "Mylar3 instances"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "base_url"],
                name="integrations_mylarinstance_unique_user_base_url",
            ),
        ]

    def __str__(self):
        """Return a readable label for this Mylar3 instance."""
        return f"{self.display_name} ({self.user})"

    @property
    def display_name(self):
        """Return the instance's label, falling back to a generic name."""
        return self.name or "Mylar3"

    def is_connected(self):
        """Return True when the instance appears connected."""
        return bool(self.base_url and self.api_key) and not self.connection_broken


class KapowarrInstance(models.Model):
    """Store connection settings and sync state for one Kapowarr instance.

    Kapowarr keys its volumes and issues by Comic Vine id, like Mylar3, so a
    sync can mark Floppy's Comic Vine comic issues as owned without matching.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="kapowarr_instances",
    )
    name = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Optional label to distinguish multiple instances",
    )
    base_url = models.URLField(help_text="Kapowarr server URL")
    api_key = models.TextField(help_text="Encrypted Kapowarr API key")
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Kapowarr instance"
        verbose_name_plural = "Kapowarr instances"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "base_url"],
                name="integrations_kapowarrinstance_unique_user_base_url",
            ),
        ]

    def __str__(self):
        """Return a readable label for this Kapowarr instance."""
        return f"{self.display_name} ({self.user})"

    @property
    def display_name(self):
        """Return the instance's label, falling back to a generic name."""
        return self.name or "Kapowarr"

    def is_connected(self):
        """Return True when the instance appears connected."""
        return bool(self.base_url and self.api_key) and not self.connection_broken


class MDBListAccount(models.Model):
    """Store MDBList connection settings and sync state for a user."""

    SYNC_FREQUENCY_CHOICES = [
        ("6h", "Every 6 hours"),
        ("12h", "Every 12 hours"),
        ("24h", "Every 24 hours"),
        ("weekly", "Weekly"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mdblist_account",
    )
    api_key = models.TextField(help_text="Encrypted MDBList API key")
    sync_frequency = models.CharField(
        max_length=10,
        choices=SYNC_FREQUENCY_CHOICES,
        default="24h",
    )
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "MDBList account"
        verbose_name_plural = "MDBList accounts"

    @property
    def __str__(self):
        """Return a readable label for this m d b list account."""
        return f"{self.user}"

    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.api_key) and not self.connection_broken


class JellyfinAccount(models.Model):
    """Store Jellyfin connection settings and push-sync state for one server.

    A user may connect several Jellyfin servers, so this is a ForeignKey. Every
    pull, push, health check, schedule and cursor is scoped to one row.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="jellyfin_accounts",
    )
    name = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Optional label to tell servers apart, e.g. 'Living room'",
    )
    identity_scope = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text=(
            "Prefix for this connection's Playback Reporting row identities. "
            "Empty for the first connection, whose rows predate scoping; set "
            "for later ones so equal rowids on two servers never collide."
        ),
    )
    base_url = models.URLField(help_text="Jellyfin server URL")
    api_key = models.TextField(help_text="Encrypted Jellyfin API key")
    jellyfin_user_id = models.CharField(max_length=255, blank=True, default="")
    jellyfin_username = models.CharField(max_length=255, blank=True, default="")
    server_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text=(
            "Jellyfin server GUID. Scopes a sync binding to one server, so "
            "pointing the same account at a different server stops rather than "
            "silently writing to it."
        ),
    )
    push_watched_enabled = models.BooleanField(
        default=True,
        help_text="Push Floppy 'watched' status to Jellyfin",
    )
    push_unwatched_enabled = models.BooleanField(
        default=False,
        help_text="Push Floppy 'unwatched' status to Jellyfin",
    )
    scheduled_push_enabled = models.BooleanField(
        default=False,
        help_text="Push watched state to Jellyfin on a recurring schedule",
    )
    instant_push_enabled = models.BooleanField(
        default=False,
        help_text="Push watched state to Jellyfin right after a webhook event",
    )
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    pull_history_enabled = models.BooleanField(
        default=True,
        help_text="Automatically pull Jellyfin watch history on a recurring schedule",
    )
    playback_reporting_available = models.BooleanField(
        null=True,
        blank=True,
        default=None,
        help_text=(
            "Whether the Playback Reporting plugin's API was reachable with "
            "this account's key. Unknown (null) until the first pull runs."
        ),
    )
    playback_reporting_last_rowid = models.BigIntegerField(null=True, blank=True)
    library_backfill_completed_at = models.DateTimeField(null=True, blank=True)
    last_pull_at = models.DateTimeField(null=True, blank=True)
    last_pull_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Jellyfin account"
        verbose_name_plural = "Jellyfin accounts"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "base_url", "jellyfin_user_id"],
                name="integrations_jellyfinaccount_unique_user_server_profile",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"JellyfinAccount({self.user.username}, {self.display_name})"

    @property
    def display_name(self):
        """Return the label, falling back to the server address."""
        return self.name or self.base_url or "Jellyfin"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.base_url and self.api_key) and not self.connection_broken

    def current_movie_unplayed_marks(self):
        """Return manual marks whose local watched state has not moved."""
        return self.movie_unplayed_marks.filter(
            local_state_at=models.F("watch_state__updated_at"),
        )


class JellyfinMovieUnplayedMark(models.Model):
    """One profile's explicit unplayed choice for the current local state."""

    account = models.ForeignKey(
        JellyfinAccount,
        on_delete=models.CASCADE,
        related_name="movie_unplayed_marks",
    )
    watch_state = models.ForeignKey("app.WatchState", on_delete=models.CASCADE)
    local_state_at = models.DateTimeField()

    class Meta:
        """Keep one mark per local title and Jellyfin connection."""

        constraints = [
            models.UniqueConstraint(
                fields=["account", "watch_state"],
                name="unique_jellyfin_movie_unplayed_mark",
            ),
        ]

    def __str__(self):
        """Identify this mark without loading the related records."""
        return f"JellyfinMovieUnplayedMark({self.account_id}, {self.watch_state_id})"


class CollectionSourceState(models.Model):
    """Track source-specific collection metadata freshness for each user+item."""

    SOURCE_CHOICES = [
        ("plex", "Plex"),
        ("jellyfin", "Jellyfin"),
        ("radarr", "Radarr"),
        ("sonarr", "Sonarr"),
        ("mylar", "Mylar3"),
        ("kapowarr", "Kapowarr"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="collection_source_states",
    )
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="source_states",
    )
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    source_instance_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=(
            "PK of the Radarr/Sonarr/Mylar/Kapowarr instance this row came from; "
            "unused for plex/jellyfin"
        ),
    )
    quality_label = models.CharField(max_length=80, blank=True, default="")
    last_source_updated_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        constraints = [
            models.UniqueConstraint(
                fields=["user", "item", "source"],
                condition=models.Q(source_instance_id__isnull=True),
                name="integrations_collectionsourcestate_unique_user_item_source",
            ),
            models.UniqueConstraint(
                fields=["user", "item", "source", "source_instance_id"],
                condition=models.Q(source_instance_id__isnull=False),
                name="integrations_collectionsourcestate_unique_user_item_source_instance",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "source"]),
            models.Index(fields=["user", "item"]),
        ]

    def __str__(self):
        """Return a readable label for this collection source state."""
        return f"{self.user}"


class SourcePage(models.Model):
    """Where a title lives in one of a user's servers, for the detail links menu.

    Radarr/Sonarr imports record every title they manage, downloaded or not,
    and the Jellyfin webhook records the items it reports. Keyed by provider
    id rather than by Item, so a title Floppy has never stored still links.
    ``path`` is relative to the server address, which is read when the link
    is built, so changing that address does not leave stale links.
    """

    SOURCE_CHOICES = [
        ("radarr", "Radarr"),
        ("sonarr", "Sonarr"),
        ("jellyfin", "Jellyfin"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="source_pages",
    )
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    source_instance_id = models.PositiveIntegerField(
        default=0,
        help_text="PK of the Radarr/Sonarr instance; 0 for single-account sources",
    )
    provider = models.CharField(max_length=20, help_text="e.g. 'tmdb' or 'tvdb'")
    media_type = models.CharField(max_length=20, help_text="'movie' or 'tv'")
    media_id = models.CharField(max_length=50)
    path = models.CharField(
        max_length=255,
        help_text="The title's page relative to the server, e.g. 'series/ted-lasso'",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "user",
                    "source",
                    "source_instance_id",
                    "provider",
                    "media_type",
                    "media_id",
                ],
                name="integrations_sourcepage_unique_title",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "provider", "media_type", "media_id"]),
        ]

    def __str__(self):
        """Return a readable label for this page."""
        return f"{self.source}:{self.provider}/{self.media_id}"


class StorytellerAccount(models.Model):
    """Store Storyteller connection settings and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="storyteller_account",
    )
    server_url = models.URLField(help_text="Storyteller server URL")
    auth_token = models.TextField(
        blank=True,
        default="",
        help_text="Encrypted Storyteller access token",
    )
    finished_threshold = models.FloatField(
        default=0.95,
        help_text="Reading progress fraction (0-1) at which a book is marked read",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Storyteller account"
        verbose_name_plural = "Storyteller accounts"

    def __str__(self):
        """Readable representation."""
        return f"StorytellerAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.server_url and self.auth_token) and not self.connection_broken


class KoreaderAccount(models.Model):
    """Store KOReader sync server connection settings and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="koreader_account",
    )
    server_url = models.URLField(help_text="KOReader sync server URL")
    username = models.CharField(max_length=150)
    auth_key = models.TextField(
        blank=True,
        default="",
        help_text="Encrypted MD5 hash of the KOReader sync password",
    )
    verify_ssl = models.BooleanField(
        default=True,
        help_text="Verify TLS certificates when connecting to the sync server",
    )
    create_missing = models.BooleanField(
        default=False,
        help_text="Create Floppy book entries when KOReader documents match providers",
    )
    skip_finished_books = models.BooleanField(
        default=True,
        help_text="Skip progress fetches for books already marked completed in Floppy",
    )
    finished_threshold = models.FloatField(
        default=1.0,
        help_text="Reading progress fraction (0-1) at which a synced book is marked completed",
    )
    supports_document_list = models.BooleanField(null=True, blank=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "KOReader account"
        verbose_name_plural = "KOReader accounts"

    def __str__(self):
        """Readable representation."""
        return f"KoreaderAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return (
            bool(self.server_url and self.username and self.auth_key)
            and not self.connection_broken
        )


class KoreaderDocumentLink(models.Model):
    """Map a KOReader document hash to a Floppy book item for a user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="koreader_document_links",
    )
    document_hash = models.CharField(max_length=32, db_index=True)
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="koreader_document_links",
    )
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options."""

        verbose_name = "KOReader document link"
        verbose_name_plural = "KOReader document links"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "document_hash"],
                name="integrations_koreaderdocumentlink_unique_user_hash",
            ),
            models.UniqueConstraint(
                fields=["user", "item"],
                name="integrations_koreaderdocumentlink_unique_user_item",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"KoreaderDocumentLink({self.user.username}, {self.document_hash[:8]}…)"


class StremioAccount(models.Model):
    """Store Stremio API credentials and sync state for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="stremio_account",
    )
    auth_key = models.TextField(help_text="Encrypted Stremio auth key")
    email = models.TextField(
        blank=True,
        default="",
        help_text="Encrypted Stremio account email (display only)",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Stremio account"
        verbose_name_plural = "Stremio accounts"

    def __str__(self):
        """Readable representation."""
        return f"StremioAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.auth_key) and not self.connection_broken


class XboxAccount(models.Model):
    """Store OpenXBL credentials and sync state for a user's Xbox account."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="xbox_account",
    )
    api_key = models.TextField(help_text="Encrypted OpenXBL API key")
    xuid = models.CharField(max_length=32, blank=True, default="")
    gamertag = models.CharField(max_length=64, blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Xbox account"
        verbose_name_plural = "Xbox accounts"

    def __str__(self):
        """Readable representation."""
        return f"XboxAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.api_key) and not self.connection_broken


class PSNAccount(models.Model):
    """Store PSN credentials and sync state for a user's PlayStation account."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="psn_account",
    )
    npsso = models.TextField(help_text="Encrypted PSN NPSSO token")
    account_id = models.CharField(max_length=32, blank=True, default="")
    online_id = models.CharField(max_length=64, blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    # Setup choice, read the first time a played game is seen: record the
    # lifetime playtime PSN already holds, or only track play from now on.
    import_existing_playtime = models.BooleanField(default=True)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "PlayStation Network account"
        verbose_name_plural = "PlayStation Network accounts"

    def __str__(self):
        """Readable representation."""
        return f"PSNAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.npsso) and not self.connection_broken


class PlaytimeSnapshot(models.Model):
    """The lifetime playtime a console service last reported for one game.

    Console services only report cumulative minutes, so the time played since
    the previous sync is the difference from this row.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="playtime_snapshots",
    )
    source = models.CharField(max_length=16)
    media_id = models.CharField(max_length=64)
    minutes = models.PositiveIntegerField(default=0)
    seen_at = models.DateTimeField()

    class Meta:
        """Model options."""

        constraints = [
            models.UniqueConstraint(
                fields=["user", "source", "media_id"],
                name="unique_playtime_snapshot",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"PlaytimeSnapshot({self.source}, {self.media_id}, {self.minutes})"


class TraktAccount(models.Model):
    """Store Trakt API client credentials for a user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="trakt_account",
    )
    client_id = models.TextField(
        blank=True,
        null=True,
        help_text="Encrypted Trakt client ID",
    )
    client_secret = models.TextField(
        blank=True,
        null=True,
        help_text="Encrypted Trakt client secret",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Trakt account"
        verbose_name_plural = "Trakt accounts"

    def __str__(self):
        """Readable representation."""
        return f"TraktAccount({self.user.username})"

    @property
    def is_configured(self):
        """Return True when a client ID is stored (PKCE apps have no secret)."""
        return bool(self.client_id)


class ImportRun(models.Model):
    """Track a single import run's provenance and progress.

    `source` identifies the importer (e.g. "trakt", "lastfm", "koito") and
    is intentionally separate from `app.models.choices.Sources`, which
    tags metadata *provider* (e.g. "tmdb") and can't distinguish which
    importer created a row.
    """

    class Status(models.TextChoices):
        """Lifecycle states for an import run."""

        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="import_runs",
    )
    source = models.CharField(max_length=32)
    task_id = models.CharField(max_length=255, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status,
        default=Status.RUNNING,
    )
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    remaining_estimate = models.PositiveIntegerField(null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # False only for runs from before every row they created named them.
    rows_stamped = models.BooleanField(default=True, editable=False)
    cancel_requested = models.BooleanField(default=False)
    phase = models.CharField(max_length=24, blank=True, default="")
    prepared_state = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    prepared_digest = models.CharField(max_length=64, blank=True, default="")
    commit_cursor = models.PositiveIntegerField(default=0)
    chunk_rows = models.PositiveIntegerField(default=100)
    lease_owner = models.CharField(max_length=64, blank=True, default="")
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    fence = models.PositiveIntegerField(default=0)
    terminal_error = models.JSONField(default=dict)

    class Meta:
        """Model options."""

        verbose_name = "import run"
        verbose_name_plural = "import runs"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "source"],
                condition=models.Q(source="trakt", status="running")
                & ~models.Q(phase=""),
                name="one_active_durable_import",
            )
        ]
        indexes = [
            models.Index(fields=["user", "-started_at"]),
            models.Index(fields=["user", "status"]),
            # The write fence asks "is a destructive import running?" by
            # status and source, with no user: the user indexes cannot answer
            # that, so every check-in scanned the whole table.
            models.Index(
                fields=["status", "source"],
                name="integration_status_source_idx",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"ImportRun({self.source}, {self.user.username}, {self.status})"


class NetflixPendingRow(models.Model):
    """A Netflix viewing-history row the importer could not resolve.

    Netflix's CSV carries only a title and a date, so rows whose title
    search came up empty (or whose season/episode could not be parsed) are
    parked here instead of dropped. The review page resolves them against a
    TMDB search or dismisses them; each row keeps its parsed season/episode
    hints so the play can still be recorded.
    """

    class Status(models.TextChoices):
        """Lifecycle states for a pending row."""

        PENDING = "pending", "Pending"
        RESOLVED = "resolved", "Resolved"
        DISMISSED = "dismissed", "Dismissed"

    class Reason(models.TextChoices):
        """Why the importer could not record a row on its own."""

        DATE = "date", "Unreadable date"
        NO_MATCH = "no_match", "No matching title"
        AMBIGUOUS = "ambiguous", "Several titles match"
        NO_EPISODE = "no_episode", "No episode in the title"
        EPISODE_NOT_FOUND = "episode_not_found", "Episode not found"
        PROVIDER = "provider", "TMDB unavailable"
        UNKNOWN = "unknown", "Not matched"

    class MediaType(models.TextChoices):
        """The media type the row was guessed as."""

        MOVIE = "movie", "Movie"
        TV = "tv", "TV show"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="netflix_pending_rows",
    )
    title = models.CharField(max_length=300)
    watched_at = models.DateField(null=True, blank=True)
    raw_date = models.CharField(max_length=32, blank=True, default="")
    media_type = models.CharField(max_length=16, choices=MediaType)
    season_number = models.PositiveIntegerField(null=True, blank=True)
    episode_number = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status,
        default=Status.PENDING,
    )
    resolved_item = models.ForeignKey(
        "app.Item",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    import_run = models.ForeignKey(
        "ImportRun",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="The import run that parked this row, if any.",
    )
    series_key = models.CharField(max_length=300, blank=True, default="")
    reason = models.CharField(
        max_length=24,
        choices=Reason,
        blank=True,
        default="",
    )
    candidates = models.JSONField(blank=True, default=list)
    suggestion = models.JSONField(
        blank=True,
        default=dict,
        help_text="The likeliest title and episode, for a person to confirm.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Model options."""

        verbose_name = "Netflix pending row"
        verbose_name_plural = "Netflix pending rows"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "title", "watched_at"],
                condition=models.Q(status="pending"),
                name="one_pending_netflix_row",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "status"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"NetflixPendingRow({self.title}, {self.watched_at}, {self.status})"


class PreparedImportEntry(models.Model):
    """Sealed, ordered persistence decisions; never contains provider credentials."""

    run = models.ForeignKey(
        ImportRun, on_delete=models.CASCADE, related_name="prepared_entries"
    )
    ordinal = models.PositiveIntegerField()
    model_label = models.CharField(max_length=100)
    operation = models.CharField(max_length=16)
    payload = models.JSONField(encoder=DjangoJSONEncoder)
    digest = models.CharField(max_length=64)
    persisted_pk = models.PositiveBigIntegerField(null=True, blank=True)

    class Meta:
        """Ordered cursor lookup and input identity."""

        constraints = [
            models.UniqueConstraint(
                fields=["run", "ordinal"], name="import_entry_run_ordinal"
            )
        ]
        ordering = ["ordinal"]

    def __str__(self):
        """Identify the staged ordinal without revealing history."""
        return f"PreparedImportEntry({self.run_id}, {self.ordinal})"


class ImportChunkReceipt(models.Model):
    """Media/history and this receipt commit together; publication is repeatable."""

    run = models.ForeignKey(
        ImportRun, on_delete=models.CASCADE, related_name="chunk_receipts"
    )
    phase = models.CharField(max_length=16, default="persist")
    start = models.PositiveIntegerField()
    end = models.PositiveIntegerField()
    digest = models.CharField(max_length=64)
    fence = models.PositiveIntegerField()
    rows_persisted = models.PositiveIntegerField(default=0)
    metrics = models.JSONField(default=dict)
    publication_pending = models.BooleanField(default=True)
    committed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Unique commit and bounded outbox lookup."""

        constraints = [
            models.UniqueConstraint(
                fields=["run", "phase", "start"], name="import_chunk_run_start"
            )
        ]
        indexes = [models.Index(fields=["publication_pending", "run"])]

    def __str__(self):
        """Identify the committed range."""
        return f"ImportChunkReceipt({self.run_id}, {self.start}:{self.end})"


class ImportOverwriteTarget(models.Model):
    """Original row identities: a resumed delete never targets replacements."""

    run = models.ForeignKey(
        ImportRun, on_delete=models.CASCADE, related_name="overwrite_targets"
    )
    ordinal = models.PositiveIntegerField()
    model_label = models.CharField(max_length=100)
    original_pk = models.PositiveBigIntegerField()
    fingerprint = models.CharField(max_length=64)
    deleted = models.BooleanField(default=False)

    class Meta:
        """Stable deletion identity and cursor."""

        constraints = [
            models.UniqueConstraint(
                fields=["run", "model_label", "original_pk"],
                name="import_overwrite_original",
            )
        ]
        indexes = [models.Index(fields=["run", "deleted", "ordinal"])]

    def __str__(self):
        """Identify the private target record."""
        return f"ImportOverwriteTarget({self.run_id}, {self.ordinal})"


# What a tracking client needs and no more. Mirrored by api.scopes.TRACKING_PRESET,
# which a test holds equal to this list. sync:read is not optional for such a
# client: the change feed is how it learns what moved, so a token without it is
# a sync client that cannot sync. sync:write stays out — resolving a conflict is
# a deliberate human act, not routine client traffic.
DEFAULT_INTEGRATION_SCOPES = [
    "scrobble:write",
    "progress:read",
    "progress:write",
    "watchlist:read",
    "watchlist:write",
    "catalog:read",
    "sync:read",
]


class IntegrationToken(models.Model):
    """Scoped, high-entropy API credential for third-party client integrations."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="integration_tokens",
    )
    name = models.CharField(max_length=255)
    client_identifier = models.CharField(max_length=255, blank=True, default="")
    token_digest = models.CharField(max_length=64, unique=True, db_index=True)
    token_prefix = models.CharField(max_length=16, blank=True, default="")
    scopes = models.JSONField(default=list)
    # Empty means every list the user owns, which is what lists:write meant
    # before this existed. A populated list is an allowlist of CustomList ids,
    # so a token can be given one shared list without the rest of the library.
    writable_list_ids = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Model options."""

        verbose_name = "Integration token"
        verbose_name_plural = "Integration tokens"
        indexes = [
            models.Index(fields=["user", "created_at"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"IntegrationToken({self.name}, {self.user.username})"

    @classmethod
    def generate(
        cls,
        user,
        name: str,
        scopes: list[str] | None = None,
        client_identifier: str = "",
        expires_at: timezone.datetime | None = None,
    ) -> tuple["IntegrationToken", str]:
        """Generate a raw token string and persist its SHA-256 digest."""
        raw_token = f"flp_{secrets.token_urlsafe(32)}"
        token_digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        token_prefix = raw_token[:12]
        if scopes is None:
            scopes = list(DEFAULT_INTEGRATION_SCOPES)
        instance = cls.objects.create(
            user=user,
            name=name,
            client_identifier=client_identifier,
            token_digest=token_digest,
            token_prefix=token_prefix,
            scopes=scopes,
            expires_at=expires_at,
        )
        return instance, raw_token

    def is_valid(self) -> bool:
        """Return True if the token is not revoked and not expired."""
        return self.revoked_at is None and not self.is_expired()

    def is_expired(self) -> bool:
        """Return True if the token has passed its expiry."""
        return self.expires_at is not None and self.expires_at <= timezone.now()

    def may_write_list(self, list_id) -> bool:
        """Return whether this token may write one list.

        An empty allowlist keeps the previous behaviour. A populated one is
        exact: a token bound to one list must not reach another by id.
        """
        allowed = self.writable_list_ids or []
        if not allowed:
            return True
        return list_id in allowed or str(list_id) in [str(x) for x in allowed]

    def has_scope(self, scope: str) -> bool:
        """Return True if '*' is in scopes or the specific scope is in scopes."""
        scopes = self.scopes or []
        return "*" in scopes or scope in scopes


class IntegrationEventReceipt(models.Model):
    """Store client event receipts for idempotency and deduplication."""

    token = models.ForeignKey(
        IntegrationToken,
        on_delete=models.CASCADE,
        related_name="event_receipts",
        null=True,
        blank=True,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="event_receipts",
    )
    # Receipts scope to the binding when there is one. Two devices on the same
    # account routinely mint the same client event id ("1", a per-install
    # counter), and a user-wide constraint turns the second device's first
    # event into a bogus idempotency conflict.
    binding = models.ForeignKey(
        "SyncBinding",
        on_delete=models.CASCADE,
        related_name="event_receipts",
        null=True,
        blank=True,
    )
    client_event_id = models.CharField(max_length=255, db_index=True)
    payload_digest = models.CharField(max_length=64)
    response_status_code = models.IntegerField(default=200)
    response_body = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options."""

        verbose_name = "Integration event receipt"
        verbose_name_plural = "Integration event receipts"
        constraints = [
            # Conditional pair rather than one constraint over both columns:
            # NULL never equals NULL, so a plain unique(binding, event_id) would
            # stop deduplicating entirely for unbound credentials.
            models.UniqueConstraint(
                fields=["user", "client_event_id"],
                condition=models.Q(binding__isnull=True),
                name="unique_unbound_user_client_event_id",
            ),
            models.UniqueConstraint(
                fields=["binding", "client_event_id"],
                condition=models.Q(binding__isnull=False),
                name="unique_binding_client_event_id",
            ),
        ]
        indexes = [
            # Drives retention compaction.
            models.Index(fields=["created_at"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"IntegrationEventReceipt({self.user.username}, {self.client_event_id})"


class CatalogGrant(models.Model):
    """A revocable grant for catalogs and optional playback tracking.

    The Stremio add-on install URL carries its credential in the path, which
    means it lands in server logs, browser history and any screenshot of the
    settings page. Before this that credential was the account token: full
    API access, and revoking it broke every webhook and integration at once.

    A grant reads selected catalogs and, when allow_playback_start is enabled,
    permits the add-on's playback tracking. Revoking one affects only the
    install it was minted for.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="catalog_grants",
    )
    name = models.CharField(max_length=255)
    # Stored in the clear, unlike IntegrationToken. Treat database copies as
    # bearer-credential stores. A digest-based lookup is possible, but changing
    # storage requires a compatibility plan for existing installs and token UI.
    token = models.CharField(max_length=64, unique=True, db_index=True)
    # Empty means every supported catalog. A populated list is an allowlist of
    # CatalogSpec.catalog_id values.
    catalog_ids = models.JSONField(default=list)
    # The add-on marks an item in progress when Stremio asks for subtitles.
    # On by default because that is what the install is for; still far narrower
    # than the account token, which reaches the whole API.
    allow_playback_start = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Model options."""

        verbose_name = "Catalog grant"
        verbose_name_plural = "Catalog grants"
        indexes = [
            models.Index(fields=["user", "created_at"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"CatalogGrant({self.name}, {self.user.username})"

    @classmethod
    def generate(cls, user, name, catalog_ids=None, *, allow_playback_start=True):
        """Mint a grant and return it with its URL token."""
        token = f"cat_{secrets.token_urlsafe(24)}"
        instance = cls.objects.create(
            user=user,
            name=name,
            token=token,
            catalog_ids=list(catalog_ids or []),
            allow_playback_start=allow_playback_start,
        )
        return instance, token

    def is_valid(self) -> bool:
        """Return whether this grant may still serve a catalog."""
        return self.revoked_at is None

    def allows_catalog(self, catalog_id: str) -> bool:
        """Return whether this grant covers one catalog."""
        if not self.catalog_ids:
            return True
        return catalog_id in self.catalog_ids


class RemoteAddon(models.Model):
    """A declarative remote HTTP capability the user registered.

    Declarative means declarative: Floppy stores what the manifest said and
    fetches from the URL through the outbound boundary. No code from the remote
    host is ever executed, and an executable plugin is not a thing this can
    become. See docs/architecture/outbound-fetch.md.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="remote_addons",
    )
    # The configured URL can itself carry a secret, so it is masked in the UI
    # and never logged; only the reason code of a failure is.
    manifest_url = models.URLField(max_length=2048)
    addon_id = models.CharField(max_length=255, blank=True, default="")
    name = models.CharField(max_length=255, blank=True, default="")
    version = models.CharField(max_length=64, blank=True, default="")
    description = models.TextField(blank=True, default="")
    # The validated projection of the manifest, never the raw document.
    manifest = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    enabled = models.BooleanField(default=True)
    last_fetched_at = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(max_length=32, blank=True, default="")
    # A stable reason code, never a raw URL or response body.
    last_error_code = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options."""

        verbose_name = "Remote add-on"
        verbose_name_plural = "Remote add-ons"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "manifest_url"],
                name="unique_remote_addon_per_user",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"RemoteAddon({self.name or self.addon_id}, {self.user.username})"

    def masked_url(self) -> str:
        """Return the manifest URL with its path and query hidden.

        A configured URL frequently carries the credential in its path, which
        is exactly how the Stremio add-on protocol works.
        """
        from urllib.parse import urlparse

        try:
            parsed = urlparse(self.manifest_url)
        except ValueError:
            return "(invalid URL)"
        if not parsed.hostname:
            return "(invalid URL)"
        return f"{parsed.scheme}://{parsed.hostname}/…"


class SyncClientKind(models.TextChoices):
    """The kind of external system a binding points at."""

    PLEX = "plex", "Plex"
    JELLYFIN = "jellyfin", "Jellyfin"
    EMBY = "emby", "Emby"
    KODI = "kodi", "Kodi"
    STREMIO = "stremio", "Stremio"
    AUDIOBOOKSHELF = "audiobookshelf", "Audiobookshelf"
    GENERIC = "generic", "Generic client"
    TMDB = "tmdb", "TMDb"
    WETRAKR = "wetrakr", "WeTrakr"
    SIMKL = "simkl", "SIMKL"
    TRAKT = "trakt", "Trakt"
    MAL = "mal", "MyAnimeList"
    HARDCOVER = "hardcover", "Hardcover"
    MANGABAKA = "mangabaka", "MangaBaka"
    MANGAUPDATES = "mangaupdates", "MangaUpdates"
    MUSICBRAINZ = "musicbrainz", "MusicBrainz"
    TVMAZE = "tvmaze", "TVmaze"


class SyncDirection(models.TextChoices):
    """Which way state is allowed to travel for one resource."""

    INBOUND = "inbound", "Provider to Floppy"
    OUTBOUND = "outbound", "Floppy to provider"


class SyncBindingStatus(models.TextChoices):
    """Whether a binding may move state."""

    PENDING = "pending", "Pending approval"
    ACTIVE = "active", "Active"
    NEEDS_REAPPROVAL = "needs_reapproval", "Needs reapproval"
    DISABLED = "disabled", "Disabled"


# Capability names. A direction ships enabled only where the adapter has been
# shown to hold the contract, so these are declared per binding rather than
# inferred from the provider's identity.
CAPABILITY_WATCHED_READ = "watched.read"
CAPABILITY_WATCHED_WRITE_PLAYED = "watched.write_played"
CAPABILITY_WATCHED_WRITE_UNPLAYED = "watched.write_unplayed"
CAPABILITY_WATCHED_PUSH_PLAYED = "watched.push_played"
CAPABILITY_WATCHED_PUSH_UNPLAYED = "watched.push_unplayed"
CAPABILITY_LISTEN_READ = "listen.read"
CAPABILITY_RATING_PUSH = "rating.push"
CAPABILITY_RATING_PULL = "rating.pull"
CAPABILITY_PLAY_PUSH = "play.push"
CAPABILITY_STATUS_PUSH = "status.push"
CAPABILITY_PLAY_REMOVE = "play.remove"


class SyncDeliverySchedule(models.TextChoices):
    """How soon queued deliveries for one binding are sent."""

    LIVE = "live", "As it happens"
    HOURLY = "hourly", "Hourly"
    DAILY = "daily", "Daily"


class SyncBinding(models.Model):
    """One approved relation between a Floppy user and one external profile.

    Binding identity is what origin derivation, cursors, receipts and conflicts
    scope to. An integration token's client identifier is not a substitute: one
    token can address several servers, and one server has several profiles.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sync_bindings",
    )
    client_kind = models.CharField(max_length=32, choices=SyncClientKind)
    # Identifies the server or service instance. Empty until the first payload
    # that carries it; filling an empty value in is a narrowing, not a change of
    # identity, so it does not force reapproval.
    instance_key = models.CharField(max_length=255, blank=True, default="")
    # Identifies the user account on that instance. A change here always forces
    # reapproval: writing another person's library is the failure this prevents.
    profile_key = models.CharField(max_length=255, blank=True, default="")
    # Stable opaque string stamped onto every change and delivery this binding
    # produces, so a state movement can be traced back and never echoed home.
    origin_key = models.CharField(max_length=128, unique=True)

    approved_capabilities = models.JSONField(default=list)
    approved_directions = models.JSONField(default=list)
    status = models.CharField(
        max_length=24,
        choices=SyncBindingStatus,
        default=SyncBindingStatus.PENDING.value,
    )
    # Operator stop switch. Independent of status so disabling for safety does
    # not discard the user's approvals.
    kill_switch = models.BooleanField(default=False)

    label = models.CharField(max_length=255, blank=True, default="")
    # Live sends within a short batching window; the others hold deliveries and
    # send them together once the interval since the last flush has passed.
    delivery_schedule = models.CharField(
        max_length=16,
        choices=SyncDeliverySchedule,
        default=SyncDeliverySchedule.LIVE.value,
    )
    last_flushed_at = models.DateTimeField(null=True, blank=True)
    last_reconciled_at = models.DateTimeField(null=True, blank=True)
    # Outcome of the last incoming-rating run, shown on the provider's Sync tab.
    rating_report = models.JSONField(default=dict, blank=True)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    disabled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Model options."""

        verbose_name = "Sync binding"
        verbose_name_plural = "Sync bindings"
        ordering = ["user", "client_kind", "instance_key"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "client_kind", "instance_key", "profile_key"],
                name="unique_sync_binding_identity",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "status"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"SyncBinding({self.client_kind}, {self.user.username})"

    def is_operational(self) -> bool:
        """Return whether this binding may move state right now."""
        return self.status == SyncBindingStatus.ACTIVE.value and not self.kill_switch

    def has_capability(self, capability: str) -> bool:
        """Return whether the user approved one capability."""
        return capability in (self.approved_capabilities or [])

    def allows(self, direction: str, capability: str) -> bool:
        """Return whether one direction and capability are both approved.

        Both are required. An approved direction with an unverified capability
        must not write, and a verified capability the user has not pointed in
        that direction must not either.
        """
        if not self.is_operational():
            return False
        return direction in (self.approved_directions or []) and self.has_capability(
            capability
        )


class SyncCheckpoint(models.Model):
    """The last applied position for one binding, resource and direction.

    Advanced only after the page it describes has committed, and never stored
    only in cache: a checkpoint lost to a restart re-reads, but a checkpoint
    advanced ahead of its data skips silently.
    """

    binding = models.ForeignKey(
        SyncBinding,
        on_delete=models.CASCADE,
        related_name="checkpoints",
    )
    resource = models.CharField(max_length=64)
    direction = models.CharField(max_length=16, choices=SyncDirection)
    # Opaque server cursor for Floppy-side change feeds.
    cursor = models.CharField(max_length=512, blank=True, default="")
    last_sequence = models.BigIntegerField(default=0)
    # The provider's own cursor, where it has one: a playback-reporting row id,
    # a millisecond sync stamp, a viewedAt watermark.
    provider_cursor = models.CharField(max_length=512, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Sync checkpoint"
        verbose_name_plural = "Sync checkpoints"
        constraints = [
            models.UniqueConstraint(
                fields=["binding", "resource", "direction"],
                name="unique_sync_checkpoint_position",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"SyncCheckpoint({self.binding_id}, {self.resource}, {self.direction})"


class ProviderStateObservation(models.Model):
    """What a provider last told us, and what we held when it did.

    This is the merge base. Without the local revision and digest captured at
    observation time there is no way to tell "they moved" from "we moved", and
    every disagreement collapses into last-write-wins.
    """

    binding = models.ForeignKey(
        SyncBinding,
        on_delete=models.CASCADE,
        related_name="observations",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="provider_state_observations",
    )
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="provider_state_observations",
    )
    external_id = models.CharField(max_length=255, blank=True, default="")

    watched = models.BooleanField(default=False)
    play_count = models.PositiveIntegerField(default=0)
    watched_at = models.DateTimeField(null=True, blank=True)
    provider_digest = models.CharField(max_length=64, blank=True, default="")

    local_revision_at_observation = models.PositiveIntegerField(default=0)
    local_digest_at_observation = models.CharField(
        max_length=64,
        blank=True,
        default="",
    )

    source = models.CharField(max_length=32, blank=True, default="")
    observed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        """Model options."""

        verbose_name = "Provider state observation"
        verbose_name_plural = "Provider state observations"
        constraints = [
            models.UniqueConstraint(
                fields=["binding", "item"],
                name="unique_provider_observation_per_item",
            ),
        ]
        indexes = [
            models.Index(fields=["binding", "observed_at"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"ProviderStateObservation({self.binding_id}, {self.item_id})"


class StateConflictReason(models.TextChoices):
    """Why an observation could not be applied without losing information."""

    DIVERGENT_WATCHED = "divergent_watched", "Both sides changed watched state"
    DIGEST_MISMATCH = "digest_mismatch", "States diverged"
    UNATTRIBUTABLE_UNWATCH = (
        "unattributable_unwatch",
        "Nothing identifiable to retract",
    )
    AMBIGUOUS_MATCH = "ambiguous_match", "More than one item matched"


class StateConflictStatus(models.TextChoices):
    """Whether a conflict still blocks propagation."""

    OPEN = "open", "Open"
    RESOLVED = "resolved", "Resolved"


class StateConflict(models.Model):
    """A disagreement held for a person to settle.

    Propagation pauses for this item and this binding only. Everything else
    keeps flowing, because one unresolvable title must not stop a library.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="state_conflicts",
    )
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="state_conflicts",
    )
    binding = models.ForeignKey(
        SyncBinding,
        on_delete=models.CASCADE,
        related_name="conflicts",
    )
    reason = models.CharField(max_length=32, choices=StateConflictReason)
    status = models.CharField(
        max_length=16,
        choices=StateConflictStatus,
        default=StateConflictStatus.OPEN.value,
    )

    local_snapshot = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    remote_snapshot = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    base_snapshot = models.JSONField(default=dict, encoder=DjangoJSONEncoder)

    occurrence_count = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Model options."""

        verbose_name = "State conflict"
        verbose_name_plural = "State conflicts"
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "item", "binding", "reason"],
                condition=models.Q(status="open"),
                name="unique_open_state_conflict",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "status"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"StateConflict({self.reason}, item={self.item_id})"


class UnresolvedReferenceReason(models.TextChoices):
    """Why an external reference could not be turned into an item."""

    UNKNOWN_ID = "unknown_id", "No matching item"
    UNSUPPORTED_NAMESPACE = "unsupported_namespace", "Identifier type unsupported"
    AMBIGUOUS = "ambiguous", "More than one item matched"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type", "Media type unsupported"


class ExternalReferenceReviewStatus(models.TextChoices):
    """Resolution state for a user-owned integration identity."""

    RESOLVED = "resolved", "Resolved automatically"
    NEEDS_REVIEW = "needs_review", "Needs review"
    CORRECTED = "corrected", "Corrected"
    IGNORED = "ignored", "Ignored"


class ExternalReference(models.Model):
    """A user-scoped, stable source identity and its Floppy match.

    The source identity is intentionally independent of the destination Item.
    In particular, Plex rating keys are scoped by server/account and Trakt ids
    are scoped by source account, so a bad destination match can be corrected
    without losing the key used by the next import.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="external_references",
    )
    integration = models.CharField(max_length=32)
    source_account = models.CharField(max_length=255, blank=True, default="")
    external_namespace = models.CharField(max_length=32)
    external_identity = models.CharField(max_length=500)
    media_type = models.CharField(
        max_length=10,
        choices=(
            ("tv", "TV Show"),
            ("movie", "Movie"),
            ("episode", "Episode"),
        ),
    )
    matched_item = models.ForeignKey(
        "app.Item",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="matched_external_references",
    )
    corrected_item = models.ForeignKey(
        "app.Item",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="corrected_external_references",
    )
    review_status = models.CharField(
        max_length=20,
        choices=ExternalReferenceReviewStatus.choices,
        default=ExternalReferenceReviewStatus.RESOLVED.value,
    )
    # Source episode coordinate -> destination coordinate.  Kept on the
    # show reference so one correction applies to every future episode event.
    episode_mapping = models.JSONField(default=dict, blank=True)
    # Only allow-listed, non-secret display/context fields are written here.
    metadata = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)
    decision_note = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "user",
                    "integration",
                    "source_account",
                    "external_namespace",
                    "external_identity",
                    "media_type",
                ],
                name="unique_user_external_reference",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "review_status"]),
            models.Index(fields=["user", "integration", "source_account"]),
            models.Index(fields=["matched_item", "media_type"]),
        ]

    def __str__(self):
        """Return a safe readable identity."""
        return f"ExternalReference({self.integration}:{self.external_identity})"


class SourcePlaybackEvent(models.Model):
    """One owner's retained upstream event, including its unresolved or deleted play."""

    IMMUTABLE_ITEM_FIELDS = frozenset({"source_item"})

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, db_index=False
    )
    provider = models.CharField(max_length=32)
    account_key = models.CharField(max_length=255)
    server_key = models.CharField(max_length=255)
    event_id = models.CharField(max_length=255, blank=True)
    delivery_id = models.CharField(max_length=64, blank=True)
    reference = models.ForeignKey(ExternalReference, on_delete=models.RESTRICT)
    occurred_at = models.DateTimeField(null=True)
    duration_seconds = models.PositiveIntegerField(null=True)
    candidate_provider = models.CharField(max_length=20, blank=True)
    candidate_series = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=12, default="pending")
    source_item = models.ForeignKey("app.Item", null=True, on_delete=models.PROTECT)
    episode_play = models.OneToOneField(
        "app.Episode", null=True, on_delete=models.SET_NULL, related_name="source_event"
    )
    movie_play = models.OneToOneField(
        "app.MoviePlay",
        null=True,
        on_delete=models.SET_NULL,
        related_name="source_event",
    )
    anime_play = models.OneToOneField(
        "app.Anime", null=True, on_delete=models.SET_NULL, related_name="source_event"
    )
    original_play_id = models.BigIntegerField(null=True)
    deleted_at = models.DateTimeField(null=True)

    class Meta:
        """Upstream IDs have meaning only within their original issuing account."""

        constraints = [
            models.UniqueConstraint(
                fields=["user", "provider", "account_key", "server_key", "event_id"],
                condition=~models.Q(event_id=""),
                name="source_playback_event_once",
            ),
            models.UniqueConstraint(
                fields=["user", "provider", "account_key", "server_key", "delivery_id"],
                condition=~models.Q(delivery_id=""),
                name="source_playback_delivery_once",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "provider", "account_key", "server_key", "status"],
                name="source_playback_pending_idx",
            ),
            models.Index(
                fields=["candidate_provider", "candidate_series", "status"],
                name="source_playback_candidate_idx",
            ),
        ]

    def __str__(self):
        """Describe one retained delivery without displaying server identifiers."""
        return f"{self.provider} playback event {self.pk} ({self.status})"


class PlaybackReferenceDecision(models.Model):
    """Preserve a viewer's explicit change to a server record's destination."""

    IMMUTABLE_ITEM_FIELDS = frozenset({"target_item"})

    reference = models.ForeignKey(ExternalReference, on_delete=models.CASCADE)
    status = models.CharField(max_length=20)
    target_item = models.ForeignKey("app.Item", null=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        """Describe the owner's decision without exposing their source data."""
        return f"Playback binding {self.reference_id} ({self.status})"


class RestoredPlaybackObservation(models.Model):
    """A private archive receipt, never used to claim an authenticated delivery."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, db_index=False
    )
    media_type = models.CharField(max_length=10)
    digest = models.CharField(max_length=64)
    data = models.JSONField()
    source_identity = models.ForeignKey("app.FloppyIdentity", null=True, on_delete=models.SET_NULL)

    class Meta:
        """Import an identical archive receipt at most once per viewer."""

        constraints = [
            models.UniqueConstraint(fields=["user", "digest"], name="restored_user_playback_observation")
        ]

    def __str__(self):
        """Describe the archived receipt without exposing an external identifier."""
        return f"Restored {self.media_type} observation {self.pk}"


class UnresolvedExternalReference(models.Model):
    """An external id that could not be resolved, deduplicated by occurrence.

    Holds enough to explain the problem and nothing that could carry a secret:
    a namespace, a value, a reason, and the media shape it claimed to be.
    """

    binding = models.ForeignKey(
        SyncBinding,
        on_delete=models.CASCADE,
        related_name="unresolved_references",
    )
    namespace = models.CharField(max_length=32)
    value = models.CharField(max_length=255)
    reason_code = models.CharField(max_length=32, choices=UnresolvedReferenceReason)
    context = models.JSONField(default=dict, encoder=DjangoJSONEncoder)

    occurrence_count = models.PositiveIntegerField(default=1)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Model options."""

        verbose_name = "Unresolved external reference"
        verbose_name_plural = "Unresolved external references"
        ordering = ["-last_seen_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["binding", "namespace", "value", "reason_code"],
                name="unique_unresolved_external_reference",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"UnresolvedExternalReference({self.namespace}:{self.value})"


class OutboundDeliveryStatus(models.TextChoices):
    """Lifecycle of one outbound state write."""

    PENDING = "pending", "Pending"
    IN_FLIGHT = "in_flight", "In flight"
    DELIVERED = "delivered", "Delivered"
    FAILED = "failed", "Failed"
    SUPERSEDED = "superseded", "Superseded"
    SKIPPED = "skipped", "Skipped"


class OutboundStateDelivery(models.Model):
    """A durable intent to tell one provider about one state revision.

    Written in the same transaction as the change that caused it, so a crash
    between "we changed state" and "we told them" is impossible: either both
    rows exist or neither does. The Celery kick that follows is an optimisation,
    and a sweeper picks up anything a lost kick dropped, so correctness never
    depends on the broker being up.
    """

    binding = models.ForeignKey(
        SyncBinding,
        on_delete=models.CASCADE,
        related_name="deliveries",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="state_deliveries",
    )
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="state_deliveries",
    )
    change = models.ForeignKey(
        "app.WatchStateChange",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="deliveries",
    )

    # The revision this write is trying to make true remotely, and the digest
    # that revision describes. Both are needed: the revision orders the write,
    # the digest is what a read-back is compared against.
    target_revision = models.PositiveIntegerField(default=0)
    operation = models.CharField(
        max_length=16,
        default="watched",
        choices=[
            ("watched", "Watched"),
            ("rating", "Rating"),
            ("play", "Play"),
            ("status", "Status"),
            ("play_remove", "Play removal"),
        ],
    )
    rating = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    # Operation-specific values that need no column of their own: a play's
    # watch time, a status name.
    payload = models.JSONField(default=dict, blank=True)
    target_digest = models.CharField(max_length=64, blank=True, default="")
    intent = models.BooleanField(
        default=True,
        help_text="True to mark played remotely, False to mark unplayed.",
    )

    status = models.CharField(
        max_length=16,
        choices=OutboundDeliveryStatus,
        default=OutboundDeliveryStatus.PENDING.value,
    )
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    # When the current attempt started. A row still in flight long after this
    # belongs to a worker that died, and is put back in the queue.
    claimed_at = models.DateTimeField(null=True, blank=True)
    last_error_message = models.TextField(blank=True, default="")

    client_event_id = models.CharField(max_length=255, blank=True, default="")
    correlation_id = models.UUIDField(null=True, blank=True, db_index=True)
    # A fresh read of provider state taken *after* the write returned, not the
    # value we intended to write. This is what makes echo detection independent
    # of any timeout.
    readback_digest = models.CharField(max_length=64, blank=True, default="")
    echo_seen_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Model options."""

        verbose_name = "Outbound state delivery"
        verbose_name_plural = "Outbound state deliveries"
        ordering = ["binding", "item", "target_revision"]
        constraints = [
            models.UniqueConstraint(
                fields=["binding", "item", "operation", "target_revision"],
                name="unique_delivery_per_revision",
            ),
            # Serialization primitive: at most one write per (destination, item)
            # can be in flight, enforced by the database rather than by a lock
            # that a crashed worker could hold forever.
            models.UniqueConstraint(
                fields=["binding", "item", "operation"],
                condition=models.Q(status="in_flight"),
                name="unique_inflight_delivery_per_item",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "next_attempt_at"]),
            models.Index(fields=["binding", "status"]),
        ]

    def __str__(self):
        """Readable representation."""
        return f"OutboundStateDelivery({self.binding_id}, item={self.item_id})"


class RatingSyncEdit(models.Model):
    """Latest explicit edit, including clears whose rating-only row was deleted."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    item = models.ForeignKey("app.Item", on_delete=models.CASCADE)
    score = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    edited_at = models.DateTimeField(default=timezone.now)

    class Meta:
        """One latest explicit edit per user and item."""

        constraints = [
            models.UniqueConstraint(
                fields=["user", "item"], name="unique_rating_sync_edit"
            )
        ]

    def __str__(self):
        """Identify the edit without loading its related rows."""
        return f"RatingSyncEdit(user={self.user_id}, item={self.item_id})"


class RatingSyncBaseline(models.Model):
    """The rating a provider and Floppy last agreed on for one item.

    Comparing each side with this says which one changed. Without it a
    difference cannot be told from a disagreement, so it is left to the user.
    """

    binding = models.ForeignKey(
        SyncBinding, on_delete=models.CASCADE, related_name="rating_baselines"
    )
    item = models.ForeignKey("app.Item", on_delete=models.CASCADE)
    # Agreed score in the provider's scale; null means both sides were unrated.
    score = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    # False while the two sides have only ever disagreed.
    synced = models.BooleanField(default=False)
    conflict = models.BooleanField(default=False)
    remote_score = models.DecimalField(
        max_digits=3, decimal_places=1, null=True, blank=True
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """One baseline per connected profile and item."""

        constraints = [
            models.UniqueConstraint(
                fields=["binding", "item"], name="unique_rating_sync_baseline"
            )
        ]

    def __str__(self):
        """Identify the baseline without loading its related rows."""
        return f"RatingSyncBaseline(binding={self.binding_id}, item={self.item_id})"


class RatingAccount(models.Model):
    """A login used only to sync ratings, for services with no other account."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="rating_accounts",
    )
    provider = models.CharField(max_length=32, choices=SyncClientKind)
    account_id = models.CharField(max_length=255, blank=True, default="")
    username = models.CharField(max_length=255, blank=True, default="")
    # Encrypted JSON of whatever the service needs; see rating_services.
    secret = models.TextField(blank=True, default="")
    # A two-step login that is waiting for the user's approval.
    pending = models.BooleanField(default=False)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_failed_at = models.DateTimeField(null=True, blank=True)
    failure_count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """One login per user and service."""

        constraints = [
            models.UniqueConstraint(
                fields=["user", "provider"], name="unique_rating_account"
            )
        ]

    def __str__(self):
        """Identify the login without exposing a credential."""
        return f"RatingAccount({self.provider}, {self.user_id})"


class TMDbAccount(models.Model):
    """Personal TMDb authorization, separate from metadata API credentials."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tmdb_account"
    )
    account_id = models.CharField(max_length=64)
    username = models.CharField(max_length=255, blank=True)
    session_id = models.TextField(help_text="Encrypted TMDb session ID")
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_failed_at = models.DateTimeField(null=True, blank=True)
    failure_count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        """Readable identity without exposing the session credential."""
        return f"TMDbAccount({self.username})"


class DeviceLoginAccount(models.Model):
    """A login made with a device code, for a service Floppy sends state to.

    The tokens are only valid for the application key they were issued to, so
    the key is kept alongside them: changing the key in Settings must not break
    a connection that is already working. A connection starts as a pending
    device-flow approval (``device_code`` set) and becomes usable once the
    service returns tokens. Each destination adds its own ``user`` link and
    anything particular to that service.
    """

    # Names this connection's binding. A reconnect mints a new one and the old
    # binding is stopped.
    profile_key = models.CharField(max_length=64)
    client_id = models.CharField(max_length=255)
    username = models.CharField(max_length=255, blank=True, default="")
    access_token = models.TextField(blank=True, default="", help_text="Encrypted")
    refresh_token = models.TextField(blank=True, default="", help_text="Encrypted")
    access_expires_at = models.DateTimeField(null=True, blank=True)

    # A device-flow approval that has been started and not yet completed.
    device_code = models.TextField(blank=True, default="", help_text="Encrypted")
    user_code = models.CharField(max_length=64, blank=True, default="")
    verification_url = models.URLField(blank=True, default="")
    device_interval = models.PositiveIntegerField(default=5)
    device_expires_at = models.DateTimeField(null=True, blank=True)

    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_failed_at = models.DateTimeField(null=True, blank=True)
    failure_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        abstract = True

    def __str__(self):
        """Readable identity without exposing a credential."""
        return f"{type(self).__name__}({self.user_id})"

    @property
    def is_connected(self):
        """Return whether tokens exist and the service has not rejected them."""
        return bool(self.refresh_token and not self.connection_broken)

    @property
    def is_pending(self):
        """Return whether a device-flow approval is waiting on the user."""
        return bool(self.device_code and not self.refresh_token)


class WeTrakrAccount(DeviceLoginAccount):
    """A WeTrakr login made with the user's own application key."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="wetrakr_account",
    )
    # WeTrakr's last-activity time at the last complete import. Scheduled
    # imports read only what changed after it.
    import_cursor = models.DateTimeField(null=True, blank=True)


class SimklAccount(DeviceLoginAccount):
    """A SIMKL login that lets Floppy send plays to the user's SIMKL history.

    This is separate from the import connection, which only reads. A device
    login asks for ``media:read media:write`` and needs no client secret.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="simkl_account",
    )
    # The scope SIMKL actually granted. An unrecognised scope is quietly
    # downgraded to read-only, so this is checked before anything is sent.
    scope = models.CharField(max_length=255, blank=True, default="")
    # SIMKL has no "no date". When on, a play without a date is sent with its
    # "I don't remember" date instead of being left out.
    send_undated = models.BooleanField(default=False)


class EmbyAccount(models.Model):
    """Store Emby connection settings for a user.

    Emby currently authenticates its webhook off the account token in the URL,
    which is enough to receive playback but not to read library state or write
    anything back. A real connection is what lets reconciliation notice a manual
    change — most providers have no event for "user ticked watched", so the only
    way to find out is to look.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="emby_account",
    )
    base_url = models.URLField(help_text="Emby server URL")
    api_key = models.TextField(help_text="Encrypted Emby API key")
    emby_user_id = models.CharField(max_length=255, blank=True, default="")
    emby_username = models.CharField(max_length=255, blank=True, default="")
    server_id = models.CharField(max_length=255, blank=True, default="")

    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Emby account"
        verbose_name_plural = "Emby accounts"

    def __str__(self):
        """Readable representation."""
        return f"EmbyAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return whether the connection is usable."""
        return bool(self.base_url and self.api_key and not self.connection_broken)


class KodiAccount(models.Model):
    """Store Kodi JSON-RPC connection settings for a user.

    Kodi identifies media by *local library id*, not by a provider id, so
    nothing can be written to it without first resolving identity through its
    library. That is what this connection is for; the webhook alone cannot do it.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="kodi_account",
    )
    base_url = models.URLField(help_text="Kodi JSON-RPC endpoint URL")
    username = models.CharField(max_length=255, blank=True, default="")
    password = models.TextField(
        blank=True,
        default="",
        help_text="Encrypted Kodi JSON-RPC password",
    )
    instance_uuid = models.CharField(max_length=255, blank=True, default="")

    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Kodi account"
        verbose_name_plural = "Kodi accounts"

    def __str__(self):
        """Readable representation."""
        return f"KodiAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return whether the connection is usable."""
        return bool(self.base_url and not self.connection_broken)


class TautulliAccount(models.Model):
    """Store one user's Tautulli server and which Plex user on it they are."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tautulli_account",
    )
    base_url = models.URLField(max_length=500, help_text="Tautulli server URL")
    api_key = models.TextField(help_text="Encrypted Tautulli API key")
    server_id = models.CharField(
        max_length=255,
        help_text="Plex server identity Tautulli reports (pms_identifier)",
    )
    server_name = models.CharField(max_length=255, blank=True, default="")
    version = models.CharField(max_length=50, blank=True, default="")
    users = models.JSONField(
        default=list,
        blank=True,
        help_text="Plex users Tautulli knows, as [{id, name}], for the picker",
    )
    # Blank until the user picks; nothing is imported before that.
    tautulli_user_id = models.CharField(max_length=64, blank=True, default="")
    tautulli_username = models.CharField(max_length=255, blank=True, default="")
    # Authenticates the webhook only: not the API key, not the account token.
    webhook_token = models.CharField(max_length=64, unique=True)
    webhook_received_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    history_synced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Start of the last complete sync; empty means import everything",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "Tautulli account"
        verbose_name_plural = "Tautulli accounts"

    def __str__(self):
        """Readable representation."""
        return f"TautulliAccount({self.user.username}, {self.base_url})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.base_url and self.api_key) and not self.connection_broken


class TautulliImportedPlay(models.Model):
    """Remember a Tautulli session that has been handled.

    Outlives the play itself, so a play the user deletes is not re-imported.
    Disconnecting removes these.
    """

    account = models.ForeignKey(
        TautulliAccount,
        on_delete=models.CASCADE,
        related_name="imported_plays",
    )
    key = models.CharField(
        max_length=255,
        help_text="'<plex server>:<reference_id>:<rating_key>'",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options."""

        constraints = [
            models.UniqueConstraint(
                fields=["account", "key"],
                name="integrations_tautulliimportedplay_unique_account_key",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"TautulliImportedPlay({self.account_id}, {self.key})"


class YouTubeAccount(models.Model):
    """Store one user's signed-in YouTube session for history sync."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="youtube_account",
    )
    cookies = models.TextField(help_text="Encrypted YouTube session cookies")
    account_key = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="Digest of the YouTube account, to notice a different one",
    )
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    failure_count = models.PositiveIntegerField(default=0)
    last_failed_at = models.DateTimeField(null=True, blank=True)
    retry_after = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Scheduled syncs wait until then after a failure",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    synced_through = models.DateField(
        null=True,
        blank=True,
        help_text="Day of the last complete sync of the recent history",
    )
    backfill_active = models.BooleanField(default=False)
    backfill_until = models.DateField(
        null=True,
        blank=True,
        help_text="Stop the backfill here; empty means all of the history",
    )
    backfill_cursor = models.TextField(
        blank=True,
        default="",
        help_text="YouTube's token for the next older page",
    )
    send_history = models.BooleanField(
        default=False,
        help_text="Send new TubeHaus viewing to this account's watch history",
    )
    send_since = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Only viewing that started after this is sent",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "YouTube account"
        verbose_name_plural = "YouTube accounts"

    def __str__(self):
        """Readable representation."""
        return f"YouTubeAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the saved session is believed to work."""
        return bool(self.cookies) and not self.connection_broken


class TubeHausWatchLaterSync(models.Model):
    """A user's opt-in Watch Later sync and the entries it has managed."""

    destination = models.OneToOneField(
        TubeHausAccount, on_delete=models.CASCADE, related_name="watch_later_sync",
    )
    source = models.ForeignKey(YouTubeAccount, on_delete=models.CASCADE)
    account_key = models.CharField(max_length=64)
    enabled = models.BooleanField(default=False)
    # The last successful writes and YouTube entries that TubeHaus controls.
    managed = models.JSONField(default=list, blank=True)
    ignored = models.JSONField(default=list, blank=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_error_message = models.TextField(blank=True, default="")
    failure_count = models.PositiveIntegerField(default=0)
    retry_after = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        """Identify the Watch Later configuration by its destination."""
        return f"TubeHausWatchLaterSync({self.destination_id})"


class YouTubeHistoryExport(models.Model):
    """One video and day to write to YouTube watch history, and how it went."""

    class Status(models.TextChoices):
        """Where the delivery stands."""

        WAITING = "waiting", "Not watched long enough yet"
        PENDING = "pending", "Waiting to be sent"
        SENT = "sent", "Sent, not yet seen in the history"
        RECORDED = "recorded", "Seen in the history"
        ALREADY_THERE = "already_there", "YouTube already had it"
        UNCONFIRMED = "unconfirmed", "Sent, never seen in the history"
        FAILED = "failed", "Gave up"

    account = models.ForeignKey(
        YouTubeAccount,
        on_delete=models.CASCADE,
        related_name="exports",
    )
    video_id = models.CharField(max_length=11)
    day = models.DateField()
    status = models.CharField(max_length=16, choices=Status.choices)
    watched_seconds = models.PositiveIntegerField(default=0)
    position_seconds = models.PositiveIntegerField(default=0)
    attempts = models.PositiveSmallIntegerField(default=0)
    detail = models.CharField(max_length=255, blank=True, default="")
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """One delivery per video and day."""

        constraints = [
            models.UniqueConstraint(
                fields=["account", "video_id", "day"],
                name="integrations_youtube_export_once",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"YouTubeHistoryExport({self.video_id}, {self.day}, {self.status})"


class YouTubeSeenPlay(models.Model):
    """Remember a video day the history sync has delivered.

    Outlives the play, so a play the user deletes is not brought back.
    Disconnecting removes these.
    """

    account = models.ForeignKey(
        YouTubeAccount,
        on_delete=models.CASCADE,
        related_name="seen_plays",
    )
    key = models.CharField(max_length=64, help_text="'<video id>:<day>'")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model options."""

        constraints = [
            models.UniqueConstraint(
                fields=["account", "key"],
                name="integrations_youtubeseenplay_unique_account_key",
            ),
        ]

    def __str__(self):
        """Readable representation."""
        return f"YouTubeSeenPlay({self.account_id}, {self.key})"


class MangaBakaAccount(models.Model):
    """Store a user's MangaBaka token and sync state."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mangabaka_account",
    )
    api_token = models.TextField(help_text="Encrypted MangaBaka Personal Access Token")
    last_sync_at = models.DateTimeField(null=True, blank=True)
    connection_broken = models.BooleanField(default=False)
    last_error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model options."""

        verbose_name = "MangaBaka account"
        verbose_name_plural = "MangaBaka accounts"

    def __str__(self):
        """Readable representation."""
        return f"MangaBakaAccount({self.user.username})"

    @property
    def is_connected(self):
        """Return True when the account appears connected."""
        return bool(self.api_token) and not self.connection_broken
