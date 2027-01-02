import json
import logging
from datetime import timedelta

from billiard.exceptions import SoftTimeLimitExceeded
from celery import current_task, shared_task
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

import events
from app import backfill_queue, cache_safety, cache_utils, statistics_sync
from app.log_safety import exception_summary
from app.mixins import disable_fetch_releases
from app.providers import credentials
from app.services.watch_state import importing_watch_state
from integrations import (
    connection_health,
    import_progress,
    netflix_settle,
    tubehaus_watch_later,
    youtube_history_export,
)
from integrations.imports import (
    anilist,
    audiobookshelf,
    bookorbit,
    calibre,
    clz,
    goodreads,
    gpodder,
    grouvee,
    hardcover,
    helpers,
    hltb,
    imdb,
    jellyfin_playback_reporting,
    kapowarr,
    kavita,
    kitsu,
    komga,
    koreader,
    letterboxd,
    listenbrainz,
    mal,
    mangabaka,
    mdblist,
    mylar,
    netflix,
    playnite,
    plex,
    pocketcasts,
    psn,
    radarr,
    romm,
    simkl,
    sonarr,
    steam,
    storygraph,
    storyteller,
    stremio,
    tautulli,
    trakt,
    trakt_collection,
    trakt_export,
    trakt_export_preview,
    tubehaus,
    tvtime,
    vestigo,
    wetrakr,
    xbox,
    yamtrack,
    youtube_history,
    youtube_takeout,
)
from integrations.imports import media_types as media_type_scope
from integrations.imports.helpers import MediaImportError
from integrations.jellyfin_client import JellyfinClientError
from integrations.jellyfin_sync import (
    JELLYFIN_PUSH_TASK_NAME,
    JellyfinPushSyncService,
    format_jellyfin_push_message,
)
from integrations.models import (
    ImportRun,
    NetflixPendingRow,
    PocketCastsAccount,
    TubeHausAccount,
    YouTubeAccount,
)
from integrations.plex_watchlist import PlexWatchlistSyncService
from integrations.tasks import _jellyfin_health
from integrations.tasks._import_helpers import (
    GOODREADS_IMPORT_TASK_NAME,
    LEGACY_GOODREADS_IMPORT_TASK_NAMES,
    LETTERBOXD_IMPORT_SOFT_TIME_LIMIT,
    LETTERBOXD_IMPORT_TIME_LIMIT,
    LISTENBRAINZ_IMPORT_SOFT_TIME_LIMIT,
    LISTENBRAINZ_IMPORT_TIME_LIMIT,
    STREMIO_IMPORT_SOFT_TIME_LIMIT,
    STREMIO_IMPORT_TIME_LIMIT,
    TAUTULLI_IMPORT_SOFT_TIME_LIMIT,
    TAUTULLI_IMPORT_TIME_LIMIT,
    WETRAKR_IMPORT_SOFT_TIME_LIMIT,
    WETRAKR_IMPORT_TIME_LIMIT,
    YOUTUBE_HISTORY_SOFT_TIME_LIMIT,
    YOUTUBE_HISTORY_TIME_LIMIT,
    YOUTUBE_TAKEOUT_IMPORT_SOFT_TIME_LIMIT,
    YOUTUBE_TAKEOUT_IMPORT_TIME_LIMIT,
    _run_file_import,
    format_import_message,
    format_watchlist_sync_message,
    has_imported_media,
    import_run_counts,
)
from integrations.tasks._plex_collection import update_collection_metadata_from_plex
from integrations.upload_staging import open_import_file

logger = logging.getLogger(__name__)

# Importers whose every write either saves through the ORM (post_save marks
# the day), goes through helpers.bulk_create_media, or is reported with
# helpers.note_bulk_rows, so a changed poll refreshes only the days it touched
# instead of the whole library. Left out: trakt (durable, resumable chunks),
# and the one-off file importers, where a full refresh after a big upload is
# what the user expects. See docs/architecture/statistics-sync.md.
DAY_SCOPED_IMPORTERS = (
    pocketcasts.importer,
    gpodder.importer,
    simkl.importer,
    mal.importer,
    anilist.importer,
    kitsu.importer,
    mangabaka.importer,
    komga.importer,
    bookorbit.importer,
    vestigo.importer,
    romm.importer,
    kavita.importer,
    storyteller.importer,
    koreader.importer,
    audiobookshelf.importer,
    hardcover.sync_importer,
    psn.importer,
    steam.importer,
    xbox.importer,
    radarr.importer,
    sonarr.importer,
    mylar.importer,
    kapowarr.importer,
    plex.importer,
    plex.mark_watched_importer,
    mdblist.importer,
    stremio.importer,
    tautulli.importer,
    youtube_history.importer,
    tubehaus.importer,
)

# A sync that dies leaves its lock behind; it expires on its own after this.
PSN_IMPORT_LOCK_SECONDS = 15 * 60



# Sources that read "Watchlist only" and "Collection only" themselves, and the
# ones among them that hold collection data.
MODE_AWARE_SOURCES = frozenset(
    {"plex", "trakt", "trakt_export", "wetrakr", "mdblist", "trakt_collection"},
)
COLLECTION_SOURCES = frozenset(
    {"plex", "trakt", "trakt_export", "mdblist", "trakt_collection"},
)


