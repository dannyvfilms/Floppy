"""Your Media Story: discover interesting changes in a user's activity over time.

The range aggregator walks cached day payloads once (see
``statistics_aggregator._merge_day``). While it does, a ``TrendCollector``
buckets each day's per-title activity into the periods of the stacked
"Played Hours by Media Type" chart. This module then turns those buckets into
candidate observations (a title binge, a genre surge, a cross-media theme,
...), scores them against the user's own median period, and picks one
observation per period with a global, uniqueness-aware assignment.

Buckets mirror the chart exactly: the chart script picks day/week/month/year
from the selected span (``chooseBucket`` in statistics-charts.js), so the
story's cards line up with its bars. Text is produced from stored template
ids and variables so a cached snapshot can be re-localized per request (see
``refresh_media_story``); the scoring/selection code never formats prose.

Discovery works for any range the Statistics page offers. ``build_media_story``
publishes one selection for "all media" plus one per media type, so the
client-side media filter can show observations discovered within that medium
without a second aggregation.
"""

import calendar as _calendar
import copy
import itertools
import logging
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from django.utils import dateformat, timezone
from django.utils.translation import (
    get_language_info,
    gettext,
    ngettext,
    npgettext,
    pgettext,
)

from app import media_concepts
from app.history_artwork import attach_list_art
from app.models import Album, MediaTypes, PodcastShow, VideoPlay
from app.play_duration import is_reported_video_position
from app.services import youtube_api, youtube_game_inference
from app.statistics_baselines import (
    baseline_sets,
    combine_scores,
    comparable_indices,
)
from app.statistics_goal_cards import _music_track_href, _podcast_href
from app.statistics_rankings import (
    _batches,
    _country_label,
    _decade,
    _read_album_years,
    _read_artist_countries,
    _read_authors,
    _read_metadata,
    _read_studios,
)
from app.statistics_temporal import classify_year, seasonal_check
from app.statistics_title_terms import assign_title_terms, group_related_terms
from app.stats_utils import (
    MEDIA_TYPE_HOURS_ORDER,
    _coerce_genre_list,
    format_statistics_duration,
)
from app.templatetags import app_tags

logger = logging.getLogger(__name__)

# Specificity weights per observation dimension. Kept beside the rest of the
# scoring configuration so calibration is one place, not scattered constants.
DIMENSION_WEIGHTS = {
    "provider_keyword": 1.50,
    "game_theme": 1.50,
    # A franchise or series ties titles together more specifically than a
    # genre, but a one-game series says little, so it sits below keywords.
    "franchise": 1.25,
    # Inferred from video titles alone, so it counts for less than a stated
    # keyword even after the corroboration it must pass.
    "title_term": 1.0,
    # Individual titles and bare media-type surges are slightly discounted:
    # they describe consumption without much information of their own, while
    # an exceptional title remains a strong candidate on its own evidence.
    "title": 0.88,
    "channel": 1.00,
    "artist": 1.00,
    "album": 1.00,
    "author": 1.00,
    "genre": 1.00,
    "media_type": 0.80,
    "platform": 0.85,
    "studio": 0.65,
    "decade": 0.45,
    "country": 0.35,
    "language": 0.35,
    "tag": 0.80,
    "diversity": 0.50,
    "focus": 0.75,
}
GROUPED_DIMENSIONS = (
    "genre",
    "provider_keyword",
    "game_theme",
    "franchise",
    "title_term",
    "tag",
    "studio",
    "decade",
    "country",
    "language",
    "platform",
    "author",
    "artist",
    "album",
    "channel",
)
PREFERENCE_DIMENSIONS = GROUPED_DIMENSIONS
CREATOR_DIMENSIONS = ("channel", "artist", "album", "author")
BROAD_DIMENSIONS = ("decade", "country", "language", "studio", "platform")
RETURNING_DIMENSIONS = ("title", "artist", "author", "channel")
# Dimensions whose repetition only mildly diminishes a retrospective:
# different genres, keywords, or themes are different discoveries even when
# they share a metadata source, unlike repeated catalog classifications.
INFORMATIVE_DIMENSIONS = (
    "genre",
    "provider_keyword",
    "game_theme",
    "franchise",
    "title_term",
    "tag",
)
# Grouped dimensions eligible for the independent-contribution multiplier.
# Generic catalog classifications (decade, country, language, studio,
# platform) are deliberately excluded so the multiplier cannot bypass the
# specificity and prevalence corrections applied to those dimensions.
INDEPENDENT_CONTRIBUTION_DIMENSIONS = (
    "genre",
    "provider_keyword",
    "game_theme",
    "franchise",
    "title_term",
    "tag",
    "artist",
    "album",
    "author",
    "channel",
)
# Creator dimensions whose distinct-content count carries its own surprise
# signal (a channel publishing far more videos than usual, for example).
ACTIVITY_COUNT_DIMENSIONS = ("channel", "artist", "album", "author")
# Broad discovery classes used only for global selection balance. Title
# observations are soft-capped as a class, while shared-interest dimensions
# repeat comparatively cheaply; this is not a user-facing taxonomy.
DISCOVERY_CLASSES = {
    "title": "individual_title",
    "focus": "individual_title",
    "genre": "shared_interest",
    "provider_keyword": "shared_interest",
    "game_theme": "shared_interest",
    "franchise": "shared_interest",
    "title_term": "shared_interest",
    "tag": "shared_interest",
    "channel": "creator_interest",
    "artist": "creator_interest",
    "album": "creator_interest",
    "author": "creator_interest",
    "media_type": "media_type_surge",
    "decade": "catalog_classification",
    "country": "catalog_classification",
    "language": "catalog_classification",
    "studio": "catalog_classification",
    "platform": "catalog_classification",
    "diversity": "consumption_pattern",
}

# Central scoring configuration. Candidate generators and the selector read
# these instead of scattering constants through the discovery code.
TREND_CONFIG = {
    # Hybrid interestingness model (see _score_candidate).
    "smoothing_hours": 2.0,
    "surprise_cap": 3.0,
    # Annual buckets hold so many hours that raw excess drowns preference
    # change, so a year scores sqrt(excess) with a wider smoothing floor.
    # Experimental starting points, to be calibrated by production replay.
    "annual_excess_exponent": 0.50,
    "annual_smoothing_hours": 5.0,
    "annual_surprise_cap": 3.0,
    # A year is judged against its neighbours (local), every comparable year
    # (historical) and the years before it (transition); see
    # statistics_baselines.py. Experimental starting points.
    "annual_local_neighbor_count": 4,
    "annual_local_min_comparable_periods": 2,
    "annual_min_comparable_fraction": 0.10,
    "annual_local_weight": 0.65,
    "annual_historical_weight": 0.20,
    "annual_transition_weight": 0.15,
    # A subject that stays above its usual share across neighbouring years
    # keeps a share of its historical score even when neighbours match it.
    "annual_sustained_min_neighbors": 2,
    "annual_sustained_credit": 0.50,
    # Temporal families inside a year (see statistics_temporal.py).
    # Experimental starting points, to be calibrated by production replay.
    "annual_subdivision": "month",
    "temporal_min_active_subdivisions": 3,
    "temporal_min_comparable_subdivisions": 3,
    "temporal_active_min_minutes": 60,
    "sustained_interest_min_fraction": 0.50,
    "transition_min_share_delta": 0.15,
    "transition_min_relative_change": 1.50,
    "temporal_binge_month_share": 0.60,
    "temporal_pattern_bonus": 0.25,
    # A word or phrase from video titles becomes a subject only when it names
    # at least this many videos from at least this many channels, and no more
    # than this share of the whole library (generic words are everywhere).
    "title_term_min_videos": 8,
    "title_term_min_channels": 3,
    "title_term_max_share": 0.02,
    # ...and cluster in time: some period holds at least this many of its
    # videos at several times its usual rate. A word spread evenly through
    # the library is a habit of speech, not an interest.
    "title_term_min_period_videos": 5,
    "title_term_channel_min_share": 0.10,
    # Subjects whose viewing sits in the same channels in the same proportions
    # (at least this much of it) are one interest in that period; a group
    # holds at most this many subjects.
    "title_term_group_similarity": 0.5,
    "title_term_group_max_members": 8,
    "title_term_multi_creator_bonus": 1.25,
    "title_term_burst_ratio": 3.0,
    # A subject whose activity gathers in the same 3-month window in at least
    # this many comparable years (and most active years) is seasonal. Nothing
    # here names a holiday or a person's habit; it only reads the recurrence.
    "seasonal_min_years": 3,
    "seasonal_window_share": 0.60,
    "seasonal_min_agreement": 0.60,
    # Grouped interests return only after a gap this long, in periods the
    # scope was actually recorded; the interest must have been meaningful
    # before (its best earlier period at least this share of the current one).
    "returning_grouped_dimensions": (
        "genre",
        "provider_keyword",
        "game_theme",
        "franchise",
    ),
    "returning_grouped_min_gap_periods": 2,
    "returning_prior_fraction": 0.25,
    "temporal_concentrated_penalty": 0.85,
    # A period of one medium recorded with only a few titles, beside periods
    # recorded far more fully, says little about habits: it stays eligible as
    # a plain highlight but makes no dominance or preference-shift claim.
    "sparse_max_titles": 3,
    "sparse_fuller_period_ratio": 2.0,
    "sparse_claim_penalty": 0.6,
    "weights": {
        "concentration": 0.20,
        "temporal_concentration": 0.20,
        "media_type_deviation": 0.20,
        "share_deviation": 0.30,
        "breadth": 0.45,
        "cross_media_breadth": 0.30,
        "specificity": 0.35,
    },
    "dimension_weights": dict(DIMENSION_WEIGHTS),
    "grouped_dimensions": GROUPED_DIMENSIONS,
    "preference_dimensions": PREFERENCE_DIMENSIONS,
    "creator_dimensions": CREATOR_DIMENSIONS,
    "broad_dimensions": BROAD_DIMENSIONS,
    "returning_dimensions": RETURNING_DIMENSIONS,
    "cross_media_combined_dimensions": (
        "provider_keyword",
        "game_theme",
        "franchise",
        "genre",
        "tag",
        "artist",
        "album",
        "author",
        "channel",
    ),
    "informative_dimensions": INFORMATIVE_DIMENSIONS,
    "independent_contribution_dimensions": INDEPENDENT_CONTRIBUTION_DIMENSIONS,
    "activity_count_dimensions": ACTIVITY_COUNT_DIMENSIONS,
    "discovery_classes": dict(DISCOVERY_CLASSES),
    # Combined creator dimensions let absolute consumption contribute a
    # smaller share; pure preference dimensions never fall back to taking the
    # maximum of both paths. Cross-media themes combine their conditional
    # preference with their own consumption surge so a genuine multi-medium
    # pattern is not hidden by title surges.
    "combined_absolute_weight": 0.25,
    "cross_media_absolute_weight": 1.0,
    # A candidate must clear this final score to be publishable.
    "min_score": 1.0,
    # Materiality floors, in each candidate's own primary unit.
    "min_timed_minutes": 30,
    "min_grouped_equiv_hours": 1.0,
    "min_count": {"pages": 40, "chapters": 3, "issues": 2, "plays": 2, "units": 2},
    # Count amounts are converted to hour-equivalents only for scoring, so a
    # page count never competes raw against hours.
    "count_units_per_equiv_hour": {
        "pages": 40,
        "chapters": 2,
        "issues": 2,
        "plays": 1,
        "titles": 5,
        "units": 10,
    },
    # Conditional preference calibration.
    "prevalence_penalty": 0.45,
    "specificity_catalog_weight": 0.65,
    "specificity_lexical_weight": 0.35,
    "specificity_multiplier_min": 0.75,
    "specificity_multiplier_span": 0.50,
    "multiple_min_baseline_hours": 1.0,
    # Breadth and contributor significance.
    "breadth_saturation_contributors": 8,
    "breadth_independence_half": 0.5,
    "breadth_specificity_floor": 0.55,
    "meaningful_contributor_share": 0.1,
    # The share floor adapts to the number of distinct positive contributors
    # (min(share, 1/count)) so a broadly distributed observation is not
    # rejected merely because no single contributor clears a fixed share.
    "adaptive_contributor_share": True,
    "meaningful_contributor_min_minutes": 20,
    # Per-media floors in the contributor's own minutes: a two-minute track
    # or a one-minute short video can be meaningful activity, unlike the
    # long-form default. Each contributor is judged against its own kind.
    "meaningful_contributor_minutes_by_type": {
        "music": 2.0,
        "video": 1.0,
        "default": 20.0,
    },
    "meaningful_contributor_min_fraction": 0.25,
    "meaningful_contributors": 2,
    # Activity explained beyond the largest contributor is extra evidence a
    # grouped observation conveys; the multiplier is linear in that share.
    "independent_contribution_weight": 0.65,
    "single_title_dominance": 0.88,
    "studio_max_dominant_share": 0.75,
    # A media-type surge compared with itself always has concentration 1.0;
    # neutralize that self-reference and keep only the baseline deviation.
    "neutralize_media_type_concentration": True,
    # Bounded media-relative significance for music and short-form video:
    # consumption is judged against the user's typical activity in the same
    # medium, so a heavy month of listening counts even at small durations.
    "media_relative_bonus_max": 0.50,
    "media_relative_kinds": ("music", "video"),
    # Near-zero baseline guard, in elapsed-adjusted equivalent hours: a
    # partial period shrinks the typical amount proportionally, so the
    # guard stays small; a zero median (no typical activity) earns nothing.
    "media_relative_min_hours": 0.25,
    # Bounded distinct-content count surprise for creator dimensions.
    "activity_count_smoothing": 5.0,
    "activity_count_surprise_cap": 3.0,
    "activity_count_bonus_max": 0.25,
    # Selection penalties (multiplicative) for repeating an earlier choice.
    "penalty_representative_repeat": 0.18,
    "penalty_subject_repeat": 0.35,
    "penalty_overlap_high": 0.40,
    "penalty_overlap_mid": 0.70,
    "overlap_high": 0.75,
    "overlap_mid": 0.50,
    "overlap_distinct_min_independent": 0.1,
    "overlap_distinct_max_dominant": 0.85,
    "penalty_overlap_distinct_high": 0.80,
    "penalty_overlap_distinct_mid": 0.94,
    "overlap_disguised_high": 0.85,
    "overlap_disguised_max_independent": 0.15,
    "penalty_overlap_disguised": 0.55,
    "penalty_dimension_repeat_broad": 0.55,
    "penalty_dimension_repeat_grouped": 0.72,
    "informative_dimension_repeat_penalty": 0.95,
    "dimension_allowance_broad": 0.08,
    "dimension_allowance_grouped": 0.15,
    # Soft cap on individual-title observations as a class: beyond this
    # fraction of active periods, further titles are progressively
    # discounted rather than barred, so a binge-heavy library still stories.
    "individual_title_allowance_fraction": 0.40,
    "individual_title_repeat_penalty": 0.90,
    "consecutive_dimension_penalty": 0.75,
    "consecutive_subject_penalty": 0.55,
    # Deterministic reassignment after the strongest-claim-first pass.
    "selection_refinement_passes": 2,
    "selection_refinement_candidates": 12,
    # Bounded published evidence.
    "published_contributors": 5,
    "diagnostic_candidates_per_period": 50,
    "selection_candidates_per_period": 64,
    "selection_top_overall": 20,
    "selection_leaders_per_dimension": 2,
    "selection_leaders_per_family": 2,
    # Template-choice evidence thresholds.
    "takeover_share": 0.5,
    "record_share": 0.4,
    "binge_min_episodes": 4,
    "share_shift_deviation": 0.35,
    "preference_shift_deviation": 0.3,
    "surge_multiple": 1.5,
    "min_metadata_coverage": 0.2,
}


def _merge_config(overrides, base=None):
    """Return ``base`` config over the current defaults, plus ``overrides``.

    A snapshot exported by an older build carries a complete config from
    that build; starting from today's defaults underneath it keeps new
    calibration keys available when such a snapshot is replayed, instead
    of failing on the first missing key.
    """
    if overrides:
        unknown = set(overrides) - set(TREND_CONFIG)
        if unknown:
            msg = f"Unknown trend config keys: {', '.join(sorted(unknown))}"
            raise ValueError(msg)
        for key, value in overrides.items():
            if isinstance(value, dict) and key in {"weights", "dimension_weights"}:
                unknown_nested = set(value) - set(TREND_CONFIG.get(key) or {})
                if unknown_nested:
                    msg = (
                        f"Unknown trend config keys for {key}: "
                        f"{', '.join(sorted(unknown_nested))}"
                    )
                    raise ValueError(msg)
    config = copy.deepcopy(TREND_CONFIG)
    for source in (base, overrides):
        if not isinstance(source, dict):
            continue
        for key, value in source.items():
            if isinstance(value, dict) and isinstance(config.get(key), dict):
                config[key] = {**config[key], **copy.deepcopy(value)}
            else:
                config[key] = copy.deepcopy(value)
    return config


# The stacked chart's bucket thresholds (statistics-charts.js chooseBucket).
_CHART_MAX_DAY_LABELS = 45
_CHART_MAX_DAY_SPAN = 31
_CHART_MAX_BARS = 36

# Dimensions whose labels are folded into shared concepts (media_concepts).
CONCEPT_DIMENSIONS = {"genre", "provider_keyword", "title_term"}
READING_KINDS = {"book", "comic", "manga"}
COUNT_UNIT_BY_KIND = {
    "book": "pages",
    "comic": "issues",
    "manga": "chapters",
    "boardgame": "plays",
}
# Dimensions whose subject is a short editorial noun vs. arbitrary provider
# wording. Keywords/themes get neutral templates when the label is unwieldy.
_NEUTRAL_LABEL_RE = re.compile(r"[^A-Za-z0-9 _'\-]")
_MAX_EDITORIAL_LABEL = 32
PREFERENCE_SHIFT_THEME_SHARE = 0.35
SMALL_SHARE = 0.005
TITLE_CARD_SHARE_HIGHLIGHT = 0.25


def _clamp01(value):
    return max(0.0, min(1.0, float(value or 0.0)))


def _median(values):
    ordered = sorted(values)
    if not ordered:
        return None
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return (float(ordered[mid - 1]) + float(ordered[mid])) / 2.0


def _as_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


# --- Periods (the stacked chart's buckets) ---------------------------------


def _bucket_bounds(day, granularity):
    if granularity == "day":
        return day, day
    if granularity == "week":
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=6)
    if granularity == "month":
        last = _calendar.monthrange(day.year, day.month)[1]
        return date(day.year, day.month, 1), date(day.year, day.month, last)
    return date(day.year, 1, 1), date(day.year, 12, 31)


def _bucket_key(day, granularity):
    start, _end = _bucket_bounds(day, granularity)
    if granularity == "month":
        return f"{day.year:04d}-{day.month:02d}"
    if granularity == "year":
        return f"{day.year:04d}"
    return start.isoformat()


def _choose_granularity(dates, range_start, range_end):
    """Mirror ``chooseBucket`` in statistics-charts.js.

    The chart favours day bars while there are at most 45 daily labels, then
    keeps bars at about 36 or fewer by stepping day -> week -> month -> year.
    """
    if not dates:
        return "month"
    if len(dates) <= _CHART_MAX_DAY_LABELS:
        return "day"
    span_days = (range_end - range_start).days + 1
    if span_days <= _CHART_MAX_DAY_SPAN:
        return "day"
    if math.ceil(span_days / 7) <= _CHART_MAX_BARS:
        return "week"
    span_months = (
        (range_end.year - range_start.year) * 12
        + (range_end.month - range_start.month)
        + 1
    )
    if span_months <= _CHART_MAX_BARS:
        return "month"
    return "year"


def build_periods(day_list, start_date=None, end_date=None):
    """Return the chart's time buckets for a range, in chronological order.

    A finite range contributes every bucket it touches (including inactive
    ones, so empty periods keep their place). All Time has no finite bounds:
    the day list is the sparse set of active days, exactly the labels the
    chart aggregates, so its buckets follow those days.
    """
    dates = sorted(
        {day for day in (_as_date(value) for value in day_list or []) if day}
    )
    if not dates:
        return []
    range_start = _as_date(start_date) or dates[0]
    range_end = _as_date(end_date) or dates[-1]
    if range_start > range_end:
        range_start, range_end = range_end, range_start
    granularity = _choose_granularity(dates, range_start, range_end)

    periods = []
    seen = set()

    def add(day):
        key = _bucket_key(day, granularity)
        if key in seen:
            return
        seen.add(key)
        bound_start, bound_end = _bucket_bounds(day, granularity)
        start = max(bound_start, range_start)
        end = min(bound_end, range_end)
        periods.append(
            {
                "id": key,
                "granularity": granularity,
                "start": start,
                "end": end,
                "elapsed_days": max(1, (end - start).days + 1),
            }
        )

    if _as_date(start_date) and _as_date(end_date):
        cursor = range_start
        while cursor <= range_end:
            add(cursor)
            _bound_start, bound_end = _bucket_bounds(cursor, granularity)
            cursor = bound_end + timedelta(days=1)
    else:
        for day in dates:
            add(day)
    periods.sort(key=lambda period: period["start"])
    for index, period in enumerate(periods):
        period["index"] = index
    return periods


def period_label(period, periods):
    """Localized chart-style label for one period."""
    start = period["start"]
    granularity = period["granularity"]
    today = timezone.localdate()
    if granularity == "year":
        return str(start.year)
    if granularity == "month":
        same_year = {item["start"].year for item in periods}
        if len(same_year) == 1 and start.year == today.year:
            return dateformat.format(start, "F")
        return dateformat.format(start, "M Y")
    years = {item["start"].year for item in periods}
    if len(years) == 1 and start.year == today.year:
        return dateformat.format(start, "M j")
    return dateformat.format(start, "M j, Y")


# --- Collection during the aggregator's day walk ---------------------------


