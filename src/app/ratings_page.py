"""The Ratings page: what a person has rated, what is left, and how it compares.

One set of reads answers web and native (``/api/v1/ratings/``). Everything is
counted per title, never per play: a rewatched movie or episode is one thing to
rate. Dates are when a title was consumed, not when it was rated, so December's
films still count toward December when they are rated in January.

Each read loads light (id, date) rows for the matching titles and hydrates only
the page being shown. Scores are always the stored 0-10 value; the caller turns
them into the viewer's scale.
"""

import zlib
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, time
from math import log
from statistics import median_low

from django.contrib.contenttypes.models import ContentType
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from app.models import (
    TV,
    Anime,
    BoardGame,
    Book,
    Comic,
    ComicIssue,
    Episode,
    Game,
    Item,
    ItemTag,
    Manga,
    MediaTypes,
    Movie,
    MoviePlay,
    Season,
    Sources,
    Status,
)
from app.statistics_refresh import _get_predefined_range_dates
from app.templatetags.app_tags import media_type_readable_plural, media_url
from users import rating_scales
from users.rating_scale_models import EntryRating

# Music and podcasts are rated on their artist, album and show trackers, which
# have their own writers, so they are not part of this page.
MODELS = {
    MediaTypes.MOVIE.value: Movie,
    MediaTypes.TV.value: TV,
    MediaTypes.ANIME.value: Anime,
    MediaTypes.MANGA.value: Manga,
    MediaTypes.GAME.value: Game,
    MediaTypes.BOOK.value: Book,
    MediaTypes.COMIC.value: Comic,
    MediaTypes.COMIC_ISSUE.value: ComicIssue,
    MediaTypes.BOARDGAME.value: BoardGame,
}
TV_LEVELS = {
    MediaTypes.TV.value: TV,
    MediaTypes.SEASON.value: Season,
    MediaTypes.EPISODE.value: Episode,
}
RANGES = (
    gettext_noop("Last 12 Months"),
    gettext_noop("This Year"),
    gettext_noop("Last 90 Days"),
    gettext_noop("This Month"),
    gettext_noop("Last 30 Days"),
    gettext_noop("This Week"),
    gettext_noop("All Time"),
)
DEFAULT_RANGE = "Last 12 Months"
STATES = ("unrated", "rated")
SORTS = (
    "consumed",
    "title",
    "score",
    "rated",
    "episode",
    "random",
)
DEFAULT_LIMIT = 48
MAX_LIMIT = 100
REFERENCE_LIMIT = 12
REFERENCE_SPAN = 1.0
REFERENCE_POOL = 1000
# How far from the score being tested a comparison may sit to be a better match.
COMPARE_SPAN = 1.0
# A title finished this recently is easier to weigh than an old memory.
FRESH_DAYS = 730
# What one "don't remember" takes off a title's likeness, and how many are kept.
FORGOTTEN_COST = 4
FORGOTTEN_LIMIT = 500
# An average of a handful of votes says nothing about the consensus.
MIN_VOTES = 10
AGREEMENT_LIMIT = 12
CLOSE = 1.0
AGAINST = ("audience", "critics")
# Whose curve Agreement draws: the titles you rated, or everything you finished.
TITLES = ("rated", "finished")
# Rows per IN list, well under SQLite's bound on query parameters.
CHUNK = 5000


@dataclass(frozen=True)
class Scope:
    """The filters every section of the page shares."""

    media_types: tuple = ()
    tv_level: str = MediaTypes.TV.value
    start: datetime | None = None
    end: datetime | None = None
    statuses: tuple = ()
    show: int | None = None
    season: int | None = None


@dataclass
class Entry:
    """One title of the viewer's, with the tracking row a rating is written to."""

    media_type: str
    kind: str
    item_id: int
    row_id: int
    when: datetime | None = None
    score: float | None = None
    scored_at: datetime | None = None
    extra: dict = field(default_factory=dict)


# ---- Scope ------------------------------------------------------------------


