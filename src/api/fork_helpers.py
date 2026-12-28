# FORK: overlay module — extends the upstream-owned dicts in api/helpers.py
# with the fork-only media types (music, podcast, comicissue) at app-ready
# time, so upstream's files stay byte-close to feat/add-api for mergeability.
from http import HTTPStatus as HTTP  # noqa: N814
from urllib.parse import urlencode

from django.apps import apps
from django.db.models import Exists, OuterRef
from django.urls import reverse
from rest_framework.exceptions import APIException
from rest_framework.response import Response

from app.collection_views import _resolve_collection_item
from app.helpers import extract_release_datetime
from app.models import (
    BasicMedia,
    CollectionEntry,
    ComicIssue,
    Item,
    MediaTypes,
    MoviePlay,
    Music,
    Podcast,
    PodcastPlay,
    Sources,
    Video,
)
from app.providers import services
from app.services import metadata_resolution

from . import helpers

FORK_MEDIA_MODELS = {
    MediaTypes.MUSIC.value: Music,
    MediaTypes.PODCAST.value: Podcast,
    MediaTypes.COMIC_ISSUE.value: ComicIssue,
    MediaTypes.VIDEO.value: Video,
}

FORK_VALID_SOURCES = {
    MediaTypes.MUSIC.value: [Sources.MUSICBRAINZ.value, Sources.MANUAL.value],
    MediaTypes.PODCAST.value: [
        Sources.POCKETCASTS.value,
        Sources.GPODDER.value,
        Sources.AUDIOBOOKSHELF.value,
    ],
    MediaTypes.COMIC_ISSUE.value: [
        Sources.COMICVINE.value,
        Sources.GCD.value,
        Sources.MANUAL.value,
    ],
    MediaTypes.VIDEO.value: [Sources.YOUTUBE.value],
}

# FORK: sources the fork resolves for a media type upstream *already* lists.
# Kept apart from FORK_VALID_SOURCES because that dict is applied with
# `setdefault`, which can introduce a media type but never extend one. Every
# entry here has a matching branch in `services.get_media_metadata` — keep the
# two in step, or the API will accept a source it cannot then resolve.
FORK_EXTRA_SOURCES = {
    # TVDB series, season and episode metadata. Also the source Plex writes
    # for sports and anything else TMDB does not carry.
    MediaTypes.TV.value: [Sources.TVDB.value],
    MediaTypes.SEASON.value: [Sources.TVDB.value],
    MediaTypes.EPISODE.value: [Sources.TVDB.value],
    # Anime resolves from all three: MAL natively, TMDB and TVDB through the
    # grouped-anime route.
    MediaTypes.ANIME.value: [Sources.TMDB.value, Sources.TVDB.value],
    # Books a sync server holds that no book provider knows. They resolve from
    # the local Item; without them the apps cannot open or track one.
    MediaTypes.BOOK.value: [
        Sources.AUDIOBOOKSHELF.value,
        Sources.PLEX.value,
        Sources.STORYTELLER.value,
    ],
}

_MODIFIABLE_FIELDS = {
    "score", "status", "progress", "start_date", "end_date", "notes",
    "entry_source", "review_visibility", "review_contains_spoilers",
}


# FORK: sort vocabulary for consumption-history endpoints (upstream TODO:
# "missing sorting"). Values reuse the aggregated-sort names where they apply.
_HISTORY_SORT_KEYS = {
    "started": lambda media: (
        getattr(media, "start_date", None) is None,
        getattr(media, "start_date", None),
    ),
    "ended": lambda media: (
        getattr(media, "end_date", None) is None,
        getattr(media, "end_date", None),
    ),
    "added": lambda media: (
        getattr(media, "created_at", None) is None,
        getattr(media, "created_at", None),
    ),
    "score": lambda media: (
        getattr(media, "score", None) is None,
        getattr(media, "score", None),
    ),
}


