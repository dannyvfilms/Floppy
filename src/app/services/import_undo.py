"""Undo one import run.

There is deliberately no list of providers or media types here. Every row an
import creates names its run (``integrations.import_scope.stamp_import_run``),
and undo asks the model registry which models have that field.
"""

from itertools import batched, combinations

from django.apps import apps
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from app import history_cache
from app.services import podcast_plays
from app.services.music_scrobble import revert_music_import_run
from app.services.youtube_duration import profile_key
from app.services.youtube_game_watch import invalidate_watch_summaries
from app.signals import (
    _handle_media_cache_change,
    _history_specs,
    bulk_media_delete,
    importer_replacing_rows,
)
from integrations.models import ImportRun

# Music rows are shared between imports and mutated in place, so they are
# reverted from their history instead of deleted.
REVERTED_MODELS = frozenset({"app.music"})
# A play model and the field naming the tracker it belongs to.
PLAY_PARENTS = {
    "app.movieplay": "movie",
    "app.podcastplay": "podcast",
    "app.videoplay": "video",
}
_BATCH = 2000
# What can each have seen a video play. A run creates a play with one of them,
# so two or more means something else saw the same viewing.
_PLAY_EVIDENCE = ("from_takeout", "from_progress_report", "from_history_sync")


def _tracked_parents(model, models):
    return [
        field
        for field in model._meta.fields
        if field.many_to_one and field.related_model in models
    ]


def import_run_models():
    """Return every model whose rows name an import run, children first."""
    models = [
        model
        for model in apps.get_models()
        # History records copy their row's run; they are not rows it added.
        if not hasattr(model, "history_type")
        and any(
            field.name == "import_run" and field.related_model is ImportRun
            for field in model._meta.fields
        )
    ]

    def depth(model):
        return max(
            (1 + depth(field.related_model) for field in _tracked_parents(model, models)),
            default=0,
        )

    return sorted(models, key=depth, reverse=True)


def _manager(model):
    # Episode's default manager hides rating-only rows.
    return getattr(model, "all_objects", model._default_manager)


def _rows_to_delete(model, run, models):
    """Rows this run created, less trackers that something else now uses."""
    rows = _manager(model).filter(import_run=run)
    # The run's own children are already gone, so whatever is left belongs to
    # another import, a sync, playback or the user - even if it was written
    # while the import was still running. An older run did not stamp all its
    # rows, so there only what names a run or came afterwards counts.
    independent = Q() if run.rows_stamped else Q(import_run__isnull=False) | Q(
        created_at__gt=run.finished_at or timezone.now(),
    )
    for child in models:
        for field in _tracked_parents(child, [model]):
            rows = rows.exclude(
                pk__in=_manager(child)
                .filter(independent, **{f"{field.attname}__isnull": False})
                .values(field.attname),
            )
    return rows


def _delete_plays(model, run, user):
    """Delete the run's plays and bring surviving trackers back in step."""
    parent_field = PLAY_PARENTS[model._meta.label_lower]
    doomed = model._default_manager.filter(import_run=run)
    if model._meta.label_lower == "app.videoplay":
        # A viewing something else also recorded is not this run's to remove.
        for first, second in combinations(_PLAY_EVIDENCE, 2):
            doomed = doomed.exclude(**{first: True, second: True})
    rows = list(doomed.values_list("pk", f"{parent_field}_id", "end_date"))
    if not rows:
        return 0
    # Not a deletion the user made: it must not stop the same file being
    # imported again (DeletedYouTubePlay).
    with importer_replacing_rows(), bulk_media_delete(user, model._meta.model_name, []):
        for chunk in batched((pk for pk, _, _ in rows), _BATCH):
            model._default_manager.filter(pk__in=chunk).delete()

    parent_model = model._meta.get_field(parent_field).related_model
    parent_ids = {parent_id for _, parent_id, _ in rows}
    for chunk in batched(parent_ids, _BATCH):
        for parent in parent_model._default_manager.filter(pk__in=chunk):
            if parent.import_run_id == run.id and not parent.plays.exists():
                continue  # about to be deleted with the run's trackers
            if model._meta.label_lower == "app.podcastplay":
                podcast_plays.sync_tracker(parent)
                continue
            latest = (
                parent.plays.exclude(end_date=None)
                .order_by("-end_date")
                .values_list("end_date", flat=True)
                .first()
            )
            if latest and parent.end_date != latest:
                parent.end_date = latest
                parent.save(update_fields=["end_date"])

    days = sorted(
        {history_cache.history_day_key(end) for _, _, end in rows if end} - {None},
    )
    if model._meta.label_lower == "app.videoplay":
        cache.delete(profile_key(user.pk))
        invalidate_watch_summaries(user.pk)
    _handle_media_cache_change(
        user.pk,
        parent_model._meta.model_name,
        reason="import_undo",
        history_specs=_history_specs(days),
        statistics_day_values=days,
    )
    return len(rows)


def _delete_rows(model, run, user, models):
    """Delete the run's trackers or episodes, returning how many rows went."""
    doomed = list(_rows_to_delete(model, run, models).values_list("pk", "item_id"))
    deleted = 0
    with bulk_media_delete(user, model._meta.model_name, [item for _, item in doomed]):
        for chunk in batched((pk for pk, _ in doomed), _BATCH):
            deleted += _manager(model).filter(pk__in=chunk).delete()[0]
    return deleted


def count_import_run_rows(run) -> int:
    """Return how many rows still name this run."""
    return sum(
        _manager(model).filter(import_run=run).count() for model in import_run_models()
    )


def undo_import_run(run, user) -> dict[str, int]:
    """Remove what one import run added and report the counts."""
    result = {"items": 0, "plays": 0, "episodes": 0, "pending": 0, "reverted": 0}
    models = import_run_models()
    for model in models:
        label = model._meta.label_lower
        if label in REVERTED_MODELS:
            continue
        if label in PLAY_PARENTS:
            result["plays"] += _delete_plays(model, run, user)
        elif model._meta.app_label != "app":
            # An importer's own bookkeeping, such as Netflix's unresolved rows.
            result["pending"] += model._default_manager.filter(import_run=run).delete()[0]
        elif label == "app.episode":
            result["episodes"] += _delete_rows(model, run, user, models)
        else:
            result["items"] += _delete_rows(model, run, user, models)
    music = revert_music_import_run(run, user)
    result["items"] += music["deleted"]
    result["reverted"] = music["reverted"]
    return result
