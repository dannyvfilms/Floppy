from collections import defaultdict
from contextlib import contextmanager
from itertools import batched
from uuid import UUID

from django.db import transaction
from django.db.models import (
    BigIntegerField,
    Case,
    Exists,
    F,
    OuterRef,
    Q,
    Subquery,
    When,
)
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone

from app.fork_services_episode import (
    EpisodeWatchConflictError,
    create_episode_watch,
)
from app.models import (
    TV,
    Anime,
    Episode,
    FloppyIdentity,
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    Season,
    Status,
)
from app.services.floppy_identity import (
    can_view_identity,
    edition_identities,
    group_member_identities,
    identity_group_expression,
    member_identities,
)
from app.services.sync_lock import lock_identity_graph, state_transaction
from users import rating_scales

MISSING_SOURCE = "missing_source"
UNSUPPORTED_WATCH = "unsupported_watch"
WATCH_CONFLICT = "watch_conflict"
EDITION_REQUIRED = "edition_required"
INVALID_EDITION = "invalid_edition"
INVALID_ENTRY = "invalid_entry"


class IdentityWatchError(ValueError):
    """A permanent address or selected edition cannot accept this watch."""

    def __init__(self, code):
        """Carry the public, machine-readable refusal reason."""
        self.code = code
        super().__init__(code)


@contextmanager
def addressed_watch_transaction(actor):
    """Keep relationship membership and owner state fixed through an addressed write."""
    with transaction.atomic():
        lock_identity_graph()
        with state_transaction(actor.pk):
            yield


def effective_play_item(fallback):
    """Resolve a manual anchor or the current binding of a viewer-owned source play."""
    from integrations.external_references import source_playback_item_id

    return Case(
        When(addressed_identity__isnull=False, then=F("addressed_identity__item_id")),
        default=source_playback_item_id(fallback=fallback),
        output_field=BigIntegerField(),
    )


# Bounded batches stay below the estimated cost at which PostgreSQL compiles a query.
_PLAY_BATCH = 250


def _reachable_play_ids(plays, *, item_ids, identity_ids, fallback="item_id"):
    """Return the plays that could resolve to these items or identities.

    One small indexed read per column ``effective_play_item`` can resolve to.
    Applying the exact rules to every play a viewer owns instead reads their
    whole history to show one title, which takes a slow disk a minute (#2649).
    """
    reachable = set()
    for route in (
        Q(**{f"{fallback}__in": item_ids}),
        Q(source_event__source_item_id__in=item_ids),
        Q(source_event__reference__corrected_item_id__in=item_ids),
        Q(addressed_identity_id__in=identity_ids),
    ):
        reachable.update(plays.filter(route).order_by().values_list("pk", flat=True))
    return reachable


def _addressed_play_queryset(queryset, members, *, fallback):
    from integrations.external_references import source_playback_item_id

    members = list(members.order_by().values_list("pk", "item_id"))
    identity_ids = [pk for pk, _ in members]
    item_ids = [item_id for _, item_id in members if item_id]
    reachable = _reachable_play_ids(
        queryset, item_ids=item_ids, identity_ids=identity_ids, fallback=fallback
    )
    return (
        queryset.filter(pk__in=reachable)
        .annotate(effective_source_item_id=source_playback_item_id(fallback=fallback))
        .filter(
            Q(addressed_identity_id__in=identity_ids)
            | Q(
                addressed_identity__isnull=True,
                effective_source_item_id__in=item_ids,
            )
        )
    )


def episode_plays(identity, viewer):
    """Read each active play once and keep its original tracker and owner."""
    members = member_identities(identity, viewer)
    return (
        _addressed_play_queryset(
            Episode.objects.filter(related_season__user_id=viewer.pk),
            members,
            fallback="item_id",
        )
        .select_related("item", "related_season", "related_season__item")
        .order_by(F("end_date").desc(nulls_last=True), "-created_at", "-pk")
    )


