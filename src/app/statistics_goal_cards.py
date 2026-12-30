"""Goal cards for the shared Statistics Highlights rail."""

from collections import defaultdict
from urllib.parse import urlencode

from django.apps import apps
from django.db.models import F
from django.urls import reverse
from django.utils.translation import gettext, ngettext

from app import stats_utils
from app.models import Status
from app.templatetags import app_tags

READING = {"book", "comic", "manga"}
LISTENING = {"music", "podcast"}
GAME_TYPES = {"game", "boardgame"}


def _count(count, singular, plural):
    return ngettext(singular, plural, count) % {"count": count}


def _card(key, label, title, metric, *, image="", href="", subtitle="", person=None):
    return {
        "key": key,
        "label": label,
        "title": title,
        "metric": metric,
        "subtitle": subtitle,
        "image": app_tags.image_url(image)
        if image and not image.startswith("data:")
        else "",
        "href": href,
        "person": person,
    }


def _item_href(item, media_type):
    return (
        app_tags.media_url(
            {
                "source": item.source,
                "media_id": item.media_id,
                "title": item.title,
                "media_type": media_type,
            }
        )
        if item and item.media_id
        else ""
    )


def _rated_titles(user, media_type, start, end, limit):
    model_names = ("anime", "tv") if media_type == "anime" else (media_type,)
    candidates = []
    for model_name in model_names:
        rows = apps.get_model("app", model_name).objects.filter(
            user=user, score__isnull=False
        )
        if model_name == "tv":
            if media_type == "anime":
                rows = rows.filter(item__library_media_type="anime")
            else:
                rows = rows.exclude(item__library_media_type="anime")
        if start:
            rows = rows.filter(scored_at__gte=start)
        if end:
            rows = rows.filter(scored_at__lte=end)
        rated = (
            rows.select_related("item")
            .only(
                "score",
                "scored_at",
                "status",
                "item__source",
                "item__media_id",
                "item__title",
                "item__image",
            )
            .order_by("-score", F("scored_at").desc(nulls_last=True), "pk")
        )[:limit]
        candidates.extend(rated)
    return sorted(candidates, key=_rating_rank, reverse=True)[:limit]


def _top_rating(user, media_type, start, end):
    return next(iter(_rated_titles(user, media_type, start, end, 1)), None)


def _rating_rank(row):
    return row.score, row.scored_at.timestamp() if row.scored_at else 0


def _rating_card(row, media_type, user):
    item = row.item
    return _card(
        "rated",
        gettext("Highest Rated"),
        item.title,
        f"{app_tags.score_display(row.score, user)}/{user.rating_scale_max}",
        image=item.image,
        href=_item_href(item, media_type),
        subtitle=gettext("Completed") if row.status == Status.COMPLETED.value else "",
    )


def _music_track_href(track):
    if not track.get("album_id"):
        return ""
    return app_tags.music_album_url(
        {
            "id": track["album_id"],
            "title": track.get("album") or "",
            "artist_id": track.get("album_artist_id"),
            "artist_name": track.get("album_artist_name") or "",
        }
    )


def _podcast_href(show):
    if show.get("podcast_uuid"):
        return app_tags.media_url(
            {
                "source": "pocketcasts",
                "media_type": "podcast",
                "media_id": show["podcast_uuid"],
                "title": show.get("show") or "Podcast",
            }
        )
    return (
        reverse("podcast_show_detail", args=[show["show_id"]])
        if show.get("show_id")
        else ""
    )


