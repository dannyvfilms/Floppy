"""Merge a TV season stored under both its "tv" and its "season" bucket.

Seasons once took their show's bucket ("tv"); newer ones use "season". Several
write paths looked for only one of the two, missed the season a user already
tracked and stored a second copy with a second tracker. New plays then landed on
the copy, while "next episode" kept reading the original (#2516).

Each such pair is folded into the older item with 0230's rules: everything
pointing at the newer copy moves to the older one, and where one user tracked
both, score, notes, dates and status are folded, never lowered. Grouped anime
("anime" bucket) and custom episode orders are separate records and are left
alone.

Frozen models send no signals, so ``app.tasks_watch_state.REPAIR_VERSION`` is
bumped with this migration. Each merge commits on its own, so an interrupted run
resumes where it stopped. 0261 then makes the database refuse a second copy; it
is separate so PostgreSQL never builds the index in a transaction that deleted
rows.
"""

from importlib import import_module

from django.db import migrations, transaction
from django.db.models import Count

SEASON_BUCKETS = ("season", "tv")
ORIGIN_MODELS = ("TV", "Season", "Episode")


def _move_protected_references(apps, schema_editor, loser, keeper):
    """Handle the references 0230 predates and must not repoint or delete."""
    # A published address stays, detached, as it does for any deleted item.
    apps.get_model("app", "FloppyIdentity").objects.filter(item=loser).update(item=None)
    # Provider observations belong to one item and are fetched again.
    apps.get_model("app", "MetadataObservation").objects.filter(item=loser).delete()
    for model_name, field in (
        ("SourcePlaybackEvent", "source_item"),
        ("PlaybackReferenceDecision", "target_item"),
    ):
        apps.get_model("integrations", model_name)._base_manager.filter(
            **{field: loser}
        ).update(**{field: keeper})

    # A provider switch remembers the item it came from, and a trigger keeps
    # that fixed. Both copies are the same season, so the surviving one is the
    # same origin; without this the protected reference would block the merge.
    origins = [
        apps.get_model("app", name)._base_manager.filter(provider_switch_origin=loser)
        for name in ORIGIN_MODELS
    ]
    if any(rows.exists() for rows in origins):
        triggers = import_module("app.migrations.0238_identity_database_triggers")
        triggers.uninstall(apps, schema_editor)
        for rows in origins:
            rows.update(provider_switch_origin=keeper)
        triggers.install(apps, schema_editor)


def merge_split_seasons(apps, schema_editor):
    """Fold every season stored in both buckets onto its older item."""
    fold = import_module("app.migrations.0230_fill_empty_item_buckets")
    item_model = apps.get_model("app", "Item")
    models = tuple(apps.get_model("app", name) for name in ORIGIN_MODELS)
    seasons = item_model._base_manager.filter(
        media_type="season",
        library_media_type__in=SEASON_BUCKETS,
        episode_order__isnull=True,
    )
    address = ("media_id", "source", "season_number")
    split = list(
        seasons.order_by()
        .values(*address)
        .annotate(copies=Count("pk"))
        .filter(copies__gt=1)
        .values(*address)
    )
    for season in split:
        keeper, *losers = seasons.filter(**season).order_by("pk")
        for loser in losers:
            with transaction.atomic():
                _move_protected_references(apps, schema_editor, loser, keeper)
                fold._repoint(apps, item_model, loser, keeper, models)
                loser.delete()


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("app", "0259_archive_asset_failed_url"),
        ("integrations", "0075_plex_watched_push"),
    ]

    operations = [
        migrations.RunPython(
            merge_split_seasons,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
