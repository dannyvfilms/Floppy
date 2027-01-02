import csv
import gzip
import json
import logging
import os
import tempfile
import time
from collections import defaultdict
from contextlib import suppress
from io import StringIO, TextIOWrapper
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.db.models import Field, Prefetch
from django.utils import timezone

from app import helpers
from app.models import (
    AlbumTracker,
    ArtistTracker,
    CollectionEntry,
    CollectionEntrySource,
    CollectionField,
    CollectionFieldGroup,
    CollectionFieldSource,
    EpisodeOrderChange,
    Item,
    ItemTag,
    MediaTypes,
    Movie,
    MoviePlay,
    Season,
    Sources,
    Status,
    WantedCopy,
)
from integrations.source_sync import JELLYFIN_COPY_SOURCES
from lists.models import CustomList

logger = logging.getLogger(__name__)

STAGING_PREFIX = ".staging-"
STAGING_MAX_AGE_SECONDS = 24 * 3600
BACKUP_EXTENSION = ".csv.gz"


class Echo:
    """An object that implements just the write method of the file-like interface."""

    def write(self, value):
        """Write the value by returning it, instead of storing in a buffer."""
        return value


def _portable_item_values(item, fields):
    """Write the existing source address and the installation's stable UUID."""
    identity = getattr(item, "floppy_identity", None)
    typed = {
        "floppy_id": str(identity.pk) if identity else "",
        "floppy_kind": identity.kind if identity else "",
    }
    return [typed[field] if field in typed else getattr(item, field, "") for field in fields]


def _get_media_types_to_export(media_types=None):
    """Return the list of media type values to export.

    If *media_types* is ``None`` every type is included (original behaviour).
    Otherwise only the explicitly requested types **plus** their implicit
    children (season → episode, tv → season+episode) are returned.
    """
    if media_types is None:
        return [*list(MediaTypes.values), "music_artist", "music_album"]

    out = list(media_types)
    # If TV is selected, ensure season & episode are included
    if MediaTypes.TV.value in out:
        for child in (MediaTypes.SEASON.value, MediaTypes.EPISODE.value):
            if child not in out:
                out.append(child)
    # If season is selected, ensure episode is included
    if MediaTypes.SEASON.value in out and MediaTypes.EPISODE.value not in out:
        out.append(MediaTypes.EPISODE.value)
    # If music is selected, include artist and album trackers too
    if MediaTypes.MUSIC.value in out:
        if "music_artist" not in out:
            out.append("music_artist")
        if "music_album" not in out:
            out.append("music_album")
    return out


_REFETCHABLE_EXCLUDED_ITEM_FIELDS = {"watch_providers"}


def backup_field_groups():
    """Return the columns shared by the backup stream and private restore rows."""
    return {
        "item": [
            *get_model_fields(Item, exclude=_REFETCHABLE_EXCLUDED_ITEM_FIELDS),
            "floppy_id",
            "floppy_kind",
            "episode_order_data",
            "episode_evidence_data",
            "source_playback_data",
        ],
        "track": [
            *get_track_fields(),
            "addressed_floppy_id",
            "portable_tracker_id",
            "manual_play_data",
            "active_episode_order_data",
            "episode_order_history",
        ],
        "list": get_list_fields(),
        "collection": get_collection_fields(),
        "tags": get_tag_fields(),
    }