def _most_engaged(data, media_type):
    label = gettext("Most Watched")

    if media_type in LISTENING:
        rows = data.get(f"{media_type}_consumption") or {}
        options = (
            rows.get("top_tracks" if media_type == "music" else "most_listened") or []
        )
        if options:
            row = options[0]
            title = row.get("title") or row.get("show") or row.get("name")
            href = (
                _music_track_href(row) if media_type == "music" else _podcast_href(row)
            )
            minutes = row.get("minutes", 0)
            if title and minutes > 0:
                return minutes, _card(
                    "engagement",
                    gettext("Top Track")
                    if media_type == "music"
                    else gettext("Top Podcast"),
                    title,
                    _duration(minutes),
                    image=row.get("album_image") or row.get("image") or "",
                    href=href,
                    subtitle=stats_utils.format_statistics_plays(row.get("plays", 0), media_type),
                )
    ranked = data.get("top_played") or {}
    timed_boardgames = (
        ranked.get("boardgame_by_time") if media_type == "boardgame" else None
    )
    entries = timed_boardgames or ranked.get(media_type) or []
    if not entries:
        return None
    row = entries[0]
    item = getattr(row["media"], "item", None)
    if not item:
        return None
    minutes = row.get("total_time_minutes", 0)
    if media_type in READING:
        label = gettext("Most Read")
        amount = round(row.get("reading_units", 0))
        unit = (
            ("%(count)s chapter", "%(count)s chapters")
            if media_type == "manga"
            else ("%(count)s page", "%(count)s pages")
        )
        secondary = _count(amount, *unit) if amount else ""
    elif media_type in ("tv", "anime"):
        secondary = _count(
            row.get("episode_count", 0), "%(count)s episode", "%(count)s episodes"
        )
    else:
        if media_type in GAME_TYPES:
            label = gettext("Most Played")
        elif media_type in LISTENING:
            label = gettext("Most Listened")
        plays = row.get("play_count", 0)
        if media_type == "game":
            secondary = _count(plays, "%(count)s session", "%(count)s sessions")
        else:
            secondary = stats_utils.format_statistics_plays(plays, media_type)
        if not plays:
            secondary = ""
    count_only = media_type == "boardgame" and not timed_boardgames
    metric = secondary if count_only else _duration(minutes)
    return (0 if count_only else minutes), _card(
        "engagement",
        label,
        item.title,
        metric,
        image=item.image,
        href=_item_href(item, media_type),
        subtitle="" if count_only else secondary,
    )


def _person_card(key, label, row, title_count):
    source, person_id = row.get("source"), row.get("person_id")
    href = (
        reverse(
            "person_detail",
            kwargs={
                "source": source,
                "person_id": person_id,
                "name": app_tags.slug(row["name"]) or "person",
            },
        )
        if source and person_id
        else ""
    )
    return _card(
        key,
        label,
        row["name"],
        _count(title_count, "%(count)s title", "%(count)s titles"),
        image=row.get("image") or "",
        href=href,
        person={"source": source, "personId": str(person_id)} if href else None,
        subtitle=row.get("formatted_units") or "",
    )


def _credited_person(talent, media_type, buckets, label):
    ranks = (
        (talent.get("highlights_by_type") or {}).get(media_type)
        or talent.get("by_sort", {}).get("time")
        or talent
    )
    candidates = [
        (
            row.get("minutes_by_type", {}).get(media_type, 0),
            row.get("titles_by_type", {}).get(media_type, 0),
            row,
        )
        for bucket in buckets
        for row in ranks.get(bucket, ())
    ]
    minutes, titles, row = max(
        candidates, key=lambda entry: entry[:2], default=(0, 0, None)
    )
    if not minutes or not titles:
        return None
    card = _person_card("creator", label, row, titles)
    return _rank(
        {
            **card,
            "metric": _duration(minutes),
            "subtitle": card["metric"],
        },
        minutes,
        titles,
    )


def _duration(minutes):
    if not minutes or minutes <= 0:
        return ""
    if minutes < 1:
        return gettext("<1m")
    hours, mins = divmod(int(minutes), 60)
    parts = []
    if hours:
        parts.append(gettext("%(value)sh") % {"value": hours})
    if mins:
        parts.append(gettext("%(value)sm") % {"value": mins})
    return " ".join(parts)


def _rank(card, *rank):
    return {**card, "rank": rank}


def _most_rewatched(data):
    rows = (data.get("top_played") or {}).get("movie_by_repeat") or []
    row = next(
        (entry for entry in rows if getattr(entry.get("media"), "item", None)), None
    )
    if not row:
        return None
    item = row["media"].item
    plays = row["play_count"]
    return _rank(
        _card(
            "revisited",
            gettext("Most Rewatched"),
            item.title,
            _count(plays, "%(count)s play", "%(count)s plays"),
            image=item.image,
            href=_item_href(item, "movie"),
            subtitle=_duration(row["total_time_minutes"]),
        ),
        plays,
        row["total_time_minutes"],
    )


def _illustrated(card, artwork):
    choices = []
    for cover in (artwork, *artwork.get("alternates", [])):
        image = cover.get("image")
        if image and not image.startswith("data:"):
            choices.append(
                {
                    "image": app_tags.image_url(image),
                    "href": _podcast_href(cover["podcast_show"])
                    if cover.get("podcast_show")
                    else cover.get("href", ""),
                    "minutes": cover.get("minutes", 0),
                }
            )
    choices.sort(key=lambda cover: cover["minutes"], reverse=True)
    if choices:
        card = {
            **card,
            "image": choices[0]["image"],
            "href": choices[0]["href"],
            "artworkChoices": choices,
        }
    return card


