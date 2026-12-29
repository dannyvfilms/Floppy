"""Settle parked Netflix rows show by show, before a person sees them.

One row alone often cannot tell two shows called "The Office" apart, but
twelve episode names together can.  After an import this looks at each group
the review page would show: when the episode names point at exactly one show
the plays are recorded, otherwise the likeliest title is stored on the rows as
a suggestion the person confirms with one press.  Nothing is recorded because
a title is popular.
"""

import logging
from difflib import SequenceMatcher
from itertools import product

from app.models import MediaTypes
from app.providers import services
from integrations import netflix_triage
from integrations.imports import netflix
from integrations.models import NetflixPendingRow

logger = logging.getLogger(__name__)

# How many shows of one name are compared.  Each costs a request per season.
MAX_SHOWS = 4
# Episode names a show must carry before its plays are recorded: one is
# enough when the title is exact, a differently named show needs two.
EXACT_TITLE_EVIDENCE = 1
OTHER_TITLE_EVIDENCE = 2
# How close a movie title must be to be offered as the likely match.
NEAR_TITLE = 0.85


def settle(user, resolver, row_ids=None):
    """Record what the groups prove and store a suggestion for the rest.

    ``row_ids`` limits the work to groups holding one of those rows.  Returns
    ``[(media_type, created)]``, one entry per play recorded.
    """
    recorded = []
    for summary, rows in netflix_triage.group_rows(netflix_triage.pending_rows(user)):
        if row_ids is not None and not any(row.id in row_ids for row in rows):
            continue
        try:
            if summary["kind"] == netflix_triage.SHOW_GROUP:
                recorded += _settle_show(user, resolver, summary["name"], rows)
            else:
                _suggest_movie(resolver, rows)
        except services.ProviderAPIError:
            resolver.outage = True
            logger.warning("Netflix group %r: TMDB unavailable", summary["name"])
    return recorded


def _targets(name, rows):
    """Return the ``(season, episode name)`` pairs that say which show this is."""
    pairs = {
        (
            row.season_number,
            netflix._normalize_match(netflix._episode_title(row.title, name) or ""),
        )
        for row in rows
    }
    return {
        (season_number, target)
        for season_number, target in pairs
        if target and not netflix._GENERIC_EPISODE_RE.match(target)
    }


def _choose_show(resolver, name, rows):
    """Pick the show whose episodes these are.

    Returns ``(show, certain, candidates)``; ``show`` is None when nothing
    points at one, and ``certain`` says whether its plays may be recorded.
    """
    watched = [row.watched_at for row in rows if row.watched_at]
    first_watched = min(watched) if watched else None
    exact = resolver._title_matches(name, MediaTypes.TV.value, first_watched)
    exact_ids = {netflix._result_id_str(show) for show in exact}
    others = [
        show
        for show in resolver._released_by(
            resolver._search_results(name, MediaTypes.TV.value), first_watched,
        )
        if netflix._result_id_str(show) not in exact_ids
    ]
    candidates = (exact + others)[: netflix.SEARCH_RESULT_LIMIT]
    targets = _targets(name, rows)

    # Reading only the season each row names is cheap and usually enough; whole
    # shows are read when no candidate has the episode where Netflix says.
    for own_season, (group, needed, share) in product(
        (True, False),
        (
            (exact, EXACT_TITLE_EVIDENCE, 0),
            (others, OTHER_TITLE_EVIDENCE, len(targets) / 2),
        ),
    ):
        hits = [
            (
                len(resolver.named_episodes(
                    netflix._result_id_str(show), targets, own_season=own_season,
                )),
                show,
            )
            for show in group[:MAX_SHOWS]
        ] if targets else []
        best, show = max(hits, key=lambda hit: hit[0], default=(0, None))
        if best:
            rivals = sum(1 for count, _show in hits if count)
            certain = rivals == 1 and best >= needed and best >= share
            return show, certain, candidates
    # No episode name helps.  A single show of that name, or the one of
    # several the person tracks or Netflix streams, is still the likely one.
    show = None
    if len(exact) == 1:
        show = exact[0]
    elif exact:
        show = resolver._tracked_show(exact) or resolver.streamed_on_netflix(
            exact, MediaTypes.TV.value,
        )
    return show, False, candidates


def _settle_show(user, resolver, name, rows):
    show, certain, candidates = _choose_show(resolver, name, rows)
    offered = [
        netflix.candidate_payload(result, MediaTypes.TV.value) for result in candidates
    ]
    chosen = netflix.candidate_payload(show, MediaTypes.TV.value) if show else None
    results = (
        netflix_triage.preview(user, rows, name, chosen["id"], resolver=resolver)
        if chosen
        else [{}] * len(rows)
    )

    recorded, left = [], []
    for row, result in zip(rows, results, strict=True):
        if certain and result.get("ok"):
            item, error, created = netflix_triage.record_row(
                row,
                chosen["id"],
                MediaTypes.TV.value,
                result["season"],
                result["episode"],
                resolver=resolver,
            )
            if item is not None and not error:
                recorded.append((MediaTypes.TV.value, created))
                continue
        row.candidates = offered or row.candidates
        row.suggestion = _suggestion(chosen, result)
        if chosen:
            # An unlabelled row ("Black Lagoon: Chase") is now known to belong
            # to a show, so later imports recognise the show by name.
            row.series_key = name[:300]
            row.media_type = MediaTypes.TV.value
        left.append(row)
    NetflixPendingRow.objects.bulk_update(
        left, ["candidates", "suggestion", "series_key", "media_type"],
    )
    return recorded


def _suggestion(chosen, result):
    if not chosen:
        return {}
    located = result.get("problem") in ("", netflix_triage.DATE_PROBLEM)
    return {
        **chosen,
        "season": result.get("season") if located else None,
        "episode": result.get("episode") if located else None,
        "episodeName": result.get("episodeName", "") if located else "",
    }


def _suggest_movie(resolver, rows):
    """Offer the one movie this title can mean.

    Remakes share a title, so the one Netflix itself streams is offered; when
    that does not single one out either, the title stays a question.
    """
    title = rows[0].title
    watched = [row.watched_at for row in rows if row.watched_at]
    first_watched = min(watched) if watched else None
    media_type = MediaTypes.MOVIE.value
    matches = resolver._title_matches(title, media_type, first_watched)
    if not matches:
        wanted = netflix.normalize_title(title)
        matches = [
            result
            for result in resolver._released_by(
                resolver._search_results(title, media_type), first_watched,
            )
            if any(
                SequenceMatcher(None, wanted, netflix.normalize_title(value)).ratio()
                >= NEAR_TITLE
                for value in netflix._result_title_values(result)
            )
        ]
    match = (
        matches[0] if len(matches) == 1
        else resolver.streamed_on_netflix(matches, media_type)
    )
    suggestion = netflix.candidate_payload(match, media_type) if match else {}
    for row in rows:
        row.suggestion = suggestion
    NetflixPendingRow.objects.bulk_update(rows, ["suggestion"])