def episode_row_addresses(items, viewer):
    """Select the physical episode address and flag rows requiring a scoped watch read."""
    from integrations.models import SourcePlaybackEvent

    events = SourcePlaybackEvent.objects.filter(user=viewer, episode_play__isnull=False)
    manual = Episode.objects.filter(
        related_season__user=viewer, addressed_identity__isnull=False
    )
    return items.annotate(
        published_episode_id=F("floppy_identity__pk"),
        needs_watch_summary=(
            Q(floppy_identity__has_relationships=True)
            | Exists(events.filter(source_item_id=OuterRef("pk")))
            | Exists(events.filter(reference__corrected_item_id=OuterRef("pk")))
            | Exists(events.filter(episode_play__item_id=OuterRef("pk")))
            | Exists(manual.filter(item_id=OuterRef("pk")))
            | Exists(manual.filter(addressed_identity__item_id=OuterRef("pk")))
        ),
    )


def episode_row_watch_summaries(viewer, items):
    """Return explicit zeroes for detached rows. Plain physical rows keep their pass history."""
    requested = [
        item.pk for item in items if item is not None and item.needs_watch_summary
    ]
    if not requested:
        return {}
    summaries = episode_watch_summary(viewer, requested, include_latest=True)
    return {item_id: summaries.get(item_id, {"count": 0}) for item_id in requested}


def _grouped_episode_watches(viewer, *, exclude_rating_only=False):
    filters = {
        "related_season__user_id": viewer if isinstance(viewer, int) else viewer.pk
    }
    if exclude_rating_only:
        filters["rating_only"] = False
    return (
        Episode.objects.filter(Episode.watch_q(), **filters)
        .annotate(watched_item_id=effective_play_item("item_id"))
        .annotate(
            history_group=identity_group_expression(
                viewer,
                item_field="watched_item_id",
                identity_field="addressed_identity_id",
            )
        )
        .order_by()
    )


def episode_watch_summary(viewer, item_ids, *, include_latest=False):
    """Count exact completed plays in the visible episode groups on this page."""
    items = Item.objects.filter(pk__in=item_ids)
    groups = dict(
        items.annotate(history_group=identity_group_expression(viewer)).values_list(
            "pk", "history_group"
        )
    )
    if not groups:
        return {}
    members = list(
        group_member_identities(items, viewer).values_list("pk", "item_id")
    )
    viewer_id = viewer if isinstance(viewer, int) else viewer.pk
    candidates = _reachable_play_ids(
        Episode.objects.filter(related_season__user_id=viewer_id),
        item_ids=set(groups) | {item_id for _, item_id in members if item_id},
        identity_ids=[pk for pk, _ in members],
    )
    wanted = set(groups.values())
    plays = defaultdict(list)
    completed = _grouped_episode_watches(viewer, exclude_rating_only=True)
    for batch in batched(candidates, _PLAY_BATCH):
        for group, *play in completed.filter(pk__in=batch).values_list(
            "history_group", "end_date", "created_at", "pk", "start_date", "notes"
        ):
            if group in wanted:
                plays[group].append(play)
    summaries = {}
    for group, rows in plays.items():
        # Latest dated play first; an undated one counts only when none has a date.
        end, _created, _pk, start, notes = max(
            rows, key=lambda row: (row[0] is not None, row[0] or row[1], *row[1:3])
        )
        summaries[group] = (
            {
                "count": len(rows),
                "end_date": end,
                "start_date": start,
                "notes": notes != "",
            }
            if include_latest
            else (len(rows), end)
        )
    return {
        item_id: summaries[group]
        for item_id, group in groups.items()
        if group in summaries
    }