def _genre_card(row, artwork):
    minutes = row.get("minutes") or 0
    return _rank(
        _illustrated(
            _card(
                "genre",
                gettext("Top Genre"),
                row["name"],
                _duration(minutes) or row.get("formatted_units") or "",
            ),
            artwork,
        ),
        minutes,
        row.get("units", 0),
    )


def _history_moments(highlights, user):
    def moment(key, label, entry, metric, href=None):
        item = entry.get("item")
        detail_href = app_tags.media_url(item) if item else ""
        poster = (
            item.get("image")
            if isinstance(item, dict)
            else getattr(item, "image", None)
        )
        return {
            **_card(
                key,
                label,
                entry["title"],
                metric,
                image=poster or entry.get("image") or "",
                href=href or detail_href,
            ),
            "momentTime": entry["played_at"].timestamp()
            if hasattr(entry.get("played_at"), "timestamp")
            else 0,
            "detailHref": detail_href,
        }

    for key, label in (
        ("first_play", gettext("First Play")),
        ("last_play", gettext("Last Play")),
    ):
        entry = highlights.get(key) or {}
        if entry.get("title"):
            date = entry.get("played_at")
            yield moment(
                key, label, entry, app_tags.date_format(date, user) if date else ""
            )

    legacy = highlights.get("today_card") or {}
    for key, label, release in (
        ("today_release", gettext("Today in History"), True),
        ("today_personal", gettext("Today in Your History"), False),
    ):
        source = highlights.get(key) or (
            legacy if bool(legacy.get("use_release_url")) == release else {}
        )
        entry = source.get("entry") or {}
        if not entry.get("title"):
            continue
        year = source.get("year")
        date_label = (
            gettext("Released in %(year)s")
            if release
            else gettext("Played in %(year)s")
        )
        params = {
            name: highlights[f"today_{name}"]
            for name in ("month", "day")
            if highlights.get(f"today_{name}")
        }
        if release:
            params["history_mode"] = "release"
        yield moment(
            key,
            label,
            entry,
            date_label % {"year": year} if year else "",
            f"{reverse('history')}?{urlencode(params)}",
        )


def _music_card(row, key, label, href):
    title = row.get("name") or row.get("title")
    if not title or not row.get("minutes"):
        return None
    count = row.get("plays", 0)
    return _rank(
        _card(
            key,
            label,
            title,
            _duration(row["minutes"]),
            image=row.get("image") or "",
            href=href(row),
            subtitle=stats_utils.format_statistics_plays(count, "music") if count else "",
        ),
        row["minutes"],
        count,
    )


def _specific_cards(kind, section, artwork, talent):
    if kind == "music":
        for field, key, label, href in (
            (
                "top_artists",
                "creator",
                gettext("Top Artist"),
                app_tags.music_artist_url,
            ),
            ("top_albums", "album", gettext("Top Album"), app_tags.music_album_url),
        ):
            rows = section.get(field) or []
            if rows and (card := _music_card(rows[0], key, label, href)):
                yield card
    elif kind == "game" and (platforms := section.get("platform_breakdown")):
        row = platforms[0]
        image = row.get("artwork") or {}
        yield _rank(
            _illustrated(
                _card(
                    "platform",
                    gettext("Top Platform"),
                    row["name"],
                    _duration(row["hours"] * 60),
                    subtitle=_count(row["games"], "%(count)s game", "%(count)s games"),
                ),
                image,
            ),
            row["hours"] * 60,
        )
    elif kind == "video" and (channels := section.get("top_channels")):
        row = channels[0]
        representative = artwork.get(f"channel:{row['name'].casefold()}", {})
        yield _rank(
            _illustrated(
                _card(
                    "creator",
                    gettext("Top Channel"),
                    row["name"],
                    _duration(row["minutes"]),
                    subtitle=_count(
                        row["titles"], "%(count)s video", "%(count)s videos"
                    ),
                ),
                representative,
            ),
            row["minutes"],
        )
    elif kind in READING:
        authors = section.get("top_authors_by_time") or section.get("top_authors") or []
        if authors:
            author = authors[0]
            card = _person_card(
                "creator", gettext("Top Author"), author, author["titles"]
            )
            if section.get("top_authors_by_time"):
                yield _rank(
                    {
                        **card,
                        "metric": _duration(author["units"]),
                        "subtitle": card["metric"],
                    },
                    author["units"],
                    author["titles"],
                )
            else:
                yield _rank(card, 0, author["titles"])
    elif kind in {"movie", "tv", "anime"}:
        if kind == "movie" and (
            director := _credited_person(
                talent, kind, ("top_directors",), gettext("Top Director")
            )
        ):
            yield director
        label = gettext("Top Voice Actor") if kind == "anime" else gettext("Top Actor")
        if actor := _credited_person(
            talent, kind, ("top_actors", "top_actresses"), label
        ):
            yield {**actor, "key": "actor"} if kind == "movie" else actor
        if kind == "movie" and (decades := section.get("top_decades")):
            row = decades[0]
            representative = artwork.get(f"decade:{row['label']}", {})
            yield _rank(
                _illustrated(
                    _card(
                        "decade",
                        gettext("Favorite Decade"),
                        row["label"],
                        _duration(row["minutes"]),
                    ),
                    representative,
                ),
                row["minutes"],
            )