class TrendCollector:
    """Per-period title activity, filled by the aggregator's day walk.

    The aggregator already merges every day payload into range totals; the
    collector keeps the same per-title rows bucketed by chart period so the
    discovery engine needs no second walk and no per-period queries.
    """

    def __init__(self, periods):
        """Bucket activity into ``periods`` (see TrendCollector)."""
        self.periods = periods
        self._index_by_day = {}
        for period in periods:
            cursor = period["start"]
            # A bucket may extend past the range on the chart (weeks), but
            # collector days only ever fall inside the clipped bounds.
            _bound_start, bound_end = _bucket_bounds(cursor, period["granularity"])
            cursor = period["start"]
            while cursor <= period["end"]:
                self._index_by_day[cursor] = period["index"]
                cursor += timedelta(days=1)
            del bound_end
        self.buckets = [
            {
                "titles": {},
                "minutes_by_type": Counter(),
                "plays_by_type": Counter(),
                "units_by_type": Counter(),
                # Years keep a bounded monthly breakdown (see _note_month) so
                # the discovery engine can tell a build-up from a binge
                # without a second walk of the days.
                **({"months": {}} if period["granularity"] == "year" else {}),
            }
            for period in periods
        ]

    def _bucket_for(self, day):
        index = self._index_by_day.get(day)
        return self.buckets[index] if index is not None else None

    @staticmethod
    def _note_month(month, activity, minutes, plays, episodes):
        """Add one day's title activity to its month of a yearly bucket.

        Per title and month this keeps three numbers in a list, keyed by the
        title key the bucket already holds, so a year costs at most twelve
        small rows per title instead of its daily payloads.
        """
        if month is None:
            return
        row = month["titles"].setdefault(activity["key"], [0.0, 0.0, 0.0])
        row[0] += minutes
        row[1] += plays
        row[2] += episodes

    def add_day(self, day, day_stats):
        """Add one day payload's title activity to its period bucket."""
        day = _as_date(day)
        bucket = self._bucket_for(day) if day else None
        if bucket is None or not isinstance(day_stats, dict):
            return
        month = None
        if "months" in bucket:
            month = bucket["months"].setdefault(
                day.month, {"minutes_by_type": Counter(), "titles": {}}
            )
        totals = day_stats.get("totals") or {}
        for kind, minutes in (totals.get("minutes_by_type") or {}).items():
            if minutes:
                bucket["minutes_by_type"][kind] += float(minutes)
                if month is not None:
                    month["minutes_by_type"][kind] += float(minutes)
        for kind, plays in (totals.get("plays_by_type") or {}).items():
            if plays:
                bucket["plays_by_type"][kind] += float(plays)
        for kind, units in (day_stats.get("daily_reading_units") or {}).items():
            if units:
                bucket["units_by_type"][kind] += float(units)

        for kind, entries in (day_stats.get("top_played") or {}).items():
            # Music and podcast titles come from their rollups below: the day
            # payloads keep those per track/show, and music's top_played rows
            # are keyed by the track's item, which would double-count.
            if kind in {
                "music",
                "podcast",
                MediaTypes.SEASON.value,
                MediaTypes.EPISODE.value,
            }:
                continue
            for item_id, entry in entries.items():
                key = f"{kind}:{item_id}"
                activity = bucket["titles"].setdefault(
                    key,
                    {
                        "key": key,
                        "kind": kind,
                        "item_id": _safe_int(item_id),
                        "media_id": entry.get("media_id"),
                        "title": "",
                        "minutes": 0.0,
                        "plays": 0.0,
                        "episode_count": 0.0,
                        "duration_minutes": 0.0,
                        "channel": entry.get("channel") or "",
                    },
                )
                activity["minutes"] += float(entry.get("minutes") or 0)
                activity["plays"] += float(entry.get("plays") or 0)
                activity["episode_count"] += float(entry.get("episode_count") or 0)
                activity["duration_minutes"] += float(
                    entry.get("duration_minutes") or 0
                )
                if entry.get("channel"):
                    activity["channel"] = entry["channel"]
                if entry.get("media_id"):
                    activity["media_id"] = entry["media_id"]
                self._note_month(
                    month,
                    activity,
                    float(entry.get("minutes") or 0),
                    float(entry.get("plays") or 0),
                    float(entry.get("episode_count") or 0),
                )

        for track_key, payload in (
            (day_stats.get("music") or {}).get("tracks") or {}
        ).items():
            if not (payload.get("plays") or payload.get("minutes")):
                continue
            track_id = payload.get("id") or track_key
            key = f"music:track:{track_id}"
            activity = bucket["titles"].setdefault(
                key,
                {
                    "key": key,
                    "kind": "music",
                    "item_id": None,
                    "media_id": None,
                    "title": payload.get("title") or "",
                    "minutes": 0.0,
                    "plays": 0.0,
                    "episode_count": 0.0,
                    "duration_minutes": 0.0,
                    "channel": "",
                    "image": payload.get("album_image") or "",
                    "track": dict(payload),
                },
            )
            activity["minutes"] += float(payload.get("minutes") or 0)
            activity["plays"] += float(payload.get("plays") or 0)
            activity["track"] = dict(payload)
            self._note_month(
                month,
                activity,
                float(payload.get("minutes") or 0),
                float(payload.get("plays") or 0),
                0.0,
            )

        for show_key, payload in (
            (day_stats.get("podcast") or {}).get("shows") or {}
        ).items():
            if not (payload.get("plays") or payload.get("minutes")):
                continue
            show_id = payload.get("show_id") or payload.get("slug") or show_key
            key = f"podcast:show:{show_id}"
            activity = bucket["titles"].setdefault(
                key,
                {
                    "key": key,
                    "kind": "podcast",
                    "item_id": None,
                    "media_id": None,
                    "title": payload.get("show") or payload.get("title") or "",
                    "minutes": 0.0,
                    "plays": 0.0,
                    "episode_count": 0.0,
                    "duration_minutes": 0.0,
                    "channel": "",
                    "image": payload.get("image") or "",
                    "show": dict(payload),
                },
            )
            activity["minutes"] += float(payload.get("minutes") or 0)
            activity["plays"] += float(payload.get("plays") or 0)
            activity["show"] = dict(payload)
            self._note_month(
                month,
                activity,
                float(payload.get("minutes") or 0),
                float(payload.get("plays") or 0),
                0.0,
            )


def _safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# --- Metadata enrichment (batched, after the walk) -------------------------


def _name_list(value):
    """Coerce a provider name list (strings or {name} dicts) to labels."""
    names = []
    if isinstance(value, str):
        return [value] if value.strip() else []
    for entry in value or []:
        if isinstance(entry, dict):
            name = entry.get("name") or entry.get("title") or ""
        else:
            name = str(entry or "")
        if name.strip():
            names.append(name.strip())
    return names


def _language_name(code):
    """Return a language's name for a code like "en-us", or the text as given."""
    text = (code or "").strip()
    if not text:
        return ""
    try:
        return get_language_info(text.split("-")[0].split("_")[0].lower())["name"]
    except KeyError:
        return text


def _read_podcast_shows(show_ids):
    """Return ``{show id: {"genres": [...], "language": name}}`` for tracked shows."""
    shows = {}
    for batch in _batches(show_ids):
        for show_id, genres, language in PodcastShow.objects.filter(
            pk__in=batch
        ).values_list("pk", "genres", "language"):
            shows[show_id] = {
                "genres": _name_list(genres),
                "language": _language_name(language),
            }
    return shows


def _read_album_soundtracks(album_ids):
    """Return the ids of albums MusicBrainz types as a soundtrack."""
    soundtracks = set()
    for batch in _batches(list(album_ids)):
        soundtracks.update(
            Album.objects.filter(
                pk__in=batch, release_type__icontains="soundtrack"
            ).values_list("pk", flat=True)
        )
    return soundtracks


def _independent_channels(contributions, config):
    """Count channels that each carry a real share of a subject's minutes."""
    by_channel = defaultdict(float)
    for channel, minutes in contributions:
        if channel:
            by_channel[channel.casefold()] += minutes
    total = sum(by_channel.values())
    floor = float(config["title_term_channel_min_share"])
    return sum(1 for minutes in by_channel.values() if total and minutes / total >= floor)


def _read_video_topics(item_ids):
    """Return ``{item id: [topic labels]}`` from YouTube API data still in date."""
    return youtube_api.fresh_topics(list(item_ids))


def _read_video_playback(user_id, item_ids):
    """Count how each video's plays were timed: observed, reported or estimated.

    ``observed`` is a measured watch time, ``reported`` a player position,
    ``estimated`` a guess from the video's length. This describes the stored
    history as it is; nothing here excludes or rewrites a play. The counts are
    over all of the viewer's plays of the video, not one period.
    """
    counts = defaultdict(lambda: {"observed": 0, "reported": 0, "estimated": 0})
    for batch in _batches(item_ids):
        plays = VideoPlay.objects.filter(
            video__user_id=user_id, video__item_id__in=batch
        ).values_list(
            "video__item_id", "progress", "observed_seconds", "estimated_seconds", "duration_evidence"
        )
        for item_id, position, observed, seconds, evidence in plays.iterator():
            if observed is not None:
                kind = "observed"
            elif is_reported_video_position(position, seconds, evidence) or (
                position and (not evidence or "position" in evidence)
            ):
                kind = "reported"
            else:
                kind = "estimated"
            counts[item_id][kind] += 1
    return dict(counts)


def playback_confirmed_share(contributors, enriched):
    """Return the share of video minutes backed by a measured or reported time.

    ``contributors`` is a list of ``(row key, minutes)``. Videos with no play
    data are left out. None means no contributor was a video with plays.
    """
    confirmed = 0.0
    total = 0.0
    for key, minutes in contributors:
        playback = (enriched.get(key) or {}).get("playback")
        plays = sum((playback or {}).values())
        if not plays or minutes <= 0:
            continue
        total += minutes
        confirmed += minutes * (playback["observed"] + playback["reported"]) / plays
    return round(confirmed / total, 4) if total > 0 else None


def _franchise_names(item):
    """Franchise and series names for an item, one per distinct name."""
    names = []
    seen = set()
    for value in (
        item.get("provider_franchise_ids"),
        item.get("provider_franchise_name"),
        item.get("provider_collection_ids"),
        item.get("provider_collection_name"),
    ):
        for name in _name_list(value):
            key = re.sub(r"\s+", " ", name.casefold())
            if key not in seen:
                seen.add(key)
                names.append(name)
    return names


def _subject_key(label):
    return re.sub(r"\s+", " ", str(label).strip().casefold())


def _memberships():
    """Dimension -> function(enriched activity) -> [subject labels]."""
    return {
        "genre": lambda act: act["genres"],
        "provider_keyword": lambda act: act["keywords"],
        "game_theme": lambda act: act["themes"] if act["kind"] == "game" else [],
        "franchise": lambda act: act["franchises"],
        "title_term": lambda act: act["titleTerms"],
        "tag": lambda act: act["tags"],
        "decade": lambda act: act["decades"],
        "studio": lambda act: act["studios"],
        "author": lambda act: act["authors"] if act["kind"] in READING_KINDS else [],
        "artist": lambda act: act["artists"],
        "album": lambda act: act["albums"],
        "channel": lambda act: [act["channel"]] if act.get("channel") else [],
        "platform": lambda act: act["platforms"] if act["kind"] == "game" else [],
        "country": lambda act: act["countries"],
        "language": lambda act: act["languages"],
    }


def _derive_title_terms(enriched, period_buckets):
    """Give each video row the subjects its title shares with the library."""
    assign_title_terms(
        enriched,
        min_videos=int(TREND_CONFIG["title_term_min_videos"]),
        min_channels=int(TREND_CONFIG["title_term_min_channels"]),
        max_share=float(TREND_CONFIG["title_term_max_share"]),
        periods=[
            {act["key"] for act in bucket["titles"].values() if act["kind"] == "video"}
            for bucket in period_buckets
        ],
        min_period_videos=int(TREND_CONFIG["title_term_min_period_videos"]),
        burst_ratio=float(TREND_CONFIG["title_term_burst_ratio"]),
    )


def _enrich_activities(user, period_buckets):
    """Resolve titles and dimension memberships for every collected title."""
    identities = {}
    for bucket in period_buckets:
        for activity in bucket["titles"].values():
            identities.setdefault(activity["key"], activity)
    item_ids = {
        activity["item_id"]
        for activity in identities.values()
        if activity.get("item_id") and activity["kind"] not in {"music", "podcast"}
    }
    items, tags = (
        _read_metadata(user, item_ids)
        if item_ids and user is not None
        else ({}, defaultdict(list))
    )
    studios = _read_studios(list(item_ids)) if item_ids and user is not None else {}
    video_ids = [
        activity["item_id"]
        for activity in identities.values()
        if activity.get("item_id") and activity["kind"] == "video"
    ]
    video_games = (
        youtube_game_inference.associated_game_franchises(user.pk, video_ids)
        if video_ids and user is not None
        else {}
    )
    video_topics = (
        _read_video_topics(video_ids) if video_ids and user is not None else {}
    )
    video_playback = (
        _read_video_playback(user.pk, video_ids)
        if video_ids and user is not None
        else {}
    )
    reading_ids = list(
        {
            activity["item_id"]
            for activity in identities.values()
            if activity.get("item_id") and activity["kind"] in READING_KINDS
        }
    )
    authors = {}
    author_people = {}
    if reading_ids and user is not None:
        authors, author_people = _read_authors(reading_ids)
    music_activities = [act for act in identities.values() if act["kind"] == "music"]
    track_hints = [act.get("track") or {} for act in music_activities]
    album_years = (
        _read_album_years(track_hints) if music_activities and user is not None else {}
    )
    artist_countries = (
        _read_artist_countries(track_hints)
        if music_activities and user is not None
        else {}
    )
    soundtrack_albums = (
        _read_album_soundtracks(
            {hint["album_id"] for hint in track_hints if hint.get("album_id")}
        )
        if music_activities and user is not None
        else set()
    )
    podcast_show_ids = {
        (act.get("show") or {}).get("show_id")
        for act in identities.values()
        if act["kind"] == "podcast"
    } - {None}
    podcast_shows = (
        _read_podcast_shows(podcast_show_ids)
        if podcast_show_ids and user is not None
        else {}
    )

    enriched = {}
    for key, activity in identities.items():
        kind = activity["kind"]
        row = {
            "key": key,
            "kind": kind,
            "item_id": activity.get("item_id"),
            "title": activity.get("title") or "",
            "image": activity.get("image") or "",
            "href": "",
            "artItemId": activity.get("item_id"),
            "genres": [],
            "keywords": [],
            "franchises": [],
            "titleTerms": [],
            "playback": video_playback.get(activity.get("item_id")),
            "themes": [],
            "tags": [],
            "studios": [],
            "authors": [],
            "decades": [],
            "countries": [],
            "languages": [],
            "platforms": [],
            "artists": [],
            "albums": [],
            "channel": activity.get("channel") or "",
            "canonicalSubjects": {},
        }
        if kind == "music":
            track = activity.get("track") or {}
            row["title"] = track.get("title") or row["title"]
            row["image"] = track.get("album_image") or row["image"]
            row["href"] = _music_track_href(track)
            row["artItemId"] = None
            row["genres"] = _name_list(track.get("genres"))
            if track.get("album_id") in soundtrack_albums and not any(
                name.casefold() == "soundtrack" for name in row["genres"]
            ):
                # MusicBrainz's own release type; no film or game is implied.
                row["genres"].append("Soundtrack")
            row["artists"] = [track["artist"]] if track.get("artist") else []
            row["albums"] = [track["album"]] if track.get("album") else []
            if row["artists"] and track.get("album_artist_id"):
                normalized = _subject_key(row["artists"][0])
                row["canonicalSubjects"].setdefault("artist", {})[normalized] = (
                    f"artist:{track['album_artist_id']}"
                )
            if row["albums"] and track.get("album_id"):
                normalized = _subject_key(row["albums"][0])
                row["canonicalSubjects"].setdefault("album", {})[normalized] = (
                    f"album:{track['album_id']}"
                )
            if track.get("album_id") in album_years:
                row["decades"] = [_decade(album_years[track["album_id"]])]
            if track.get("album_artist_id") in artist_countries:
                row["countries"] = [artist_countries[track["album_artist_id"]]]
        elif kind == "podcast":
            show = activity.get("show") or {}
            row["title"] = show.get("show") or show.get("title") or row["title"]
            row["image"] = show.get("image") or row["image"]
            row["href"] = _podcast_href(show)
            row["artItemId"] = None
            stored = podcast_shows.get(show.get("show_id")) or {}
            row["genres"] = stored.get("genres", [])
            row["languages"] = [stored["language"]] if stored.get("language") else []
        else:
            item = items.get(activity.get("item_id")) or {}
            if item:
                row["title"] = item.get("title") or row["title"]
                image = item.get("image") or ""
                row["image"] = (
                    app_tags.image_url(image)
                    if image and not str(image).startswith("data:")
                    else ""
                )
                # Detail URLs are reversed lazily for published rows only;
                # reversing one per collected title dominated large ranges.
                row["_url_item"] = {**item, "media_type": kind}
                row["genres"] = _name_list(_coerce_genre_list(item.get("genres")))
                row["countries"] = (
                    [_country_label(item["country"])] if item.get("country") else []
                )
                row["languages"] = _name_list(_coerce_genre_list(item.get("languages")))
                release = item.get("release_datetime")
                row["decades"] = [_decade(release.year)] if release else []
                row["tags"] = [str(name) for name in tags.get(item["id"], []) if name]
                row["studios"] = studios.get(item["id"], [])
                row["authors"] = (
                    authors.get(item["id"], []) if kind in READING_KINDS else []
                )
                row["keywords"] = _name_list(item.get("provider_keywords"))
                # A video's own YouTube topics read like its keywords. They
                # are added only for a video, deduplicated by case.
                known = {name.casefold() for name in row["keywords"]}
                row["keywords"] += [
                    label
                    for label in video_topics.get(item["id"], [])
                    if label.casefold() not in known
                ]
                row["franchises"] = _franchise_names(item) or video_games.get(
                    item["id"], []
                )
                row["themes"] = _name_list(item.get("themes"))
                row["platforms"] = _name_list(item.get("platforms"))
                if kind == "game" and len(row["platforms"]) != 1:
                    # Only an unambiguous platform names the subject, matching
                    # the platform breakdown's metadata rule.
                    row["platforms"] = []
                if row["authors"]:
                    canonical = {}
                    for name in row["authors"]:
                        normalized = _subject_key(name)
                        person = author_people.get(normalized)
                        if person and person.get("source") and person.get("personId"):
                            canonical[normalized] = (
                                f"person:{person['source']}:{person['personId']}"
                            )
                        else:
                            canonical[normalized] = normalized
                    row["canonicalSubjects"]["author"] = canonical
        enriched[key] = row
    _derive_title_terms(enriched, period_buckets)
    return enriched


def _activity_amount(activity, enriched_row):
    """Primary amount/count for one title in one period."""
    kind = activity["kind"]
    minutes = float(activity.get("minutes") or 0)
    if kind in READING_KINDS:
        count = round(minutes)
        return {
            "mode": "count",
            "unit": COUNT_UNIT_BY_KIND[kind],
            "amount": float(count),
            "minutes": float(activity.get("duration_minutes") or 0),
            "count": float(count),
        }
    if kind == "boardgame":
        count = float(activity.get("plays") or 0)
        return {
            "mode": "count",
            "unit": "plays",
            "amount": count,
            "minutes": float(activity.get("duration_minutes") or 0),
            "count": count,
        }
    if kind in {"tv", "anime"}:
        count = float(activity.get("episode_count") or activity.get("plays") or 0)
        unit = "episodes"
    else:
        count = float(activity.get("plays") or 0)
        unit = "plays"
    return {
        "mode": "timed",
        "unit": unit,
        "amount": minutes,
        "minutes": minutes,
        "count": count,
    }


# --- Candidate generation ---------------------------------------------------


def _subject_mode(kinds):
    if kinds and kinds <= READING_KINDS:
        return "count"
    if kinds == {"boardgame"}:
        return "count"
    return "timed"


def _canonical_subject_key(row, dimension, normalized):
    """Return the canonical identity available for a grouped subject."""
    canonical = ((row.get("canonicalSubjects") or {}).get(dimension) or {}).get(
        normalized
    )
    return canonical or normalized


def _generate_subjects(periods, period_buckets, enriched):
    """Aggregate every dimension per period, keeping contributor detail."""
    memberships = _memberships()
    # subject_id -> per-period aggregates (list aligned with periods)
    subjects = {}
    # Provider wordings behind each concept subject, kept as evidence.
    concept_aliases = defaultdict(set)

    def record(
        subject_id, dimension, scope_kind, label, period_index, contributor, amounts
    ):
        series = subjects.setdefault(
            subject_id,
            {
                "dimension": dimension,
                "scope_kind": scope_kind,
                "label": label,
                "periods": [None] * len(periods),
                "kinds": set(),
            },
        )
        agg = series["periods"][period_index]
        if agg is None:
            agg = {
                "minutes": 0.0,
                "count": 0.0,
                "units": 0.0,
                "contributors": {},
                "kinds": set(),
            }
            series["periods"][period_index] = agg
        agg["minutes"] += amounts["minutes"]
        agg["count"] += amounts["count"]
        agg["units"] += amounts["amount"] if amounts["mode"] == "count" else 0.0
        agg["kinds"].add(contributor["kind"])
        series["kinds"].add(contributor["kind"])
        contrib = agg["contributors"].setdefault(
            contributor["key"],
            {
                "key": contributor["key"],
                "kind": contributor["kind"],
                "title": contributor["title"],
                "minutes": 0.0,
                "count": 0.0,
                "units": 0.0,
            },
        )
        contrib["minutes"] += amounts["minutes"]
        contrib["count"] += amounts["count"]
        contrib["units"] += amounts["amount"] if amounts["mode"] == "count" else 0.0

    for period_index, bucket in enumerate(period_buckets):
        activities = []
        for activity in bucket["titles"].values():
            row = enriched.get(activity["key"]) or {}
            amounts = _activity_amount(activity, row)
            contributor = {
                "key": activity["key"],
                "kind": activity["kind"],
                "title": row.get("title") or activity.get("title") or activity["key"],
            }
            activities.append((activity, row, amounts, contributor))
            # The title itself is a subject keyed by its canonical item
            # identity, so two works sharing a name never merge.
            record(
                ("title", activity["kind"], activity["key"]),
                "title",
                activity["kind"],
                contributor["title"],
                period_index,
                contributor,
                amounts,
            )
            for dimension, extract in memberships.items():
                seen_labels = {}
                seen_aliases = defaultdict(set)
                for label in extract(row):
                    normalized = _subject_key(label)
                    if not normalized:
                        continue
                    canonical_key = _canonical_subject_key(row, dimension, normalized)
                    shown = str(label).strip()
                    concept = (
                        media_concepts.resolve(label)
                        if dimension in CONCEPT_DIMENSIONS
                        else None
                    )
                    if concept:
                        # Several labels of one concept on one piece of media
                        # collapse here, so its activity counts once.
                        canonical_key = f"concept:{concept[0]}"
                        shown = concept[1]
                        seen_aliases[canonical_key].add(str(label).strip())
                    seen_labels.setdefault(canonical_key, (normalized, shown))
                for canonical_key, (_normalized, label) in seen_labels.items():
                    for scope in (activity["kind"], None):
                        if canonical_key in seen_aliases:
                            concept_aliases[(dimension, scope, canonical_key)].update(
                                seen_aliases[canonical_key]
                            )
                    record(
                        (dimension, activity["kind"], canonical_key),
                        dimension,
                        activity["kind"],
                        label,
                        period_index,
                        contributor,
                        amounts,
                    )
                    record(
                        (dimension, None, canonical_key),
                        dimension,
                        None,
                        label,
                        period_index,
                        contributor,
                        amounts,
                    )
        # Media-type and whole-period subjects.
        by_kind = defaultdict(lambda: {"minutes": 0.0, "count": 0.0, "units": 0.0})
        for _activity, _row, amounts, contributor in activities:
            kind_agg = by_kind[contributor["kind"]]
            kind_agg["minutes"] += amounts["minutes"]
            kind_agg["count"] += amounts["count"]
            kind_agg["units"] += (
                amounts["amount"] if amounts["mode"] == "count" else 0.0
            )
        for kind, kind_agg in by_kind.items():
            label = app_tags.media_type_readable(kind)
            record(
                ("media_type", kind, kind),
                "media_type",
                kind,
                label,
                period_index,
                {"key": f"media_type:{kind}", "kind": kind, "title": label},
                {
                    "mode": "count"
                    if kind in READING_KINDS or kind == "boardgame"
                    else "timed",
                    "minutes": kind_agg["minutes"],
                    "count": kind_agg["count"],
                    "amount": kind_agg["units"]
                    if kind in READING_KINDS or kind == "boardgame"
                    else kind_agg["minutes"],
                },
            )
            # Fix the pseudo-contributor amounts just recorded: aggregate the
            # kind's real contributors under the media-type subject instead.
            agg = subjects[("media_type", kind, kind)]["periods"][period_index]
            agg["contributors"] = {}
            for _activity, _row, amounts, contributor in activities:
                if contributor["kind"] != kind:
                    continue
                contrib = agg["contributors"].setdefault(
                    contributor["key"],
                    {
                        "key": contributor["key"],
                        "kind": contributor["kind"],
                        "title": contributor["title"],
                        "minutes": 0.0,
                        "count": 0.0,
                        "units": 0.0,
                    },
                )
                contrib["minutes"] += amounts["minutes"]
                contrib["count"] += amounts["count"]
                contrib["units"] += (
                    amounts["amount"] if amounts["mode"] == "count" else 0.0
                )
        if activities:
            top = max(
                activities, key=lambda item: (item[2]["amount"], item[3]["title"])
            )
            total_timed = sum(item[2]["minutes"] for item in activities)
            record(
                ("diversity", None, "range"),
                "diversity",
                None,
                "",
                period_index,
                {
                    "key": "diversity:range",
                    "kind": top[3]["kind"],
                    "title": top[3]["title"],
                },
                {
                    "mode": "count",
                    "minutes": total_timed,
                    "count": float(len(activities)),
                    "amount": float(len(activities)),
                },
            )
            agg = subjects[("diversity", None, "range")]["periods"][period_index]
            agg["contributors"] = {}
            for _activity, _row, amounts, contributor in activities:
                contrib = agg["contributors"].setdefault(
                    contributor["key"],
                    {
                        "key": contributor["key"],
                        "kind": contributor["kind"],
                        "title": contributor["title"],
                        "minutes": 0.0,
                        "count": 0.0,
                        "units": 0.0,
                    },
                )
                contrib["minutes"] += amounts["minutes"]
                contrib["count"] += amounts["count"]
                contrib["units"] += (
                    amounts["amount"] if amounts["mode"] == "count" else 0.0
                )
            record(
                ("focus", None, "period"),
                "focus",
                None,
                top[3]["title"],
                period_index,
                top[3],
                top[2],
            )
    for subject_id, aliases in concept_aliases.items():
        if subject_id in subjects:
            subjects[subject_id]["aliases"] = sorted(aliases)
    _group_related_title_terms(subjects, period_buckets, enriched, len(periods))
    return subjects


