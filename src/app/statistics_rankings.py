"""Bounded title rankings and interest contributions for the Statistics opening."""

from collections import defaultdict
from itertools import islice

from django.conf import settings
from django.db.models import F
from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext

from app.history_artwork import attach_list_art
from app.models import Album, Artist, Item, ItemStudioCredit, ItemTag, MediaTypes
from app.statistics_day_builder import _country_name_from_code
from app.statistics_goal_cards import (
    _item_href,
    _music_track_href,
    _podcast_href,
    _rated_titles,
)
from app.stats_reading import _extract_item_authors, _fetch_reading_items_with_authors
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
            "provider_external_ids",
            # Your Media Story subjects (statistics_trends) read these from
            # the same batched metadata pass instead of a second query.
            "provider_keywords",
            "provider_franchise_name",
            "provider_franchise_ids",
            "provider_collection_name",
            "provider_collection_ids",
            "themes",
            "platforms",
        )
        items.update((row["id"], row) for row in rows)
        for item_id, name in ItemTag.objects.filter(
            item_id__in=batch,
            tag__user=user,
        ).values_list("item_id", "tag__name"):
            tags[item_id].append(name)
    return items, tags


def _ordinary_rows(acc, items, tags, studios, authors):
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
                unit = {"manga": "chapters", "comic": "issues"}.get(kind, "pages")
            elif kind == "boardgame":
                minutes = activity.get("duration_minutes", 0)
            elif kind == "game":
                unit = "sessions"
            href = app_tags.media_url({**item, "media_type": kind})
            # Credit order is the only primary-studio signal ItemStudioCredit
            # keeps: there is no developer/publisher role field, and providers
            # store a list index (IGDB) or nothing (TMDB, now name-ordered).
            studio_ranks = {}
            for index, name in enumerate(studios.get(item["id"], [])):
                if name:
                    studio_ranks.setdefault(str(name).strip().casefold(), index)
            row = _entry(
                kind,
                item["title"],
                item["image"],
                href,
                minutes,
                count,
                unit,
                _artItem={**item, "media_type": kind},
                _studioRanks=studio_ranks,
                channel=activity.get("channel", ""),
            )
            release = item["release_datetime"]
            memberships = {
                "genres": _coerce_genre_list(item["genres"]),
                "tags": tags[item["id"]],
                "years": [str(release.year)] if release else [],
                "decades": [_decade(release.year)] if release else [],
                "studios": studios.get(item["id"], []),
                "authors": authors.get(item["id"], []) if kind in READING else [],
                "countries": [
                    _country_label(item["country"])
                ]
                if item["country"]
                else [],
                "languages": _coerce_genre_list(item["languages"]),
            }
            yield row, memberships


