import html
import logging
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from app import live_playback
from app.log_safety import mapping_keys, presence_map
from app.models import (
    TV,
    CollectionEntry,
    Episode,
    Item,
    ItemProviderLink,
    MediaTypes,
    Movie,
    Sources,
)
from app.providers import services
from app.services import metadata_resolution
from app.services.completion import select_preferred_activity_entry
from app.services.episode_evidence import (
    lock_episode_series,
    provider_manifests,
    record_server_observation,
)
from app.services.episode_matching import catalogue_for_episode
from app.services.episode_scores import set_episode_score, tracked_episode_plays
from app.services.sync_lock import state_transaction
from app.services.unwatch import retract_movie_watch
from app.services.watch_state import effective_state
from integrations import external_references
from integrations.imports.helpers import (
    MediaImportError,
    decrypt_or_raise,
    find_item_across_buckets,
)
from integrations.jellyfin_client import JellyfinClient, JellyfinClientError
from integrations.jellyfin_collection import (
    added_to_jellyfin,
    connection_key,
    jellyfin_links_remain,
    leave_former_titles,
    normalize_jellyfin_id,
    release_jellyfin_version,
    sibling_keys,
    title_is_locked,
)
from integrations.models import CollectionSourceState
from integrations.source_sync import (
    JELLYFIN_COPY_SOURCES,
    remove_collection_source_state,
    set_source_page,
    upsert_collection_source_state,
)

from .base import BaseWebhookProcessor

logger = logging.getLogger(__name__)

JELLYFIN_EVENT_MAP = {
    "Play": "media.play",
    "Pause": "media.pause",
    "Stop": "media.stop",
}
# ItemRemoved is the unofficial Webhooks plugin's name for ItemDeleted.
JELLYFIN_COLLECTION_EVENTS = {"ItemAdded", "ItemDeleted", "ItemRemoved"}
JELLYFIN_COLLECTION_SOURCE = "jellyfin"
JELLYFIN_RATING_EVENT = "UserDataSaved"
JELLYFIN_RATING_MAX = 10
# UserDataSaved fires for every progress save, playback end and our own
# watched-state push; only this reason is the user clicking the checkmark.
JELLYFIN_TOGGLE_PLAYED_REASON = "TogglePlayed"
JELLYFIN_MANUAL_MARK_EVENTS = {"MarkPlayed", "MarkUnplayed"}
# Set while UserDataSaved events arrive without SaveReason, i.e. from the
# template before #1250; the Integrations page tells the user to re-copy it.
JELLYFIN_TEMPLATE_OUTDATED_KEY = "jellyfin_template_outdated:{user_id}"
JELLYFIN_TEMPLATE_OUTDATED_TTL = 30 * 24 * 60 * 60
# Set while episode library events arrive without SeriesId (#2108), i.e. from
# a template that predates the field.
JELLYFIN_SERIES_ID_MISSING_KEY = "jellyfin_series_id_missing:{user_id}"
# Set while episode playback events arrive without IndexNumberEnd (#2016), i.e.
# from a template that only marks the first episode of a merged file.
JELLYFIN_EPISODE_END_MISSING_KEY = "jellyfin_episode_end_missing:{user_id}"
# The blank copy an ItemAdded made, for a retry or redelivery of that event.
# Kept longer than the redelivery window (docs/architecture/webhook-delivery.md).
JELLYFIN_PLACEHOLDER_KEY = "jellyfin_placeholder:{user_id}:{event_id}:{item_id}"
JELLYFIN_PLACEHOLDER_TTL = 2 * 60 * 60


def jellyfin_template_outdated(user_id) -> bool:
    """Return whether this user's Jellyfin webhook uses the old template."""
    return bool(
        cache.get(JELLYFIN_TEMPLATE_OUTDATED_KEY.format(user_id=user_id))
        or cache.get(JELLYFIN_SERIES_ID_MISSING_KEY.format(user_id=user_id))
        or cache.get(JELLYFIN_EPISODE_END_MISSING_KEY.format(user_id=user_id)),
    )


def _note_series_id(jellyfin_item, user_id):
    key = JELLYFIN_SERIES_ID_MISSING_KEY.format(user_id=user_id)
    if jellyfin_item.get("SeriesId"):
        cache.delete(key)
    else:
        cache.set(key, True, JELLYFIN_TEMPLATE_OUTDATED_TTL)


def _note_episode_end(payload, user_id):
    item = payload.get("Item")
    if not isinstance(item, dict) or item.get("Type") != "Episode":
        return
    key = JELLYFIN_EPISODE_END_MISSING_KEY.format(user_id=user_id)
    if "IndexNumberEnd" in item:
        cache.delete(key)
    else:
        cache.set(key, True, JELLYFIN_TEMPLATE_OUTDATED_TTL)


def _note_template_version(payload, user_id):
    key = JELLYFIN_TEMPLATE_OUTDATED_KEY.format(user_id=user_id)
    if "SaveReason" in payload:
        cache.delete(key)
    else:
        cache.set(key, True, JELLYFIN_TEMPLATE_OUTDATED_TTL)


def _match_profile(accounts, payload):
    """Return the one connection whose Jellyfin user sent the event, else None."""

    def plain(value):
        return str(value or "").replace("-", "").strip().lower()

    user_id = plain(payload.get("UserId"))
    if not user_id:
        return None
    matches = [a for a in accounts if plain(a.jellyfin_user_id) == user_id]
    return matches[0] if len(matches) == 1 else None


def attribute_connection(user, payload):
    """Return ``(account, ambiguous)`` for the server a webhook event came from.

    The receiver URL names only the Floppy user, so the server is read from the
    payload's ``ServerId``. Two connections can share a server (one per Jellyfin
    profile), so when several match, the payload's ``UserId`` picks the profile.
    A payload without a server is attributed only when the user has a single
    connection; with several it is ambiguous, and writing it to a guessed
    server or profile would corrupt that connection's link and ownership state.
    """
    accounts = list(user.jellyfin_accounts.order_by("id"))
    server_id = str(payload.get("ServerId") or "").strip()
    if server_id:
        matches = [account for account in accounts if account.server_id == server_id]
        if len(matches) == 1:
            account = matches[0]
            if (
                payload.get("UserId")
                and account.jellyfin_user_id
                and not _match_profile(matches, payload)
            ):
                return None, True
            return account, False
        if len(matches) > 1:
            account = _match_profile(matches, payload)
            return account, account is None
    if len(accounts) <= 1 and not server_id:
        return (accounts[0] if accounts else None), False
    if len(accounts) == 1:
        # The one connection predates server ids (never learned its own), so an
        # event naming a server cannot be proven foreign.
        return (accounts[0], False) if not accounts[0].server_id else (None, True)
    return None, bool(accounts)


