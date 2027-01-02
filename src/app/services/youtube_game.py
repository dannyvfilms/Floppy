"""Read the game YouTube tags on a video from its public watch page.

The Data API has no field for this. The watch page embeds it in `ytInitialData`
(undocumented, so it can change). Only a game YouTube itself attached is returned;
a title is never guessed from the video's words.
"""

import json
import logging
import re
from collections import defaultdict
from contextlib import suppress
from datetime import timedelta
from http import HTTPStatus

import requests
from django.core.cache import cache
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from app.cache_safety import ON_ERROR_PROCEED, acquire_lock, cache_add, release_lock
from app.models import Item, MediaTypes, Sources, VideoGameLink, VideoGameTag, VideoPlay
from app.services import video_format as video_format_service
from app.services import youtube_metadata
from app.services.youtube_duration import MAX_SESSION_GAP

logger = logging.getLogger(__name__)

VIDEO_ID = re.compile(r"^[\w-]{11}$")
MAX_BYTES = 6_000_000
MAX_DEPTH = 40
MAX_SIGNALS = 10
TIMEOUT = (5, 15)
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
REEL_URL = "https://www.youtube.com/youtubei/v1/reel/reel_item_watch?prettyPrint=false"
REEL_CLIENT_VERSION = "2.20261217.11.00"
# Longest a Short can be (3 minutes), plus slack for the stored runtime.
SHORTS_MAX_SECONDS = 190
MARKER = "var ytInitialData = "
PLAYER_MARKER = "var ytInitialPlayerResponse = "
MAX_RUNTIME_SECONDS = 2**31 - 1
# Checked again later: a creator can tag a stream after it ends. Only while
# someone has watched the video recently; rechecking every video ever watched,
# every week, forever, was a full batch of page fetches on every run.
NOT_FOUND_RECHECK = timedelta(days=7)
RECHECK_WATCHED_WITHIN = timedelta(days=30)
UNAVAILABLE_BACKOFF = timedelta(hours=6)
MAX_FAILURES = 5
RATE_LIMIT_KEY = "youtube-game:provider-cooldown"
RATE_LIMIT_BACKOFF_SECONDS = 1800
RATE_LIMITED = "rate_limited"
RUNTIME_FAILURE_LIMIT = 5
RUNTIME_BACKFILL_BATCH = 40


BAD_ID = "invalid video id"
TOO_LARGE = "page too large"
NO_DATA = "no ytInitialData"
UNPARSEABLE = "unparseable ytInitialData"
WRONG_VIDEO = "page is for another video"
SIGN_IN = "sign-in or bot check"


class WatchPageUnavailableError(Exception):
    """The page could not be fetched or no longer has the expected shape."""


class WatchPageRateLimitedError(WatchPageUnavailableError):
    """YouTube asked this worker to pause rather than retry another video."""


# Panels that describe other videos: the related-videos column, and the
# lockups inside recommendations. A game shown there belongs to that other
# video, so it must not become this video's game (#2203).
OTHER_VIDEO_KEYS = frozenset({"secondaryResults", "relatedItems", "compactVideoRenderer"})


def _walk(node, depth=0):
    if depth > MAX_DEPTH:
        return
    if isinstance(node, dict):
        yield node
        for key, child in node.items():
            if key in OTHER_VIDEO_KEYS:
                continue
            yield from _walk(child, depth + 1)
    elif isinstance(node, list):
        for child in node:
            yield from _walk(child, depth + 1)


def extract_games(initial_data):
    """Return the games YouTube attached, from either watch page layout.

    The current layout is a "Game" row under "Video details", with the release
    year on a card above it. The row has no icon, so its English label is what
    names it; the page is asked for in English. The older layout is a section
    recognised by its Gaming icon.
    """
    nodes = list(_walk(initial_data))
    years = dict(filter(None, (_hero_card_year(node) for node in nodes)))
    games = []
    for node in nodes:
        for signal in (*_game_row(node, years), *_game_section(node)):
            if signal["title"] and signal not in games:
                games.append(signal)
    return games


def _hero_card_year(node):
    """Return ``(title, year)`` from the card that pictures a video's subject."""
    body = node.get("heroCardBodyViewModel")
    if not isinstance(body, dict):
        return None
    texts = [
        ((part.get("text") or {}).get("content") or "").strip()
        for child in _walk(body)
        for row in child.get("metadataRows") or []
        for part in row.get("metadataParts") or []
    ]
    match texts:
        case [title, year, *_] if year.isdigit():
            return title, year
    return None