def generate_rows(user, media_types=None, include_lists=True, include_collection=True):
    """Generate CSV rows.

    Parameters
    ----------
    user : User
        The user whose data is being exported.
    media_types : list[str] | None
        Restrict export to these media types.  ``None`` means *all*.
        An empty list exports no media rows but, mirroring lists, still
        exports all collection entries when *include_collection* is on
        (enables a collection-only export).
    include_lists : bool
        Whether to include custom lists in the export.
    include_collection : bool
        Whether to include collection (owned media) entries in the export.
    """
    writer = csv.writer(Echo(), quoting=csv.QUOTE_ALL)
    fields = backup_field_groups()
    header = ["row_type", *(field for group in fields.values() for field in group)]
    yield writer.writerow(header)

    item_tags_map = _build_item_tags_map(user)

    types_to_export = _get_media_types_to_export(media_types)
    from integrations.playback_portable import (
        archived_catalog_rows,
        archived_manual_rows,
        payload_for,
        source_rows,
        tracker_key,
    )

    # Yield data rows
    for media_type in MediaTypes.values:
        if media_type not in types_to_export:
            continue

        model = apps.get_model("app", media_type)

        filter_kwargs = (
            {"related_season__user": user}
            if media_type == MediaTypes.EPISODE.value
            else {"user": user}
        )

        manager = (
            model.all_objects
            if media_type == MediaTypes.EPISODE.value
            else model.objects
        )
        # watch_providers is ~146 KiB a title and never exported (excluded from
        # the item fields above), so keep it out of the streamed rows.
        queryset = (
            manager.filter(**filter_kwargs)
            .select_related("item", "item__episode_order__show", "item__floppy_identity")
            .defer("item__watch_providers", "item__episode_order__show__watch_providers")
        )
        if media_type in (MediaTypes.EPISODE.value, MediaTypes.ANIME.value):
            queryset = queryset.select_related("addressed_identity", "selected_edition")
        if media_type == MediaTypes.TV.value:
            queryset = (
                queryset.select_related("active_episode_order__show")
                .defer("active_episode_order__show__watch_providers")
                .prefetch_related(
                    # The show's progress and dates reuse these seasons. Leave episode
                    # histories out of the batch so large shows still stream (#618).
                    Prefetch(
                        "seasons",
                        queryset=Season.objects.select_related("item").only(
                            "related_tv", "status", "rewatch_started_at", "item__season_number",
                        ),
                    ),
                    Prefetch(
                        "episodeorderchange_set",
                        queryset=EpisodeOrderChange.objects.filter(user=user)
                        .select_related("order__show")
                        .defer("order__show__watch_providers")
                        .order_by("created_at", "pk"),
                        to_attr="export_order_changes",
                    )
                )
            )

        logger.debug("Streaming %ss to CSV", media_type)

        row_count = 0
        for media in queryset.iterator(chunk_size=500):
            if media.item is None:
                logger.warning(
                    "Skipping %s id=%s for user %s: no linked item",
                    media_type,
                    media.pk,
                    user.username,
                )
                continue
            row_count += 1
            row = (
                ["media"]
                + _portable_item_values(media.item, fields["item"])
                + [getattr(media, field, "") for field in fields["track"]]
                + [""] * len(fields["list"])
                + [""] * len(fields["collection"])
                + [json.dumps(item_tags_map.get(media.item_id, []))]
            )

            from integrations.episode_orders import portable_order

            if (addressed := getattr(media, "addressed_identity_id", None)) is not None:
                row[1 + len(fields["item"]) + fields["track"].index("addressed_floppy_id")] = str(addressed)
            if addressed is not None or getattr(media, "portable_play_id", None):
                row[1 + len(fields["item"]) + fields["track"].index("manual_play_data")] = json.dumps(payload_for(media))
            if media_type == MediaTypes.MOVIE.value:
                row[1 + len(fields["item"]) + fields["track"].index("portable_tracker_id")] = tracker_key(media)
            if media.item.episode_order_id:
                row[1 + fields["item"].index("media_id")] = (
                    media.item.episode_order.show.media_id
                )
                row[1 + fields["item"].index("episode_order_data")] = json.dumps(
                    portable_order(media.item.episode_order),
                )
            if media_type == MediaTypes.TV.value:
                track_offset = 1 + len(fields["item"])
                row[
                    track_offset + fields["track"].index("active_episode_order_data")
                ] = (
                    json.dumps(portable_order(media.active_episode_order))
                    if media.active_episode_order_id
                    else ""
                )
                history = [
                    {
                        "order": portable_order(change.order),
                        "mappings": change.mappings,
                        "before_state": change.before_state,
                        "created_at": change.created_at.isoformat(),
                    }
                    for change in media.export_order_changes
                ]
                row[track_offset + fields["track"].index("episode_order_history")] = (
                    json.dumps(history) if history else ""
                )

            if media_type == MediaTypes.GAME.value:
                # calculate index of progress field
                progress_index = fields["track"].index("progress")
                row[progress_index + 1 + len(fields["item"])] = helpers.minutes_to_hhmm(
                    media.progress,
                )

            if media_type in (
                MediaTypes.BOOK.value,
                MediaTypes.COMIC.value,
                MediaTypes.MANGA.value,
            ):
                # The importer reads a bare number as hours, so write hh:mm.
                reading_index = fields["track"].index("reading_time")
                row[reading_index + 1 + len(fields["item"])] = (
                    helpers.minutes_to_hhmm(media.reading_time)
                    if media.reading_time
                    else ""
                )

            yield writer.writerow(row)

        logger.debug("Finished streaming %d %s row(s) to CSV", row_count, media_type)

    if MediaTypes.MOVIE.value in types_to_export:
        plays = MoviePlay.objects.filter(movie__user=user).select_related(
            "movie__item__floppy_identity", "addressed_identity", "selected_edition",
        ).defer("movie__item__watch_providers").order_by("pk")
        play_offset = 1 + len(fields["item"])
        for play in plays.iterator(chunk_size=500):
            row = ["manual_play"] + [""] * sum(len(group) for group in fields.values())
            row[play_offset + fields["track"].index("portable_tracker_id")] = tracker_key(play.movie)
            row[play_offset + fields["track"].index("manual_play_data")] = json.dumps(payload_for(play))
            yield writer.writerow(row)

    for tracker_id, payload in archived_manual_rows(user, media_types=types_to_export):
        row = ["manual_play"] + [""] * sum(len(group) for group in fields.values())
        track_offset = 1 + len(fields["item"])
        row[track_offset + fields["track"].index("portable_tracker_id")] = tracker_id
        row[track_offset + fields["track"].index("manual_play_data")] = json.dumps(payload)
        yield writer.writerow(row)

    if "music_artist" in types_to_export:
        logger.debug("Streaming music_artists to CSV")
        for tracker in ArtistTracker.objects.filter(user=user).select_related("artist"):
            artist = tracker.artist
            item_vals = {
                "media_id": artist.musicbrainz_id or "",
                "source": "musicbrainz",
                "media_type": "music_artist",
                "title": artist.name,
                "image": artist.image or "",
                "library_media_type": "",
                "season_number": "",
                "episode_number": "",
            }
            track_vals = {
                "status": tracker.status,
                "score": tracker.score if tracker.score is not None else "",
                "notes": tracker.notes,
                "start_date": tracker.start_date.isoformat()
                if tracker.start_date
                else "",
                "end_date": tracker.end_date.isoformat() if tracker.end_date else "",
                "created_at": tracker.created_at.isoformat()
                if tracker.created_at
                else "",
            }
            row = (
                ["media"]
                + [item_vals.get(f, "") for f in fields["item"]]
                + [track_vals.get(f, "") for f in fields["track"]]
                + [""] * len(fields["list"])
                + [""] * len(fields["collection"])
                + [""] * len(fields["tags"])
            )
            yield writer.writerow(row)
        logger.debug("Finished streaming music_artists to CSV")

    if "music_album" in types_to_export:
        logger.debug("Streaming music_albums to CSV")
        for tracker in AlbumTracker.objects.filter(user=user).select_related("album"):
            album = tracker.album
            item_vals = {
                "media_id": album.musicbrainz_release_group_id or "",
                "source": "musicbrainz",
                "media_type": "music_album",
                "title": album.title,
                "image": album.image or "",
                "library_media_type": "",
                "season_number": "",
                "episode_number": "",
            }
            track_vals = {
                "status": tracker.status,
                "score": tracker.score if tracker.score is not None else "",
                "notes": tracker.notes,
                "start_date": tracker.start_date.isoformat()
                if tracker.start_date
                else "",
                "end_date": tracker.end_date.isoformat() if tracker.end_date else "",
                "created_at": tracker.created_at.isoformat()
                if tracker.created_at
                else "",
            }
            row = (
                ["media"]
                + [item_vals.get(f, "") for f in fields["item"]]
                + [track_vals.get(f, "") for f in fields["track"]]
                + [""] * len(fields["list"])
                + [""] * len(fields["collection"])
                + [""] * len(fields["tags"])
            )
            yield writer.writerow(row)
        logger.debug("Finished streaming music_albums to CSV")

    if MediaTypes.EPISODE.value in types_to_export:
        from app.services.episode_evidence import portable_observations

        for observation in portable_observations(user, include_collection=include_collection, include_lists=include_lists):
            row = ["episode_evidence"] + [""] * sum(len(group) for group in fields.values())
            row[1 + fields["item"].index("episode_evidence_data")] = json.dumps(observation)
            yield writer.writerow(row)

    if {MediaTypes.MOVIE.value, MediaTypes.EPISODE.value}.intersection(types_to_export):
        for receipt in source_rows(user, media_types=types_to_export):
            row = ["source_playback_event"] + [""] * sum(len(group) for group in fields.values())
            row[1 + fields["item"].index("source_playback_data")] = json.dumps(receipt)
            yield writer.writerow(row)

    if include_lists:
        yield from _generate_list_rows(user, writer, fields, item_tags_map)

    if include_collection:
        yield from _generate_collection_rows(
            user, writer, fields, media_types, item_tags_map
        )
    for row in archived_catalog_rows(user):
        row_type = row.get("row_type", "media")
        media_type = row.get("media_type")
        if row_type == "list_item":
            included = include_lists
        elif row_type == "collection":
            included = include_collection and (
                not media_types or media_type in types_to_export
            )
        else:
            included = media_type in types_to_export
        if included:
            yield writer.writerow(row.get(field, "") for field in header)