def _show_watches(tv, target_items, target_ids):
    """Return the watched title groups and the items this show's own plays retain."""
    viewer_id = tv.user_id
    members = list(
        group_member_identities(target_items, viewer_id).values_list("pk", "item_id")
    )
    item_ids = target_ids | {item_id for _, item_id in members if item_id}
    plays = Episode.objects.filter(related_season__user_id=viewer_id).order_by()
    # The exact rules run only on the few plays that could count for this show.
    candidates = _reachable_play_ids(
        plays, item_ids=item_ids, identity_ids=[pk for pk, _ in members]
    )
    candidates.update(
        plays.filter(related_season__related_tv_id=tv.pk).values_list("pk", flat=True)
    )
    watched_groups, retained_items = set(), set()
    completed = _grouped_episode_watches(viewer_id).filter(
        Q(watched_item_id__isnull=False) | Q(addressed_identity__isnull=False)
    )
    for batch in batched(candidates, _PLAY_BATCH):
        for group, item_id, watched_item_id, tv_id in completed.filter(
            pk__in=batch
        ).values_list(
            "history_group", "item_id", "watched_item_id", "related_season__related_tv_id"
        ):
            watched_groups.add(group)
            if tv_id == tv.pk and watched_item_id == item_id:
                retained_items.add(item_id)
    return watched_groups, retained_items


def completed_addresses(tv, *, listed=(), focus_season=None):
    """Return completed positions and duplicate catalog slots for the viewer."""
    viewer_id = tv.user_id
    anime = Q(library_media_type=MediaTypes.ANIME.value)
    target_items = Item.objects.filter(
        Q(
            media_type=MediaTypes.EPISODE.value,
            source=tv.tracking_source,
            media_id=tv.tracking_media_id,
            episode_order_id=tv.active_episode_order_id,
        )
        & (anime if tv.item.library_media_type == MediaTypes.ANIME.value else ~anime)
    ).order_by()
    # Small statements on purpose. As one statement PostgreSQL repeated the
    # play-resolution rules throughout it and spent seconds compiling the result.
    target_ids = set(target_items.values_list("pk", flat=True))
    watched_groups, retained_items = _show_watches(tv, target_items, target_ids)
    coordinates = list(
        {
            (season, episode, group, completed)
            for pk, season, episode, group, linked in Item.objects.filter(
                pk__in=target_ids | retained_items
            )
            .order_by()
            .values_list(
                "pk",
                "season_number",
                "episode_number",
                identity_group_expression(viewer_id),
                "floppy_identity__has_relationships",
            )
            if (completed := group in watched_groups or pk in retained_items) or linked
        }
    )
    coordinates.sort(
        key=lambda row: (
            tuple(row[:2]) not in listed,
            row[0] != focus_season,
            row[0] == 0,
            row[0] if row[0] is not None else -1,
            row[1] if row[1] is not None else -1,
        )
    )
    watched_positions, aliases = defaultdict(set), defaultdict(set)
    representatives = {}
    for season_number, episode_number, group, is_completed in coordinates:
        if season_number is None or episode_number is None:
            continue
        position = (season_number, episode_number)
        representative = representatives.setdefault(group, position)
        if representative != position:
            aliases[season_number].add(episode_number)
        if is_completed:
            watched_positions[representative[0]].add(representative[1])
    return watched_positions, aliases


def include_episode_addresses(queryset, *, fallback="item_id"):
    """Include the current reading address without changing a history play's source."""
    return queryset.annotate(
        history_effective_item_id=effective_play_item(fallback)
    ).annotate(
        history_floppy_id=Coalesce(
            "addressed_identity_id",
            Subquery(
                FloppyIdentity.objects.filter(
                    item_id=OuterRef("history_effective_item_id")
                ).values("pk")[:1]
            ),
        ),
    )


