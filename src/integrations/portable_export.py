"""Human-readable, portable export of a viewer's Floppy data.

The backup CSV in :mod:`integrations.exports` is a lossless restore format. This
module is a separate, read-only format for spreadsheets and personal archives:
a ZIP of concept-specific CSV files with friendly column names, explicit units
and documented missing values. Keeping it separate preserves the backup format
and its scheduler.
"""

import csv
import json
import tempfile
import zipfile
from collections import defaultdict
from io import TextIOWrapper

from django.apps import apps
from django.utils import timezone

from app.models import (
    AlbumTracker,
    ArtistTracker,
    BookListeningSession,
    CollectionEntry,
    CollectionField,
    Episode,
    ItemTag,
    MediaTypes,
    MoviePlay,
    PodcastPlay,
    PodcastShowTracker,
    Sources,
    VideoPlay,
    WantedCopy,
    WatchState,
)
from lists.models import CustomList

FORMAT_NAME = "floppy-portable-export"
FORMAT_VERSION = 1

# Media models without a progress_unit property still store a meaningful value.
PROGRESS_UNIT_FALLBACKS = {MediaTypes.VIDEO.value: "seconds"}

LIBRARY_COLUMNS = (
    "record_id",
    "media_type",
    "title",
    "source",
    "source_id",
    "floppy_id",
    "floppy_kind",
    "parent_record_id",
    "season_number",
    "episode_number",
    "status",
    "rating_0_10",
    "progress",
    "progress_volumes",
    "progress_unit",
    "started_at",
    "finished_at",
    "notes",
    "play_count",
    "first_watched_at",
    "last_watched_at",
    "created_at",
    "updated_at",
    "tags",
)

PLAY_COLUMNS = (
    "play_id",
    "play_type",
    "record_id",
    "media_type",
    "title",
    "started_at",
    "finished_at",
    "progress",
    "progress_unit",
    "source",
    "external_id",
)

LIST_COLUMNS = (
    "list_id",
    "name",
    "description",
    "visibility",
    "is_smart",
    "source",
    "tags",
    "allow_recommendations",
    "include_notes",
    "smart_media_types",
    "smart_excluded_media_types",
    "smart_filters",
)

LIST_ITEM_COLUMNS = (
    "list_id",
    "list_item_id",
    "record_id",
    "source",
    "source_id",
    "floppy_id",
    "floppy_kind",
    "media_type",
    "title",
    "season_number",
    "episode_number",
    "date_added",
    "tier",
    "rank",
)

COLLECTION_COLUMNS = (
    "collection_id",
    "record_id",
    "source",
    "source_id",
    "floppy_id",
    "floppy_kind",
    "media_type",
    "title",
    "collection_format",
    "resolution",
    "hdr",
    "is_3d",
    "audio_codec",
    "audio_channels",
    "bitrate",
    "purchase_price",
    "purchase_location",
    "collected_at",
    "custom_fields",
    "cover",
)

WANTED_COLUMNS = (
    "wanted_id",
    "record_id",
    "source",
    "source_id",
    "media_type",
    "title",
    "collection_format",
    "custom_fields",
    "cover",
    "added_at",
)

COLUMN_NOTES = {    "record_id": "Join key, `<media_type>:<row>`, stable within this export.",
    "media_type": "Floppy media type (movie, episode, book, ...).",
    "title": "Display title.",
    "source": "Metadata provider, not the play source (tmdb, tvdb, mal, manual, ...).",
    "source_id": "The provider's id for the item. Joins library, list and collection rows.",
    "floppy_id": "Permanent item UUID on this Floppy installation; blank when not assigned.",
    "floppy_kind": "Type of the permanent item address; blank when not assigned.",
    "parent_record_id": "record_id of the containing show or season, when there is one.",
    "status": "Completed, In progress, Planning, Paused, Dropped, or blank.",
    "rating_0_10": "The viewer's rating, 0.0 to 10.0; blank means unrated.",
    "progress": "Current progress in `progress_unit`; blank means not applicable.",
    "progress_volumes": "Manga volumes read; blank means the viewer does not track volumes.",
    "progress_unit": "episodes, pages, issues, minutes, plays, percentage or seconds.",
    "started_at": "When the play or reading run started; blank means unknown.",
    "finished_at": "When the play or reading run finished; blank means unknown.",
    "play_count": "Number of recorded plays for the item; blank when not modelled.",
    "first_watched_at": "First recorded play; blank when unknown.",
    "last_watched_at": "Most recent recorded play; blank when unknown.",
    "tags": "JSON array of the viewer's tags: a name, or {\"kind\": \"favorites\", \"name\": ...} for the reserved Favorites tag.",
    "play_id": "Unique id for one consumption record within this export.",
    "play_type": "movie_play, podcast_play, video_play or book_listening_session.",
    "collection_format": "Owned copy format (bluray, dvd, digital, ...).",
    "resolution": "Owned copy resolution (720p, 1080p, 4k, ...).",
    "hdr": "Owned copy HDR format; blank means none recorded.",
    "bitrate": "Audio bitrate in kbps.",
    "purchase_price": "Purchase price in the viewer's configured currency.",
    "custom_fields": "JSON object keyed by `Group / Label`.",
    "cover": "This copy's own cover link or /covers/ path; blank follows the title.",
    "visibility": "public, unlisted or private.",
    "smart_filters": "JSON object of saved smart-list filters.",
}

