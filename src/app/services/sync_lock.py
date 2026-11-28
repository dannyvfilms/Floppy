"""Database locks, commit barriers, and sync invalidation for catalog and state writes."""

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from functools import partial, wraps
from uuid import uuid4

from django.db import IntegrityError, connection, transaction
from django.db.transaction import TransactionManagementError

_CATALOG_LOCK_WAIT_MS = 100
_locked = ContextVar("sync_sequence_locks", default=None)

STALE_ADDRESS = "provider_switch_stale_address"
_SQLITE_WRITER_SQL = {
    "app_episodeevidencemanifest": "UPDATE app_episodeevidencemanifest SET current=current WHERE 0",
    "app_floppyidentitydecision": "UPDATE app_floppyidentitydecision SET current=current WHERE 0",
    "app_item": "UPDATE app_item SET id=id WHERE 0",
}


def require_atomic(message):
    """Ensure the caller already opened a transaction before acquiring a lock."""
    if not connection.in_atomic_block:
        raise TransactionManagementError(message)


def promote_sqlite_writer(table):
    """Promote a deferred SQLite transaction to a writer lock before reading."""
    with connection.cursor() as cursor:
        cursor.execute(_SQLITE_WRITER_SQL[table])


def owned_catalog_relations():
    """Return the 9 (Model, owner_field) relations that grant personal catalog ownership.

    Intentionally excludes WatchStateChange and ProgressChange so retained feed
    rows for removed trackers never grant correction permission.
    """
    from app.models import (
        TV,
        Anime,
        CollectionEntry,
        Episode,
        Movie,
        PlaybackProgress,
        Season,
        WatchState,
    )
    from lists.models import CustomListItem

    return (
        (Movie, "user_id"),
        (TV, "user_id"),
        (Anime, "user_id"),
        (Season, "user_id"),
        (Episode, "related_season__user_id"),
        (PlaybackProgress, "user_id"),
        (WatchState, "user_id"),
        (CollectionEntry, "user_id"),
        (CustomListItem, "custom_list__owner_id"),
    )


def sync_state_models():
    """Return the 4 sync-state and retained-feed models keyed by (user, item)."""
    from app.models import (
        PlaybackProgress,
        ProgressChange,
        WatchState,
        WatchStateChange,
    )

    return (WatchState, PlaybackProgress, WatchStateChange, ProgressChange)


def tracker_owner_id(instance):
    """Extract the owning user ID from a tracking or play model instance."""
    user_id = getattr(instance, "user_id", None)
    if user_id is not None:
        return user_id
    if hasattr(instance, "related_season_id"):
        return instance.related_season.user_id
    return instance.movie.user_id


def child_items_q(
    source,
    media_id,
    *,
    anime,
    episode_order_id=...,
    media_types=None,
    season_number=None,
):
    """Build a Q filter scoping descendant catalog items to the same show and bucket."""
    from django.db.models import Q

    scope = Q(source=source, media_id=media_id)
    if episode_order_id is not ...:
        scope &= Q(episode_order_id=episode_order_id)
    bucket = Q(library_media_type="anime")
    scope &= bucket if anime else ~bucket
    if media_types is not None:
        scope &= Q(media_type__in=media_types)
    if season_number is not None:
        scope &= Q(season_number=season_number)
    return scope


def lock_identity_graph():
    """Fence catalog membership until the enclosing write transaction commits."""
    require_atomic("An identity graph lock requires a transaction.")
    if connection.vendor == "postgresql":
        # Shared changes can affect multiple private graphs, including an edge
        # that has never existed. Serialize infrequent catalog edits, not reads.
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(1869376613, 2145)")
    else:
        promote_sqlite_writer("app_floppyidentitydecision")


def is_stale_switch_address(error):
    """Recognize this specific database guard through a wrapped watch conflict."""
    while error is not None:
        if (
            isinstance(error, IntegrityError)
            and str(error).partition("\n")[0] == STALE_ADDRESS
        ):
            return True
        error = error.__cause__
    return False


def check_tracker_address(tracker, update_fields):
    """Reject an instance saving an address it read before a committed switch."""
    if tracker._state.adding or (
        update_fields is not None
        and not {"item", "item_id"}.intersection(update_fields)
    ):
        return
    if tracker.__dict__.get("provider_switch_origin_id", ...) is None and (
        update_fields is None
        or {"provider_switch_origin", "provider_switch_origin_id"}.intersection(
            update_fields
        )
    ):
        # The database will reject any attempt to erase a first origin.
        return
    current = (
        type(tracker)
        ._base_manager.filter(
            pk=tracker.pk,
            provider_switch_origin__isnull=False,
        )
        .values_list("item_id", flat=True)
        .first()
    )
    if current is not None and current not in (
        tracker.item_id,
        tracker.tracker.previous("item_id"),
    ):
        raise IntegrityError(STALE_ADDRESS)