def import_media(
    importer_func,
    identifier,
    user_id,
    mode,
    oauth_username=None,
    media_types=None,
    **extra_kwargs,
):
    """Handle the import process for different media services."""
    user = get_user_model().objects.get(id=user_id)
    if not user.is_active:
        # Deactivated after the task was queued: an import is new provider
        # work that mutates tracking state, so it must not run. No ImportRun
        # row either — the skip is not an import.
        logger.info("import_skipped_inactive_user user_id=%s", user_id)
        return "Import skipped: the account is deactivated."
    task_id = current_task.request.id if current_task and current_task.request else None
    day_scoped = importer_func in DAY_SCOPED_IMPORTERS

    source = getattr(importer_func, "__module__", "").rsplit(".", 1)[-1]
    # A connected account's sync uses the choice saved for it. A WeTrakr file
    # shares its module name, so it is told apart by the function.
    if media_types is None and source in media_type_scope.CONNECTED_SOURCES and (
        importer_func is not jellyfin_playback_reporting.importer
    ) and (
        source != "wetrakr" or importer_func is wetrakr.account_importer
    ):
        media_types = media_type_scope.saved(user, source)
    if mode == "update_collection" and source not in COLLECTION_SOURCES:
        return f"{source.replace('_', ' ').title()} has no collection data, so there was nothing to update."
    # A source that reads these modes itself keeps its own rules; every other
    # source runs as "new" so no existing entry is touched.
    watchlist_scope = False
    if mode in helpers.SINGLE_PURPOSE_MODES and source not in MODE_AWARE_SOURCES:
        watchlist_scope = mode == "watchlist"
        mode = "new"
    import_run = None
    state = {}
    if importer_func is trakt.importer:
        from integrations.imports import durable

        # Credentials never participate in checkpoint storage. Public/OAuth
        # identity and mode must match the original immutable eligibility plan.
        # A partial media type choice is part of the identity too. Everything
        # keeps the old key, so earlier checkpoints still resume.
        picked = media_type_scope.clean(source, media_types)
        identity = [user_id, mode, oauth_username, *([picked] if picked else [])]
        state["request_key"] = durable.digest(identity)
        import_run = ImportRun.objects.filter(
            user=user, source=source, cancel_requested=False,
            prepared_state__request_key=state["request_key"],
            status__in=[ImportRun.Status.FAILED, ImportRun.Status.RUNNING],
        ).filter(
            Q(lease_expires_at__isnull=True) | Q(lease_expires_at__lte=timezone.now()),
        ).order_by("started_at").first()
        if import_run is None and ImportRun.objects.filter(
            user=user, source=source, status__in=[ImportRun.Status.FAILED, ImportRun.Status.RUNNING],
        ).exclude(prepared_digest="").exclude(phase="complete").exists():
            message = "An interrupted Trakt import must resume with its original identity, mode and media types before starting another."
            raise helpers.MediaImportError(message)
    if import_run is None:
        import_run = ImportRun.objects.create(user=user, source=source, task_id=task_id, prepared_state=state)
    else:
        ImportRun.objects.filter(pk=import_run.pk).update(task_id=task_id)

    try:
        with (
            disable_fetch_releases(),
            import_progress.tracking(task_id, import_run.id),
            backfill_queue.defer_backfill_publication(),
            statistics_sync.coalesce_import_changes(user_id) as statistics_changes,
            # A Celery task runs no middleware, so without this the importer
            # would not see the user's personal provider keys (#1488).
            credentials.current_user_scope(user),
            helpers.watchlist_only_scope(watchlist_scope),
            media_type_scope.scope(source, media_types),
            helpers.record_bulk_rows() as bulk_rows,
            importing_watch_state(),
        ):
            # Every import shows a stage from its first second, even before
            # (or without) the importer's own per-item reports.
            import_progress.report(0, None, "Starting import")
            if oauth_username is None:
                imported_counts, warnings = importer_func(
                    identifier,
                    user,
                    mode,
                    **extra_kwargs,
                )
            else:
                imported_counts, warnings = importer_func(
                    identifier,
                    user,
                    mode,
                    username=oauth_username,
                    **extra_kwargs,
                )
            statistics_changes["unchanged"] = not has_imported_media(imported_counts)
            if day_scoped:
                statistics_changes["scoped"] = helpers.publish_bulk_rows(
                    user_id, bulk_rows
                )
    except BaseException:
        # BaseException so a soft time limit or worker shutdown still leaves a
        # record. RUNNING only: a cancel has already marked the row CANCELLED.
        ImportRun.objects.filter(
            id=import_run.id,
            status=ImportRun.Status.RUNNING,
        ).update(
            status=ImportRun.Status.FAILED,
            finished_at=timezone.now(),
        )
        raise

    created_count, updated_count = import_run_counts(imported_counts)
    import_run.refresh_from_db()
    completion = ImportRun.objects.filter(id=import_run.id)
    if import_run.prepared_digest:
        completion = completion.filter(status=ImportRun.Status.RUNNING, cancel_requested=False)
    completed = completion.update(
        status=ImportRun.Status.COMPLETED,
        created_count=created_count,
        updated_count=updated_count,
        skipped_count=imported_counts.get("skipped", 0),
        failed_count=imported_counts.get("failed", 0),
        finished_at=timezone.now(),
    )
    if import_run.prepared_digest and not completed:
        message = "Import cancelled; committed chunks remain recoverable."
        raise helpers.MediaImportError(message)

    # Imports run inside disable_fetch_releases(), so per-item calendar triggers are
    # suppressed and a catch-up reload is needed -- but only when something actually
    # landed. Recurring importers poll on a 2-hour schedule and usually import
    # nothing; firing an unscoped global reload each time was re-walking the whole
    # library (and holding the single celery-queue worker) for no reason.
    import_run.refresh_from_db()
    if import_run.prepared_digest:
        from integrations.imports import durable

        try:
            durable.publish_pending(import_run)
        except BaseException:
            ImportRun.objects.filter(pk=import_run.pk).update(status=ImportRun.Status.FAILED)
            raise
    elif has_imported_media(imported_counts) and importer_func in (
        gpodder.importer,
        youtube_history.importer,
    ):
        # GPodder saves each play through the ORM, so post_save already marked
        # the touched history and statistics days (it is day scoped, so no
        # sweep is left behind), and the importer queues a calendar reload for
        # just the items it created. It polls every 15 minutes; a library-wide
        # rebuild per imported play kept a small host busy (#1158).
        # The YouTube history sync is the same, and its videos carry no upload
        # date, so it has nothing to put on the calendar.
        logger.info(
            "import_catchup_skipped reason=signal_writes importer=%s user_id=%s",
            source,
            user_id,
        )
    elif has_imported_media(imported_counts) and day_scoped:
        # Rows it wrote were published above, day by day; no library-wide drop.
        events.tasks.reload_calendar.delay()
    elif has_imported_media(imported_counts):
        events.tasks.reload_calendar.delay()
        helpers.publish_everything(user.id)
    else:
        logger.info(
            "calendar_reload_skipped reason=no_items_imported importer=%s user_id=%s",
            getattr(importer_func, "__name__", importer_func),
            user_id,
        )

    if has_imported_media(imported_counts):
        # Importers write in bulk, which sends no save signal, so nothing
        # else clears the library pages and Home for these rows. Any type can
        # be among them, TV included, so the time-left order goes too. A poll
        # that imported nothing clears nothing.
        cache_utils.clear_library_view_caches(user_id, media_types=("tv",))

    # Queue collection metadata update task for media server imports
    _queue_post_import_collection_update(user_id, importer_func)

    return format_import_message(imported_counts, warnings)


# Seconds before each further try at a server that did not answer. Queued with a
# countdown, so no worker waits; after the last one the next scheduled sync runs.
ARR_RETRY_DELAYS = (2 * 60, 10 * 60)


def _run_arr_import(
    service_name,
    importer_func,
    user_id,
    mode,
    instance_id=None,
    *,
    retry_task,
    attempt=0,
):
    """Run ARR imports without surfacing expected connection failures as task tracebacks."""
    try:
        return import_media(
            importer_func, None, user_id, mode, instance_id=instance_id
        )
    except helpers.ConnectionUnreachableError as exc:
        logger.warning("%s import failed for user %s: %s", service_name, user_id, exc)
        if attempt >= len(ARR_RETRY_DELAYS):
            return f"{service_name} import failed: {exc}"
        delay = ARR_RETRY_DELAYS[attempt]
        retry_task.apply_async(
            kwargs={
                "user_id": user_id,
                "mode": mode,
                "instance_id": instance_id,
                "attempt": attempt + 1,
            },
            countdown=delay,
        )
        return (
            f"{service_name} import failed: {exc}. "
            f"Trying again in {delay // 60} minutes."
        )
    except helpers.MediaImportError as exc:
        logger.warning("%s import failed for user %s: %s", service_name, user_id, exc)
        return f"{service_name} import failed: {exc}"