def _generate_list_rows(user, writer, fields, item_tags_map):
    """Yield ``list`` and ``list_item`` rows for the user's custom lists."""
    custom_lists = CustomList.objects.filter(owner=user).order_by("name")

    for custom_list in custom_lists:
        yield from _generate_single_list_rows(
            custom_list, writer, fields, item_tags_map
        )


def _generate_single_list_rows(custom_list, writer, fields, item_tags_map):
    """Yield the ``list`` row and its ``list_item`` rows for one custom list."""
    list_row = (
        ["list"]
        + [""] * len(fields["item"])
        + [""] * len(fields["track"])
        + [
            custom_list.id,
            custom_list.name,
            custom_list.description,
            json.dumps(custom_list.tags or []),
            custom_list.visibility,
            custom_list.allow_recommendations,
            custom_list.include_notes,
            custom_list.source,
            custom_list.source_id,
            custom_list.is_smart,
            json.dumps(custom_list.smart_media_types or []),
            json.dumps(custom_list.smart_excluded_media_types or []),
            json.dumps(custom_list.smart_filters or {}),
            "",
        ]
        + [""] * len(fields["collection"])
        + [""] * len(fields["tags"])
    )
    yield writer.writerow(list_row)

    list_items = custom_list.customlistitem_set.select_related("item", "item__floppy_identity").order_by(
        "date_added", "pk"
    )
    for list_item in list_items:
        item = list_item.item
        list_item_row = (
            ["list_item"]
            + _portable_item_values(item, fields["item"])
            + [""] * len(fields["track"])
            + [
                custom_list.id,
                custom_list.name,
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                list_item.date_added.isoformat() if list_item.date_added else "",
            ]
            + [""] * len(fields["collection"])
            + [json.dumps(item_tags_map.get(item.id, []))]
        )
        yield writer.writerow(list_item_row)


def generate_list_csv(custom_list):
    """Generate CSV rows for a single custom list (definition + item snapshot).

    Uses the same header/column layout as ``generate_rows`` so the output is
    directly importable via the full-backup ``YamtrackImporter``.
    """
    pseudo_buffer = Echo()
    writer = csv.writer(pseudo_buffer, quoting=csv.QUOTE_ALL)

    fields = {
        # watch_providers scales with ~60 TMDB regions, is never read back on
        # import, and is fully re-fetchable via the provider backfill task.
        "item": [*get_model_fields(Item, exclude={"watch_providers"}), "floppy_id", "floppy_kind"],
        "track": get_track_fields(),
        "list": get_list_fields(),
        "collection": get_collection_fields(),
        "tags": get_tag_fields(),
    }

    yield writer.writerow(
        ["row_type"]
        + fields["item"]
        + fields["track"]
        + fields["list"]
        + fields["collection"]
        + fields["tags"],
    )

    item_tags_map = _build_item_tags_map(custom_list.owner)
    yield from _generate_single_list_rows(custom_list, writer, fields, item_tags_map)


LETTERBOXD_HEADER = [
    "tmdbID",
    "imdbID",
    "Title",
    "Year",
    "WatchedDate",
    "Rating",
    "Rewatch",
    "Tags",
    "Review",
]


def generate_letterboxd_rows(user):
    """Generate a Letterboxd-import-compatible CSV of the user's watched movies.

    Combines two watch representations into one per-item timeline: individual
    ``MoviePlay`` rows (the play-tracking feature), and legacy/imported
    completions recorded as a standalone ``Movie`` row with no ``MoviePlay``
    -- including repeat watches stored as separate ``Movie`` rows sharing the
    same ``Item`` (see ``test_repeated_completed_plays_remain_separate``).
    Watches are grouped by underlying ``Item`` rather than ``Movie`` row, so a
    legacy repeat-watch row still rewatch-flags correctly, and ordered
    chronologically (undated watches sorted last) to pick the first watch per
    item. A ``Movie`` with neither a ``MoviePlay`` nor ``Status.COMPLETED`` was
    never watched and is excluded; a ``Completed`` movie with no watch date
    still exports with a blank ``WatchedDate`` rather than being dropped.
    """
    pseudo_buffer = Echo()
    writer = csv.writer(pseudo_buffer, quoting=csv.QUOTE_MINIMAL)

    yield writer.writerow(LETTERBOXD_HEADER)

    item_tags_map = _build_item_tags_map(user)

    # (item_id, watched_at, movie) for every discrete watch event, from both
    # representations. Small enough to hold in memory per user (bounded by
    # movie count, not episode-scale) so watches can be grouped and ordered
    # by underlying item before rewatch flags are assigned.
    events = []

    plays = MoviePlay.objects.filter(
        movie__user=user,
        end_date__isnull=False,
    ).select_related("movie", "movie__item")
    for play in plays:
        movie = play.movie
        if movie.item is None:
            continue
        events.append((movie.item_id, play.end_date, movie))

    movie_ids_with_plays = (
        MoviePlay.objects.filter(movie__user=user)
        .values_list(
            "movie_id",
            flat=True,
        )
        .distinct()
    )
    fallback_movies = (
        Movie.objects.filter(user=user, status=Status.COMPLETED.value)
        .exclude(id__in=movie_ids_with_plays)
        .select_related("item")
    )
    for movie in fallback_movies:
        if movie.item is None:
            continue
        events.append((movie.item_id, movie.end_date, movie))

    events.sort(key=lambda event: (event[0], event[1] is None, event[1]))

    seen_item_ids = set()
    for item_id, watched_at, movie in events:
        is_rewatch = item_id in seen_item_ids
        seen_item_ids.add(item_id)
        yield writer.writerow(
            _letterboxd_row(movie, watched_at, is_rewatch, item_tags_map),
        )