_README_TEMPLATE = """\
{name}
Format version: {version}
Generated: {generated}

This archive is a read-only snapshot for spreadsheets and personal tools. It is
not a Floppy backup: Floppy cannot restore it. The existing CSV backup and its
schedule are separate and unchanged. No provider credentials, tokens, cookies or
private settings are included.

Files
-----
library.csv     One row per tracked title, plus one row per episode play.
plays.csv       One row per distinct consumption record (movie plays, podcast
                listens, video views and audiobook listening sessions). Repeat
                consumptions are separate rows.
lists.csv       Custom list definitions owned by the viewer.
list_items.csv  List membership and order.
collection.csv  Owned copies, including physical and purchase details.
wanted.csv      Volumes and editions wanted but not owned.

Conventions
-----------
record_id       `<media_type>:<row>` and is stable within this export. Use it to
                join list_items.csv to library.csv. source + source_id join to
                other tools.
Dates           ISO 8601 with a UTC offset. A blank date is unknown or not set.
Missing values  Blank means not set or not applicable; it is never zero.
Booleans        true or false.
Ratings         0.0 to 10.0. Floppy's appearance may scale them, but this file
                always uses the underlying 0-10 value.
Progress        Read `progress_unit` for the unit. A blank `progress_unit` means
                progress is not meaningful for that row.
Spreadsheets    Text cells starting with = + - @ are prefixed with an apostrophe
                so spreadsheet software does not run them as formulas.

Columns
-------
{columns}
"""


def _csv_cell(value):
    """Return a spreadsheet-safe cell value.

    CSV quoting does not stop spreadsheet software from evaluating a leading
    ``=``, ``+``, ``-`` or ``@``; a leading apostrophe makes the cell text.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def _row(values):
    """Convert one row's values to safe strings."""
    return [_csv_cell(value) for value in values]


def _iso(value):
    """Return an ISO 8601 datetime, or a blank string when unset."""
    return value.isoformat() if value else ""


def _json_cell(value):
    """Return compact JSON for list/dict cells, or a blank string when empty."""
    if not value:
        return ""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _library_record_id(media_type, pk):
    """Return the export-local join key for one library row."""
    return f"{media_type}:{pk}"


def _watch_states(user):
    """Map item id to the viewer's canonical play state."""
    return {state.item_id: state for state in WatchState.objects.filter(user=user)}


def _tags_by_item(user):
    """Map item id to the viewer's tags (the reserved one carries its kind)."""
    tags = defaultdict(list)
    for item_id, name, kind in ItemTag.objects.filter(tag__user=user).values_list(
        "item_id",
        "tag__name",
        "tag__kind",
    ):
        tags[item_id].append({"kind": kind, "name": name} if kind else name)
    return tags


def _item_identity(item):
    """Return the permanent item UUID and kind, when assigned."""
    identity = getattr(item, "floppy_identity", None)
    return (
        str(identity.pk) if identity else "",
        identity.kind if identity else "",
    )