def available_types(user):
    """Return the media types this page can rate, in the viewer's order."""
    return [kind for kind in user.get_sidebar_media_types() if kind in MODELS] + [
        kind
        for kind in user.get_enabled_media_types()
        if kind == MediaTypes.COMIC_ISSUE.value
    ]


def _comma(value):
    return [part for part in str(value or "").split(",") if part]


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _day(value, at):
    day = parse_date(str(value or ""))
    return timezone.make_aware(datetime.combine(day, at)) if day else None


def scope_from_params(user, params, *, default_statuses=()):
    """Read the shared filters from a query string, ignoring unknown values."""
    allowed = available_types(user)
    wanted = tuple(
        kind for kind in _comma(params.get("media_types")) if kind in allowed
    )
    level = params.get("tv_level")
    start, end = _get_predefined_range_dates(params.get("range") or DEFAULT_RANGE)
    if params.get("start_date") or params.get("end_date"):
        start = _day(params.get("start_date"), time.min)
        end = _day(params.get("end_date"), time.max)
    statuses = tuple(
        status for status in _comma(params.get("statuses")) if status in Status.values
    )
    return Scope(
        media_types=wanted or tuple(allowed),
        tv_level=level if level in TV_LEVELS else MediaTypes.TV.value,
        start=start,
        end=end,
        statuses=statuses or tuple(default_statuses),
        show=_int(params.get("show")),
        season=_int(params.get("season")),
    )


# ---- Titles and scores ------------------------------------------------------


def _is_anime(prefix):
    return Q(**{f"{prefix}item__library_media_type": MediaTypes.ANIME.value})


def _sources(scope, media_type):
    """Yield (kind, queryset) for one media type at the chosen TV level.

    Shows filed under Anime are TV rows; they belong to the Anime bucket.
    """
    if media_type not in {MediaTypes.TV.value, MediaTypes.ANIME.value}:
        yield media_type, MODELS[media_type].objects.all()
        return
    anime = media_type == MediaTypes.ANIME.value
    if anime:
        # A flat MyAnimeList entry has no seasons or episodes of its own.
        yield MediaTypes.ANIME.value, Anime.objects.all()
    level = scope.tv_level
    prefix = {
        MediaTypes.TV.value: "",
        MediaTypes.SEASON.value: "related_tv__",
        MediaTypes.EPISODE.value: "related_season__related_tv__",
    }[level]
    rows = TV_LEVELS[level].objects.all()
    rows = rows.filter(_is_anime(prefix)) if anime else rows.exclude(_is_anime(prefix))
    if level == MediaTypes.EPISODE.value:
        if scope.show:
            rows = rows.filter(related_season__related_tv_id=scope.show)
        if scope.season:
            rows = rows.filter(related_season_id=scope.season)
    yield level, rows


def _owned(rows, kind, user):
    owner = "related_season__user" if kind == MediaTypes.EPISODE.value else "user"
    return rows.filter(**{owner: user})


def _dated(rows, kind, scope):
    """Annotate when each row was consumed and keep the ones in the date range."""
    if kind in {MediaTypes.TV.value, MediaTypes.SEASON.value}:
        # Shows and seasons have no date of their own; their episodes do.
        owner = (
            "related_season__related_tv"
            if kind == MediaTypes.TV.value
            else "related_season"
        )
        plays = Episode.objects.filter(
            **{owner: OuterRef("pk")}, end_date__isnull=False
        )
        rows = rows.annotate(
            consumed_at=Subquery(plays.order_by("-end_date").values("end_date")[:1])
        )
    else:
        plays = (
            MoviePlay.objects.filter(movie=OuterRef("pk"), end_date__isnull=False)
            if kind == MediaTypes.MOVIE.value
            else None
        )
        rows = rows.annotate(consumed_at=Coalesce("end_date", "start_date"))
    if scope.start is None and scope.end is None:
        return rows
    window = {}
    if scope.start:
        window["gte"] = scope.start
    if scope.end:
        window["lte"] = scope.end
    inside = Q(**{f"consumed_at__{op}": value for op, value in window.items()})
    if plays is not None:
        # Any play in the range counts, not only the latest one.
        during = {f"end_date__{op}": value for op, value in window.items()}
        inside |= Q(Exists(plays.filter(**during)))
    return rows.filter(inside)


