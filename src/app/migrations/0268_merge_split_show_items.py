"""Store each show, season and episode once, under its own library bucket.

Seasons and episodes once took their show's library bucket ("tv"); newer ones
use their own media type. Write paths that looked for only one of the two missed
the stored item and created a second copy. New plays then landed on whichever
copy the path found: "next episode" kept reading a season the plays had left,
and an address opened a "choose a record" page (#2516).

Each such group is folded into one item with 0230's rules: everything pointing at
a copy moves to the kept item, and where one user tracked both, score, notes,
dates and status are folded, never lowered. The kept item is the one an owner
linked to other titles, else the oldest. Copies inside
one custom episode order are folded the same way. Every remaining item then gets
its own media type as its bucket, so the exact-bucket lookups find it. Grouped anime
("anime" bucket) is a separate record and is left alone.

Frozen models send no signals, so ``app.tasks_watch_state.REPAIR_VERSION`` is
bumped with this migration. Each merge commits on its own, so an interrupted run
resumes where it stopped. 0269 then makes the database refuse a second copy; it
is separate so PostgreSQL never builds the index in a transaction that deleted
rows.
"""

from importlib import import_module
from itertools import batched

from django.conf import settings
from django.db import migrations, transaction
from django.db.models import Count

# Shows first, so a merged show already holds its seasons when they merge.
SHOW_MEDIA_TYPES = ("tv", "season", "episode")
TRACKERS = ("TV", "Season", "Episode")
# Provider facts stored as rows of their own. Hundreds per item, so they move in bulk.
CREDITS = ("ItemPersonCredit", "ItemStudioCredit")
# Bookkeeping about one item's own metadata fetches, made again when needed.
DISPOSABLE = ("MetadataObservation", "MetadataBackfillState")
ADDRESS = ("media_id", "source", "season_number", "episode_number", "episode_order")
BATCH = 500


def _protected_references(apps):
    """References 0230 does not move, which a copy may not be deleted under.

    ``SharedWatch.library_item`` has no reverse accessor, so ``related_objects``
    leaves it out and deleting the copy would delete the shared watch.
    """
    return (
        (apps.get_model("integrations", "SourcePlaybackEvent"), "source_item"),
        (apps.get_model("integrations", "PlaybackReferenceDecision"), "target_item"),
        (apps.get_model("app", "SharedWatch"), "library_item"),
    )


def _referenced(apps, losers):
    """Return the ids among ``losers`` that anything but the catalog points at."""
    item_model = apps.get_model("app", "Item")
    references = [
        (relation.related_model, relation.field.name)
        for relation in item_model._meta.related_objects
        if relation.related_model._meta.model_name
        not in (
            "floppyidentity",
            *(name.lower() for name in DISPOSABLE),
            *(name.lower() for name in CREDITS),
        )
    ]
    references += _protected_references(apps)
    references += [
        (apps.get_model("app", name), "provider_switch_origin") for name in TRACKERS
    ]
    found = set()
    for ids in batched(losers, BATCH):
        for model, field in references:
            found.update(
                model._base_manager.filter(**{f"{field}__in": ids})
                .order_by()
                .values_list(field, flat=True)
            )
        for field in ("addressed_identity", "selected_edition"):
            found.update(
                apps.get_model("app", "Episode")
                ._base_manager.filter(**{f"{field}__item__in": ids})
                .order_by()
                .values_list(f"{field}__item", flat=True)
            )
    return found


def _move_guarded_references(apps, schema_editor, loser, keeper):
    """Move the references a trigger keeps fixed.

    A provider switch remembers the item it came from, and a manual watch the
    address it was recorded at. Both copies are the same show, season or
    episode, so the kept one is the same origin and the same address. Left on
    the copy, the watch would no longer count for the episode.
    """
    identities = apps.get_model("app", "FloppyIdentity").objects
    old = identities.filter(item=loser).first()
    new = identities.filter(item=keeper).first()
    rows = [
        (
            apps.get_model("app", name)._base_manager.filter(
                provider_switch_origin=loser
            ),
            {"provider_switch_origin": keeper},
        )
        for name in TRACKERS
    ]
    if old and new:
        episodes = apps.get_model("app", "Episode")._base_manager
        rows += [
            (episodes.filter(**{field: old}), {field: new})
            for field in ("addressed_identity", "selected_edition")
        ]
    if not any(queryset.exists() for queryset, _values in rows):
        return
    triggers = import_module("app.migrations.0238_identity_database_triggers")
    triggers.uninstall(apps, schema_editor)
    for queryset, values in rows:
        queryset.update(**values)
    triggers.install(apps, schema_editor)