def _letterboxd_score_to_rating(score):
    """Convert a Floppy 0.0-10.0 score to Letterboxd's 0.5-5 star rating."""
    if score is None:
        return ""
    rating = round(float(score) / 2 * 2) / 2
    if rating <= 0:
        return ""
    return rating


def _letterboxd_row(movie, watched_at, is_rewatch, item_tags_map):
    """Build a single Letterboxd CSV row for one watch of a movie."""
    item = movie.item
    tmdb_id = item.media_id if item.source == Sources.TMDB.value else ""
    if item.source == Sources.IMDB.value:
        imdb_id = item.media_id
    else:
        imdb_id = (item.provider_external_ids or {}).get("imdb_id", "")
    year = item.release_datetime.year if item.release_datetime else ""
    watched_date = (
        timezone.localtime(watched_at).date().isoformat() if watched_at else ""
    )
    tags = ", ".join(item_tags_map.get(item.id, []))

    return [
        tmdb_id,
        imdb_id,
        item.title,
        year,
        watched_date,
        _letterboxd_score_to_rating(movie.score),
        "true" if is_rewatch else "",
        tags,
        movie.notes or "",
    ]


def _generate_collection_rows(user, writer, fields, media_types, item_tags_map):
    """Yield ``collection`` rows for the user's collection entries.

    When *media_types* is a non-empty list, only entries whose item matches
    the requested types (plus implicit children) are exported; ``None`` and
    ``[]`` both export every entry.
    """
    logger.debug("Streaming collection entries to CSV")

    # The schema row precedes the entries so the importer can build its
    # uid -> field map before it meets the first stored value.
    schema = _collection_schema_payload(user)
    if schema["groups"]:
        schema_row = (
            ["collection_schema"]
            + [""] * len(fields["item"])
            + [""] * len(fields["track"])
            + [""] * len(fields["list"])
            + [""] * len(COLLECTION_EXPORT_FIELDS)
            + [json.dumps(schema), ""]
            + [""] * len(fields["tags"])
        )
        yield writer.writerow(schema_row)

    uid_map = _collection_field_uid_map(user)
    identity_map = _collection_identity_map(user)

    queryset = CollectionEntry.objects.filter(user=user).select_related(
        "item", "item__floppy_identity"
    )
    if media_types:
        types_to_export = _get_media_types_to_export(media_types)
        queryset = queryset.filter(item__media_type__in=types_to_export)
    queryset = queryset.order_by("item__media_type", "collected_at", "pk")

    for entry in queryset.iterator(chunk_size=500):
        collection_vals = []
        for attr in COLLECTION_EXPORT_FIELDS.values():
            value = getattr(entry, attr)
            if attr == "collected_at":
                value = value.isoformat() if value else ""
            elif value is None:
                value = ""
            collection_vals.append(value)
        collection_vals.append(_portable_custom_values(entry, uid_map))
        collection_vals.append(identity_map.get(entry.id, ""))
        row = (
            ["collection"]
            + _portable_item_values(entry.item, fields["item"])
            + [""] * len(fields["track"])
            + [""] * len(fields["list"])
            + collection_vals
            + [json.dumps(item_tags_map.get(entry.item_id, []))]
        )
        yield writer.writerow(row)

    # Wanted volumes have their own row type, so an older Floppy skips them
    # instead of importing them as owned.
    wanted = WantedCopy.objects.filter(
        user=user, acquired_entry__isnull=True
    ).select_related("item", "item__floppy_identity")
    if media_types:
        wanted = wanted.filter(item__media_type__in=types_to_export)
    for copy in wanted.order_by("item__media_type", "added_at", "pk").iterator(
        chunk_size=500
    ):
        values = [getattr(copy, attr, "") for attr in COLLECTION_EXPORT_FIELDS.values()]
        row = (
            ["wanted_copy"]
            + _portable_item_values(copy.item, fields["item"])
            + [""] * len(fields["track"])
            + [""] * len(fields["list"])
            + values
            + [_portable_custom_values(copy, uid_map), ""]
            + [json.dumps(item_tags_map.get(copy.item_id, []))]
        )
        yield writer.writerow(row)
    logger.debug("Finished streaming collection entries to CSV")


def _portable_custom_values(entry, uid_map):
    """Return the entry's custom values re-keyed by portable field uid."""
    values = entry.custom_field_values or {}
    if not values:
        return ""
    portable = {}
    for raw_id, value in values.items():
        try:
            uid = uid_map[int(raw_id)]
        except (KeyError, TypeError, ValueError):
            # A value whose field was deleted. Keep it under its raw key so
            # the export stays lossless rather than dropping it.
            portable[str(raw_id)] = value
            continue
        portable[uid] = value
    return json.dumps(portable)


def _collection_identity_map(user):
    """Map entry id -> serialized source identity, for source-linked copies."""
    identity = {}
    for link in CollectionEntrySource.objects.filter(user=user):
        # One identity per copy: a copy that also has an importer's link
        # (API, CLZ) keeps that one, which a restore and a repeat import
        # need. Its Jellyfin link is then not restored, and Jellyfin no
        # longer updates that copy.
        if link.source in JELLYFIN_COPY_SOURCES and link.entry_id in identity:
            continue
        identity[link.entry_id] = json.dumps(
            {
                "source": link.source,
                "record_id": link.source_record_id,
                "occurrence": link.occurrence,
                "derived": link.derived_identity,
            },
        )
    return identity