def _scope(card, kind):
    return {**card, "mediaType": kind}


def _genre_candidates(section, artwork):
    return [
        {
            **_genre_card(row, artwork.get(f"genre:{row['name'].casefold()}", {})),
            "genre": row["name"].casefold(),
            "artworkMinutes": artwork.get(f"genre:{row['name'].casefold()}", {}).get(
                "minutes", 0
            ),
        }
        for row in section.get("highlight_genres", section.get("top_genres", []))
    ]


def _leading_genre(genre_candidates):
    totals = defaultdict(float)
    covers = {}
    options = defaultdict(list)
    for row in genre_candidates:
        minutes = row["rank"][0]
        if not minutes:
            continue
        key = row["genre"]
        totals[key] += minutes
        options[key].extend(row.get("artworkChoices", []))
        old = covers.get(key)
        if old is None or (bool(row["image"]), row["artworkMinutes"]) > (
            bool(old["image"]),
            old["artworkMinutes"],
        ):
            covers[key] = row
    if totals:
        winner = max(totals, key=totals.get)
        return {
            **covers[winner],
            "metric": _duration(totals[winner]),
            "artworkChoices": sorted(
                options[winner], key=lambda cover: cover["minutes"], reverse=True
            ),
        }
    return None


def _distinct_artwork(cards):
    """Reserve literal title covers, then prefer an unused example for each aggregate."""
    images, hrefs = set(), set()

    def keys(cover):
        return cover["image"], cover["href"]

    def reserve(cover):
        image, href = keys(cover)
        if image:
            images.add(image)
        if href:
            hrefs.add(href)

    def unused(cover):
        image, href = keys(cover)
        return image not in images and (not href or href not in hrefs)

    alternatives = []
    for card in cards:
        if choices := card.get("artworkChoices"):
            alternatives.append((card, choices))
        else:
            reserve(card)
    # Give groups with fewer alternatives first pick. Keep the card order and
    # every category's title and metrics regardless of the cover selected.
    for card, choices in sorted(
        alternatives, key=lambda entry: sum(unused(cover) for cover in entry[1])
    ):
        if cover := next((cover for cover in choices if unused(cover)), None):
            card.update(image=cover["image"], href=cover["href"])
        reserve(card)
    return cards


def _merge_title_winners(cards):
    """Keep distinctions on the winner even when another category has the same title."""
    results = []
    seen = {}
    for candidate in cards:
        if not candidate:
            continue
        card = {**candidate}
        href = card["href"]
        if card["key"] in {"engagement", "rated", "revisited"} and href:
            if previous := seen.get(href):
                previous["label"] += f" · {card['label']}"
                previous["subtitle"] = card["metric"] or previous["subtitle"]
                continue
            seen[href] = card
        results.append(card)
    return _distinct_artwork(results[:6])