def _group_related_title_terms(subjects, period_buckets, enriched, period_count):
    """Merge, per period, title-term subjects that the same channels carry.

    The largest subject keeps the group: it takes the members' videos (each
    counted once) and notes the member names, and the members leave that
    period so one interest is not reported several times. Other periods are
    untouched, so a subject only reads as a group where it was one.
    """
    ids_by_scope = defaultdict(list)
    for subject_id, subject in subjects.items():
        if subject["dimension"] == "title_term":
            ids_by_scope[subject["scope_kind"]].append(subject_id)

    def channel_of(key):
        return (enriched.get(key) or {}).get("channel") or key

    for index, ids in itertools.product(range(period_count), ids_by_scope.values()):
        aggs = {
            subject_id: subjects[subject_id]["periods"][index]
            for subject_id in ids
            if subjects[subject_id]["periods"][index]
        }
        for head, members in group_related_terms(
            aggs,
            channel_of,
            threshold=float(TREND_CONFIG["title_term_group_similarity"]),
            max_members=int(TREND_CONFIG["title_term_group_max_members"]),
        ):
            head_agg = aggs[head]
            for member in members:
                for key, contributor in aggs[member]["contributors"].items():
                    head_agg["contributors"].setdefault(key, dict(contributor))
                head_agg["kinds"].update(aggs[member]["kinds"])
                subjects[member]["periods"][index] = None
            contributors = head_agg["contributors"].values()
            head_agg["minutes"] = sum(c["minutes"] for c in contributors)
            head_agg["count"] = sum(c["count"] for c in contributors)
            head_agg["units"] = sum(c["units"] for c in contributors)
            head_agg["group"] = [subjects[head]["label"]] + [
                subjects[member]["label"] for member in members
            ]
            head_agg["groupSize"] = 1 + len(members)


def _relevant_totals(period_buckets, period_index, kinds, mode, unit):
    """Total activity that forms the comparison scope for one subject."""
    bucket = period_buckets[period_index]
    kinds = [kind for kind in kinds if kind]
    if not kinds:
        kinds = sorted(bucket["minutes_by_type"])
    if mode == "count":
        if unit == "plays":
            return float(sum(bucket["plays_by_type"].get(kind, 0.0) for kind in kinds))
        return float(sum(bucket["units_by_type"].get(kind, 0.0) for kind in kinds))
    return float(sum(bucket["minutes_by_type"].get(kind, 0.0) for kind in kinds))


def _to_equiv_hours(amount, mode, unit, config):
    if mode == "timed":
        return float(amount) / 60.0
    per_hour = config["count_units_per_equiv_hour"].get(unit, 10)
    return float(amount) / per_hour if per_hour else 0.0


def _contributor_weight(candidate, contrib):
    if candidate["dimension"] == "diversity":
        return 1.0
    if candidate["mode"] == "count":
        return float(contrib.get("units") or 0.0)
    return float(contrib.get("minutes") or 0.0)


def _meaningful_contributor_floor(candidate, config, contrib=None):
    """Minimum activity for one contributor to count as meaningful.

    Timed contributors are judged against their own media type's floor
    (music and short-form video need far less than long-form media);
    untimed contributors keep the count-based floor in the candidate's unit.
    """
    if candidate["mode"] == "timed":
        thresholds = config.get("meaningful_contributor_minutes_by_type") or {}
        kind = (
            (contrib or {}).get("kind")
            or candidate.get("primary_kind")
            or candidate.get("scope_kind")
        )
        if kind in thresholds:
            return float(thresholds[kind])
        if "default" in thresholds:
            return float(thresholds["default"])
        return float(config.get("meaningful_contributor_min_minutes", 20))
    if candidate["dimension"] == "diversity":
        return 1.0
    floor = config["min_count"].get(candidate["unit"], 2)
    return max(1.0, floor * config["meaningful_contributor_min_fraction"])


def _contributor_stats(candidate, config):
    """Contributor significance in the candidate's own primary unit."""
    contributors = candidate["contributors"]
    # Aggregate by canonical key first: duplicate identities for one work
    # must not inflate the contributor count or shrink the adaptive share.
    aggregated = {}
    for contrib in contributors:
        entry = aggregated.setdefault(contrib["key"], [contrib, 0.0])
        entry[1] += _contributor_weight(candidate, contrib)
    raw = [(contrib, value) for contrib, value in aggregated.values()]
    total = sum(value for _contrib, value in raw)
    if total <= 0 and raw:
        raw = [(contrib, 1.0) for contrib, _value in raw]
        total = float(len(raw))
    # Only distinct contributors with positive activity may lower the
    # adaptive share floor; the per-media activity floor below still stops
    # negligible contributors from masquerading as independent evidence.
    distinct_positive = sum(1 for _contrib, value in raw if value > 0)
    minimum_share = float(config["meaningful_contributor_share"])
    if config.get("adaptive_contributor_share") and distinct_positive > 0:
        minimum_share = min(minimum_share, 1.0 / distinct_positive)
    entries = []
    weights = {}
    for contrib, value in raw:
        share = (value / total) if total > 0 else 0.0
        weights[contrib["key"]] = share
        meaningful = (
            len(raw) > 1
            and share >= minimum_share
            and value >= _meaningful_contributor_floor(candidate, config, contrib)
        )
        entries.append(
            {
                "key": contrib["key"],
                "kind": contrib["kind"],
                "title": contrib["title"],
                "minutes": float(contrib.get("minutes") or 0.0),
                "count": float(contrib.get("count") or 0.0),
                "amount": value,
                "share": share,
                "meaningful": meaningful,
                "significance": round(share, 4),
            }
        )
    meaningful_entries = [entry for entry in entries if entry["meaningful"]]
    top = (
        max(entries, key=lambda entry: (entry["amount"], entry["title"].casefold()))
        if entries
        else None
    )
    top_key = top["key"] if top else None
    top_share = top["share"] if top else 0.0
    independent = [entry for entry in meaningful_entries if entry["key"] != top_key]
    return {
        "entries": entries,
        "weights": weights,
        "total": total,
        "topKey": top_key,
        "topShare": top_share,
        "meaningfulCount": len(meaningful_entries),
        "independentMeaningfulCount": len(independent),
        "independentMeaningfulShare": sum(entry["share"] for entry in independent),
        "meaningfulEntries": meaningful_entries,
        "distinctContributorCount": distinct_positive,
        "minimumShare": minimum_share,
    }


def _scoring_mode(dimension, config):
    if dimension not in config["preference_dimensions"]:
        return "absolute"
    if dimension in config["creator_dimensions"]:
        return "combined"
    return "preference"


def _base_score_terms(period, config):
    """Return (excess exponent, smoothing hours, surprise cap) for a period."""
    if period.get("granularity") == "year":
        # Snapshots exported before these keys existed carry an older config.
        return tuple(
            config.get(key, TREND_CONFIG[key])
            for key in (
                "annual_excess_exponent",
                "annual_smoothing_hours",
                "annual_surprise_cap",
            )
        )
    return 1.0, config["smoothing_hours"], config["surprise_cap"]


def _score_candidate(candidate, periods, series_amounts, shares, config=None):
    config = TREND_CONFIG if config is None else config
    index = candidate["period_index"]
    elapsed = periods[index]["elapsed_days"]
    amount = candidate["amount"]
    mode = candidate["mode"]
    unit = candidate["unit"]
    others = [i for i in range(len(periods)) if i != index]
    hours = _to_equiv_hours(amount, mode, unit, config)
    exponent, smoothing, surprise_cap = _base_score_terms(periods[index], config)
    share = shares[index]
    relevant_amounts = candidate.get("_relevant_amounts") or []
    relevant_now = (
        relevant_amounts[index]
        if index < len(relevant_amounts)
        else series_amounts[index]
    )

    def _against(indices):
        """Score this candidate against the periods in ``indices``."""
        rates = [
            series_amounts[i] / periods[i]["elapsed_days"]
            for i in indices
            if periods[i]["elapsed_days"]
        ]
        baseline_amount = (_median(rates) or 0.0) * elapsed
        baseline_hours = _to_equiv_hours(baseline_amount, mode, unit, config)
        excess = max(0.0, hours - baseline_hours)
        surprise = max(
            0.0,
            min(
                surprise_cap,
                math.log2((hours + smoothing) / (baseline_hours + smoothing)),
            ),
        )
        result = {
            "baseline_amount": baseline_amount,
            "baseline_hours": baseline_hours,
            "excess": excess,
            "surprise": surprise,
            "base": (excess**exponent) * surprise,
            "baseline_share": _median(
                [shares[i] for i in indices if shares[i] is not None]
            ),
            "expected_amount": None,
            "expected_hours": None,
            "preference_excess": 0.0,
            "preference_surprise": 0.0,
            "preference": None,
        }
        if share is not None and result["baseline_share"] is not None:
            expected_amount = float(relevant_now) * result["baseline_share"]
            expected_hours = _to_equiv_hours(expected_amount, mode, unit, config)
            preference_excess = max(0.0, hours - expected_hours)
            preference_surprise = max(
                0.0,
                min(
                    surprise_cap,
                    math.log2((hours + smoothing) / (expected_hours + smoothing)),
                ),
            )
            result.update(
                expected_amount=expected_amount,
                expected_hours=expected_hours,
                preference_excess=preference_excess,
                preference_surprise=preference_surprise,
                preference=(preference_excess**exponent) * preference_surprise,
            )
        return result

    # Every period compared with every other (the original behaviour), unless
    # the period is a year with enough comparable years to judge it locally,
    # historically and against what came before.
    primary = _against(others)
    base_score = primary["base"]
    preference_score = primary["preference"] or 0.0
    preference_available = primary["preference"] is not None
    baseline_context = {"mode": "all_periods"}
    if periods[index].get("granularity") == "year":
        comparable = comparable_indices(
            index,
            periods,
            relevant_amounts or series_amounts,
            config,
            candidate["dimension"],
            candidate.get("subject_key"),
        )
        sets = baseline_sets(index, comparable, config)
        results = {name: _against(indices) for name, indices in sets.items()}
        if results:
            primary = (
                results.get("local")
                or results.get("historical")
                or next(iter(results.values()))
            )
            base_score = combine_scores(
                {name: result["base"] for name, result in results.items()}, config
            )
            preferences = {
                name: result["preference"]
                for name, result in results.items()
                if result["preference"] is not None
            }
            preference_available = bool(preferences)
            preference_score = combine_scores(preferences, config) if preferences else 0.0
            sustained = False
            history = results.get("historical")
            local = sets.get("local") or []
            if history and history["baseline_share"] is not None:
                carried = sum(
                    1
                    for other in local
                    if shares[other] is not None
                    and series_amounts[other] > 0
                    and shares[other] >= history["baseline_share"]
                )
                if carried >= int(config["annual_sustained_min_neighbors"]):
                    credit = float(config["annual_sustained_credit"])
                    held_base = credit * history["base"]
                    held_preference = credit * (history["preference"] or 0.0)
                    sustained = held_base > base_score or (
                        preference_available and held_preference > preference_score
                    )
                    base_score = max(base_score, held_base)
                    if preference_available:
                        preference_score = max(preference_score, held_preference)
            baseline_context = {
                "mode": "annual",
                "periods": {name: [periods[i]["id"] for i in idx] for name, idx in sets.items()},
                "scores": {
                    name: round(result["base"], 4) for name, result in results.items()
                },
                "sustained": sustained,
            }
        else:
            baseline_context = {"mode": "all_periods", "insufficientComparable": True}

    baseline_amount = primary["baseline_amount"]
    baseline_hours = primary["baseline_hours"]
    excess = primary["excess"]
    surprise = primary["surprise"]
    baseline_share = primary["baseline_share"]
    expected_amount = primary["expected_amount"]
    expected_hours = primary["expected_hours"]
    preference_excess = primary["preference_excess"]
    preference_surprise = primary["preference_surprise"]
    if share is not None and baseline_share is not None and share > baseline_share:
        share_deviation = _clamp01(
            (share - baseline_share) / max(1.0 - baseline_share, 0.05)
        )
    else:
        share_deviation = 0.0

    total_range = sum(series_amounts)
    temporal = (amount / total_range) if total_range > 0 else 0.0

    stats = _contributor_stats(candidate, config)
    candidate["_contributor_stats"] = stats
    meaningful = stats["meaningfulEntries"]
    breadth_weights = (
        {entry["key"]: entry["share"] for entry in meaningful}
        if len(meaningful) > 1
        else {}
    )
    if not breadth_weights and candidate["dimension"] in {
        "title",
        "media_type",
        "diversity",
        "focus",
    }:
        breadth_weights = stats["weights"]
    if breadth_weights:
        weight_total = sum(breadth_weights.values())
        shares_w = [
            (value / weight_total) if weight_total > 0 else 0.0
            for value in breadth_weights.values()
        ]
        if len(shares_w) > 1:
            effective = 1.0 / sum(value * value for value in shares_w)
            saturation = max(2.0, float(config["breadth_saturation_contributors"]))
            raw_breadth = _clamp01(
                (math.sqrt(effective) - 1.0) / (math.sqrt(saturation) - 1.0)
            )
        else:
            raw_breadth = 0.0
    else:
        raw_breadth = 0.0
    independence = _clamp01(
        (1.0 - stats["topShare"]) / max(config["breadth_independence_half"], 0.05)
    )
    subject_specificity = float(candidate.get("_subject_specificity") or 0.0)
    specificity_floor = config["breadth_specificity_floor"]
    breadth = (
        raw_breadth
        * independence
        * (specificity_floor + (1.0 - specificity_floor) * subject_specificity)
    )

    # The dominant kind's own deviation from its median period.
    kind_series = candidate["_kind_series"]
    kind_rate = kind_series[index] / elapsed if elapsed else 0.0
    other_kind_rates = [
        kind_series[i] / periods[i]["elapsed_days"]
        for i in others
        if periods[i]["elapsed_days"]
    ]
    median_kind_rate = _median(other_kind_rates) or 0.0
    if median_kind_rate > 0 and kind_rate > median_kind_rate:
        media_type_deviation = _clamp01(
            math.log2((kind_rate + 1e-9) / (median_kind_rate + 1e-9)) / 3.0
        )
    elif median_kind_rate == 0 and kind_series[index] > 0:
        media_type_deviation = 1.0
    else:
        media_type_deviation = 0.0

    relevant_total = candidate["_relevant_total"]
    concentration = _clamp01(amount / relevant_total) if relevant_total > 0 else 0.0
    if (
        candidate["dimension"] == "media_type"
        and config.get("neutralize_media_type_concentration", True)
    ):
        # The comparison scope of a media-type surge is the type itself, so
        # its concentration is 1.0 by construction and proves nothing. Its
        # deviation from its own historical baseline still counts above.
        concentration = 0.0
    cross_media = _clamp01((len(candidate["media_types"]) - 1) / 2.0)

    # Independent contribution: how much activity a qualified grouped
    # observation explains beyond its largest contributor. Generic catalog
    # classifications, individual titles, media-type surges, and synthetic
    # focus candidates never receive it.
    dimension = candidate["dimension"]
    independent_contribution = 0.0
    independence_multiplier = 1.0
    if dimension in config.get("independent_contribution_dimensions", ()) and (
        stats["meaningfulCount"] >= config["meaningful_contributors"]
    ):
        independent_contribution = _clamp01(1.0 - stats["topShare"])
        independence_multiplier = 1.0 + (
            float(config.get("independent_contribution_weight", 0.0))
            * independent_contribution
        )

    # Media-relative significance, bounded: candidate equivalent hours
    # against the elapsed-adjusted median for the same single medium.
    # Sparse history and near-zero typical activity earn nothing.
    media_relative_significance = 0.0
    media_relative_multiplier = 1.0
    media_typical_hours = None
    media_kinds = candidate["media_types"]
    if len(media_kinds) == 1 and media_kinds[0] in config.get(
        "media_relative_kinds", ()
    ):
        typical_rates = [
            _to_equiv_hours(kind_series[i], mode, unit, config)
            / periods[i]["elapsed_days"]
            for i in others
            if periods[i]["elapsed_days"]
        ]
        typical_rate = _median(typical_rates)
        if typical_rate is not None:
            media_typical_hours = typical_rate * elapsed
        min_hours = float(config.get("media_relative_min_hours", 1.0))
        if (
            media_typical_hours is not None
            and media_typical_hours >= min_hours
            and hours >= min_hours
        ):
            media_relative_significance = _clamp01(hours / media_typical_hours)
            media_relative_multiplier = 1.0 + (
                float(config.get("media_relative_bonus_max", 0.0))
                * media_relative_significance
            )

    # Distinct-content count surprise against the subject's own elapsed-
    # adjusted baseline, smoothed and capped like the duration surprise.
    activity_count_surprise = 0.0
    activity_count_multiplier = 1.0
    activity_count_baseline = None
    count_series = candidate.get("_contributor_count_series") or []
    if (
        dimension in config.get("activity_count_dimensions", ())
        and len(count_series) == len(periods)
    ):
        current_count = float(count_series[index])
        baseline_rates = [
            float(count_series[i]) / periods[i]["elapsed_days"]
            for i in others
            if periods[i]["elapsed_days"]
        ]
        baseline_rate = _median(baseline_rates)
        if baseline_rate is not None:
            activity_count_baseline = baseline_rate * elapsed
            smoothing = float(config.get("activity_count_smoothing", 5.0))
            cap = float(config.get("activity_count_surprise_cap", 3.0))
            bonus_max = float(config.get("activity_count_bonus_max", 0.0))
            if cap > 0 and bonus_max > 0 and current_count > 0:
                activity_count_surprise = max(
                    0.0,
                    min(
                        cap,
                        math.log2(
                            (current_count + smoothing)
                            / (activity_count_baseline + smoothing)
                        ),
                    ),
                )
                activity_count_multiplier = 1.0 + (
                    bonus_max * activity_count_surprise / cap
                )

    modifiers = {
        "concentration": concentration,
        "temporal_concentration": _clamp01(temporal),
        "media_type_deviation": media_type_deviation,
        "share_deviation": share_deviation,
        "breadth": breadth,
        "contributor_independence": independence,
        "independent_contribution": independent_contribution,
        "media_relative_significance": media_relative_significance,
        "activity_count_surprise": (
            activity_count_surprise
            / float(config.get("activity_count_surprise_cap", 3.0) or 3.0)
        ),
        "cross_media_breadth": cross_media,
        "specificity": subject_specificity,
    }
    activity_confidence = _clamp01(hours / 4.0)
    if media_relative_multiplier > 1.0:
        # A collection that is large for its own medium is not low-confidence
        # merely for being small in absolute hours.
        activity_confidence = max(activity_confidence, media_relative_significance)
    if mode == "count":
        floor = config["min_count"].get(unit, 2)
        activity_confidence = max(activity_confidence, _clamp01(amount / (floor * 4)))
    comparison_factor = (
        1.0
        if len(others) >= 3  # noqa: PLR2004
        else 0.85
        if len(others) == 2  # noqa: PLR2004
        else 0.7
        if len(others) == 1
        else 0.55
    )
    coverage = candidate["_coverage"]
    confidence = _clamp01(
        activity_confidence * (0.65 + 0.35 * coverage) * comparison_factor
    )
    if hours > 0:
        confidence = max(confidence, 0.05)

    dimension = candidate["dimension"]
    scoring_mode = _scoring_mode(dimension, config)
    grouped = dimension in config["grouped_dimensions"]
    if dimension == "title":
        # Individual titles keep the original consumption-and-share path.
        primary_score = (
            max(base_score, preference_score) if preference_available else base_score
        )
        scoring_mode = "title"
    elif scoring_mode == "absolute":
        primary_score = base_score
    elif scoring_mode == "preference":
        cross_media_combined = (
            len(candidate["media_types"]) >= 2  # noqa: PLR2004
            and dimension in config.get("cross_media_combined_dimensions", ())
        )
        if cross_media_combined:
            scoring_mode = "combined_cross_media"
            primary_score = (
                preference_score if preference_available else base_score
            ) + config["cross_media_absolute_weight"] * base_score
        else:
            primary_score = preference_score if preference_available else base_score
    else:
        primary_score = (preference_score if preference_available else base_score) + (
            config["combined_absolute_weight"] * base_score
        )

    prevalence = _clamp01(baseline_share or 0.0)
    prevalence_factor = 1.0
    if grouped:
        prevalence_factor = max(
            0.1,
            1.0 - config["prevalence_penalty"] * (prevalence * prevalence),
        )
    dimension_weight = float(config["dimension_weights"].get(dimension, 1.0))
    specificity_multiplier = config["specificity_multiplier_min"] + (
        config["specificity_multiplier_span"] * subject_specificity
    )
    temporal = candidate.get("_temporal") or {}
    temporal_multiplier = 1.0
    if grouped and temporal.get("pattern") in {
        "transition",
        "emerging",
        "sustained",
        "seasonal",
    }:
        temporal_multiplier = 1.0 + float(config["temporal_pattern_bonus"])
    elif grouped and temporal.get("pattern") == "concentrated":
        temporal_multiplier = float(config["temporal_concentrated_penalty"])
    if grouped and candidate.get("_sparse"):
        temporal_multiplier *= float(config["sparse_claim_penalty"])
    if candidate.get("_independent_channels", 0) >= int(
        config["title_term_min_channels"]
    ):
        # One subject several creators keep titling their videos about says
        # more than any one of them; no creator alone carries it.
        temporal_multiplier *= float(config["title_term_multi_creator_bonus"])
    weights_config = config["weights"]
    modifier_multiplier = 1.0 + sum(
        weights_config[name] * modifiers[name]
        for name in weights_config
        if name in modifiers
    )
    score = (
        primary_score
        * dimension_weight
        * specificity_multiplier
        * prevalence_factor
        * modifier_multiplier
        * confidence
        * independence_multiplier
        * media_relative_multiplier
        * activity_count_multiplier
        * temporal_multiplier
    )

    candidate.update(
        {
            "score": round(score, 4),
            "base_score": round(base_score, 4),
            "absolute_score": round(base_score, 4),
            "preference_score": round(preference_score, 4),
            "primary_score": round(primary_score, 4),
            "share_score": round(preference_score, 4),
            "scoring_mode": scoring_mode,
            "confidence": round(confidence, 4),
            "modifiers": {name: round(value, 4) for name, value in modifiers.items()},
            "scoring_factors": {
                "dimensionWeight": round(dimension_weight, 4),
                "specificityMultiplier": round(specificity_multiplier, 4),
                "prevalenceFactor": round(prevalence_factor, 4),
                "modifierMultiplier": round(modifier_multiplier, 4),
                "independenceMultiplier": round(independence_multiplier, 4),
                "mediaRelativeMultiplier": round(media_relative_multiplier, 4),
                "activityCountMultiplier": round(activity_count_multiplier, 4),
            },
            "independent_contribution": round(independent_contribution, 4),
            "independence_multiplier": round(independence_multiplier, 4),
            "media_relative_significance": round(media_relative_significance, 4),
            "media_relative_multiplier": round(media_relative_multiplier, 4),
            "media_typical_hours": media_typical_hours,
            "activity_count_surprise": round(activity_count_surprise, 4),
            "activity_count_multiplier": round(activity_count_multiplier, 4),
            "activity_count_baseline": activity_count_baseline,
            "baseline_amount": baseline_amount,
            "baseline_context": baseline_context,
            "temporal_multiplier": temporal_multiplier,
            "baseline_share": baseline_share,
            "share": share,
            "excess_equiv_hours": excess,
            "surprise": surprise,
            "expected_amount": expected_amount,
            "expected_hours": expected_hours,
            "preference_excess_hours": preference_excess,
            "preference_surprise": preference_surprise,
            "preference_available": preference_available,
            "actual_hours": hours,
            "baseline_hours": baseline_hours,
            "historical_prevalence": prevalence,
            "subject_specificity": subject_specificity,
        }
    )
    return candidate