def season_for_address(actor, item):
    """Select the exact order and library bucket carried by the permanent episode."""
    if item.episode_order_id:
        season = Season.objects.filter(
            user=actor,
            related_tv__active_episode_order_id=item.episode_order_id,
            item__episode_order_id=item.episode_order_id,
            item__season_number=item.season_number,
        ).first()
        if season is None:
            raise IdentityWatchError(MISSING_SOURCE)
        return season

    lookup = {
        "source": item.source,
        "media_id": item.media_id,
        "episode_order": None,
        "episode_number": None,
    }
    anime = item.library_media_type == "anime"
    show, _ = Item.objects.get_or_create(
        **lookup,
        media_type="tv",
        season_number=None,
        library_media_type="anime" if anime else "tv",
        defaults={"title": item.series_name or item.media_id, "image": item.image},
    )
    tv, _ = TV.objects.get_or_create(
        user=actor, item=show, defaults={"status": Status.IN_PROGRESS.value}
    )
    if tv.active_episode_order_id:
        raise IdentityWatchError(MISSING_SOURCE)
    season_item, _ = Item.objects.get_or_create(
        **lookup,
        media_type="season",
        season_number=item.season_number,
        library_media_type="anime" if anime else "season",
        defaults={"title": show.title, "series_name": show.title, "image": show.image},
    )
    season, _ = Season.objects.get_or_create(
        user=actor,
        item=season_item,
        related_tv=tv,
        defaults={"status": Status.IN_PROGRESS.value},
    )
    return season


def _find_watch_by_operation(actor, operation_id):
    lookups = (
        (
            MoviePlay.objects.filter(
                movie__user=actor, external_id=f"floppy:{operation_id}"
            ).select_related("movie"),
            lambda row: row.movie.user_id,
        ),
        (
            Episode.all_objects.filter(watch_operation_id=operation_id).select_related(
                "related_season"
            ),
            lambda row: row.related_season.user_id,
        ),
        (
            Anime.all_objects.filter(watch_operation_id=operation_id),
            lambda row: row.user_id,
        ),
    )
    for queryset, owner_of in lookups:
        prior = queryset.first()
        if prior is not None:
            if owner_of(prior) != actor.pk:
                raise IdentityWatchError(WATCH_CONFLICT)
            return prior
    return None


def record_addressed_watch(
    actor,
    identity,
    edition=None,
    *,
    played_at=None,
    undated=False,
    operation_id=None,
    entry=None,
):
    """Write a single watch at the selected edition, anchored to the original address."""
    if not getattr(actor, "is_authenticated", False) or not can_view_identity(
        identity, actor
    ):
        raise IdentityWatchError(MISSING_SOURCE)
    if identity.kind not in ("movie", "episode"):
        raise IdentityWatchError(UNSUPPORTED_WATCH)
    if operation_id is not None:
        try:
            operation_id = UUID(str(operation_id))
        except (TypeError, ValueError) as exc:
            raise IdentityWatchError(WATCH_CONFLICT) from exc
    # No date means now, unless the caller says the date is not known. A movie
    # without one is an ordinary entry, not a dated play.
    if undated and (played_at or identity.kind == "movie"):
        raise IdentityWatchError(INVALID_ENTRY)
    at = None if undated else played_at or timezone.now()
    with addressed_watch_transaction(actor):
        if operation_id and (prior := _find_watch_by_operation(actor, operation_id)):
            if prior.addressed_identity_id != identity.pk or (
                edition and edition.pk != prior.selected_edition_id
            ):
                raise IdentityWatchError(WATCH_CONFLICT)
            return prior, False
        choices = {
            candidate.pk: candidate
            for candidate in edition_identities(identity, actor)
            if candidate.item_id and can_view_identity(candidate, actor)
        }
        if edition is None and len(choices) > 1:
            raise IdentityWatchError(EDITION_REQUIRED)
        if edition is not None and edition.pk not in choices:
            raise IdentityWatchError(INVALID_EDITION)
        if not identity.item_id:
            raise IdentityWatchError(MISSING_SOURCE)
        selected = (
            choices.get(edition.pk) if edition else next(iter(choices.values()), None)
        )
        if selected is None:
            raise IdentityWatchError(MISSING_SOURCE)
        item = selected.item
        rating_values = dict(entry or {})
        pending_rating, rating_error = rating_scales.criteria_from_body(
            actor, rating_values
        )
        if rating_error:
            raise IdentityWatchError(INVALID_ENTRY)
        details = {
            name: rating_values[name]
            for name in ("start_date", "score", "notes", "entry_source")
            if name in rating_values
        }
        if entry and "progress" in entry and item.media_type != "anime":
            raise IdentityWatchError(INVALID_ENTRY)

        if identity.kind == "movie" and item.media_type == "anime":
            play = Anime.objects.create(
                user=actor,
                item=item,
                status=Status.COMPLETED.value,
                progress=(entry or {}).get("progress", 1),
                **details,
                end_date=at,
                addressed_identity=identity,
                selected_edition=selected,
                watch_operation_id=operation_id,
            )
            created = True
        elif identity.kind == "movie":
            movie = Movie.objects.filter(user=actor, item=item).order_by("pk").first()
            if movie is None or entry is not None:
                movie = Movie.objects.create(
                    user=actor,
                    item=item,
                    status=Status.IN_PROGRESS.value,
                    **details,
                )
            play, created = movie.watch(
                at,
                external_id=f"floppy:{operation_id}" if operation_id else None,
                entry_source=details.get("entry_source", ""),
                addressed_identity=identity,
                selected_edition=selected,
            )
        else:
            season = season_for_address(actor, item)
            try:
                result = create_episode_watch(
                    season,
                    item,
                    at,
                    watch_operation_id=operation_id,
                    project_after_commit=True,
                    addressed_identity=identity,
                    selected_edition=selected,
                    **details,
                )
            except EpisodeWatchConflictError as exc:
                raise IdentityWatchError(WATCH_CONFLICT) from exc
            play, created = result.episode, result.created
        if play.addressed_identity_id != identity.pk:
            raise IdentityWatchError(WATCH_CONFLICT)
        if created and pending_rating:
            tracker = play.movie if isinstance(play, MoviePlay) else play
            rating_scales.save_entry_rating(
                actor,
                tracker,
                pending_rating["values"],
                pending_rating["computed"],
                manual=pending_rating["manual"],
                scale=pending_rating.get("scale"),
            )
        return play, created