def _library_rows(user, record_ids):
    """Yield one row per tracked title; an episode row is one episode play."""
    states = _watch_states(user)
    tags = _tags_by_item(user)

    for media_type in MediaTypes.values:
        if media_type == MediaTypes.EPISODE.value:
            continue
        model = apps.get_model("app", media_type)
        queryset = (
            model.objects.filter(user=user)
            .select_related("user", "item", "item__floppy_identity")
            .defer("item__watch_providers")
            .order_by("pk")
        )
        for media in queryset.iterator(chunk_size=500):
            if media.item is None:
                continue
            record_id = _library_record_id(media_type, media.pk)
            record_ids.setdefault(media.item_id, record_id)
            yield _library_row(media_type, record_id, media, None, states, tags)

    episode_queryset = (
        Episode.objects.filter(related_season__user=user)
        .select_related(
            "item",
            "item__floppy_identity",
            "related_season",
        )
        .order_by("pk")
    )
    for episode in episode_queryset.iterator(chunk_size=500):
        if episode.item is None:
            continue
        record_id = _library_record_id(MediaTypes.EPISODE.value, episode.pk)
        record_ids.setdefault(episode.item_id, record_id)
        yield _library_row(
            MediaTypes.EPISODE.value,
            record_id,
            episode,
            episode.related_season,
            states,
            tags,
        )

    yield from _extra_title_rows(user)


def _extra_title_rows(user):
    """Yield title trackers that are not Media rows (artist, album, podcast show)."""
    for tracker in ArtistTracker.objects.filter(user=user).select_related("artist"):
        artist = tracker.artist
        yield _tracker_row(
            f"music_artist:{tracker.pk}",
            "music_artist",
            artist.name,
            Sources.MUSICBRAINZ.value,
            artist.musicbrainz_id,
            tracker,
        )

    for tracker in AlbumTracker.objects.filter(user=user).select_related("album"):
        album = tracker.album
        yield _tracker_row(
            f"music_album:{tracker.pk}",
            "music_album",
            album.title,
            Sources.MUSICBRAINZ.value,
            album.musicbrainz_release_group_id,
            tracker,
        )

    for tracker in PodcastShowTracker.objects.filter(user=user).select_related("show"):
        show = tracker.show
        yield _tracker_row(
            f"podcast_show:{tracker.pk}",
            "podcast_show",
            show.title,
            show.source,
            show.podcast_uuid,
            tracker,
        )


def _tracker_row(record_id, media_type, title, source, source_id, tracker):
    """Build a library row for a tracker that mirrors Media's tracked fields."""
    return _row(
        (
            record_id,
            media_type,
            title,
            source,
            source_id,
            "",
            "",
            "",
            "",
            "",
            tracker.status or "",
            tracker.score,
            "",
            "",
            _iso(tracker.start_date),
            _iso(tracker.end_date),
            tracker.notes,
            "",
            "",
            "",
            _iso(tracker.created_at),
            _iso(tracker.updated_at),
            "",
        ),
    )


def _library_row(media_type, record_id, media, season, states, tags):
    """Build one library row for a Media tracker or an Episode play."""
    item = media.item
    is_episode = media_type == MediaTypes.EPISODE.value
    state = states.get(item.id)
    floppy_id, floppy_kind = _item_identity(item)

    if is_episode:
        parent_id = season.pk if season else None
        parent_record_id = (
            _library_record_id(MediaTypes.SEASON.value, parent_id)
            if parent_id
            else ""
        )
        progress = ""
        progress_volumes = ""
        progress_unit = ""
        play_count = 1
        first_watched = media.end_date
        last_watched = media.end_date
        created_at = getattr(media, "created_at", None)
        updated_at = None
    else:
        related_tv = getattr(media, "related_tv", None)
        parent_record_id = (
            _library_record_id(MediaTypes.TV.value, related_tv.pk)
            if related_tv is not None
            else ""
        )
        progress = media.progress
        progress_volumes = getattr(media, "progress_volumes", None)
        if progress_volumes is None:
            progress_volumes = ""
        progress_unit = getattr(media, "progress_unit", "") or (
            PROGRESS_UNIT_FALLBACKS.get(media_type, "")
        )
        play_count = state.play_count if state else ""
        first_watched = state.first_watched_at if state else ""
        last_watched = state.last_watched_at if state else ""
        created_at = media.created_at
        updated_at = media.updated_at

    return _row(
        (
            record_id,
            media_type,
            item.title,
            item.source,
            item.media_id,
            floppy_id,
            floppy_kind,
            parent_record_id,
            item.season_number,
            item.episode_number,
            media.status or "",
            media.score,
            progress,
            progress_volumes,
            progress_unit,
            _iso(media.start_date),
            _iso(media.end_date),
            media.notes,
            play_count,
            _iso(first_watched),
            _iso(last_watched),
            _iso(created_at),
            _iso(updated_at),
            _json_cell(tags.get(item.id, [])),
        ),
    )