def _scores(user, kind, rows):
    """Return the latest score per item, whatever its status or date."""
    scored = _owned(rows, kind, user).filter(score__isnull=False)
    latest = {}
    for item_id, row_id, score, at in scored.order_by(
        F("scored_at").asc(nulls_first=True), "id"
    ).values_list("item_id", "id", "score", "scored_at"):
        latest[item_id] = (row_id, float(score), at)
    return latest


def _entries(user, scope, media_types=None):
    """Return every title in scope once, with its current score if it has one."""
    entries = []
    for media_type in media_types or scope.media_types:
        for kind, rows in _sources(scope, media_type):
            scores = _scores(user, kind, rows)
            matching = _owned(rows, kind, user).filter(item__isnull=False)
            if scope.statuses:
                matching = matching.filter(status__in=scope.statuses)
            titles = {}
            for item_id, row_id, when in (
                _dated(matching, kind, scope)
                .order_by("id")
                .values_list("item_id", "id", "consumed_at")
            ):
                known = titles.get(item_id)
                if known is None:
                    titles[item_id] = Entry(media_type, kind, item_id, row_id, when)
                else:
                    # A repeat of the same title: the newest row, the latest date.
                    known.row_id = row_id
                    known.when = max(filter(None, (known.when, when)), default=None)
            for item_id, entry in titles.items():
                if item_id in scores:
                    entry.row_id, entry.score, entry.scored_at = scores[item_id]
            entries.extend(titles.values())
    return entries


# ---- Presentation -----------------------------------------------------------


def _hydrate(user, entries):
    """Return one display row per entry, in order."""
    items = Item.objects.select_related("floppy_identity").in_bulk(
        {entry.item_id for entry in entries}
    )
    shows = _show_items(entries)
    ratings = _criteria(user, entries)
    rows = []
    for entry in entries:
        item = items.get(entry.item_id)
        if item is None:
            continue
        show = shows.get((entry.kind, entry.row_id))
        rows.append(
            {
                "id": f"{entry.kind}-{entry.item_id}",
                "kind": entry.kind,
                "instance_id": entry.row_id,
                "item_id": entry.item_id,
                "media_type": entry.media_type,
                "title": (show or item).title,
                "subtitle": _subtitle(entry.kind, item, show),
                "image": (show.image if show else "") or item.image,
                "url": media_url(item) or None,
                "year": item.release_datetime.year if item.release_datetime else None,
                "genres": list(item.genres or [])[:3],
                "platforms": list(item.platforms or [])[:3],
                "consumed_at": _local_day(entry.when),
                "score": entry.score,
                "rated_at": _local_day(entry.scored_at),
                "criteria": ratings.get((entry.kind, entry.row_id)),
            }
        )
    return rows


def _local_day(value):
    return timezone.localtime(value).date().isoformat() if value else None


def _show_items(entries):
    """Map season and episode rows to their show's item."""
    found = {}
    for kind, model, path in (
        (MediaTypes.SEASON.value, Season, "related_tv"),
        (MediaTypes.EPISODE.value, Episode, "related_season__related_tv"),
    ):
        ids = [entry.row_id for entry in entries if entry.kind == kind]
        if not ids:
            continue
        links = dict(
            model.objects.filter(pk__in=ids).values_list("pk", f"{path}__item_id")
        )
        items = Item.objects.in_bulk(set(links.values()))
        for row_id, item_id in links.items():
            if item_id in items:
                found[(kind, row_id)] = items[item_id]
    return found


def _subtitle(kind, item, show):
    if kind == MediaTypes.SEASON.value:
        if item.season_number == 0:
            return _("Specials")
        return _("Season %(number)s") % {"number": item.season_number}
    if kind == MediaTypes.EPISODE.value:
        code = f"S{item.season_number or 0:02d}E{item.episode_number or 0:02d}"
        named = item.title and (show is None or item.title != show.title)
        return f"{code} · {item.title}" if named else code
    return ""