def lock_switch_inventory():
    """Fence ordinary and bulk writers before reading the approved inventory."""
    require_atomic("A provider switch requires an atomic block.")
    if connection.vendor == "sqlite":
        # Normally BEGIN IMMEDIATE already owns the write reservation.
        # An outer deferred transaction must acquire it before the recheck.
        promote_sqlite_writer("app_item")
        return

    from app.models import (
        TV,
        Episode,
        EpisodeEvidence,
        EpisodeEvidenceManifest,
        EpisodeOrder,
        EpisodeOrderChange,
        Item,
        ItemProviderLink,
        Season,
        WatchStateSequence,
    )
    from app.services.library_migration import owned_item_relations

    models = {
        Item,
        TV,
        Season,
        Episode,
        EpisodeEvidence,
        EpisodeEvidenceManifest,
        EpisodeOrder,
        EpisodeOrderChange,
        ItemProviderLink,
        WatchStateSequence,
    }
    # Only the shape of each ownership predicate matters for table locks.
    for model, owner in owned_item_relations(0):
        models.add(model)
        for path in owner:
            if "__" in path:
                models.add(model._meta.get_field(path.split("__", 1)[0]).related_model)
    tables = sorted(connection.ops.quote_name(model._meta.db_table) for model in models)
    # EXCLUSIVE still admits readers. NOWAIT hands contention to the normal
    # retry path rather than holding partial locks while a writer finishes.
    with connection.cursor() as cursor:
        cursor.execute(f"LOCK TABLE {', '.join(tables)} IN EXCLUSIVE MODE NOWAIT")


def run_catalog_write(operation, operation_name):
    """Acquire catalog and sync locks in a retryable savepoint."""
    from app.db_retry import run_retryable_db_operation

    postgres = connection.vendor == "postgresql"

    @transaction.atomic
    def write():
        if not postgres:
            return operation()
        # Catalog and state writes can start in either order. A nested request
        # must release this savepoint's locks before retrying the operation.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT setting FROM pg_settings WHERE name = 'lock_timeout'"
            )
            previous_timeout = int(cursor.fetchone()[0])
            limit_wait = (
                previous_timeout == 0 or previous_timeout > _CATALOG_LOCK_WAIT_MS
            )
            if limit_wait:
                cursor.execute(
                    "SELECT set_config('lock_timeout', %s, true)",
                    [str(_CATALOG_LOCK_WAIT_MS)],
                )
            result = operation()
            if limit_wait:
                cursor.execute(
                    "SELECT set_config('lock_timeout', %s, true)",
                    [str(previous_timeout)],
                )
            return result

    if connection.in_atomic_block and not postgres:
        # A SQLite savepoint cannot renew the caller's snapshot or writer reservation.
        return write()
    return run_retryable_db_operation(
        write,
        operation_name=operation_name,
        retry_postgres_contention=postgres,
    ).value


def lock_sequence(user_id, *, nowait=False):
    """Lock until the enclosing transaction commits; never call in autocommit."""
    from app.models import WatchStateSequence

    rows = _locked.get() or {}
    if user_id in rows:
        return rows[user_id]
    row, _ = WatchStateSequence.objects.get_or_create(user_id=user_id)
    return WatchStateSequence.objects.select_for_update(nowait=nowait).get(pk=row.pk)


@contextmanager
def state_transaction(user_id):
    """Take the allocator lock before source/state locks, through commit."""
    with transaction.atomic():
        row = lock_sequence(user_id)
        token = _locked.set({**(_locked.get() or {}), user_id: row})
        try:
            yield row
        finally:
            _locked.reset(token)


def serialized_state_write(method):
    """Keep model saves and their signal projections inside the same barrier."""

    @wraps(method)
    def wrapped(instance, *args, **kwargs):
        with state_transaction(tracker_owner_id(instance)):
            return method(instance, *args, **kwargs)

    return wrapped


def invalidate_contexts(row):
    """Invalidate strict contexts without resetting sequences or provider state."""
    row.sync_generation = uuid4()
    row.save(update_fields=["sync_generation"])


