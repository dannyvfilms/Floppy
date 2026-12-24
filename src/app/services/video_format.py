"""Canonical, provider-neutral classification of a video item's format.

One shared item carries one format class: ``short``, ``regular``, ``live``
or ``archive``. Blank on the item means unclassified -- never regular. The
class is written only from positive evidence (an explicit Shorts route, a
Shorts renderer, or a player response that belongs to the requested video);
duration, artwork shape and Shorts eligibility never classify a video.
"""

from app.models import Item

SHORT = "short"
REGULAR = "regular"
LIVE = "live"
ARCHIVE = "archive"
UNKNOWN = "unknown"

FORMATS = (SHORT, REGULAR, LIVE, ARCHIVE)
FILTER_VALUES = frozenset({*FORMATS, UNKNOWN})
LABELS = {
    SHORT: "Short-form",
    REGULAR: "Regular video",
    LIVE: "Livestream",
    ARCHIVE: "Livestream replay",
    UNKNOWN: "Unknown",
}

SOURCE_SHORTS_URL = "shorts_url"
SOURCE_SHORTS_RENDERER = "shorts_renderer"
SOURCE_PLAYER_RESPONSE = "player_response"
SOURCE_HISTORY_BADGE = "history_badge"


def normalize(value):
    """Return the canonical format for ``value``, or "" when unclassified."""
    text = str(value or "").strip().lower()
    return text if text in FORMATS else ""


def filter_value(value):
    """Return the stored class a filter value selects; unknown selects blank."""
    return normalize(value)


def is_shorts_url(url):
    """Whether a watch URL is an explicit Shorts route."""
    return "/shorts/" in str(url or "")


def merge(current, new):
    """Combine stored and newly observed classes without losing positive evidence.

    A Short stays a Short when it is later watched through a normal watch
    URL, and a livestream becomes an archive when its replay evidence
    arrives. No other transition overwrites a stored class.
    """
    current = normalize(current)
    new = normalize(new)
    if not new:
        return current
    if not current or current == new:
        return new
    if current == SHORT:
        return SHORT
    if current == LIVE and new == ARCHIVE:
        return ARCHIVE
    if current in (LIVE, ARCHIVE):
        return current
    if new == SHORT:
        return SHORT
    return new


def record(item, new_format, source):
    """Record positive format evidence on a shared video item.

    @returns True when the stored class (or its provenance) changed.
    """
    new = normalize(new_format)
    if not new or item is None or not getattr(item, "pk", None):
        return False
    if normalize(item.video_format) == new and getattr(item, "video_format_source", ""):
        return False
    row = (
        Item.objects.filter(pk=item.pk)
        .values_list("video_format", "video_format_source")
        .first()
    )
    if row is None:
        return False
    current, current_source = row
    merged = merge(current, new)
    if merged == current and current_source:
        item.video_format = current
        item.video_format_source = current_source
        return False
    updated = Item.objects.filter(pk=item.pk, video_format=current).update(
        video_format=merged,
        video_format_source=source or current_source,
    )
    if not updated:
        # Another writer classified it first; keep the in-memory copy honest.
        fresh = (
            Item.objects.filter(pk=item.pk)
            .values_list("video_format", "video_format_source")
            .first()
        )
        if fresh:
            item.video_format, item.video_format_source = fresh
        return False
    item.video_format = merged
    item.video_format_source = source or current_source
    return True


def record_url_evidence(item, watch_urls, source=SOURCE_SHORTS_URL):
    """Record a Short when any known watch URL for the item is a Shorts route."""
    if any(is_shorts_url(url) for url in watch_urls or ()):
        return record(item, SHORT, source)
    return False


def effective_format(item, watch_url="", tag_format=""):
    """Canonical format for duration/statistics cohorts, with legacy fallback.

    The item's stored class wins. A Shorts watch URL and an older
    ``VideoGameTag.content_format`` still count during the transition, so
    existing cohorts do not change merely because of the move. Anything
    else is unknown, matching the values those cohorts already used.
    """
    stored = normalize(getattr(item, "video_format", "") if item else "")
    if stored:
        return stored
    if is_shorts_url(watch_url):
        return SHORT
    tagged = normalize(tag_format)
    return tagged or UNKNOWN
