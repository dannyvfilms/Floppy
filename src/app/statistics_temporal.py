"""How an interest developed inside one year of Your Media Story.

A year's total cannot say whether an interest built up, held steady or was one
binge. These helpers read the bounded monthly breakdown the collector keeps
for yearly buckets and name the shape, with the evidence behind it. They take
plain dicts keyed by month number (1 to 12), so they need no database.

Patterns, in the order they are tried:

- ``transition``: the interest's share of the media scope jumps between the
  first and second half of the observed months.
- ``emerging``: it grows from little to a lot, with enough prior evidence that
  the first import is not mistaken for a new interest.
- ``sustained``: it stays active across a meaningful part of the year without
  one month holding most of it.
- ``concentrated``: one month holds most of it (a binge).

A pattern is only claimed over months that were observed at all (the media
scope had recorded activity). Too few observed months gives no claim.
"""

PATTERNS = ("transition", "emerging", "sustained", "concentrated")


def _share(minutes, relevant):
    return minutes / relevant if relevant > 0 else 0.0


def classify_year(candidate_months, relevant_months, config, *, prior_observed):
    """Return the temporal shape of one year's activity, or None.

    ``candidate_months`` and ``relevant_months`` map month number to minutes
    for the subject and for its comparison scope. ``prior_observed`` says the
    scope was recorded in an earlier period, so a quiet start is real.
    """
    observed = sorted(month for month, value in relevant_months.items() if value > 0)
    if len(observed) < int(config["temporal_min_comparable_subdivisions"]):
        return None
    minutes = {month: float(candidate_months.get(month, 0.0)) for month in observed}
    total = sum(minutes.values())
    if total <= 0:
        return None
    floor = float(config["temporal_active_min_minutes"])
    active = [month for month in observed if minutes[month] >= floor]
    top_share = max(minutes.values()) / total
    half = len(observed) // 2
    early, late = observed[:half], observed[half:]
    early_share = _share(
        sum(minutes[m] for m in early), sum(relevant_months[m] for m in early)
    )
    late_share = _share(
        sum(minutes[m] for m in late), sum(relevant_months[m] for m in late)
    )
    evidence = {
        "observedMonths": len(observed),
        "activeMonths": len(active),
        "topMonthShare": round(top_share, 4),
        "earlyShare": round(early_share, 4),
        "lateShare": round(late_share, 4),
        "firstActiveMonth": active[0] if active else None,
    }
    result = {"pattern": None, **evidence}
    min_active = int(config["temporal_min_active_subdivisions"])
    if len(active) < min_active:
        if top_share >= float(config["temporal_binge_month_share"]):
            result["pattern"] = "concentrated"
        return result

    ratio = float(config["transition_min_relative_change"])
    grew = late_share >= ratio * early_share and late_share > early_share
    late_active = sum(1 for month in active if month in late)
    if (
        grew
        and late_share - early_share >= float(config["transition_min_share_delta"])
        and late_active >= min_active
    ):
        result["pattern"] = "transition"
        return result

    # A quiet start only counts when the scope was recorded before it: the
    # first import of a library is not an interest appearing.
    before_first = sum(1 for month in observed if month < active[0])
    recorded_before = prior_observed or before_first >= int(
        config["temporal_min_comparable_subdivisions"]
    )
    if (
        grew
        and recorded_before
        and late_active >= min_active
        and late_active > len(active) - late_active
    ):
        result["pattern"] = "emerging"
        return result

    if (
        len(active) / len(observed) >= float(config["sustained_interest_min_fraction"])
        and top_share < float(config["temporal_binge_month_share"])
    ):
        result["pattern"] = "sustained"
    elif top_share >= float(config["temporal_binge_month_share"]):
        result["pattern"] = "concentrated"
    return result
