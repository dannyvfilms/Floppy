"""Split the Statistics model into what the first screen needs and the rest.

The page used to carry every ranking mode, every contributor row, the daily
hours of every media type and each media type's story in its first response
(megabytes for a large library). The first response now carries the visible
part, and the rest is read from the same snapshot when it is asked for:
``statistics_detail`` in ``statistics_views`` serves these functions.

Nothing is cut: a deferred part is complete when it arrives.
See docs/architecture/statistics-payload.md.
"""

# The ranking mode the Top Interests section opens on (StatisticsRankings.jsx).
DEFAULT_INTEREST_MODE = "genres"
DETAIL_SECTIONS = ("daily", "story", "interests", "streak")


def _row_keys(groups_by_mode, modes):
    keys = set()
    for mode in modes:
        for groups in (groups_by_mode.get(mode) or {}).values():
            for group in groups:
                keys.update(group.get("rows") or [])
    return keys


def _kinds_with_rows(groups_by_mode):
    return {
        mode: [kind for kind, groups in by_kind.items() if groups]
        for mode, by_kind in groups_by_mode.items()
    }


def _lean_interests(rankings, groups_field, rows_field, kinds_field):
    groups_by_mode = rankings.get(groups_field) or {}
    rows = rankings.get(rows_field) or {}
    first = [DEFAULT_INTEREST_MODE] if DEFAULT_INTEREST_MODE in groups_by_mode else []
    keep = set(_row_keys(groups_by_mode, first))
    return {
        groups_field: {mode: groups_by_mode[mode] for mode in first},
        rows_field: {key: rows[key] for key in keep if key in rows},
        kinds_field: _kinds_with_rows(groups_by_mode),
    }


def lean_rankings(rankings):
    """Rankings without the interest modes nobody has opened yet."""
    if not rankings:
        return rankings
    return {
        **rankings,
        **_lean_interests(
            rankings, "interests", "contributorRows", "interestKinds",
        ),
        **_lean_interests(
            rankings, "ratingInterests", "ratingContributorRows", "ratingInterestKinds",
        ),
    }


def interest_mode_detail(rankings, mode, rating=False):
    """One interest mode, with the contributor rows its groups point at."""
    groups_field = "ratingInterests" if rating else "interests"
    rows_field = "ratingContributorRows" if rating else "contributorRows"
    groups_by_mode = (rankings or {}).get(groups_field) or {}
    rows = (rankings or {}).get(rows_field) or {}
    keep = _row_keys(groups_by_mode, [mode])
    return {
        "mode": mode,
        "rating": bool(rating),
        "groups": groups_by_mode.get(mode) or {},
        "contributorRows": {key: rows[key] for key in keep if key in rows},
    }


def lean_story(story):
    """Keep the all-types story; each type's own story is read when it is chosen."""
    if not story:
        return story
    by_scope = story.get("byScope") or {}
    return {
        **story,
        "byScope": {"all": by_scope["all"]} if "all" in by_scope else {},
        "deferredScopes": [scope for scope in by_scope if scope != "all"],
    }


def story_scope_detail(story, scope):
    """Return one story scope with the name it was asked for."""
    return {"scope": scope, "observations": ((story or {}).get("byScope") or {}).get(scope)}


def lean_streaks(streaks):
    """Streaks without each type's ranked rows, which only the drill-down shows.

    The rows list every title, channel or track that ever had a streak: tens of
    megabytes for a long video or music history, sent twice by the API.
    Each type keeps its headline, groupings and counts, and is marked
    ``rankings_deferred``; ``streak_rankings_detail`` serves the rows.
    """
    by_type = (streaks or {}).get("by_type") or {}
    if not by_type:
        return streaks
    return {
        **streaks,
        "by_type": {
            kind: {
                **{key: value for key, value in item.items() if key != "rankings"},
                "rankings_deferred": True,
            }
            for kind, item in by_type.items()
        },
    }


def lean_streak_data(data):
    """Return the statistics data with lean streaks, leaving the cached copy alone."""
    return {**data, "streaks": lean_streaks(data.get("streaks"))} if data.get("streaks") else data


def streak_rankings_detail(streaks, kind):
    """One type's complete ranked streak rows, keyed by grouping."""
    item = ((streaks or {}).get("by_type") or {}).get(kind) or {}
    return {"kind": kind, "rankings": item.get("rankings") or {}}