def _queue_post_import_collection_update(user_id, importer_func):
    """Queue collection metadata update task after import if applicable.

    Args:
        user_id: User ID
        importer_func: The importer function that was called
    """
    # Check if this is a media server import that supports collection updates
    # Compare by function reference
    import integrations.imports.plex as plex_import_module

    if importer_func == plex_import_module.importer:
        # Queue Plex collection update (run after calendar reload with a delay)
        update_collection_metadata_from_plex.apply_async(
            args=("all", user_id),
            countdown=60,  # Run 60 seconds after import to allow calendar reload to complete
        )
        logger.info(
            "Queued post-import collection metadata update for user %s", user_id
        )
    # TODO: Add Jellyfin and Emby when their importers are available


@shared_task(name="Import from Trakt")
def import_trakt(user_id, mode, token=None, username=None, redirect_uri=None, media_types=None):
    """Celery task for importing media data from Trakt.

    Can import using either OAuth (token provided) or public username.
    """
    return import_media(
        trakt.importer,
        token,
        user_id,
        mode,
        username,
        redirect_uri=redirect_uri,
        media_types=media_types,
    )


@shared_task(name="Import from MDBList")
def import_mdblist(user_id, mode, username=None, media_types=None):
    """Celery task for importing tracking data from MDBList.

    The API key is decrypted from the user's MDBListAccount at run time so
    recurring schedules never persist it in PeriodicTask kwargs.
    """
    user = get_user_model().objects.get(id=user_id)
    account = getattr(user, "mdblist_account", None)
    if account is None:
        msg = "Connect your MDBList account before importing."
        raise helpers.MediaImportError(msg)
    api_key = helpers.decrypt_or_raise(account.api_key)
    return import_media(mdblist.importer, api_key, user_id, mode, media_types=media_types)


@shared_task(name="Import from SIMKL")
def import_simkl(
    token,
    user_id,
    mode,
    username=None,
    anime_destination=None,
    refresh_token=None,
    media_types=None,
):
    """Celery task for importing media data from SIMKL.

    `anime_destination` is accepted and ignored. Recurring schedules created
    before the option was removed persist it in their task kwargs, so dropping
    the parameter would break them on the next deploy.
    """
    return import_media(
        simkl.importer,
        token,
        user_id,
        mode,
        refresh_token=refresh_token,
        media_types=media_types,
    )


@shared_task(name="Import from MyAnimeList")
def import_mal(username, user_id, mode, private=False, media_types=None):
    """Celery task for importing anime and manga data from MyAnimeList."""
    return import_media(mal.importer, username, user_id, mode, private=private, media_types=media_types)


@shared_task(name="Import from AniList")
def import_anilist(user_id, mode, token=None, username=None, media_types=None):
    """Celery task for importing media data from AniList."""
    return import_media(anilist.importer, token, user_id, mode, username, media_types=media_types)


@shared_task(name="Import from Kitsu")
def import_kitsu(username, user_id, mode, media_types=None):
    """Celery task for importing anime and manga data from Kitsu."""
    return import_media(kitsu.importer, username, user_id, mode, media_types=media_types)


@shared_task(name="Import from MangaBaka")
def import_mangabaka(user_id, mode, token=None):
    """Celery task for importing a MangaBaka library.

    The saved account's token is read at run time, so a schedule never stores
    it. ``token`` is the encrypted one-off token the JSON import API passes.
    """
    if token:
        return import_media(mangabaka.importer, token, user_id, mode)
    user = get_user_model().objects.get(id=user_id)
    account = getattr(user, "mangabaka_account", None)
    if account is None:
        msg = "Connect your MangaBaka account before importing."
        raise helpers.MediaImportError(msg)
    try:
        result = import_media(mangabaka.importer, account.api_token, user_id, mode)
    except helpers.MediaImportError as error:
        connection_health.record_failure(
            account, error, auth=isinstance(error, helpers.ConnectionAuthError),
        )
        raise
    account.last_sync_at = timezone.now()
    connection_health.record_success(account, extra_fields=["last_sync_at"])
    return result


@shared_task(name="Import from Yamtrack")
def import_yamtrack(file, user_id, mode, media_types=None):
    """Celery task for importing a Floppy backup or Yamtrack CSV."""
    return _run_file_import(yamtrack.importer, file, user_id, mode, media_types=media_types)


@shared_task(name="Import from Calibre")
def import_calibre(file, user_id, mode, rating_status=None):
    """Celery task for importing a Calibre catalog CSV."""
    return _run_file_import(
        calibre.importer,
        file,
        user_id,
        mode,
        rating_status=rating_status,
    )


@shared_task(name="Import from CLZ")
def import_clz(
    file,
    user_id,
    mode,
    media_type=None,
    wishlist_status=None,
    wishlist_tag=None,
):
    """Celery task for importing a CLZ (Collectorz) CSV or XML export."""
    return _run_file_import(
        clz.importer,
        file,
        user_id,
        mode,
        media_type=media_type,
        wishlist_status=wishlist_status,
        wishlist_tag=wishlist_tag,
    )


@shared_task(name="Import from HowLongToBeat")
def import_hltb(file, user_id, mode):
    """Celery task for importing media data from HowLongToBeat."""
    return _run_file_import(hltb.importer, file, user_id, mode)


@shared_task(name="Import from Playnite")
def import_playnite(file, user_id, mode):
    """Import game data from a Playnite library CSV backup."""
    return _run_file_import(playnite.importer, file, user_id, mode)


@shared_task(name="Import from Grouvee")
def import_grouvee(file, user_id, mode):
    """Celery task for importing game data from a Grouvee export (JSON or zip)."""
    return _run_file_import(grouvee.importer, file, user_id, mode)


@shared_task(name="Import Trakt collection CSV")
def import_trakt_collection_csv(file, user_id, mode, media_types=None):
    """Celery task for importing collection ownership from a Trakt CSV export."""
    return _run_file_import(
        trakt_collection.importer,
        file,
        user_id,
        mode,
        media_types=media_types,
    )


@shared_task(name="Import Trakt data export")
def import_trakt_export(
    file, user_id, mode, keep_plays=False, preview=False, media_types=None,
):
    """Celery task for importing a Trakt data export archive.

    ``preview`` only reports what an import would change: it records no import
    run and writes nothing.
    """
    if preview:
        user = get_user_model().objects.get(id=user_id)
        if not user.is_active:
            return "Import skipped: the account is deactivated."
        with (
            media_type_scope.scope("trakt_export", media_types),
            open_import_file(file) as uploaded_file,
        ):
            return trakt_export_preview.preview(
                uploaded_file, user, mode, keep_plays=keep_plays,
            )
    return _run_file_import(
        trakt_export.importer,
        file,
        user_id,
        mode,
        keep_plays=keep_plays,
        media_types=media_types,
    )


@shared_task(name="Import from Netflix")
def import_netflix(file, user_id, mode, media_types=None):
    """Celery task for importing a Netflix viewing-history CSV."""
    return _run_file_import(
        netflix.importer, file, user_id, mode, media_types=media_types,
    )


