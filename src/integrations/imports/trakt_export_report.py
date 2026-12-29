"""What a Trakt data export import did with each source record."""

from collections import Counter, defaultdict

from django.utils.translation import gettext_noop

# Records named per reason before the rest are only counted.
NAMED_PER_REASON = 20

STAGE_LABELS = {
    "history": gettext_noop("Watch history"),
    "watchlist": gettext_noop("Watchlist"),
    "ratings": gettext_noop("Ratings"),
    "notes": gettext_noop("Notes"),
    "comments": gettext_noop("Comments"),
    "collection": gettext_noop("Collection"),
}


def describe(entry):
    """Return a short human name for one Trakt export record."""
    body = entry.get("movie") or entry.get("show") or {}
    name = body.get("title") or "Unknown title"
    if body.get("year") and "movie" in entry:
        name = f"{name} ({body['year']})"
    episode = entry.get("episode")
    if episode and episode.get("season") is not None:
        name = f"{name} S{episode['season']:02d}E{episode.get('number', 0):02d}"
    elif entry.get("season") and entry["season"].get("number") is not None:
        name = f"{name} season {entry['season']['number']}"
    watched_at = entry.get("watched_at")
    if watched_at:
        name = f"{name}, watched {watched_at[:16].replace('T', ' ')}"
    return name


class ImportReport:
    """Count records per section and keep the reason for each one left out."""

    def __init__(self):
        """Start with nothing read."""
        self.stage = None
        self.totals = Counter()
        self._outcomes = defaultdict(dict)
        self._record = None
        self._begun = defaultdict(set)

    def add_records(self, count):
        """Add source records read for the current section."""
        if self.stage in STAGE_LABELS:
            self.totals[self.stage] += count

    def begin(self, entry):
        """Start following one record."""
        self._record = entry
        self._begun[self.stage].add(id(entry))

    def note(self, outcome, reason):
        """Keep the first reason the current record was not imported."""
        if self.stage not in STAGE_LABELS or self._record is None:
            return
        self._outcomes[self.stage].setdefault(
            id(self._record),
            (outcome, reason, describe(self._record)),
        )

    def render(self):
        """Return the report as plain text, one block per section read."""
        lines = []
        for stage, label in STAGE_LABELS.items():
            total = self.totals[stage]
            if not total:
                continue
            outcomes = self._outcomes[stage].values()
            counts = Counter(outcome for outcome, _, _ in outcomes)
            reached = len(self._begun[stage])
            imported = reached - len(outcomes)
            line = (
                f"{label}: {total} in the file, {imported} imported, "
                f"{counts['skipped']} skipped, {counts['unresolved']} unresolved"
            )
            if total > reached:
                line = f"{line}, {total - reached} not reached"
            lines.append(f"{line}.")
            grouped = defaultdict(list)
            for outcome, reason, name in outcomes:
                grouped[outcome, reason].append(name)
            for (outcome, reason), names in sorted(grouped.items()):
                shown = "; ".join(names[:NAMED_PER_REASON])
                if len(names) > NAMED_PER_REASON:
                    shown = f"{shown}; and {len(names) - NAMED_PER_REASON} more"
                lines.append(
                    f"- {outcome.capitalize()}, {reason} ({len(names)}): {shown}",
                )
        return "\n".join(lines)