def backup_directory(user):
    """Keep user-controlled names within the configured backup directory."""
    username = str(user.username)
    # Django permits dot-only usernames. Legacy/admin-created usernames may
    # also contain separators; none may become filesystem paths. A colon is
    # forbidden in normal usernames, avoiding collisions with this fallback.
    if username in {"", ".", ".."} or Path(username).name != username:
        username = f"user:{user.pk}"
    root = os.path.normpath(settings.BACKUP_DIR)
    path = os.path.normpath(f"{root}{os.sep}{username}")
    # The name check above already allows no separators. Refusing anything
    # outside the backup directory keeps that explicit at the point of use.
    if not path.startswith(root.rstrip(os.sep) + os.sep):
        message = "Backup directory is outside the configured backup location."
        raise SuspiciousFileOperation(message)
    directory = Path(path)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory


def _publish_without_overwrite(staged, backup_dir, stem, extension=".csv"):
    """Move a finished staging file to a free final name; return its path.

    A hard link fails rather than replacing an existing file, so a second
    export in the same second gets a numbered name instead of clobbering the
    first. Filesystems without hard links (some network mounts) fall back to a
    check-then-rename.
    """
    for attempt in range(1000):
        name = f"{stem}{extension}" if attempt == 0 else f"{stem}_{attempt}{extension}"
        final = backup_dir / name
        try:
            os.link(staged, final)
        except FileExistsError:
            continue
        except OSError:
            if final.exists():
                continue
            staged.replace(final)
            return final
        staged.unlink()
        return final
    msg = "Could not find a free backup file name"
    raise FileExistsError(msg)


def _remove_stale_staging(backup_dir):
    """Delete staging files an interrupted export left behind."""
    cutoff = time.time() - STAGING_MAX_AGE_SECONDS
    for stale in backup_dir.glob(f"{STAGING_PREFIX}*"):
        with suppress(OSError):
            if stale.is_file() and stale.stat().st_mtime < cutoff:
                stale.unlink()


def write_backup(user, media_types=None, include_lists=True, include_collection=True):
    """Write a gzip-compressed CSV backup to the configured backup directory.

    The CSV is built in a private hidden staging file and only given its final
    name once complete and flushed, so an interrupted export never leaves a
    partial floppy_*.csv.gz. Gzip keeps the archive readable with standard
    tools and lets the Floppy importer accept it without decompressing first.
    Returns the path to the created file.
    """
    backup_dir = backup_directory(user)
    _remove_stale_staging(backup_dir)

    now = timezone.localtime()
    stem = f"floppy_{now.strftime('%Y-%m-%d_%H%M%S')}"

    fd, staging_name = tempfile.mkstemp(dir=backup_dir, prefix=STAGING_PREFIX)
    staged = Path(staging_name)
    try:
        with os.fdopen(fd, "wb") as binary:
            # mtime=0 keeps identical exports byte-for-byte comparable.
            with (
                gzip.GzipFile(fileobj=binary, mode="wb", mtime=0) as compressed,
                TextIOWrapper(
                    compressed,
                    encoding="utf-8",
                    newline="",
                ) as f,
            ):
                f.writelines(
                    generate_rows(
                        user,
                        media_types=media_types,
                        include_lists=include_lists,
                        include_collection=include_collection,
                    )
                )
                f.flush()
            binary.flush()
            os.fsync(binary.fileno())
        filepath = _publish_without_overwrite(
            staged,
            backup_dir,
            stem,
            extension=BACKUP_EXTENSION,
        )
    except BaseException:
        with suppress(OSError):
            staged.unlink()
        raise

    logger.info("Backup written to %s for user %s", filepath, user.username)
    return str(filepath)


def get_model_fields(model, exclude=frozenset()):
    """Get a list of fields names from a model."""
    return [
        field.name
        for field in model._meta.get_fields()
        if isinstance(field, Field)
        and not field.auto_created
        and not field.is_relation
        and field.name not in exclude
    ]


def get_track_fields():
    """Get a list of all track fields from all media models."""
    all_fields = []

    for media_type in MediaTypes.values:
        model = apps.get_model("app", media_type)
        for field in get_model_fields(
            model,
            exclude={
                "watch_operation_id", "external_id", "portable_tracker_id",
                "portable_play_id",
            },
        ):
            if field not in all_fields:
                all_fields.append(field)

    # Put start_date and end_date next to each other.
    if "start_date" in all_fields and "end_date" in all_fields:
        end_idx = all_fields.index("end_date")

        # Remove both dates
        all_fields.remove("start_date")
        all_fields.remove("end_date")
        # Insert them in the correct order at the earlier index
        all_fields.insert(end_idx, "end_date")
        all_fields.insert(end_idx, "start_date")

    for timestamp_field in ("created_at", "progressed_at", "scored_at"):
        if timestamp_field in all_fields:
            all_fields.remove(timestamp_field)
            all_fields.append(timestamp_field)

    return list(all_fields)


def get_list_fields():
    """Get list-specific export fields."""
    return [
        "list_uid",
        "list_name",
        "list_description",
        "list_tags",
        "list_visibility",
        "list_allow_recommendations",
        "list_include_notes",
        "list_source",
        "list_source_id",
        "list_is_smart",
        "list_smart_media_types",
        "list_smart_excluded_media_types",
        "list_smart_filters",
        "list_item_date_added",
    ]


# CSV column name -> CollectionEntry attribute. ``collection_format`` maps to
# CollectionEntry.media_type, renamed to avoid clashing with the Item
# media_type column. Plex cache fields and updated_at are deliberately
# excluded (instance-local state).
COLLECTION_EXPORT_FIELDS = {
    "collection_format": "media_type",
    "collection_resolution": "resolution",
    "collection_hdr": "hdr",
    "collection_is_3d": "is_3d",
    "collection_audio_codec": "audio_codec",
    "collection_audio_channels": "audio_channels",
    "collection_bitrate": "bitrate",
    "collection_collected_at": "collected_at",
    "collection_purchase_price": "purchase_price",
    "collection_purchase_location": "purchase_location",
    # A copy's own cover: a link, or /covers/<name> on this installation.
    "collection_cover": "image",
}

# Columns that are computed rather than read straight off the entry. They
# are appended, so an export written by this version still loads in an
# older one (which simply ignores the extra columns).
COLLECTION_CUSTOM_FIELDS_COLUMN = "collection_custom_fields"
COLLECTION_SOURCE_IDENTITY_COLUMN = "collection_source_identity"

# Bumped when the shape of the collection_schema payload changes.
COLLECTION_SCHEMA_VERSION = 1