def _decade(year):
    return gettext("%(year)ss") % {"year": year // 10 * 10}


INCIDENTAL_STUDIO_ROLES = ("porting", "supporting")


def _read_studios(item_ids):
    """Studio names per item in credit order, one batched query.

    A porting or supporting company is incidental, not a creative interest,
    so it is left out. An unknown role (older rows, other providers) stays.
    """
    studios = defaultdict(list)
    for batch in _batches(item_ids):
        rows = (
            ItemStudioCredit.objects.filter(item_id__in=batch)
            .exclude(role__in=INCIDENTAL_STUDIO_ROLES)
            .order_by(
                "item_id",
                F("sort_order").asc(nulls_last=True),
                "studio__name",
            )
            .values_list("item_id", "studio__name")
        )
        for item_id, name in rows:
            studios[item_id].append(name)
    return studios


def _read_album_years(tracks):
    album_ids = list({raw["album_id"] for raw in tracks if raw.get("album_id")})
    years = {}
    for batch in _batches(album_ids):
        years.update(
            (album_id, released.year)
            for album_id, released in Album.objects.filter(
                id__in=batch, release_date__isnull=False
            ).values_list("id", "release_date")
        )
    return years


def _country_label(name):
    """Give one country one row, whichever provider named it."""
    return {
        "united states of america": "United States",
        "united kingdom of great britain and northern ireland": "United Kingdom",
    }.get(name.casefold(), name)


def _read_artist_countries(tracks):
    artist_ids = list({raw["album_artist_id"] for raw in tracks if raw.get("album_artist_id")})
    countries = {}
    for batch in _batches(artist_ids):
        countries.update(
            (artist_id, _country_label(_country_name_from_code(code.upper())))
            for artist_id, code in Artist.objects.filter(id__in=batch)
            .exclude(country="")
            .exclude(country__isnull=True)
            .values_list("id", "country")
        )
    return countries


def _read_authors(item_ids):
    """Read author names per reading title, and the people who have a page."""
    authors, people = {}, {}
    for batch in _batches(item_ids):
        for item_id, item in _fetch_reading_items_with_authors(batch).items():
            credited = _extract_item_authors(item)
            authors[item_id] = [author["name"] for author in credited]
            for author in credited:
                if author.get("source") and author.get("person_id"):
                    people.setdefault(
                        author["name"].strip().casefold(), _author_profile(author)
                    )
    return authors, people


def _author_profile(author):
    return {
        "kind": "person",
        "source": author["source"],
        "personId": author["person_id"],
        "href": reverse(
            "person_detail",
            kwargs={
                "source": author["source"],
                "person_id": author["person_id"],
                "name": slugify(author["name"]) or "person",
            },
        ),
    }


def _listening_rows(acc, album_years, artist_countries):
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
                "decades": [_decade(album_years[raw["album_id"]])]
                if raw.get("album_id") in album_years
                else [],
                "countries": [artist_countries[raw["album_artist_id"]]]
                if raw.get("album_artist_id") in artist_countries
                else [],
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


def _add_untimed_authors(buckets, reading):
    """Keep authors whose books have pages read but no reading time."""
    for kind in READING:
        for author in (reading.get(kind) or {}).get("top_authors") or []:
            key = (kind, author["name"].strip().casefold())
            if key in buckets:
                continue
            buckets[key] = {
                "title": author["name"],
                "minutes": 0,
                "count": author["titles"],
                "rows": [],
            }
            if author.get("source") and author.get("person_id"):
                buckets[key]["person"] = _author_profile(author)


def _rank(row):
    return (row["minutes"], row["count"], row["title"].casefold())


def build_statistics_rankings(acc, user, platforms, start, end, reading=None):
    """Rank actual activity and keep the leading contributors for drill-down."""
    keys = {
        entry["item_id"]
        for kind, rows in acc.top_played_by_type.items()
        if kind not in {MediaTypes.MUSIC.value, MediaTypes.PODCAST.value}
        for entry in rows.values()
    }
    items, tags = _read_metadata(user, keys)
    content = defaultdict(list)
    video_channels = {}
    buckets = defaultdict(
        lambda: defaultdict(lambda: {"minutes": 0, "count": 0, "rows": []})
    )
    album_years = _read_album_years(acc.music_rollups["tracks"].values())
    artist_countries = _read_artist_countries(acc.music_rollups["tracks"].values())
    reading_ids = [
        entry["item_id"]
        for kind in READING
        for entry in acc.top_played_by_type.get(kind, {}).values()
    ]
    counts = {}
    authors, author_profiles = _read_authors(reading_ids)
    for source in (
        _ordinary_rows(acc, items, tags, _read_studios(list(keys)), authors),
        _listening_rows(acc, album_years, artist_countries),
    ):
        for row, memberships in source:
            if not row["minutes"] and not row["count"]:
                continue
            kind = row["kind"]
            # Summed before ranking limits, so Media Types totals are complete.
            plural = row["unit"] if row["unit"].endswith("s") or not row["unit"] else f"{row['unit']}s"
            total = counts.setdefault(kind, {"count": 0, "unit": plural})
            total["count"] += row["count"]
            channel_name = row.get("channel", "").strip()
            if kind == "video":
                # Top Content ranks channels. Channel-less watches cannot be
                # attributed, and include ads imported before ad filtering.
                if channel_name:
                    channel_key = channel_name.casefold()
                    channel = video_channels.get(channel_key)
                    if channel is None:
                        channel = {
                            **row,
                            "title": channel_name,
                            "key": f"channel:{channel_key}",
                        }
                        video_channels[channel_key] = channel
                    else:
                        channel["minutes"] += row["minutes"]
                        channel["count"] += row["count"]
            else:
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
                    if dimension == "studios":
                        # The full canonical title set and best credit rank let
                        # the shared ranking merge collapse studios whose
                        # contribution is exactly identical. Leaders alone
                        # cannot prove that once a bucket passes the limit.
                        rank = row.get("_studioRanks", {}).get(key)
                        if rank is not None:
                            bucket["creditRank"] = min(
                                bucket.get("creditRank", rank), rank
                            )
                        item_id = (row.get("_artItem") or {}).get("id")
                        canonical = (
                            f"{kind}:{item_id}" if item_id is not None else row["key"]
                        )
                        bucket.setdefault("titleKeys", set()).add(canonical)

    for (_, key), bucket in buckets["authors"].items():
        if key in author_profiles:
            bucket["person"] = author_profiles[key]
    _add_untimed_authors(buckets["authors"], reading or {})

    for channel in video_channels.values():
        channel["unit"] = "play" if channel["count"] == 1 else "plays"
        content["video"].append(channel)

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
                    _artItem={**items[row["item_id"]], "media_type": "game"}
                    if row.get("item_id") in items
                    else None,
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
            entry = {
                "kind": kind,
                "group": key,
                **group,
                "rows": [row["key"] for row in leaders],
            }
            if isinstance(entry.get("titleKeys"), set):
                entry["titleKeys"] = sorted(entry["titleKeys"])
            by_kind[kind].append(entry)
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
                _artItem={
                    "id": row.item_id,
                    "source": row.item.source,
                    "media_id": row.item.media_id,
                    "media_type": kind,
                },
            )
            for row in _rated_titles(user, kind, start, end, RANKING_LIMIT)
        ]
        for kind in sorted(
            available - {MediaTypes.EPISODE.value, MediaTypes.SEASON.value}
        )
    }
    content = {
        kind: sorted(rows, key=_rank, reverse=True)[:RANKING_LIMIT]
        for kind, rows in content.items()
        if rows
    }
    retained = [row for rows in content.values() for row in rows]
    retained.extend(row for rows in rated.values() for row in rows)
    retained.extend(contributor_rows.values())
    art_entries = []
    for row in retained:
        row.pop("_studioRanks", None)
        item = row.pop("_artItem", None)
        if item:
            row["artItemId"] = item["id"]
            art_entries.append((row, {"item": item, "media_type": row["kind"]}))
    for batch in _batches(art_entries):
        attach_list_art([{"entries": [entry for _, entry in batch]}])
    for row, entry in art_entries:
        if entry.get("landscape"):
            row["landscape"] = app_tags.image_url(entry["landscape"])

    return {
        "rated": rated,
        "content": content,
        "interests": interests,
        "contributorRows": contributor_rows,
        "totals": dict(acc.minutes_by_type),
        "counts": counts,
        "typeLabels": {
            kind: app_tags.media_type_readable_plural(kind)
            for kind in acc.minutes_by_type
        },
        "available": list(user.get_enabled_media_types()),
        "interestModes": _interest_modes(),
    }