def build_goal_cards(data, user, start, end, *, media_types=None):
    """Shared goal candidates and separately ordered memories for Web and Expo.

    ``media_types`` limits the catalog to those statistics buckets; omitted
    keeps every enabled type, which is the page's own behavior.
    """
    enabled = set(user.get_enabled_media_types()) | {"tv", "movie", "anime", "game"}
    if media_types is not None:
        enabled &= set(media_types)
    by_type, candidates_by_type, genre_by_type, medium_by_type, memories = (
        {},
        {},
        {},
        {},
        {},
    )
    artwork_by_type = data.get("highlight_artwork") or {}
    legacy_artwork = data.get("highlight_genre_artwork") or {}
    talent = data.get("top_talent") or {}
    minutes_by_type = data.get("minutes_per_media_type") or {}
    moments_by_type = data.get("history_highlights_by_type") or {}

    for kind in stats_utils.MEDIA_TYPE_HOURS_ORDER:
        if kind not in enabled:
            continue
        if kind_moments := list(
            _history_moments(moments_by_type.get(kind) or {}, user)
        ):
            memories[kind] = kind_moments
        section = data.get(f"{kind}_consumption") or {}
        artwork = artwork_by_type.get(kind, {})
        if not artwork:
            artwork = {
                f"genre:{key}": cover
                for key, cover in legacy_artwork.get(kind, {}).items()
            }
        cards = []
        if result := _most_engaged(data, kind):
            cards.append(_rank(result[1], result[0]))
        if rated := _top_rating(user, kind, start, end):
            cards.append(_rank(_rating_card(rated, kind, user), *_rating_rank(rated)))
        specific = list(_specific_cards(kind, section, artwork, talent))
        cards.extend(card for card in specific if card["key"] in {"creator", "actor"})
        genres = _genre_candidates(section, artwork)
        if genres:
            genre_by_type[kind] = genres
            cards.append(genres[0])
        cards.extend(
            card for card in specific if card["key"] not in {"creator", "actor"}
        )
        candidates_by_type[kind] = [_scope(card, kind) for card in cards]
        if kind == "movie" and (revisited := _most_rewatched(data)):
            cards = [
                revisited,
                *(card for card in cards if card["key"] != "engagement"),
            ]
        by_type[kind] = _merge_title_winners([_scope(card, kind) for card in cards])

        if minutes := minutes_by_type.get(kind, 0):
            representative = artwork.get("medium") or (result[1] if result else {})
            medium_by_type[kind] = _scope(
                _rank(
                    _illustrated(
                        _card(
                            "medium",
                            gettext("Top Medium"),
                            app_tags.media_type_readable(kind),
                            _duration(minutes),
                        ),
                        representative,
                    ),
                    minutes,
                ),
                kind,
            )

    catalog = {
        "byType": by_type,
        "candidatesByType": candidates_by_type,
        "genresByType": genre_by_type,
        "mediumByType": medium_by_type,
        "memories": {
            "all": list(_history_moments(data.get("history_highlights") or {}, user)),
            "byType": memories,
        },
    }
    catalog["all"] = _cross_media_winners(catalog, list(candidates_by_type))
    return catalog


def _cross_media_winners(catalog, kinds):
    candidates = [
        card
        for kind in kinds
        for card in catalog.get("candidatesByType", {}).get(kind, [])
    ]
    mediums = [
        card for kind in kinds if (card := catalog.get("mediumByType", {}).get(kind))
    ]
    genres = [
        card for kind in kinds for card in catalog.get("genresByType", {}).get(kind, [])
    ]

    def winner(key, eligible=lambda card: True):
        return max(
            (card for card in candidates if card["key"] == key and eligible(card)),
            key=lambda card: card["rank"],
            default=None,
        )

    engagement = winner("engagement", lambda card: card["rank"][0] > 0)
    rated = winner("rated")
    creator = winner(
        "creator",
        lambda card: (
            card["mediaType"] not in {"movie", "tv", "anime"} and card["rank"][0] > 0
        ),
    )
    medium = max(mediums, key=lambda card: card["rank"], default=None)
    if medium:
        total = sum(card["rank"][0] for card in mediums)
        share = round(medium["rank"][0] * 100 / total)
        medium = {
            **medium,
            "subtitle": f"{share}%",
        }
    genre = _leading_genre(genres)
    represented = {
        card["mediaType"] for card in (engagement, rated, creator, medium) if card
    }
    standout = max(
        (card for card in candidates if card["key"] in {"platform", "album"}),
        key=lambda card: (card["mediaType"] not in represented, card["rank"]),
        default=None,
    )
    return _merge_title_winners([engagement, rated, medium, creator, genre, standout])


def highlight_scope(catalog, kinds):
    """Select the first-paint winners and memories for the active media filters."""
    if not kinds:
        return catalog.get("all", []), (catalog.get("memories") or {}).get("all", [])
    memories_by_type = (catalog.get("memories") or {}).get("byType", {})
    if len(kinds) == 1:
        return catalog["byType"].get(kinds[0], []), memories_by_type.get(kinds[0], [])

    moments = [card for kind in kinds for card in memories_by_type.get(kind, [])]
    memories = []
    for key, direction in (
        ("first_play", -1),
        ("last_play", 1),
        ("today_release", 0),
        ("today_personal", 0),
    ):
        if card := max(
            (row for row in moments if row["key"] == key),
            key=lambda row: row["momentTime"] * direction,
            default=None,
        ):
            memories.append(card)
    return _cross_media_winners(catalog, kinds), memories