def collection_field_uid(group_name, label):
    """Return the portable identity of a custom field.

    Database ids are per-user and not portable, so exports address fields by
    group name plus label and the importer remaps them to the destination
    user's own ids.
    """
    return f"{group_name}\u001f{label}"


def _collection_schema_payload(user):
    """Return the user's custom-field schema as a portable dict."""
    sources = defaultdict(list)
    for mapping in CollectionFieldSource.objects.filter(user=user).order_by(
        "source",
        "source_key",
    ):
        sources[mapping.field_id].append(
            {
                "source": mapping.source,
                "source_key": mapping.source_key,
                "source_label": mapping.source_label,
                "created_field": mapping.created_field,
            },
        )

    groups = CollectionFieldGroup.objects.filter(user=user).prefetch_related("fields")
    return {
        "version": COLLECTION_SCHEMA_VERSION,
        "groups": [
            {
                "name": group.name,
                "position": group.position,
                "fields": [
                    {
                        "uid": collection_field_uid(group.name, field.label),
                        "label": field.label,
                        "field_type": field.field_type,
                        "options": field.options,
                        "media_types": field.media_types,
                        "position": field.position,
                        "sources": sources.get(field.id, []),
                    }
                    for field in group.fields.all()
                ],
            }
            for group in groups
        ],
    }


def _collection_field_uid_map(user):
    """Map field id -> portable uid, for translating stored values."""
    return {
        field.id: collection_field_uid(field.group.name, field.label)
        for field in CollectionField.objects.filter(
            group__user=user,
        ).select_related("group")
    }


def get_collection_fields():
    """Get collection-specific export fields."""
    return [
        *COLLECTION_EXPORT_FIELDS,
        COLLECTION_CUSTOM_FIELDS_COLUMN,
        COLLECTION_SOURCE_IDENTITY_COLUMN,
    ]


def get_tag_fields():
    """Get item-tag export fields."""
    return ["item_tags"]


def _build_item_tags_map(user):
    """Map Item id -> tags, for the CSV item_tags column.

    An ordinary tag is its name. The reserved Favorites tag is
    ``{"kind": "favorites", "name": ...}`` so an import restores the favorite
    itself, whatever its display name, instead of an ordinary tag of that name.
    """
    tag_map = defaultdict(list)
    for item_id, tag_name, tag_kind in ItemTag.objects.filter(
        tag__user=user,
    ).values_list("item_id", "tag__name", "tag__kind"):
        tag_map[item_id].append(
            {"kind": tag_kind, "name": tag_name} if tag_kind else tag_name,
        )
    return tag_map


TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/w500/"

SAMPLE_MOVIES = [
    ("680", "Pulp Fiction", "vQWk5YBFWF4bZaofAbv0tShwBvQ.jpg"),
    ("10494", "Perfect Blue", "6WTiOCfDPP8XV4jqfloiVWf7KHq.jpg"),
    ("27205", "Inception", "xlaY2zyzMfkhk0HSC5VUwzoZPU1.jpg"),
    ("155", "The Dark Knight", "qJ2tW6WMUDux911r6m7haRef0WH.jpg"),
    ("238", "The Godfather", "3bhkrj58Vtu7enYsRolD1fZdja1.jpg"),
]

# (media_id, title, show poster path, season poster path)
SAMPLE_TV_SHOWS = [
    (
        "1668",
        "Friends",
        "2koX1xLkpTQM4IZebYvKysFW1Nh.jpg",
        "odCW88Cq5hAF0ZFVOkeJmeQv1nV.jpg",
    ),
    (
        "1396",
        "Breaking Bad",
        "ztkUQFLlC19CCMYHW9o1zWhJRNq.jpg",
        "ztkUQFLlC19CCMYHW9o1zWhJRNq.jpg",
    ),
    (
        "1399",
        "Game of Thrones",
        "1XS1oqL89opfnbLl8WnZY1O1uJx.jpg",
        "1XS1oqL89opfnbLl8WnZY1O1uJx.jpg",
    ),
    (
        "2316",
        "The Office",
        "7DJKHzAi83BmQrWLrYYOqcoKfhR.jpg",
        "7DJKHzAi83BmQrWLrYYOqcoKfhR.jpg",
    ),
    (
        "60625",
        "Rick and Morty",
        "owhkU6KRqdXoUQpjV8uyZGPtX58.jpg",
        "owhkU6KRqdXoUQpjV8uyZGPtX58.jpg",
    ),
]

SAMPLE_ANIME = [
    ("227", "FLCL", "https://cdn.myanimelist.net/images/anime/7/77356l.jpg"),
    (
        "44511",
        "Chainsaw Man",
        "https://cdn.myanimelist.net/images/anime/1806/126216l.jpg",
    ),
    ("12189", "Hyouka", "https://cdn.myanimelist.net/images/anime/13/50521l.jpg"),
    ("31043", "Erased", "https://cdn.myanimelist.net/images/anime/1555/106759l.jpg"),
    ("1535", "Death Note", "https://cdn.myanimelist.net/images/anime/1079/138100.jpg"),
]

SAMPLE_MANGA = [
    ("2", "Berserk", "https://cdn.myanimelist.net/images/manga/1/157897l.jpg"),
    ("98270", "Fire Punch", "https://cdn.myanimelist.net/images/manga/2/180430l.jpg"),
    ("44347", "One Punch-Man", "https://cdn.myanimelist.net/images/manga/3/80661l.jpg"),
    ("13", "One Piece", "https://cdn.myanimelist.net/images/manga/2/253146.jpg"),
    ("656", "Vagabond", "https://cdn.myanimelist.net/images/manga/1/259070.jpg"),
]

SAMPLE_GAMES = [
    (
        "19562",
        "Resident Evil 7: Biohazard",
        "https://images.igdb.com/igdb/image/upload/t_original/co545w.jpg",
    ),
    ("72", "Portal 2", ""),
    ("233", "Half-Life 2", ""),
    ("7346", "The Legend of Zelda: Breath of the Wild", ""),
    ("119133", "Elden Ring", ""),
]

