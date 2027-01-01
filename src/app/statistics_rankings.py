"""Bounded title rankings and interest contributions for the Statistics opening."""

from collections import defaultdict
from hashlib import sha256
from itertools import islice

from django.conf import settings
from django.db.models import F
from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext, gettext_noop

from app import statistics_title_facts
from app.history_artwork import attach_list_art
from app.models import (
    Album,
    Artist,
    CollectionEntry,
    Item,
    ItemStudioCredit,
    ItemTag,
    MediaTypes,
    Music,
    Tag,
)
from app.statistics_day_builder import _country_name_from_code
from app.statistics_goal_cards import (
    _item_href,
    _music_track_href,
    _podcast_href,
    _rated_titles,
)
from app.stats_reading import _extract_item_authors, _fetch_reading_items_with_authors
from app.stats_utils import _coerce_genre_list, franchise_names
from app.templatetags import app_tags

RANKING_LIMIT = 20
METADATA_BATCH_SIZE = 400
FIVE_POINT_SCALE = 5
READING = {"book", "comic", "manga"}
INTEREST_DIMENSIONS = {
    "genres": gettext_noop("Genres"), "tags": gettext_noop("Tags"),
    "studios": gettext_noop("Studios"), "authors": gettext_noop("Authors"),
    "years": gettext_noop("Release Years"), "decades": gettext_noop("Decades"),
    "franchises": gettext_noop("Franchises"),
    "countries": gettext_noop("Countries"), "languages": gettext_noop("Languages"),
    "platforms": gettext_noop("Platforms"), "artists": gettext_noop("Artists"),
    "albums": gettext_noop("Albums"), "mediaTypes": gettext_noop("Media Types"),
}


def resolved_platform(platforms, collection_resolution):
    """Prefer a collection choice, then unambiguous catalog data."""
    if collection_resolution and collection_resolution.strip():
        return collection_resolution.strip()
    names = [str(name).strip() for name in platforms if str(name).strip()] if isinstance(platforms, list) else []
    return names[0] if len(names) == 1 else ""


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


def _load_rows(item_ids):
    rows = {}
    for batch in _batches(item_ids):
        for row in Item.objects.filter(pk__in=batch).values(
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
            "season_number",
        ):
            rows[row["id"]] = row
    return rows


def _read_track_tags(user, tracks):
    """Return each listened track's tags, keyed by its library entry id."""
    music_ids = [raw["id"] for raw in tracks if raw.get("id")]
    item_by_music = {}
    for batch in _batches(music_ids):
        item_by_music.update(
            Music.objects.filter(user=user, id__in=batch).values_list("id", "item_id"),
        )
    tags = _read_tags(user, list(set(item_by_music.values())))
    return {music_id: tags.get(item_id, []) for music_id, item_id in item_by_music.items()}


def _read_tags(user, item_ids):
    """Return the viewer's tag names for each item."""

    def load_tags(missing):
        names = {item_id: [] for item_id in missing}
        for batch in _batches(missing):
            for item_id, name in ItemTag.objects.filter(
                item_id__in=batch,
                tag__user=user,
            ).values_list("item_id", "tag__name"):
                names[item_id].append(name)
        return names

    kept = statistics_title_facts.read_through("tags", item_ids, load_tags, user.pk)
    return defaultdict(list, {item_id: names for item_id, names in kept.items() if names})


def _read_metadata(user, item_ids):
    item_ids = list(item_ids)
    items = statistics_title_facts.read_through("row", item_ids, _load_rows)
    return items, _read_tags(user, item_ids)


def _item_memberships(item, kind, tags, studios, authors):
    item_id = item["id"]
    release = item["release_datetime"]
    return {
        "genres": _coerce_genre_list(item["genres"]),
        "tags": tags.get(item_id, []),
        "years": [str(release.year)] if release else [],
        "decades": [_decade(release.year)] if release else [],
        "franchises": franchise_names(item),
        "studios": studios.get(item_id, []),
        "authors": authors.get(item_id, []) if kind in READING else [],
        "countries": [_country_label(item["country"])] if item["country"] else [],
        "languages": _coerce_genre_list(item["languages"]),
    }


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
            yield row, _item_memberships(item, kind, tags, studios, authors)


def _decade(year):
    return f"{year // 10 * 10}s"


INCIDENTAL_STUDIO_ROLES = ("porting", "supporting")


def _read_studios(item_ids):
    """Studio names per item in credit order, one batched query.

    A porting or supporting company is incidental, not a creative interest,
    so it is left out. An unknown role (older rows, other providers) stays.
    """
    kept = statistics_title_facts.read_through("studios", item_ids, _load_studios)
    return defaultdict(list, kept)


def _load_studios(item_ids):
    studios = {}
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
            studios.setdefault(item_id, []).append(name)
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


def _listening_rows(acc, album_years, artist_countries, track_tags):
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
                "tags": track_tags.get(raw.get("id"), []),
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


def _collection_platforms(user, item_ids):
    return {
        item_id: resolution
        for batch in _batches(item_ids)
        for item_id, resolution in CollectionEntry.objects.filter(user=user, item_id__in=batch)
        .values_list("item_id", "resolution")
        if resolution and resolution.strip()
    }