def _criteria(user, entries):
    """Return stored criterion values for the viewer's active custom scale."""
    if not user.custom_rating_scale_id:
        return {}
    found = {}
    for kind in {entry.kind for entry in entries} - {MediaTypes.EPISODE.value}:
        model = MODELS.get(kind) or TV_LEVELS[kind]
        ids = [entry.row_id for entry in entries if entry.kind == kind]
        for rating in EntryRating.objects.filter(
            content_type=ContentType.objects.get_for_model(model),
            object_id__in=ids,
            scale_id=user.custom_rating_scale_id,
        ):
            found[(kind, rating.object_id)] = {
                "values": {key: float(value) for key, value in rating.values.items()},
                "manual": rating.is_manual,
            }
    return found


def viewer_scale(user):
    """Return how the viewer rates, for the shared rating editor."""
    custom = user.custom_rating_scale
    return {
        "enabled": user.ratings_enabled,
        "max": 10 if custom else user.rating_scale_max or 10,
        "decimals": user.rating_decimals,
        "custom": rating_scales.scale_payload(custom) if custom else None,
    }


# ---- Reads ------------------------------------------------------------------


def _coverage(scope, entries):
    types = []
    for media_type in scope.media_types:
        mine = [entry for entry in entries if entry.media_type == media_type]
        if not mine:
            continue
        rated = sum(entry.score is not None for entry in mine)
        types.append(
            {
                "media_type": media_type,
                "label": str(media_type_readable_plural(media_type)),
                "total": len(mine),
                "rated": rated,
                "unrated": len(mine) - rated,
            }
        )
    total = sum(row["total"] for row in types)
    rated = sum(row["rated"] for row in types)
    return {
        "total": total,
        "rated": rated,
        "unrated": total - rated,
        # Rounded down, so 100% is only ever shown when nothing is left.
        "percent": rated * 100 // total if total else 0,
        "types": sorted(types, key=lambda row: -row["unrated"]),
    }


def build_coverage(user, scope):
    """Return how much of what was consumed in scope has a rating."""
    return {
        "coverage": _coverage(scope, _entries(user, scope)),
        "scale": viewer_scale(user),
        "ranges": [{"value": name, "label": _(name)} for name in RANGES],
        "media_types": [
            {"value": kind, "label": str(media_type_readable_plural(kind))}
            for kind in available_types(user)
        ],
    }


def show_options(user, scope):
    """Return the shows (and one show's seasons) that have episodes to rate."""
    base = Scope(
        media_types=tuple(
            kind
            for kind in scope.media_types
            if kind in {MediaTypes.TV.value, MediaTypes.ANIME.value}
        ),
        tv_level=MediaTypes.EPISODE.value,
    )
    shows, seasons = {}, {}
    for media_type in base.media_types:
        for kind, rows in _sources(base, media_type):
            if kind != MediaTypes.EPISODE.value:
                continue
            for show_id, title, season_id, number in (
                _owned(rows, kind, user)
                .order_by()
                .values_list(
                    "related_season__related_tv_id",
                    "related_season__related_tv__item__title",
                    "related_season_id",
                    "related_season__item__season_number",
                )
                .distinct()
            ):
                shows[show_id] = title
                if show_id == scope.show:
                    seasons[season_id] = number
    return {
        "shows": [
            {"value": str(pk), "label": title}
            for pk, title in sorted(shows.items(), key=lambda row: row[1].lower())
        ],
        "seasons": [
            {
                "value": str(pk),
                "label": _("Specials")
                if number == 0
                else _("Season %(number)s") % {"number": number},
            }
            for pk, number in sorted(seasons.items(), key=lambda row: row[1] or 0)
        ],
    }


