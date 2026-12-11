"""Start, stop and cancel actions for TV and season rewatch passes.

The web tracker actions and the public API share this layer so date
validation, pass lifecycle and inferred-run cancellation cannot drift
between surfaces. Adapters own their presentation only: the web views keep
their redirects, messages and toasts; the API returns the fresh breakdown
each action resolves.

Passes stay where the models keep them (``Season.rewatch_started_at``;
a show's pass is its seasons'). Repeat plays alone never open a pass here —
inference in ``rewatch_progress`` may still recognise them. Stopping an
explicit pass also suppresses the inferred candidate it would otherwise
leave behind, and cancelling a displayed run never deletes plays.
"""

from dataclasses import dataclass, field
from datetime import datetime, time

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from app import cache_utils
from app.models import TV, MediaTypes, Status
from app.services.progress_breakdown import build_progress_breakdown
from app.services.rewatch_progress import cancel_run, resolve_rewatch


class StaleRewatchRunError(Exception):
    """The displayed run no longer matches the current one.

    Carries the fresh, scope-appropriate breakdown so the caller can show
    the current run instead of acting on the stale one.
    """

    def __init__(self, breakdown):
        """Carry the fresh breakdown for the caller to present."""
        super().__init__("Rewatch progress changed. Review the current run.")
        self.breakdown = breakdown


@dataclass
class RewatchActionResult:
    """The fresh breakdown after an action, plus start-only details."""

    breakdown: object
    started_at: datetime | None = None
    skipped_seasons: list = field(default_factory=list)
    already_active: bool = False


def parse_rewatch_start(raw_value):
    """Return an aware datetime for a pass start, defaulting to now.

    Raises ValueError for anything unparseable or in the future, since a pass
    starting later than now would hide every play the user logs today.
    Accepts the date-only and timestamp forms the web form submits.
    """
    if raw_value is None:
        return timezone.now()
    value = str(raw_value).strip()
    if not value:
        return timezone.now()

    parsed = parse_datetime(value)
    if parsed is None:
        parsed_date = parse_date(value)
        if parsed_date is None:
            raise ValueError(value)
        parsed = datetime.combine(parsed_date, time.min)
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    if parsed > timezone.now():
        raise ValueError(value)
    return parsed


def _breakdown(tv, season):
    """Build the breakdown for the requested scope."""
    if season is not None:
        return build_progress_breakdown(season=season)
    return build_progress_breakdown(tv=tv)


def _clear_caches(tv, season):
    media_type = MediaTypes.SEASON.value if season is not None else MediaTypes.TV.value
    cache_utils.clear_library_view_caches(tv.user_id, media_types=(media_type,))


def _run_applies_to(run, season):
    """Return whether a run touches the requested season (any run for a show)."""
    if season is None:
        return True
    return season.item.season_number in {key[0] for key in run.keys}


def _already_fully_open(tv, season):
    """Return whether a start retry would only repeat an open pass."""
    if season is not None:
        return season.is_rewatching
    eligible = [
        row
        for row in tv.seasons.filter(item__season_number__gt=0)
        if row.status != Status.DROPPED.value
    ]
    return bool(eligible) and all(row.is_rewatching for row in eligible)


def _lock_show(tv):
    """Serialize rewatch actions per show, as progress cancellation does."""
    TV.objects.select_for_update().get(pk=tv.pk)


def start_rewatch(tv, *, season=None, started_at_raw=None):
    """Open a pass at ``started_at_raw`` (default now) for a show or season.

    A retry against an already-open scope is a no-op that keeps the original
    cutoff. Raises ValueError for an invalid or future date and
    ``RewatchAlreadyCompleteError`` when no season is left to rewatch.
    """
    started_at = parse_rewatch_start(started_at_raw)
    with transaction.atomic():
        _lock_show(tv)
        if _already_fully_open(tv, season):
            result = RewatchActionResult(
                breakdown=_breakdown(tv, season),
                started_at=started_at,
                already_active=True,
            )
            _clear_caches(tv, season)
            return result
        skipped = (season or tv).start_rewatch(started_at=started_at) or []
        _clear_caches(tv, season)
        return RewatchActionResult(
            breakdown=_breakdown(tv, season),
            started_at=started_at,
            skipped_seasons=list(skipped),
        )


def stop_rewatch(tv, *, season=None):
    """Close open passes in scope and suppress the inferred candidate.

    The candidate is resolved from the parent show before anything stops,
    matching the web tracker action. A season stop only suppresses a
    candidate that includes that season, never a sibling season's run.
    """
    with transaction.atomic():
        _lock_show(tv)
        parent = build_progress_breakdown(tv=tv)
        inferred = resolve_rewatch(
            tv, parent.seasons, include_explicit=False, include_candidates=True,
        )
        if inferred is not None and _run_applies_to(inferred, season):
            cancel_run(tv, inferred)
        (season or tv).stop_rewatch()
        _clear_caches(tv, season)
        return RewatchActionResult(breakdown=_breakdown(tv, season))


def cancel_rewatch_run(tv, *, season=None, run_key):
    """Cancel exactly the displayed run identified by ``run_key``.

    Raises ``StaleRewatchRunError`` — without writing anything — when there is no
    current run, the key does not match it, or (for a season request) the
    run does not include that season. Cancelling an explicit run also
    suppresses the inferred candidate and stops the scope's passes.
    """
    with transaction.atomic():
        _lock_show(tv)
        parent = build_progress_breakdown(tv=tv)
        run = parent.rewatch_run
        if run is None or not run_key or run.key != run_key or not _run_applies_to(run, season):
            raise StaleRewatchRunError(_breakdown(tv, season))
        cancel_run(tv, run)
        if run.explicit:
            inferred = resolve_rewatch(
                tv, parent.seasons, include_explicit=False, include_candidates=True,
            )
            if inferred is not None and _run_applies_to(inferred, season):
                cancel_run(tv, inferred)
            (season or tv).stop_rewatch()
        _clear_caches(tv, season)
        return RewatchActionResult(breakdown=_breakdown(tv, season))