@shared_task(name="Retry Netflix auto-matching")
def retry_netflix_pending(user_id, attempt=0):
    """Re-run every parked Netflix row through the current matcher.

    Rows that now resolve get their play recorded — stamped with the run
    that parked them, so "undo this import" stays correct — and removed;
    everything else stays for manual review.  ``attempt`` counts the runs
    queued because TMDB was down, so an outage is retried a few times only.
    """
    user = get_user_model().objects.get(id=user_id)
    rows = list(
        NetflixPendingRow.objects.filter(
            user=user,
            status=NetflixPendingRow.Status.PENDING.value,
        ).order_by("import_run_id", "id")
    )
    removed = 0
    outage = False
    resolver = netflix.NetflixResolver(user)
    resolver.export_language = netflix.detect_language(row.title for row in rows)
    try:
        for row in rows:
            resolver.import_run_id = row.import_run_id
            if resolver.resolve_pending_row(row):
                row.delete()
                removed += 1
            outage = outage or resolver.outage
        resolver.outage = False
        removed += len(netflix_settle.settle(user, resolver))
        outage = outage or resolver.outage
    except SoftTimeLimitExceeded:
        logger.warning(
            "Netflix retry for %s hit the time limit after removing %d "
            "row(s); the rest stays for review",
            user.username,
            removed,
        )
    if outage:
        netflix.queue_outage_retry(user, attempt + 1)
    logger.info(
        "Netflix retry for %s: removed %d of %d row(s)",
        user.username,
        removed,
        len(rows),
    )
    return f"Removed {removed} of {len(rows)} pending row(s)."


@shared_task(
    name="Import WeTrakr data export",
    soft_time_limit=WETRAKR_IMPORT_SOFT_TIME_LIMIT,
    time_limit=WETRAKR_IMPORT_TIME_LIMIT,
)
def import_wetrakr_export(file, user_id, mode, media_types=None):
    """Celery task for importing a WeTrakr data export archive."""
    return _run_file_import(
        wetrakr.importer, file, user_id, mode, media_types=media_types,
    )


@shared_task(
    name="Import Letterboxd data export",
    soft_time_limit=LETTERBOXD_IMPORT_SOFT_TIME_LIMIT,
    time_limit=LETTERBOXD_IMPORT_TIME_LIMIT,
)
def import_letterboxd(file, user_id, mode):
    """Celery task for importing a Letterboxd data export archive."""
    return _run_file_import(letterboxd.importer, file, user_id, mode)


@shared_task(
    name="Import from WeTrakr",
    soft_time_limit=WETRAKR_IMPORT_SOFT_TIME_LIMIT,
    time_limit=WETRAKR_IMPORT_TIME_LIMIT,
)
def import_wetrakr(user_id, mode="new"):
    """Celery task for importing everything from a connected WeTrakr account."""
    return import_media(wetrakr.account_importer, None, user_id, mode)


@shared_task(
    name="Import from WeTrakr (Recurring)",
    soft_time_limit=WETRAKR_IMPORT_SOFT_TIME_LIMIT,
    time_limit=WETRAKR_IMPORT_TIME_LIMIT,
)
def import_wetrakr_recurring(user_id, mode="new"):
    """Scheduled WeTrakr import: only what changed since the last one."""
    return import_media(
        wetrakr.account_importer,
        None,
        user_id,
        mode,
        incremental=True,
    )


TAUTULLI_RECURRING_TASK_NAME = "Import from Tautulli (Recurring)"


def ensure_tautulli_schedule(user):
    """Create the hourly catch-up for webhooks that never arrived."""
    from django_celery_beat.models import IntervalSchedule, PeriodicTask

    if PeriodicTask.objects.filter(
        task=TAUTULLI_RECURRING_TASK_NAME,
        **helpers.periodic_task_user_kwargs(user.id),
    ).exists():
        return
    interval, _ = IntervalSchedule.objects.get_or_create(
        every=1,
        period=IntervalSchedule.HOURS,
    )
    PeriodicTask.objects.create(
        # The Activity tab reads the username between "for " and " (every".
        name=f"Import from Tautulli for {user.username} (every hour)",
        task=TAUTULLI_RECURRING_TASK_NAME,
        interval=interval,
        kwargs=json.dumps({"user_id": user.id}),
        start_time=timezone.now(),
        enabled=True,
    )


def remove_tautulli_schedule(user):
    """Drop the user's hourly Tautulli catch-up."""
    from django_celery_beat.models import PeriodicTask

    PeriodicTask.objects.filter(
        task=TAUTULLI_RECURRING_TASK_NAME,
        **helpers.periodic_task_user_kwargs(user.id),
    ).delete()


def _run_tautulli_import(user_id, *, full=False):
    """Serialize syncs for one account: a webhook can land during a long import."""
    lock = f"tautulli-import:{user_id}"
    again = f"{lock}:again"
    if not cache.add(lock, 1, TAUTULLI_IMPORT_TIME_LIMIT):
        cache.set(again, 1, TAUTULLI_IMPORT_TIME_LIMIT)
        return "A Tautulli import is already running."
    try:
        return import_media(
            tautulli.importer,
            tautulli.FULL if full else None,
            user_id,
            "new",
        )
    finally:
        cache.delete(lock)
        if cache.get(again):
            cache.delete(again)
            import_tautulli_recurring.apply_async(
                kwargs={"user_id": user_id},
                countdown=60,
            )


@shared_task(
    name="Import from Tautulli",
    soft_time_limit=TAUTULLI_IMPORT_SOFT_TIME_LIMIT,
    time_limit=TAUTULLI_IMPORT_TIME_LIMIT,
)
def import_tautulli(user_id, full=False):
    """Import the connected user's Tautulli history now."""
    return _run_tautulli_import(user_id, full=full)


@shared_task(
    name=TAUTULLI_RECURRING_TASK_NAME,
    soft_time_limit=TAUTULLI_IMPORT_SOFT_TIME_LIMIT,
    time_limit=TAUTULLI_IMPORT_TIME_LIMIT,
)
def import_tautulli_recurring(user_id):
    """Catch up on new Tautulli history (hourly, and after a webhook)."""
    return _run_tautulli_import(user_id)


YOUTUBE_HISTORY_RECURRING_TASK_NAME = "Import from YouTube History (Recurring)"
# YouTube documents no safe rate. One page or two every 15 minutes is far less
# than a person scrolling their own history.
YOUTUBE_HISTORY_INTERVAL_MINUTES = 15
# A dead session does not revive, so it is checked rarely.
YOUTUBE_HISTORY_BROKEN_PROBE = timedelta(hours=6)


def ensure_youtube_history_schedule(user):
    """Create the user's recurring YouTube history sync."""
    from django_celery_beat.models import IntervalSchedule, PeriodicTask

    if PeriodicTask.objects.filter(
        task=YOUTUBE_HISTORY_RECURRING_TASK_NAME,
        **helpers.periodic_task_user_kwargs(user.id),
    ).exists():
        return
    interval, _ = IntervalSchedule.objects.get_or_create(
        every=YOUTUBE_HISTORY_INTERVAL_MINUTES,
        period=IntervalSchedule.MINUTES,
    )
    PeriodicTask.objects.create(
        # The Activity tab reads the username between "for " and " (every".
        name=(
            f"Import from YouTube History for {user.username} "
            f"(every {YOUTUBE_HISTORY_INTERVAL_MINUTES} minutes)"
        ),
        task=YOUTUBE_HISTORY_RECURRING_TASK_NAME,
        interval=interval,
        kwargs=json.dumps({"user_id": user.id}),
        start_time=timezone.now(),
        enabled=True,
    )