def _ordered(entries, sort, *, descending, seed=0):
    """Order entries; a missing date always goes last."""
    if sort == "random":
        # Seeded per title, so later pages continue the same order even after
        # some of the titles have been rated.
        return sorted(
            entries,
            key=lambda entry: zlib.crc32(
                f"{seed}:{entry.kind}:{entry.item_id}".encode()
            ),
        )
    if sort in {"title", "episode"}:
        kinds = {}
        for entry in entries:
            kinds.setdefault(entry.kind, []).append(entry)
        names = {}
        for kind, group in kinds.items():
            names.update(_title_keys(kind, group))
        return sorted(entries, key=lambda entry: names[id(entry)], reverse=descending)
    value = {
        "score": lambda entry: entry.score,
        "rated": lambda entry: entry.scored_at,
    }.get(sort, lambda entry: entry.when)
    known = [entry for entry in entries if value(entry) is not None]
    missing = [entry for entry in entries if value(entry) is None]
    return [*sorted(known, key=value, reverse=descending), *missing]


def _title_keys(kind, entries):
    """Sort keys by show title, then season and episode number."""
    path = {
        MediaTypes.SEASON.value: "related_tv__item__title",
        MediaTypes.EPISODE.value: "related_season__related_tv__item__title",
    }.get(kind, "item__title")
    model = TV_LEVELS.get(kind) or MODELS[kind]
    keys = {
        row_id: ((title or "").lower(), season or 0, episode or 0)
        for row_id, title, season, episode in model.objects.filter(
            pk__in=[entry.row_id for entry in entries]
        ).values_list("pk", path, "item__season_number", "item__episode_number")
    }
    return {id(entry): keys.get(entry.row_id, ("", 0, 0)) for entry in entries}


def _search(entries, text):
    """Keep entries whose title, or whose show's title, contains ``text``."""
    wanted = str(text or "").strip().lower()
    if not wanted:
        return entries
    kinds = {}
    for entry in entries:
        kinds.setdefault(entry.kind, []).append(entry)
    kept = []
    for kind, group in kinds.items():
        names = _title_keys(kind, group)
        kept.extend(entry for entry in group if wanted in names[id(entry)][0])
    return kept


def build_ratings(
    user,
    scope,
    *,
    state="unrated",
    sort="consumed",
    descending=True,
    score_min=None,
    score_below=None,
    search="",
    seed=0,
    offset=0,
    limit=DEFAULT_LIMIT,
):
    """Return one page of unrated or rated titles."""
    rated = state == "rated"
    entries = [
        entry for entry in _entries(user, scope) if (entry.score is not None) == rated
    ]
    if rated and score_min is not None:
        entries = [entry for entry in entries if entry.score >= score_min]
    if rated and score_below is not None:
        entries = [entry for entry in entries if entry.score < score_below]
    entries = _ordered(_search(entries, search), sort, descending=descending, seed=seed)
    offset = max(0, offset)
    limit = max(1, min(limit, MAX_LIMIT))
    payload = {
        "results": _hydrate(user, entries[offset : offset + limit]),
        "scale": viewer_scale(user),
        "pagination": {
            "offset": offset,
            "limit": limit,
            "total": len(entries),
            "has_more": offset + limit < len(entries),
        },
    }
    if scope.tv_level == MediaTypes.EPISODE.value:
        payload["filters"] = show_options(user, scope)
    return payload


_LIKENESS_FIELDS = (
    "pk",
    "genres",
    "themes",
    "platforms",
    "studios",
    "creators",
    "authors",
    "provider_keywords",
    "provider_collection_id",
    "release_datetime",
)


# Which of those say what a title is about, and who made it.
_SUBJECTS = ("themes", "provider_keywords")
_MAKERS = ("studios", "creators", "authors")


def _rarity(titles):
    """How telling each value is, 0-1: Drama is on half a library, heist on a few."""
    counts = Counter(
        (name, value)
        for title in titles
        for name in ("genres", *_SUBJECTS, *_MAKERS)
        for value in set(title[name] or [])
    )
    most = log(max(len(titles), 2))
    return {
        key: log(max(len(titles), 2) / count) / most for key, count in counts.items()
    }


def _user_tags(user, item_ids):
    """Return each item's tags, the ones the viewer gave it themselves."""
    tags = {}
    rows = ItemTag.objects.filter(
        tag__user=user, tag__kind="", item_id__in=item_ids
    ).values_list("item_id", "tag_id")
    for item_id, tag_id in rows:
        tags.setdefault(item_id, set()).add(tag_id)
    return tags