def _move_rewatch_cancellations(apps, loser, keeper):
    """Keep a cancelled rewatch cancelled.

    A cancellation belongs to a tracked show and names the show's item in its
    key. 0230 deletes the copy's tracker, and the cancellation with it, when the
    user also tracked the kept show; otherwise the tracker moves and the key
    would still name the copy.
    """
    trackers = apps.get_model("app", "TV")._base_manager
    cancellations = apps.get_model("app", "RewatchCancellation")._base_manager
    for tracker in trackers.filter(item=loser):
        target = (
            trackers.filter(item=keeper, user_id=tracker.user_id).order_by("id").first()
            or tracker
        )
        for row in list(cancellations.filter(tv=tracker)):
            order_key = row.order_key
            if order_key == f"item:{loser.pk}":
                order_key = f"item:{keeper.pk}"
            # The same run may be cancelled on both; one record is enough.
            if (
                not cancellations.filter(
                    tv=target, order_key=order_key, run_key=row.run_key
                )
                .exclude(pk=row.pk)
                .exists()
            ):
                cancellations.filter(pk=row.pk).update(tv=target, order_key=order_key)


def _fill_blanks(apps, loser, keeper):
    """Keep catalog facts only the copy has."""
    for name in CREDITS:
        credits = apps.get_model("app", name)._base_manager
        if credits.filter(item=keeper).exists():
            credits.filter(item=loser).delete()
        else:
            credits.filter(item=loser).update(item=keeper)
    blanks = {
        "provider_episode_id": ("",),
        "runtime_minutes": (None,),
        "release_datetime": (None,),
        "image": ("", settings.IMG_NONE),
    }
    changed = [
        name
        for name, empty in blanks.items()
        if getattr(keeper, name) in empty and getattr(loser, name) not in empty
    ]
    for name in changed:
        setattr(keeper, name, getattr(loser, name))
    if changed:
        keeper.save(update_fields=changed)


def _release_catalog_rows(apps, ids):
    """Let go of the rows that describe a copy rather than use it."""
    # A published address stays, detached, as it does for any deleted item.
    apps.get_model("app", "FloppyIdentity").objects.filter(item__in=ids).update(
        item=None
    )
    for name in DISPOSABLE:
        apps.get_model("app", name)._base_manager.filter(item__in=ids).delete()


def _merge_copies(apps, schema_editor, items):
    """Fold every item stored more than once in ``items`` onto one of its copies."""
    fold = import_module("app.migrations.0230_fill_empty_item_buckets")
    item_model = apps.get_model("app", "Item")
    trackers = tuple(apps.get_model("app", name) for name in TRACKERS)
    linked = set(
        apps.get_model("app", "FloppyIdentity")
        .objects.filter(has_relationships=True, item__isnull=False)
        .values_list("item_id", flat=True)
    )
    split = list(
        items.order_by()
        .values(*ADDRESS)
        .annotate(copies=Count("pk"))
        .filter(copies__gt=1)
        .values(*ADDRESS)
    )
    pairs = []
    for address in split:
        keeper, *losers = sorted(
            items.filter(**address), key=lambda item: (item.pk not in linked, item.pk)
        )
        pairs += [(loser, keeper) for loser in losers]
    referenced = _referenced(apps, [loser.pk for loser, _keeper in pairs])
    for batch in batched(pairs, BATCH):
        with transaction.atomic():
            for loser, keeper in batch:
                _fill_blanks(apps, loser, keeper)
            unused = [loser.pk for loser, _ in batch if loser.pk not in referenced]
            _release_catalog_rows(apps, unused)
            item_model._base_manager.filter(pk__in=unused).delete()
    for loser, keeper in pairs:
        if loser.pk not in referenced:
            continue
        with transaction.atomic():
            for model, field in _protected_references(apps):
                model._base_manager.filter(**{field: loser}).update(**{field: keeper})
            _move_guarded_references(apps, schema_editor, loser, keeper)
            _move_rewatch_cancellations(apps, loser, keeper)
            _release_catalog_rows(apps, [loser.pk])
            fold._repoint(apps, item_model, loser, keeper, trackers)
            loser.delete()


def store_show_items_once(apps, schema_editor):
    """Merge split shows, seasons and episodes, then name one bucket for each."""
    items = apps.get_model("app", "Item")._base_manager.exclude(
        library_media_type="anime"
    )
    for media_type in SHOW_MEDIA_TYPES:
        rows = items.filter(media_type=media_type)
        _merge_copies(apps, schema_editor, rows)
        rows.exclude(library_media_type=media_type).update(
            library_media_type=media_type
        )


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("app", "0267_person_profile_dates_checked_at"),
        ("integrations", "0075_plex_watched_push"),
    ]

    operations = [
        migrations.RunPython(
            store_show_items_once,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
