"""Import one Plex user's play history from a connected Tautulli server.

Each finished Tautulli session becomes one Floppy play. An unfinished one keeps
its resume position, under the same minimum as a media-server stop. Titles this
import adds are In Progress, or Paused when their latest activity is over 30
days old. Dropped is the user's choice and is never changed. Resumed sessions share
a ``reference_id``, so they count once; a rewatch gets a new one. Handled
sessions are remembered in ``TautulliImportedPlay``, so a rerun adds nothing
and never brings back a play the user has since deleted. Existing plays are
never edited. See docs/integrations/tautulli.md.
"""

import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from django.db import IntegrityError, transaction
from django.utils import timezone

import app.models
from api.fork_views_playback import (
    complete_playback_progress,
    upsert_playback_progress,
)
from app import fork_services_episode, fork_services_movie
from app import fork_services_play_dedupe as play_dedupe
from app.log_safety import exception_summary
from app.models import MediaTypes, Sources, Status
from app.providers import services, tmdb
from integrations import connection_health, episode_orders, import_progress
from integrations.imports import helpers, media_types
from integrations.matching import split_title_country, split_title_year, title_matches
from integrations.models import ImportRun, TautulliAccount, TautulliImportedPlay
from integrations.tautulli_api import (
    TautulliAuthError,
    TautulliClient,
    TautulliError,
)
from integrations.webhooks.base import _is_transient_provider_error
from integrations.webhooks.plex import PlexWebhookProcessor
from integrations.webhooks.write_policy import minimum_stop_position_seconds

logger = logging.getLogger(__name__)

ENTRY_SOURCE = "tautulli"
FULL = "full"
# Tautulli filters by the day a session started, in its own time zone, so each
# catch-up re-reads a week. Remembered sessions are skipped without a lookup.
OVERLAP = timedelta(days=7)
MAX_WARNINGS = 20
# ``watched_status`` is graded (0, 0.25 ... 1); only 1 passed the server's own
# "watched" threshold.
WATCHED = 1
# A part-watched title or part-finished show this old is Paused, not In Progress.
STALE_AFTER = timedelta(days=30)


class _UnmatchedError(Exception):
    """A history row that cannot be tied to a title with confidence."""

    def __init__(self, reason):
        """Keep the short reason shown in the import summary."""
        super().__init__(reason)


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _moment(value):
    seconds = _int(value)
    if not seconds or seconds < 0:
        return None
    return datetime.fromtimestamp(seconds, tz=UTC)


def finished_at(row):
    """Return when a session ended.

    Tautulli records no separate "became watched" time, so a play is dated by
    when its session stopped. Older rows without it fall back to start plus
    play time (``duration`` before ``play_duration`` existed).
    """
    stopped = _moment(row.get("stopped"))
    if stopped:
        return stopped
    started = _moment(row.get("started")) or _moment(row.get("date"))
    if started is None:
        return None
    seconds = _int(row.get("play_duration", row.get("duration"))) or 0
    return started + timedelta(seconds=max(seconds, 0))


def is_watched(row):
    """Return whether Tautulli counts this session as watched."""
    try:
        return float(row.get("watched_status") or 0) >= WATCHED
    except (TypeError, ValueError):
        return False


def external_ids(metadata):
    """Read TMDB, TVDB and IMDb ids from modern or legacy Plex GUIDs."""
    return PlexWebhookProcessor()._extract_external_ids(
        {
            "Metadata": {
                "guid": metadata.get("guid"),
                "Guid": metadata.get("guids") or [],
            },
        },
    )


