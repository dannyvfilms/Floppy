"""Retract a watch without destroying the record that it happened.

Marking something unwatched and deleting its history are different operations
and must stay different. Today a provider's "mark unplayed" runs a bare
``.delete()`` over every matching row, so one click in Jellyfin can remove a
decade of rewatches — and because those filters are hardcoded to TMDB, on a
TVDB-sourced or grouped-anime item the same click silently does nothing at all.

Retraction here reverts the *state* the user sees and deletes only plays that
can be attributed to a specific recorded event. Anything unattributable is
preserved and surfaced, because a play we cannot identify is far more likely to
be someone's genuine history than the one the provider means.
"""

import logging

from django.db import transaction
from django.db.models import F

from app.models import MediaTypes, Status

logger = logging.getLogger(__name__)


class RetractionResult:
    """What a retraction actually did."""

    __slots__ = ("attributable", "deleted_plays", "preserved_plays", "rows_reverted")

    def __init__(
        self,
        *,
        deleted_plays=0,
        preserved_plays=0,
        rows_reverted=0,
        attributable=True,
    ):
        """Store the outcome."""
        self.deleted_plays = deleted_plays
        self.preserved_plays = preserved_plays
        self.rows_reverted = rows_reverted
        self.attributable = attributable


def _revert_status(row):
    """Move a tracking row back to in-progress without deleting it.

    Clearing ``start_date`` as well as ``end_date`` matters: history treats a
    movie with either date as placed on a day, so leaving the start behind kept
    an unwatched title visible as an in-progress history entry.
    """
    if row.status != Status.COMPLETED.value and row.start_date is None:
        return False
    row.status = Status.IN_PROGRESS.value
    row.start_date = None
    row.end_date = None
    row.save(update_fields=["status", "start_date", "end_date"])
    return True


def _is_viewing(row):
    """Whether a tracking row records a finished viewing of the movie."""
    return row.status == Status.COMPLETED.value or row.end_date is not None


def _same_moment(left, right):
    """Whether two timestamps name the same instant, to client precision."""
    return left is not None and abs((left - right).total_seconds()) <= 1


@transaction.atomic
def retract_movie_watch(user, item, *, external_id=None, played_at=None):
    """Retract a movie watch, keeping unattributable plays.

    With an ``external_id`` this removes exactly the play that event created.
    With ``played_at`` it reverts only the single play-less viewing finished at
    that moment. Without either, "this movie is not watched any more" is not
    evidence about which viewing was wrong, so the row is reverted only when it
    is the one unambiguous viewing; two or more completed viewings, or one that
    holds several plays, are all kept (#2210).
    """
    from app.models import Movie, MoviePlay

    rows = list(Movie.objects.filter(user=user, item=item))
    if not rows:
        return RetractionResult()

    plays = MoviePlay.objects.filter(movie__in=rows)
    deleted = 0
    touched = set()
    if external_id:
        touched = set(
            plays.filter(external_id=external_id).values_list("movie_id", flat=True),
        )
        deleted, _ = plays.filter(external_id=external_id).delete()

    play_movie_ids = set(plays.values_list("movie_id", flat=True))
    viewings = [row for row in rows if _is_viewing(row)]
    if external_id:
        # A row that lost its last play has no viewing left; one that still
        # has plays keeps its status and takes the latest remaining date.
        targets = [
            row for row in rows if row.pk in touched and row.pk not in play_movie_ids
        ]
        for row in rows:
            if row.pk in touched and row.pk in play_movie_ids:
                latest = row.plays.order_by("-end_date", "-id").first()
                row.end_date = latest.end_date
                row.save(update_fields=["end_date"])
    elif played_at is not None:
        targets = [
            row
            for row in viewings
            if row.pk not in play_movie_ids and _same_moment(row.end_date, played_at)
        ][:1]
    elif len(viewings) <= 1 and not play_movie_ids:
        targets = rows
    else:
        targets = []

    reverted = sum(_revert_status(row) for row in targets)

    return RetractionResult(
        deleted_plays=deleted,
        preserved_plays=plays.count(),
        rows_reverted=reverted,
        attributable=bool(deleted or (played_at is not None and reverted)),
    )


@transaction.atomic
def retract_episode_watch(
    user,
    item,
    *,
    external_id=None,
    watch_operation_id=None,
):
    """Retract an episode watch, keeping unattributable plays.

    Every ``Episode`` row is one watch, so there is no status to revert
    independently of the rows. With an ``external_id`` or
    ``watch_operation_id`` exactly the matching play is removed. Without one
    the most recent play is dropped and the rest are kept — a provider saying
    "unwatched" is at most evidence about the latest viewing, never about all
    of them.
    """
    from app.models import Episode

    rows = Episode.objects.filter(item=item, related_season__user=user)
    if not rows.exists():
        return RetractionResult()

    if watch_operation_id:
        target = rows.filter(watch_operation_id=watch_operation_id).first()
        attributable = target is not None
    elif external_id:
        target = rows.filter(external_id=external_id).first()
        attributable = target is not None
    else:
        # The latest finished play, never an open one ahead of it: databases
        # disagree on where a NULL end date sorts.
        target = rows.order_by(
            F("end_date").desc(nulls_last=True),
            "-id",
        ).first()
        attributable = False

    deleted = 0
    if target is not None:
        related_season = target.related_season
        target.delete()
        deleted = 1
        related_season._sync_status_after_episode_change()

    return RetractionResult(
        deleted_plays=deleted,
        preserved_plays=rows.count(),
        attributable=attributable,
    )


def retract_watch(
    user,
    item,
    *,
    external_id=None,
    watch_operation_id=None,
    played_at=None,
):
    """Retract a watch for any item type that has one."""
    if item.media_type == MediaTypes.MOVIE.value:
        return retract_movie_watch(
            user,
            item,
            external_id=external_id,
            played_at=played_at,
        )
    if item.media_type == MediaTypes.EPISODE.value:
        return retract_episode_watch(
            user,
            item,
            external_id=external_id,
            watch_operation_id=watch_operation_id,
        )

    return _retract_flat(user, item)


@transaction.atomic
def _retract_flat(user, item):
    """Revert completed rows for a type where a repeat is a duplicate row."""
    from django.apps import apps

    model = apps.get_model(app_label="app", model_name=item.media_type)
    rows = list(model.objects.filter(user=user, item=item))
    reverted = sum(_revert_status(row) for row in rows)

    return RetractionResult(rows_reverted=reverted, attributable=False)