def sort_history_results(request, results):
    """Sort consumption-history rows by the optional `sort` query param.

    Accepts `started`, `ended`, `added`, `score`, each with an optional `-`
    prefix for descending order. Returns (results, error_response).
    """
    sort = request.GET.get("sort")
    if sort in (None, ""):
        return results, None
    descending = sort.startswith("-")
    key_name = sort[1:] if descending else sort
    key = _HISTORY_SORT_KEYS.get(key_name)
    if key is None:
        valid = ", ".join(sorted(_HISTORY_SORT_KEYS))
        return None, Response(
            {"detail": f"Invalid sort. Valid values: {valid} (prefix '-' to reverse)."},
            status=HTTP.BAD_REQUEST,
        )
    return sorted(results, key=key, reverse=descending), None


def may_use_manual_title(user, media_type, media_id):
    """Whether this viewer may read and track an existing manual title.

    Manual items have no owner column: a title belongs to whoever tracks it.
    A copy in the viewer's collection also counts while nobody else tracks the
    title, so collecting another person's title by id does not open it.
    """
    tv_family = (MediaTypes.TV.value, MediaTypes.SEASON.value, MediaTypes.EPISODE.value)
    types = tv_family if media_type in tv_family else (media_type,)
    items = Item.objects.filter(
        source=Sources.MANUAL.value, media_id=str(media_id), media_type__in=types,
    )
    # An episode row has no user of its own; its season row covers it.
    trackers = [
        apps.get_model("app", kind).objects.filter(item__in=items.filter(media_type=kind))
        for kind in types
        if kind != MediaTypes.EPISODE.value
    ]
    if any(rows.filter(user=user).exists() for rows in trackers):
        return True
    return (
        CollectionEntry.objects.filter(user=user, item__in=items).exists()
        and not any(rows.exists() for rows in trackers)
    )


def request_library(
    user, media_id, media_type, source, season_number=None, episode_number=None,
    library_media_type=None,
):
    """Return the library a request for one title means.

    A show or season asked for without a library means the TV one, unless the
    viewer only tracks it as grouped anime. Clients such as the phone app do not
    always know which library a show is filed in.
    """
    if library_media_type or media_type not in (
        MediaTypes.TV.value, MediaTypes.SEASON.value, MediaTypes.EPISODE.value,
    ):
        return library_media_type
    args = (user, media_id, media_type, source, season_number, episode_number)
    if BasicMedia.objects.filter_media(*args).exists():
        return None
    anime = MediaTypes.ANIME.value
    if BasicMedia.objects.filter_media(*args, library_media_type=anime).exists():
        return anime
    return None


def viewer_media(
    user, media_id, media_type, source, season_number=None, episode_number=None,
    library_media_type=None,
):
    """Return the viewer's entries for one title, in the library they use."""
    args = (user, media_id, media_type, source, season_number, episode_number)
    return BasicMedia.objects.filter_media(
        *args, request_library(*args, library_media_type),
    )


def viewer_media_prefetch(
    user, media_id, media_type, source, season_number=None, episode_number=None,
    library_media_type=None, **options,
):
    """Return ``viewer_media`` with related rows prefetched."""
    args = (user, media_id, media_type, source, season_number, episode_number)
    return BasicMedia.objects.filter_media_prefetch(
        *args, request_library(*args, library_media_type), **options,
    )


def history_trackers(viewer, media_id, media_type, source, *, library_media_type=None, separate=False):
    """Scope history to the viewer before reading the addressed movie's aliases."""
    trackers = viewer_media(
        viewer, media_id, media_type, source, library_media_type=library_media_type,
    )
    if media_type != MediaTypes.MOVIE.value or separate:
        return trackers
    anchor = (
        Item.objects.filter(
            media_id=media_id, media_type=media_type, source=source,
            library_media_type=library_media_type or media_type,
        )
        .select_related("floppy_identity")
        .first()
    )
    identity = getattr(anchor, "floppy_identity", None)
    if identity is None or not identity.has_relationships:
        return trackers
    from app.services.floppy_identity import member_item_ids

    return trackers.model.objects.filter(
        user_id=viewer.pk, item_id__in=member_item_ids(identity, viewer),
    )