def _below_materiality(candidate, config):
    if candidate["mode"] == "timed":
        return candidate["minutes"] < config["min_timed_minutes"]
    floor = config["min_count"].get(candidate["unit"])
    return floor is not None and candidate["amount"] < floor


def _candidate_gates(candidate, config):
    """Return a rejection reason, or None when the candidate is eligible."""
    if candidate["mode"] == "timed":
        if candidate["minutes"] < config["min_timed_minutes"]:
            return "insufficient_activity"
    else:
        floor = config["min_count"].get(candidate["unit"])
        if floor is not None and candidate["amount"] < floor:
            return "insufficient_activity"
    grouped = candidate["dimension"] in config["grouped_dimensions"]
    if grouped:
        equiv_hours = _to_equiv_hours(
            candidate["amount"],
            candidate["mode"],
            candidate["unit"],
            config,
        )
        if equiv_hours < config["min_grouped_equiv_hours"]:
            return "insufficient_activity"
    if (
        candidate["_coverage"] < config["min_metadata_coverage"]
        and candidate["dimension"] not in {"title", "media_type", "diversity", "focus"}
        and len(candidate["contributors"]) < 2  # noqa: PLR2004
    ):
        return "insufficient_metadata"
    if grouped:
        stats = candidate.get("_contributor_stats") or _contributor_stats(
            candidate, config
        )
        if len(candidate["contributors"]) < 2:  # noqa: PLR2004
            return "single_title_dominance"
        if stats["meaningfulCount"] < config["meaningful_contributors"]:
            return "insufficient_independent_contributors"
        if (
            stats["topShare"] >= config["single_title_dominance"]
            and stats["independentMeaningfulCount"] < 1
        ):
            return "single_title_dominance"
        if candidate["dimension"] == "studio" and (
            stats["topShare"] > config["studio_max_dominant_share"]
            or stats["independentMeaningfulCount"] < 1
            or stats["meaningfulCount"] < config["meaningful_contributors"]
        ):
            return "insufficient_studio_evidence"
    if candidate["score"] < config["min_score"]:
        return "below_minimum_score"
    return None


def _agg_amount(agg, dimension, mode):
    if agg is None:
        return 0.0
    if dimension == "diversity":
        return float(len(agg["contributors"]))
    if mode == "count":
        return float(agg["units"])
    return float(agg["minutes"])


def _dimension_coverage(period_buckets, enriched):
    """Per period/dimension/scope, the share of activity carrying the dimension.

    Returns ``{(period_index, dimension, scope_kind): (timed_frac, count_frac)}``
    computed in one pass over the period buckets. Title and media-type
    subjects do not use it (their coverage is always full).
    """
    memberships = _memberships()
    # (period, dimension, scope) -> [covered_minutes, total_minutes, covered_units, total_units]
    totals = {}
    for period_index, bucket in enumerate(period_buckets):
        for activity in bucket["titles"].values():
            row = enriched.get(activity["key"]) or {}
            amounts = _activity_amount(activity, row)
            for dimension, extract in memberships.items():
                has = bool(extract(row))
                for scope_kind in (activity["kind"], None):
                    key = (period_index, dimension, scope_kind)
                    cell = totals.setdefault(key, [0.0, 0.0, 0.0, 0.0])
                    cell[1] += amounts["minutes"]
                    cell[3] += amounts["amount"] if amounts["mode"] == "count" else 0.0
                    if has:
                        cell[0] += amounts["minutes"]
                        cell[2] += (
                            amounts["amount"] if amounts["mode"] == "count" else 0.0
                        )
    return {
        key: (
            (cell[0] / cell[1]) if cell[1] > 0 else 0.0,
            (cell[2] / cell[3]) if cell[3] > 0 else 0.0,
        )
        for key, cell in totals.items()
    }


def _lexical_specificity(label):
    tokens = [token for token in re.findall(r"[^\W_]+", str(label).casefold()) if token]
    if len(tokens) <= 1:
        return 0.0
    return _clamp01((len(tokens) - 1) / 2.0)


def _subject_specificity_table(subjects, config):
    """Programmatic within-dimension specificity from catalog prevalence."""
    dimension_titles = defaultdict(set)
    subject_titles = {}
    for subject_id, subject in subjects.items():
        dimension, _scope_kind, subject_key = subject_id
        if dimension in {"title", "media_type", "diversity", "focus"}:
            continue
        keys = set()
        for agg in subject["periods"]:
            if agg:
                keys.update(agg["contributors"])
        if not keys:
            continue
        dimension_titles[dimension].update(keys)
        subject_titles.setdefault((dimension, subject_key), set()).update(keys)
    table = {}
    for subject_id, subject in subjects.items():
        dimension, _scope_kind, subject_key = subject_id
        if dimension in {"title", "focus"}:
            table[(dimension, subject_key)] = 1.0
            continue
        if dimension == "media_type":
            table[(dimension, subject_key)] = 0.4
            continue
        if dimension == "diversity":
            table[(dimension, subject_key)] = 0.2
            continue
        covered = len(dimension_titles.get(dimension) or ())
        subject_count = len(subject_titles.get((dimension, subject_key)) or ())
        rarity = (
            _clamp01(1.0 - (subject_count + 1.0) / (covered + 2.0)) if covered else 0.0
        )
        if dimension in {"provider_keyword", "game_theme", "tag"}:
            lexical = _lexical_specificity(subject["label"])
            value = (
                config["specificity_catalog_weight"] * rarity
                + config["specificity_lexical_weight"] * lexical
            )
        else:
            value = rarity
        table[(dimension, subject_key)] = _clamp01(value)
    return table


def _sparse_kinds(period_buckets, config):
    """Per period, the media kinds recorded too thinly to support a claim.

    This reads only what was recorded: how many distinct titles each period
    holds per kind, against the fullest period for the same kind. Import and
    tracking provenance is not stored, so nothing here claims to know why a
    period is thin.
    """
    counts = []
    for bucket in period_buckets:
        per_kind = Counter()
        for activity in bucket["titles"].values():
            per_kind[activity.get("kind")] += 1
        counts.append(per_kind)
    fullest = Counter()
    for per_kind in counts:
        for kind, number in per_kind.items():
            fullest[kind] = max(fullest[kind], number)
    ratio = float(config["sparse_fuller_period_ratio"])
    limit = int(config["sparse_max_titles"])
    return [
        {
            kind
            for kind, number in per_kind.items()
            if number <= limit and fullest[kind] >= ratio * number
        }
        for per_kind in counts
    ]


def _temporal_shape(candidate, period_buckets, index, relevant_kinds, relevant, config):
    """Name how a yearly candidate developed across the months of its year."""
    months = period_buckets[index].get("months")
    if (
        not months
        or candidate["mode"] != "timed"
        or candidate["dimension"] in {"diversity", "focus", "media_type"}
    ):
        return None
    keys = [contrib["key"] for contrib in candidate["contributors"]]
    kinds = [kind for kind in relevant_kinds if kind]

    def year_series(year_months):
        own = {}
        scope = {}
        for number, month in year_months.items():
            titles = month["titles"]
            own[number] = sum(titles[key][0] for key in keys if key in titles)
            by_type = month["minutes_by_type"]
            scope[number] = float(
                sum(by_type.get(kind, 0.0) for kind in (kinds or by_type))
            )
        return own, scope

    own, scope = year_series(months)
    result = classify_year(
        own,
        scope,
        config,
        prior_observed=any(amount > 0 for amount in relevant[:index]),
    )
    if result is None or result["pattern"] not in {None, "concentrated", "sustained"}:
        return result
    # A recurring season outranks a one-year binge and a flat year, but never
    # a shape that already says how this year changed.
    per_year = [
        year_series(bucket["months"]) if bucket.get("months") else (None, None)
        for bucket in period_buckets
    ]
    recurrence = seasonal_check(
        [own_year for own_year, _scope in per_year],
        [scope_year for _own, scope_year in per_year],
        index,
        config,
    )
    if recurrence is not None:
        result = {**result, "pattern": "seasonal", **recurrence}
    return result


def _build_candidates(
    periods,
    period_buckets,
    subjects,
    enriched,
    *,
    coverage_table=None,
    config=None,
):
    config = TREND_CONFIG if config is None else config
    if coverage_table is None:
        coverage_table = _dimension_coverage(period_buckets, enriched)
    specificity_table = _subject_specificity_table(subjects, config)
    sparse_by_period = _sparse_kinds(period_buckets, config)
    candidates_by_period = [[] for _periods in periods]

    # Per-kind timed/count series for media-type deviation.
    kind_series_cache = {}

    def kind_series(kind, mode):
        cache_key = (kind, mode)
        if cache_key not in kind_series_cache:
            series = []
            for bucket in period_buckets:
                if mode == "count":
                    series.append(float(bucket["units_by_type"].get(kind, 0.0)))
                else:
                    series.append(float(bucket["minutes_by_type"].get(kind, 0.0)))
            kind_series_cache[cache_key] = series
        return kind_series_cache[cache_key]

    for subject_id, subject in subjects.items():
        dimension, scope_kind, subject_key_name = subject_id
        kinds = subject["kinds"]
        mode = _subject_mode(kinds)
        if dimension == "media_type":
            mode = (
                "count"
                if scope_kind in READING_KINDS or scope_kind == "boardgame"
                else "timed"
            )
        if (
            scope_kind is None
            and dimension not in {"diversity", "focus"}
            and len(kinds) < 2  # noqa: PLR2004
        ):
            continue  # cross-kind subjects need at least two kinds
        if dimension == "diversity":
            mode = "count"

        series_amounts = [
            _agg_amount(agg, dimension, mode) for agg in subject["periods"]
        ]
        contributor_count_series = [
            float(len(agg["contributors"])) if agg else 0.0
            for agg in subject["periods"]
        ]
        if dimension == "diversity":
            subject_unit = "titles"
        elif mode == "count":
            subject_unit = COUNT_UNIT_BY_KIND.get(scope_kind, "units")
            if scope_kind is None and len(kinds) == 1:
                subject_unit = COUNT_UNIT_BY_KIND.get(next(iter(kinds)), "units")
        else:
            subject_unit = "plays"
        relevant_kinds = [scope_kind] if scope_kind else sorted(kinds)
        shares = []
        relevant_series = []
        for index in range(len(periods)):
            if dimension == "diversity":
                relevant = float(len(period_buckets[index]["titles"]))
            elif dimension == "focus":
                relevant = _relevant_totals(
                    period_buckets, index, relevant_kinds, mode, subject_unit
                )
            else:
                relevant = _relevant_totals(
                    period_buckets,
                    index,
                    relevant_kinds,
                    mode,
                    subject_unit,
                )
            relevant_series.append(relevant)
            if dimension in {"focus", "diversity"}:
                shares.append(None)
            else:
                shares.append(
                    (series_amounts[index] / relevant) if relevant > 0 else None
                )

        for index, agg in enumerate(subject["periods"]):
            if agg is None:
                continue
            amount = series_amounts[index]
            if amount <= 0:
                continue
            if dimension == "diversity":
                unit = "titles"
            elif mode == "count":
                unit = COUNT_UNIT_BY_KIND.get(scope_kind, "units")
                if scope_kind is None:
                    kinds_here = agg["kinds"]
                    unit = (
                        COUNT_UNIT_BY_KIND.get(sorted(kinds_here)[0], "units")
                        if len(kinds_here) == 1
                        else "units"
                    )
            else:
                unit = "plays"
            contributors = list(agg["contributors"].values())
            if len(contributors) > 1:
                contributors.sort(
                    key=lambda contrib: (
                        -(contrib["units"] if mode == "count" else contrib["minutes"]),
                        contrib["title"].casefold(),
                        contrib["key"],
                    )
                )
            subject_label = subject["label"]
            if dimension == "focus" and contributors:
                # The synthetic focus subject is shared across periods, but
                # its label is that period's own top contributor; never let
                # an earlier period's subject leak into this period's card.
                subject_label = max(
                    contributors,
                    key=lambda contrib: (
                        contrib["units"] if mode == "count" else contrib["minutes"],
                        contrib["title"].casefold(),
                        contrib["key"],
                    ),
                )["title"]
            if agg.get("group"):
                subject_label = _join_names(agg["group"][:3])
            candidate = {
                "period_index": index,
                "dimension": dimension,
                "scope_kind": scope_kind,
                "subject_key": subject_key_name,
                "identity_key": subject_key_name,
                "subject_label": subject_label,
                "mode": mode,
                "unit": unit,
                "amount": amount,
                "minutes": float(agg["minutes"]),
                "count": float(agg["count"]),
                "media_types": sorted(agg["kinds"]),
                "primary_kind": sorted(agg["kinds"])[0] if agg["kinds"] else scope_kind,
                "contributors": contributors,
                "_kind_series": kind_series(scope_kind or sorted(agg["kinds"])[0], mode)
                if agg["kinds"]
                else [0.0] * len(periods),
                "_relevant_total": relevant_series[index],
                "_relevant_amounts": relevant_series,
                "_coverage": (
                    coverage_table.get((index, dimension, scope_kind), (1.0, 1.0))[
                        1 if mode == "count" else 0
                    ]
                    if dimension not in {"title", "media_type", "diversity", "focus"}
                    else 1.0
                ),
                "_series_amounts": series_amounts,
                "_contributor_count_series": contributor_count_series,
                "_shares": shares,
                "concept": (
                    {
                        "version": media_concepts.CONCEPT_VERSION,
                        "aliases": subject["aliases"][:10],
                    }
                    if subject.get("aliases")
                    else None
                ),
                "_subject_specificity": specificity_table.get(
                    (dimension, subject_key_name), 0.0
                ),
            }
            if dimension == "media_type":
                candidate["primary_kind"] = scope_kind
                candidate["_kind_series"] = kind_series(scope_kind, mode)
            candidate["_sparse"] = (
                dimension not in {"diversity", "focus"}
                and bool(candidate["media_types"])
                and set(candidate["media_types"]) <= sparse_by_period[index]
            )
            candidate["_relevant_series"] = relevant_series
            candidate["_group_size"] = agg.get("groupSize", 1)
            candidate["_group_members"] = agg.get("group")
            candidate["_independent_channels"] = (
                _independent_channels(
                    [
                        (
                            enriched.get(c["key"], {}).get("channel") or "",
                            float(
                                period_buckets[index]["titles"]
                                .get(c["key"], {})
                                .get("minutes")
                                or 0
                            ),
                        )
                        for c in candidate["contributors"]
                    ],
                    config,
                )
                if dimension == "title_term"
                else 0
            )
            candidate["_playback_confirmed"] = playback_confirmed_share(
                [
                    (
                        c["key"],
                        float(period_buckets[index]["titles"][c["key"]].get("minutes") or 0),
                    )
                    for c in candidate["contributors"]
                    if c["key"] in period_buckets[index]["titles"]
                ],
                enriched,
            )
            candidate["_temporal"] = _temporal_shape(
                candidate, period_buckets, index, relevant_kinds, relevant_series, config
            )
            candidates_by_period[index].append(candidate)

    scored = []
    for period_candidates in candidates_by_period:
        kept = []
        for candidate in period_candidates:
            series = candidate["_series_amounts"]
            if _below_materiality(candidate, config):
                candidate.update(
                    {
                        "score": 0,
                        "base_score": 0,
                        "absolute_score": 0,
                        "preference_score": 0,
                        "primary_score": 0,
                        "share_score": 0,
                        "scoring_mode": _scoring_mode(candidate["dimension"], config),
                        "confidence": 0,
                        "modifiers": {},
                        "scoring_factors": {},
                        "baseline_amount": 0.0,
                        "baseline_share": None,
                        "share": None,
                        "excess_equiv_hours": 0,
                        "surprise": 0,
                        "expected_amount": None,
                        "expected_hours": None,
                        "preference_excess_hours": 0,
                        "preference_surprise": 0,
                        "preference_available": False,
                        "actual_hours": 0.0,
                        "baseline_hours": 0.0,
                        "historical_prevalence": 0.0,
                        "subject_specificity": candidate.get(
                            "_subject_specificity", 0.0
                        ),
                        "rejection": "insufficient_activity",
                    }
                )
                kept.append(candidate)
                continue
            _score_candidate(candidate, periods, series, candidate["_shares"], config)
            reason = _candidate_gates(candidate, config)
            candidate["rejection"] = reason
            kept.append(candidate)
        kept.sort(
            key=lambda cand: (
                -cand["score"],
                cand["dimension"],
                cand["subject_key"],
                str(cand["scope_kind"]),
            )
        )
        scored.append(kept)
    return scored


# --- Selection ---------------------------------------------------------------


def _representative_keys(option):
    keys = []
    if option.get("image"):
        keys.append(("image", option["image"]))
    if option.get("href"):
        keys.append(("href", option["href"]))
    if not keys:
        keys.append(("key", option["key"]))
    return tuple(keys)


def _representative_options(candidate, enriched):
    cached = candidate.get("_rep_options")
    if cached is not None:
        return cached
    options = []
    mode = candidate["mode"]
    # The poster must depict a contributor that actually qualified the
    # observation; meaningful contributors are preferred over negligible
    # ones that merely happen to carry artwork.
    stats = candidate.get("_contributor_stats") or {}
    meaningful_keys = {
        entry["key"] for entry in stats.get("meaningfulEntries") or []
    }
    for contrib in candidate["contributors"]:
        row = enriched.get(contrib["key"]) or {}
        option = {
            "key": contrib["key"],
            "kind": contrib["kind"],
            "title": row.get("title") or contrib["title"],
            "image": row.get("image") or "",
            "landscape": row.get("landscape") or "",
            "href": row.get("href") or "",
            "artItemId": row.get("artItemId"),
            "minutes": contrib["minutes"],
            "count": contrib["count"],
            "unit": _contributor_unit(contrib["kind"]),
        }
        option["dedup_keys"] = _representative_keys(option)
        option["dedup_key"] = option["dedup_keys"][0]
        option["meaningful"] = contrib["key"] in meaningful_keys
        options.append(option)
    options.sort(
        key=lambda option: (
            -(1 if option.get("meaningful") else 0),
            -(1 if (option["image"] or option["href"]) else 0),
            -(
                float(option.get("minutes") or 0)
                if mode == "timed"
                else float(option.get("count") or 0)
            ),
            option["title"].casefold(),
            option["key"],
        )
    )
    candidate["_rep_options"] = options
    return options


def _contributor_unit(kind):
    if kind in {"tv", "anime"}:
        return "episodes"
    return COUNT_UNIT_BY_KIND.get(kind, "plays")


def _choose_representative(candidate, enriched, used_dedup_keys):
    options = _representative_options(candidate, enriched)
    for option in options:
        if not any(key in used_dedup_keys for key in option["dedup_keys"]):
            return option, False
    return (options[0] if options else None), bool(options)


