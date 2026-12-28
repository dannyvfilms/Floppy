# FORK: shared episode-tracking domain logic used by both the web views
# (save_views.episode_save / episode_drop) and the REST API, so the two
# surfaces cannot drift apart.
import logging
from dataclasses import dataclass
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q

from app import cache_utils
from app.db_retry import run_retryable_db_operation
from app.models import TV, Episode, Item, MediaTypes, Season, Status
from app.models.item import stored_bucket
from app.providers import services
from app.services import metadata_resolution
from app.services.sync_lock import is_stale_switch_address

logger = logging.getLogger(__name__)
EPISODE_WATCH_CONFLICT_CODE = "EPISODE-WATCH-CONFLICT-001"


class EpisodeWatchConflictError(Exception):
    """A private watch token was already claimed by another identity."""

    code = EPISODE_WATCH_CONFLICT_CODE

    def __init__(self):
        """Expose only the stable public conflict code."""
        super().__init__(self.code)


@dataclass(frozen=True, slots=True)
class EpisodeWatchResult:
    """Persisted Episode plus whether this request created it."""

    episode: Episode
    created: bool


def normalize_watch_operation_id(value):
    """Return a UUID or reject malformed private form state safely."""
    if value in (None, ""):
        return None
    try:
        return UUID(str(value))
    except (AttributeError, TypeError, ValueError) as error:
        message = "Invalid watch operation."
        raise ValidationError(message, code="invalid") from error


def _resolve_claimed_watch(
    episode, *, user_id, season_id=None, item_id=None, season=None
):
    same_identity = episode.related_season.user_id == user_id
    if season_id is not None and episode.related_season_id != season_id:
        same_identity = (
            same_identity
            and season is not None
            and item_id is not None
            and episode.provider_switch_origin_id == item_id
            and episode.related_season.provider_switch_origin_id == season.item_id
            and episode.related_season.related_tv.provider_switch_origin_id
            == season.related_tv.item_id
        )
    if item_id is not None:
        same_identity = same_identity and item_id in (
            episode.item_id,
            episode.provider_switch_origin_id,
        )
    if not same_identity:
        raise EpisodeWatchConflictError
    return EpisodeWatchResult(episode=episode, created=False)


def resolve_episode_watch_replay(episode, *, user_id, season_id=None, item_id=None):
    """Resolve a quick-progress retry against its persisted winning watch."""
    return _resolve_claimed_watch(
        episode,
        user_id=user_id,
        season_id=season_id,
        item_id=item_id,
    )


def _find_external_episode(related_season, item, external_id):
    """Return the episode play claimed by a client-supplied external id."""
    existing = (
        Episode.objects.filter(
            Q(item=item) | Q(provider_switch_origin=item),
            related_season=related_season,
            external_id=external_id,
        )
        .select_related("related_season", "item")
        .first()
    )
    if existing is not None:
        return existing
    return Episode.objects.filter(
        external_id=external_id,
        provider_switch_origin=item,
        related_season__user_id=related_season.user_id,
        related_season__provider_switch_origin_id=related_season.item_id,
        related_season__related_tv__provider_switch_origin_id=TV.objects.filter(
            pk=related_season.related_tv_id,
        ).values("item_id")[:1],
    ).first()


def create_episode_watch(
    related_season,
    item,
    end_date,
    *,
    watch_operation_id=None,
    external_id=None,
    project_after_commit=False,
    **episode_fields,
):
    """Create one Episode watch, replaying a previously claimed private token.

    ``watch_operation_id`` is the private web-form token; ``external_id`` is
    the public client-supplied play id. Either one makes the call safe to
    retry: a replay returns the winning play with ``created=False`` instead of
    appending a second copy.
    """
    operation_id = normalize_watch_operation_id(watch_operation_id)
    if external_id is not None:
        external_id = str(external_id).strip() or None
    identity = {
        "user_id": related_season.user_id,
        "season_id": related_season.id,
        "item_id": item.id,
        "season": related_season,
    }

    def find_existing():
        if operation_id is not None:
            claimed = (
                Episode.objects.filter(watch_operation_id=operation_id)
                .select_related("related_season", "item")
                .first()
            )
            if claimed is not None:
                return _resolve_claimed_watch(claimed, **identity)
        if external_id is not None:
            existing = _find_external_episode(related_season, item, external_id)
            if existing is not None:
                return EpisodeWatchResult(episode=existing, created=False)
        return None

    def create_or_replay():
        if existing := find_existing():
            return existing

        try:
            with transaction.atomic():
                episode = Episode(
                    related_season=related_season,
                    item=item,
                    end_date=end_date,
                    watch_operation_id=operation_id,
                    external_id=external_id,
                    **episode_fields,
                )
                episode.save(
                    force_insert=True, project_after_commit=project_after_commit
                )
        except IntegrityError as error:
            if operation_id is None and external_id is None:
                if is_stale_switch_address(error):
                    raise EpisodeWatchConflictError from error
                raise
            if existing := find_existing():
                return existing
            raise EpisodeWatchConflictError from error
        return EpisodeWatchResult(episode=episode, created=True)

    return run_retryable_db_operation(
        create_or_replay,
        operation_name="episode watch",
        operation_logger=logger,
    ).value