def movie_plays_for_history(user_medias, media_type):
    """List every real play and each original tracker without a child play."""
    if media_type != MediaTypes.MOVIE.value:
        return None
    plays = list(
        MoviePlay.objects.filter(movie__in=user_medias)
        .select_related("movie__item").defer("movie__item__watch_providers")
    )
    if not plays:
        return None
    tracker_only = user_medias.filter(
        ~Exists(MoviePlay.objects.filter(movie_id=OuterRef("pk")))
    ).select_related("item").defer("item__watch_providers")
    return [*plays, *tracker_only]


def movie_history_address(row):
    """Distinguish a tracker record from a play with the same numeric key."""
    play = isinstance(row, MoviePlay)
    item = row.movie.item if play else row.item
    path = reverse(
        "api_media_consumption_entry_detail",
        kwargs={
            "media_type": MediaTypes.MOVIE.value,
            "source": item.source,
            "media_id": item.media_id,
            "consumption_id": row.pk,
        },
    )
    target = {"record_type": "movie_play"} if play else {"tracker_item_id": item.pk}
    return {
        "record_type": "movie_play" if play else "movie_tracker",
        "edit_url": f"{path}?{urlencode(target)}",
    }


class AmbiguousMovieHistoryEntry(APIException):
    """A bare numeric key identifies both a play and an old tracker row."""

    status_code = HTTP.CONFLICT
    default_detail = "More than one movie history entry has this ID. Use its edit_url."
    default_code = "ambiguous_history_entry"


def podcast_plays_for_history(user_medias, media_type):
    """Return the PodcastPlay rows of a tracked episode, or None if it has none.

    A podcast listen is a PodcastPlay and its id is the consumption_id, so one
    listening session stays one consumption from In Progress to Completed.
    """
    if media_type != MediaTypes.PODCAST.value:
        return None
    plays = list(
        PodcastPlay.objects.filter(podcast__in=list(user_medias)).order_by(
            "-end_date",
            "-id",
        ),
    )
    return plays or None


def history_movie_play(user_medias, play_id):
    """Find the exact play within the caller's eligible movie trackers."""
    return (
        MoviePlay.objects.filter(movie__in=user_medias, pk=play_id)
        .select_related("movie")
        .first()
    )


def resolve_consumption_entry(
    user_medias, media_type, consumption_id, *, tracker_item_id=None, record_type=None,
):
    """Resolve an entry id the same way `.../history/` lists it.

    Once a movie has MoviePlay rows its history is served only from those
    rows, so only a MoviePlay id is valid then. Movie and MoviePlay use
    independent id sequences and can collide, so checking the Movie row first
    let an entry id resolve to the movie and delete it. Untouched movies keep
    the single tracker row.
    """
    if record_type is not None and (
        record_type != "movie_play"
        or media_type != MediaTypes.MOVIE.value
        or tracker_item_id is not None
    ):
        return None
    if tracker_item_id is not None:
        from app.media_list_entry_grouping import ENTRY_GROUPING_PREFERENCE_FIELDS

        try:
            tracker_item_id = int(tracker_item_id)
        except (TypeError, ValueError):
            return None
        return user_medias.filter(
            pk=consumption_id, item_id=tracker_item_id,
            item__library_media_type__in=ENTRY_GROUPING_PREFERENCE_FIELDS,
        ).first()
    if media_type == MediaTypes.PODCAST.value:
        play = PodcastPlay.objects.filter(
            podcast__in=list(user_medias),
            id=consumption_id,
        ).first()
        if play is not None or PodcastPlay.objects.filter(
            podcast__in=list(user_medias),
        ).exists():
            return play
    if media_type == MediaTypes.MOVIE.value:
        play = history_movie_play(user_medias, consumption_id)
        if record_type == "movie_play":
            return play
        tracker = user_medias.filter(
            ~Exists(MoviePlay.objects.filter(movie_id=OuterRef("pk"))), pk=consumption_id,
        ).first()
        if play is not None and tracker is not None:
            raise AmbiguousMovieHistoryEntry
        return play or tracker
    return user_medias.filter(id=consumption_id).first()