def _game_row(node, years):
    row = node.get("listItemViewModel")
    if not isinstance(row, dict):
        return []
    if (row.get("title") or {}).get("content") != "Game":
        return []
    label = row.get("trailingLabel") or {}
    title = (label.get("content") or "").strip()
    for run in label.get("commandRuns") or []:
        command = (run.get("onTap") or {}).get("innertubeCommand") or {}
        game_id = (command.get("browseEndpoint") or {}).get("browseId") or ""
        if game_id.startswith("UC"):
            return [{"title": title, "game_id": game_id, "year": years.get(title, "")}]
    return []


def _game_section(node):
    section = node.get("videoAttributesSectionViewModel")
    if not isinstance(section, dict):
        return []
    button = (section.get("footerButton") or {}).get("buttonViewModel") or {}
    if button.get("iconName") != "GAMING_LOGO":
        return []
    signals = []
    for entry in section.get("videoAttributeViewModels") or []:
        attribute = (entry or {}).get("videoAttributeViewModel") or {}
        endpoint = (attribute.get("onTap") or {}).get("innertubeCommand") or {}
        signals.append({
            "title": (attribute.get("title") or "").strip(),
            "game_id": (endpoint.get("browseEndpoint") or {}).get("browseId") or "",
            "year": str(attribute.get("subtitle") or ""),
        })
    return signals


def extract_reel_games(reel_data):
    """Return the game a Shorts player chip names, from a reel response.

    A Short's watch page leaves the Games section out; the Shorts player has the
    chip (Gaming icon) and the same title and year in its description panel. That
    chip opens the creator's channel, so there is no YouTube game id here.
    """
    nodes = list(_walk(reel_data))
    titles = []
    for node in nodes:
        chip = node.get("shortsSuggestedActionViewModel")
        if isinstance(chip, dict) and (chip.get("icon") or {}).get("iconType") == "GAMING":
            title = ((chip.get("text") or {}).get("content") or "").strip()
            if title:
                titles.append(title)
    years = {}
    for node in nodes:
        attribute = node.get("videoAttributeViewModel")
        if isinstance(attribute, dict):
            years.setdefault(
                (attribute.get("title") or "").strip(), str(attribute.get("subtitle") or "")
            )
    return [{"title": t, "game_id": "", "year": years.get(t, "")} for t in titles[:1]]


def fetch_reel_games(video_id):
    """Ask the Shorts player for a video's game. Empty on any other failure.

    Best effort: the watch page already answered, so a failure here must not mark
    the video unavailable. A rate limit is raised so the caller sets the shared
    cooldown.
    """
    if not VIDEO_ID.match(video_id):
        return []
    body = {
        "context": {
            "client": {
                "clientName": "WEB",
                "clientVersion": REEL_CLIENT_VERSION,
                "hl": "en",
                "gl": "US",
            }
        },
        "playerRequest": {"videoId": video_id},
        "disablePlayerResponse": True,
    }
    try:
        with requests.post(
            REEL_URL,
            json=body,
            headers={**HEADERS, "Origin": "https://www.youtube.com"},
            timeout=TIMEOUT,
            stream=True,
        ) as response:
            if response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
                cooldown = RATE_LIMIT_BACKOFF_SECONDS
                with suppress(ValueError):
                    cooldown = max(cooldown, int(response.headers.get("Retry-After", "")))
                raise WatchPageRateLimitedError(cooldown)
            response.raise_for_status()
            raw = response.raw.read(MAX_BYTES + 1, decode_content=True)
        if len(raw) > MAX_BYTES:
            return []
        return extract_reel_games(json.loads(raw))
    except (requests.RequestException, ValueError):
        return []