def _meaningful_weight_map(candidate, config):
    cached = candidate.get("_meaningful_weights")
    if cached is not None:
        return cached
    stats = candidate.get("_contributor_stats") or _contributor_stats(candidate, config)
    meaningful = stats["meaningfulEntries"]
    if meaningful:
        result = {entry["key"]: entry["share"] for entry in meaningful}
    else:
        top_key = stats.get("topKey")
        result = {top_key: stats["topShare"]} if top_key else {}
    candidate["_meaningful_weights"] = result
    return result


def _overlap_info(candidate, other, config):
    cache = candidate.get("_overlap_cache")
    if cache is None:
        cache = {}
        candidate["_overlap_cache"] = cache
    other_id = id(other)
    if other_id in cache:
        return cache[other_id]
    left_w = _meaningful_weight_map(candidate, config)
    right_w = _meaningful_weight_map(other, config)
    common = left_w.keys() & right_w.keys()
    overlap = sum(min(left_w[key], right_w.get(key, 0.0)) for key in common)
    factor = 1.0
    tier = None
    while overlap >= config["overlap_mid"]:
        dimension = candidate["dimension"]
        grouped = dimension in config["grouped_dimensions"]
        stats = candidate.get("_contributor_stats") or _contributor_stats(
            candidate, config
        )
        independent_share = sum(
            entry["share"]
            for entry in stats["meaningfulEntries"]
            if entry["key"] not in right_w
        )
        distinct = (
            grouped
            and stats["meaningfulCount"] >= 2  # noqa: PLR2004
            and independent_share >= config["overlap_distinct_min_independent"]
            and stats["topShare"] <= config["overlap_distinct_max_dominant"]
            and candidate.get("_semantic_subject_id")
            != other.get("_semantic_subject_id")
        )
        if distinct:
            if overlap >= config["overlap_high"]:
                factor = config["penalty_overlap_distinct_high"]
                tier = "distinct_high"
            else:
                factor = config["penalty_overlap_distinct_mid"]
                tier = "distinct_mid"
            break
        if overlap >= config["overlap_high"]:
            factor = config["penalty_overlap_high"]
            tier = "high"
        else:
            factor = config["penalty_overlap_mid"]
            tier = "mid"
        if (
            grouped
            and overlap >= config["overlap_disguised_high"]
            and (independent_share < config["overlap_disguised_max_independent"])
        ):
            factor *= config["penalty_overlap_disguised"]
            tier = "disguised"
        break
    result = {
        "overlap": overlap,
        "penalty": factor,
        "tier": tier,
        "sharedKeys": sorted(common),
    }
    cache[other_id] = result
    return result


def _selection_factors(
    candidate,
    period_index,
    others_by_index,
    config,
    period_count,
    *,
    representative=None,
    is_repeat=False,
    active_period_count=None,
):
    # Repetition is chronological: a later period is penalized against the
    # earlier observations, never the other way round. A strong June title
    # must not lose its score merely because July also contains that title in
    # a broader multi-title discovery.
    others = [
        (index, other)
        for index, other in others_by_index.items()
        if index < period_index
    ]
    factor = 1.0
    details = {
        "representativeRepeat": bool(is_repeat),
        "subjectRepeatCount": 0,
        "consecutiveSubject": False,
        "subjectRepeatPenalty": 1.0,
        "dimensionRepeatCount": 0,
        "dimensionRepeatPenalty": 1.0,
        "consecutiveDimension": False,
        "consecutiveDimensionPenalty": 1.0,
        "overlap": 0.0,
        "overlapTier": None,
        "overlapPenalty": 1.0,
        "overlapSharedKeys": [],
        "discoveryClass": (
            (config.get("discovery_classes") or {}).get(candidate["dimension"])
        ),
        "individualTitleRepeatCount": 0,
        "individualTitleRepeatPenalty": 1.0,
    }
    if is_repeat:
        factor *= config["penalty_representative_repeat"]
    same_subject = [
        index
        for index, other in others
        if other.get("_semantic_subject_id") == candidate.get("_semantic_subject_id")
    ]
    if same_subject:
        repeat_count = len(same_subject)
        penalty = config["penalty_subject_repeat"] ** max(1, repeat_count)
        factor *= penalty
        details["subjectRepeatCount"] = repeat_count
        details["subjectRepeatPenalty"] = penalty
        if any(abs(index - period_index) == 1 for index in same_subject):
            factor *= config["consecutive_subject_penalty"]
            details["consecutiveSubject"] = True
    same_dimension = [
        index for index, other in others if other["dimension"] == candidate["dimension"]
    ]
    if same_dimension:
        dimension = candidate["dimension"]
        if dimension in config["broad_dimensions"]:
            base = config["penalty_dimension_repeat_broad"]
            allowance = max(
                1,
                math.ceil(period_count * config["dimension_allowance_broad"]),
            )
        elif dimension in config.get("informative_dimensions", ()):
            # Different genres, keywords, and themes are different
            # discoveries; only a token penalty applies, and consecutive
            # periods are not additionally punished for sharing a source.
            base = config.get("informative_dimension_repeat_penalty", 0.95)
            allowance = max(
                1,
                math.ceil(period_count * config["dimension_allowance_grouped"]),
            )
        elif dimension in config["grouped_dimensions"]:
            base = config["penalty_dimension_repeat_grouped"]
            allowance = max(
                1,
                math.ceil(period_count * config["dimension_allowance_grouped"]),
            )
        elif dimension in {"title", "media_type"}:
            base = 1.0
            allowance = period_count
        else:
            base = 0.85
            allowance = max(1, math.ceil(period_count * 0.1))
        details["dimensionRepeatCount"] = len(same_dimension)
        exponent = len(same_dimension) - allowance + 1
        if exponent > 0 and base < 1.0:
            penalty = base**exponent
            factor *= penalty
            details["dimensionRepeatPenalty"] = penalty
        if (
            any(abs(index - period_index) == 1 for index in same_dimension)
            and base < 1.0
            and dimension not in config.get("informative_dimensions", ())
        ):
            factor *= config["consecutive_dimension_penalty"]
            details["consecutiveDimension"] = True
            details["consecutiveDimensionPenalty"] = config[
                "consecutive_dimension_penalty"
            ]
    # Individual titles as a class carry a mild escalating penalty beyond a
    # soft allowance scaled to the active periods. It is a preference for
    # grouped discoveries, never a quota: a strong late title still wins.
    discovery_classes = config.get("discovery_classes") or {}
    if discovery_classes.get(candidate["dimension"]) == "individual_title":
        title_penalty = float(config.get("individual_title_repeat_penalty", 1.0))
        if title_penalty < 1.0:
            prior_titles = sum(
                1
                for _index, other in others
                if discovery_classes.get(other["dimension"]) == "individual_title"
            )
            active_count = active_period_count or period_count
            allowance = int(
                active_count
                * float(config.get("individual_title_allowance_fraction", 0.40))
            )
            details["individualTitleRepeatCount"] = prior_titles
            details["individualTitleAllowance"] = allowance
            if prior_titles >= allowance:
                penalty = title_penalty ** (prior_titles - allowance + 1)
                factor *= penalty
                details["individualTitleRepeatPenalty"] = penalty
    worst_overlap = {
        "overlap": 0.0,
        "penalty": 1.0,
        "tier": None,
        "sharedKeys": [],
    }
    for _index, other in others:
        info = _overlap_info(candidate, other, config)
        if info["penalty"] < worst_overlap["penalty"] or (
            info["penalty"] == worst_overlap["penalty"]
            and info["overlap"] > worst_overlap["overlap"]
        ):
            worst_overlap = info
    if worst_overlap["penalty"] < 1.0:
        factor *= worst_overlap["penalty"]
        details["overlap"] = worst_overlap["overlap"]
        details["overlapTier"] = worst_overlap["tier"]
        details["overlapPenalty"] = worst_overlap["penalty"]
        details["overlapSharedKeys"] = worst_overlap["sharedKeys"]
    family_match = any(
        (
            other.get("family"),
            other.get("dimension"),
            other.get("primary_kind"),
        )
        == (
            candidate.get("family"),
            candidate.get("dimension"),
            candidate.get("primary_kind"),
        )
        for _index, other in others
    )
    if family_match:
        factor *= 0.9
        details["familyRepeat"] = True
    details["totalFactor"] = factor
    return factor, representative, details


def _classify_family(candidate, periods, series_amounts, config=None):
    config = TREND_CONFIG if config is None else config
    index = candidate["period_index"]
    previous = series_amounts[:index]
    gap = 0
    for amount in reversed(previous):
        if amount > 0:
            break
        gap += 1
    has_prior = any(amount > 0 for amount in previous)
    candidate["_has_prior"] = has_prior
    candidate["_first_in_range"] = not has_prior and index > 0
    dimension = candidate["dimension"]
    grouped_return = dimension in config.get(
        "returning_grouped_dimensions", TREND_CONFIG["returning_grouped_dimensions"]
    )
    min_gap = (
        int(
            config.get(
                "returning_grouped_min_gap_periods",
                TREND_CONFIG["returning_grouped_min_gap_periods"],
            )
        )
        if grouped_return
        else 1
    )
    # A quiet stretch is only inactivity when the scope was recorded during
    # it; unobserved periods say nothing about the person.
    relevant = candidate.get("_relevant_series")
    supported = relevant is None or all(
        relevant[i] > 0 for i in range(index - gap, index) if i < len(relevant)
    )
    prior_fraction = float(
        config.get("returning_prior_fraction", TREND_CONFIG["returning_prior_fraction"])
    )
    meaningful_before = (
        not grouped_return
        or max(previous or [0.0]) >= prior_fraction * series_amounts[index]
    )
    candidate["_returning"] = (
        has_prior and gap >= min_gap and supported and meaningful_before
    )
    candidate["_inactive_days"] = (
        sum(periods[i]["elapsed_days"] for i in range(index - gap, index)) if gap else 0
    )
    rates = [
        series_amounts[i] / periods[i]["elapsed_days"]
        if periods[i]["elapsed_days"]
        else 0.0
        for i in range(len(periods))
    ]
    candidate["_is_record"] = (
        len(periods) >= 2  # noqa: PLR2004
        and rates[index] > 0
        and all(rates[index] >= rate for i, rate in enumerate(rates) if i != index)
        and any(rate < rates[index] for i, rate in enumerate(rates) if i != index)
    )
    returning_eligible = dimension in config["returning_dimensions"] or grouped_return
    if dimension == "diversity":
        family = "diversity"
    elif dimension == "focus":
        family = "focus"
    elif dimension == "media_type":
        family = "media_type_surge"
    elif len(candidate["media_types"]) >= 2:  # noqa: PLR2004
        family = "cross_media"
    elif candidate["_returning"] and dimension == "title":
        family = "returning_title"
    elif candidate["_returning"] and returning_eligible:
        family = "returning_interest"
    elif candidate["_is_record"] and dimension == "title":
        family = "personal_record"
    elif dimension == "title":
        family = "title_binge"
    elif candidate["_is_record"]:
        family = "personal_record"
    else:
        family = "interest_surge"
    candidate["family"] = family
    candidate["_returning_eligible"] = candidate["_returning"] and returning_eligible
    identity_key = candidate.get("identity_key") or candidate["subject_key"]
    if dimension == "title":
        semantic = ("title", identity_key)
    else:
        semantic = (dimension, identity_key)
    candidate["_subject_id"] = semantic
    candidate["_semantic_subject_id"] = semantic


def _candidate_pool(period_candidates, config):
    eligible = sorted(
        (
            candidate
            for candidate in period_candidates
            if not candidate.get("rejection")
        ),
        key=lambda cand: (
            -cand["score"],
            cand["dimension"],
            cand["subject_key"],
            str(cand["scope_kind"]),
        ),
    )
    cap = max(1, int(config["selection_candidates_per_period"]))
    chosen = []
    seen = set()

    def add(candidate):
        identity = id(candidate)
        if identity in seen or len(chosen) >= cap:
            return
        seen.add(identity)
        chosen.append(candidate)

    dimension_counts = defaultdict(int)
    family_counts = defaultdict(int)
    for candidate in eligible:
        dimension = candidate["dimension"]
        if dimension_counts[dimension] < config["selection_leaders_per_dimension"]:
            add(candidate)
            dimension_counts[dimension] += 1
        family = candidate.get("family")
        if family and family_counts[family] < config["selection_leaders_per_family"]:
            add(candidate)
            family_counts[family] += 1
    for candidate in eligible[: config["selection_top_overall"]]:
        add(candidate)
    for candidate in eligible:
        add(candidate)
    order = {id(candidate): rank for rank, candidate in enumerate(eligible)}
    return sorted(chosen, key=lambda candidate: order[id(candidate)])


def _evaluate_assignment(
    assignment, enriched, config, period_count, active_period_count=None
):
    used_keys = set()
    representatives = {}
    repeats = {}
    # Reserve artwork in strongest-claim order, matching the greedy pass: a
    # strong later title keeps its cover and an earlier aggregate uses an
    # alternate contributor.
    representative_order = sorted(
        assignment,
        key=lambda index: (-assignment[index]["score"], index),
    )
    for index in representative_order:
        candidate = assignment[index]
        representative, is_repeat = _choose_representative(
            candidate, enriched, used_keys
        )
        representatives[index] = representative
        repeats[index] = is_repeat
        if representative:
            used_keys.update(representative["dedup_keys"])
    total = 0.0
    details = {}
    for index in sorted(assignment):
        candidate = assignment[index]
        factor, representative, info = _selection_factors(
            candidate,
            index,
            {
                other_index: other
                for other_index, other in assignment.items()
                if other_index != index
            },
            config,
            period_count,
            representative=representatives[index],
            is_repeat=repeats[index],
            active_period_count=active_period_count,
        )
        adjusted = candidate["score"] * factor
        total += adjusted
        details[index] = (representative, repeats[index], adjusted, info)
    return total, details, representatives


def _selection_note(details, is_repeat):
    reasons = []
    if is_repeat:
        reasons.append("repeated representative artwork")
    if details.get("subjectRepeatCount"):
        reasons.append(f"repeated subject x{details['subjectRepeatCount']}")
    if details.get("dimensionRepeatPenalty", 1.0) < 1.0:
        reasons.append(f"dimension repeat x{details['dimensionRepeatCount']}")
    if details.get("consecutiveDimension"):
        reasons.append("consecutive dimension")
    if details.get("consecutiveSubject"):
        reasons.append("consecutive subject")
    if details.get("overlapPenalty", 1.0) < 1.0:
        reasons.append(
            f"contributor overlap {details['overlap']:.2f} ({details['overlapTier']})"
        )
    if details.get("familyRepeat"):
        reasons.append("same observation family")
    if details.get("individualTitleRepeatPenalty", 1.0) < 1.0:
        reasons.append(
            f"individual-title repeat x{details.get('individualTitleRepeatCount')}"
        )
    return "selected" + (f": {'; '.join(reasons)}" if reasons else "")


def _representative_summary(representative):
    if not representative:
        return None
    return {
        "key": representative["key"],
        "kind": representative["kind"],
        "title": representative["title"],
        "image": representative.get("image") or "",
        "href": representative.get("href") or "",
        "artItemId": representative.get("artItemId"),
        "dedupKeys": [list(key) for key in representative.get("dedup_keys") or ()],
    }


def _select_observations(
    periods,
    candidates_by_period,
    enriched,
    *,
    scope="all",
    config=None,
    diagnostics=False,
):
    """Assign one candidate per period, strongest claims first.

    Each round takes the best adjusted (period, candidate) edge over the
    still-unassigned periods. A bounded pool keeps the leading candidate of
    every dimension and family, then a deterministic refinement pass swaps a
    period's choice when that yields a better overall combination.
    """
    config = TREND_CONFIG if config is None else config
    period_count = len(periods)
    eligible = [
        _candidate_pool(period_candidates, config)
        for period_candidates in candidates_by_period
    ]
    # Active periods are those with at least one eligible candidate; the
    # individual-title allowance scales to them rather than to empty span.
    active_period_count = sum(1 for pool in eligible if pool) or period_count

    assigned = {}
    representatives = {}
    remaining = set(range(period_count))
    used_dedup_keys = set()
    while remaining:
        best = None
        for index in sorted(remaining):
            for candidate in eligible[index]:
                representative, is_repeat = _choose_representative(
                    candidate, enriched, used_dedup_keys
                )
                factor, _rep, details = _selection_factors(
                    candidate,
                    index,
                    assigned,
                    config,
                    period_count,
                    representative=representative,
                    is_repeat=is_repeat,
                    active_period_count=active_period_count,
                )
                adjusted = candidate["score"] * factor
                key = (adjusted, candidate["score"])
                tiebreak = (
                    index,
                    candidate["dimension"],
                    candidate["subject_key"],
                    str(candidate["scope_kind"]),
                )
                if (
                    best is None
                    or key > best[0]
                    or (key == best[0] and tiebreak < best[5])
                ):
                    best = (
                        key,
                        index,
                        candidate,
                        representative,
                        adjusted,
                        tiebreak,
                    )
        if best is None:
            break
        _key, index, candidate, representative, _adjusted, _tiebreak = best
        assigned[index] = candidate
        representatives[index] = representative
        remaining.discard(index)
        if representative:
            used_dedup_keys.update(representative["dedup_keys"])

    refinement_limit = max(1, int(config["selection_refinement_candidates"]))
    for _pass in range(max(0, int(config["selection_refinement_passes"]))):
        if len(assigned) < 2:  # noqa: PLR2004
            break
        current_total, _details, _reps = _evaluate_assignment(
            assigned, enriched, config, period_count, active_period_count
        )
        changed = False
        for index in sorted(assigned):
            current_candidate = assigned[index]
            trials = [
                candidate
                for candidate in eligible[index][:refinement_limit]
                if candidate is not current_candidate
            ]
            best_candidate = current_candidate
            best_total = current_total
            for candidate in trials:
                trial = dict(assigned)
                trial[index] = candidate
                total, _trial_details, _trial_reps = _evaluate_assignment(
                    trial, enriched, config, period_count, active_period_count
                )
                if total > best_total + 1e-9:
                    best_total = total
                    best_candidate = candidate
            if best_candidate is not current_candidate:
                assigned[index] = best_candidate
                current_total = best_total
                changed = True
        if not changed:
            break

    _total, details, _final_representatives = _evaluate_assignment(
        assigned, enriched, config, period_count, active_period_count
    )
    final_assigned = {}
    for index in sorted(assigned):
        candidate = assigned[index]
        representative, is_repeat, adjusted, info = details[index]
        copy_candidate = {
            **candidate,
            "_source_candidate": candidate,
            "_representative": representative,
            "_adjusted_score": adjusted,
            "_selection_factors": info,
            "_selection_note": _selection_note(info, is_repeat),
        }
        final_assigned[index] = copy_candidate
        if diagnostics:
            candidate.setdefault("_selection_by_scope", {})[scope] = {
                "selected": True,
                "periodIndex": index,
                "adjustedScore": round(adjusted, 4),
                "representative": _representative_summary(representative),
                "factors": info,
                "note": copy_candidate["_selection_note"],
            }
    # Annotate the remaining pool members only for diagnostics so normal
    # Statistics builds do not evaluate unused candidates.
    if diagnostics:
        for index, pool in enumerate(eligible):
            for candidate in pool:
                if candidate.get("_selection_by_scope", {}).get(scope):
                    continue
                others = {
                    other_index: other
                    for other_index, other in assigned.items()
                    if other_index != index
                }
                representative, _is_repeat = _choose_representative(
                    candidate, enriched, set()
                )
                factor, _rep, info = _selection_factors(
                    candidate,
                    index,
                    others,
                    config,
                    period_count,
                    representative=representative,
                    is_repeat=False,
                    active_period_count=active_period_count,
                )
                candidate.setdefault("_selection_by_scope", {})[scope] = {
                    "selected": False,
                    "periodIndex": index,
                    "adjustedScore": round(candidate["score"] * factor, 4),
                    "representative": _representative_summary(representative),
                    "factors": info,
                    "note": "not selected",
                }
    return final_assigned


# --- Headline / subtitle templates ------------------------------------------


def _period_unit_words(granularity):
    return {
        "month": (gettext("Month"), gettext("month")),
        "week": (gettext("Week"), gettext("week")),
        "day": (gettext("Day"), gettext("day")),
        "year": (gettext("Year"), gettext("year")),
    }.get(granularity, (gettext("Month"), gettext("month")))


def _format_count_phrase(count, unit, kind=None):
    count = round(count or 0)
    if kind == "game" and unit == "plays":
        return ngettext("%(count)s session", "%(count)s sessions", count) % {
            "count": count
        }
    if unit == "episodes":
        return ngettext("%(count)s episode", "%(count)s episodes", count) % {
            "count": count
        }
    if unit == "pages":
        return ngettext("%(count)s page", "%(count)s pages", count) % {"count": count}
    if unit == "chapters":
        return ngettext("%(count)s chapter", "%(count)s chapters", count) % {
            "count": count
        }
    if unit == "issues":
        return ngettext("%(count)s issue", "%(count)s issues", count) % {"count": count}
    if kind == "boardgame" and unit == "plays":
        return npgettext("board game", "%(count)s play", "%(count)s plays", count) % {
            "count": count
        }
    if unit == "plays":
        return ngettext("%(count)s play", "%(count)s plays", count) % {"count": count}
    if unit == "titles":
        return ngettext("%(count)s title", "%(count)s titles", count) % {"count": count}
    return ngettext("%(count)s unit", "%(count)s units", count) % {"count": count}


def _format_inactive_phrase(days):
    days = round(days or 0)
    if days >= 28:  # noqa: PLR2004 - about a month
        months = max(1, round(days / 30.4375))
        return ngettext("%(count)s month", "%(count)s months", months) % {
            "count": months
        }
    if days >= 7:  # noqa: PLR2004
        weeks = max(1, round(days / 7))
        return ngettext("%(count)s week", "%(count)s weeks", weeks) % {"count": weeks}
    return ngettext("%(count)s day", "%(count)s days", days) % {"count": days}


def _join_names(names):
    names = [name for name in names if name]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:  # noqa: PLR2004
        return gettext("%(first)s and %(second)s") % {
            "first": names[0],
            "second": names[1],
        }
    return gettext("%(pairs)s, and %(last)s") % {
        "pairs": ", ".join(names[:-1]),
        "last": names[-1],
    }


def _format_multiple(value):
    if value is None:
        return ""
    return f"{float(value):.1f}".rstrip("0").rstrip(".")


def _editorial_label(candidate):
    """Subject wording safe to drop into an editorial headline."""
    label = candidate["subject_label"]
    if candidate["dimension"] in {"provider_keyword", "game_theme", "tag"} and (
        not label
        or len(label) > _MAX_EDITORIAL_LABEL
        or _NEUTRAL_LABEL_RE.search(label)
    ):
        return None
    return label