def get_or_create_provider_item(
    media_type,
    source,
    media_id,
    *,
    user=None,
    season_number=None,
    episode_number=None,
    library_media_type=None,
):
    """Return ``(item, error_response)`` for a provider id.

    An item Floppy has never seen is created from provider metadata, the same
    way the web UI creates one, so an external client can address a title by
    its provider id without tracking it first. Metadata is fetched in the
    user's preferred language.
    """
    item = helpers.resolve_item_queryset(
        media_id,
        source,
        media_type,
        season_number=season_number,
        episode_number=episode_number,
        library_media_type=library_media_type,
    ).first()
    if item is not None:
        return item, None

    not_found = Response({"detail": "Media not found."}, status=HTTP.NOT_FOUND)
    if source == Sources.MANUAL.value or metadata_resolution.is_grouped_anime_route(
        media_type,
        source=source,
    ):
        # Grouped anime is stored as TV in the anime bucket, which the
        # list and collection lookups by "anime" cannot find, so it is not
        # created on demand.
        return None, not_found

    try:
        metadata = services.get_media_metadata(
            media_type,
            media_id,
            source,
            [season_number] if season_number is not None else None,
            episode_number=episode_number,
            language=metadata_resolution.metadata_language_default(user),
        )
    except services.ProviderAPIError as error:
        if error.status_code == HTTP.NOT_FOUND:
            return None, not_found
        return None, Response(
            {"detail": f"Could not reach {error.provider_label}."},
            status=HTTP.BAD_GATEWAY,
        )
    if not metadata:
        return None, not_found

    item, _ = _resolve_collection_item(
        source,
        media_type,
        media_id,
        season_number,
        episode_number,
        metadata=metadata,
    )
    # A client matches titles by year and by cross-provider ids, so store both
    # now instead of waiting for a later metadata refresh.
    release_datetime = extract_release_datetime(metadata)
    if release_datetime and item.release_datetime is None:
        item.release_datetime = release_datetime
        item.save(update_fields=["release_datetime"])
    if season_number is None and episode_number is None:
        metadata_resolution.upsert_provider_links(
            item,
            metadata,
            provider=source,
            provider_media_type=media_type,
        )
    return item, None


def install_fork_media_types():
    """Register fork media types in the upstream lookup tables (idempotent)."""
    helpers.MEDIA_TYPE_MODEL_MAP.update(FORK_MEDIA_MODELS)
    helpers.MEDIA_TYPE_COMPLETE_MODEL_MAP.update(FORK_MEDIA_MODELS)
    # The VALID_LISTs are module-level list objects imported by name elsewhere;
    # mutate them in place so every importer sees the additions.
    helpers.MEDIA_TYPE_VALID_LIST[:] = list(helpers.MEDIA_TYPE_MODEL_MAP)
    helpers.MEDIA_TYPE_COMPLETE_VALID_LIST[:] = list(
        helpers.MEDIA_TYPE_COMPLETE_MODEL_MAP,
    )
    for media_type in FORK_MEDIA_MODELS:
        helpers.MEDIA_MODIFIABLE_FIELDS.setdefault(media_type, set(_MODIFIABLE_FIELDS))
    for media_type, sources in FORK_VALID_SOURCES.items():
        helpers.VALID_SOURCES.setdefault(media_type, list(sources))
    # Extend the entries upstream already owns, rather than defaulting them.
    # The lists are mutated in place for the same reason MEDIA_TYPE_VALID_LIST
    # is: they are module-level objects other modules hold references to.
    for media_type, extra in FORK_EXTRA_SOURCES.items():
        valid = helpers.VALID_SOURCES.setdefault(media_type, [])
        valid.extend(source for source in extra if source not in valid)
    # Episodes support the shared tracker fields plus the legacy dropped flag.
    helpers.MEDIA_MODIFIABLE_FIELDS[MediaTypes.EPISODE.value] |= _MODIFIABLE_FIELDS | {
        "dropped"
    }