def _recency(when, now):
    """0-1: how fresh a title is in mind. Fades out over two years."""
    return max(0, 1 - (now - when).days / FRESH_DAYS) if when else 0


def remember_forgotten(user, item_id):
    """Note that the viewer could not place this title in a comparison."""
    counts = dict(user.rating_compare_forgotten or {})
    key = str(item_id)
    counts[key] = counts.pop(key, 0) + 1
    while len(counts) > FORGOTTEN_LIMIT:
        counts.pop(next(iter(counts)))
    user.rating_compare_forgotten = counts
    user.save(update_fields=["rating_compare_forgotten"])


def _affinity(item, other, rarity):
    """How alike two titles are, so a comparison is between like and like.

    The same series says most, then subject and genre, where a rare thing in
    common counts for more than a common one. Being from around the same time
    only separates close calls.
    """

    def weight(name, values):
        return sum(max(rarity.get((name, value), 0), 0.05) for value in values)

    def both(name):
        return set(item[name] or []), set(other[name] or [])

    series = item["provider_collection_id"]
    likeness = 4 if series and series == other["provider_collection_id"] else 0
    mine, theirs = both("platforms")
    likeness += 2 if mine & theirs else 0
    mine, theirs = both("genres")
    if mine & theirs:
        # As a share of all their genres: a romance is not like a crime drama.
        likeness += (
            4 * weight("genres", mine & theirs) / weight("genres", mine | theirs)
        )
    for name in _SUBJECTS:
        mine, theirs = both(name)
        likeness += min(weight(name, mine & theirs), 3)
    likeness += max(weight(name, set.intersection(*both(name))) for name in _MAKERS)
    released, others = item["release_datetime"], other["release_datetime"]
    if released and others:
        likeness += max(0, 1 - abs(released.year - others.year) / 10)
    return likeness


def build_references(
    user,
    *,
    media_type,
    kind,
    item_id,
    score=None,
    low=None,
    high=None,
    comparing=False,
    exclude=(),
    limit=REFERENCE_LIMIT,
):
    """Return rated titles near ``score``, the most alike first.

    By default this is the "rated around 7.5" row. ``comparing`` picks the next
    title to compare against instead: the most alike within ``COMPARE_SPAN`` of
    ``score``, strictly between ``low`` and ``high`` when given. Without a
    ``score`` it starts from the viewer's middle rating, returned as ``middle``.
    """
    scope = Scope(
        media_types=(media_type,),
        tv_level=kind if kind in TV_LEVELS else MediaTypes.TV.value,
    )
    skip = {item_id, *exclude}
    rated = [entry for entry in _entries(user, scope) if entry.score is not None]
    middle = median_low([entry.score for entry in rated]) if rated else None
    if score is None:
        score = middle
    near = []
    for entry in rated:
        if entry.item_id in skip:
            continue
        distance = abs(entry.score - score)
        if comparing:
            if low is not None and entry.score <= low:
                continue
            if high is not None and entry.score >= high:
                continue
        elif distance > REFERENCE_SPAN:
            continue
        near.append((distance, entry))
    near.sort(key=lambda pair: pair[0])
    near = near[:REFERENCE_POOL]
    facts = {
        row["pk"]: row
        for row in Item.objects.filter(
            pk__in={item_id, *(entry.item_id for _distance, entry in near)}
        ).values(*_LIKENESS_FIELDS)
    }
    subject = facts.get(item_id, dict.fromkeys(_LIKENESS_FIELDS))
    rarity = _rarity(facts.values())
    if comparing:
        tags = _user_tags(user, facts.keys())
        forgotten = user.rating_compare_forgotten or {}
        now = timezone.now()

    def rank(pair):
        distance, entry = pair
        likeness = _affinity(subject, facts[entry.item_id], rarity)
        if comparing:
            shared = tags.get(item_id, set()) & tags.get(entry.item_id, set())
            likeness += min(len(shared) * 1.5, 3) + _recency(entry.when, now)
            # Asked about less each time it could not be placed, never ruled out.
            likeness -= FORGOTTEN_COST * min(
                forgotten.get(str(entry.item_id), 0), 3
            )
        if comparing and distance > COMPARE_SPAN:
            # Nothing rated close by: take the nearest score there is.
            return (1, round(distance * 2), -likeness)
        # Any score this close will do, so likeness decides more than distance.
        return (0, distance - likeness, distance)

    chosen = [entry for _distance, entry in sorted(near, key=rank)[:limit]]
    payload = {"results": _hydrate(user, chosen), "scale": viewer_scale(user)}
    if comparing:
        payload["middle"] = middle
    return payload


