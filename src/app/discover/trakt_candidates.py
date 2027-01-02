"""Trakt/TMDB external candidate fetching for Discover rows."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Count, Q

from app.discover import cache_repo
from app.discover.adapters import TMDB_ADAPTER, TRAKT_ADAPTER
from app.discover.filters import (
    exclude_tracked_items,
    get_feedback_keys_by_media_type,
    get_tracked_keys_by_media_type,
)
from app.discover.language import apply_language_preference
from app.discover.scoring import score_candidates
from app.discover.service_helpers import (
    MAX_ITEMS_PER_ROW,
    _model_for_media_type,
)
from app.models import MediaTypes, Sources, Status

if TYPE_CHECKING:
    from app.discover.schemas import CandidateItem

TRAKT_POPULAR_PAGE_SIZE = 100
TRAKT_POPULAR_PULL_STEP = 100
TRAKT_POPULAR_DEFAULT_PULL_TARGET = 100
TRAKT_POPULAR_MAX_PULL_TARGET = 2000
ADAPTIVE_PULL_TARGET_META_KEY = "adaptive_pull_target"
ROW_CACHE_SCHEMA_META_KEY = "schema_version"

MOVIE_CANON_ROW_SCHEMA_VERSION = 2
MOVIE_COMING_SOON_ROW_SCHEMA_VERSION = 1
HIGH_RATING_THRESHOLD = 7.0


def _clamp_adaptive_pull_target(value: int | None) -> int:
    if value is None:
        return TRAKT_POPULAR_DEFAULT_PULL_TARGET
    return max(TRAKT_POPULAR_PAGE_SIZE, min(int(value), TRAKT_POPULAR_MAX_PULL_TARGET))


def _get_cached_adaptive_pull_target(
    user_id: int, media_type: str, row_key: str
) -> int:
    cached_payload, _is_stale = cache_repo.get_row_cache(user_id, media_type, row_key)
    if not cached_payload:
        return TRAKT_POPULAR_DEFAULT_PULL_TARGET

    meta = cached_payload.get("meta")
    if not isinstance(meta, dict):
        return TRAKT_POPULAR_DEFAULT_PULL_TARGET

    try:
        return _clamp_adaptive_pull_target(int(meta.get(ADAPTIVE_PULL_TARGET_META_KEY)))
    except (TypeError, ValueError):
        return TRAKT_POPULAR_DEFAULT_PULL_TARGET


def _trakt_ranked_candidates(
    user,
    media_type: str,
    *,
    row_key: str,
    fetch_page,
    row_schema_version: int | None,
    seen_identities: set[tuple[str, str, str]] | None = None,
) -> tuple[list[CandidateItem], dict[str, int]]:
    blocked_statuses = {
        Status.COMPLETED.value,
        Status.DROPPED.value,
        Status.PLANNING.value,
    }
    tracked_keys = get_tracked_keys_by_media_type(
        user,
        media_type,
        statuses=blocked_statuses,
    )
    blocked_identities = set(tracked_keys)
    blocked_identities.update(get_feedback_keys_by_media_type(user, media_type))
    if seen_identities and row_key != "all_time_greats_unseen":
        blocked_identities.update(seen_identities)

    required_pull = _get_cached_adaptive_pull_target(user.id, media_type, row_key)
    page = 1
    seen_identities: set[tuple[str, str, str]] = set()
    candidates: list[CandidateItem] = []
    filtered_candidates: list[CandidateItem] = []
    first_success_pull: int | None = None

    while (
        len(candidates) < required_pull
        and len(candidates) < TRAKT_POPULAR_MAX_PULL_TARGET
    ):
        page_candidates = fetch_page(
            page=page,
            limit=TRAKT_POPULAR_PAGE_SIZE,
        )
        if not page_candidates:
            break

        count_before = len(candidates)
        for candidate in page_candidates:
            identity = candidate.identity()
            if identity in seen_identities:
                continue
            seen_identities.add(identity)
            candidates.append(candidate)

        # Pull further when a language filter leaves the row short.
        filtered_candidates = apply_language_preference(
            user,
            media_type,
            row_key,
            exclude_tracked_items(candidates, blocked_identities),
        )
        if len(filtered_candidates) >= MAX_ITEMS_PER_ROW and first_success_pull is None:
            first_success_pull = len(candidates)

        if len(page_candidates) < TRAKT_POPULAR_PAGE_SIZE:
            break

        if (
            len(candidates) >= required_pull
            and len(filtered_candidates) < MAX_ITEMS_PER_ROW
        ):
            required_pull = _clamp_adaptive_pull_target(
                required_pull + TRAKT_POPULAR_PULL_STEP
            )

        if len(candidates) == count_before:
            break

        page += 1

    if len(filtered_candidates) >= MAX_ITEMS_PER_ROW:
        next_pull_target = first_success_pull or len(candidates)
    else:
        next_pull_target = max(required_pull, len(candidates))
    next_pull_target = _clamp_adaptive_pull_target(next_pull_target)

    meta: dict[str, int] = {
        ADAPTIVE_PULL_TARGET_META_KEY: next_pull_target,
        "last_pulled_count": len(candidates),
        "last_filtered_count": len(filtered_candidates),
    }
    if row_schema_version is not None:
        meta[ROW_CACHE_SCHEMA_META_KEY] = row_schema_version
    return filtered_candidates, meta


def _trakt_canon_candidates(
    user,
    media_type: str,
    *,
    row_key: str,
    seen_identities: set[tuple[str, str, str]] | None = None,
) -> tuple[list[CandidateItem], dict[str, int]]:
    if media_type == MediaTypes.MOVIE.value:
        fetch_page = TRAKT_ADAPTER.movie_popular
        row_schema_version: int | None = MOVIE_CANON_ROW_SCHEMA_VERSION
    elif media_type == MediaTypes.TV.value:
        fetch_page = lambda *, page, limit: TRAKT_ADAPTER.show_popular(  # noqa: E731
            page=page,
            limit=limit,
            media_type=MediaTypes.TV.value,
        )
        row_schema_version = None
    elif media_type == MediaTypes.ANIME.value:
        fetch_page = lambda *, page, limit: TRAKT_ADAPTER.show_popular(  # noqa: E731
            page=page,
            limit=limit,
            media_type=MediaTypes.ANIME.value,
            trakt_genres=["anime"],
        )
        row_schema_version = None
    else:
        return [], {
            ADAPTIVE_PULL_TARGET_META_KEY: TRAKT_POPULAR_DEFAULT_PULL_TARGET,
            "last_pulled_count": 0,
            "last_filtered_count": 0,
        }

    return _trakt_ranked_candidates(
        user,
        media_type,
        row_key=row_key,
        fetch_page=fetch_page,
        row_schema_version=row_schema_version,
        seen_identities=seen_identities,
    )


def _trakt_anticipated_candidates(
    user,
    media_type: str,
    *,
    row_key: str,
    seen_identities: set[tuple[str, str, str]] | None = None,
) -> tuple[list[CandidateItem], dict[str, int]]:
    if media_type == MediaTypes.MOVIE.value:
        fetch_page = TRAKT_ADAPTER.movie_anticipated
        row_schema_version: int | None = MOVIE_COMING_SOON_ROW_SCHEMA_VERSION
    elif media_type == MediaTypes.TV.value:
        fetch_page = lambda *, page, limit: TRAKT_ADAPTER.show_anticipated(  # noqa: E731
            page=page,
            limit=limit,
            media_type=MediaTypes.TV.value,
        )
        row_schema_version = None
    elif media_type == MediaTypes.ANIME.value:
        fetch_page = lambda *, page, limit: TRAKT_ADAPTER.show_anticipated(  # noqa: E731
            page=page,
            limit=limit,
            media_type=MediaTypes.ANIME.value,
            trakt_genres=["anime"],
        )
        row_schema_version = None
    else:
        return [], {
            ADAPTIVE_PULL_TARGET_META_KEY: TRAKT_POPULAR_DEFAULT_PULL_TARGET,
            "last_pulled_count": 0,
            "last_filtered_count": 0,
        }

    return _trakt_ranked_candidates(
        user,
        media_type,
        row_key=row_key,
        fetch_page=fetch_page,
        row_schema_version=row_schema_version,
        seen_identities=seen_identities,
    )


def _select_recent_anchors(user, media_type: str, *, max_anchors: int = 3):
    model = _model_for_media_type(media_type)
    if not model:
        return []

    anchors = (
        model.objects.filter(user=user)
        .filter(
            Q(status=Status.COMPLETED.value) | Q(score__gte=8),
        )
        .select_related("item")
        .order_by("-end_date", "-progressed_at", "-created_at")[: max_anchors * 3]
    )

    selected = []
    seen_ids = set()
    for entry in anchors:
        if entry.item_id in seen_ids:
            continue
        selected.append(entry)
        seen_ids.add(entry.item_id)
        if len(selected) >= max_anchors:
            break

    return selected


def _select_top_picks_anchors(user, media_type: str, *, max_anchors: int = 5):
    """Anchor titles for similar-to-favorite sourcing.

    Blends all-time favorites (top explicit scores, queried globally — most
    entries are unrated, so a recency window rarely contains real ratings),
    household staples (global rewatch counts), and current phase (recent
    endorsed completions). A recent one-off completion is not evidence of a
    favorite worth anchoring similar-to queries on. Stable anchors keep the
    24h-cached related queries stable.
    """
    model = _model_for_media_type(media_type)
    if not model:
        return []

    selected = []
    seen_ids: set[int] = set()

    def take(ordered, count):
        taken = 0
        for entry in ordered:
            if len(selected) >= max_anchors or taken >= count:
                return
            if not entry.item_id or entry.item_id in seen_ids:
                continue
            selected.append(entry)
            seen_ids.add(entry.item_id)
            taken += 1

    top_scored = list(
        model.objects.filter(user=user, score__gte=8)
        .select_related("item")
        .order_by("-score", "-end_date", "-created_at")[: max_anchors * 2],
    )

    rewatched_item_ids = [
        row["item_id"]
        for row in model.objects.filter(
            user=user,
            status=Status.COMPLETED.value,
        )
        .values("item_id")
        .annotate(watch_count=Count("id"))
        .filter(watch_count__gte=2)
        .order_by("-watch_count")[: max_anchors * 2]
        if row.get("item_id")
    ]
    rewatch_entries_by_item = {}
    for entry in model.objects.filter(
        user=user,
        item_id__in=rewatched_item_ids,
        status=Status.COMPLETED.value,
    ).select_related("item"):
        rewatch_entries_by_item.setdefault(entry.item_id, entry)
    by_rewatch = [
        rewatch_entries_by_item[item_id]
        for item_id in rewatched_item_ids
        if item_id in rewatch_entries_by_item
    ]

    recent = list(
        model.objects.filter(user=user, status=Status.COMPLETED.value)
        .select_related("item")
        .order_by("-end_date", "-progressed_at", "-created_at")[: max_anchors * 8],
    )
    rewatched_id_set = set(rewatched_item_ids)
    endorsed_recent = [
        entry
        for entry in recent
        if (entry.score is not None and float(entry.score) >= HIGH_RATING_THRESHOLD)
        or entry.item_id in rewatched_id_set
    ]

    take(top_scored, 2)
    take(by_rewatch, 2)
    take(endorsed_recent, max_anchors)
    take(recent, max_anchors)
    return selected


def _anchor_tmdb_id(item) -> str | None:
    """Return the TMDB id of a tracked title, or None when it has none.

    Another provider's id can be a plain number too, and TMDB would answer with
    recommendations for whatever title owns that number there.
    """
    if item.source == Sources.TMDB.value:
        return str(item.media_id)
    tmdb_id = (item.provider_external_ids or {}).get("tmdb_id")
    return str(tmdb_id) if tmdb_id else None


def _related_candidates_for_anchors(
    anchors,
    media_type: str,
    *,
    row_key: str,
    source_reason: str,
) -> list[CandidateItem]:
    candidates: list[CandidateItem] = []
    seen = set()

    for anchor in anchors:
        tmdb_id = _anchor_tmdb_id(anchor.item)
        if tmdb_id is None:
            continue
        related = TMDB_ADAPTER.related(media_type, tmdb_id, limit=120)
        for candidate in related:
            identity = candidate.identity()
            if identity in seen:
                continue
            seen.add(identity)
            candidate.row_key = row_key
            candidate.anchor_title = anchor.item.title
            candidate.source_reason = source_reason.format(
                anchor_title=anchor.item.title
            )
            candidates.append(candidate)

    return candidates


def _top_profile_genres(profile_payload: dict, *, limit: int = 3) -> list[str]:
    genre_affinity = profile_payload.get("genre_affinity") or {}
    if not genre_affinity:
        return []

    # Discount genres that only ever ride along with a dominant genre (e.g.
    # "Comedy" trailing "Animation" on nearly every animated-family title)
    # rather than being independently sought — genre_primacy_ratio is the
    # fraction of a genre's affinity weight earned by leading (being the
    # first-listed TMDB genre) rather than trailing as a co-tag.
    primacy_ratio = profile_payload.get("genre_primacy_ratio") or {}

    return [
        genre
        for genre, _ in sorted(
            genre_affinity.items(),
            key=lambda item: item[1] * primacy_ratio.get(item[0], 0.0),
            reverse=True,
        )[:limit]
    ]


def _genre_discovery_candidates(
    media_type: str,
    row_key: str,
    profile_payload: dict,
    *,
    genres: list[str] | None = None,
    apply_scoring: bool = True,
) -> list[CandidateItem]:
    target_genres = genres or _top_profile_genres(profile_payload, limit=3)
    if not target_genres:
        return []

    candidates = TMDB_ADAPTER.genre_discovery(media_type, target_genres, limit=120)
    for candidate in candidates:
        candidate.row_key = row_key
        candidate.source_reason = "Genre affinity"

    if apply_scoring:
        score_candidates(candidates, profile_payload)

    return candidates


def _merge_unique_candidates(
    *candidate_sets: list[CandidateItem],
) -> list[CandidateItem]:
    merged: list[CandidateItem] = []
    seen: set[tuple[str, str, str]] = set()
    for candidate_set in candidate_sets:
        for candidate in candidate_set:
            identity = candidate.identity()
            if identity in seen:
                continue
            seen.add(identity)
            merged.append(candidate)
    return merged


def _related_row_candidates(
    user, media_type: str, row_key: str, profile_payload: dict
) -> list[CandidateItem]:
    anchors = _select_recent_anchors(user, media_type, max_anchors=3)
    candidates = _related_candidates_for_anchors(
        anchors,
        media_type,
        row_key=row_key,
        source_reason="Because you watched {anchor_title}",
    )

    score_candidates(candidates, profile_payload)
    return candidates