def _interest_modes():
    return {
        "genres": gettext("Genres"),
        "tags": gettext("Tags"),
        "studios": gettext("Studios"),
        "authors": gettext("Authors"),
        "years": gettext("Release Years"),
        "decades": gettext("Decades"),
        "countries": gettext("Countries"),
        "languages": gettext("Languages"),
        "platforms": gettext("Platforms"),
        "artists": gettext("Artists"),
        "albums": gettext("Albums"),
    }


def refresh_ranking_artwork(data):
    """Update artwork and localize cached headings for the current request."""
    rankings = data.get("rankings") or {}
    if rankings.get("interestModes"):
        rankings["interestModes"].update(_interest_modes())
    for kind in rankings.get("typeLabels") or {}:
        if kind in MediaTypes.values:
            rankings["typeLabels"][kind] = app_tags.media_type_readable_plural(kind)
    rows = list(rankings.get("contributorRows", {}).values())
    for group in ("content", "rated"):
        for entries in rankings.get(group, {}).values():
            rows.extend(entries)
    type_labels = {kind: app_tags.media_type_readable(kind) for kind in MediaTypes.values}
    for row in rows:
        if row.get("kind") in type_labels:
            row["typeLabel"] = type_labels[row["kind"]]
    entries = [
        (row, {"item": {"id": row["artItemId"]}, "media_type": row["kind"]})
        for row in rows
        if row.get("artItemId") and row.get("kind")
    ]
    for batch in _batches(entries):
        attach_list_art([{"entries": [entry for _, entry in batch]}])
    for row, entry in entries:
        if entry.get("landscape"):
            row["landscape"] = app_tags.image_url(entry["landscape"])