def remove_youtube_history_schedule(user):
    """Drop the user's recurring YouTube history sync."""
    from django_celery_beat.models import PeriodicTask

    PeriodicTask.objects.filter(
        task=YOUTUBE_HISTORY_RECURRING_TASK_NAME,
        **helpers.periodic_task_user_kwargs(user.id),
    ).delete()


def _run_youtube_history(user_id, *, full=False, scheduled=False, watch_later_only=False):
    """Run one sync per account at a time, honouring any back-off."""
    account = YouTubeAccount.objects.filter(user_id=user_id).first()
    if account is None:
        return "No YouTube account is connected."
    if scheduled and not full:
        if account.retry_after and timezone.now() < account.retry_after:
            return "Waiting before asking YouTube again."
        if not connection_health.due_for_probe(
            account,
            interval=YOUTUBE_HISTORY_BROKEN_PROBE,
        ):
            return "Waiting for the YouTube account to be reconnected."

    lock = youtube_history.session_lock_key(user_id)
    again = f"{lock}:full"
    if not cache.add(lock, 1, YOUTUBE_HISTORY_TIME_LIMIT):
        if full:
            cache.set(again, 1, YOUTUBE_HISTORY_TIME_LIMIT)
        return "A YouTube sync is already running."
    try:
        if watch_later_only:
            return tubehaus_watch_later.sync(user_id)
        result = import_media(
            youtube_history.importer,
            youtube_history.FULL if full else None,
            user_id,
            "new",
        )
    except helpers.MediaImportError as error:
        logger.warning("YouTube history sync failed for user %s: %s", user_id, error)
        return f"YouTube sync failed: {error}"
    else:
        if scheduled:
            tubehaus_watch_later.sync(user_id)
        return result
    finally:
        cache.delete(lock)
        if cache.get(again):
            cache.delete(again)
            import_youtube_history.apply_async(
                kwargs={"user_id": user_id, "full": True},
                countdown=60,
            )


@shared_task(
    name="Import from YouTube History",
    soft_time_limit=YOUTUBE_HISTORY_SOFT_TIME_LIMIT,
    time_limit=YOUTUBE_HISTORY_TIME_LIMIT,
)
def import_youtube_history(user_id, full=False):
    """Sync the connected account now, optionally with all older history."""
    return _run_youtube_history(user_id, full=full)


@shared_task(
    name=YOUTUBE_HISTORY_RECURRING_TASK_NAME,
    soft_time_limit=YOUTUBE_HISTORY_SOFT_TIME_LIMIT,
    time_limit=YOUTUBE_HISTORY_TIME_LIMIT,
)
def import_youtube_history_recurring(user_id):
    """Pick up what was watched since the last sync."""
    return _run_youtube_history(user_id, scheduled=True)


@shared_task(
    name="Sync YouTube Watch Later to TubeHaus",
    soft_time_limit=YOUTUBE_HISTORY_SOFT_TIME_LIMIT,
    time_limit=YOUTUBE_HISTORY_TIME_LIMIT,
)
def sync_tubehaus_watch_later(user_id):
    """Manually reconcile the connected user's Watch Later playlists."""
    return _run_youtube_history(user_id, watch_later_only=True)


@shared_task(name="Import from Steam")
def import_steam(username, user_id, mode):
    """Celery task for importing game data from Steam."""
    return import_media(steam.importer, username, user_id, mode)


@shared_task(name="Import from Xbox")
def import_xbox(user_id, mode="new"):
    """Celery task for importing game data from a connected Xbox account."""
    return import_media(xbox.importer, None, user_id, mode)


@shared_task(name="Import from Xbox (Recurring)")
def import_xbox_recurring(user_id, mode="new"):
    """Recurring import task for Xbox."""
    return import_media(xbox.importer, None, user_id, mode)


def _run_psn_import(user_id, mode, *, on_cache_error):
    """Serialize syncs for one PSN account.

    Two overlapping syncs would read the same remembered totals and log the
    same new play twice.
    """
    lock_key = f"psn_import_lock_{user_id}"
    task_id = current_task.request.id if current_task and current_task.request else "1"
    if not cache_safety.acquire_lock(
        lock_key,
        timeout=PSN_IMPORT_LOCK_SECONDS,
        on_error=on_cache_error,
        value=task_id,
    ):
        logger.info("psn_import status=already_running user_id=%s", user_id)
        return "Skipped: PlayStation sync already in progress"
    try:
        return import_media(psn.importer, None, user_id, mode)
    finally:
        cache_safety.release_lock(lock_key)


@shared_task(name="Import from PSN")
def import_psn(user_id, mode="new"):
    """Celery task for importing game data from a connected PSN account."""
    return _run_psn_import(
        user_id,
        mode,
        on_cache_error=cache_safety.ON_ERROR_PROCEED,
    )


@shared_task(name="Import from PSN (Recurring)")
def import_psn_recurring(user_id, mode="new"):
    """Recurring import task for PSN."""
    # Skip rather than risk two overlapping syncs logging the same play twice;
    # the next run picks up the same growth.
    return _run_psn_import(
        user_id,
        mode,
        on_cache_error=cache_safety.ON_ERROR_SKIP,
    )


@shared_task(name="Import from IMDB")
def import_imdb(file, user_id, mode, media_types=None):
    """Celery task for importing media data from IMDB."""
    return _run_file_import(imdb.importer, file, user_id, mode, media_types=media_types)


def _run_goodreads_import(file, user_id, mode):
    """Execute the Goodreads CSV import for any registered task alias."""
    return _run_file_import(goodreads.importer, file, user_id, mode)


@shared_task(name=GOODREADS_IMPORT_TASK_NAME)
def import_goodreads(file, user_id, mode):
    """Celery task for importing media data from Goodreads."""
    return _run_goodreads_import(file, user_id, mode)


@shared_task(name=LEGACY_GOODREADS_IMPORT_TASK_NAMES[0])
def import_goodreads_legacy(file, user_id, mode):
    """Compatibility alias for the legacy Goodreads task name."""
    return _run_goodreads_import(file, user_id, mode)


@shared_task(name=LEGACY_GOODREADS_IMPORT_TASK_NAMES[1])
def import_goodreads_dotted(file, user_id, mode):
    """Compatibility alias for dotted Goodreads task references."""
    return _run_goodreads_import(file, user_id, mode)


@shared_task(name="Import from Hardcover")
def import_hardcover(file, user_id, mode):
    """Celery task for importing media data from Hardcover."""
    return _run_file_import(hardcover.importer, file, user_id, mode)


@shared_task(name="Import from Hardcover Account")
def import_hardcover_account(user_id, mode="new", username=None):
    """Sync the user's Hardcover library through its official API."""
    del username
    return import_media(hardcover.sync_importer, None, user_id, mode)


@shared_task(
    name="Import from YouTube Takeout",
    soft_time_limit=YOUTUBE_TAKEOUT_IMPORT_SOFT_TIME_LIMIT,
    time_limit=YOUTUBE_TAKEOUT_IMPORT_TIME_LIMIT,
)
def import_youtube_takeout(file, user_id, mode):
    """Celery task for importing YouTube watch history from Google Takeout."""
    return _run_file_import(youtube_takeout.importer, file, user_id, mode)


