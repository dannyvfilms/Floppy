import contextlib

from django.apps import apps
from django.contrib import admin
from django.contrib.admin.sites import AlreadyRegistered

from app.models import (
    DeletedEntry,
    DeletedMedia,
    Episode,
    Item,
    ItemProviderLink,
    MetadataProviderPreference,
    MoviePlay,
    PlaybackProgress,
    PodcastListenSession,
    PodcastPlay,
    VideoPlay,
)


# Custom ModelAdmin classes with search functionality
@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    """Custom admin for Item model with search and filter options."""

    search_fields = ["title", "media_id", "source"]
    list_display = [
        "title",
        "media_id",
        "season_number",
        "episode_number",
        "media_type",
        "source",
    ]
    list_filter = ["media_type", "source"]


@admin.register(Episode)
class EpisodeAdmin(admin.ModelAdmin):
    """Custom admin for Episode model with search and filter options."""

    search_fields = ["item__title", "related_season__item__title"]
    list_display = ["__str__", "end_date", "external_id"]


@admin.register(MoviePlay)
class MoviePlayAdmin(admin.ModelAdmin):
    """Custom admin for MoviePlay model with search and filter options."""

    search_fields = ["movie__item__title"]
    list_display = ["__str__", "end_date", "external_id"]


@admin.register(PodcastPlay)
class PodcastPlayAdmin(admin.ModelAdmin):
    """Custom admin for a podcast episode play."""

    search_fields = ["podcast__item__title", "external_id"]
    list_display = ["__str__", "status", "start_date", "end_date", "external_id"]


@admin.register(PodcastListenSession)
class PodcastListenSessionAdmin(admin.ModelAdmin):
    """Custom admin for one sitting of a podcast listen."""

    list_display = ["__str__", "started_at", "ended_at", "seconds"]


@admin.register(VideoPlay)
class VideoPlayAdmin(admin.ModelAdmin):
    """Custom admin for a video play."""

    search_fields = ["video__item__title", "external_id"]
    list_display = ["__str__", "end_date", "external_id"]


class MediaAdmin(admin.ModelAdmin):
    """Custom admin for regular media model with search and filter options."""

    search_fields = ["item__title", "user__username", "notes"]
    list_display = ["__str__", "status", "score", "user"]
    list_filter = ["status"]


# Register models with custom admin classes


class ArtistAdmin(admin.ModelAdmin):
    """Custom admin for Artist model."""

    search_fields = ["name", "musicbrainz_id"]
    list_display = ["name", "sort_name", "musicbrainz_id"]


class AlbumAdmin(admin.ModelAdmin):
    """Custom admin for Album model."""

    search_fields = ["title", "musicbrainz_release_id", "artist__name"]
    list_display = ["title", "artist", "release_date", "tracks_populated"]
    list_filter = ["release_date", "tracks_populated"]


class TrackAdmin(admin.ModelAdmin):
    """Custom admin for Track model."""

    search_fields = ["title", "musicbrainz_recording_id", "album__title"]
    list_display = [
        "title",
        "album",
        "track_number",
        "disc_number",
        "duration_formatted",
    ]
    list_filter = ["album"]


# Auto-register remaining models
app_models = apps.get_app_config("app").get_models()
# Models that don't use MediaAdmin (either registered separately or excluded)
SpecialModels = [
    "Item",
    "Episode",
    "MoviePlay",
    "PodcastPlay",
    "VideoPlay",
    "YouTubePositionObservation",
    "VideoGameLink",
    "BookListeningSession",
    "VideoGameTag",
    "YouTubeApiMetadata",
    "MediaAssociation",
    "BasicMedia",
    "Artist",
    "Album",
    "AlbumArtist",
    "AlbumMergeAlias",
    "ArtistMember",
    "Track",
    "ArtistTracker",
    "AlbumTracker",
    "PodcastShow",
    "PodcastEpisode",
    "Person",
    "Studio",
    "ItemPersonCredit",
    "ItemStudioCredit",
    "MetadataBackfillState",
    "BackfillReconcileState",
    "ItemProviderLink",
    "MetadataProviderPreference",
    "MetadataObservation",
    "MetadataFieldOverride",
    "HardcoverEditionPreference",
    "MusicReleasePreference",
    "CollectionEntry",
    "CollectionEntrySource",
    "WantedCopy",
    "CollectionField",
    "CollectionFieldGroup",
    "CollectionFieldSource",
    "Tag",
    "ItemTag",
    "PersonTag",
    "DiscoverFeedback",
    "DiscoverApiCache",
    "DiscoverTasteProfile",
    "DiscoverRowCache",
    "DeletedMedia",
    "DeletedEntry",
    "DeletedYouTubePlay",
    "ConsumptionBatchItem",
    "PlaybackProgress",
    "PlaybackSurfaceDevice",
    "ApplicationSettings",
    "InstanceProviderCredential",
    "UserProviderCredential",
    "ProgressChange",
    "WatchState",
    "WatchStateChange",
    "WatchStateSequence",
    "EpisodeOrder",
    "FloppyIdentity",
    "FloppyIdentityDecision",
    "FloppyIdentityMembership",
    "EpisodeEvidence",
    "EpisodeEvidenceManifest",
    "EpisodeOrderChange",
    "StatisticsDirtyDay",
    "StatisticsSnapshot",
    "StatisticsSyncState",
    "GameArtwork",
    "RewatchCancellation",
    "ArchiveEntry",
    "ArchiveAsset",
    "ArchiveAssetUrl",
    "SharedWatch",
    "TrustedWatcher",
]
for model in app_models:
    if (
        not model.__name__.startswith("Historical")
        and model.__name__ not in SpecialModels
    ):
        with contextlib.suppress(AlreadyRegistered):
            admin.site.register(model, MediaAdmin)


