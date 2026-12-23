# Kept as a package attribute: model modules and many test patch targets
# resolve app.models.providers, from when app/models.py was a single module.
from app import providers  # noqa: F401
from app.models.application_settings import ApplicationSettings
from app.models.choices import (
    USER_HELD_STATUSES,
    MediaTypes,
    ProviderMetadataStatus,
    ReviewVisibility,
    Sources,
    Status,
)
from app.models.consumption_batch import ConsumptionBatchItem
from app.models.credits import (
    CREDITS_BACKFILL_VERSION,
    DISCOVER_MOVIE_METADATA_BACKFILL_VERSION,
    PERSON_PROFILE_BACKFILL_VERSION,
    TRAKT_POPULARITY_BACKFILL_VERSION,
    BackfillReconcileState,
    CreditRoleType,
    HardcoverEditionPreference,
    ItemPersonCredit,
    ItemProviderLink,
    ItemStudioCredit,
    MetadataBackfillField,
    MetadataBackfillState,
    MetadataProviderPreference,
    Person,
    PersonGender,
    Studio,
)
from app.models.discovery import (
    CollectionEntry,
    CollectionEntrySource,
    CollectionField,
    CollectionFieldGroup,
    CollectionFieldSource,
    CollectionFieldType,
    DiscoverApiCache,
    DiscoverFeedback,
    DiscoverFeedbackType,
    DiscoverRowCache,
    DiscoverTasteProfile,
    ItemTag,
    PersonTag,
    Tag,
)
from app.models.episode_evidence import EpisodeEvidence, EpisodeEvidenceManifest
from app.models.episode_order import EpisodeOrder, EpisodeOrderChange
from app.models.episode_runtimes import (
    build_episode_runtime_index,
    prefill_episode_runtime_index,
)
from app.models.floppy_identity import (
    FloppyIdentity,
    FloppyIdentityDecision,
    FloppyIdentityMembership,
)
from app.models.game_artwork import GameArtwork
from app.models.item import Item
from app.models.local_archive import (
    ArchiveAsset,
    ArchiveAssetUrl,
    ArchiveEntry,
)
from app.models.manager import MediaManager
from app.models.media import (
    ActiveAnimeManager,
    ActiveAnimeQuerySet,
    Anime,
    BasicMedia,
    BoardGame,
    Book,
    BookListeningSession,
    Comic,
    ComicIssue,
    Game,
    Manga,
    Media,
    Movie,
    MoviePlay,
)
from app.models.media_association import MediaAssociation
from app.models.metadata_observation import MetadataFieldOverride, MetadataObservation
from app.models.music import (
    Album,
    AlbumArtist,
    AlbumMergeAlias,
    AlbumTracker,
    Artist,
    ArtistMember,
    ArtistTracker,
    Music,
    MusicReleasePreference,
    Track,
)
from app.models.playback import PlaybackProgress
from app.models.playback_surface import PlaybackSurfaceDevice
from app.models.podcast import (
    Podcast,
    PodcastEpisode,
    PodcastPlay,
    PodcastShow,
    PodcastShowTracker,
)
from app.models.progress_change import (
    ProgressChange,
    ProgressChangeKind,
)
from app.models.provider_credential import (
    InstanceProviderCredential,
    UserProviderCredential,
)
from app.models.rewatch import RewatchCancellation
from app.models.statistics import (
    StatisticsDirtyDay,
    StatisticsSnapshot,
    StatisticsSyncState,
)
from app.models.tombstone import DeletedEntry, DeletedMedia
from app.models.tv import (
    TV,
    Episode,
    RewatchAlreadyCompleteError,
    Season,
)
from app.models.video import Video, VideoPlay, YouTubePositionObservation
from app.models.video_game_tag import (
    VideoGameLink,
    VideoGameTag,
    YouTubeApiMetadata,
)
from app.models.watch_state import (
    WatchState,
    WatchStateChange,
    WatchStateChangeKind,
    WatchStateOrigin,
    WatchStateSequence,
    calculate_state_digest,
)
from app.models.watch_together import SharedWatch, TrustedWatcher

__all__ = [
    "CREDITS_BACKFILL_VERSION",
    "DISCOVER_MOVIE_METADATA_BACKFILL_VERSION",
    "PERSON_PROFILE_BACKFILL_VERSION",
    "TRAKT_POPULARITY_BACKFILL_VERSION",
    "TV",
    "USER_HELD_STATUSES",
    "ActiveAnimeManager",
    "ActiveAnimeQuerySet",
    "Album",
    "AlbumArtist",
    "AlbumMergeAlias",
    "AlbumTracker",
    "Anime",
    "ApplicationSettings",
    "ArchiveAsset",
    "ArchiveAssetUrl",
    "ArchiveEntry",
    "Artist",
    "ArtistMember",
    "ArtistTracker",
    "BackfillReconcileState",
    "BasicMedia",
    "BoardGame",
    "Book",
    "BookListeningSession",
    "CollectionEntry",
    "CollectionEntrySource",
    "CollectionField",
    "CollectionFieldGroup",
    "CollectionFieldSource",
    "CollectionFieldType",
    "Comic",
    "ComicIssue",
    "ConsumptionBatchItem",
    "CreditRoleType",
    "DeletedEntry",
    "DeletedMedia",
    "DiscoverApiCache",
    "DiscoverFeedback",
    "DiscoverFeedbackType",
    "DiscoverRowCache",
    "DiscoverTasteProfile",
    "Episode",
    "EpisodeEvidence",
    "EpisodeEvidenceManifest",
    "EpisodeOrder",
    "EpisodeOrderChange",
    "FloppyIdentity",
    "FloppyIdentityDecision",
    "FloppyIdentityMembership",
    "Game",
    "GameArtwork",
    "HardcoverEditionPreference",
    "InstanceProviderCredential",
    "Item",
    "ItemPersonCredit",
    "ItemProviderLink",
    "ItemStudioCredit",
    "ItemTag",
    "Manga",
    "Media",
    "MediaAssociation",
    "MediaManager",
    "MediaTypes",
    "MetadataBackfillField",
    "MetadataBackfillState",
    "MetadataFieldOverride",
    "MetadataObservation",
    "MetadataProviderPreference",
    "Movie",
    "MoviePlay",
    "Music",
    "MusicReleasePreference",
    "Person",
    "PersonGender",
    "PersonTag",
    "PlaybackProgress",
    "PlaybackSurfaceDevice",
    "Podcast",
    "PodcastEpisode",
    "PodcastPlay",
    "PodcastShow",
    "PodcastShowTracker",
    "ProgressChange",
    "ProgressChangeKind",
    "ProviderMetadataStatus",
    "ReviewVisibility",
    "RewatchAlreadyCompleteError",
    "RewatchCancellation",
    "Season",
    "SharedWatch",
    "Sources",
    "StatisticsDirtyDay",
    "StatisticsSnapshot",
    "StatisticsSyncState",
    "Status",
    "Studio",
    "Tag",
    "Track",
    "TrustedWatcher",
    "UserProviderCredential",
    "Video",
    "VideoGameLink",
    "VideoGameTag",
    "VideoPlay",
    "WatchState",
    "WatchStateChange",
    "WatchStateChangeKind",
    "WatchStateOrigin",
    "WatchStateSequence",
    "YouTubeApiMetadata",
    "YouTubePositionObservation",
    "build_episode_runtime_index",
    "calculate_state_digest",
    "prefill_episode_runtime_index",
]