def fence_show_aliases(changes):
    """Invalidate signed watched, resume and retained rows that inherit a show's IDs."""
    from django.db.models import Q

    from app.helpers import public_provider_ids
    from app.models import Item
    from app.services.episode_evidence import lock_episode_series, peer_provider

    def fence():
        children = Q(pk__in=[])
        parents, series = set(), set()
        for show, old, new in changes():
            if show.library_media_type not in {"tv", "anime"}:
                continue
            key = f"{show.source}_id"
            old_self = (
                isinstance(old, dict)
                and str(old.get(key, show.media_id)) == show.media_id
            )
            new_self = (
                isinstance(new, dict)
                and str(new.get(key, show.media_id)) == show.media_id
            )
            if (
                public_provider_ids(old) == public_provider_ids(new)
                and old_self == new_self
            ):
                continue
            series.add((show.source, show.media_id))
            if show.source in {"tmdb", "tvdb"}:
                peer = peer_provider(show.source)
                for aliases in (old, new):
                    if isinstance(aliases, dict) and (
                        peer_id := aliases.get(f"{peer}_id")
                    ):
                        series.add((peer, str(peer_id)))
            if show.pk:
                parents.add(show.pk)
            children |= child_items_q(
                show.source,
                show.media_id,
                anime=show.library_media_type == "anime",
            )
        if not series:
            return
        lock_episode_series(series)
        episodes = Item.objects.filter(children, media_type="episode").order_by("pk")
        if connection.vendor == "postgresql":
            episodes = episodes.select_for_update(nowait=True)
        parents.update(episodes.values_list("pk", flat=True))
        if parents:
            invalidate_item_contexts(parents, signed_only=True)

    run_catalog_write(fence, "show provider aliases")


def invalidate_item_contexts(item_ids, *, signed_only=False):
    """Fence identity changes, including users with only retained delete events."""
    from django.db.models import Q

    from app.models import Episode

    user_ids = set()
    for model in sync_state_models():
        user_ids.update(
            model.objects.filter(item_id__in=item_ids).values_list("user_id", flat=True)
        )
    if not signed_only:
        user_ids.update(
            Episode.objects.filter(
                Q(item_id__in=item_ids)
                | Q(related_season__item_id__in=item_ids)
                | Q(related_season__related_tv__item_id__in=item_ids),
            ).values_list("related_season__user_id", flat=True)
        )
    for user_id in sorted(user_ids):
        # Catalog publication already fences Item foreign keys. Yield to a state
        # writer holding its sequence so it can finish inserting those same keys.
        sequence = lock_sequence(user_id, nowait=signed_only)
        if not signed_only or sequence.api_feed_enabled:
            invalidate_contexts(sequence)


def _affected_items(item_ids):
    from django.db.models import Q

    from app.models import Item

    rows = Item.objects.filter(pk__in=item_ids)
    children = Q(pk__in=[])
    for row in rows.filter(media_type__in=("tv", "season")).values(
        "source",
        "media_id",
        "media_type",
        "season_number",
        "library_media_type",
        "episode_order_id",
    ):
        is_season = row["media_type"] == "season"
        children |= child_items_q(
            row["source"],
            row["media_id"],
            anime=row["library_media_type"] == "anime",
            episode_order_id=row["episode_order_id"],
            media_types=("episode",) if is_season else ("season", "episode"),
            season_number=row["season_number"] if is_season else None,
        )
    rows = Item.objects.filter(Q(pk__in=item_ids) | children).order_by("pk")
    if connection.vendor == "postgresql":
        # Order a new state's Item foreign key against this publication, even
        # for a viewer who has no rows yet. run_catalog_write retries contention.
        rows = rows.select_for_update(nowait=True)
    return dict(rows.values_list("pk", "media_type"))


def _affected_users(ids):
    from app.models import ProgressChange, WatchStateChange

    users = set()
    for model, owner in (
        *owned_catalog_relations(),
        (WatchStateChange, "user_id"),
        (ProgressChange, "user_id"),
    ):
        users.update(
            model.objects.filter(item_id__in=ids)
            .order_by()
            .values_list(owner, flat=True)
            .distinct()
        )
    return users


def publish_relationship_change(owner_id, affected_item_ids):
    """Renew signed contexts and append legacy refreshes under the state commit barrier."""
    from app import cache_utils
    from app.statistics_sync import mark_aggregate

    items = _affected_items(affected_item_ids)
    owners = {owner_id} if owner_id is not None else _affected_users(items)
    for user_id in sorted(owners):
        with state_transaction(user_id) as sequence:
            if sequence.api_feed_enabled or sequence.emit_changes:
                _refresh_current_rows(user_id, items, sequence)
                invalidate_contexts(sequence)
        # Aggregate counts may change without a single new watch or activity day.
        mark_aggregate(user_id, reason="floppy identity relationship")
        transaction.on_commit(
            partial(
                cache_utils.clear_library_view_caches,
                user_id,
                media_types=set(items.values()),
            )
        )