def _rated_music_metadata(metas, user):
    """Read track and album credits even when they have no timed listening."""
    tracks, albums = {}, {}
    item_ids = {meta["item_id"] for meta in metas if meta.get("item_id") is not None}
    album_ids = {meta["album_id"] for meta in metas if meta.get("album_id")}
    for batch in _batches(item_ids):
        for row in Music.objects.filter(user=user, item_id__in=batch).order_by("item_id", "-updated_at", "-pk").values(
            "item_id", "artist__name", "artist__country", "artist__genres",
            "album_id", "album__title", "album__image", "album__release_date", "album__genres",
            "album__artist_id", "album__artist__name", "album__artist__country", "album__artist__genres", "track__genres",
        ):
            tracks.setdefault(row["item_id"], row)
    for batch in _batches(album_ids):
        for row in Album.objects.filter(pk__in=batch).values(
            "id", "title", "image", "release_date", "genres", "artist_id",
            "artist__name", "artist__country",
        ):
            albums[row["id"]] = row
    return tracks, albums


def _music_memberships(artist, country, genres, release, album):
    return {
        "genres": _coerce_genre_list(genres or []),
        "years": [str(release.year)] if release else [],
        "decades": [_decade(release.year)] if release else [],
        "countries": [_country_label(_country_name_from_code(country.upper()))] if country else [],
        "artists": [artist] if artist else [],
        "albums": [album] if album else [],
    }


def _rated_interest_rows(rating_items, items, tags, studios, authors, platforms, tracks, albums, user, scale):
    """Use exactly the distribution's range population, including untimed scores."""
    for kind, entries in rating_items.items():
        for identity, meta in entries.items():
            if meta.get("score") is None:
                continue
            item_id = meta.get("item_id")
            item = items.get(item_id)
            memberships = {}
            image, href, art_item = "", "", None
            if kind == MediaTypes.MUSIC.value:
                track = tracks.get(item_id) or {}
                album = albums.get(meta.get("album_id")) or {}
                if album:
                    artist = album.get("artist__name")
                    memberships = _music_memberships(artist, album.get("artist__country"),
                        album.get("genres"), album.get("release_date"), album.get("title"))
                    if item_id is not None:
                        memberships["tags"] = tags.get(item_id, [])
                    title, image = album["title"], album["image"]
                    href = app_tags.music_album_url({"id": album["id"], "title": title,
                        "artist_id": album["artist_id"], "artist_name": artist or ""})
                else:
                    artist = track.get("artist__name") or track.get("album__artist__name")
                    country = track.get("artist__country") or track.get("album__artist__country")
                    genres = (track.get("album__genres") or track.get("artist__genres")
                              or track.get("album__artist__genres") or track.get("track__genres"))
                    memberships = _music_memberships(artist, country, genres,
                        track.get("album__release_date"), track.get("album__title"))
                    if item:
                        memberships = {**_item_memberships(item, kind, tags, studios, authors), **memberships}
                    title = item["title"] if item else ""
                    image = track.get("album__image") or (item or {}).get("image", "")
                    href = _music_track_href({"album_id": track.get("album_id"),
                        "album": track.get("album__title"), "album_artist_id": track.get("album__artist_id"),
                        "album_artist_name": track.get("album__artist__name")})
            elif item:
                title = item["title"]
                memberships = _item_memberships(item, kind, tags, studios, authors)
                if kind == MediaTypes.GAME.value:
                    platform = resolved_platform(item["platforms"], platforms.get(item_id))
                    memberships["platforms"] = [platform] if platform else []
            else:
                continue
            if item:
                href = href or app_tags.media_url({**item, "media_type": meta.get("media_type") or kind,
                    "route_media_type": meta.get("stats_media_type")})
                art_item = {**item, "media_type": kind}
                image = image or item["image"]
            if not title:
                continue
            score = float(meta["score"])
            row = _entry(kind, title, image, href, 0, key=f"rating:{kind}:{identity}",
                score=score / (2 if scale == FIVE_POINT_SCALE else 1),
                scoreLabel=f"{app_tags.score_display(score, user)}/{scale}", _artItem=art_item)
            memberships["mediaTypes"] = [app_tags.media_type_readable_plural(kind)]
            yield row, memberships, round(score * 10)


