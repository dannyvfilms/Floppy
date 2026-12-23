"""Merge two `Item` rows that represent the same logical media.

They arise under different provider identities (e.g. a TMDB-sourced show
and its TVDB counterpart). This reuses the repoint strategy from
`app.migrations.0148_merge_duplicate_item_buckets`, which merges `Item`
rows that differ only by `library_media_type`. That migration operates on
frozen historical models inside a data migration; this module is the live
equivalent, callable from request/task code, for merging across `source`
instead of across bucket.

Every relation that FKs `Item` falls into one of two buckets:

- Owned data (playback progress, tags, collection membership, custom list
  membership, feedback, provider-display preference, calendar events,
  cross-provider links) represents a user's choices or a verified mapping.
  It always survives the merge; if the keeper already has an equivalent row,
  the loser's copy is redundant and is dropped rather than merged field by
  field.
- Rebuildable provider metadata (credits, backfill state) regenerates from
  the provider, so a collision on the keeper's side just drops the loser's
  copy.

`TV` and `Season` are unique on `(user, item)` / `(related_tv, item)` and
cascade into `Episode`, so a naive repoint can collide and, on delete,
destroy watch history. They get the same "fold the loser's children onto
the matching survivor row" treatment `0148` uses.

Before a duplicate tracking row (`TV`, `Season`, or any other `Media` row
that collides on a unique constraint, such as `Video`) is deleted, its
score, notes, dates and status are folded into the surviving row by
`app.services.tracker_fold`, which never lowers what the user recorded.
Tracking models without a unique constraint (Movie, Game, Book, Music,
Podcast and the rest) store a repeat as another row, so a repointed row
that meets one already on the keeper is kept as a repeat, not deleted.

The merge's deletes leave no deletion tombstone (`app.signals.merging_items`):
the user still tracks the title under the keeper's identity.
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.db.utils import IntegrityError

from app.models import TV, Episode, Item, Media, MediaTypes, Season, Sources, VideoPlay
from app.providers import tmdb
from app.services.sync_lock import invalidate_item_contexts
from app.services.tracker_fold import fold_tracker_into
from app.signals import merging_items

logger = logging.getLogger(__name__)


def _absorb_tv_rows(loser: Item, keeper: Item) -> None:
    """Move the loser's TV rows onto the keeper without dropping history."""
    for loser_tv in TV._base_manager.filter(item=loser):
        surviving_tv = (
            TV._base_manager.filter(item=keeper, user_id=loser_tv.user_id)
            .order_by("id")
            .first()
        )
        if surviving_tv is None:
            loser_tv.item = keeper
            loser_tv.save(update_fields=["item_id"])
            continue

        for season in Season._base_manager.filter(related_tv=loser_tv):
            _rehome_season(season, surviving_tv)
        fold_tracker_into(loser_tv, surviving_tv)
        loser_tv.delete()


def _absorb_season_rows(loser: Item, keeper: Item) -> None:
    """Move the loser's Season rows onto the keeper without dropping history."""
    for loser_season in Season._base_manager.filter(item=loser):
        surviving_season = (
            Season._base_manager.filter(
                item=keeper,
                related_tv_id=loser_season.related_tv_id,
            )
            .order_by("id")
            .first()
        )
        if surviving_season is None:
            loser_season.item = keeper
            loser_season.save(update_fields=["item_id"])
            continue

        Episode._base_manager.filter(related_season=loser_season).update(
            related_season=surviving_season,
        )
        fold_tracker_into(loser_season, surviving_season)
        loser_season.delete()


def _rehome_season(season: Season, surviving_tv: TV) -> None:
    """Attach one season to another TV row, folding it in if one is there."""
    rival = (
        Season._base_manager.filter(
            related_tv=surviving_tv,
            item_id=season.item_id,
        )
        .order_by("id")
        .first()
    )
    if rival is None:
        season.related_tv = surviving_tv
        season.save(update_fields=["related_tv_id"])
        return

    Episode._base_manager.filter(related_season=season).update(related_season=rival)
    fold_tracker_into(season, rival)
    season.delete()


def _keeper_has_equivalent(related, field_name: str) -> bool:
    """Return whether a unique constraint already holds this row's twin on the keeper.

    The IntegrityError fallback below misses constraints over nullable
    columns: databases treat NULLs as distinct, so e.g. two show-level
    ItemProviderLink rows (season_number=NULL) never collide and the merge
    would leave a duplicate. Django's `field=None` lookup is `IS NULL`, so
    checking explicitly catches those too.
    """
    model = type(related)
    for constraint in model._meta.constraints:
        fields = getattr(constraint, "fields", ())
        if field_name not in fields or getattr(constraint, "condition", None):
            continue
        lookup = {name: getattr(related, name) for name in fields}
        if model._base_manager.filter(**lookup).exclude(pk=related.pk).exists():
            return True
    return False