# Register Artist, Album, Track, ArtistTracker, and AlbumTracker with custom admin classes
from app.models import (  # noqa: E402
    Album,
    AlbumTracker,
    Artist,
    ArtistTracker,
    BackfillReconcileState,
    MetadataBackfillState,
    MusicReleasePreference,
    Track,
)


class ArtistTrackerAdmin(admin.ModelAdmin):
    """Admin for ArtistTracker."""

    list_display = ["user", "artist", "status", "score", "created_at"]
    list_filter = ["status", "created_at"]
    search_fields = ["user__username", "artist__name"]
    raw_id_fields = ["user", "artist"]


class AlbumTrackerAdmin(admin.ModelAdmin):
    """Admin for AlbumTracker."""

    list_display = ["user", "album", "status", "score", "created_at"]
    list_filter = ["status", "created_at"]
    search_fields = ["user__username", "album__title", "album__artist__name"]
    raw_id_fields = ["user", "album"]


admin.site.register(Artist, ArtistAdmin)
admin.site.register(Album, AlbumAdmin)
admin.site.register(Track, TrackAdmin)
admin.site.register(ArtistTracker, ArtistTrackerAdmin)
admin.site.register(AlbumTracker, AlbumTrackerAdmin)


class MusicReleasePreferenceAdmin(admin.ModelAdmin):
    """Admin for per-user MusicBrainz release choices."""

    list_display = ["user", "album", "release_id", "updated_at"]
    list_filter = ["updated_at"]
    search_fields = ["user__username", "album__title", "release_id"]
    raw_id_fields = ["user", "album"]


admin.site.register(MusicReleasePreference, MusicReleasePreferenceAdmin)


class MetadataBackfillStateAdmin(admin.ModelAdmin):
    """Admin for metadata backfill tracking."""

    list_display = [
        "item",
        "field",
        "fail_count",
        "give_up",
        "terminal",
        "next_retry_at",
        "last_attempt_at",
        "last_success_at",
    ]
    list_filter = ["field", "give_up", "terminal"]
    search_fields = ["item__title", "item__media_id", "last_error"]
    raw_id_fields = ["item"]


admin.site.register(MetadataBackfillState, MetadataBackfillStateAdmin)


class BackfillReconcileStateAdmin(admin.ModelAdmin):
    """Admin for whole-library reconcile sweep progress."""

    list_display = [
        "key",
        "strategy_version",
        "completed_at",
        "last_run_at",
        "next_run_after",
        "consecutive_no_op_runs",
        "last_cursor_item_id",
    ]
    list_filter = ["key"]
    search_fields = ["key"]


admin.site.register(BackfillReconcileState, BackfillReconcileStateAdmin)


class ItemProviderLinkAdmin(admin.ModelAdmin):
    """Admin for provider-link mappings."""

    list_display = [
        "item",
        "provider",
        "provider_media_type",
        "provider_media_id",
        "season_number",
        "episode_offset",
        "updated_at",
    ]
    list_filter = ["provider", "provider_media_type"]
    search_fields = ["item__title", "item__media_id", "provider_media_id"]
    raw_id_fields = ["item"]


class MetadataProviderPreferenceAdmin(admin.ModelAdmin):
    """Admin for per-user metadata provider preferences."""

    list_display = ["user", "item", "provider", "updated_at"]
    list_filter = ["provider"]
    search_fields = ["user__username", "item__title", "item__media_id"]
    raw_id_fields = ["user", "item"]


admin.site.register(ItemProviderLink, ItemProviderLinkAdmin)
admin.site.register(
    MetadataProviderPreference,
    MetadataProviderPreferenceAdmin,
)


