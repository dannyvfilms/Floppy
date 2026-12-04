"""Bounded title rankings and interest contributions for the Statistics opening."""

from collections import defaultdict
from itertools import islice

from django.conf import settings
from django.utils.translation import gettext

from app.models import Item, ItemTag, MediaTypes
from app.statistics_goal_cards import (
    _item_href,
    _music_track_href,
    _podcast_href,
    _rated_titles,
)
from app.stats_utils import _coerce_genre_list
from app.templatetags import app_tags

RANKING_LIMIT = 20
METADATA_BATCH_SIZE = 400
READING = {"book", "comic", "manga"}


def _batches(values):
    iterator = iter(values)
    while batch := list(islice(iterator, METADATA_BATCH_SIZE)):
        yield batch


def _entry(kind, title, image, href, minutes, count=0, unit="", **extra):
    return {
        "key": href or f"{kind}:{title}",
        "kind": kind,
        "typeLabel": app_tags.media_type_readable(kind),
        "title": title,
        "image": app_tags.image_url(image)
        if image and image != settings.IMG_NONE and not image.startswith("data:")
        else "",
        "href": href,
        "minutes": minutes,
        "count": count,
        "unit": unit.removesuffix("s") if count == 1 else unit,
        **extra,
    }


def _read_metadata(user, item_ids):
    items, tags = {}, defaultdict(list)
    for batch in _batches(item_ids):
        rows = Item.objects.filter(pk__in=batch).values(
            "id",
            "title",
            "source",
            "media_id",
            "image",
            "genres",
            "release_datetime",
            "country",
            "languages",
        )
        items.update((row["id"], row) for row in rows)
        for item_id, name in ItemTag.objects.filter(
            item_id__in=batch,
            tag__user=user,
        ).values_list("item_id", "tag__name"):
            tags[item_id].append(name)
    return items, tags


def _ordinary_rows(acc, items, tags):
    for kind, entries in acc.top_played_by_type.items():
        if kind in {"music", "podcast"}:
            continue
        for activity in entries.values():
            item = items.get(activity["item_id"])
            if not item:
                continue
            minutes = activity["minutes"]
            count = activity["plays"]
            unit = "plays"
            if kind in {"tv", "anime"}:
                count, unit = activity["episode_count"], "episodes"
            elif kind in READING:
                count, minutes = round(minutes), activity.get("duration_minutes", 0)
                unit = "chapters" if kind == "manga" else "pages"
            elif kind == "boardgame":
                minutes = activity.get("duration_minutes", 0)
            elif kind == "game":
                unit = "sessions"
            href = app_tags.media_url({**item, "media_type": kind})
            row = _entry(kind, item["title"], item["image"], href, minutes, count, unit)
            release = item["release_datetime"]
            memberships = {
                "genres": _coerce_genre_list(item["genres"]),
                "tags": tags[item["id"]],
                "years": [str(release.year)] if release else [],
                "countries": [item["country"]] if item["country"] else [],
                "languages": _coerce_genre_list(item["languages"]),
            }
            yield row, memberships


def _listening_rows(acc):
    for raw in acc.music_rollups["tracks"].values():
        if not (title := raw.get("title")):
            continue
        row = _entry(
            "music",
            title,
            raw.get("album_image"),
            _music_track_href(raw),
            raw["minutes"],
            raw["plays"],
            "plays",
            key=f"track:{raw['id']}",
        )
        # Tracks remain distinct even when they link to the same album.
        yield (
            row,
            {
                "genres": raw.get("genres", []),
                "artists": [raw["artist"]] if raw.get("artist") else [],
                "albums": [raw["album"]] if raw.get("album") else [],
            },
        )
    for show in acc.podcast_rollups["shows"].values():
        if title := show.get("show"):
            yield (
                _entry(
                    "podcast",
                    title,
                    show.get("image"),
                    _podcast_href(show),
                    show["minutes"],
                    show["plays"],
                    "plays",
                ),
                {},
            )


def _rank(row):
    return (row["minutes"], row["count"], row["title"].casefold())


def build_statistics_rankings(acc, user, platforms, start, end):
    """Rank actual activity and keep the leading contributors for drill-down."""
    keys = {
        entry["item_id"]
        for kind, rows in acc.top_played_by_type.items()
        if kind not in {MediaTypes.MUSIC.value, MediaTypes.PODCAST.value}
        for entry in rows.values()
    }
    items, tags = _read_metadata(user, keys)
    content = defaultdict(list)
    buckets = defaultdict(
        lambda: defaultdict(lambda: {"minutes": 0, "count": 0, "rows": []})
    )
    for source in (_ordinary_rows(acc, items, tags), _listening_rows(acc)):
        for row, memberships in source:
            if not row["minutes"] and not row["count"]:
                continue
            kind = row["kind"]
            content[kind].append(row)
            if not row["minutes"]:
                continue
            for dimension, names in memberships.items():
                names_by_key = {
                    str(name).strip().casefold(): str(name).strip()
                    for name in names
                    if name
                }
                for key, name in names_by_key.items():
                    bucket = buckets[dimension][(kind, key)]
                    bucket["title"] = name
                    bucket["minutes"] += row["minutes"]
                    bucket["count"] += 1
                    bucket["rows"].append(row)

    for platform in platforms:
        if not platform.get("contributors"):
            continue
        buckets["platforms"][("game", platform["name"].casefold())] = {
            "title": platform["name"],
            "minutes": platform["hours"] * 60,
            "count": platform["games"],
            "rows": [
                _entry(
                    "game",
                    row["title"],
                    row["image"],
                    row["href"],
                    row["minutes"],
                    key=f"platform:{platform['name']}:{row['href']}",
                )
                for row in platform["contributors"]
            ],
        }

    interests = {}
    contributor_rows = {}
    for dimension, groups in buckets.items():
        by_kind = defaultdict(list)
        for (kind, key), group in groups.items():
            leaders = sorted(group["rows"], key=_rank, reverse=True)[:RANKING_LIMIT]
            contributor_rows.update((row["key"], row) for row in leaders)
            by_kind[kind].append(
                {
                    "kind": kind,
                    "group": key,
                    **group,
                    "rows": [row["key"] for row in leaders],
                }
            )
        # Retain group totals so filters can rank a category shared by multiple
        # types, even when it wasn't a leader in any one type.
        interests[dimension] = dict(by_kind)
    available = set(user.get_enabled_media_types())
    rated = {
        kind: [
            _entry(
                kind,
                row.item.title,
                row.item.image,
                _item_href(row.item, kind),
                0,
                score=float(row.score),
                scoreLabel=f"{app_tags.score_display(row.score, user)}/{user.rating_scale_max}",
            )
            for row in _rated_titles(user, kind, start, end, RANKING_LIMIT)
        ]
        for kind in sorted(
            available - {MediaTypes.EPISODE.value, MediaTypes.SEASON.value}
        )
    }
    return {
        "rated": rated,
        "content": {
            kind: sorted(rows, key=_rank, reverse=True)[:RANKING_LIMIT]
            for kind, rows in content.items()
        },
        "interests": interests,
        "contributorRows": contributor_rows,
        "totals": dict(acc.minutes_by_type),
        "available": list(user.get_enabled_media_types()),
        "interestModes": {
            "genres": gettext("Genres"),
            "tags": gettext("Tags"),
            "years": gettext("Release Years"),
            "countries": gettext("Countries"),
            "languages": gettext("Languages"),
            "platforms": gettext("Platforms"),
            "artists": gettext("Artists"),
            "albums": gettext("Albums"),
        },
    }