def source_instance_ids(user, account):
    """Return ``(collection_instance_id, page_instance_id)`` for a connection.

    The oldest connection keeps the unscoped keys (None and 0) its rows were
    stored under before multiple connections, so nothing is rewritten.
    """
    if account is None:
        return None, 0
    oldest = user.jellyfin_accounts.order_by("id").values_list("id", flat=True).first()
    if account.id == oldest:
        return None, 0
    return account.id, account.id


def _can_call_back(account):
    """Whether Floppy can read items from this connection's server."""
    return bool(
        account is not None
        and account.base_url
        and account.api_key
        and account.jellyfin_user_id
    )


def record_jellyfin_ownership(user, item, collection_instance_id):
    """Record that this connection has ``item``.

    Returns the id of the blank copy this call created, or None when the title
    already had a copy. ``ItemAdded`` and the library import both go through
    here, so they agree on what a new copy is.
    """
    had_copy = CollectionEntry.objects.filter(user=user, item=item).exists()
    entry = upsert_collection_source_state(
        user=user,
        item=item,
        source=JELLYFIN_COLLECTION_SOURCE,
        source_instance_id=collection_instance_id,
    )
    return None if had_copy or entry is None else entry.pk


def release_connection_sources(user, account):
    """Drop a connection's stored collection and page records before it is removed.

    The oldest connection owns the unscoped keys (None and 0), so removing it
    hands those keys to the next oldest. Without this, that connection's own
    records (stored under its id) would be orphaned and the removed server's
    records would be read as the survivor's. A lone connection is left as is,
    as before, so reconnecting the same server keeps its data. The removed
    connection's copies stay in the collection, only their links go: the next
    server matches them like any other copy.
    """
    from app.models import CollectionEntrySource
    from integrations.models import CollectionSourceState, SourcePage

    links = CollectionEntrySource.objects.filter(
        user=user,
        source__in=JELLYFIN_COPY_SOURCES,
    )
    collection_id, page_id = source_instance_ids(user, account)
    # Even for a lone connection: a link to a server that is gone would keep
    # its copy from being matched by the next one.
    links.filter(
        source_record_id__startswith=f"{connection_key(collection_id)}:",
    ).delete()
    others = list(user.jellyfin_accounts.exclude(pk=account.pk).order_by("id"))
    if not others:
        return
    states = CollectionSourceState.objects.filter(
        user=user,
        source=JELLYFIN_COLLECTION_SOURCE,
    )
    pages = SourcePage.objects.filter(user=user, source=JELLYFIN_COLLECTION_SOURCE)
    states.filter(source_instance_id=collection_id).delete()
    pages.filter(source_instance_id=page_id).delete()
    oldest_id = user.jellyfin_accounts.order_by("id").values_list("id", flat=True).first()
    if account.id == oldest_id:
        heir = others[0]
        states.filter(source_instance_id=heir.id).update(source_instance_id=None)
        pages.filter(source_instance_id=heir.id).update(source_instance_id=0)
        heir_prefix = f"{connection_key(heir.id)}:"
        for link in links.filter(source_record_id__startswith=heir_prefix):
            version_id = link.source_record_id.removeprefix(heir_prefix)
            link.source_record_id = f"{connection_key(None)}:{version_id}"
            link.save(update_fields=["source_record_id", "updated_at"])


def _decode_item_titles(payload):
    """Undo the HTML escaping the Jellyfin template's ``{{Name}}`` applies.

    Handlebars escapes the double-brace values (é arrives as ``&#233;``), and
    the JSON template cannot use raw ``{{{Name}}}`` because a quote in a title
    would break the JSON.
    """
    item = payload.get("Item")
    if not isinstance(item, dict):
        return payload
    decoded = {
        key: html.unescape(item[key])
        for key in ("Name", "SeriesName")
        if isinstance(item.get(key), str)
    }
    return {**payload, "Item": {**item, **decoded}}


def _ticks_to_seconds(ticks) -> int | None:
    """Convert Jellyfin 100-nanosecond ticks to whole seconds."""
    if ticks is None or isinstance(ticks, bool):
        return None
    if isinstance(ticks, float) and not ticks.is_integer():
        return None
    try:
        ticks = int(ticks)
    except (TypeError, ValueError):
        return None
    if ticks < 0:
        return None
    return ticks // 10_000_000