class PodcastShowAdmin(admin.ModelAdmin):
    """Custom admin for PodcastShow model."""

    search_fields = ["title", "podcast_uuid", "author"]
    list_display = ["title", "author", "podcast_uuid"]
    list_filter = ["language"]


class PodcastEpisodeAdmin(admin.ModelAdmin):
    """Custom admin for PodcastEpisode model."""

    search_fields = ["title", "episode_uuid", "show__title"]
    list_display = ["title", "show", "published", "duration_formatted", "is_deleted"]
    list_filter = ["is_deleted", "episode_type", "show"]
    raw_id_fields = ["show"]


# Register PodcastShow and PodcastEpisode with custom admin classes
from app.models import PodcastEpisode, PodcastShow  # noqa: E402

admin.site.register(PodcastShow, PodcastShowAdmin)
admin.site.register(PodcastEpisode, PodcastEpisodeAdmin)


class CollectionEntryAdmin(admin.ModelAdmin):
    """Admin for CollectionEntry model."""

    list_display = [
        "user",
        "item",
        "collected_at",
        "media_type",
        "resolution",
        "audio_codec",
        "bitrate",
        "purchase_price",
        "purchase_location",
    ]
    list_filter = ["media_type", "resolution", "hdr", "is_3d", "collected_at"]
    search_fields = ["user__username", "item__title", "purchase_location"]
    readonly_fields = ["collected_at", "updated_at"]
    raw_id_fields = ["user", "item"]


# Register CollectionEntry with custom admin class
from app.models import CollectionEntry  # noqa: E402

admin.site.register(CollectionEntry, CollectionEntryAdmin)


class CollectionFieldGroupAdmin(admin.ModelAdmin):
    """Admin for CollectionFieldGroup model."""

    search_fields = ["name", "user__username"]
    list_display = ["name", "user", "position"]
    list_filter = ["user"]
    raw_id_fields = ["user"]


class CollectionFieldAdmin(admin.ModelAdmin):
    """Admin for CollectionField model."""

    search_fields = ["label", "group__name"]
    list_display = ["label", "group", "field_type", "position"]
    list_filter = ["field_type"]
    raw_id_fields = ["group"]


from app.models import CollectionField, CollectionFieldGroup  # noqa: E402

admin.site.register(CollectionFieldGroup, CollectionFieldGroupAdmin)
admin.site.register(CollectionField, CollectionFieldAdmin)


class TagAdmin(admin.ModelAdmin):
    """Admin for Tag model."""

    search_fields = ["name", "user__username"]
    list_display = ["name", "user", "created_at"]
    list_filter = ["user"]
    raw_id_fields = ["user"]


class ItemTagAdmin(admin.ModelAdmin):
    """Admin for ItemTag model."""

    search_fields = ["tag__name", "item__title"]
    list_display = ["tag", "item", "created_at"]
    raw_id_fields = ["tag", "item"]


class PersonTagAdmin(admin.ModelAdmin):
    """Admin for PersonTag model."""

    search_fields = ["tag__name", "person__name"]
    list_display = ["tag", "person", "created_at"]
    raw_id_fields = ["tag", "person"]


from app.models import ItemTag, PersonTag, Tag  # noqa: E402

admin.site.register(Tag, TagAdmin)
admin.site.register(ItemTag, ItemTagAdmin)
admin.site.register(PersonTag, PersonTagAdmin)


class DiscoverApiCacheAdmin(admin.ModelAdmin):
    """Admin for DiscoverApiCache model."""

    list_display = ["provider", "endpoint", "fetched_at", "expires_at"]
    list_filter = ["provider", "expires_at"]
    search_fields = ["provider", "endpoint", "params_hash"]


class DiscoverTasteProfileAdmin(admin.ModelAdmin):
    """Admin for DiscoverTasteProfile model."""

    list_display = ["user", "media_type", "computed_at", "expires_at"]
    list_filter = ["media_type", "expires_at"]
    search_fields = ["user__username", "media_type"]
    raw_id_fields = ["user"]


class DiscoverFeedbackAdmin(admin.ModelAdmin):
    """Admin for DiscoverFeedback model."""

    list_display = ["user", "item", "feedback_type", "source_context", "updated_at"]
    list_filter = ["feedback_type", "source_context", "updated_at"]
    search_fields = ["user__username", "item__title", "item__media_id"]
    raw_id_fields = ["user", "item"]


class DiscoverRowCacheAdmin(admin.ModelAdmin):
    """Admin for DiscoverRowCache model."""

    list_display = ["user", "media_type", "row_key", "built_at", "expires_at"]
    list_filter = ["media_type", "row_key", "expires_at"]
    search_fields = ["user__username", "media_type", "row_key"]
    raw_id_fields = ["user"]


from app.models import (  # noqa: E402
    DiscoverApiCache,
    DiscoverFeedback,
    DiscoverRowCache,
    DiscoverTasteProfile,
)