@shared_task(
    name="Import from ListenBrainz",
    soft_time_limit=LISTENBRAINZ_IMPORT_SOFT_TIME_LIMIT,
    time_limit=LISTENBRAINZ_IMPORT_TIME_LIMIT,
)
def import_listenbrainz(file, user_id, mode):
    """Celery task for importing a ListenBrainz data export."""
    return _run_file_import(listenbrainz.importer, file, user_id, mode)


@shared_task(name="Import from StoryGraph")
def import_storygraph(file, user_id, mode):
    """Celery task for importing media data from StoryGraph."""
    return _run_file_import(storygraph.importer, file, user_id, mode)


@shared_task(name="Import from TV Time (shows)")
def import_tvtime_shows(file, user_id, mode):
    """Celery task for importing episode watch history from a TV Time CSV."""
    return _run_file_import(tvtime.importer_shows, file, user_id, mode)


@shared_task(name="Import from TV Time (movies)")
def import_tvtime_movies(file, user_id, mode):
    """Celery task for importing movie watch activity from a TV Time CSV."""
    return _run_file_import(tvtime.importer_movies, file, user_id, mode)


@shared_task(name="Import from Plex")
def import_plex(library, user_id, mode, username=None, media_types=None):
    """Celery task for importing media data from Plex."""
    return import_media(plex.importer, library, user_id, mode, media_types=media_types)


@shared_task(name=plex.MARK_WATCHED_TASK_NAME)
def sync_plex_mark_watched(user_id):
    """Recurring poll of new Plex history, to catch items marked watched by hand."""
    user = get_user_model().objects.get(id=user_id)
    account = getattr(user, "plex_account", None)
    if not account or not account.mark_watched_sync_enabled:
        logger.info("Plex watched-mark poll skipped for user %s: sync is off", user_id)
        return "Skipped: Plex watched-mark sync is off."
    library = user.plex_webhook_libraries or ["all"]
    logger.info("Plex watched-mark poll starting for user %s", user_id)
    try:
        return import_media(plex.mark_watched_importer, library, user_id, "new")
    except helpers.MediaImportError as exc:
        logger.warning("Plex watched-mark sync failed for user %s: %s", user_id, exc)
        return f"Plex watched-mark sync failed: {exc}"


@shared_task(name="Import from Jellyfin Playback Reporting")
def import_jellyfin_playback_reporting(
    file, user_id, mode="new", account_id=None, media_types=None,
):
    """Import a Jellyfin Playback Reporting TSV backup into one connection."""
    return _run_file_import(
        jellyfin_playback_reporting.importer,
        file,
        user_id,
        mode,
        account_id=account_id,
        media_types=media_types,
    )


@shared_task(name="Import from Radarr")
def import_radarr(user_id, mode="new", username=None, instance_id=None, attempt=0):
    """Celery task for importing movie collection data from Radarr."""
    return _run_arr_import(
        "Radarr",
        radarr.importer,
        user_id,
        mode,
        instance_id=instance_id,
        retry_task=import_radarr,
        attempt=attempt,
    )


@shared_task(name="Import from Radarr (Recurring)")
def import_radarr_recurring(instance_id):
    """Recurring import task for one Radarr instance."""
    from integrations.models import RadarrInstance

    user_id = RadarrInstance.objects.values_list("user_id", flat=True).get(
        pk=instance_id
    )
    return _run_arr_import(
        "Radarr",
        radarr.importer,
        user_id,
        "new",
        instance_id=instance_id,
        retry_task=import_radarr,
    )


@shared_task(name="Import from Mylar3")
def import_mylar(user_id, mode="new", username=None, instance_id=None, attempt=0):
    """Celery task for importing comic collection data from Mylar3."""
    return _run_arr_import(
        "Mylar3",
        mylar.importer,
        user_id,
        mode,
        instance_id=instance_id,
        retry_task=import_mylar,
        attempt=attempt,
    )


@shared_task(name="Import from Mylar3 (Recurring)")
def import_mylar_recurring(instance_id):
    """Recurring import task for one Mylar3 instance."""
    from integrations.models import MylarInstance

    user_id = MylarInstance.objects.values_list("user_id", flat=True).get(
        pk=instance_id
    )
    return _run_arr_import(
        "Mylar3",
        mylar.importer,
        user_id,
        "new",
        instance_id=instance_id,
        retry_task=import_mylar,
    )


@shared_task(name="Import from Kapowarr")
def import_kapowarr(user_id, mode="new", username=None, instance_id=None, attempt=0):
    """Celery task for importing comic collection data from Kapowarr."""
    return _run_arr_import(
        "Kapowarr",
        kapowarr.importer,
        user_id,
        mode,
        instance_id=instance_id,
        retry_task=import_kapowarr,
        attempt=attempt,
    )


@shared_task(name="Import from Kapowarr (Recurring)")
def import_kapowarr_recurring(instance_id):
    """Recurring import task for one Kapowarr instance."""
    from integrations.models import KapowarrInstance

    user_id = KapowarrInstance.objects.values_list("user_id", flat=True).get(
        pk=instance_id
    )
    return _run_arr_import(
        "Kapowarr",
        kapowarr.importer,
        user_id,
        "new",
        instance_id=instance_id,
        retry_task=import_kapowarr,
    )


@shared_task(name="Remove Collection Source States")
def remove_collection_source_states(user_id, source, instance_id):
    """Drop a disconnected arr instance's collection rows outside the request.

    A large library holds tens of thousands of rows, each reconciled on its
    own, which is far too slow for a web worker (#1911).
    """
    from integrations.source_sync import prune_collection_source_states

    user = get_user_model().objects.get(pk=user_id)
    removed = prune_collection_source_states(
        user=user,
        source=source,
        source_instance_id=instance_id,
        keep_item_ids=(),
    )
    logger.info(
        "Removed %s %s collection rows for instance %s", removed, source, instance_id
    )
    return removed


@shared_task(name="Import from Sonarr")
def import_sonarr(user_id, mode="new", username=None, instance_id=None, attempt=0):
    """Celery task for importing TV collection data from Sonarr."""
    return _run_arr_import(
        "Sonarr",
        sonarr.importer,
        user_id,
        mode,
        instance_id=instance_id,
        retry_task=import_sonarr,
        attempt=attempt,
    )


@shared_task(name="Import from Sonarr (Recurring)")
def import_sonarr_recurring(instance_id):
    """Recurring import task for one Sonarr instance."""
    from integrations.models import SonarrInstance

    user_id = SonarrInstance.objects.values_list("user_id", flat=True).get(
        pk=instance_id
    )
    return _run_arr_import(
        "Sonarr",
        sonarr.importer,
        user_id,
        "new",
        instance_id=instance_id,
        retry_task=import_sonarr,
    )