SAMPLE_BOOKS = [
    (
        "OL21733390M",
        "Nineteen Eighty-Four",
        "https://covers.openlibrary.org/b/id/9267242-L.jpg",
    ),
    ("OL51711263M", "The Hobbit", "https://covers.openlibrary.org/b/id/14627509-L.jpg"),
    (
        "OL40236195M",
        "Fahrenheit 451",
        "https://covers.openlibrary.org/b/id/12993656-L.jpg",
    ),
    ("OL32848840M", "Dune", "https://covers.openlibrary.org/b/id/11481354-L.jpg"),
    (
        "OL22570129M",
        "The Great Gatsby",
        "https://covers.openlibrary.org/b/id/10590366-L.jpg",
    ),
]

SAMPLE_COMICS = [
    ("796", "Batman"),
    ("46568", "Saga"),
    ("18166", "The Walking Dead"),
    ("3622", "Watchmen"),
    ("2127", "The Amazing Spider-Man"),
]

SAMPLE_BOARDGAMES = [
    ("13", "Catan"),
    ("30549", "Pandemic"),
    ("174430", "Gloomhaven"),
    ("266192", "Wingspan"),
    ("9209", "Ticket to Ride"),
]

SAMPLE_PODCASTS = [
    (
        "1200361736",
        "The Daily",
        "https://is1-ssl.mzstatic.com/image/thumb/Podcasts221/v4/ab/64/66/"
        "ab6466a9-9a7d-e20e-7a3d-bc5be37d29ce/mza_15084852813176276273.jpg/600x600bb.jpg",
    ),
    (
        "1150510297",
        "How I Built This with Guy Raz",
        "https://is1-ssl.mzstatic.com/image/thumb/Podcasts126/v4/64/45/06/"
        "644506b5-c44f-f661-f74e-f63a4b2511bc/mza_14892199991035639268.jpeg/600x600bb.jpg",
    ),
    (
        "173001861",
        "Dan Carlin's Hardcore History",
        "https://is1-ssl.mzstatic.com/image/thumb/Podcasts115/v4/49/b7/eb/"
        "49b7eb32-8f08-6fac-aadb-2f002131fe5f/mza_15196161972010256532.jpg/600x600bb.jpg",
    ),
    (
        "917918570",
        "Serial",
        "https://is1-ssl.mzstatic.com/image/thumb/Podcasts221/v4/9a/fb/87/"
        "9afb8760-0e05-2b3e-24a2-7e14cce74570/mza_14816055607064169808.jpg/600x600bb.jpg",
    ),
    (
        "1441923632",
        "Batman University",
        "https://is1-ssl.mzstatic.com/image/thumb/Podcasts122/v4/2d/3c/5e/"
        "2d3c5e31-ff23-2531-be0c-3f54dbeb2b0c/mza_4814953863670326339.jpg/600x600bb.jpg",
    ),
]

# (artist musicbrainz_id, artist name, album release-group id, album title)
SAMPLE_MUSIC = [
    (
        "ff95eb47-41c4-4f7f-a104-cdc30f02e872",
        "Brian Eno",
        "5fdd6ba8-83c1-3a87-b378-d5f61dec5ddd",
        "Ambient 1: Music for Airports",
    ),
    (
        "a74b1b7f-71a5-4011-9441-d0b5e4122711",
        "Radiohead",
        "b1392450-e666-3926-a536-22c65f834433",
        "OK Computer",
    ),
    (
        "bd13909f-1c29-4c27-a874-d4aaf27c5b1a",
        "Fleetwood Mac",
        "416bb5e5-c7d1-3977-8fd7-7c9daf6c2be6",
        "Rumours",
    ),
    (
        "381086ea-f511-4aba-bdf9-71c753dc5077",
        "Kendrick Lamar",
        "499c19c8-0dab-4824-884b-6191d145e95b",
        "good kid, m.A.A.d city",
    ),
    (
        "056e4f3e-d505-4dad-8ec1-d04f521cbb56",
        "Daft Punk",
        "48117b90-a16e-34ca-a514-19c702df1158",
        "Discovery",
    ),
]