class DeletedMediaAdmin(admin.ModelAdmin):
    """Admin for DeletedMedia tombstones."""

    list_display = ["user", "media_type", "source", "media_id", "deleted_at"]
    list_filter = ["media_type", "source", "deleted_at"]
    search_fields = ["user__username", "media_id"]
    raw_id_fields = ["user"]


class DeletedEntryAdmin(admin.ModelAdmin):
    """Admin for the deletion log behind the library change feed."""

    list_display = ["user", "media_type", "source", "media_id", "season_number", "deleted_at"]
    list_filter = ["media_type", "source", "deleted_at"]
    search_fields = ["user__username", "media_id"]
    raw_id_fields = ["user"]


class PlaybackProgressAdmin(admin.ModelAdmin):
    """Admin for durable resume positions."""

    list_display = ["user", "item", "position_seconds", "completed", "updated_at"]
    list_filter = ["completed", "updated_at"]
    search_fields = ["user__username", "item__title"]
    raw_id_fields = ["user", "item"]


admin.site.register(DeletedMedia, DeletedMediaAdmin)
admin.site.register(DeletedEntry, DeletedEntryAdmin)
admin.site.register(PlaybackProgress, PlaybackProgressAdmin)
admin.site.register(DiscoverFeedback, DiscoverFeedbackAdmin)
admin.site.register(DiscoverApiCache, DiscoverApiCacheAdmin)
admin.site.register(DiscoverTasteProfile, DiscoverTasteProfileAdmin)
admin.site.register(DiscoverRowCache, DiscoverRowCacheAdmin)


class ProviderCredentialAdmin(admin.ModelAdmin):
    """Admin for stored provider credentials.

    The encrypted value is deliberately not listed or searchable.
    """

    list_display = ["provider", "field", "updated_at"]
    list_filter = ["provider"]
    search_fields = ["provider", "field"]


class UserProviderCredentialAdmin(ProviderCredentialAdmin):
    """Admin for personal provider credentials."""

    list_display = ["user", "provider", "field", "updated_at"]
    search_fields = ["user__username", "provider", "field"]
    raw_id_fields = ["user"]


from app.models import (  # noqa: E402
    InstanceProviderCredential,
    UserProviderCredential,
)

admin.site.register(InstanceProviderCredential, ProviderCredentialAdmin)
admin.site.register(UserProviderCredential, UserProviderCredentialAdmin)


class SyncProjectionAdmin(admin.ModelAdmin):
    """Inspect protocol state without bypassing its transactional writers."""

    def has_add_permission(self, request):
        """Require the application writer for new protocol records."""
        return False

    def has_change_permission(self, request, obj=None):
        """Keep event identities, generations and allocator positions immutable here."""
        return False

    def has_delete_permission(self, request, obj=None):
        """Use compaction or the explicit reset command instead."""
        return False


class WatchStateAdmin(SyncProjectionAdmin):
    """Admin for canonical watched state."""

    list_display = ["user", "item", "watched", "play_count", "revision", "conflicted"]
    list_filter = ["watched", "conflicted", "origin_kind"]
    search_fields = ["user__username", "item__title"]
    raw_id_fields = ["user", "item"]


class WatchStateChangeAdmin(SyncProjectionAdmin):
    """Admin for the ordered watched-state change log."""

    list_display = ["user", "sequence", "item", "kind", "watched", "origin_kind"]
    list_filter = ["kind", "origin_kind"]
    search_fields = ["user__username", "item__title", "origin_key"]
    raw_id_fields = ["user", "item"]


class WatchStateSequenceAdmin(SyncProjectionAdmin):
    """Admin for the per-user change sequence allocator."""

    list_display = ["user", "last_sequence"]
    search_fields = ["user__username"]
    raw_id_fields = ["user"]


from app.models import (  # noqa: E402
    SharedWatch,
    TrustedWatcher,
    WatchState,
    WatchStateChange,
    WatchStateSequence,
)

admin.site.register(WatchState, WatchStateAdmin)
admin.site.register(WatchStateChange, WatchStateChangeAdmin)
admin.site.register(WatchStateSequence, WatchStateSequenceAdmin)


@admin.register(SharedWatch)
class SharedWatchAdmin(admin.ModelAdmin):
    """Admin for entries logged with someone else."""

    list_display = ["sender", "recipient", "item", "status", "state", "created_at"]
    list_filter = ["state"]
    search_fields = ["sender__username", "recipient__username", "item__title"]
    raw_id_fields = ["sender", "recipient", "item", "library_item"]


@admin.register(TrustedWatcher)
class TrustedWatcherAdmin(admin.ModelAdmin):
    """Admin for people who may add watches without asking."""

    list_display = ["user", "person"]
    raw_id_fields = ["user", "person"]