# ---- Agreement --------------------------------------------------------------

_RATING_FIELDS = (
    "pk",
    "source",
    "media_type",
    "provider_rating",
    "provider_rating_count",
    "trakt_rating",
    "trakt_rating_count",
    "imdb_rating",
    "imdb_rating_count",
    "mal_rating",
    "mal_rating_count",
    "igdb_user_rating",
    "igdb_user_rating_count",
    "opencritic_score",
)
# TVDB publishes a popularity score, not a rating out of ten.
_NOT_A_RATING = {Sources.TVDB.value}


def _average(value, votes):
    """Return a usable 0-10 average, or None."""
    if not value or not 0 < value <= 10:  # noqa: PLR2004 - the rating scale
        return None
    return None if votes is not None and votes < MIN_VOTES else value


def _consensus(row, against):
    """Return the external average for one item, on 0-10.

    Only genuine averages count. A share of positive reviews, such as
    OpenCritic's "recommended", is a different measure and is never used.
    """
    game = row["media_type"] == MediaTypes.GAME.value
    if against == "critics":
        if not game:
            return None
        if row["opencritic_score"]:
            return row["opencritic_score"] / 10
        # IGDB's own score for a game is its critic average.
        return (
            _average(row["provider_rating"], None)
            if row["source"] == Sources.IGDB.value
            else None
        )
    if game:
        return _average(row["igdb_user_rating"], row["igdb_user_rating_count"])
    if row["source"] not in _NOT_A_RATING:
        value = _average(row["provider_rating"], row["provider_rating_count"])
        if value is not None:
            return value
    for name in ("mal", "imdb", "trakt"):
        value = _average(row[f"{name}_rating"], row[f"{name}_rating_count"])
        if value is not None:
            return value
    return None


def _spread(scores):
    """Count scores around each whole point from 0 to 10."""
    counts = [0] * 11
    for score in scores:
        counts[int(float(score) + 0.5)] += 1
    return counts


def _share(scores):
    """Return the average of 0-10 scores as a whole percentage of the scale."""
    return round(float(sum(scores)) * 10 / len(scores))


def _agreement_summary(pairs):
    """Compare two sets of scores for the same titles.

    Averages are whole percentages, and the difference is taken from them, so
    the numbers on screen always add up.
    """
    if not pairs:
        return {"count": 0}
    yours = _share([entry.score for entry, _other in pairs])
    theirs = _share([other for _entry, other in pairs])
    return {
        "count": len(pairs),
        "yours_percent": yours,
        "theirs_percent": theirs,
        "difference": yours - theirs,
        "close": sum(abs(entry.score - other) <= CLOSE for entry, other in pairs),
    }


def _agreement_chart(entries, pairs):
    """Return the viewer's own spread, and theirs beside each other side's."""
    return {
        "count": len(entries),
        "spread": _spread(entry.score for entry in entries),
        **{
            name: {
                **_agreement_summary(found),
                "yours": _spread(entry.score for entry, _other in found),
                "theirs": _spread(other for _entry, other in found),
            }
            for name, found in pairs.items()
        },
    }


def _rating_facts(entries):
    """Return the stored external scores of each entry's item."""
    ids = list({entry.item_id for entry in entries})
    return {
        row["pk"]: row
        for start in range(0, len(ids), CHUNK)
        for row in Item.objects.filter(pk__in=ids[start : start + CHUNK]).values(
            *_RATING_FIELDS
        )
    }