def _is_preference_shift(candidate, config):
    share = candidate.get("share")
    baseline = candidate.get("baseline_share")
    return (
        share is not None
        and baseline is not None
        and share > baseline
        and candidate.get("modifiers", {}).get("share_deviation", 0.0)
        >= config["preference_shift_deviation"]
    )


def _choose_templates(candidate, config=None):
    config = TREND_CONFIG if config is None else config
    dimension = candidate["dimension"]
    family = candidate.get("family")
    share = candidate.get("share")
    base_share = candidate.get("baseline_share")
    sparse = bool(candidate.get("_sparse"))
    takeover = (
        share is not None and share >= config["takeover_share"] and not sparse
    )
    shift = _is_preference_shift(candidate, config) and not sparse
    multiple = candidate.get("_multiple")
    surge = multiple is not None and multiple >= config["surge_multiple"]
    editorial = _editorial_label(candidate)
    cross_media = len(candidate["media_types"]) >= 2  # noqa: PLR2004
    returning = candidate.get("_returning_eligible")
    stats = candidate.get("_contributor_stats") or _contributor_stats(candidate, config)
    meaningful_count = stats["meaningfulCount"]
    primary_kind = candidate.get("primary_kind")
    # A creator surge measured in distinct content (127 videos in a month)
    # is stronger evidence than the duration multiple or than naming the
    # three longest pieces, so it gets its own subtitle and card evidence.
    creator_count_case = (
        dimension in config.get("activity_count_dimensions", ())
        and candidate["mode"] == "timed"
        and meaningful_count >= 2  # noqa: PLR2004
        and float(candidate.get("activity_count_surprise") or 0.0) >= 1.0
    )

    if dimension == "diversity":
        headline_template = "diversity"
    elif dimension == "focus":
        headline_template = "focus_subject"
    elif dimension == "title" and sparse:
        headline_template = "interest_subject"
    elif dimension == "title":
        if returning:
            headline_template = "title_returning"
        elif takeover:
            headline_template = "title_takes_over"
        elif (
            primary_kind in {"tv", "anime"}
            and candidate.get("count", 0) >= config["binge_min_episodes"]
        ):
            headline_template = "title_binge"
        elif family == "personal_record":
            headline_template = "title_new_high"
        elif candidate.get("_first_in_range"):
            headline_template = "title_discovering"
        else:
            headline_template = "title_month"
    elif dimension == "media_type":
        headline_template = "media_type_surge" if surge else "month_for_phrase"
    elif dimension in {
        "genre",
        "provider_keyword",
        "game_theme",
        "franchise",
        "title_term",
    }:
        pattern = (candidate.get("_temporal") or {}).get("pattern")
        if editorial is None:
            headline_template = "neutral"
        elif returning and candidate.get("_inactive_days"):
            headline_template = "returning_phrase"
        elif pattern == "seasonal":
            headline_template = "interest_seasonal"
        elif pattern == "emerging":
            headline_template = "interest_emerging"
        elif pattern == "sustained":
            headline_template = "interest_sustained"
        elif shift or pattern == "transition":
            headline_template = "interest_shift"
        elif family == "personal_record":
            headline_template = "interest_new_high"
        elif cross_media or surge:
            headline_template = "interest_month"
        elif dimension in {"game_theme", "franchise", "title_term"}:
            headline_template = "interest_phrase_subject"
        elif dimension == "provider_keyword":
            headline_template = "interest_subject"
        elif takeover:
            headline_template = "interest_shift"
        else:
            headline_template = "interest_month"
    elif dimension in {"artist", "author", "channel"} and returning:
        headline_template = "returning_phrase"
    elif dimension in {
        "decade",
        "country",
        "language",
        "studio",
        "platform",
        "tag",
        "album",
        "artist",
        "author",
        "channel",
    }:
        headline_template = "neutral_subject" if editorial is not None else "neutral"
    else:
        headline_template = "neutral"

    if dimension == "diversity":
        subtitle_template = "diversity"
    elif dimension == "focus":
        subtitle_template = "focus_amount"
    elif dimension == "title" and sparse:
        subtitle_template = "title_recorded"
    elif dimension == "title":
        if returning and candidate.get("_inactive_days"):
            subtitle_template = "returning_phrase"
        elif (
            primary_kind in {"tv", "anime"}
            and candidate.get("count", 0) >= 2  # noqa: PLR2004
            and candidate.get("unit") == "episodes"
        ):
            subtitle_template = (
                "title_episodes_share" if share is not None else "title_episodes"
            )
        elif (
            primary_kind == "game" and candidate.get("count", 0) >= 2  # noqa: PLR2004
        ):
            subtitle_template = (
                "title_activity_share" if share is not None else "title_activity"
            )
        elif candidate["mode"] == "count":
            subtitle_template = (
                "title_count_share" if share is not None else "title_count"
            )
        elif share is not None:
            subtitle_template = "title_amount_share"
        else:
            subtitle_template = "title_amount"
    elif dimension in config["grouped_dimensions"]:
        if returning and candidate.get("_inactive_days"):
            subtitle_template = (
                "returning_grouped_led"
                if meaningful_count >= 2  # noqa: PLR2004
                and candidate.get("contributors")
                else "returning_phrase"
            )
        elif meaningful_count >= 2 and candidate.get("contributors"):  # noqa: PLR2004
            temporal_pattern = (candidate.get("_temporal") or {}).get("pattern")
            if temporal_pattern in {"emerging", "sustained", "seasonal"}:
                subtitle_template = f"temporal_{temporal_pattern}_led"
            elif takeover and share is not None:
                subtitle_template = "share_led"
            elif dimension in {"provider_keyword", "game_theme"}:
                if (
                    shift
                    and share is not None
                    and share >= PREFERENCE_SHIFT_THEME_SHARE
                ):
                    if base_share is None or base_share <= 0:
                        subtitle_template = "preference_shift_zero_led"
                    elif base_share < SMALL_SHARE:
                        subtitle_template = "preference_shift_small_led"
                    else:
                        subtitle_template = "preference_shift_led"
                elif cross_media:
                    subtitle_template = "titles_featuring_cross"
                else:
                    subtitle_template = "titles_featuring"
            elif shift and share is not None:
                if base_share is None or base_share <= 0:
                    subtitle_template = "preference_shift_zero_led"
                elif base_share < SMALL_SHARE:
                    subtitle_template = "preference_shift_small_led"
                else:
                    subtitle_template = "preference_shift_led"
            elif creator_count_case:
                subtitle_template = "creator_count_led"
            elif cross_media and surge:
                subtitle_template = "cross_media_surge"
            elif candidate["mode"] == "count":
                subtitle_template = "count_titles_led"
            elif surge:
                subtitle_template = "surge_multiple_phrase"
            else:
                subtitle_template = "duration_titles_led"
        elif candidate["mode"] == "count":
            subtitle_template = "count_titles"
        elif surge and multiple is not None:
            subtitle_template = "surge_multiple_phrase"
        else:
            subtitle_template = "grouped_amount"
    elif dimension == "media_type":
        if surge and multiple is not None:
            subtitle_template = "media_type_surge"
        elif candidate["mode"] == "count":
            subtitle_template = "count_amount"
        else:
            subtitle_template = "media_type_amount"
    else:
        subtitle_template = "grouped_amount"

    card_title_template = {
        "title": "subject",
        "provider_keyword": "subject",
        "game_theme": "subject_phrase",
        "franchise": "subject",
        "title_term": "subject_phrase",
        "genre": "subject_phrase",
        "media_type": "subject_phrase",
        "decade": "the_subject",
        "country": "from_subject",
        "language": "in_subject",
        "studio": "by_subject",
        "artist": "by_subject",
        "author": "by_subject",
        "platform": "on_subject",
        "album": "subject",
        "channel": "subject",
        "tag": "subject",
        "focus": "subject",
        "diversity": "diversity_title",
    }.get(dimension, "subject")
    if dimension == "title":
        if (
            primary_kind in {"tv", "anime"}
            and candidate.get("count", 0) >= 2  # noqa: PLR2004
            and candidate.get("unit") == "episodes"
        ):
            card_subtitle_template = "episodes_watched"
        elif candidate["mode"] == "count":
            card_subtitle_template = "count_compact"
        elif (takeover and share is not None) or (
            share is not None and share >= TITLE_CARD_SHARE_HIGHLIGHT
        ):
            card_subtitle_template = "share_scope"
        elif candidate.get("minutes"):
            card_subtitle_template = "duration_compact"
        else:
            card_subtitle_template = "share_scope"
    elif dimension in config["grouped_dimensions"]:
        if takeover and share is not None:
            card_subtitle_template = "share_scope"
        elif shift and share is not None:
            if base_share is None or base_share <= 0:
                card_subtitle_template = "share_scope_vs_none"
            elif base_share < SMALL_SHARE:
                card_subtitle_template = "share_scope_vs_under_one"
            else:
                card_subtitle_template = "share_scope_vs_usual"
        elif creator_count_case:
            card_subtitle_template = "titles_duration"
        elif (cross_media and surge) or (surge and multiple is not None):
            card_subtitle_template = "multiple"
        elif meaningful_count >= 2 or len(candidate["contributors"]) > 1:  # noqa: PLR2004
            card_subtitle_template = "titles_duration"
        elif share is not None:
            card_subtitle_template = "share_scope"
        else:
            card_subtitle_template = "duration_compact"
    elif dimension == "media_type":
        card_subtitle_template = (
            "multiple" if surge and multiple is not None else "titles_duration"
        )
    elif dimension == "diversity":
        card_subtitle_template = "titles_only"
    else:
        card_subtitle_template = (
            "share_scope" if share is not None else "duration_compact"
        )
    return (
        headline_template,
        subtitle_template,
        card_title_template,
        card_subtitle_template,
    )


def _template_variables(candidate, period, periods, config=None):
    config = TREND_CONFIG if config is None else config
    stats = candidate.get("_contributor_stats") or _contributor_stats(candidate, config)
    meaningful = stats["meaningfulEntries"]
    ordered = meaningful or stats["entries"]
    top_titles = [entry["title"] for entry in ordered[:3] if entry.get("title")]
    share = candidate.get("share")
    baseline_share = candidate.get("baseline_share")
    return {
        "periodLabel": period_label(period, periods),
        "periodUnit": _period_unit_words(period["granularity"])[1],
        "periodUnitTitle": _period_unit_words(period["granularity"])[0],
        "subject": candidate["subject_label"],
        "dimension": candidate["dimension"],
        "scopeKind": candidate.get("scope_kind"),
        "primaryKind": candidate.get("primary_kind"),
        "mediaTypes": candidate["media_types"],
        "mode": candidate["mode"],
        "subjectSafe": _editorial_label(candidate) is not None,
        "durationMinutes": candidate["minutes"],
        "count": candidate["count"],
        "unit": candidate["unit"],
        "sharePct": round(share * 100) if share is not None else None,
        "baselineSharePct": (
            round(baseline_share * 100) if baseline_share is not None else None
        ),
        "share": share,
        "baselineShare": baseline_share,
        "multiple": candidate.get("_multiple"),
        "titleCount": len(candidate["contributors"]),
        "meaningfulTitleCount": stats["meaningfulCount"],
        "mediaTypeCount": len(candidate["media_types"]),
        "mediaTypeLabel": _media_scope_label(candidate),
        "contributors": top_titles,
        "inactiveDays": candidate.get("_inactive_days") or 0,
        "expectedHours": candidate.get("expected_hours"),
        "actualHours": candidate.get("actual_hours"),
        "baselineHours": candidate.get("baseline_hours"),
        "preferenceExcessHours": candidate.get("preference_excess_hours"),
        "historicalPrevalence": candidate.get("historical_prevalence"),
        "subjectSpecificity": candidate.get("subject_specificity"),
        "recordedSparse": bool(candidate.get("_sparse")),
        "playbackConfirmedShare": candidate.get("_playback_confirmed"),
        "inferredFromTitles": candidate["dimension"] == "title_term",
        "temporalPattern": (candidate.get("_temporal") or {}).get("pattern"),
        "activeMonths": (candidate.get("_temporal") or {}).get("activeMonths"),
        "seasonalYears": (candidate.get("_temporal") or {}).get("seasonalYears"),
        "observedMonths": (candidate.get("_temporal") or {}).get("observedMonths"),
    }


def _media_scope_label(candidate):
    kinds = candidate["media_types"]
    if candidate["dimension"] == "media_type" and candidate.get("scope_kind"):
        return app_tags.media_type_readable(candidate["scope_kind"])
    if len(kinds) == 1:
        return app_tags.media_type_readable(kinds[0])
    return gettext("media")


def _kind_label(kind):
    if not kind:
        return gettext("Titles")
    try:
        return app_tags.media_type_readable_plural(kind)
    except (KeyError, ValueError):
        return gettext("Titles")


def _media_group_noun(variables):
    kinds = variables.get("mediaTypes") or []
    if len(kinds) != 1:
        return gettext("Media")
    kind = kinds[0]
    return {
        "movie": gettext("Films"),
        "tv": gettext("TV Shows"),
        "anime": gettext("Anime"),
        "game": gettext("Games"),
        "boardgame": gettext("Board Games"),
        "music": gettext("Music"),
        "podcast": gettext("Podcasts"),
        "video": gettext("Videos"),
        "book": gettext("Books"),
        "comic": gettext("Comics"),
        "manga": gettext("Manga"),
    }.get(kind, gettext("Media"))


def _subject_phrase(variables):
    subject = variables.get("subject") or ""
    dimension = variables.get("dimension") or ""
    kinds = variables.get("mediaTypes") or []
    primary_kind = variables.get("primaryKind") or (kinds[0] if kinds else None)
    if dimension in {"title", "focus"}:
        return subject
    if dimension == "provider_keyword":
        if len(kinds) == 1:
            return gettext("%(media)s featuring %(subject)s") % {
                "media": _kind_label(kinds[0]),
                "subject": subject,
            }
        return gettext("Titles featuring %(subject)s") % {"subject": subject}
    if dimension == "game_theme":
        return gettext("%(subject)s games") % {"subject": subject}
    if dimension == "title_term":
        return gettext("Videos mentioning %(subject)s") % {"subject": subject}
    if dimension == "franchise":
        return gettext("%(media)s in the %(subject)s franchise") % {
            "media": _media_group_noun(variables),
            "subject": subject,
        }
    if dimension == "genre":
        if len(kinds) == 1:
            kind = kinds[0]
            templates = {
                "tv": gettext("%(subject)s series"),
                "anime": gettext("%(subject)s anime"),
                "movie": gettext("%(subject)s movies"),
                "game": gettext("%(subject)s games"),
                "book": gettext("%(subject)s books"),
                "comic": gettext("%(subject)s comics"),
                "manga": gettext("%(subject)s manga"),
                "boardgame": gettext("%(subject)s board games"),
            }
            return templates.get(kind, gettext("%(subject)s titles")) % {
                "subject": subject
            }
        return gettext("%(subject)s titles") % {"subject": subject}
    if dimension == "decade":
        media = _media_group_noun(variables)
        if media == gettext("Media"):
            return gettext("Media from the %(subject)s") % {"subject": subject}
        return gettext("%(media)s from the %(subject)s") % {
            "media": media,
            "subject": subject,
        }
    if dimension == "country":
        return gettext("%(media)s from %(subject)s") % {
            "media": _media_group_noun(variables),
            "subject": subject,
        }
    if dimension == "language":
        return gettext("%(media)s in %(subject)s") % {
            "media": _media_group_noun(variables),
            "subject": subject,
        }
    if dimension == "studio":
        return gettext("Titles produced by %(subject)s") % {"subject": subject}
    if dimension == "platform":
        return gettext("Games on %(subject)s") % {"subject": subject}
    if dimension == "artist":
        return gettext("Music by %(subject)s") % {"subject": subject}
    if dimension == "album":
        return gettext("The album %(subject)s") % {"subject": subject}
    if dimension == "author":
        return gettext("%(media)s by %(subject)s") % {
            "media": _media_group_noun(variables),
            "subject": subject,
        }
    if dimension == "channel":
        return gettext("Videos from %(subject)s") % {"subject": subject}
    if dimension == "tag":
        return gettext("Titles tagged %(subject)s") % {"subject": subject}
    if dimension == "media_type":
        return _kind_label(primary_kind)
    if dimension == "diversity":
        return gettext("A little of everything")
    return subject


def _sentence_subject(variables):
    dimension = variables.get("dimension") or ""
    if dimension in {
        "genre",
        "title",
        "provider_keyword",
    }:
        if dimension == "provider_keyword" and not variables.get("subjectSafe"):
            return _subject_phrase(variables)
        return variables.get("subject") or ""
    return _subject_phrase(variables)


def _activity_scope_label(variables, compact=False):
    kinds = variables.get("mediaTypes") or []
    kind = variables.get("primaryKind") or (kinds[0] if kinds else None)
    if len(kinds) > 1 and kind is None:
        return gettext("media") if compact else gettext("media activity")
    # A cross-media observation spans more than one medium.
    if len(kinds) > 1 and variables.get("dimension") != "media_type":
        return gettext("media") if compact else gettext("media activity")
    if compact:
        return {
            "tv": gettext("TV viewing"),
            "anime": gettext("anime viewing"),
            "movie": gettext("movie viewing"),
            "game": gettext("gaming time"),
            "boardgame": gettext("board game time"),
            "music": gettext("music"),
            "podcast": gettext("podcasts"),
            "video": gettext("video"),
            "book": gettext("reading"),
            "comic": gettext("reading"),
            "manga": gettext("reading"),
        }.get(kind, gettext("media"))
    return {
        "tv": gettext("television viewing"),
        "anime": gettext("anime viewing"),
        "movie": gettext("movie viewing"),
        "game": gettext("gaming time"),
        "boardgame": gettext("board game time"),
        "music": gettext("music listening"),
        "podcast": gettext("podcast listening"),
        "video": gettext("video viewing"),
        "book": gettext("reading"),
        "comic": gettext("reading"),
        "manga": gettext("reading"),
    }.get(kind, gettext("media activity"))


def _activity_verb(variables):
    kinds = variables.get("mediaTypes") or []
    kind = variables.get("primaryKind") or (kinds[0] if kinds else None)
    if len(kinds) > 1 and variables.get("dimension") != "media_type":
        return gettext("consuming")
    return {
        "tv": gettext("watching"),
        "anime": gettext("watching"),
        "movie": gettext("watching"),
        "video": gettext("watching"),
        "game": gettext("playing"),
        "boardgame": gettext("playing"),
        "music": gettext("listening to"),
        "podcast": gettext("listening to"),
        "book": gettext("reading"),
        "comic": gettext("reading"),
        "manga": gettext("reading"),
    }.get(kind, gettext("spending time with"))


def _activity_past_verb(variables):
    kind = variables.get("primaryKind") or ((variables.get("mediaTypes") or [None])[0])
    if kind in {"book", "comic", "manga"}:
        return pgettext("statistics outcome", "read")
    if kind in {"boardgame", "game"}:
        return pgettext("statistics outcome", "played")
    return gettext("logged")


def _titles_phrase(variables):
    count = int(variables.get("titleCount") or 0)
    kinds = variables.get("mediaTypes") or []
    if len(kinds) == 1:
        kind = kinds[0]
        mapping = {
            "movie": lambda: ngettext("%(count)s movie", "%(count)s movies", count),
            "tv": lambda: ngettext("%(count)s show", "%(count)s shows", count),
            "anime": lambda: ngettext("%(count)s anime", "%(count)s anime", count),
            "game": lambda: ngettext("%(count)s game", "%(count)s games", count),
            "boardgame": lambda: ngettext("%(count)s board game", "%(count)s board games", count),
            "music": lambda: ngettext("%(count)s track", "%(count)s tracks", count),
            "podcast": lambda: npgettext("podcast", "%(count)s show", "%(count)s shows", count),
            "video": lambda: ngettext("%(count)s video", "%(count)s videos", count),
            "book": lambda: ngettext("%(count)s book", "%(count)s books", count),
            "comic": lambda: ngettext("%(count)s comic", "%(count)s comics", count),
            "manga": lambda: ngettext("%(count)s manga", "%(count)s manga", count),
        }.get(kind)
        if mapping:
            return mapping() % {"count": count}
    return ngettext("%(count)s title", "%(count)s titles", count) % {"count": count}


def _amount_text(variables, duration_format):
    minutes = float(variables.get("durationMinutes") or 0)
    count_phrase = _format_count_phrase(
        variables.get("count") or 0,
        variables.get("unit") or "plays",
        variables.get("primaryKind"),
    )
    if variables.get("mode") == "count":
        return count_phrase
    if minutes > 0:
        return format_statistics_duration(minutes, duration_format)
    return count_phrase


def _capitalise_first(text):
    return text[:1].upper() + text[1:] if text else text