def _play_rows(user):
    """Yield distinct consumption records, one row per play."""
    movies = MoviePlay.objects.filter(movie__user=user).select_related("movie__item")
    for play in movies.iterator(chunk_size=500):
        movie = play.movie
        if movie.item is None:
            continue
        yield _row(
            (
                f"movie_play:{play.pk}",
                "movie_play",
                _library_record_id(MediaTypes.MOVIE.value, movie.pk),
                MediaTypes.MOVIE.value,
                movie.item.title,
                "",
                _iso(play.end_date),
                "",
                "",
                play.entry_source,
                play.external_id,
            ),
        )

    podcasts = PodcastPlay.objects.filter(podcast__user=user).select_related(
        "podcast__item",
    )
    for play in podcasts.iterator(chunk_size=500):
        podcast = play.podcast
        if podcast.item is None:
            continue
        yield _row(
            (
                f"podcast_play:{play.pk}",
                "podcast_play",
                _library_record_id(MediaTypes.PODCAST.value, podcast.pk),
                MediaTypes.PODCAST.value,
                podcast.item.title,
                _iso(play.start_date),
                _iso(play.end_date),
                play.progress,
                "minutes",
                play.entry_source,
                play.external_id,
            ),
        )

    videos = VideoPlay.objects.filter(video__user=user).select_related("video__item")
    for play in videos.iterator(chunk_size=500):
        video = play.video
        if video.item is None:
            continue
        watched = play.observed_seconds
        if watched is None:
            watched = play.progress
        yield _row(
            (
                f"video_play:{play.pk}",
                "video_play",
                _library_record_id(MediaTypes.VIDEO.value, video.pk),
                MediaTypes.VIDEO.value,
                video.item.title,
                _iso(play.observed_started_at),
                _iso(play.end_date),
                watched,
                "seconds",
                "",
                play.external_id,
            ),
        )

    sessions = BookListeningSession.objects.filter(
        book__user=user,
    ).select_related("book__item")
    for session in sessions.iterator(chunk_size=500):
        book = session.book
        if book.item is None:
            continue
        yield _row(
            (
                f"book_listening_session:{session.pk}",
                "book_listening_session",
                _library_record_id(MediaTypes.BOOK.value, book.pk),
                MediaTypes.BOOK.value,
                book.item.title,
                _iso(session.started_at),
                "",
                session.minutes,
                "minutes",
                "",
                session.session_id,
            ),
        )


def _list_rows(user):
    """Yield custom list definitions owned by the viewer."""
    lists = CustomList.objects.filter(owner=user).order_by("name", "pk")
    for custom_list in lists.iterator(chunk_size=200):
        yield _row(
            (
                custom_list.pk,
                custom_list.name,
                custom_list.description,
                custom_list.visibility,
                custom_list.is_smart,
                custom_list.source,
                _json_cell(custom_list.tags),
                custom_list.allow_recommendations,
                custom_list.include_notes,
                _json_cell(custom_list.smart_media_types),
                _json_cell(custom_list.smart_excluded_media_types),
                _json_cell(custom_list.smart_filters),
            ),
        )


def _list_item_rows(user, record_ids):
    """Yield list membership with a join key into ``library.csv``."""
    lists = CustomList.objects.filter(owner=user).order_by("name", "pk")
    for custom_list in lists.iterator(chunk_size=200):
        items = custom_list.customlistitem_set.select_related(
            "item",
            "item__floppy_identity",
        ).order_by("date_added", "pk")
        for list_item in items.iterator(chunk_size=500):
            item = list_item.item
            floppy_id, floppy_kind = _item_identity(item)
            yield _row(
                (
                    custom_list.pk,
                    list_item.list_item_id,
                    record_ids.get(item.pk, ""),
                    item.source,
                    item.media_id,
                    floppy_id,
                    floppy_kind,
                    item.media_type,
                    item.title,
                    item.season_number,
                    item.episode_number,
                    _iso(list_item.date_added),
                    list_item.tier,
                    list_item.rank,
                ),
            )


def _collection_field_labels(user):
    """Map custom field id to a readable ``Group / Label`` key."""
    fields = CollectionField.objects.filter(group__user=user).select_related("group")
    return {field.pk: f"{field.group.name} / {field.label}" for field in fields}