def _reuse_or_save_season(related_season):
    """Reuse an existing row, including one hidden from active projections."""
    related_season.related_tv = related_season.get_tv()
    existing = (
        Season.all_objects.filter(
            related_tv=related_season.related_tv,
            item=related_season.item,
        )
        .select_related("item", "related_tv", "related_tv__item")
        .first()
    )
    if existing is not None:
        if existing.order_archived:
            existing.order_archived = False
            existing.save(update_fields=["order_archived"])
        return existing, False

    try:
        with transaction.atomic():
            related_season.save()
    except IntegrityError:
        existing = (
            Season.all_objects.filter(
                related_tv=related_season.related_tv,
                item=related_season.item,
            )
            .select_related("item", "related_tv", "related_tv__item")
            .first()
        )
        if existing is None:
            raise
        if existing.order_archived:
            existing.order_archived = False
            existing.save(update_fields=["order_archived"])
        return existing, False
    return related_season, True


def resolve_or_create_season(
    user,
    media_id,
    source,
    season_number,
    library_media_type="",
    *,
    prepare_only=False,
    status=Status.IN_PROGRESS.value,
    page_library_media_type="",
):
    """Return the user's tracked Season row, creating it if it doesn't exist.

    Mirrors the season auto-create behavior of the web episode actions:
    missing seasons are created In Progress (or ``status``) with
    metadata-derived title/image.
    """
    # "season"/"episode" name a row's shape, not a library the caller chose.
    if library_media_type in (MediaTypes.SEASON.value, MediaTypes.EPISODE.value):
        library_media_type = ""
    related_season = metadata_resolution.find_tracked_season(
        user,
        media_id,
        source,
        season_number,
        library_media_type=library_media_type or None,
    )
    if related_season is None:
        tv_with_seasons_metadata = services.get_media_metadata(
            "tv_with_seasons",
            media_id,
            source,
            [season_number],
        )
        season_metadata = tv_with_seasons_metadata.get(f"season/{season_number}")
        if not isinstance(season_metadata, dict):
            season_metadata = {}

        # Use season poster if available, otherwise fallback to TV show poster
        season_image = (
            season_metadata.get("image") or tv_with_seasons_metadata.get("image") or ""
        )

        item = metadata_resolution.get_or_create_tracked_season_item(
            media_id,
            source,
            season_number,
            provider=source,
            library_media_type=library_media_type
            or _default_season_bucket(
                user,
                media_id,
                source,
                page_library_media_type,
            ),
            metadata=None,
            defaults={
                **Item.title_fields_from_metadata(tv_with_seasons_metadata),
                "image": season_image,
            },
        )
        related_season = Season(
            item=item,
            user=user,
            score=None,
            status=status,
            notes="",
        )
        if prepare_only:
            # Ordered destinations belong to an already tracked show. Resolve
            # its identity without committing a tracking parent before sealing.
            related_season.related_tv = related_season.get_tv()
        else:
            related_season, created = _reuse_or_save_season(related_season)
            if created:
                logger.info(
                    "%s did not exist, it was created successfully.", related_season
                )
            else:
                logger.info("%s already existed and was reused.", related_season)

    _sync_library_media_type(related_season, library_media_type)
    return related_season


def _default_season_bucket(user, media_id, source, page_library_media_type):
    """Return the bucket for a new season when the caller names none (#2307).

    The library the user already tracks the show in wins, then the page the
    action came from. Otherwise it is anime only when the anime entry is the
    sole one we hold.
    """
    shows = Item.objects.filter(
        media_id=media_id,
        source=source,
        media_type=MediaTypes.TV.value,
    )
    buckets = set(
        shows.filter(tv__user=user).values_list("library_media_type", flat=True),
    )
    if not buckets:
        buckets = (
            {page_library_media_type}
            if page_library_media_type
            else set(shows.values_list("library_media_type", flat=True))
        )
    elif page_library_media_type in buckets:
        buckets = {page_library_media_type}
    if buckets == {MediaTypes.ANIME.value}:
        return MediaTypes.ANIME.value
    return MediaTypes.SEASON.value


def _sync_library_media_type(related_season, library_media_type):
    """Propagate an explicit library bucket to the season and TV items."""
    if not library_media_type:
        return
    item = related_season.item
    season_bucket = stored_bucket(item.media_type, library_media_type)
    if (
        item.library_media_type != season_bucket
        # The library already holds its own copy of this season; relabelling
        # this one would make a second.
        and not Item.objects.filter(
            media_id=item.media_id,
            source=item.source,
            media_type=item.media_type,
            season_number=item.season_number,
            library_media_type=season_bucket,
        ).exists()
    ):
        item.library_media_type = season_bucket
        item.save(update_fields=["library_media_type"])
    show_bucket = stored_bucket(MediaTypes.TV.value, library_media_type)
    if (
        related_season.related_tv
        and related_season.related_tv.item.library_media_type != show_bucket
    ):
        related_season.related_tv.item.library_media_type = show_bucket
        related_season.related_tv.item.save(update_fields=["library_media_type"])


def drop_episode(related_season, episode_number):
    """Mark an episode dropped — advances progress without watch history."""
    item = related_season.get_episode_item(episode_number)
    episode_record = Episode.objects.create(
        related_season=related_season,
        item=item,
        end_date=None,
        dropped=True,
        status=Status.DROPPED.value,
    )
    logger.info("%s dropped successfully.", episode_record)
    cache_utils.clear_library_view_caches(
        related_season.user_id,
        media_types=(MediaTypes.EPISODE.value,),
    )
    return episode_record