def _everything(user, scope, rated):
    """Return the rated titles and every other one finished in scope."""
    known = {(entry.kind, entry.item_id) for entry in rated}
    finished = replace(scope, statuses=scope.statuses or (Status.COMPLETED.value,))
    return rated + [
        entry
        for entry in _entries(user, finished)
        if (entry.kind, entry.item_id) not in known
    ]


def _others_chart(entries, items):
    """Return each other side's spread over all of ``entries``, rated or not."""
    found = {}
    for name in AGAINST:
        scores = [
            score
            for entry in entries
            if entry.item_id in items
            and (score := _consensus(items[entry.item_id], name)) is not None
        ]
        found[name] = {
            "count": len(scores),
            "percent": _share(scores) if scores else None,
            "spread": _spread(scores),
        }
    return found


def build_agreement(user, scope, *, against="audience", titles="rated"):
    """Compare the viewer's scores with other people's for the same titles.

    ``titles="finished"`` adds, to every chart, the other sides' curves over
    everything finished as ``finished``. Averages, differences and the lists of
    titles always stay on titles both sides rated: two averages over different
    titles would not be a comparison.
    """
    rated = [entry for entry in _entries(user, scope) if entry.score is not None]
    everything = _everything(user, scope, rated) if titles == "finished" else None
    items = _rating_facts(rated if everything is None else everything)
    pairs = {}
    for name in AGAINST:
        pairs[name] = [
            (entry, other)
            for entry in rated
            if entry.item_id in items
            and (other := _consensus(items[entry.item_id], name)) is not None
        ]
    chosen = pairs[against]
    gap = {id(entry): entry.score - other for entry, other in chosen}
    others = {(entry.kind, entry.item_id): other for entry, other in chosen}
    ranked = sorted(
        (entry for entry, _other in chosen), key=lambda entry: gap[id(entry)]
    )

    def rows(entries):
        entries = entries[:AGREEMENT_LIMIT]
        shown = _hydrate(user, entries)
        by_id = {
            f"{entry.kind}-{entry.item_id}": others[(entry.kind, entry.item_id)]
            for entry in entries
        }
        return [{**row, "consensus": round(by_id[row["id"]], 1)} for row in shown]

    def widened(media_type=None):
        if everything is None:
            return {}
        wide = [
            entry
            for entry in everything
            if media_type is None or entry.media_type == media_type
        ]
        return {"finished": {"titles": len(wide), **_others_chart(wide, items)}}

    types = []
    charts = [
        {
            "key": "all",
            "label": _("All Media"),
            **_agreement_chart(rated, pairs),
            **widened(),
        }
    ]
    present = {entry.media_type for entry in (everything or rated)}
    for media_type in scope.media_types:
        mine = [entry for entry in rated if entry.media_type == media_type]
        if media_type not in present:
            continue
        label = str(media_type_readable_plural(media_type))
        charts.append(
            {
                "key": media_type,
                "label": label,
                **_agreement_chart(
                    mine,
                    {
                        name: [
                            pair for pair in found if pair[0].media_type == media_type
                        ]
                        for name, found in pairs.items()
                    },
                ),
                **widened(media_type),
            }
        )
        summary = _agreement_summary(
            [pair for pair in chosen if pair[0].media_type == media_type]
        )
        if summary["count"]:
            types.append({"media_type": media_type, "label": label, **summary})
    return {
        "against": against,
        "titles": titles,
        "total": len(rated if everything is None else everything),
        "rated": len(rated),
        "available": {name: len(found) for name, found in pairs.items()},
        "summary": _agreement_summary(chosen),
        "types": types,
        "charts": charts,
        "higher": rows([entry for entry in reversed(ranked) if gap[id(entry)] > CLOSE]),
        "lower": rows([entry for entry in ranked if gap[id(entry)] < -CLOSE]),
        "aligned": rows(
            sorted(
                (entry for entry in ranked if abs(gap[id(entry)]) <= CLOSE / 2),
                key=lambda entry: -entry.score,
            )
        ),
        "scale": viewer_scale(user),
    }