def generate_sample_template():
    """Build a sample CSV demonstrating the Floppy/Yamtrack CSV format.

    Uses real, verifiable catalog entries (real TMDB/MAL/IGDB/OpenLibrary/
    ComicVine/BGG/Pocket Casts/MusicBrainz IDs) instead of placeholder data,
    so re-importing the downloaded file unmodified brings in real,
    recognizable titles rather than fake "sample" ones. Five items per
    trackable media type, a regular list per media type, and one smart list
    querying Completed+highly-rated items across every type.
    """
    output = StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)

    fields = {
        # watch_providers scales with ~60 TMDB regions, is never read back on
        # import, and is fully re-fetchable via the provider backfill task.
        "item": get_model_fields(Item, exclude={"watch_providers"}),
        "track": get_track_fields(),
        "list": get_list_fields(),
        "collection": get_collection_fields(),
        "tags": get_tag_fields(),
    }
    writer.writerow(
        ["row_type"]
        + fields["item"]
        + fields["track"]
        + fields["list"]
        + fields["collection"]
        + fields["tags"],
    )

    placeholder_image = settings.IMG_NONE

    def write_media_row(item_vals, track_vals=None):
        item_vals = {
            "source": Sources.MANUAL.value,
            "image": placeholder_image,
            **item_vals,
        }
        track_vals = track_vals or {}
        writer.writerow(
            ["media"]
            + [item_vals.get(field, "") for field in fields["item"]]
            + [track_vals.get(field, "") for field in fields["track"]]
            + [""] * len(fields["list"])
            + [""] * len(fields["collection"])
            + [""] * len(fields["tags"]),
        )

    def write_list_row(list_vals):
        writer.writerow(
            ["list"]
            + [""] * len(fields["item"])
            + [""] * len(fields["track"])
            + [list_vals.get(field, "") for field in fields["list"]]
            + [""] * len(fields["collection"])
            + [""] * len(fields["tags"]),
        )

    def write_list_item_row(item_vals, list_vals):
        item_vals = {
            "source": Sources.MANUAL.value,
            "image": placeholder_image,
            **item_vals,
        }
        writer.writerow(
            ["list_item"]
            + [item_vals.get(field, "") for field in fields["item"]]
            + [""] * len(fields["track"])
            + [list_vals.get(field, "") for field in fields["list"]]
            + [""] * len(fields["collection"])
            + [""] * len(fields["tags"]),
        )

    def write_collection_row(item_vals, collection_vals):
        item_vals = {
            "source": Sources.MANUAL.value,
            "image": placeholder_image,
            **item_vals,
        }
        writer.writerow(
            ["collection"]
            + [item_vals.get(field, "") for field in fields["item"]]
            + [""] * len(fields["track"])
            + [""] * len(fields["list"])
            + [collection_vals.get(field, "") for field in fields["collection"]]
            + [""] * len(fields["tags"]),
        )

    # Every category gets the same 5-item status/score spread, so each one
    # contributes exactly one item to the smart list below (the first slot:
    # Completed with a score of 9.0).
    status_score_sequence = [
        ("Completed", "9.0"),
        ("Completed", "6.0"),
        ("In progress", ""),
        ("Planning", ""),
        ("Dropped", ""),
    ]

    def tmdb_image(path):
        return f"{TMDB_IMAGE_BASE}{path}" if path else ""

    def write_category_list(
        media_type, source, list_name, entries, image_fn=lambda x: x
    ):
        list_uid = f"sample-list-{media_type}"
        write_list_row(
            {
                "list_uid": list_uid,
                "list_name": list_name,
                "list_description": f"All five sample {list_name.lower()}",
                "list_visibility": "private",
            },
        )
        for (media_id, title, *rest), (status, score) in zip(
            entries, status_score_sequence, strict=False
        ):
            track_vals = {"status": status}
            if score:
                track_vals["score"] = score
            if media_type == "game" and status == "Completed":
                track_vals["progress"] = "5:30"
            image = (image_fn(rest[0]) if rest else "") or placeholder_image
            item_vals = {
                "media_id": media_id,
                "source": source,
                "media_type": media_type,
                "title": title,
                "image": image,
            }
            write_media_row(item_vals, track_vals)
            write_list_item_row(
                item_vals, {"list_uid": list_uid, "list_name": list_name}
            )

    write_category_list("movie", "tmdb", "Sample Movies", SAMPLE_MOVIES, tmdb_image)

    # One owned copy of the first sample movie, demonstrating the
    # collection row format.
    sample_movie_id, sample_movie_title, sample_movie_poster = SAMPLE_MOVIES[0]
    write_collection_row(
        {
            "media_id": sample_movie_id,
            "source": "tmdb",
            "media_type": "movie",
            "title": sample_movie_title,
            "image": tmdb_image(sample_movie_poster),
        },
        {
            "collection_format": "4K Blu-ray",
            "collection_resolution": "4K",
            "collection_hdr": "Dolby Vision",
            "collection_audio_codec": "Dolby Atmos",
            "collection_audio_channels": "7.1",
        },
    )
    write_category_list("anime", "mal", "Sample Anime", SAMPLE_ANIME, lambda url: url)
    write_category_list("manga", "mal", "Sample Manga", SAMPLE_MANGA, lambda url: url)
    write_category_list("game", "igdb", "Sample Games", SAMPLE_GAMES, lambda url: url)
    write_category_list(
        "book", "openlibrary", "Sample Books", SAMPLE_BOOKS, lambda url: url
    )
    write_category_list("comic", "comicvine", "Sample Comics", SAMPLE_COMICS)
    write_category_list("boardgame", "bgg", "Sample Board Games", SAMPLE_BOARDGAMES)
    write_category_list(
        "podcast", "pocketcasts", "Sample Podcasts", SAMPLE_PODCASTS, lambda url: url
    )

    # TV shows also get a linked season (season_number=1) per show.
    tv_list_uid = "sample-list-tv"
    tv_list_name = "Sample TV Shows"
    season_list_uid = "sample-list-season"
    season_list_name = "Sample TV Seasons"
    write_list_row(
        {
            "list_uid": tv_list_uid,
            "list_name": tv_list_name,
            "list_description": "All five sample TV shows",
            "list_visibility": "private",
        },
    )
    write_list_row(
        {
            "list_uid": season_list_uid,
            "list_name": season_list_name,
            "list_description": "Season 1 of each sample TV show",
            "list_visibility": "private",
        },
    )
    for (media_id, title, show_path, season_path), (status, score) in zip(
        SAMPLE_TV_SHOWS,
        status_score_sequence,
        strict=False,
    ):
        tv_track_vals = {"status": status}
        if score:
            tv_track_vals["score"] = score
        tv_item_vals = {
            "media_id": media_id,
            "source": "tmdb",
            "media_type": "tv",
            "title": title,
            "image": tmdb_image(show_path),
        }
        season_item_vals = {
            **tv_item_vals,
            "media_type": "season",
            "season_number": "1",
            "image": tmdb_image(season_path),
        }
        write_media_row(tv_item_vals, tv_track_vals)
        write_media_row(season_item_vals, tv_track_vals)
        write_list_item_row(
            tv_item_vals, {"list_uid": tv_list_uid, "list_name": tv_list_name}
        )
        write_list_item_row(
            season_item_vals,
            {"list_uid": season_list_uid, "list_name": season_list_name},
        )

    # Music artists and their most iconic album. ArtistTracker/AlbumTracker
    # aren't Item-backed, so they can't belong to a CustomList or the smart
    # list below -- that's a structural constraint of the data model, not an
    # omission.
    for (artist_mbid, artist_name, release_group_id, album_title), (
        status,
        score,
    ) in zip(
        SAMPLE_MUSIC,
        status_score_sequence,
        strict=False,
    ):
        track_vals = {"status": status}
        if score:
            track_vals["score"] = score
        write_media_row(
            {
                "media_id": artist_mbid,
                "source": "musicbrainz",
                "media_type": "music_artist",
                "title": artist_name,
            },
            track_vals,
        )
        write_media_row(
            {
                "media_id": release_group_id,
                "source": "musicbrainz",
                "media_type": "music_album",
                "title": album_title,
                "image": f"https://coverartarchive.org/release-group/{release_group_id}/front",
            },
            track_vals,
        )

    # A single smart list that queries across every list-eligible media type
    # at once: the top-rated Completed pick from each, kept in sync
    # automatically as the user's library changes.
    write_list_row(
        {
            "list_uid": "sample-list-smart",
            "list_name": "Top-Rated Completed (All Types)",
            "list_description": (
                "Auto-updates with every Completed item scored 8 or higher, across all media types"
            ),
            "list_visibility": "private",
            "list_is_smart": "true",
            "list_smart_filters": json.dumps(
                {"status": "Completed", "rating_min": "8"}
            ),
        },
    )

    return output.getvalue()