@shared_task(name="Sync Plex Watchlist")
def sync_plex_watchlist(user_id, mode="watchlist"):
    """Celery task for syncing Plex Discover watchlist items."""
    from integrations.models import PlexAccount

    user = get_user_model().objects.get(id=user_id)
    account = getattr(user, "plex_account", None)
    if not account:
        msg = "Connect Plex before syncing the watchlist."
        raise helpers.MediaImportError(msg)

    try:
        sync_counts, warnings = PlexWatchlistSyncService(user, account).sync()
    except helpers.MediaImportError as exc:
        PlexAccount.objects.filter(user=user).update(
            watchlist_last_error=str(exc),
            watchlist_last_error_at=timezone.now(),
        )
        raise
    except Exception as exc:  # pragma: no cover - defensive
        PlexAccount.objects.filter(user=user).update(
            watchlist_last_error=str(exc),
            watchlist_last_error_at=timezone.now(),
        )
        raise

    PlexAccount.objects.filter(user=user).update(
        watchlist_last_synced_at=timezone.now(),
        watchlist_last_error="",
        watchlist_last_error_at=None,
    )

    if sync_counts.get("created") or sync_counts.get("removed"):
        events.tasks.reload_calendar.delay()

    return format_watchlist_sync_message(sync_counts, warnings)


@shared_task(bind=True, name=JELLYFIN_PUSH_TASK_NAME)
def push_jellyfin_watched(self, user_id, account_id=None):
    """Celery task for pushing Floppy watched state to one Jellyfin connection."""
    # Events arriving from here on need a push of their own, so let the next
    # webhook queue one.
    cache_safety.release_lock(
        _jellyfin_health.instant_push_lock_key(user_id, account_id),
    )

    user = get_user_model().objects.get(id=user_id)
    if not user.is_active:
        # Deactivated after the task was queued: pushing watched state is new
        # provider work against the user's server, so it must not run.
        logger.info("jellyfin_push_skipped_inactive_user user_id=%s", user_id)
        return "Skipped: the account is deactivated."
    account, queued = _jellyfin_health.pick_account(
        push_jellyfin_watched,
        user,
        account_id,
    )
    if queued:
        return queued
    if not _jellyfin_health.has_credentials(account):
        msg = "Connect Jellyfin before syncing."
        raise helpers.MediaImportError(msg)

    try:
        if not _jellyfin_health.reprobe_if_broken(
            account,
            error_field="last_error_message",
        ):
            return "Skipped: Jellyfin rejected the API key. Reconnect Jellyfin."
        push_counts, warnings = JellyfinPushSyncService(user, account).sync()
    except (JellyfinClientError, helpers.MediaImportError) as exc:
        _jellyfin_health.handle_failure(
            self,
            account,
            exc,
            error_field="last_error_message",
        )
        raise

    account.last_sync_at = timezone.now()
    connection_health.record_success(account, extra_fields=["last_sync_at"])

    return format_jellyfin_push_message(push_counts, warnings)


@shared_task(name="Import from Audiobookshelf")
def import_audiobookshelf(user_id, mode="new"):
    """Celery task for importing audiobook progress from Audiobookshelf."""
    return import_media(audiobookshelf.importer, None, user_id, mode)


@shared_task(name="Import from Audiobookshelf (Recurring)")
def import_audiobookshelf_recurring(user_id):
    """Recurring import task for Audiobookshelf."""
    return import_media(audiobookshelf.importer, None, user_id, "new")


@shared_task(name="Import from Kavita")
def import_kavita(user_id, mode="new"):
    """Celery task for importing manga, comic and book progress from Kavita."""
    return import_media(kavita.importer, None, user_id, mode)


@shared_task(name="Import from Kavita (Recurring)")
def import_kavita_recurring(user_id):
    """Recurring import task for Kavita."""
    return import_media(kavita.importer, None, user_id, "new")


@shared_task(name="Import from BookOrbit")
def import_bookorbit(user_id, mode="new"):
    """Celery task for importing reading data from BookOrbit."""
    return import_media(bookorbit.importer, None, user_id, mode)


@shared_task(name="Import from BookOrbit (Recurring)")
def import_bookorbit_recurring(user_id):
    """Recurring import task for BookOrbit."""
    return import_media(bookorbit.importer, None, user_id, "new")


@shared_task(name="Import from RomM")
def import_romm(user_id, mode="new"):
    """Celery task for importing games and play sessions from RomM."""
    return import_media(romm.importer, None, user_id, mode)


@shared_task(name="Import from RomM (Recurring)")
def import_romm_recurring(user_id):
    """Recurring import task for RomM."""
    return import_media(romm.importer, None, user_id, "new")


@shared_task(name="Import from TubeHaus")
def import_tubehaus(user_id, mode="new"):
    """Celery task for importing watch history from TubeHaus."""
    return import_media(tubehaus.importer, None, user_id, mode)


@shared_task(name="Import from TubeHaus (Recurring)")
def import_tubehaus_recurring(user_id):
    """Pick up what was watched since the last TubeHaus sync."""
    account = TubeHausAccount.objects.filter(user_id=user_id).first()
    if account is None:
        return "No TubeHaus server is connected."
    if not connection_health.due_for_probe(account):
        return "Waiting for TubeHaus to be reconnected."
    # The first reading is a normal import. Later polls run every minute, so
    # they skip the import history to keep it readable.
    if not account.last_sync_at:
        return import_media(tubehaus.importer, None, user_id, "new")
    user = get_user_model().objects.get(id=user_id)
    if not user.is_active:
        return "Import skipped: the account is deactivated."
    try:
        counts, _warnings = tubehaus.poll(user)
    except MediaImportError as error:
        return f"TubeHaus sync failed: {error}"
    finally:
        if youtube_history_export.has_due(user_id):
            send_youtube_history.delay(user_id=user_id)
    return counts


@shared_task(
    name="Send YouTube watch history",
    soft_time_limit=YOUTUBE_HISTORY_SOFT_TIME_LIMIT,
    time_limit=YOUTUBE_HISTORY_TIME_LIMIT,
)
def send_youtube_history(user_id):
    """Write queued TubeHaus viewing to the user's YouTube watch history."""
    return youtube_history_export.send(user_id)


@shared_task(name="Import from Vestigo")
def import_vestigo(user_id, mode="new"):
    """Celery task for importing games from Vestigo."""
    return import_media(vestigo.importer, None, user_id, mode)


@shared_task(name="Import from Vestigo (Recurring)")
def import_vestigo_recurring(user_id):
    """Recurring import task for Vestigo."""
    return import_media(vestigo.importer, None, user_id, "new")


@shared_task(name="Import from Komga")
def import_komga(user_id, mode="new"):
    """Celery task for importing book and comic reading progress from Komga."""
    return import_media(komga.importer, None, user_id, mode)


@shared_task(name="Import from Komga (Recurring)")
def import_komga_recurring(user_id):
    """Recurring import task for Komga."""
    return import_media(komga.importer, None, user_id, "new")


@shared_task(name="Import from Storyteller")
def import_storyteller(user_id, mode="new"):
    """Celery task for importing book reading progress from Storyteller."""
    return import_media(storyteller.importer, None, user_id, mode)


@shared_task(name="Import from Storyteller (Recurring)")
def import_storyteller_recurring(user_id):
    """Recurring import task for Storyteller."""
    return import_media(storyteller.importer, None, user_id, "new")


@shared_task(name="Import from KOReader")
def import_koreader(user_id, mode="new", username=None):
    """Celery task for importing book reading progress from KOReader."""
    del username
    from integrations.imports import koreader

    return import_media(koreader.importer, None, user_id, mode)


