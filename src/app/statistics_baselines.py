"""Comparison periods for annual Media Story scoring.

A year is judged against the years around it, not against every year on
record: habits, services and tracking completeness change over a life. Three
contexts are kept apart, each answering a different question.

- ``local``: the nearest comparable years on either side (what was usual then).
- ``historical``: every comparable year (what is usual for this person).
- ``transition``: only the comparable years before (what changed since).

A year is comparable only if its media scope was recorded at all. A year with
no recorded activity is unobserved, never a confirmed zero. These helpers take
plain lists so they can be tested without a database.
"""

from datetime import date

BASELINE_NAMES = ("local", "historical", "transition")
_DECADE_LABEL_LENGTH = 5  # "2020s"


def _decade_start(subject_key):
    """Return the first year of a release-decade subject such as ``2020s``."""
    text = str(subject_key or "")
    if len(text) == _DECADE_LABEL_LENGTH and text.endswith("s") and text[:4].isdigit():
        return int(text[:4])
    return None


def subject_available(dimension, subject_key, period):
    """Say whether a subject could exist yet in a period.

    Only release decades are certain to have this limit: a 2020s release
    cannot be watched or played in 2005, so 2005 says nothing about it.
    """
    if dimension != "decade":
        return True
    first = _decade_start(subject_key)
    start = period.get("start")
    if first is None or not isinstance(start, date):
        return True
    return start.year >= first


def comparable_indices(index, periods, relevant, config, dimension, subject_key):
    """Return the other periods that can fairly be compared with ``index``."""
    target = relevant[index] if index < len(relevant) else 0
    floor = float(config["annual_min_comparable_fraction"]) * float(target or 0)
    found = []
    for other, period in enumerate(periods):
        if other == index or not period.get("elapsed_days"):
            continue
        amount = relevant[other] if other < len(relevant) else 0
        if not amount or amount < floor:
            continue
        if not subject_available(dimension, subject_key, period):
            continue
        found.append(other)
    return found


def baseline_sets(index, comparable, config):
    """Map each baseline name to its period indices; omit ones with too few."""
    count = int(config["annual_local_neighbor_count"])
    minimum = int(config["annual_local_min_comparable_periods"])
    nearest = sorted(comparable, key=lambda other: (abs(other - index), other))
    before = [other for other in comparable if other < index]
    sets = {
        "local": sorted(nearest[:count]),
        "historical": list(comparable),
        # Nearest first, so a long history is not dragged in by its far end.
        "transition": sorted(sorted(before, key=lambda other: index - other)[:count]),
    }
    return {name: found for name, found in sets.items() if len(found) >= minimum}


def combine_scores(scores, config):
    """Weighted mean of per-baseline scores over the baselines that exist."""
    weights = {
        name: float(config[f"annual_{name}_weight"]) for name in scores
    }
    total = sum(weights.values())
    if not scores or total <= 0:
        return 0.0
    return sum(scores[name] * weights[name] for name in scores) / total