def _fold_media_twin(related, field_name: str, keeper: Item) -> None:
    """Keep a colliding tracking row's user fields on the keeper's twin."""
    if not isinstance(related, Media) or field_name != "item":
        return
    twin = (
        type(related)
        ._base_manager.filter(user_id=related.user_id, item=keeper)
        .exclude(pk=related.pk)
        .order_by("id")
        .first()
    )
    if twin is None:
        return
    fold_tracker_into(related, twin)
    _move_children(related, twin)


def _move_children(row, twin) -> None:
    """Move rows that cascade from `row` (plays, links) onto `twin`.

    Without this, deleting the duplicate tracking row would delete its
    plays with it. Duplicate video plays may contain evidence from different
    sources, so combine it before dropping the duplicate.
    """
    for relation in type(row)._meta.related_objects:
        if relation.many_to_many or relation.one_to_one:
            continue
        field = relation.field
        manager = relation.related_model._base_manager
        for child in list(manager.filter(**{field.name: row})):
            setattr(child, field.name, twin)
            try:
                with transaction.atomic():
                    child.save(update_fields=[field.attname])
            except IntegrityError:
                if isinstance(child, VideoPlay):
                    play = twin.plays.select_for_update().get(external_id=child.external_id)
                    play.progress = max(play.progress, child.progress)
                    play.end_date = max(play.end_date, child.end_date)
                    if child.observed_seconds is not None:
                        play.observed_seconds = max(play.observed_seconds or 0, child.observed_seconds)
                    if child.observed_started_at:
                        play.observed_started_at = min(
                            play.observed_started_at or child.observed_started_at,
                            child.observed_started_at,
                        )
                    play.takeout_times = sorted(set(play.takeout_times) | set(child.takeout_times))
                    if play.history_day is None:
                        play.history_day = child.history_day
                        play.history_order = child.history_order
                        play.history_observed_at = child.history_observed_at
                        play.window_start = child.window_start
                        play.window_end = child.window_end
                    play.estimated_seconds = None
                    play.duration_evidence = []
                    play.from_takeout |= child.from_takeout
                    play.from_progress_report |= child.from_progress_report
                    play.from_history_sync |= child.from_history_sync
                    play.save(update_fields=[
                        "progress", "end_date", "from_takeout", "from_progress_report",
                        "from_history_sync", "observed_seconds", "observed_started_at", "takeout_times",
                        "history_day", "history_order", "history_observed_at",
                        "window_start", "window_end", "estimated_seconds", "duration_evidence",
                    ])
                child.delete()


def _repoint(loser: Item, keeper: Item) -> None:
    """Move everything referencing loser onto keeper."""
    for relation in Item._meta.related_objects:
        field = relation.field
        if field.name in getattr(relation.related_model, "IMMUTABLE_ITEM_FIELDS", ()):
            continue
        related_manager = relation.related_model._base_manager
        related_name = relation.related_model._meta.model_name

        if field.name == "item" and related_name == "tv":
            _absorb_tv_rows(loser, keeper)
            continue
        if field.name == "item" and related_name == "season":
            _absorb_season_rows(loser, keeper)
            continue

        if relation.many_to_many:
            for related in related_manager.filter(**{field.name: loser}):
                getattr(related, field.name).add(keeper)
                getattr(related, field.name).remove(loser)
            continue

        # Materialised, not an iterator: the save below changes the column
        # the queryset filters on, which can make a streaming cursor skip
        # rows.
        for related in list(related_manager.filter(**{field.name: loser})):
            setattr(related, field.name, keeper)
            if _keeper_has_equivalent(related, field.name):
                _fold_media_twin(related, field.name, keeper)
                related.delete()
                continue
            try:
                # A savepoint keeps a collision from poisoning the
                # surrounding transaction, so the rest of the merge can
                # still complete.
                with transaction.atomic():
                    related.save(update_fields=[field.attname])
            except IntegrityError:
                # The keeper already has the equivalent row; the loser's
                # copy is redundant once what the user wrote on it is kept.
                _fold_media_twin(related, field.name, keeper)
                related.delete()


def merge_item(loser: Item, keeper: Item) -> None:
    """Fold `loser` into `keeper`: repoint every reference, then delete `loser`.

    `loser` and `keeper` must be different rows. Runs in one transaction: a
    failure partway through leaves both items untouched.
    """
    if loser.pk == keeper.pk:
        msg = "cannot merge an item into itself"
        raise ValueError(msg)

    with transaction.atomic(), merging_items():
        invalidate_item_contexts([loser.pk, keeper.pk])
        _repoint(loser, keeper)
        loser.delete()

    logger.info(
        "Merged item %s (%s/%s) into %s (%s/%s)",
        loser.pk,
        loser.source,
        loser.media_id,
        keeper.pk,
        keeper.source,
        keeper.media_id,
    )


def resolve_tvdb_id(item: Item) -> str | None:
    """Return the verified TVDB id for a TMDB TV/season item, if resolvable."""
    tvdb_id = (item.provider_external_ids or {}).get("tvdb_id")
    if tvdb_id:
        return str(tvdb_id)
    if item.media_type == MediaTypes.SEASON.value:
        return None
    resolved = tmdb.resolve_tvdb_id_for_tmdb_show(item.media_id)
    return str(resolved) if resolved else None


