"""Read the caller's tracked music without importing or changing catalog credits."""

from collections import Counter, defaultdict
from datetime import timedelta

from django.db.models import F, Q, Window
from django.db.models.functions import Lag
from django.utils import timezone

from app.models import Album, Artist, Music
from users.models import MusicFavourite


def _listens(user):
    """Exclude score and note edits, following the track history API's date rule."""
    return (
        Music.history.model.objects.filter(
            id__in=Music.objects.filter(user=user).values("id"),
        )
        .annotate(
            previous=Window(
                expression=Lag("end_date"),
                partition_by=F("id"),
                order_by=["history_date", "history_id"],
            )
        )
        .filter(Q(previous__isnull=True) | ~Q(previous=F("end_date")))
        .exclude(history_type="-")
        .filter(end_date__isnull=False)
        .order_by("-end_date", "-history_id")
    )


def _artist_key(artist):
    return f"artist:{artist.musicbrainz_id or artist.name.strip().casefold()}"


def _artist_names(artist, *, imported):
    """Interpret flat ListenBrainz credits for display only, never rewrite a band."""
    name = artist.name.strip()
    if (
        imported
        and not artist.musicbrainz_id
        and not artist.artist_type
        and ", " in name
        and " & " not in name
        and " and " not in name.casefold()
    ):
        return [part.strip() for part in name.split(", ") if part.strip()]
    return [name]


def _release_type(album):
    kind = album.release_type.split(" + ", 1)[0]
    if "soundtrack" in (album.title + " " + album.release_type).casefold():
        return "Soundtrack"
    return kind or "Other"


def _summary(key, title, image, favourites):
    return {
        "key": key,
        "title": title,
        "image": image,
        "favourite": key in favourites,
        "plays": 0,
        "last": None,
        "tracks": 0,
    }


def _catalog(user):
    """Collect user-owned identities, including saved albums with no plays."""
    favourites = set(
        MusicFavourite.objects.filter(user=user).values_list("key", flat=True)
    )
    artists = {}
    albums = {}
    tracks = {}
    entries = Music.objects.filter(user=user)
    releases = (
        Album.objects.filter(
            Q(trackers__user=user) | Q(pk__in=entries.values("album_id")),
        )
        .distinct()
        .select_related("artist")
        .prefetch_related("artist_credits__artist")
    )
    imported = set(
        entries.filter(entry_source="listenbrainz").values_list("artist_id", flat=True)
    )
    saved = list(Artist.objects.filter(trackers__user=user))
    known = defaultdict(set)
    entries = list(
        entries.select_related("artist", "item", "track").order_by(
            "track__disc_number", "track__track_number", "id"
        )
    )
    identities = [
        *saved,
        *(entry.artist for entry in entries),
        *(album.artist for album in releases),
        *(credit.artist for album in releases for credit in album.artist_credits.all()),
    ]
    for artist in identities:
        if artist and artist.musicbrainz_id:
            known[artist.name.casefold()].add(_artist_key(artist))

    def artist_keys(artist, *, structured=False):
        if not artist:
            return []
        names = _artist_names(artist, imported=not structured and artist.pk in imported)
        result = []
        for name in names:
            verified = known[name.casefold()]
            key = (
                _artist_key(artist)
                if name == artist.name.strip()
                else f"artist:{name.casefold()}"
            )
            if not artist.musicbrainz_id and len(verified) == 1:
                key = next(iter(verified))
            if key not in artists:
                image = artist.image if len(names) == 1 else ""
                artists[key] = _summary(key, name, image, favourites)
            elif len(names) == 1 and artist.image and not artists[key]["image"]:
                artists[key]["image"] = artist.image
            result.append(key)
        return list(dict.fromkeys(result))

    by_album = {}
    for album in releases:
        key = f"album:{album.pk}"
        record = _summary(key, album.title, album.image, favourites)
        by_album[album.pk] = album
        links = list(album.artist_credits.all())
        ids = list(
            dict.fromkeys(
                k for link in links for k in artist_keys(link.artist, structured=True)
            )
        )
        record.update(
            id=album.pk,
            kind=_release_type(album),
            artists=ids or artist_keys(album.artist),
        )
        albums[key] = record
    for artist in saved:
        artist_keys(artist)
    for entry in entries:
        album = by_album.get(entry.album_id)
        release = albums.get(f"album:{entry.album_id}")
        track = entry.track
        ids = release["artists"] if release else []
        if entry.artist_id and (
            not album or entry.artist_id != album.artist_id or not ids
        ):
            ids = artist_keys(entry.artist)
        key = f"track:{entry.pk}"
        row = _summary(
            key,
            track.title if track else entry.item.title,
            (album and album.image) or entry.item.image,
            favourites,
        )
        row.update(
            id=entry.pk,
            track=entry.track_id,
            album=entry.album_id,
            release=album.title if album else "",
            artists=ids,
            duration=(track and track.duration_ms)
            or (entry.item.runtime_minutes or 0) * 60000,
        )
        tracks[key] = row
        for person in ids:
            artists[person]["tracks"] += 1
        if release:
            release["tracks"] += 1
    return artists, albums, tracks