class TautulliImporter:
    """Replay one account's watched sessions into the user's library."""

    def __init__(self, user, account, client):
        """Hold the per-run caches."""
        self.user = user
        self.account = account
        self.client = client
        self.counts = {MediaTypes.MOVIE.value: 0, MediaTypes.EPISODE.value: 0}
        self.skipped = defaultdict(int)
        self.warnings = []
        self._metadata = {}
        self._shows = {}
        self._movies = {}
        self._seasons = {}
        self._claimed = set()
        # Films already counted when they showed up unfinished in this run.
        self._started = set()
        # Movie and TV entries this run added, to pause the stale ones.
        self._new_movies = set()
        self._new_shows = set()
        self._deleted = helpers.get_deleted_media(user)
        self._tracked = PlexWebhookProcessor()
        self._tracked.SOURCE_LABEL = ENTRY_SOURCE

    # --- reading --------------------------------------------------------------

    def run(self, *, after):
        """Import every watched session newer than ``after`` (all when None)."""
        handled = set(
            TautulliImportedPlay.objects.filter(account=self.account).values_list(
                "key",
                flat=True,
            ),
        )
        try:
            for index, (row, total) in enumerate(
                self.client.iter_history(self.account.tautulli_user_id, after=after),
                start=1,
            ):
                import_progress.report(index, max(total, index), "Tautulli history")
                self._row(row, handled)
        finally:
            # Also after a failure: saved sessions are not read again.
            self._pause_stale()

        import_run_id = import_progress.get_current_import_run_id()
        skipped = sum(self.skipped.values())
        if import_run_id:
            ImportRun.objects.filter(id=import_run_id).update(skipped_count=skipped)
        for reason, count in self.skipped.items():
            self.warnings.append(f"Skipped {count} session(s): {reason}.")
        return self.counts, "\n".join(dict.fromkeys(self.warnings))

    def _key(self, row):
        reference = row.get("reference_id") or row.get("row_id") or row.get("id")
        if not reference:
            return None
        return f"{self.account.server_id}:{reference}:{row.get('rating_key')}"

    def _row(self, row, handled):
        # Another household member's row must never land here, even if the
        # server ignored the user filter.
        if str(row.get("user_id")) != self.account.tautulli_user_id:
            return
        media_type = row.get("media_type")
        if media_type not in {"movie", "episode"} or _int(row.get("live")):
            return
        if not media_types.selected(media_type):
            return
        finished = is_watched(row)
        key = self._key(row)
        watched = finished_at(row)
        if key is None or watched is None:
            self.skipped["no session id or time"] += 1
            return
        if key in handled:
            return
        if not finished:
            # Its own mark: the resumed session that finishes it shares ``key``.
            session = f"{key}:{row.get('row_id') or row.get('id')}:unfinished"
            if session in handled or not _int(row.get("percent_complete")):
                return

        title = row.get("full_title") or row.get("title") or "Unknown title"
        try:
            if not finished:
                key = session
                created = self._unfinished(row, media_type, watched)
                if created is None:
                    return
            elif media_type == "movie":
                created = self._movie(row, key, watched)
            else:
                created = self._episode(row, key, watched)
        except _UnmatchedError as reason:
            self.skipped[str(reason)] += 1
            if len(self.warnings) < MAX_WARNINGS:
                self.warnings.append(f"{title}: {reason}.")
            return
        except services.ProviderAPIError as error:
            # An outage is not a verdict on the title: fail the run so the
            # cursor stays put and the next run retries. A 404 is a verdict.
            if _is_transient_provider_error(error):
                raise
            self.skipped["title not found on the metadata provider"] += 1
            return
        except IntegrityError as error:
            logger.warning(
                "Tautulli session could not be saved: %s",
                exception_summary(error),
            )
            self.skipped["could not be saved"] += 1
            return

        if finished and created:
            self._close_resume_point(row, media_type, watched)
            # A film counted when it appeared unfinished is not counted again.
            counted = media_type == "movie" and row.get("rating_key") in self._started
            self._started.discard(row.get("rating_key"))
            created = not counted
        elif created and media_type == "movie":
            self._started.add(row.get("rating_key"))
        handled.add(key)
        TautulliImportedPlay.objects.get_or_create(account=self.account, key=key)
        if created:
            self.counts[media_type] += 1

    def _item_metadata(self, rating_key):
        if not rating_key:
            return {}
        rating_key = str(rating_key)
        if rating_key not in self._metadata:
            self._metadata[rating_key] = self.client.metadata(rating_key)
        return self._metadata[rating_key]

    # --- matching -------------------------------------------------------------

    def _search(self, media_type, title, year):
        """Return the TMDB id of the only exact title match, else None."""
        title, title_year = split_title_year(title or "")
        title, _country = split_title_country(title)
        if not title:
            return None
        results = tmdb.search(media_type, title, page=1) or {}
        matches = title_matches(
            results.get("results") or [],
            title,
            year=year or title_year,
        )
        ids = {str(match["media_id"]) for match in matches if match.get("media_id")}
        return ids.pop() if len(ids) == 1 else None

    def _find(self, ids, results_key):
        for key in ("tvdb_id", "imdb_id"):
            if ids.get(key):
                found = tmdb.find(ids[key], key).get(results_key)
                if found:
                    return found[0]
        return None

    def _movie_id(self, row):
        rating_key = row.get("rating_key")
        if rating_key not in self._movies:
            metadata = self._item_metadata(rating_key)
            # A deleted item has no metadata; its history row keeps the GUID.
            ids = external_ids(metadata or {"guid": row.get("guid")})
            media_id = ids.get("tmdb_id")
            if not media_id:
                found = self._find(ids, "movie_results")
                media_id = found.get("id") if found else None
            if not media_id:
                year = _int(row.get("year"))
                # Without a year a title alone is too weak to record a film.
                if year:
                    media_id = self._search(
                        MediaTypes.MOVIE.value,
                        row.get("title"),
                        year,
                    )
            self._movies[rating_key] = (
                (str(media_id) if media_id else None),
                _int(metadata.get("duration")),
            )
        media_id, duration = self._movies[rating_key]
        if not media_id:
            reason = "no matching movie"
            raise _UnmatchedError(reason)
        return media_id, duration

    def _show(self, row):
        """Return ``(tmdb_show_id, ids)`` for an episode row's series."""
        key = row.get("grandparent_rating_key") or row.get("grandparent_title")
        if key not in self._shows:
            ids = external_ids(self._item_metadata(row.get("grandparent_rating_key")))
            if not any(ids.get(name) for name in ("tmdb_id", "tvdb_id", "imdb_id")):
                # Legacy agents put the show id in the episode's own GUID.
                legacy = str(row.get("guid") or "")
                if legacy.startswith("com.plexapp.agents."):
                    ids = external_ids({"guid": legacy})
            media_id = ids.get("tmdb_id")
            if not media_id:
                found = self._find(ids, "tv_results")
                media_id = found.get("id") if found else None
            if not media_id:
                media_id = self._search(
                    MediaTypes.TV.value,
                    row.get("grandparent_title"),
                    None,
                )
            self._shows[key] = ((str(media_id) if media_id else None), ids)
        media_id, ids = self._shows[key]
        if not media_id:
            reason = "no matching show"
            raise _UnmatchedError(reason)
        return media_id, ids

    def _season(self, media_id, season_number):
        key = (media_id, season_number)
        if key not in self._seasons:
            data = tmdb.tv_with_seasons(media_id, [season_number])
            season = data.get(f"season/{season_number}") or {}
            self._seasons[key] = {
                episode.get("episode_number"): episode
                for episode in season.get("episodes") or []
            }
        return self._seasons[key]

    def _episode_coordinates(self, row):
        """Return ``(show_id, season, episode, ids)`` that TMDB agrees exists."""
        show_id, ids = self._show(row)
        season = _int(row.get("parent_media_index"))
        number = _int(row.get("media_index"))
        if season is not None and number and number in self._season(show_id, season):
            return show_id, season, number, ids
        # The library may number episodes another way (TVDB order). The
        # episode's own ids name it exactly.
        episode_ids = external_ids(self._item_metadata(row.get("rating_key")))
        found = self._find(episode_ids, "tv_episode_results")
        if found and str(found.get("show_id")) == show_id:
            return show_id, found["season_number"], found["episode_number"], ids
        reason = "no matching episode"
        raise _UnmatchedError(reason)

    # --- writing --------------------------------------------------------------

    def _is_duplicate(self, plays, runtime_minutes, watched):
        """Claim the nearest play another source already recorded, if any.

        Tautulli's own plays are left out: two of its sessions with different
        reference ids are two viewings, however close. Each existing play can
        absorb only one session.
        """
        window = play_dedupe.duplicate_play_window(runtime_minutes)
        nearby = [
            (abs(played_at - watched), pk)
            for pk, played_at, external_id in plays
            if played_at
            and pk not in self._claimed
            and not str(external_id or "").startswith(f"{ENTRY_SOURCE}:")
            and abs(played_at - watched) < window
        ]
        if not nearby:
            return False
        self._claimed.add(min(nearby, key=lambda pair: pair[0])[1])
        return True

    def _movie(self, row, key, watched):
        media_id, duration = self._movie_id(row)
        if media_id in self._deleted[MediaTypes.MOVIE.value][Sources.TMDB.value]:
            reason = "deleted in Floppy"
            raise _UnmatchedError(reason)
        movies = app.models.Movie.objects.filter(
            user=self.user,
            item__media_id=media_id,
            item__source=Sources.TMDB.value,
        )
        plays = [
            (("play", pk), end_date, external_id)
            for pk, end_date, external_id in app.models.MoviePlay.objects.filter(
                movie__in=movies,
            ).values_list("pk", "end_date", "external_id")
        ]
        # A tracker row without play rows carries its one play on itself.
        plays += [
            (("movie", pk), end_date, None)
            for pk, end_date in movies.filter(plays__isnull=True).values_list(
                "pk",
                "end_date",
            )
        ]
        source_id = f"{ENTRY_SOURCE}:{key}"
        if any(external_id == source_id for _pk, _end, external_id in plays):
            return False
        runtime = duration // 60000 if duration else None
        if self._is_duplicate(plays, runtime, watched):
            return False

        with transaction.atomic():
            movie = fork_services_movie.resolve_or_create_movie(
                self.user,
                media_id,
                Sources.TMDB.value,
            )
            self._stamp_run(movie)
            _play, created = movie.watch(
                watched,
                external_id=source_id,
                entry_source=ENTRY_SOURCE,
            )
        return created

    def _episode(self, row, key, watched):
        show_id, season_number, episode_number, ids = self._episode_coordinates(row)
        if show_id in self._deleted[MediaTypes.TV.value][Sources.TMDB.value]:
            reason = "deleted in Floppy"
            raise _UnmatchedError(reason)

        targets = episode_orders.resolve_incoming(
            self.user,
            show_id,
            Sources.TMDB.value,
            season_number,
            episode_number,
            integration=ENTRY_SOURCE,
        )
        if targets is not None:
            if not targets:
                reason = "episode order needs review"
                raise _UnmatchedError(reason)
            plays = app.models.Episode.objects.filter(
                related_season__user=self.user,
                item__in=targets,
            )
            before = plays.count()
            episode_orders.apply_targets(self.user, targets, watched_at=watched)
            return plays.count() > before

        media_id, source = self._show_home(ids, show_id)
        operation_id = uuid5(NAMESPACE_URL, f"{ENTRY_SOURCE}:{self.user.id}:{key}")
        episodes = app.models.Episode.objects.filter(
            related_season__user=self.user,
            item__media_id=media_id,
            item__source=source,
            item__season_number=season_number,
            item__episode_number=episode_number,
        )
        if episodes.filter(watch_operation_id=operation_id).exists():
            return False
        runtime = (self._season(show_id, season_number).get(episode_number) or {}).get(
            "runtime",
        )
        plays = [
            (("episode", pk), end_date, external_id)
            for pk, end_date, external_id in episodes.values_list(
                "pk",
                "end_date",
                "external_id",
            )
        ]
        if self._is_duplicate(plays, _int(runtime), watched):
            return False

        with transaction.atomic():
            new_show = self._tracked_show(media_id, source) is None
            season = fork_services_episode.resolve_or_create_season(
                self.user,
                media_id,
                source,
                season_number,
            )
            if new_show:
                self._new_shows.add(season.related_tv.pk)
            result = season.watch(
                episode_number,
                watched,
                watch_operation_id=operation_id,
                external_id=f"{ENTRY_SOURCE}:{key}",
                entry_source=ENTRY_SOURCE,
            )
        return result.created

    def _close_resume_point(self, row, media_type, watched):
        """Date the title's resume point as finished, if it has one."""
        if media_type == "movie":
            media_id, _duration = self._movie_id(row)
            filters = {"item__media_id": media_id}
        else:
            show_id, season_number, episode_number, _ids = self._episode_coordinates(
                row,
            )
            filters = {
                "item__media_id": show_id,
                "item__season_number": season_number,
                "item__episode_number": episode_number,
            }
        open_points = app.models.PlaybackProgress.objects.filter(
            user=self.user,
            completed=False,
            item__media_type=media_type,
            **filters,
        ).values_list("item_id", flat=True)
        for item_id in list(open_points):
            complete_playback_progress(self.user.id, item_id, event_at=watched.timestamp())

    # --- unfinished sessions ----------------------------------------------------

    def _resume_point(self, row, duration_ms):
        """Return ``(position, duration)`` in seconds, or None for a brief skim."""
        percent = min(_int(row.get("percent_complete")) or 0, 100)
        duration = duration_ms // 1000 if duration_ms else None
        if duration is None:
            # No runtime to place it in; only the time actually played is known.
            played = _int(row.get("play_duration", row.get("duration"))) or 0
            if played < minimum_stop_position_seconds():
                return None
            return played, None
        position = duration * percent // 100
        if position < minimum_stop_position_seconds(duration):
            return None
        return position, duration

    def _unfinished(self, row, media_type, stopped):
        """Keep a part-watched session's position, and list the title if new.

        Returns True when the title newly appears in the library, False when
        only a position was saved, and None for a skim that records nothing.
        Only a missing or Paused entry changes status.
        """
        if media_type == "movie":
            return self._unfinished_movie(row, stopped)
        return self._unfinished_episode(row, stopped)

    def _unfinished_movie(self, row, stopped):
        media_id, duration = self._movie_id(row)
        point = self._resume_point(row, duration)
        if point is None:
            return None
        if media_id in self._deleted[MediaTypes.MOVIE.value][Sources.TMDB.value]:
            reason = "deleted in Floppy"
            raise _UnmatchedError(reason)
        movies = app.models.Movie.objects.filter(
            user=self.user,
            item__media_id=media_id,
            item__source=Sources.TMDB.value,
        )
        finishes = [
            *movies.values_list("end_date", flat=True),
            *app.models.MoviePlay.objects.filter(movie__in=movies).values_list(
                "end_date",
                flat=True,
            ),
        ]
        with transaction.atomic():
            created = not movies.exists()
            if created:
                movie = fork_services_movie.resolve_or_create_movie(
                    self.user,
                    media_id,
                    Sources.TMDB.value,
                )
                movie.start_date = _moment(row.get("started")) or stopped
                movie.entry_source = ENTRY_SOURCE
                movie.save(update_fields=["start_date", "entry_source"])
                self._stamp_run(movie)
                self._new_movies.add(movie.pk)
            else:
                movie = movies.order_by("-created_at").first()
                self._resume_paused(movie, stopped)
            self._save_position(movie.item, point, stopped, finishes)
        return created

    def _unfinished_episode(self, row, stopped):
        show_id, season_number, episode_number, ids = self._episode_coordinates(row)
        metadata = self._season(show_id, season_number).get(episode_number) or {}
        runtime = _int(metadata.get("runtime"))
        duration = _int(self._item_metadata(row.get("rating_key")).get("duration"))
        point = self._resume_point(
            row,
            duration or (runtime * 60000 if runtime else None),
        )
        if point is None:
            return None
        if show_id in self._deleted[MediaTypes.TV.value][Sources.TMDB.value]:
            reason = "deleted in Floppy"
            raise _UnmatchedError(reason)
        media_id, source = self._show_home(ids, show_id)
        show = self._tracked_show(media_id, source)
        finishes = app.models.Episode.objects.filter(
            related_season__user=self.user,
            item__media_id=media_id,
            item__source=source,
            item__season_number=season_number,
            item__episode_number=episode_number,
        ).values_list("end_date", flat=True)
        with transaction.atomic():
            created = show is None
            if not created:
                self._resume_paused(show, stopped)
            # A show that is not being watched gains no new season entry; only
            # the episode's identity is needed to hold the position.
            season = fork_services_episode.resolve_or_create_season(
                self.user,
                media_id,
                source,
                season_number,
                prepare_only=not created and show.status != Status.IN_PROGRESS.value,
            )
            if created:
                self._new_shows.add(season.related_tv.pk)
            self._save_position(
                season.get_episode_item(episode_number),
                point,
                stopped,
                list(finishes),
            )
        return created

    # --- status -----------------------------------------------------------------

    def _show_home(self, ids, show_id):
        """Return the ``(media_id, source)`` this show is tracked under."""
        # Keep a show the user already tracks from TVDB in its own entry.
        tracked = self._tracked._find_existing_tracked_tv_item(self.user, ids, show_id)
        if tracked:
            return tracked.media_id, tracked.source
        return show_id, Sources.TMDB.value

    def _tracked_show(self, media_id, source):
        return app.models.TV.objects.filter(
            user=self.user,
            item__media_id=media_id,
            item__source=source,
        ).first()

    def _resume_paused(self, entry, stopped):
        """Move a Paused entry to In Progress for a recent session only."""
        if (
            entry.status == Status.PAUSED.value
            and stopped > timezone.now() - STALE_AFTER
        ):
            entry.status = Status.IN_PROGRESS.value
            entry.save()

    def _pause_stale(self):
        """Pause what this run added if its latest activity is old."""
        cutoff = timezone.now() - STALE_AFTER
        positions = app.models.PlaybackProgress.objects.filter(user=self.user)
        for movie in app.models.Movie.objects.filter(
            pk__in=self._new_movies,
            status=Status.IN_PROGRESS.value,
        ).select_related("item"):
            latest = positions.filter(item=movie.item).values_list(
                "last_event_at",
                flat=True,
            )
            self._pause_if_older(movie, latest, cutoff)
        for show in app.models.TV.objects.filter(
            pk__in=self._new_shows,
            status=Status.IN_PROGRESS.value,
        ).select_related("item"):
            same_show = {
                "item__media_id": show.item.media_id,
                "item__source": show.item.source,
            }
            latest = [
                *positions.filter(**same_show).values_list("last_event_at", flat=True),
                *app.models.Episode.objects.filter(
                    related_season__user=self.user,
                    **same_show,
                ).values_list("end_date", flat=True),
            ]
            self._pause_if_older(show, latest, cutoff)

    def _pause_if_older(self, entry, moments, cutoff):
        known = [moment for moment in moments if moment]
        if known and max(known) < cutoff:
            entry.status = Status.PAUSED.value
            entry.save()

    def _save_position(self, item, point, stopped, finishes):
        """Store the position; closed when a later play already finished it."""
        upsert_playback_progress(
            self.user,
            item,
            point[0],
            point[1],
            completed=any(moment and moment >= stopped for moment in finishes),
            event_at=stopped.timestamp(),
        )

    def _stamp_run(self, movie):
        import_run_id = import_progress.get_current_import_run_id()
        if import_run_id and movie.import_run_id != import_run_id:
            movie.import_run_id = import_run_id
            movie.save(update_fields=["import_run"])