def format_observation_text(observation, duration_format="hours_minutes"):
    """Fill headline/subtitle/card text from stored structured evidence."""
    variables = observation.get("variables") or {}
    period_label_text = (
        variables.get("periodLabel") or observation.get("periodId") or ""
    )
    headline_template = observation.get("headlineTemplate") or "month_for"
    subtitle_template = observation.get("subtitleTemplate") or "grouped_amount"
    card_title_template = observation.get("cardTitleTemplate") or "subject"
    card_subtitle_template = (
        observation.get("cardSubtitleTemplate") or "duration_compact"
    )
    subject = variables.get("subject") or ""
    period_unit = variables.get("periodUnit") or "month"
    period_unit_title = variables.get("periodUnitTitle") or gettext("Month")
    count_phrase = _format_count_phrase(
        variables.get("count") or 0,
        variables.get("unit") or "plays",
        variables.get("primaryKind"),
    )
    amount = _amount_text(variables, duration_format)
    multiple = _format_multiple(variables.get("multiple"))
    contributors = _join_names(variables.get("contributors") or [])
    inactive = _format_inactive_phrase(variables.get("inactiveDays") or 0)
    share_pct = variables.get("sharePct")
    baseline_share_raw = variables.get("baselineShare")
    baseline_share_pct = variables.get("baselineSharePct")
    media_label = variables.get("mediaTypeLabel") or gettext("media")
    title_count = int(variables.get("titleCount") or 0)
    media_type_count = int(variables.get("mediaTypeCount") or 0)
    subject_phrase = _subject_phrase(variables)
    sentence_subject = _sentence_subject(variables)
    scope = _activity_scope_label(variables)
    scope_compact = _activity_scope_label(variables, compact=True)
    verb = _activity_verb(variables)
    past_verb = _activity_past_verb(variables)
    titles_phrase = _titles_phrase(variables)
    distinct_titles_phrase = ngettext(
        "%(count)s distinct title",
        "%(count)s distinct titles",
        title_count,
    ) % {"count": title_count}

    if observation.get("empty"):
        observation["headline"] = (
            f"{period_label_text}: {gettext('Nothing tracked')}"
            if period_label_text
            else gettext("Nothing tracked")
        )
        observation["subtitle"] = gettext("No activity was recorded in this period.")
        observation["cardTitle"] = ""
        observation["cardSubtitle"] = ""
        return observation

    headlines = {
        "month_for": gettext("%(period)s: A %(unit_title)s for %(subject)s"),
        "month_for_phrase": gettext(
            "%(period)s: A %(unit_title)s for %(subjectPhrase)s"
        ),
        "title_takes_over": gettext("%(period)s: %(subject)s Takes Over"),
        "title_binge": gettext("%(period)s: The %(subject)s Binge"),
        "title_new_high": gettext(
            "%(period)s: A New High for %(subject)s in This Range"
        ),
        "title_returning": gettext("%(period)s: Back to %(subject)s"),
        "title_discovering": gettext("%(period)s: Discovering %(subject)s"),
        "title_month": gettext("%(period)s: A %(unit_title)s for %(subject)s"),
        "media_type_surge": gettext("%(period)s: More %(subjectPhrase)s Than Usual"),
        "interest_shift": gettext("%(period)s: A Shift Toward %(subject)s"),
        "interest_emerging": gettext("%(period)s: A Growing Interest in %(subject)s"),
        "interest_seasonal": gettext("%(period)s: A Seasonal Interest in %(subject)s"),
        "interest_sustained": gettext("%(period)s: A Steady Interest in %(subject)s"),
        "interest_new_high": gettext(
            "%(period)s: A New High for %(subject)s in This Range"
        ),
        "interest_month": gettext("%(period)s: A %(unit_title)s of %(subject)s"),
        "interest_subject": gettext("%(period)s: %(subject)s"),
        "interest_phrase_subject": gettext("%(period)s: %(subjectPhrase)s"),
        "neutral_subject": gettext("%(period)s: %(subjectPhrase)s"),
        "neutral": gettext("%(period)s: What Stood Out"),
        "returning_phrase": gettext("%(period)s: Back to %(subjectPhrase)s"),
        "diversity": gettext("%(period)s: A Little of Everything"),
        "focus_subject": gettext("%(period)s: %(subject)s"),
    }
    headline_format = headlines.get(headline_template, headlines["month_for"])
    headline_subject = subject
    if headline_template == "title_binge":
        # The template supplies its own article; a title that already
        # begins with one must not double it ("The The Last of Us Binge").
        headline_subject = re.sub(r"^The\s+", "", subject, flags=re.IGNORECASE)
    observation["headline"] = headline_format % {
        "period": period_label_text,
        "unit_title": period_unit_title,
        "subject": _capitalise_first(headline_subject),
        "subjectPhrase": subject_phrase,
    }

    subtitles = {
        "title_activity_share": gettext(
            "You spent %(amount)s %(verb)s %(subject)s across %(countPhrase)s, "
            "accounting for %(share)s%% of your %(scope)s."
        ),
        "title_activity": gettext(
            "You spent %(amount)s %(verb)s %(subject)s across %(countPhrase)s."
        ),
        "title_episodes_share": gettext(
            "You watched %(countPhrase)s of %(subject)s, accounting for "
            "%(share)s%% of your %(scope)s."
        ),
        "title_episodes": gettext("You watched %(countPhrase)s of %(subject)s."),
        "title_amount_share": gettext(
            "You spent %(amount)s %(verb)s %(subject)s, accounting for "
            "%(share)s%% of your %(scope)s."
        ),
        "title_amount": gettext("You spent %(amount)s %(verb)s %(subject)s."),
        "title_count_share": gettext(
            "You %(pastVerb)s %(amount)s of %(subject)s, accounting for "
            "%(share)s%% of your %(scope)s."
        ),
        "title_count": gettext("You %(pastVerb)s %(amount)s of %(subject)s."),
        "returning_phrase": gettext(
            "After %(inactive)s away, you returned to %(subjectPhrase)s for %(amount)s."
        ),
        "returning_grouped_led": gettext(
            "After %(inactive)s away, you returned to %(subjectPhrase)s for %(amount)s, "
            "led by %(contributors)s."
        ),
        "titles_featuring": gettext(
            "You spent %(amount)s %(verb)s %(titlesPhrase)s featuring %(subject)s, "
            "including %(contributors)s."
        ),
        "titles_featuring_cross": gettext(
            "You spent %(amount)s across %(titlesPhrase)s featuring %(subject)s, "
            "including %(contributors)s."
        ),
        "share_led": gettext(
            "%(sentenceSubject)s accounted for %(share)s%% of your %(scope)s, led by "
            "%(contributors)s."
        ),
        "title_recorded": gettext("%(amount)s of recorded %(scope)s."),
        "temporal_emerging_led": gettext(
            "Your time with %(subjectPhrase)s grew through the %(periodUnit)s: "
            "%(amount)s in all, led by %(contributors)s."
        ),
        "temporal_seasonal_led": gettext(
            "%(subjectPhrase)s came back around the same time of year in "
            "%(seasonalYears)s, %(amount)s this %(periodUnit)s, led by "
            "%(contributors)s."
        ),
        "temporal_sustained_led": gettext(
            "You spent time with %(subjectPhrase)s in %(activeMonths)s of "
            "%(observedMonths)s recorded months, %(amount)s in all, led by "
            "%(contributors)s."
        ),
        "preference_shift_led": gettext(
            "%(sentenceSubject)s accounted for %(share)s%% of your %(scope)s, "
            "compared with your usual %(baseline)s%%, led by %(contributors)s."
        ),
        "preference_shift_zero_led": gettext(
            "%(sentenceSubject)s accounted for %(share)s%% of your %(scope)s, "
            "compared with almost none in a typical %(periodUnit)s, led by "
            "%(contributors)s."
        ),
        "preference_shift_small_led": gettext(
            "%(sentenceSubject)s accounted for %(share)s%% of your %(scope)s, "
            "compared with less than 1%% usually, led by %(contributors)s."
        ),
        "duration_titles_led": gettext(
            "You spent %(amount)s on %(subjectPhrase)s across %(titlesPhrase)s, led "
            "by %(contributors)s."
        ),
        "creator_count_led": gettext(
            "You spent %(amount)s on %(titlesPhrase)s from %(subject)s."
        ),
        "count_titles_led": gettext(
            "You logged %(amount)s of %(subjectPhrase)s across %(titlesPhrase)s, led "
            "by %(contributors)s."
        ),
        "count_titles": gettext(
            "You logged %(amount)s of %(subjectPhrase)s across %(titlesPhrase)s."
        ),
        "grouped_amount": gettext(
            "You spent %(amount)s on %(subjectPhrase)s across %(titlesPhrase)s."
        ),
        "cross_media_surge": gettext(
            "You spent %(amount)s consuming %(subject)s across %(titlesPhrase)s, "
            "%(multiple)s times your typical %(periodUnit)s amount."
        ),
        "surge_multiple_phrase": gettext(
            "You spent %(amount)s on %(subjectPhrase)s, %(multiple)s times your "
            "typical %(periodUnit)s amount."
        ),
        "surge_multiple": gettext(
            "You spent %(amount)s with %(subject)s, %(multiple)s times your typical "
            "%(periodUnit)s amount."
        ),
        "media_type_surge": gettext(
            "You spent %(amount)s on %(subjectPhrase)s, %(multiple)s times your "
            "typical %(periodUnit)s amount."
        ),
        "media_type_amount": gettext(
            "You spent %(amount)s on %(subjectPhrase)s across %(titlesPhrase)s."
        ),
        "diversity": gettext("%(distinctTitlesPhrase)s this %(periodUnit)s."),
        "focus_amount": gettext("You spent %(amount)s on %(subject)s."),
        "count_amount": gettext("You logged %(amount)s of %(subjectPhrase)s."),
    }
    template = subtitles.get(subtitle_template)
    values = {
        "amount": amount,
        "duration": amount,
        "subject": subject,
        "subjectPhrase": subject_phrase,
        "sentenceSubject": _capitalise_first(sentence_subject),
        "verb": verb,
        "pastVerb": past_verb,
        "multiple": multiple,
        "unit": period_unit,
        "periodUnit": period_unit,
        "scope": scope,
        "scopeCompact": scope_compact,
        "share": share_pct if share_pct is not None else 0,
        "baseline": (baseline_share_pct if baseline_share_pct is not None else 0),
        "media": media_label,
        "contributors": contributors,
        "count": count_phrase,
        "countPhrase": count_phrase,
        "titlesPhrase": titles_phrase,
        "distinctTitlesPhrase": distinct_titles_phrase,
        "titleCount": title_count,
        "inactive": inactive,
        "activeMonths": variables.get("activeMonths") or 0,
        "seasonalYears": ngettext(
            "%(count)s year", "%(count)s years", variables.get("seasonalYears") or 0
        )
        % {"count": variables.get("seasonalYears") or 0},
        "observedMonths": variables.get("observedMonths") or 0,
        "media_count": media_type_count,
        "titles": titles_phrase,
    }
    if template is not None:
        try:
            observation["subtitle"] = template % values
        except (KeyError, TypeError, ValueError):
            observation["subtitle"] = ""
    else:
        observation["subtitle"] = (
            gettext(
                "You spent %(amount)s on %(subjectPhrase)s across %(titlesPhrase)s."
            )
            % values
        )

    card_titles = {
        "subject": subject,
        "subject_phrase": subject_phrase,
        "the_subject": gettext("The %(subject)s") % {"subject": subject},
        "from_subject": gettext("From %(subject)s") % {"subject": subject},
        "in_subject": gettext("In %(subject)s") % {"subject": subject},
        "by_subject": gettext("By %(subject)s") % {"subject": subject},
        "on_subject": gettext("On %(subject)s") % {"subject": subject},
        "diversity_title": gettext("A Little of Everything"),
    }
    observation["cardTitle"] = _capitalise_first(
        card_titles.get(card_title_template, subject)
    )

    card_subtitles = {
        "share_scope": gettext("%(share)s%% of %(scopeCompact)s") % values,
        "share_scope_vs_usual": gettext(
            "%(share)s%% of %(scopeCompact)s · Usually %(baseline)s%%"
        )
        % values,
        "share_scope_vs_none": gettext("%(share)s%% of %(scopeCompact)s · Usually none")
        % values,
        "share_scope_vs_under_one": gettext(
            "%(share)s%% of %(scopeCompact)s · Usually <1%%"
        )
        % values,
        "episodes_watched": gettext("%(countPhrase)s watched") % values,
        "count_compact": amount,
        "duration_compact": amount,
        "titles_duration": gettext("%(titlesPhrase)s · %(amount)s") % values,
        "titles_only": titles_phrase,
        "multiple": gettext("%(multiple)s× typical consumption") % values,  # noqa: RUF001
        "titles": titles_phrase,
    }
    observation["cardSubtitle"] = card_subtitles.get(card_subtitle_template, amount)
    del baseline_share_raw
    return observation


# --- Publishing ---------------------------------------------------------------


def _public_contributor(contrib, enriched):
    row = enriched.get(contrib["key"]) or {}
    if not row.get("href") and row.get("_url_item"):
        row["href"] = app_tags.media_url(row["_url_item"])
    minutes = float(contrib["minutes"])
    if contrib["kind"] in READING_KINDS:
        count = round(contrib["units"])
        count_minutes = minutes
    elif contrib["kind"] == "boardgame":
        count = round(contrib["count"])
        count_minutes = minutes
    else:
        count = round(contrib["count"])
        count_minutes = minutes
    return {
        "key": contrib["key"],
        "kind": contrib["kind"],
        "typeLabel": app_tags.media_type_readable(contrib["kind"]),
        "title": row.get("title") or contrib["title"],
        "image": row.get("image") or "",
        "landscape": row.get("landscape") or "",
        "href": row.get("href") or "",
        "artItemId": row.get("artItemId"),
        "minutes": count_minutes,
        "count": count,
        "unit": _contributor_unit(contrib["kind"]),
    }


def _public_representative(representative):
    if not representative:
        return None
    return {
        "key": representative["key"],
        "kind": representative["kind"],
        "typeLabel": app_tags.media_type_readable(representative["kind"]),
        "title": representative["title"],
        "image": representative["image"],
        "landscape": representative.get("landscape") or "",
        "href": representative["href"],
        "artItemId": representative.get("artItemId"),
        "minutes": representative["minutes"],
        "count": round(representative["count"]),
        "unit": representative["unit"],
    }


def _publish_observation(
    candidate,
    period,
    periods,
    enriched,
    artwork_rows,
    *,
    config=None,
):
    config = TREND_CONFIG if config is None else config
    representative = candidate.get("_representative")
    if representative and not representative.get("href"):
        row = enriched.get(representative["key"]) or {}
        if row.get("_url_item"):
            representative = {
                **representative,
                "href": app_tags.media_url(row["_url_item"]),
            }
            candidate["_representative"] = representative
    contributors = [
        _public_contributor(contrib, enriched)
        for contrib in candidate["contributors"][: config["published_contributors"]]
    ]
    artwork_candidates = [
        {
            "key": row["key"],
            "kind": row["kind"],
            "title": row["title"],
            "image": row["image"],
            "landscape": row.get("landscape") or "",
            "href": row["href"],
            "artItemId": row.get("artItemId"),
        }
        for row in contributors
        if row["image"] or row["href"]
    ]
    for row in contributors:
        if row.get("artItemId"):
            artwork_rows.append((row, row["kind"]))
    representative_row = _public_representative(candidate.get("_representative"))
    if representative_row and representative_row.get("artItemId"):
        artwork_rows.append((representative_row, representative_row["kind"]))
    baseline_amount = candidate.get("baseline_amount") or 0.0
    baseline_hours = candidate.get("baseline_hours") or 0.0
    multiple = None
    if (
        baseline_amount > 0
        and candidate["amount"] > 0
        and baseline_hours >= config["multiple_min_baseline_hours"]
    ):
        multiple = candidate["amount"] / baseline_amount
    candidate["_multiple"] = multiple
    (
        headline_template,
        subtitle_template,
        card_title_template,
        card_subtitle_template,
    ) = _choose_templates(candidate, config)
    variables = _template_variables(candidate, period, periods, config)
    variables["multiple"] = round(multiple, 3) if multiple is not None else None
    stats = candidate.get("_contributor_stats") or {}
    observation = {
        "periodId": period["id"],
        "periodIndex": period["index"],
        "granularity": period["granularity"],
        "start": period["start"].isoformat(),
        "end": period["end"].isoformat(),
        "elapsedDays": period["elapsed_days"],
        "periodLabel": variables["periodLabel"],
        "empty": False,
        "family": candidate["family"],
        "observationType": candidate["family"],
        "dimension": candidate["dimension"],
        "subjectKey": candidate["subject_key"],
        "subjectLabel": candidate["subject_label"],
        "score": candidate["score"],
        "absoluteScore": candidate.get(
            "absolute_score", candidate.get("base_score", 0)
        ),
        "preferenceScore": candidate.get("preference_score", 0),
        "scoringMode": candidate.get("scoring_mode", "absolute"),
        "confidence": candidate["confidence"],
        "modifiers": candidate["modifiers"],
        "scoringFactors": candidate.get("scoring_factors") or {},
        "amount": {
            "minutes": candidate["minutes"],
            "count": candidate["count"],
            "unit": candidate["unit"],
            "mode": candidate["mode"],
            "amount": candidate["amount"],
        },
        "baseline": {
            "medianAmount": baseline_amount,
            "baselineShare": candidate.get("baseline_share"),
            "share": candidate.get("share"),
            "expectedAmount": candidate.get("expected_amount"),
            "expectedHours": candidate.get("expected_hours"),
            "preferenceExcessHours": candidate.get("preference_excess_hours"),
            "multiple": round(multiple, 3) if multiple is not None else None,
            "excessEquivHours": candidate.get("excess_equiv_hours"),
            "previousAmount": None,
        },
        "mediaTypes": candidate["media_types"],
        "contributors": contributors,
        "contributorSignificance": [
            {
                "title": entry["title"],
                "key": entry["key"],
                "share": round(entry["share"], 4),
                "meaningful": bool(entry["meaningful"]),
                "amount": round(entry["amount"], 3),
            }
            for entry in (stats.get("entries") or [])[
                : config["published_contributors"]
            ]
        ],
        "representative": representative_row,
        "artworkCandidates": artwork_candidates,
        "headlineTemplate": headline_template,
        "subtitleTemplate": subtitle_template,
        "cardTitleTemplate": card_title_template,
        "cardSubtitleTemplate": card_subtitle_template,
        "variables": variables,
        "headline": "",
        "subtitle": "",
        "cardTitle": "",
        "cardSubtitle": "",
    }
    format_observation_text(observation)
    return observation


def _empty_observation(period, periods):
    variables = {
        "periodLabel": period_label(period, periods),
        "periodUnit": _period_unit_words(period["granularity"])[1],
        "periodUnitTitle": _period_unit_words(period["granularity"])[0],
        "subject": "",
        "dimension": "empty",
        "scopeKind": None,
        "primaryKind": None,
        "mediaTypes": [],
        "mode": "timed",
        "subjectSafe": False,
        "durationMinutes": 0,
        "count": 0,
        "unit": "plays",
        "sharePct": None,
        "baselineSharePct": None,
        "share": None,
        "baselineShare": None,
        "multiple": None,
        "titleCount": 0,
        "meaningfulTitleCount": 0,
        "mediaTypeCount": 0,
        "mediaTypeLabel": gettext("media"),
        "contributors": [],
        "inactiveDays": 0,
    }
    observation = {
        "periodId": period["id"],
        "periodIndex": period["index"],
        "granularity": period["granularity"],
        "start": period["start"].isoformat(),
        "end": period["end"].isoformat(),
        "elapsedDays": period["elapsed_days"],
        "periodLabel": variables["periodLabel"],
        "empty": True,
        "family": "empty",
        "observationType": "empty",
        "dimension": "empty",
        "subjectKey": "",
        "subjectLabel": "",
        "score": 0,
        "absoluteScore": 0,
        "preferenceScore": 0,
        "scoringMode": "absolute",
        "confidence": 0,
        "modifiers": {},
        "scoringFactors": {},
        "amount": {
            "minutes": 0,
            "count": 0,
            "unit": "plays",
            "mode": "timed",
            "amount": 0,
        },
        "baseline": {
            "medianAmount": 0,
            "baselineShare": None,
            "share": None,
            "expectedAmount": None,
            "expectedHours": None,
            "preferenceExcessHours": 0,
            "multiple": None,
            "excessEquivHours": 0,
            "previousAmount": None,
        },
        "mediaTypes": [],
        "contributors": [],
        "contributorSignificance": [],
        "representative": None,
        "artworkCandidates": [],
        "headlineTemplate": "empty",
        "subtitleTemplate": "empty",
        "cardTitleTemplate": "empty",
        "cardSubtitleTemplate": "empty",
        "variables": variables,
        "headline": "",
        "subtitle": "",
        "cardTitle": "",
        "cardSubtitle": "",
    }
    format_observation_text(observation)
    return observation


def _multiple_for_candidate(candidate, config):
    baseline_amount = candidate.get("baseline_amount") or 0.0
    baseline_hours = candidate.get("baseline_hours") or 0.0
    if (
        baseline_amount > 0
        and candidate["amount"] > 0
        and baseline_hours >= config["multiple_min_baseline_hours"]
    ):
        return candidate["amount"] / baseline_amount
    return None


def _build_media_story_pipeline(
    periods,
    period_buckets,
    enriched,
    *,
    coverage_table=None,
    diagnostics=False,
    duration_format="hours_minutes",
    config=None,
    resolve_artwork=True,
):
    config = _merge_config(config) if config is not None else TREND_CONFIG
    subjects = _generate_subjects(periods, period_buckets, enriched)
    candidates_by_period = _build_candidates(
        periods,
        period_buckets,
        subjects,
        enriched,
        coverage_table=coverage_table,
        config=config,
    )
    for period_candidates in candidates_by_period:
        for candidate in period_candidates:
            series = candidate.get("_series_amounts") or []
            _classify_family(candidate, periods, series, config)
            index = candidate["period_index"]
            candidate["_previous_amount"] = (
                series[index - 1] if index > 0 and index - 1 < len(series) else None
            )
            candidate["_multiple"] = _multiple_for_candidate(candidate, config)

    kinds_present = [
        kind
        for kind in MEDIA_TYPE_HOURS_ORDER
        if any(
            bucket["minutes_by_type"].get(kind)
            or bucket["units_by_type"].get(kind)
            or bucket["plays_by_type"].get(kind)
            for bucket in period_buckets
        )
    ]

    def scope_candidates(scope):
        if scope == "all":
            return candidates_by_period
        return [
            [
                candidate
                for candidate in period_candidates
                if candidate["media_types"] == [scope]
            ]
            for period_candidates in candidates_by_period
        ]

    by_scope = {}
    assigned_by_scope = {}
    artwork_rows = []
    for scope in ["all", *kinds_present]:
        assigned = _select_observations(
            periods,
            scope_candidates(scope),
            enriched,
            scope=scope,
            config=config,
            diagnostics=diagnostics,
        )
        assigned_by_scope[scope] = assigned
        observations = []
        for period in periods:
            candidate = assigned.get(period["index"])
            if candidate is None:
                observations.append(_empty_observation(period, periods))
                continue
            observation = _publish_observation(
                candidate,
                period,
                periods,
                enriched,
                artwork_rows,
                config=config,
            )
            observation["baseline"]["previousAmount"] = candidate.get(
                "_previous_amount"
            )
            format_observation_text(observation, duration_format)
            observations.append(observation)
        by_scope[scope] = observations

    if resolve_artwork and artwork_rows:
        entries = [
            (row, {"item": {"id": row["artItemId"]}, "media_type": row["kind"]})
            for row, _kind in artwork_rows
            if row.get("artItemId")
        ]
        for batch in _batches(entries):
            attach_list_art([{"entries": [entry for _row, entry in batch]}])
        for row, entry in entries:
            if entry.get("landscape"):
                row["landscape"] = app_tags.image_url(entry["landscape"])
        for observations in by_scope.values():
            for observation in observations:
                by_key = {
                    row["key"]: row for row in observation.get("contributors") or []
                }
                for candidate_row in observation.get("artworkCandidates") or []:
                    match = by_key.get(candidate_row["key"])
                    if match:
                        candidate_row["landscape"] = match.get("landscape") or ""

    story = {
        "granularity": periods[0]["granularity"] if periods else "month",
        "periods": [
            {
                "id": period["id"],
                "granularity": period["granularity"],
                "start": period["start"].isoformat(),
                "end": period["end"].isoformat(),
                "elapsedDays": period["elapsed_days"],
                "label": period_label(period, periods),
            }
            for period in periods
        ],
        "byScope": by_scope,
    }
    if diagnostics:
        story["diagnostics"] = _diagnostics(
            candidates_by_period,
            by_scope,
            assigned_by_scope,
            config,
            periods,
        )
    return story