def fetch_watch_page(video_id):
    """Return embedded watch-page data and the video's published runtime."""
    if not VIDEO_ID.match(video_id):
        raise WatchPageUnavailableError(BAD_ID)
    try:
        with requests.get(
            "https://www.youtube.com/watch",
            params={"v": video_id, "hl": "en"},
            headers=HEADERS,
            timeout=TIMEOUT,
            stream=True,
        ) as response:
            if response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
                retry_after = response.headers.get("Retry-After", "")
                cooldown = RATE_LIMIT_BACKOFF_SECONDS
                with suppress(ValueError):
                    cooldown = max(cooldown, int(retry_after))
                raise WatchPageRateLimitedError(cooldown)
            response.raise_for_status()
            body = response.raw.read(MAX_BYTES + 1, decode_content=True)
    except requests.RequestException as exc:
        raise WatchPageUnavailableError(type(exc).__name__) from exc
    if len(body) > MAX_BYTES:
        raise WatchPageUnavailableError(TOO_LARGE)
    html = body.decode("utf-8", errors="replace")
    start = html.find(MARKER)
    if start < 0:
        # A consent or bot-check page has no data; do not call that "no game".
        raise WatchPageUnavailableError(NO_DATA)
    try:
        data, _end = json.JSONDecoder().raw_decode(html[start + len(MARKER) :])
    except ValueError as exc:
        raise WatchPageUnavailableError(UNPARSEABLE) from exc
    if _names_another_video(html, data, video_id):
        # Nothing on it, game panel included, is evidence about this video.
        raise WatchPageUnavailableError(WRONG_VIDEO)
    if _asks_to_sign_in(html) and not extract_games(data):
        # "Confirm you're not a bot" has real page data but says nothing about
        # the video, so it is not a "no game" answer.
        raise WatchPageUnavailableError(SIGN_IN)
    player = _player_response(html, video_id)
    return (
        data,
        _runtime_seconds(html, video_id, player=player),
        _content_format(player),
        youtube_metadata.extract_metadata(player),
    )


def _raw_player_response(html):
    start = html.find(PLAYER_MARKER)
    if start < 0:
        return {}
    try:
        player, _end = json.JSONDecoder().raw_decode(html[start + len(PLAYER_MARKER) :])
    except ValueError:
        return {}
    return player if isinstance(player, dict) else {}


def _player_video_id(player):
    details = player.get("videoDetails")
    return details.get("videoId") if isinstance(details, dict) else None


def _names_another_video(html, data, video_id):
    """Whether the page says it is about a different video. Silence is not a no."""
    current = data.get("currentVideoEndpoint") if isinstance(data, dict) else None
    watch = current.get("watchEndpoint") if isinstance(current, dict) else None
    named = (
        _player_video_id(_raw_player_response(html)),
        watch.get("videoId") if isinstance(watch, dict) else None,
    )
    return any(found and found != video_id for found in named)


def _asks_to_sign_in(html):
    player = _raw_player_response(html)
    playability = player.get("playabilityStatus")
    return (
        isinstance(playability, dict)
        and playability.get("status") == "LOGIN_REQUIRED"
        and not player.get("videoDetails")
    )


def _player_response(html, video_id):
    player = _raw_player_response(html)
    return player if _player_video_id(player) == video_id else {}