def _require_same_server(account, server_id):
    if server_id != account.server_id:
        msg = (
            "This Tautulli now reports a different Plex server. "
            "Disconnect and connect it again."
        )
        raise TautulliError(msg)


def importer(identifier, user, mode):
    """Import new history, or all of it when ``identifier`` is ``"full"``.

    ``mode`` is unused: existing plays are never overwritten.
    """
    del mode
    account = TautulliAccount.objects.filter(user=user).first()
    if not account or not account.api_key:
        msg = "Connect Tautulli before importing history."
        raise helpers.MediaImportError(msg)
    if not account.tautulli_user_id:
        msg = "Choose which Tautulli user is you before importing history."
        raise helpers.MediaImportError(msg)

    started = timezone.now()
    client = TautulliClient(account.base_url, helpers.decrypt_or_raise(account.api_key))
    after = None
    if identifier != FULL and account.history_synced_at:
        after = (account.history_synced_at - OVERLAP).date()

    try:
        server_id, _name = client.server_info()
        _require_same_server(account, server_id)
        run = TautulliImporter(user, account, client)
        counts, warnings = run.run(after=after)
    except TautulliError as error:
        auth = isinstance(error, TautulliAuthError)
        connection_health.record_failure(account, error, auth=auth)
        error_type = helpers.ConnectionAuthError if auth else helpers.MediaImportError
        raise error_type(str(error)) from error

    account.last_sync_at = timezone.now()
    account.history_synced_at = started
    connection_health.record_success(
        account,
        extra_fields=("last_sync_at", "history_synced_at"),
    )
    return counts, warnings