def _refresh_current_rows(user_id, items, sequence):
    from app.models import (
        PlaybackProgress,
        ProgressChange,
        WatchState,
        WatchStateChange,
    )
    from app.models.watch_state import WatchStateOrigin

    watched = []
    for row in WatchState.objects.filter(user_id=user_id, item_id__in=items).order_by(
        "item_id"
    ):
        sequence.last_sequence += 1
        watched.append(
            WatchStateChange(
                user_id=user_id,
                item_id=row.item_id,
                sequence=sequence.last_sequence,
                revision=row.revision,
                previous_revision=row.revision,
                watched=row.watched,
                play_count=row.play_count,
                watched_at=row.last_watched_at,
                state_digest=row.state_digest,
                correlation_id=uuid4(),
                origin_kind=WatchStateOrigin.RECONCILE.value,
                origin_key="floppy:identity",
            )
        )
    # Metadata refreshes use the existing wire shape, without dispatching play
    # signals to external destinations.
    WatchStateChange.objects.bulk_create(watched)
    progress = []
    for row in PlaybackProgress.objects.filter(
        user_id=user_id, item_id__in=items
    ).order_by("item_id"):
        sequence.last_sequence += 1
        progress.append(
            ProgressChange(
                user_id=user_id,
                item_id=row.item_id,
                sequence=sequence.last_sequence,
                position_seconds=row.position_seconds,
                duration_seconds=row.duration_seconds,
                completed=row.completed,
                origin_key="floppy:identity",
            )
        )
    ProgressChange.objects.bulk_create(progress)
    if watched or progress:
        sequence.save(update_fields=["last_sequence"])


@contextmanager
def tracking_mutation(queryset, *, instances=None, publish_quiet=False):
    """Publish bulk ORM changes that do not send model-save signals."""
    from django.contrib.auth import get_user_model

    from app.models import BackfillReconcileState, Episode, Item
    from app.services.watch_state import (
        PROJECTED_MEDIA_TYPES,
        project_watch_states_bulk,
        projection_suspended,
        suspend_projection,
    )
    from app.tasks_watch_state import REPAIR_KEY

    kind = queryset.model._meta.model_name
    if queryset.model._meta.app_label != "app" or kind not in PROJECTED_MEDIA_TYPES | {
        "movieplay",
        "tv",
        "season",
    }:
        yield
        return

    def identities():
        if instances is not None:
            return {
                (
                    tracker_owner_id(obj),
                    obj.movie.item_id if kind == "movieplay" else obj.item_id,
                )
                for obj in instances
            }
        if kind in {"tv", "season"}:
            episodes = Episode.objects.filter(
                **{
                    "related_season__related_tv__in"
                    if kind == "tv"
                    else "related_season__in": queryset
                },
            )
            return set(episodes.values_list("related_season__user_id", "item_id"))
        owner = (
            "related_season__user_id"
            if kind == "episode"
            else "movie__user_id"
            if kind == "movieplay"
            else "user_id"
        )
        item = "movie__item_id" if kind == "movieplay" else "item_id"
        return set(queryset.values_list(owner, item))

    pairs = identities()
    was_suspended = projection_suspended()
    with ExitStack() as stack:
        for user_id in sorted({user_id for user_id, _ in pairs}):
            stack.enter_context(state_transaction(user_id))
        with suspend_projection():
            yield
        # A caller explicitly batching a whole import publishes once at its
        # existing final projection boundary instead of emitting transient state.
        if was_suspended:
            return
        pairs |= identities()
        for user_id in sorted({user_id for user_id, _ in pairs}):
            sequence = lock_sequence(user_id)
            if not publish_quiet and not (
                sequence.api_feed_enabled or sequence.emit_changes
            ):
                # Preserve pre-contract provider behavior. A later first sync
                # must repair these quiet bulk writes before publishing state.
                invalidate_contexts(sequence)
                BackfillReconcileState.objects.filter(
                    key=f"{REPAIR_KEY}_user_{user_id}"
                ).update(completed_at=None, last_cursor_item_id=0)
                continue
            user = get_user_model().objects.get(pk=user_id)
            ids = sorted(
                item_id
                for owner, item_id in pairs
                if owner == user_id and item_id is not None
            )
            for start in range(0, len(ids), 500):
                project_watch_states_bulk(
                    user, Item.objects.filter(pk__in=ids[start : start + 500])
                )