def addressed_plays(identity, viewer, play_type):
    """Intersect true plays with their current group and the exact viewing account."""
    if identity.kind == "episode" and play_type == "episode":
        return episode_plays(identity, viewer).filter(
            Episode.watch_q(), rating_only=False
        )
    if identity.kind != "movie" or play_type not in {"anime", "movieplay"}:
        return MoviePlay.objects.none()
    members = member_identities(identity, viewer)
    if play_type == "anime":
        queryset = Anime.objects.filter(user=viewer, status=Status.COMPLETED.value)
        fallback = "item_id"
    else:
        queryset = MoviePlay.objects.filter(movie__user=viewer)
        fallback = "movie__item_id"
    return _addressed_play_queryset(queryset, members, fallback=fallback).order_by(
        F("end_date").desc(nulls_last=True), "-pk"
    )


def play_reference(identity, play_type, play_id):
    """Return an owner-scoped REST address for this exact play."""
    url = reverse(
        "api_floppy_play",
        kwargs={
            "kind": identity.kind,
            "public_id": identity.pk,
            "play_type": play_type,
            "play_id": play_id,
        },
    )
    return {"play_type": play_type, "play_id": play_id, "play_url": url}


def watch_summary(identity, viewer, *, limit=50):
    """List the viewing account's most recent watches at a permanent address."""
    if (
        not viewer
        or not viewer.is_authenticated
        or identity.kind not in ("episode", "movie")
    ):
        return {}
    rows = []
    count = 0
    types = ("episode",) if identity.kind == "episode" else ("movieplay", "anime")
    for play_type in types:
        plays = addressed_plays(identity, viewer, play_type)
        count += plays.count()
        rows.extend(
            {
                **play_reference(identity, play_type, pk),
                "played_at": date,
                "addressed_identity": addressed,
                "selected_edition": selected,
            }
            for pk, date, addressed, selected in plays.values_list(
                "pk",
                "end_date",
                "addressed_identity_id",
                "selected_edition_id",
            )[:limit]
        )
    rows.sort(
        key=lambda row: (
            row["played_at"] is not None,
            row["played_at"],
            row["play_type"],
            row["play_id"],
        ),
        reverse=True,
    )
    return {"watch_count": count, "watches": rows[:limit]}