def _run_stremio_import(user_id, mode, *, on_cache_error):
    """Serialize imports for one Stremio account."""
    lock_key = f"stremio_import_lock_{user_id}"
    task_id = current_task.request.id if current_task and current_task.request else "1"
    if not cache_safety.acquire_lock(
        lock_key,
        timeout=STREMIO_IMPORT_TIME_LIMIT,
        on_error=on_cache_error,
        value=task_id,
    ):
        logger.info("stremio_import status=already_running user_id=%s", user_id)
        return "Skipped: Stremio import already in progress"
    try:
        return import_media(stremio.importer, None, user_id, mode)
    finally:
        cache_safety.release_lock(lock_key)


@shared_task(
    name="Import from Stremio",
    soft_time_limit=STREMIO_IMPORT_SOFT_TIME_LIMIT,
    time_limit=STREMIO_IMPORT_TIME_LIMIT,
)
def import_stremio(user_id, mode="new"):
    """Celery task for importing library watch state from Stremio."""
    return _run_stremio_import(
        user_id,
        mode,
        on_cache_error=cache_safety.ON_ERROR_PROCEED,
    )


@shared_task(
    name="Import from Stremio (Recurring)",
    soft_time_limit=STREMIO_IMPORT_SOFT_TIME_LIMIT,
    time_limit=STREMIO_IMPORT_TIME_LIMIT,
)
def import_stremio_recurring(user_id):
    """Recurring import task for Stremio."""
    return _run_stremio_import(
        user_id,
        "new",
        on_cache_error=cache_safety.ON_ERROR_SKIP,
    )


# Well under the two-hour schedule, well over one run's length.
POCKETCASTS_RECURRING_COOLDOWN_SECONDS = 30 * 60


@shared_task(name="Import from Pocket Casts")
def import_pocketcasts(user_id, mode="new"):
    """Celery task for importing podcast history from Pocket Casts."""
    lock_key = f"pocketcasts_import_lock_{user_id}"
    # The user is waiting on this, so an unreachable cache must not be read as
    # "already running" - that would refuse a manual import with no explanation
    # for as long as Redis was unwell (#521).
    if not cache_safety.acquire_lock(
        lock_key,
        timeout=600,
        on_error=cache_safety.ON_ERROR_PROCEED,
        value="1",
    ):
        logger.info(
            "Pocket Casts import already running for user %s, skipping", user_id
        )
        return "Skipped: import already in progress"
    try:
        return import_media(pocketcasts.importer, None, user_id, mode)
    finally:
        cache_safety.release_lock(lock_key)


@shared_task(name="Check Pocket Casts listening")
def check_pocketcasts_listening(user_id=None):
    """Pick up recent listening between full imports (every 15 minutes).

    Called with no user by the schedule, which queues one run per account that
    has recurring imports switched on.
    """
    from django_celery_beat.models import PeriodicTask

    if user_id is None:
        accounts = PocketCastsAccount.objects.filter(connection_broken=False)
        for account_user_id in accounts.values_list("user_id", flat=True):
            if PeriodicTask.objects.filter(
                task="Import from Pocket Casts (Recurring)",
                enabled=True,
                **helpers.periodic_task_user_kwargs(account_user_id),
            ).exists():
                check_pocketcasts_listening.delay(account_user_id)
        return None

    # Shared with the full import: two writers of the same trackers must not
    # overlap, and the full import records the same sittings.
    lock_key = f"pocketcasts_import_lock_{user_id}"
    if not cache_safety.acquire_lock(
        lock_key,
        timeout=600,
        on_error=cache_safety.ON_ERROR_SKIP,
        value="1",
    ):
        return "Skipped: import already in progress"
    try:
        user = get_user_model().objects.get(pk=user_id)
        with (
            disable_fetch_releases(),
            helpers.record_bulk_rows() as bulk_rows,
            importing_watch_state(),
        ):
            heard = pocketcasts.PocketCastsImporter(
                user, "new", preload=False
            ).check_listening()
        # Newly heard episodes are written in bulk, which sends no save signal.
        if bulk_rows:
            helpers.publish_bulk_rows(user_id, bulk_rows)
            cache_utils.clear_library_view_caches(user_id)
    except MediaImportError as error:
        # The full import reports and handles a broken connection.
        logger.warning(
            "Pocket Casts listening check for user %s failed: %s",
            user_id,
            exception_summary(error),
        )
        return "Failed"
    finally:
        cache_safety.release_lock(lock_key)
    return f"Updated {heard} episodes"


@shared_task(name="Import from Pocket Casts (Recurring)")
def import_pocketcasts_history(user_id):
    """Recurring import task for Pocket Casts (called every 2 hours via Celery beat)."""
    lock_key = f"pocketcasts_import_lock_{user_id}"
    # The lock only stops overlap. Copies of this task also queue up behind one
    # another (broker redelivery after an unclean shutdown, plus beat catching
    # up on a lost last_run_at), and each then runs a full ~8 minute poll in
    # turn. A poll that started recently already saw everything a repeat would.
    if not cache_safety.acquire_lock(
        f"pocketcasts_recurring_cooldown_{user_id}",
        timeout=POCKETCASTS_RECURRING_COOLDOWN_SECONDS,
        on_error=cache_safety.ON_ERROR_SKIP,
        value="1",
    ):
        logger.info(
            "Pocket Casts recurring import ran recently for user %s, skipping",
            user_id,
        )
        return "Skipped: recent import"
    # Recurring, so skipping a run when the cache is unavailable is cheap - the
    # next one is two hours away and the manual path above stays open.
    if not cache_safety.acquire_lock(
        lock_key,
        timeout=600,
        on_error=cache_safety.ON_ERROR_SKIP,
        value="1",
    ):
        logger.info(
            "Pocket Casts import already running for user %s, skipping", user_id
        )
        return "Skipped: import already in progress"
    try:
        return import_media(pocketcasts.importer, None, user_id, "new")
    finally:
        cache_safety.release_lock(lock_key)


@shared_task(name="Import from GPodder")
def import_gpodder(user_id, mode="new"):
    """Celery task for importing podcast history from GPodder-compatible servers."""
    lock_key = f"gpodder_import_lock_{user_id}"
    # Fails open for the same reason as the Pocket Casts manual import above: a
    # user waiting on this must not be told "already in progress" because the
    # cache was briefly unreachable (#521).
    if not cache_safety.acquire_lock(
        lock_key,
        timeout=600,
        on_error=cache_safety.ON_ERROR_PROCEED,
        value="1",
    ):
        logger.info("GPodder import already running for user %s, skipping", user_id)
        return "Skipped: import already in progress"
    try:
        return import_media(gpodder.importer, None, user_id, mode)
    finally:
        cache_safety.release_lock(lock_key)


@shared_task(name="Import from GPodder (Recurring)")
def import_gpodder_recurring(user_id):
    """Recurring import task for GPodder-compatible servers."""
    lock_key = f"gpodder_import_lock_{user_id}"
    # Recurring, so skipping a run costs little; the manual path above stays open.
    if not cache_safety.acquire_lock(
        lock_key,
        timeout=600,
        on_error=cache_safety.ON_ERROR_SKIP,
        value="1",
    ):
        logger.info("GPodder import already running for user %s, skipping", user_id)
        return "Skipped: import already in progress"
    try:
        return import_media(gpodder.importer, None, user_id, "new")
    finally:
        cache_safety.release_lock(lock_key)