def build_statistics_rankings(acc, user, platforms, start, end, reading=None, *, rating_items=None, score_scale_max=10):
    """Rank actual activity and keep the leading contributors for drill-down."""
    keys = {
        entry["item_id"]
        for kind, rows in acc.top_played_by_type.items()
        if kind not in {MediaTypes.MUSIC.value, MediaTypes.PODCAST.value}
        for entry in rows.values()
    }
    rating_items = rating_items or {}
    rated_metas = [meta for entries in rating_items.values() for meta in entries.values()
                   if meta.get("score") is not None]
    keys.update(meta["item_id"] for meta in rated_metas if meta.get("item_id") is not None)
    items, tags = _read_metadata(user, keys)
    content = defaultdict(list)
    video_channels = {}
    buckets = defaultdict(
        lambda: defaultdict(lambda: {"minutes": 0, "count": 0, "rows": []})
    )
    album_years = _read_album_years(acc.music_rollups["tracks"].values())
    artist_countries = _read_artist_countries(acc.music_rollups["tracks"].values())
    track_tags = _read_track_tags(user, acc.music_rollups["tracks"].values())
    reading_ids = [
        entry["item_id"]
        for kind in READING
        for entry in acc.top_played_by_type.get(kind, {}).values()
    ]
    reading_ids.extend(meta["item_id"] for kind in READING
                       for meta in rating_items.get(kind, {}).values()
                       if meta.get("score") is not None and meta.get("item_id") is not None)
    counts = {}
    authors, author_profiles = _read_authors(reading_ids)
    studios = _read_studios(list(keys))
    for source in (
        _ordinary_rows(acc, items, tags, studios, authors),
        _listening_rows(acc, album_years, artist_countries, track_tags),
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
                if dimension not in INTEREST_DIMENSIONS:
                    continue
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
    rating_buckets = defaultdict(lambda: defaultdict(lambda: {
        "scoreTenths": 0, "count": 0, "rows": [],
    }))
    game_ids = [meta["item_id"] for meta in rating_items.get("game", {}).values()
                if meta.get("score") is not None and meta.get("item_id") is not None]
    collection_platforms = _collection_platforms(user, game_ids)
    music_metas = [meta for meta in rating_items.get("music", {}).values()
                   if meta.get("score") is not None]
    tracks, albums = _rated_music_metadata(music_metas, user)
    for row, memberships, tenths in _rated_interest_rows(
        rating_items, items, tags, studios, authors, collection_platforms,
        tracks, albums, user, score_scale_max,
    ):
        kind = row["kind"]
        for dimension, names in memberships.items():
            if dimension not in INTEREST_DIMENSIONS:
                continue
            for key, name in {str(name).strip().casefold(): str(name).strip()
                              for name in names if name}.items():
                bucket = rating_buckets[dimension][(kind, key)]
                bucket["title"] = name
                bucket["scoreTenths"] += tenths
                bucket["count"] += 1
                bucket["rows"].append(row)
                if dimension == "studios":
                    item_id = (row.get("_artItem") or {}).get("id")
                    rank = next((i for i, studio in enumerate(studios.get(item_id, []))
                                 if studio.strip().casefold() == key), None)
                    if rank is not None:
                        bucket["creditRank"] = min(bucket.get("creditRank", rank), rank)
    rating_interests, rating_contributors = {}, {}
    for dimension, groups in rating_buckets.items():
        by_kind = defaultdict(list)
        for (kind, key), group in groups.items():
            rows = group.pop("rows")
            if dimension == "studios":
                # A digest preserves equality of complete title sets without
                # shipping every title key for every studio.
                keys = "\0".join(sorted(row["key"] for row in rows))
                group["titleKeys"] = [sha256(keys.encode()).hexdigest()]
            leaders = sorted(rows, key=lambda row: (-row["score"], row["title"].casefold(), row["key"]))[:RANKING_LIMIT]
            rating_contributors.update((row["key"], row) for row in leaders)
            by_kind[kind].append({"kind": kind, "group": key, **group,
                "rows": [row["key"] for row in leaders]})
        rating_interests[dimension] = dict(by_kind)
    _present_tags(user, interests, rating_interests)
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
    retained.extend(rating_contributors.values())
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
        "ratingInterests": rating_interests,
        "ratingContributorRows": rating_contributors,
        "ratingScale": score_scale_max,
        "totals": dict(acc.minutes_by_type),
        "counts": counts,
        "typeLabels": {
            kind: app_tags.media_type_readable_plural(kind)
            for kind in acc.minutes_by_type
        },
        "available": list(user.get_enabled_media_types()),
        "interestModes": {key: gettext(label) for key, label in INTEREST_DIMENSIONS.items()},
    }


def _present_tags(user, *interest_groups):
    """Show each tag's display name and artwork in place of its raw name."""
    if not any(groups.get("tags") for groups in interest_groups):
        return
    decorated = {
        tag.name.strip().casefold(): tag
        for tag in Tag.objects.filter(user=user).exclude(
            display_name="", cover_image=""
        )
    }
    for interests in interest_groups:
        for rows in interests.get("tags", {}).values():
            for group in rows:
                tag = decorated.get(group["group"])
                if tag is None:
                    continue
                group["title"] = tag.label
                if tag.cover_image:
                    group["cover"] = app_tags.image_url(tag.cover_image)


def refresh_ranking_artwork(data):
    """Pick up background artwork after the statistics snapshot was built."""
    rankings = data.get("rankings") or {}
    if rankings.get("interestModes"):
        rankings["interestModes"].update(
            countries=gettext("Countries"), languages=gettext("Languages")
        )
    rows = list(rankings.get("contributorRows", {}).values())
    rows.extend(rankings.get("ratingContributorRows", {}).values())
    for group in ("content", "rated"):
        for entries in rankings.get(group, {}).values():
            rows.extend(entries)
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
