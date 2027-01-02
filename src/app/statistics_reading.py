"""Date the pages, chapters and issues read, for Statistics.

A tracker row holds one cumulative ``progress``. Its change log says when that
number rose, so each rise is credited to the day it was saved, never later than
the row's finish date. Whatever the log cannot explain (an import, or a first
save that already had progress) is returned as the row's unlogged remainder,
which the day builder dates from the row's own start and end dates. Logged and
unlogged always add up to the row's current progress.
"""

from django.apps import apps
from django.db.models import Q

from app.statistics_streaks import BATCH_SIZE, is_completion_autofill, local_day

PAGE_MODELS = {"book": "Book", "comic": "Comic", "manga": "Manga"}


def _remove_latest(dated, amount):
    """Take back ``amount`` from the newest dated, for a corrected page."""
    while dated and amount > 0:
        day, units = dated[-1]
        taken = min(units, amount)
        amount -= taken
        if units == taken:
            dated.pop()
        else:
            dated[-1] = (day, units - taken)


def _replay(changes, current_progress):
    """Return ``[(day, units)]`` for one row's ordered change log."""
    dated = []
    before = None
    for change in changes:
        progress = change["progress"] or 0
        reading_time = change["reading_time"] or 0
        status = change["status"]
        if before is not None:
            delta = progress - before[0]
            if delta < 0:
                _remove_latest(dated, -delta)
            elif delta > 0 and not is_completion_autofill(
                before[0], before[2], status, reading_time > before[1]
            ):
                saved, finished = change["history_date"], change["end_date"]
                day = local_day(min(saved, finished) if finished else saved)
                dated.append((day, delta))
        before = (progress, reading_time, status)
    # A write that skipped the change log must not leave more than is stored.
    _remove_latest(dated, sum(units for _, units in dated) - current_progress)
    return dated


def reading_page_rows(user, media_type, start, end, overlapping):
    """Return ``{row_id: row}`` with each row's progress dated.

    Rows are the ones ``overlapping`` (a ``Q`` on the row's own dates) selects,
    plus any with a change saved in ``[start, end)``. ``row["days"]`` maps a
    local date to the units logged that day, and ``row["unlogged"]`` is the
    rest of the row's progress. An audiobook's progress is minutes, so it has
    no units in either.
    """
    model_name = PAGE_MODELS[media_type]
    model = apps.get_model("app", model_name)
    historical = apps.get_model("app", f"Historical{model_name}")
    logged = historical.objects.filter(
        history_date__gte=start, history_date__lt=end
    ).values("id")
    rows = {
        row["id"]: row
        for row in model.objects.filter(user=user)
        .filter(overlapping | Q(id__in=logged))
        .values(
            "id",
            "item_id",
            "status",
            "score",
            "progress",
            "reading_time",
            "start_date",
            "end_date",
            "created_at",
            "item__genres",
            "item__format",
        )
    }
    changes = {}
    row_ids = sorted(rows)
    for offset in range(0, len(row_ids), BATCH_SIZE):
        for change in (
            historical.objects.filter(id__in=row_ids[offset : offset + BATCH_SIZE])
            .order_by("id", "history_date", "history_id")
            .values(
                "id", "progress", "reading_time", "status", "history_date", "end_date"
            )
        ):
            changes.setdefault(change["id"], []).append(change)
    for row_id, row in rows.items():
        audiobook = media_type == "book" and row["item__format"] == "audiobook"
        progress = 0 if audiobook else row["progress"] or 0
        days = {}
        for day, units in () if audiobook else _replay(
            changes.get(row_id, ()), progress
        ):
            days[day] = days.get(day, 0) + units
        row["days"] = days
        row["unlogged"] = progress - sum(days.values())
    return rows


def history_days(instance):
    """Return every local day one row's change log can date units to."""
    historical = apps.get_model("app", f"Historical{type(instance).__name__}")
    days = set()
    for saved, finished in historical.objects.filter(id=instance.pk).values_list(
        "history_date", "end_date"
    ):
        days.add(local_day(saved))
        if finished:
            days.add(local_day(min(saved, finished)))
    return {day for day in days if day}