def _content_format(player):
    details = player.get("videoDetails") or {}
    microformat = (player.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    broadcast = microformat.get("liveBroadcastDetails") or {}
    if broadcast.get("endTimestamp"):
        return "archive"
    if details.get("isLive") is True or broadcast.get("isLiveNow") is True:
        return "live"
    if details.get("isLiveContent") is False and details.get("isShortsEligible") is False:
        return "regular"
    return ""


def _runtime_seconds(html, video_id, *, player=None):
    """Return the length, 0 when the video has none, None when the page cannot say.

    YouTube sometimes answers with a page that leaves out the video's details.
    That says nothing about its length, so it must not be stored as "no length".
    """
    if player is None:
        player = _player_response(html, video_id)
    if not player:
        return None
    details = player.get("videoDetails") or {}
    if _content_format(player) == "live":
        return 0
    try:
        runtime = int(details.get("lengthSeconds") or 0)
    except (AttributeError, TypeError, ValueError):
        return 0
    return runtime if 0 < runtime <= MAX_RUNTIME_SECONDS else 0


def refresh_game_tag(item_id):
    """Look up one YouTube video item and record the result. Returns the status."""
    item = Item.objects.get(pk=item_id)
    if item.source != Sources.YOUTUBE.value or item.media_type != MediaTypes.VIDEO.value:
        return None
    existing = VideoGameTag.objects.filter(item=item).first()
    failures = existing.failures if existing else 0
    already_found = existing and existing.status == VideoGameTag.Status.FOUND
    try:
        data, runtime, *formats = fetch_watch_page(item.media_id)
        games = extract_games(data)
    except WatchPageRateLimitedError as exc:
        cooldown = exc.args[0]
        if cache_add(RATE_LIMIT_KEY, timeout=cooldown) is not False:
            logger.warning("youtube_game: provider rate limited cooldown_seconds=%s", cooldown)
        return RATE_LIMITED
    except WatchPageUnavailableError as exc:
        logger.info("youtube_game: unavailable item=%s reason=%s", item.pk, exc)
        status = VideoGameTag.Status.FOUND if already_found else VideoGameTag.Status.UNAVAILABLE
        VideoGameTag.objects.update_or_create(
            item=item,
            defaults={
                "status": status,
                "checked_at": timezone.now(),
                "failures": min(failures + 1, MAX_FAILURES),
            },
        )
        return status
    reel_cooldown = None
    if not games and runtime is not None and 0 < runtime <= SHORTS_MAX_SECONDS:
        try:
            games = fetch_reel_games(item.media_id)
        except WatchPageRateLimitedError as exc:
            # Keep what the watch page gave; stop the batch like a watch-page 429.
            reel_cooldown = exc.args[0]
            if cache_add(RATE_LIMIT_KEY, timeout=reel_cooldown) is not False:
                logger.warning(
                    "youtube_game: shorts player rate limited cooldown_seconds=%s",
                    reel_cooldown,
                )
    # The first game is the one the watch page leads with.
    game = games[0] if games else None
    if already_found and not game:
        # Looking for the runtime can return a page variant without the game panel.
        game = {"title": existing.game_title, "game_id": existing.game_id, "year": existing.release_year}
    stored = existing.runtime_seconds if existing else None
    metadata = formats[1] if len(formats) > 1 else {}
    # No answer and nothing stored: leave the length unknown so the backfill
    # asks again after a short wait, a bounded number of times.
    unanswered = runtime is None and not stored
    VideoGameTag.objects.update_or_create(
        item=item,
        defaults={
            "status": VideoGameTag.Status.FOUND if game else VideoGameTag.Status.NOT_FOUND,
            # Every game the primary video's panel listed is kept, not only the
            # first, so inference can see a conflict instead of a silent pick.
            "game_signals": (
                games[:MAX_SIGNALS]
                if games
                else (existing.game_signals if already_found and existing else [])
            ),
            "game_title": game["title"][:255] if game else "",
            "game_id": game["game_id"][:64] if game else "",
            "release_year": game["year"][:8] if game else "",
            "content_format": (formats[0] if formats else "") or (
                existing.content_format if existing else ""
            ) or ("" if unanswered else "unknown"),
            "runtime_seconds": None if unanswered else runtime or stored or 0,
            "checked_at": timezone.now(),
            "failures": min(failures + 1, MAX_FAILURES) if unanswered else 0,
            **youtube_metadata.tag_defaults(metadata),
            **({"metadata_checked_at": timezone.now()} if formats and formats[0] else {}),
        },
    )
    if youtube_metadata.apply_to_item(
        item,
        metadata,
        previous_label=youtube_metadata.CATEGORY_LABELS.get(
            existing.category_id if existing else "", ""
        ),
    ):
        _mark_watched_days(item, "youtube_metadata")
    # The player response belongs to this video (fetch_watch_page checks its
    # id); record its class on the shared item. An empty answer records
    # nothing, so an incomplete page never erases a known format.
    if formats and formats[0]:
        video_format_service.record(
            item, formats[0], video_format_service.SOURCE_PLAYER_RESPONSE,
        )
    if existing is None or (runtime and runtime != stored):
        # Settle recent estimates that were made before the length or format
        # was known. The duration sweep picks these up on its next run.
        _reopen_recent_estimates(item)
    if runtime and runtime != stored:
        from app import history_cache, statistics_sync

        days_by_user = defaultdict(set)
        for user_id, watched_at in VideoPlay.objects.filter(
            video__item=item, video__length_seconds=0,
        ).values_list("video__user_id", "end_date").iterator(chunk_size=1000):
            days_by_user[user_id].add(history_cache.history_day_key(watched_at))
        for user_id, days in days_by_user.items():
            statistics_sync.mark_days(user_id, days, reason="youtube_runtime")
    _infer_series_games(item)
    if reel_cooldown is not None:
        return RATE_LIMITED
    return VideoGameTag.Status.FOUND if game else VideoGameTag.Status.NOT_FOUND


def _reopen_recent_estimates(item):
    """Clear this video's recent estimates and refresh the totals that used them.

    The next sweep compares against the cleared value, so it cannot tell that a
    total built from the old estimate is stale. Announce the change here.
    """
    from app import history_cache
    from app.services.youtube_duration import announce_duration_change

    plays = list(VideoPlay.objects.filter(
        video__item=item, observed_seconds__isnull=True,
        created_at__gte=timezone.now() - timedelta(days=1),
    ).exclude(duration_evidence=[]).values_list("pk", "video__user_id", "end_date"))
    if not plays:
        return
    VideoPlay.objects.filter(pk__in=[pk for pk, _, _ in plays]).update(
        estimated_seconds=None, duration_evidence=[],
    )
    days_by_user = defaultdict(set)
    for _, user_id, watched_at in plays:
        days_by_user[user_id].add(history_cache.history_day_key(watched_at))
    for user_id, days in days_by_user.items():
        announce_duration_change(
            user_id, sorted(days - {None}), reason="youtube_duration_reopened",
        )


def _infer_series_games(item):
    """Let this lookup's result inform untagged episodes of the same series.

    Local reads only. A fault here must not undo the lookup that just
    succeeded, so it is logged and left for the next lookup.
    """
    from app.services import youtube_game_inference

    try:
        if youtube_game_inference.infer_for_item(item):
            _mark_watched_days(item, "youtube_game_inference")
    except Exception:
        logger.exception("youtube_game: inference failed item=%s", item.pk)


def _mark_watched_days(item, reason):
    """Ask Statistics to rebuild every day this video was watched."""
    from app import history_cache, statistics_sync

    days_by_user = defaultdict(set)
    for user_id, watched_at in VideoPlay.objects.filter(video__item=item).values_list(
        "video__user_id", "end_date"
    ).iterator(chunk_size=1000):
        days_by_user[user_id].add(history_cache.history_day_key(watched_at))
    for user_id, days in days_by_user.items():
        statistics_sync.mark_days(user_id, days, reason=reason)


def lookup_due(item):
    """Whether this item should be looked up now. Cheap: one indexed read."""
    if item.source != Sources.YOUTUBE.value:
        return False
    tag = VideoGameTag.objects.filter(item=item).first()
    if tag is None:
        return True
    age = timezone.now() - tag.checked_at
    if tag.content_format == "live" and age >= NOT_FOUND_RECHECK:
        return _watched_recently(item.pk)
    if tag.status == VideoGameTag.Status.FOUND:
        return tag.runtime_seconds is None and tag.failures < MAX_FAILURES and age >= UNAVAILABLE_BACKOFF
    if tag.status == VideoGameTag.Status.NOT_FOUND:
        return age >= NOT_FOUND_RECHECK and _watched_recently(item.pk)
    return tag.failures < MAX_FAILURES and age >= UNAVAILABLE_BACKOFF


def refresh_due_item(item_id):
    """Share one lookup across the scheduled, live and game-page queues."""
    if cache.get(RATE_LIMIT_KEY):
        return RATE_LIMITED
    key = f"youtube-game:lookup:{item_id}"
    if not acquire_lock(key, timeout=60, on_error=ON_ERROR_PROCEED):
        return None
    try:
        if VideoGameTag.objects.filter(
            item_id=item_id, checked_at__gt=timezone.now() - UNAVAILABLE_BACKOFF,
        ).exists():
            return None
        return refresh_game_tag(item_id)
    finally:
        release_lock(key)


def _recent_play(item_ref):
    return VideoPlay.objects.filter(
        video__item_id=item_ref,
        end_date__gte=timezone.now() - RECHECK_WATCHED_WITHIN,
    )


def _watched_recently(item_id):
    return _recent_play(item_id).exists()


def backfill_runtime_items(limit=RUNTIME_BACKFILL_BATCH):
    """Fill missing runtimes for watched videos, retrying old failed lookups."""
    if cache.get(RATE_LIMIT_KEY):
        return 0
    now = timezone.now()
    due = (
        Q(video__item__video_game_tag__isnull=True)
        | Q(video__item__video_game_tag__runtime_seconds__isnull=True,
            video__item__video_game_tag__checked_at__lte=now - UNAVAILABLE_BACKOFF,
            video__item__video_game_tag__failures__lt=MAX_FAILURES)
        | Q(video__item__video_game_tag__runtime_seconds__isnull=True,
            video__item__video_game_tag__checked_at__lte=now - NOT_FOUND_RECHECK)
        | Q(video__item__video_game_tag__runtime_seconds=0,
            video__item__video_game_tag__checked_at__lte=now - NOT_FOUND_RECHECK)
    )
    plays = VideoPlay.objects.filter(
        due, video__length_seconds=0, video__item__source=Sources.YOUTUBE.value,
        video__item__media_type=MediaTypes.VIDEO.value,
    ).order_by("-end_date", "-pk").values_list("video__item_id", flat=True)
    ids, seen = [], set()
    # One shared video may have many plays and viewers. Its newest play decides
    # its place, but only one lookup is needed for the shared runtime.
    for item_id in plays.iterator(chunk_size=100):
        if item_id not in seen:
            seen.add(item_id)
            ids.append(item_id)
        if len(ids) >= limit:
            break
    completed = 0
    failures = 0
    for item_id in ids:
        result = refresh_due_item(item_id)
        if result == RATE_LIMITED:
            break
        failures = failures + 1 if result == VideoGameTag.Status.UNAVAILABLE else 0
        completed += 1
        if failures >= RUNTIME_FAILURE_LIMIT:
            cache_add(RATE_LIMIT_KEY, timeout=RATE_LIMIT_BACKOFF_SECONDS)
            logger.warning("youtube_runtime_backfill paused after consecutive failures")
            break
    return completed


def backfill_due_items(limit=20):
    """Look up a bounded batch of videos that have no tag yet or are due a recheck.

    Run on a schedule so videos reported before this existed fill in gradually
    without a burst of requests to YouTube.
    @returns How many items were looked up.
    """
    now = timezone.now()
    base = Item.objects.filter(
        source=Sources.YOUTUBE.value, media_type=MediaTypes.VIDEO.value
    )
    # Prioritize historical games and manual links that can use runtimes today.
    linked = VideoGameLink.objects.filter(
        video__item_id=OuterRef("pk"),
        game_item__isnull=False,
    )
    runtime_due = Q(
        video_game_tag__runtime_seconds__isnull=True,
        video_game_tag__checked_at__lte=now - UNAVAILABLE_BACKOFF,
        video_game_tag__failures__lt=MAX_FAILURES,
    ) & (Q(video_game_tag__status=VideoGameTag.Status.FOUND) | Q(Exists(linked)))
    ids = list(base.filter(runtime_due).order_by("pk").values_list("pk", flat=True)[:limit])
    if len(ids) < limit:
        # Old runtime enrichment predates classification. Spend a share of
        # this batch on the longest of those still unclassified on the item.
        # Only past a session's length can live or archive change an
        # estimate, so shorter videos are not fetched for format alone.
        format_limit = min(limit - len(ids), max(1, limit // 4))
        ids += list(base.filter(
            video_format="",
            video_game_tag__runtime_seconds__gt=MAX_SESSION_GAP,
            video_game_tag__failures__lt=MAX_FAILURES,
            video_game_tag__checked_at__lte=now - UNAVAILABLE_BACKOFF,
        ).order_by("-video_game_tag__runtime_seconds", "pk").values_list("pk", flat=True)[:format_limit])
    if len(ids) < limit:
        ids += list(
            base.filter(video_game_tag__isnull=True).values_list("pk", flat=True)[: limit - len(ids)]
        )
    if len(ids) < limit:
        due = Q(
            Exists(_recent_play(OuterRef("pk"))),
            video_game_tag__checked_at__lte=now - NOT_FOUND_RECHECK,
        ) & (
            Q(video_game_tag__status=VideoGameTag.Status.NOT_FOUND)
            | Q(video_game_tag__content_format="live")
        ) | Q(
            video_game_tag__status=VideoGameTag.Status.UNAVAILABLE,
            video_game_tag__failures__lt=MAX_FAILURES,
            video_game_tag__checked_at__lte=now - UNAVAILABLE_BACKOFF,
        )
        ids += list(
            base.filter(due).exclude(pk__in=ids).values_list("pk", flat=True)[: limit - len(ids)]
        )
    if len(ids) < limit:
        # Videos looked up before category and keywords were read, or queued
        # for one more look: longest unchecked first, without a burst. A page
        # that leaves the marker empty goes to the back, so it blocks nothing.
        ids += list(
            base.filter(
                video_game_tag__metadata_checked_at__isnull=True,
                video_game_tag__failures__lt=MAX_FAILURES,
                video_game_tag__checked_at__lte=now - UNAVAILABLE_BACKOFF,
            )
            .exclude(pk__in=ids)
            .order_by("video_game_tag__checked_at", "-pk")
            .values_list("pk", flat=True)[: limit - len(ids)]
        )
    for index, pk in enumerate(ids):
        if refresh_due_item(pk) == RATE_LIMITED:
            return index
    return len(ids)