def find_tvdb_counterpart(
    tmdb_show_id: str,
    media_type: str,
    *,
    season_number: int | None = None,
    library_media_type: str,
) -> Item | None:
    """Return an existing TVDB `Item` for the same logical show/season, if any.

    Resolves the show's TVDB id via TMDB's external-ids lookup - a verified
    provider mapping, never a title guess - then looks for an `Item` already
    tracked under that identity. Scoped to TV/season, since that's the shape
    of the cross-provider duplicate this guards against (#620): an importer
    that only ever supplies TMDB ids creating a second `Item` tree alongside
    one a user already tracks under TVDB.
    """
    if media_type not in (MediaTypes.TV.value, MediaTypes.SEASON.value):
        return None

    resolved = tmdb.resolve_tvdb_id_for_tmdb_show(tmdb_show_id)
    if not resolved:
        return None

    return Item.objects.filter(
        media_id=str(resolved),
        source=Sources.TVDB.value,
        media_type=media_type,
        season_number=season_number,
        library_media_type=library_media_type,
    ).first()


def find_cross_provider_duplicate(item: Item) -> Item | None:
    """Return the verified TVDB counterpart of a TMDB TV/season item, if any.

    Only ever matches on a resolved provider identity (TVDB id), never on
    title - reused titles, localized titles and remakes make title matching
    unsafe. Returns None when the item isn't TMDB TV/season, or no verified
    TVDB counterpart exists.
    """
    if item.source != Sources.TMDB.value:
        return None
    if item.media_type not in (MediaTypes.TV.value, MediaTypes.SEASON.value):
        return None

    if item.media_type == MediaTypes.TV.value:
        tvdb_id = resolve_tvdb_id(item)
    else:
        show_item = Item.objects.filter(
            media_id=item.media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
        ).first()
        tvdb_id = resolve_tvdb_id(show_item) if show_item else None

    if not tvdb_id:
        return None

    return Item.objects.filter(
        media_id=tvdb_id,
        source=Sources.TVDB.value,
        media_type=item.media_type,
        season_number=item.season_number,
        library_media_type=item.library_media_type,
    ).first()


def dedupe_cross_provider_items(items: list[Item], preferred_source: str) -> list[Item]:
    """Collapse TV/season `Item`s that are a verified alias of another in the list.

    Multi-provider imports can leave a TMDB and a TVDB `Item` both tracking
    the same show/season until `app.services.tv_switch_decision` next
    reconciles them (#620), and a user may legitimately track a show under
    both identities on purpose - in which case both trees stay, and only the
    non-preferred one should be hidden from render-time listings (#639).
    This hides the item the user doesn't prefer using only verified, cached
    `provider_external_ids["tvdb_id"]` mappings - never a title match, and
    never a network call. Season rows that lack their own mapping inherit the
    cached mapping from the matching TMDB TV row through one bulk lookup.
    """
    tvdb_by_key = {
        (
            item.media_id,
            item.media_type,
            item.season_number,
        ): item
        for item in items
        if item.source == Sources.TVDB.value
        and item.media_type in (MediaTypes.TV.value, MediaTypes.SEASON.value)
    }
    if not tvdb_by_key:
        return items

    season_parent_tvdb_ids = {}
    tmdb_season_media_ids = {
        item.media_id
        for item in items
        if item.source == Sources.TMDB.value
        and item.media_type == MediaTypes.SEASON.value
        and not (item.provider_external_ids or {}).get("tvdb_id")
    }
    if tmdb_season_media_ids:
        for parent in (
            Item.objects.filter(
                media_id__in=tmdb_season_media_ids,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
            )
            .order_by("media_id", "id")
            .values("media_id", "provider_external_ids")
        ):
            tvdb_id = (parent["provider_external_ids"] or {}).get("tvdb_id")
            if tvdb_id and parent["media_id"] not in season_parent_tvdb_ids:
                season_parent_tvdb_ids[parent["media_id"]] = str(tvdb_id)

    hidden_ids = set()
    for item in items:
        if item.source != Sources.TMDB.value or item.media_type not in (
            MediaTypes.TV.value,
            MediaTypes.SEASON.value,
        ):
            continue
        tvdb_id = (item.provider_external_ids or {}).get("tvdb_id")
        if not tvdb_id and item.media_type == MediaTypes.SEASON.value:
            tvdb_id = season_parent_tvdb_ids.get(item.media_id)
        if not tvdb_id:
            continue
        counterpart = tvdb_by_key.get(
            (
                str(tvdb_id),
                item.media_type,
                item.season_number,
            ),
        )
        if counterpart is None:
            continue
        loser = item if preferred_source == Sources.TVDB.value else counterpart
        hidden_ids.add(loser.id)

    if not hidden_ids:
        return items
    return [item for item in items if item.id not in hidden_ids]