def set_favourite(user, key, *, enabled):
    """Reject references to items outside the caller's own library."""
    if not any(key in group for group in _catalog(user)):
        return False
    if enabled:
        MusicFavourite.objects.get_or_create(user=user, key=key)
    else:
        MusicFavourite.objects.filter(user=user, key=key).delete()
    return True


def _matches(row, query, artists):
    return any(
        query in value.casefold()
        for value in [
            row["title"],
            row.get("release", ""),
            *(artists[key]["title"] for key in row.get("artists", [])),
        ]
    )


def _page(rows, offset, limit):
    return {"count": len(rows), "rows": rows[offset : offset + limit]}


def _rank(rows, order):
    if order == "title":
        return sorted(rows, key=lambda row: row["title"].casefold())
    return sorted(
        rows,
        key=lambda row: (
            row["plays"] if order == "plays" else 0,
            row["last"] or "",
        ),
        reverse=True,
    )


def _history(listens, tracks, offset, limit):
    count = listens.count()
    rows = [
        {
            **tracks[f"track:{pk}"],
            "played": timezone.localtime(date).isoformat(),
            "history": history,
        }
        for pk, date, history in listens.values_list("id", "end_date", "history_id")[
            offset : offset + limit
        ]
        if f"track:{pk}" in tracks
    ]
    return {"count": count, "rows": rows}


def _totals(listens, artists, albums, tracks):
    counts = Counter()
    for pk, date in listens.values_list("id", "end_date").iterator():
        track = tracks.get(f"track:{pk}")
        if not track:
            continue
        counts["plays"] += 1
        counts["duration"] += track["duration"]
        counts["timed"] += int(bool(track["duration"]))
        release = albums.get(f"album:{track['album']}")
        for item in [track, release, *(artists[key] for key in track["artists"])]:
            if item:
                item["plays"] += 1
                if not item["last"]:
                    item["last"] = timezone.localtime(date).isoformat()
    return {
        "plays": counts["plays"],
        "duration": counts["duration"],
        "timed": counts["timed"],
        "artists": sum(bool(r["plays"]) for r in artists.values()),
        "tracks": sum(bool(r["plays"]) for r in tracks.values()),
    }


def library_page(user, params, *, limit, offset):
    """Return a bounded page of library cards, detail, or real listening events."""
    artists, albums, tracks = _catalog(user)
    view = params.get("view", "overview")
    order = params.get("sort", "recent")
    detail = params.get("detail")
    query = params.get("q", "").strip().casefold()
    listens = _listens(user)
    days = params.get("days", "30")
    if (
        not detail
        and days in {"1", "7", "30"}
        and (view in {"overview", "history"} or order == "plays")
    ):
        listens = listens.filter(
            end_date__date__gte=timezone.localdate() - timedelta(days=int(days) - 1)
        )
    result = {}
    item = artists.get(detail) or albums.get(detail) or tracks.get(detail)
    if detail and not item:
        return None
    if view == "history" and not detail:
        if query:
            listens = listens.filter(
                id__in=[t["id"] for t in tracks.values() if _matches(t, query, artists)]
            )
        result.update(_history(listens, tracks, offset, limit))
    else:
        stats = _totals(listens, artists, albums, tracks)
        if item:
            result["item"] = item
            if detail in tracks:
                result.update(
                    _history(listens.filter(id=item["id"]), tracks, offset, limit)
                )
            else:
                rows = [
                    t
                    for t in tracks.values()
                    if detail in t["artists"] or detail == f"album:{t['album']}"
                ]
                if detail in artists:
                    rows = _rank(rows, "plays")
                    ids = {t["album"] for t in rows}
                    releases = [
                        a
                        for a in albums.values()
                        if detail in a["artists"] or a["id"] in ids
                    ]
                    partners = [
                        artists[k]
                        for k in dict.fromkeys(
                            k for t in rows for k in t["artists"] if k != detail
                        )
                    ]
                    for field, related in (
                        ("albums", releases),
                        ("collaborators", partners),
                    ):
                        if params.get("section") == field:
                            rows = related
                            break
                        result[field] = related[:limit]
                        result[f"{field}_count"] = len(related)
                result.update(_page(rows, offset, limit))
        elif view == "overview":
            result.update(
                stats=stats,
                recent=_rank([t for t in tracks.values() if t["plays"]], "recent")[:6],
                top=_rank([a for a in artists.values() if a["plays"]], "plays")[:4],
                most=_rank([t for t in tracks.values() if t["plays"]], "plays")[:4],
                albums=_rank(albums.values(), "recent")[:6],
            )
        else:
            collection = {"tracks": tracks, "artists": artists, "albums": albums}[view]
            rows = [
                r
                for r in collection.values()
                if _matches(r, query, artists)
                and (params.get("liked") != "1" or r["favourite"])
                and (not params.get("kind") or r.get("kind") == params["kind"])
            ]
            result.update(_page(_rank(rows, order), offset, limit))
            if view == "albums":
                result["kinds"] = sorted({r["kind"] for r in albums.values()})
    shown = [item] if item else []
    for field in ("rows", "recent", "most", "albums"):
        shown.extend(result.get(field, []))
    result["credits"] = {
        k: artists[k]["title"] for r in shown for k in r.get("artists", [])
    }
    return result