def _collection_rows(user, record_ids):
    """Yield owned copies, with custom values keyed by readable field names."""
    labels = _collection_field_labels(user)
    queryset = CollectionEntry.objects.filter(user=user).select_related(
        "item",
        "item__floppy_identity",
    ).order_by("collected_at", "pk")
    for entry in queryset.iterator(chunk_size=500):
        item = entry.item
        floppy_id, floppy_kind = _item_identity(item)
        custom = {
            labels.get(int(raw_id), str(raw_id)): value
            for raw_id, value in (entry.custom_field_values or {}).items()
        }
        yield _row(
            (
                entry.pk,
                record_ids.get(item.pk, ""),
                item.source,
                item.media_id,
                floppy_id,
                floppy_kind,
                item.media_type,
                item.title,
                entry.media_type,
                entry.resolution,
                entry.hdr,
                entry.is_3d,
                entry.audio_codec,
                entry.audio_channels,
                entry.bitrate,
                entry.purchase_price,
                entry.purchase_location,
                _iso(entry.collected_at),
                _json_cell(custom),
                entry.image,
            ),
        )


def _wanted_rows(user, record_ids):
    """Yield the volumes the user wants but does not own."""
    labels = _collection_field_labels(user)
    queryset = (
        WantedCopy.objects.filter(user=user, acquired_entry__isnull=True)
        .select_related("item")
        .order_by("added_at", "pk")
    )
    for copy in queryset.iterator(chunk_size=500):
        item = copy.item
        custom = {
            labels.get(int(raw_id), str(raw_id)): value
            for raw_id, value in (copy.custom_field_values or {}).items()
        }
        yield _row(
            (
                copy.pk,
                record_ids.get(item.pk, ""),
                item.source,
                item.media_id,
                item.media_type,
                item.title,
                copy.media_type,
                _json_cell(custom),
                copy.image,
                _iso(copy.added_at),
            ),
        )


def _write_member(archive, name, columns, rows):
    """Write one CSV member with its header row."""
    with archive.open(name, "w") as raw, TextIOWrapper(
        raw,
        encoding="utf-8",
        newline="",
    ) as text:
        writer = csv.writer(text, quoting=csv.QUOTE_ALL)
        writer.writerow(columns)
        writer.writerows(rows)


def _readme(generated):
    """Return the archive's format and column documentation."""
    columns = []
    for label, notes in (
        ("library.csv", LIBRARY_COLUMNS),
        ("plays.csv", PLAY_COLUMNS),
        ("lists.csv", LIST_COLUMNS),
        ("list_items.csv", LIST_ITEM_COLUMNS),
        ("collection.csv", COLLECTION_COLUMNS),
        ("wanted.csv", WANTED_COLUMNS),
    ):
        columns.append(label)
        for column in notes:
            note = COLUMN_NOTES.get(column)
            if note:
                columns.append(f"  {column}: {note}")
        columns.append("")
    return _README_TEMPLATE.format(
        name=FORMAT_NAME,
        version=FORMAT_VERSION,
        generated=generated.isoformat(),
        columns="\n".join(columns).rstrip(),
    )


def export_archive(user):
    """Yield a ZIP archive of the viewer's portable export.

    The archive is built in a spooled temporary file so a large library does not
    have to fit in memory before the first byte is sent.
    """
    now = timezone.now()
    record_ids = {}
    with tempfile.SpooledTemporaryFile(
        max_size=8 * 1024 * 1024,
        mode="w+b",
    ) as spool:
        with zipfile.ZipFile(spool, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            _write_member(
                archive,
                "library.csv",
                LIBRARY_COLUMNS,
                _library_rows(user, record_ids),
            )
            _write_member(
                archive,
                "plays.csv",
                PLAY_COLUMNS,
                _play_rows(user),
            )
            _write_member(archive, "lists.csv", LIST_COLUMNS, _list_rows(user))
            _write_member(
                archive,
                "list_items.csv",
                LIST_ITEM_COLUMNS,
                _list_item_rows(user, record_ids),
            )
            _write_member(
                archive,
                "collection.csv",
                COLLECTION_COLUMNS,
                _collection_rows(user, record_ids),
            )
            _write_member(
                archive,
                "wanted.csv",
                WANTED_COLUMNS,
                _wanted_rows(user, record_ids),
            )
            archive.writestr("README.txt", _readme(now))

        spool.seek(0)
        while chunk := spool.read(64 * 1024):
            yield chunk