class JellyfinWebhookProcessor(BaseWebhookProcessor):
    """Processor for Jellyfin webhook events."""

    SOURCE_LABEL = "jellyfin"
    TV_IDS_ARE_EPISODE_LEVEL = True

    MEDIA_TYPE_MAPPING = {
        **BaseWebhookProcessor.MEDIA_TYPE_MAPPING,
        "Series": MediaTypes.TV.value,
    }

    def process_payload(self, payload, user):
        """Process the incoming Jellyfin webhook payload."""
        payload = _decode_item_titles(payload)
        logger.debug(
            "Processing Jellyfin webhook payload keys=%s item_keys=%s",
            mapping_keys(payload),
            mapping_keys(payload.get("Item")),
        )

        event_type = payload.get("Event")
        if not self._is_supported_event(event_type, user):
            logger.debug("Ignoring Jellyfin webhook event type: %s", event_type)
            return

        ids = self._extract_external_ids(payload)
        logger.info(
            "Extracted Jellyfin ID presence from payload: %s",
            presence_map(ids, ("tmdb_id", "imdb_id", "tvdb_id")),
        )

        if event_type in JELLYFIN_COLLECTION_EVENTS:
            self._process_collection_event(event_type, payload, user, ids)
            return

        if event_type == JELLYFIN_RATING_EVENT:
            _note_template_version(payload, user.id)
            self._process_rating(payload, user, ids)
            mark_event = self._manual_mark_event(payload, user)
            if mark_event is None:
                return
            payload = {**payload, "Event": mark_event}
            event_type = mark_event

        if event_type in JELLYFIN_EVENT_MAP:
            _note_episode_end(payload, user.id)

        # Update live playback state (before media tracking)
        account, _ = attribute_connection(user, payload)
        item = payload.get("Item") or {}
        scope = None
        if (
            account
            and account.is_connected
            and account.server_id
            and account.server_id == payload.get("ServerId")
            and _match_profile([account], payload)
        ):
            scope = account.server_id, account.jellyfin_user_id
        identity = ("item_id", item["Id"]) if item.get("Id") else None
        media_type = str(item.get("Type") or "").lower()
        reference = self._stored_playback_reference(user, payload, scope, identity, media_type)
        target = external_references.reference_target(reference)
        blocked = reference and reference.review_status != "resolved" and target is None

        playback_media_type = self._get_live_playback_media_type(payload)
        playback_context = None if blocked else self._update_live_playback_state(
            payload,
            user,
            ids,
            playback_media_type,
            target=target,
        )

        position_seconds, duration_seconds = self._get_playback_progress(payload)
        if not self._should_record(
            "mark" if self._is_manual_mark(payload) else JELLYFIN_EVENT_MAP[event_type],
            played=self._is_played(payload),
            position_seconds=position_seconds,
            duration_seconds=duration_seconds,
        ):
            return

        if not self._retain_playback(
            user,
            payload,
            scope,
            identity,
            media_type,
        ) or blocked:
            return
        if target is None and not any(ids.values()):
            logger.warning(
                "Ignoring Jellyfin webhook call because no ID was found.",
            )
            return

        if target:
            processed_item = self._process_stored_playback(reference, target, payload, user)
        else:
            processed_item = self._process_media(payload, user, ids)
            self._remember_playback_target(user, payload, scope, identity, media_type, processed_item)
        if processed_item and processed_item.media_type == MediaTypes.EPISODE.value:
            self._record_episode_report(user, processed_item, account, payload, ids)
        if event_type == "Stop" and processed_item and playback_context:
            live_playback.store_playback_progress(
                user.id,
                item=processed_item,
                **playback_context,
            )

    def _handle_movie(self, media_id, payload, user):
        """Apply a movie toggle and remember an attributable unplayed mark."""
        if not self._is_unplayed(payload):
            item = super()._handle_movie(media_id, payload, user)
            self._clear_unplayed_mark(user, item, payload)
            return item

        item = Item.objects.filter(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
        ).first()
        if item is not None:
            self._unplay_movie(user, item, payload)
        return None

    def _apply_stored_movie(self, user, movie_item, payload):
        if self._is_unplayed(payload):
            self._unplay_movie(user, movie_item, payload)
            return None
        item = super()._apply_stored_movie(user, movie_item, payload)
        self._clear_unplayed_mark(user, item, payload)
        return item

    def _clear_unplayed_mark(self, user, item, payload):
        if item is None or payload["Event"] != "MarkPlayed":
            return
        account, _ = attribute_connection(user, payload)
        if account is not None:
            with state_transaction(user.pk):
                account.movie_unplayed_marks.filter(watch_state__item=item).delete()

    def _unplay_movie(self, user, item, payload):
        account, _ = attribute_connection(user, payload)
        with state_transaction(user.pk):
            before = effective_state(user, item)
            event_ts = getattr(self, "_event_ts", None)
            if (
                event_ts is not None
                and before is not None
                and before.last_watched_at is not None
                and before.last_watched_at.timestamp() > event_ts
            ):
                # A redelivered toggle must not override a later local watch.
                return
            if (
                account is not None
                and before is not None
                and account.current_movie_unplayed_marks()
                .filter(watch_state=before)
                .exists()
            ):
                return

            result = retract_movie_watch(user, item)
            state = effective_state(user, item) if result.rows_reverted else before
            if account is not None and state is not None:
                account.movie_unplayed_marks.update_or_create(
                    watch_state=state,
                    defaults={"local_state_at": state.updated_at},
                )

        logger.info(
            "Processed Jellyfin movie unplay: %s (rows reverted=%s, plays kept=%s)",
            item.media_id,
            result.rows_reverted,
            result.preserved_plays,
        )

    def _is_supported_event(self, event_type, user=None):
        if event_type in (
            "Play",
            "Pause",
            "Stop",
            *JELLYFIN_COLLECTION_EVENTS,
            JELLYFIN_RATING_EVENT,
        ):
            return True

        if user is None:
            return False

        if event_type == "MarkPlayed":
            return user.jellyfin_mark_played_enabled

        if event_type == "MarkUnplayed":
            return user.jellyfin_mark_unplayed_enabled

        return False

    def _is_played(self, payload):
        event_type = payload.get("Event")
        if event_type == "MarkPlayed":
            return True

        if event_type in ("MarkUnplayed", "Play", "Pause"):
            return False

        if event_type == "Stop":
            position_seconds, duration_seconds = self._get_playback_progress(payload)
            if position_seconds is not None and duration_seconds is not None:
                return position_seconds * 5 >= duration_seconds * 4

        item = payload.get("Item") or {}
        if not isinstance(item, dict):
            item = {}
        user_data = item.get("UserData") or {}
        if not isinstance(user_data, dict):
            user_data = {}
        played = user_data.get("Played")
        return played if isinstance(played, bool) else False

    def _playback_rating_key(self, payload):
        item = payload.get("Item") or {}
        return str(item.get("Id") or "").strip() or None

    def _is_unplayed(self, payload):
        return payload["Event"] == "MarkUnplayed"

    def _is_manual_mark(self, payload):
        return payload.get("Event") in JELLYFIN_MANUAL_MARK_EVENTS

    def _manual_mark_event(self, payload, user):
        """Map a UserDataSaved checkmark toggle to MarkPlayed/MarkUnplayed.

        Returns None for every other save reason (progress, playback end,
        ratings) and for templates that do not send SaveReason, so those
        keep leaving watch state alone.
        """
        if payload.get("SaveReason") != JELLYFIN_TOGGLE_PLAYED_REASON:
            return None
        item = payload.get("Item") or {}
        user_data = item.get("UserData") if isinstance(item, dict) else None
        played = user_data.get("Played") if isinstance(user_data, dict) else None
        if played is True and user.jellyfin_mark_played_enabled:
            return "MarkPlayed"
        if played is False and user.jellyfin_mark_unplayed_enabled:
            return "MarkUnplayed"
        return None

    def _get_played_at(self, payload):
        """Extract Jellyfin's completion timestamp when a play finished."""
        played_at = super()._get_played_at(payload)
        if played_at or not self._is_played(payload):
            return played_at

        item = payload.get("Item") or {}
        if not isinstance(item, dict):
            item = {}
        user_data = item.get("UserData") or {}
        if not isinstance(user_data, dict):
            user_data = {}
        position_seconds, duration_seconds = self._get_playback_progress(payload)
        if (
            payload.get("Event") == "Stop"
            and position_seconds is not None
            and duration_seconds is not None
            and user_data.get("Played") is not True
        ):
            return None

        raw_timestamp = user_data.get("LastPlayedDate") or payload.get(
            "LastPlayedDate",
        )
        if not raw_timestamp:
            return None

        played_at = parse_datetime(str(raw_timestamp))
        if played_at is None:
            return None
        if timezone.is_naive(played_at):
            played_at = timezone.make_aware(
                played_at,
                timezone.get_current_timezone(),
            )
        return timezone.localtime(played_at)

    def _get_playback_progress(self, payload):
        """Extract a Jellyfin position and positive duration in seconds."""
        item = payload.get("Item") or {}
        if not isinstance(item, dict):
            item = {}
        position_ticks = payload.get("PlaybackPositionTicks")
        if position_ticks is None:
            position_ticks = item.get("PlaybackPositionTicks")

        position_seconds = _ticks_to_seconds(position_ticks)
        duration_seconds = _ticks_to_seconds(item.get("RunTimeTicks"))
        if duration_seconds is not None and duration_seconds <= 0:
            duration_seconds = None
        return position_seconds, duration_seconds

    def _get_media_type(self, payload):
        return self.MEDIA_TYPE_MAPPING.get((payload.get("Item") or {}).get("Type"))

    def _get_media_title(self, payload):
        """Get media title from payload."""
        item = payload.get("Item") or {}
        media_type = self._get_media_type(payload)

        if media_type == MediaTypes.TV.value:
            series_name = item.get("SeriesName") or item.get("Name")
            if item.get("Type") == "Series":
                return series_name

            try:
                season_number = int(item.get("ParentIndexNumber"))
                episode_number = int(item.get("IndexNumber"))
            except (TypeError, ValueError):
                return series_name
            return f"{series_name} S{season_number:02d}E{episode_number:02d}"

        if media_type == MediaTypes.MOVIE.value:
            movie_name = item.get("Name")
            year = item.get("ProductionYear")

            return f"{movie_name} ({year})" if movie_name and year else movie_name

        return None

    def _extract_external_ids(self, payload):
        provider_ids = (payload.get("Item") or {}).get("ProviderIds") or {}
        return {
            "tmdb_id": provider_ids.get("Tmdb"),
            "imdb_id": provider_ids.get("Imdb"),
            "tvdb_id": provider_ids.get("Tvdb"),
        }

    def _process_collection_event(self, event_type, payload, user, ids):
        """Apply a Jellyfin library item event to source-scoped collection state."""
        item_type = (payload.get("Item") or {}).get("Type")
        if item_type not in ("Movie", "Episode"):
            logger.debug(
                "Ignoring Jellyfin collection event for unsupported item type: %s",
                item_type,
            )
            return

        settled_item_ids = set()
        if event_type != "ItemAdded":
            # Before the provider-id gate: a removed item's copies are found
            # by its Jellyfin id alone.
            settled_item_ids = self._release_copies(payload, user)

        if not any(ids.values()):
            logger.warning(
                "Ignoring Jellyfin collection event because no provider ID was found.",
            )
            return

        if item_type == "Episode":
            season_number, episode_number = self._extract_season_episode_from_payload(
                payload,
            )
            if season_number is None or episode_number is None:
                logger.warning(
                    "Ignoring Jellyfin collection event because season/episode "
                    "numbers are invalid.",
                )
                return

        account, ambiguous = attribute_connection(user, payload)
        if ambiguous:
            logger.warning(
                "Ignoring Jellyfin collection event: the server could not be "
                "matched to one of the user's connections.",
            )
            return
        collection_instance_id, page_instance_id = source_instance_ids(user, account)

        item = self._resolve_collection_item(
            payload,
            ids,
            allow_create=event_type == "ItemAdded",
            user=user,
            collection_instance_id=collection_instance_id,
        )
        if item is None:
            logger.info(
                "Could not resolve Jellyfin collection item for event=%s",
                event_type,
            )
            return

        placeholder_id = None
        queue_media_info = queue_version_check = False
        with transaction.atomic():
            if item_type == "Episode":
                if not self._lock_reported_episode(item, ids):
                    return
                self._record_episode_report(user, item, account, payload, ids)
            if event_type == "ItemAdded":
                created_id = record_jellyfin_ownership(
                    user,
                    item,
                    collection_instance_id,
                )
                logger.info("Added %s to Jellyfin collection ownership", item.title)
                placeholder_id = self._placeholder_id(user, item, created_id)
                queue_media_info = True
            elif item.id in settled_item_ids:
                pass
            elif jellyfin_links_remain(
                user=user,
                item=item,
                key=connection_key(collection_instance_id),
            ):
                # Another version or library on this server still has the title.
                logger.info("Kept %s: Jellyfin still has another copy", item.title)
                queue_version_check = True
            else:
                remove_collection_source_state(
                    user=user,
                    item=item,
                    source=JELLYFIN_COLLECTION_SOURCE,
                    source_instance_id=collection_instance_id,
                )
                logger.info("Removed %s from Jellyfin collection ownership", item.title)
                # A copy task is linking this title: check again after it.
                queue_version_check = title_is_locked(user.id, item.id)
        # Queued once the block has committed, so a task sees the copy it reads.
        if queue_media_info:
            self._queue_media_info(payload, user, account, item, placeholder_id)
        if queue_version_check:
            self._queue_version_check(user, account, item)
        self._save_page(event_type, payload, user, item, page_instance_id, account)

    def add_library_movie(self, user, account, jellyfin_item):
        """Record one movie listed by the server, as ``ItemAdded`` would.

        A movie listed under another title than before leaves the former one.
        If this makes its first copy here, that copy takes over the date, else
        it gets the date Jellyfin added the movie.

        Returns ``(item, created_copy_id)``, or None when the movie has no
        provider id that identifies it. Titles are never matched by name.
        """
        payload = {"Item": jellyfin_item}
        ids = self._extract_external_ids(payload)
        if not any(ids.values()):
            return None
        item = self._resolve_collection_movie(payload, ids, allow_create=True)
        if item is None:
            return None
        collection_instance_id, page_instance_id = source_instance_ids(user, account)
        keys = (connection_key(collection_instance_id), *sibling_keys(user, account))
        with transaction.atomic():
            collected_at = leave_former_titles(
                user=user,
                item=item,
                keys=keys,
                jellyfin_item=jellyfin_item,
            )
            created_id = record_jellyfin_ownership(
                user,
                item,
                collection_instance_id,
            )
            collected_at = collected_at or added_to_jellyfin(jellyfin_item)
            if created_id and collected_at:
                CollectionEntry.objects.filter(pk=created_id).update(
                    collected_at=collected_at,
                )
        self._save_page(
            "ItemAdded",
            payload,
            user,
            item,
            page_instance_id,
            account,
        )
        return item, created_id

    def _placeholder_id(self, user, item, created_id):
        """Return the blank copy this event made, also on a repeat of it.

        A retried or redelivered event finds the copy its first run made, so
        that copy stays Jellyfin's to fill and to remove.
        """
        event_id = getattr(self, "_event_id", None)
        if not event_id:
            return created_id
        key = JELLYFIN_PLACEHOLDER_KEY.format(
            user_id=user.id,
            event_id=event_id,
            item_id=item.id,
        )
        if created_id is not None:
            cache.set(key, created_id, JELLYFIN_PLACEHOLDER_TTL)
            return created_id
        return cache.get(key)

    def _release_copies(self, payload, user):
        """Unlink, give back or delete the copies of a version Jellyfin removed.

        Once no version of the title is left on this server, its ownership
        record goes too, even when the event carries no provider id. When
        other versions stay linked, the server is asked which of them are
        gone. Returns the ids of the titles settled here.
        """
        version_id = (payload.get("Item") or {}).get("Id")
        account, ambiguous = attribute_connection(user, payload)
        if ambiguous or not normalize_jellyfin_id(version_id):
            return set()
        collection_instance_id, _page_instance_id = source_instance_ids(user, account)
        key = connection_key(collection_instance_id)
        item_ids = release_jellyfin_version(user=user, key=key, version_id=version_id)
        for item in Item.objects.filter(id__in=item_ids):
            if jellyfin_links_remain(user=user, item=item, key=key):
                self._queue_version_check(user, account, item)
            else:
                remove_collection_source_state(
                    user=user,
                    item=item,
                    source=JELLYFIN_COLLECTION_SOURCE,
                    source_instance_id=collection_instance_id,
                )
        return item_ids

    def _queue_version_check(self, user, account, item):
        """Queue asking the server which of the title's versions are gone."""
        if not _can_call_back(account):
            return
        from integrations.tasks._jellyfin_collection import (
            JELLYFIN_MEDIA_INFO_DELAY_SECONDS,
            check_removed_jellyfin_versions,
        )

        try:
            check_removed_jellyfin_versions.apply_async(
                kwargs={
                    "user_id": user.id,
                    "account_id": account.id,
                    "item_id": item.id,
                },
                countdown=JELLYFIN_MEDIA_INFO_DELAY_SECONDS,
            )
        except Exception:
            logger.warning(
                "Could not queue the Jellyfin version check for %s",
                item.title,
                exc_info=True,
            )

    def _queue_media_info(self, payload, user, account, item, placeholder_id):
        """Queue reading the added item's versions and streams from the server.

        Only for a connection Floppy can call back; a webhook-only setup
        keeps recording ownership alone. ``placeholder_id`` is the blank copy
        this event created, if any: Jellyfin's to fill and to remove.
        """
        jellyfin_id = normalize_jellyfin_id((payload.get("Item") or {}).get("Id"))
        if not (jellyfin_id and _can_call_back(account)):
            return
        from integrations.tasks._jellyfin_collection import (
            JELLYFIN_MEDIA_INFO_DELAY_SECONDS,
            store_jellyfin_media_info,
        )

        try:
            store_jellyfin_media_info.apply_async(
                kwargs={
                    "user_id": user.id,
                    "account_id": account.id,
                    "item_id": item.id,
                    "jellyfin_item_id": jellyfin_id,
                    "placeholder_id": placeholder_id,
                },
                countdown=JELLYFIN_MEDIA_INFO_DELAY_SECONDS,
            )
        except Exception:
            logger.warning(
                "Could not queue the Jellyfin media info update for %s",
                item.title,
                exc_info=True,
            )

    def _save_page(
        self,
        event_type,
        payload,
        user,
        item,
        page_instance_id=0,
        account=None,
    ):
        """Remember the Jellyfin page of a movie or of an episode's series.

        A deleted episode leaves the series page: other episodes may remain.
        An added episode whose series cannot be found leaves any saved page
        alone rather than deleting it.
        """
        jellyfin_item = payload.get("Item") or {}
        if jellyfin_item.get("Type") == "Movie":
            media_type, jellyfin_id = MediaTypes.MOVIE.value, jellyfin_item.get("Id")
        elif event_type == "ItemAdded":
            media_type = MediaTypes.TV.value
            _note_series_id(jellyfin_item, user.id)
            jellyfin_id = jellyfin_item.get(
                "SeriesId",
            ) or self._lookup_series_id(account, jellyfin_item.get("Id"))
            if not jellyfin_id:
                return
        else:
            return
        added = event_type == "ItemAdded" and jellyfin_id
        set_source_page(
            user=user,
            source=JELLYFIN_COLLECTION_SOURCE,
            provider=item.source,
            media_type=media_type,
            media_id=item.media_id,
            path=f"web/#/details?id={jellyfin_id}" if added else "",
            source_instance_id=page_instance_id,
        )

    def _lookup_series_id(self, account, episode_id):
        """Ask the server the event came from for an episode's series ID.

        Templates from before #2108 do not send SeriesId. Returns None when
        the event matched no connection, there is no episode ID, or the server
        cannot answer.
        """
        if not episode_id or account is None:
            return None
        if not account.base_url or not account.api_key:
            return None
        try:
            client = JellyfinClient(
                account.base_url,
                decrypt_or_raise(account.api_key),
                account.jellyfin_user_id or None,
            )
            return client.get_series_id(episode_id)
        except (JellyfinClientError, MediaImportError):
            logger.warning("Could not look up the Jellyfin series for an episode.")
            return None

    def _record_episode_report(self, user, item, account, payload, ids):
        if (
            account
            and account.server_id
            and account.server_id == payload.get("ServerId")
            and (not payload.get("UserId") or _match_profile([account], payload))
        ):
            record_server_observation(
                user,
                item,
                issuer="jellyfin",
                server=account.server_id,
                account_id=account.pk,
                reported_ids=ids,
            )

    def _resolve_collection_item(
        self, payload, ids, *, allow_create, user, collection_instance_id
    ):
        """Resolve the canonical Item for a Jellyfin collection event."""
        item_type = (payload.get("Item") or {}).get("Type")
        if item_type == "Movie":
            return self._resolve_collection_movie(
                payload, ids, allow_create=allow_create
            )
        if item_type == "Episode":
            return self._resolve_collection_episode(
                payload,
                ids,
                allow_create=allow_create,
                user=user,
                collection_instance_id=collection_instance_id,
            )
        return None

    def _find_local_collection_item(self, ids, media_type):
        """Find an existing item through provider links without external calls."""
        provider_ids = (
            ("tmdb_id", Sources.TMDB.value),
            ("imdb_id", Sources.IMDB.value),
            ("tvdb_id", Sources.TVDB.value),
        )
        for key, provider in provider_ids:
            provider_id = ids.get(key)
            if not provider_id:
                continue

            linked_item = (
                ItemProviderLink.objects.filter(
                    provider=provider,
                    provider_media_type=media_type,
                    provider_media_id=str(provider_id),
                )
                .select_related("item")
                .order_by("item_id")
                .first()
            )
            if linked_item:
                return linked_item.item

            direct_item = (
                Item.objects.filter(
                    source=provider,
                    media_id=str(provider_id),
                    media_type=media_type,
                )
                .order_by("id")
                .first()
            )
            if direct_item:
                return direct_item

        return None

    def _resolve_collection_movie(self, payload, ids, *, allow_create):
        """Resolve or create a metadata-only movie item for Jellyfin ownership."""
        local_item = self._find_local_collection_item(ids, MediaTypes.MOVIE.value)
        if local_item or not allow_create:
            return local_item

        tmdb_id = ids.get("tmdb_id")
        if not tmdb_id:
            tmdb_id = self._find_tmdb_movie_id(ids)
        if not tmdb_id:
            logger.warning("Could not resolve Jellyfin movie to a TMDB ID")
            return None

        tmdb_id = str(tmdb_id)
        metadata = services.get_media_metadata(
            MediaTypes.MOVIE.value,
            tmdb_id,
            Sources.TMDB.value,
        )
        item = find_item_across_buckets(
            media_id=tmdb_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
        )
        if item is None:
            item, _ = Item.objects.get_or_create(
                media_id=tmdb_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                library_media_type=MediaTypes.MOVIE.value,
                defaults=self._item_defaults(
                    metadata,
                    fallback_title=(payload.get("Item") or {}).get("Name"),
                ),
            )

        metadata_resolution.upsert_provider_links(
            item,
            self._metadata_with_payload_ids(metadata, ids),
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.MOVIE.value,
        )
        return item

    def _reported_episode_native(
        self, source, media_id, season_number, episode_number, ids
    ):
        reported_ids = {
            key.removesuffix("_id"): str(value) for key, value in ids.items() if value
        }
        catalogue = catalogue_for_episode(
            source, media_id, season_number, episode_number, reported_ids=reported_ids,
        )
        native, _ = catalogue.identity((season_number, episode_number))
        if not native:
            return None
        matched = False
        for provider, reported in reported_ids.items():
            if provider == source:
                # Some servers put the series ID on every sibling. Preserve that
                # report only if another typed ID independently identifies the episode.
                if reported == media_id:
                    continue
                official = native
            else:
                official, conflict = catalogue.foreign_id("episode", native, provider)
                claimants = catalogue.claimants.get(
                    ("episode", provider, reported), set()
                )
                if conflict or (claimants and claimants != {native}):
                    return None
            if official == reported:
                matched = True
            elif official:
                return None
        return native if matched else None

    def _lock_reported_episode(self, item, ids):
        lock_episode_series([(item.source, item.media_id)])
        physical = (
            Item.objects.select_for_update()
            .filter(
                pk=item.pk,
                source=item.source,
                media_id=item.media_id,
                season_number=item.season_number,
                episode_number=item.episode_number,
                media_type=MediaTypes.EPISODE.value,
                library_media_type=item.library_media_type,
                episode_order__isnull=True,
                provider_episode_id=item.provider_episode_id,
            )
            .first()
        )
        return (
            physical
            and physical.provider_episode_id
            == self._reported_episode_native(
                physical.source,
                physical.media_id,
                physical.season_number,
                physical.episode_number,
                ids,
            )
        )

    def _resolve_collection_episode(
        self, payload, ids, *, allow_create, user, collection_instance_id
    ):
        season_number, episode_number = self._extract_season_episode_from_payload(
            payload
        )
        if season_number is None or episode_number is None:
            return None
        if ids.get("tvdb_id"):
            owned = CollectionSourceState.objects.filter(
                user=user,
                source=JELLYFIN_COLLECTION_SOURCE,
                source_instance_id=collection_instance_id,
            ).values("item_id")
            played = Episode.objects.filter(related_season__user=user).values("item_id")
            bound = list(
                Item.objects.filter(
                    Q(pk__in=owned) | Q(pk__in=played),
                    media_type=MediaTypes.EPISODE.value,
                    source=Sources.TVDB.value,
                    provider_episode_id=str(ids["tvdb_id"]),
                )[:2]
            )
            if bound:
                if len(bound) != 1:
                    return None
                item = bound[0]
                if item.episode_order_id or (
                    item.season_number,
                    item.episode_number,
                ) != (season_number, episode_number):
                    return None
                native = self._reported_episode_native(
                    item.source,
                    item.media_id,
                    season_number,
                    episode_number,
                    ids,
                )
                return item if item.provider_episode_id == native else None
        # Item.media_id is the parent series. Jellyfin's ProviderIds normally
        # refer to the episode, so a local lookup on media_id would select a sibling.
        media_id, found_season, found_episode = self._find_tv_media_id(
            {**ids, "tmdb_id": None},
            series_title=self._extract_series_title(payload),
            allow_title_fallback=True,
            episode_ids=True,
        )
        if (
            not media_id
            or (found_season is not None and found_season != season_number)
            or (found_episode is not None and found_episode != episode_number)
        ):
            return None
        media_id = str(media_id)
        identity = {
            "source": Sources.TMDB.value,
            "media_id": media_id,
            "media_type": MediaTypes.EPISODE.value,
            "season_number": season_number,
            "episode_number": episode_number,
        }
        candidates = Item.objects.filter(**identity)
        physical = list(candidates[:2])
        episode_metadata = None
        if (
            not physical
            or not provider_manifests("tmdb", media_id)
            .filter(
                issuer="tmdb_episode_details",
                season_number=season_number,
                subject=f"episode:{episode_number}",
            )
            .exists()
        ):
            episode_metadata = services.get_media_metadata(
                MediaTypes.EPISODE.value,
                media_id,
                Sources.TMDB.value,
                [season_number],
                episode_number=episode_number,
            )
        native = self._reported_episode_native(
            "tmdb", media_id, season_number, episode_number, ids
        )
        if not native:
            return None

        if len(physical) > 1:
            owned = CollectionSourceState.objects.filter(
                user=user,
                source=JELLYFIN_COLLECTION_SOURCE,
                source_instance_id=collection_instance_id,
                item__in=candidates,
            ).values("item_id")
            physical = list(candidates.filter(pk__in=owned)[:2])
            if not physical:
                played = tracked_episode_plays(
                    user,
                    media_id,
                    Sources.TMDB.value,
                    season_number,
                    episode_number,
                ).values("item_id")
                physical = list(candidates.filter(pk__in=played)[:2])
            if len(physical) != 1:
                return None
        if physical:
            item = physical[0]
            return (
                item
                if not item.episode_order_id and item.provider_episode_id == native
                else None
            )
        if not allow_create:
            return None

        show_item = find_item_across_buckets(
            user=user,
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            media_id=media_id,
        )
        show_metadata = None
        if show_item is None:
            show_metadata = services.get_media_metadata(
                MediaTypes.TV.value,
                media_id,
                Sources.TMDB.value,
            )
            show_item, _ = Item.objects.get_or_create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                library_media_type=MediaTypes.TV.value,
                defaults=self._item_defaults(
                    show_metadata,
                    fallback_title=(payload.get("Item") or {}).get("SeriesName"),
                ),
            )

        if show_metadata is not None:
            metadata_resolution.upsert_provider_links(
                show_item,
                show_metadata,
                provider=Sources.TMDB.value,
                provider_media_type=MediaTypes.TV.value,
            )

        episode_bucket = (
            show_item.library_media_type
            if show_item.library_media_type
            and show_item.library_media_type != MediaTypes.TV.value
            else MediaTypes.EPISODE.value
        )
        episode_item, _ = Item.objects.get_or_create(
            **identity,
            library_media_type=episode_bucket,
            defaults={
                **self._episode_item_defaults(
                    episode_metadata,
                    show_item=show_item,
                    fallback_title=(payload.get("Item") or {}).get("Name"),
                ),
                "provider_episode_id": native,
            },
        )
        return (
            episode_item
            if not episode_item.episode_order_id
            and episode_item.provider_episode_id == native
            else None
        )

    def _find_tmdb_movie_id(self, ids):
        """Resolve an IMDb or TVDB movie ID through TMDB."""
        for provider_id, provider_type in (
            (ids.get("imdb_id"), "imdb_id"),
            (ids.get("tvdb_id"), "tvdb_id"),
        ):
            if not provider_id:
                continue
            response = services.tmdb.find(provider_id, provider_type)
            movie_results = (response or {}).get("movie_results") or []
            if movie_results and movie_results[0].get("id"):
                return movie_results[0]["id"]
        return None

    def _item_defaults(self, metadata, *, fallback_title=None):
        """Build safe metadata-only Item defaults from provider metadata."""
        return {
            **Item.title_fields_from_metadata(metadata, fallback_title=fallback_title),
            "image": (metadata or {}).get("image") or settings.IMG_NONE,
            "synopsis": (metadata or {}).get("synopsis") or "",
            "release_datetime": (metadata or {}).get("release_datetime"),
            "genres": (metadata or {}).get("genres") or [],
            "metadata_fetched_at": timezone.now(),
        }

    def _episode_item_defaults(self, metadata, *, show_item, fallback_title=None):
        """Build metadata-only Item defaults for a Jellyfin episode."""
        return {
            **Item.title_fields_from_episode_metadata(
                metadata,
                fallback_title=fallback_title or show_item.title,
            ),
            "image": (metadata or {}).get("image")
            or show_item.image
            or settings.IMG_NONE,
            "metadata_fetched_at": timezone.now(),
        }

    def _metadata_with_payload_ids(self, metadata, ids):
        """Merge Jellyfin provider IDs into provider metadata before linking."""
        provider_external_ids = dict(
            (metadata or {}).get("provider_external_ids") or {}
        )
        provider_external_ids.update(
            {key: value for key, value in ids.items() if value},
        )
        return {
            **(metadata or {}),
            "provider_external_ids": provider_external_ids,
        }

    def _extract_season_episode_from_payload(self, payload):
        """Extract season and episode numbers from Jellyfin payload."""
        item = payload.get("Item", {}) or {}
        season_number = item.get("ParentIndexNumber")
        episode_number = item.get("IndexNumber")

        # Convert to int if they exist
        if isinstance(season_number, bool) or isinstance(episode_number, bool):
            return None, None
        try:
            season_number = int(season_number) if season_number is not None else None
            episode_number = int(episode_number) if episode_number is not None else None
        except (ValueError, TypeError):
            return None, None

        if (season_number is not None and season_number < 0) or (
            episode_number is not None and episode_number < 0
        ):
            return None, None

        return season_number, episode_number

    def _extract_series_title(self, payload):
        """Extract TV series title from Jellyfin payload."""
        if self._get_media_type(payload) == MediaTypes.TV.value:
            item = payload.get("Item") or {}
            return item.get("SeriesName") or item.get("Name")
        return None

    def _extract_user_rating(self, payload):
        """Extract a Jellyfin user rating from supported webhook payload shapes."""
        item = payload.get("Item") or {}
        user_data = item.get("UserData") or {}
        if isinstance(user_data, dict) and "Rating" in user_data:
            return user_data["Rating"], "Item.UserData.Rating"

        payload_user_data = payload.get("UserData") or {}
        if isinstance(payload_user_data, dict) and "Rating" in payload_user_data:
            return payload_user_data["Rating"], "UserData.Rating"

        for container, key in (
            (item, "UserRating"),
            (item, "Rating"),
            (payload, "UserRating"),
            (payload, "Rating"),
        ):
            if isinstance(container, dict) and key in container:
                return container[key], key

        return None, None

    def _normalize_user_rating(self, rating):
        """Return a finite Jellyfin rating on Floppy's internal 0-10 scale."""
        if rating is None or isinstance(rating, bool):
            return None
        try:
            rating = Decimal(str(rating))
        except (InvalidOperation, TypeError, ValueError):
            return None
        if not rating.is_finite() or rating < 0 or rating > JELLYFIN_RATING_MAX:
            return None
        try:
            return rating.quantize(Decimal("0.1"))
        except InvalidOperation:
            return None

    def _process_rating(self, payload, user, ids):
        """Apply a Jellyfin UserDataSaved rating; watch state is handled apart."""
        raw_rating, rating_source = self._extract_user_rating(payload)
        rating = self._normalize_user_rating(raw_rating)
        if rating is None:
            logger.debug(
                "Ignoring Jellyfin UserDataSaved event without a valid rating "
                "(source=%s)",
                rating_source,
            )
            return None

        if (payload.get("Item") or {}).get("Type") == "Episode":
            account, ambiguous = attribute_connection(user, payload)
            if ambiguous:
                return None
            collection_id, _ = source_instance_ids(user, account)
            item = self._resolve_collection_episode(
                payload,
                ids,
                allow_create=False,
                user=user,
                collection_instance_id=collection_id,
            )
            if item is None:
                return None
            with transaction.atomic():
                if not self._lock_reported_episode(item, ids):
                    return None
                self._record_episode_report(user, item, account, payload, ids)
                return self._apply_episode_rating(user, item, rating)

        media_type = self._get_media_type(payload)
        if media_type == MediaTypes.MOVIE.value:
            item = self._resolve_collection_movie(
                payload,
                ids,
                allow_create=True,
            )
            model = Movie
        elif media_type == MediaTypes.TV.value:
            item = self._resolve_rating_tv_item(payload, ids)
            model = TV
        else:
            logger.debug(
                "Ignoring Jellyfin rating for unsupported media type: %s",
                (payload.get("Item") or {}).get("Type"),
            )
            return None

        if item is None:
            logger.warning("Could not resolve Jellyfin rating target")
            return None

        instances = model.objects.filter(item=item, user=user)
        instance = select_preferred_activity_entry(instances)
        if instance is None:
            model.objects.create(
                item=item,
                user=user,
                status=None,
                score=rating,
            )
            logger.info(
                "Created statusless %s rating from Jellyfin: %s=%s",
                model.__name__,
                item.title,
                rating,
            )
        elif instance.score != rating:
            instance.score = rating
            instance.save(update_fields=["score"])
            logger.info(
                "Updated %s rating from Jellyfin: %s=%s",
                model.__name__,
                item.title,
                rating,
            )
        return rating

    def _apply_episode_rating(self, user, item, rating):
        episodes = tracked_episode_plays(
            user,
            item.media_id,
            item.source,
            item.season_number,
            item.episode_number,
        ).filter(item=item)
        updated = set_episode_score(episodes.exclude(score=rating), rating, user.id)
        if updated:
            logger.info(
                "Updated episode rating from Jellyfin: %s S%sE%s=%s",
                item.title,
                item.season_number,
                item.episode_number,
                rating,
            )
        elif not episodes.exists():
            # Episode plays are watch records; a rating alone must not create one.
            logger.info(
                "Ignoring Jellyfin rating for untracked episode %s S%sE%s",
                item.title,
                item.season_number,
                item.episode_number,
            )
            return None
        return rating

    def _resolve_rating_tv_item(self, payload, ids):
        """Resolve a TV item for a Jellyfin rating without creating watch rows."""
        local_item = self._find_local_collection_item(ids, MediaTypes.TV.value)
        if local_item:
            return local_item

        media_id, _, _ = self._find_tv_media_id(
            ids,
            series_title=self._extract_series_title(payload),
            allow_title_fallback=True,
            show_ids_only=True,
        )
        if not media_id:
            logger.warning("Could not resolve Jellyfin TV rating to a TMDB ID")
            return None

        media_id = str(media_id)
        local_item = self._find_local_collection_item(
            {"tmdb_id": media_id},
            MediaTypes.TV.value,
        )
        if local_item:
            return local_item

        metadata = services.get_media_metadata(
            MediaTypes.TV.value,
            media_id,
            Sources.TMDB.value,
        )
        item = find_item_across_buckets(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
        )
        if item is None:
            item, _ = Item.objects.get_or_create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                library_media_type=MediaTypes.TV.value,
                defaults=self._item_defaults(
                    metadata,
                    fallback_title=self._extract_series_title(payload),
                ),
            )

        metadata_resolution.upsert_provider_links(
            item,
            metadata,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
        )
        return item

    # -- Live playback --------------------------------------------------

    def _get_live_playback_media_type(self, payload):
        """Map Jellyfin item type to a playback card media type."""
        item_type = (payload.get("Item", {}).get("Type") or "").strip()
        if item_type == "Episode":
            return MediaTypes.EPISODE.value
        if item_type == "Movie":
            return MediaTypes.MOVIE.value
        return None

    def _update_live_playback_state(
        self,
        payload,
        user,
        ids,
        playback_media_type,
        *,
        target=None,
    ):
        """Update cache-backed live playback state for home-page UI."""
        event_type = JELLYFIN_EVENT_MAP.get(payload.get("Event"))
        if not event_type:
            return None

        if playback_media_type not in (
            MediaTypes.MOVIE.value,
            MediaTypes.EPISODE.value,
        ):
            return None

        item = payload.get("Item", {})
        media_id = None
        season_number = None
        episode_number = None

        if target:
            media_id = target.media_id
            season_number, episode_number = target.season_number, target.episode_number
        elif playback_media_type == MediaTypes.MOVIE.value:
            media_id = ids.get("tmdb_id")
        else:
            season_number, episode_number = self._extract_season_episode_from_payload(
                payload
            )
            # Prefer TVDB/IMDB resolution — they reliably return the
            # show-level TMDB ID via the TMDB find API.
            if ids.get("tvdb_id") or ids.get("imdb_id"):
                alt_ids = dict(ids)
                alt_ids["tmdb_id"] = None
                resolved_id, _, _ = super()._find_tv_media_id(
                    alt_ids,
                    episode_ids=True,
                )
                if resolved_id:
                    media_id = str(resolved_id)

            # Fallback: title search then raw tmdb_id
            if media_id is None:
                series_title = self._extract_series_title(payload)
                resolved_id, _, _ = self._find_tv_media_id(
                    ids,
                    series_title=series_title,
                    allow_title_fallback=True,
                    episode_ids=True,
                )
                if resolved_id:
                    media_id = str(resolved_id)

            if media_id is None:
                media_id = ids.get("tmdb_id")

        # Duration / offset from Jellyfin ticks (100 ns units)
        offset_seconds, duration_seconds = self._get_playback_progress(payload)
        provider_completed = self._is_played(payload)

        live_playback.apply_playback_event(
            user_id=user.id,
            event_type=event_type,
            playback_media_type=playback_media_type,
            media_id=media_id,
            source=target.source if target else Sources.TMDB.value,
            mapped_item=target,
            allow_provider_reads=(
                target is None or playback_media_type == MediaTypes.EPISODE.value
            ),
            rating_key=str(item.get("Id") or "").strip() or None,
            title=item.get("Name"),
            series_title=item.get("SeriesName"),
            episode_title=(
                item.get("Name")
                if playback_media_type == MediaTypes.EPISODE.value
                else None
            ),
            season_number=season_number,
            episode_number=episode_number,
            view_offset_seconds=offset_seconds,
            duration_seconds=duration_seconds,
            store_progress=event_type != "media.stop",
            provider_completed=provider_completed,
            event_ts=getattr(self, "_event_ts", None),
        )
        return {
            "event_type": event_type,
            "playback_media_type": playback_media_type,
            "view_offset_seconds": offset_seconds,
            "duration_seconds": duration_seconds,
            "provider_completed": provider_completed,
            "event_at": getattr(self, "_event_ts", None),
        }