def build_media_story_from_inputs(
    periods,
    period_buckets,
    enriched,
    *,
    coverage_table=None,
    diagnostics=False,
    duration_format="hours_minutes",
    config=None,
    resolve_artwork=False,
):
    """Build the published story from already-enriched scoring inputs."""
    if not periods:
        return {"granularity": "month", "periods": [], "byScope": {}}
    return _build_media_story_pipeline(
        periods,
        period_buckets,
        enriched,
        coverage_table=coverage_table,
        diagnostics=diagnostics,
        duration_format=duration_format,
        config=config,
        resolve_artwork=resolve_artwork,
    )


def build_media_story(
    user,
    collector,
    *,
    diagnostics=False,
    duration_format="hours_minutes",
    config=None,
    resolve_artwork=True,
):
    """Build the published Media Story payload from a filled collector."""
    if collector is None or not collector.periods:
        return {"granularity": "month", "periods": [], "byScope": {}}
    periods = collector.periods
    period_buckets = collector.buckets
    enriched = _enrich_activities(user, period_buckets)
    return _build_media_story_pipeline(
        periods,
        period_buckets,
        enriched,
        diagnostics=diagnostics,
        duration_format=duration_format,
        config=config,
        resolve_artwork=resolve_artwork,
    )


def _diagnostic_contributors(candidate, config):
    stats = candidate.get("_contributor_stats") or _contributor_stats(candidate, config)
    entries = sorted(
        stats["entries"],
        key=lambda entry: (-entry["amount"], entry["title"].casefold(), entry["key"]),
    )[:10]
    return [
        {
            "key": entry["key"],
            "kind": entry["kind"],
            "title": entry["title"],
            "minutes": round(entry["minutes"], 3),
            "count": round(entry["count"], 3),
            "amount": round(entry["amount"], 3),
            "share": round(entry["share"], 4),
            "meaningful": bool(entry["meaningful"]),
            "significance": round(entry["share"], 4),
        }
        for entry in entries
    ], {
        "total": stats["total"],
        "count": len(stats["entries"]),
        "meaningfulCount": stats["meaningfulCount"],
        "independentMeaningfulCount": stats["independentMeaningfulCount"],
        "independentMeaningfulShare": round(stats["independentMeaningfulShare"], 4),
        "topKey": stats["topKey"],
        "topShare": round(stats["topShare"], 4),
        "distinctContributorCount": stats.get("distinctContributorCount"),
        "minimumShare": round(stats.get("minimumShare", 0.0), 6),
    }


def _diagnostic_candidate(candidate, config):
    contributors, contributor_stats = _diagnostic_contributors(candidate, config)
    selection = candidate.get("_selection_by_scope") or {}
    all_selection = selection.get("all") or {}
    scope_selection = {
        scope: {
            "selected": bool(info.get("selected")),
            "adjustedScore": info.get("adjustedScore"),
            "representative": info.get("representative"),
            "factors": info.get("factors"),
            "note": info.get("note"),
        }
        for scope, info in sorted(selection.items())
    }
    return {
        "dimension": candidate["dimension"],
        "scopeKind": candidate.get("scope_kind"),
        "subject": candidate["subject_label"],
        "subjectKey": candidate["subject_key"],
        "subjectIdentity": list(candidate.get("_semantic_subject_id") or ()),
        "mediaTypes": candidate["media_types"],
        "family": candidate.get("family"),
        "score": candidate["score"],
        "originalScore": candidate["score"],
        "baseScore": candidate.get("base_score"),
        "shareScore": candidate.get("share_score"),
        "absoluteScore": candidate.get("absolute_score", candidate.get("base_score")),
        "preferenceScore": candidate.get("preference_score"),
        "primaryScore": candidate.get("primary_score"),
        "adjustedScore": all_selection.get("adjustedScore"),
        "confidence": candidate["confidence"],
        "scoringMode": candidate.get("scoring_mode"),
        "modifiers": candidate["modifiers"],
        "scoringFactors": candidate.get("scoring_factors") or {},
        "independentContribution": candidate.get("independent_contribution"),
        "independenceMultiplier": candidate.get("independence_multiplier"),
        "mediaRelativeSignificance": candidate.get("media_relative_significance"),
        "mediaRelativeMultiplier": candidate.get("media_relative_multiplier"),
        "mediaTypicalHours": candidate.get("media_typical_hours"),
        "activityCountSurprise": candidate.get("activity_count_surprise"),
        "activityCountMultiplier": candidate.get("activity_count_multiplier"),
        "activityCountBaseline": candidate.get("activity_count_baseline"),
        "subjectSpecificity": candidate.get("subject_specificity"),
        "historicalPrevalence": candidate.get("historical_prevalence"),
        "amount": {
            "amount": candidate["amount"],
            "minutes": candidate["minutes"],
            "count": candidate["count"],
            "unit": candidate["unit"],
            "mode": candidate["mode"],
            "equivHours": round(
                _to_equiv_hours(
                    candidate["amount"],
                    candidate["mode"],
                    candidate["unit"],
                    config,
                ),
                4,
            ),
        },
        "baselineAmount": candidate.get("baseline_amount"),
"baselineContext": candidate.get("baseline_context"),
"temporal": candidate.get("_temporal"),
        "playbackConfirmedShare": candidate.get("_playback_confirmed"),
        "inferredFromTitles": candidate["dimension"] == "title_term",
        "independentChannels": candidate.get("_independent_channels"),
        "groupedSubjects": candidate.get("_group_size"),
        "groupMembers": candidate.get("_group_members"),
"concept": candidate.get("concept"),
"recordedSparse": bool(candidate.get("_sparse")),
        "share": candidate.get("share"),
        "baselineShare": candidate.get("baseline_share"),
        "baseline": {
            "absolute": {
                "medianAmount": candidate.get("baseline_amount"),
                "medianHours": candidate.get("baseline_hours"),
                "excessEquivHours": candidate.get("excess_equiv_hours"),
                "surprise": candidate.get("surprise"),
                "score": candidate.get("base_score"),
                "available": candidate.get("baseline_amount") is not None,
            },
            "preference": {
                "available": candidate.get("preference_available"),
                "baselineShare": candidate.get("baseline_share"),
                "expectedAmount": candidate.get("expected_amount"),
                "expectedHours": candidate.get("expected_hours"),
                "actualHours": candidate.get("actual_hours"),
                "excessHours": candidate.get("preference_excess_hours"),
                "surprise": candidate.get("preference_surprise"),
                "score": candidate.get("preference_score"),
            },
        },
        "multiple": candidate.get("_multiple"),
        "contributors": contributors,
        "contributorStats": contributor_stats,
        "rejection": candidate.get("rejection"),
        "selection": all_selection.get("note")
        or (
            "selected"
            if all_selection.get("selected")
            else candidate.get("_selection_note")
        ),
        "selectionByScope": scope_selection,
    }


def _selected_diagnostics(observations, assigned):
    rows = []
    for observation in observations:
        if observation.get("empty"):
            rows.append(
                {
                    "periodIndex": observation["periodIndex"],
                    "periodId": observation["periodId"],
                    "periodLabel": observation["periodLabel"],
                    "empty": True,
                    "headline": observation["headline"],
                    "subtitle": observation["subtitle"],
                    "cardTitle": "",
                    "cardSubtitle": "",
                }
            )
            continue
        candidate = assigned.get(observation["periodIndex"]) or {}
        row = {
            "periodIndex": observation["periodIndex"],
            "periodId": observation["periodId"],
            "periodLabel": observation["periodLabel"],
            "empty": False,
            "family": observation["family"],
            "observationType": observation["observationType"],
            "dimension": observation["dimension"],
            "subject": observation["subjectLabel"],
            "subjectKey": observation["subjectKey"],
            "mediaTypes": observation["mediaTypes"],
            "score": observation["score"],
            "absoluteScore": observation.get("absoluteScore"),
            "preferenceScore": observation.get("preferenceScore"),
            "scoringMode": observation.get("scoringMode"),
            "adjustedScore": candidate.get("_adjusted_score"),
            "confidence": observation["confidence"],
            "modifiers": observation["modifiers"],
            "scoringFactors": observation.get("scoringFactors") or {},
            "amount": observation["amount"],
            "baseline": observation["baseline"],
            "contributors": observation["contributors"],
            "contributorSignificance": observation.get("contributorSignificance") or [],
            "selectionNote": candidate.get("_selection_note"),
            "selectionFactors": candidate.get("_selection_factors") or {},
            "representative": observation["representative"],
            "cardTitle": observation.get("cardTitle", ""),
            "cardSubtitle": observation.get("cardSubtitle", ""),
            "headline": observation["headline"],
            "subtitle": observation["subtitle"],
            "headlineTemplate": observation.get("headlineTemplate"),
            "subtitleTemplate": observation.get("subtitleTemplate"),
            "cardTitleTemplate": observation.get("cardTitleTemplate"),
            "cardSubtitleTemplate": observation.get("cardSubtitleTemplate"),
            "variables": observation.get("variables") or {},
        }
        rows.append(row)
    return rows


def _diagnostic_candidates_for_period(period_candidates, limit):
    """Keep the score-leading rows plus a leader from every dimension."""
    if limit <= 0:
        return []
    if len(period_candidates) <= limit:
        return list(period_candidates)
    chosen_ids = set()
    chosen = []

    def add(candidate):
        if id(candidate) in chosen_ids or len(chosen) >= limit:
            return
        chosen_ids.add(id(candidate))
        chosen.append(candidate)

    seen_dimensions = set()
    for candidate in period_candidates:
        dimension = candidate["dimension"]
        if dimension not in seen_dimensions:
            seen_dimensions.add(dimension)
            add(candidate)
    for candidate in period_candidates:
        add(candidate)
    order = {id(candidate): rank for rank, candidate in enumerate(period_candidates)}
    return sorted(chosen, key=lambda candidate: order[id(candidate)])


def _reconciliation_failures(period_candidates, index):
    """Candidates whose activity exceeds the total they are a share of.

    A candidate is a subset of its relevant total, so this only happens when
    two figures were allocated to time differently. It is reported, never
    clamped away in the displayed share.
    """
    failures = []
    for candidate in period_candidates:
        relevant = candidate.get("_relevant_amounts") or []
        if index >= len(relevant) or not relevant[index]:
            continue
        if candidate["amount"] > relevant[index] * 1.0001:
            failures.append(
                {
                    "key": candidate.get("key"),
                    "dimension": candidate.get("dimension"),
                    "label": candidate.get("label"),
                    "amount": candidate["amount"],
                    "relevantAmount": relevant[index],
                }
            )
    return failures


def _diagnostics(
    candidates_by_period,
    by_scope,
    assigned_by_scope,
    config,
    periods,
):
    periods_diag = []
    for index, period_candidates in enumerate(candidates_by_period):
        limit = max(0, int(config["diagnostic_candidates_per_period"]))
        rows = [
            _diagnostic_candidate(candidate, config)
            for candidate in _diagnostic_candidates_for_period(
                period_candidates, limit
            )
        ]
        periods_diag.append(
            {
                "periodIndex": index,
                "periodId": periods[index]["id"] if index < len(periods) else None,
                "candidateCount": len(period_candidates),
                "reconciliationFailures": _reconciliation_failures(
                    period_candidates, index
                ),
                "candidates": rows,
            }
        )
    return {
        "candidatesPerPeriod": config["diagnostic_candidates_per_period"],
        "periods": periods_diag,
        "selectedByScope": {
            scope: _selected_diagnostics(
                observations, assigned_by_scope.get(scope) or {}
            )
            for scope, observations in by_scope.items()
        },
    }


def _snapshot_periods(periods):
    return [
        {
            "id": period["id"],
            "granularity": period["granularity"],
            "start": period["start"].isoformat(),
            "end": period["end"].isoformat(),
            "elapsedDays": period["elapsed_days"],
            "index": period.get("index", index),
        }
        for index, period in enumerate(periods)
    ]


def _snapshot_buckets(period_buckets):
    rows = []
    for bucket in period_buckets:
        titles = {}
        for key, activity in (bucket.get("titles") or {}).items():
            titles[key] = {
                "key": activity.get("key") or key,
                "kind": activity.get("kind"),
                "item_id": activity.get("item_id"),
                "media_id": activity.get("media_id"),
                "title": activity.get("title") or "",
                "minutes": float(activity.get("minutes") or 0),
                "plays": float(activity.get("plays") or 0),
                "episode_count": float(activity.get("episode_count") or 0),
                "duration_minutes": float(activity.get("duration_minutes") or 0),
                "channel": activity.get("channel") or "",
                "image": activity.get("image") or "",
            }
        months = {
            str(number): {
                "minutes_by_type": {
                    str(kind): float(value)
                    for kind, value in month["minutes_by_type"].items()
                },
                "titles": {key: list(row) for key, row in month["titles"].items()},
            }
            for number, month in (bucket.get("months") or {}).items()
        }
        rows.append(
            {
                "titles": titles,
                **({"months": months} if "months" in bucket else {}),
                "minutes_by_type": {
                    str(kind): float(value)
                    for kind, value in (bucket.get("minutes_by_type") or {}).items()
                },
                "plays_by_type": {
                    str(kind): float(value)
                    for kind, value in (bucket.get("plays_by_type") or {}).items()
                },
                "units_by_type": {
                    str(kind): float(value)
                    for kind, value in (bucket.get("units_by_type") or {}).items()
                },
            }
        )
    return rows


def _snapshot_enriched(enriched):
    rows = {}
    for key, row in enriched.items():
        if not row.get("href") and row.get("_url_item"):
            row["href"] = app_tags.media_url(row["_url_item"])
        rows[key] = {
            "key": key,
            "canonicalKey": key,
            "kind": row.get("kind"),
            "item_id": row.get("item_id"),
            "title": row.get("title") or "",
            "image": row.get("image") or "",
            "landscape": row.get("landscape") or "",
            "href": row.get("href") or "",
            "artItemId": row.get("artItemId"),
            "genres": list(row.get("genres") or []),
            "keywords": list(row.get("keywords") or []),
            "franchises": list(row.get("franchises") or []),
            "titleTerms": list(row.get("titleTerms") or []),
            "playback": dict(row["playback"]) if row.get("playback") else None,
            "themes": list(row.get("themes") or []),
            "tags": list(row.get("tags") or []),
            "studios": list(row.get("studios") or []),
            "authors": list(row.get("authors") or []),
            "decades": list(row.get("decades") or []),
            "countries": list(row.get("countries") or []),
            "languages": list(row.get("languages") or []),
            "platforms": list(row.get("platforms") or []),
            "artists": list(row.get("artists") or []),
            "albums": list(row.get("albums") or []),
            "channel": row.get("channel") or "",
            "canonicalSubjects": copy.deepcopy(row.get("canonicalSubjects") or {}),
        }
    return rows


def _snapshot_coverage(coverage_table):
    rows = []
    for (period_index, dimension, scope_kind), (timed, count) in sorted(
        coverage_table.items(),
        key=lambda item: (item[0][0], item[0][1], str(item[0][2])),
    ):
        rows.append(
            {
                "periodIndex": period_index,
                "dimension": dimension,
                "scopeKind": scope_kind,
                "timed": timed,
                "count": count,
            }
        )
    return rows


def build_media_story_snapshot(
    periods,
    period_buckets,
    enriched,
    coverage_table=None,
    *,
    duration_format="hours_minutes",
    config=None,
):
    """Return a portable snapshot of the exact scoring inputs."""
    config = _merge_config(config) if config is not None else _merge_config(None)
    if coverage_table is None:
        coverage_table = _dimension_coverage(period_buckets, enriched)
    return {
        "schema": "floppy.media-story.snapshot",
        "version": 1,
        "preferences": {"durationFormat": duration_format},
        "scoring": config,
        "periods": _snapshot_periods(periods),
        "periodBuckets": _snapshot_buckets(period_buckets),
        "enriched": _snapshot_enriched(enriched),
        "coverage": _snapshot_coverage(coverage_table),
    }


def export_media_story_snapshot(
    user,
    collector,
    *,
    duration_format=None,
    config=None,
):
    """Collect a filled collector's scoring inputs into a portable snapshot."""
    if collector is None or not collector.periods:
        return {
            "schema": "floppy.media-story.snapshot",
            "version": 1,
            "preferences": {
                "durationFormat": duration_format
                or getattr(user, "duration_format", "hours_minutes")
            },
            "scoring": _merge_config(config)
            if config is not None
            else _merge_config(None),
            "periods": [],
            "periodBuckets": [],
            "enriched": {},
            "coverage": [],
        }
    periods = collector.periods
    period_buckets = collector.buckets
    enriched = _enrich_activities(user, period_buckets)
    coverage_table = _dimension_coverage(period_buckets, enriched)
    return build_media_story_snapshot(
        periods,
        period_buckets,
        enriched,
        coverage_table,
        duration_format=duration_format
        or getattr(user, "duration_format", "hours_minutes"),
        config=config,
    )


def snapshot_inputs(snapshot):
    """Convert a JSON snapshot back into scoring function inputs."""
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("schema") != "floppy.media-story.snapshot"
    ):
        msg = "Unsupported media story snapshot"
        raise ValueError(msg)
    periods = []
    for index, raw in enumerate(snapshot.get("periods") or []):
        periods.append(
            {
                "id": raw.get("id"),
                "granularity": raw.get("granularity") or "month",
                "start": _as_date(raw.get("start")),
                "end": _as_date(raw.get("end")),
                "elapsed_days": raw.get("elapsedDays") or 1,
                "index": raw.get("index", index),
            }
        )
    buckets = []
    for raw in snapshot.get("periodBuckets") or []:
        titles = {}
        for key, activity in (raw.get("titles") or {}).items():
            titles[key] = {
                **activity,
                "minutes": float(activity.get("minutes") or 0),
                "plays": float(activity.get("plays") or 0),
                "episode_count": float(activity.get("episode_count") or 0),
                "duration_minutes": float(activity.get("duration_minutes") or 0),
            }
        months = {
            int(number): {
                "minutes_by_type": defaultdict(
                    float, month.get("minutes_by_type") or {}
                ),
                "titles": {
                    key: [float(value) for value in row]
                    for key, row in (month.get("titles") or {}).items()
                },
            }
            for number, month in (raw.get("months") or {}).items()
        }
        buckets.append(
            {
                "titles": titles,
                **({"months": months} if "months" in raw else {}),
                "minutes_by_type": defaultdict(
                    float,
                    {
                        kind: float(value)
                        for kind, value in (raw.get("minutes_by_type") or {}).items()
                    },
                ),
                "plays_by_type": defaultdict(
                    float,
                    {
                        kind: float(value)
                        for kind, value in (raw.get("plays_by_type") or {}).items()
                    },
                ),
                "units_by_type": defaultdict(
                    float,
                    {
                        kind: float(value)
                        for kind, value in (raw.get("units_by_type") or {}).items()
                    },
                ),
            }
        )
    enriched = {
        key: {
            **row,
            "genres": list(row.get("genres") or []),
            "keywords": list(row.get("keywords") or []),
            "franchises": list(row.get("franchises") or []),
            "titleTerms": list(row.get("titleTerms") or []),
            "themes": list(row.get("themes") or []),
            "tags": list(row.get("tags") or []),
            "studios": list(row.get("studios") or []),
            "authors": list(row.get("authors") or []),
            "decades": list(row.get("decades") or []),
            "countries": list(row.get("countries") or []),
            "languages": list(row.get("languages") or []),
            "platforms": list(row.get("platforms") or []),
            "artists": list(row.get("artists") or []),
            "albums": list(row.get("albums") or []),
            "canonicalSubjects": copy.deepcopy(row.get("canonicalSubjects") or {}),
        }
        for key, row in (snapshot.get("enriched") or {}).items()
    }
    if not any("titleTerms" in row for row in (snapshot.get("enriched") or {}).values()):
        # A snapshot exported before title terms existed carries the titles and
        # periods they are derived from, so derive them the same way.
        _derive_title_terms(enriched, buckets)
    coverage_table = {}
    for row in snapshot.get("coverage") or []:
        coverage_table[
            (
                row.get("periodIndex"),
                row.get("dimension"),
                row.get("scopeKind"),
            )
        ] = (float(row.get("timed") or 0.0), float(row.get("count") or 0.0))
    return periods, buckets, enriched, coverage_table


def replay_media_story_snapshot(
    snapshot,
    *,
    config_overrides=None,
    diagnostics=True,
    resolve_artwork=False,
):
    """Run the production discovery engine on a portable snapshot."""
    periods, buckets, enriched, coverage_table = snapshot_inputs(snapshot)
    base_config = snapshot.get("scoring") or TREND_CONFIG
    config = _merge_config(config_overrides, base=base_config)
    duration_format = (snapshot.get("preferences") or {}).get(
        "durationFormat"
    ) or "hours_minutes"
    return build_media_story_from_inputs(
        periods,
        buckets,
        enriched,
        coverage_table=coverage_table,
        diagnostics=diagnostics,
        duration_format=duration_format,
        config=config,
        resolve_artwork=resolve_artwork,
    )


def refresh_media_story(data, user=None):
    """Re-localize story text and warm backdrops for a cached snapshot read."""
    if not isinstance(data, dict):
        return
    story = data.get("media_story") or {}
    if not story:
        return
    # Diagnostics are development-only and never belong on a normal response.
    story.pop("diagnostics", None)
    duration_format = (
        getattr(user, "duration_format", "hours_minutes") if user else "hours_minutes"
    )
    periods = []
    for raw in story.get("periods") or []:
        start = _as_date(raw.get("start"))
        if start:
            periods.append(
                {
                    "id": raw.get("id"),
                    "granularity": raw.get("granularity") or "month",
                    "start": start,
                    "end": _as_date(raw.get("end")) or start,
                    "elapsed_days": raw.get("elapsedDays") or 1,
                    "index": len(periods),
                }
            )
    rows = []
    for observations in (story.get("byScope") or {}).values():
        for observation in observations or []:
            variables = observation.setdefault("variables", {})
            match = next(
                (p for p in periods if p["id"] == observation.get("periodId")), None
            )
            if match is not None:
                variables["periodLabel"] = period_label(match, periods)
                observation["periodLabel"] = variables["periodLabel"]
            format_observation_text(observation, duration_format)
            representative = observation.get("representative") or {}
            if representative.get("artItemId"):
                rows.append(representative)
            rows.extend(
                contrib
                for contrib in observation.get("contributors") or []
                if contrib.get("artItemId")
            )
    entries = [
        (row, {"item": {"id": row["artItemId"]}, "media_type": row.get("kind")})
        for row in rows
        if row.get("kind")
    ]
    for batch in _batches(entries):
        attach_list_art([{"entries": [entry for _row, entry in batch]}])
    for row, entry in entries:
        if entry.get("landscape"):
            row["landscape"] = app_tags.image_url(entry["landscape"])
    for observations in (story.get("byScope") or {}).values():
        for observation in observations or []:
            by_key = {row["key"]: row for row in observation.get("contributors") or []}
            for candidate_row in observation.get("artworkCandidates") or []:
                match = by_key.get(candidate_row["key"])
                if match:
                    candidate_row["landscape"] = match.get("landscape") or ""
