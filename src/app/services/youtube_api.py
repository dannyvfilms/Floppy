"""Optional official YouTube Data API lookups: video topics and languages.

Floppy works without a key. With one a viewer sets in Settings > Metadata,
this asks ``videos.list`` about the videos they watch, 50 per request (1 quota
unit of the 10,000 a project gets each day), and stores each video's own
``topicDetails.topicCategories`` and default languages.

YouTube's developer policies limit how long such data may be stored, so a row
is refreshed once it is 20 days old and deleted at 30 (``PURGE_AFTER``). Reads
for Statistics ignore anything older than that even if the purge has not run.
The key is never logged: ``requests`` errors carry the request URL, so only
the error's class name is recorded.
"""

import logging
from datetime import timedelta
from http import HTTPStatus
from urllib.parse import unquote, urlparse

import requests
from django.utils import timezone

from app.models import Sources, Video, YouTubeApiMetadata
from app.providers import credentials

logger = logging.getLogger(__name__)

ENDPOINT = "https://www.googleapis.com/youtube/v3/videos"
BATCH = 50
TIMEOUT = (5, 15)
REFRESH_AFTER = timedelta(days=20)
PURGE_AFTER = timedelta(days=30)
MAX_REQUESTS_PER_USER = 4  # at most 200 videos, 4 quota units, per run
MAX_TOPICS = 20


def topic_label(url):
    """Return a readable label from a topic's Wikipedia URL, or "".

    ``https://en.wikipedia.org/wiki/Role-playing_video_game`` becomes
    "Role-playing video game".
    """
    path = urlparse(url or "").path
    if not path.startswith("/wiki/"):
        return ""
    return unquote(path[len("/wiki/"):]).replace("_", " ").strip()


def parse_video(entry):
    """Return the fields Floppy keeps from one ``videos.list`` item."""
    topics = []
    seen = set()
    for url in (entry.get("topicDetails") or {}).get("topicCategories") or []:
        label = topic_label(url)
        if label and label.casefold() not in seen:
            seen.add(label.casefold())
            topics.append({"label": label[:100], "url": str(url)[:300]})
    snippet = entry.get("snippet") or {}
    return {
        "topics": topics[:MAX_TOPICS],
        "default_language": str(snippet.get("defaultLanguage") or "")[:16],
        "default_audio_language": str(snippet.get("defaultAudioLanguage") or "")[:16],
    }


class QuotaOrKeyError(Exception):
    """The key was rejected or the daily quota is used up: stop this run."""


def fetch_videos(video_ids, api_key):
    """Return ``{video id: parsed fields}`` for up to 50 videos in one request.

    A video the API leaves out (private, removed) is absent from the result.
    """
    try:
        response = requests.get(
            ENDPOINT,
            params={
                "part": "snippet,topicDetails",
                "id": ",".join(video_ids[:BATCH]),
                "key": api_key,
                "maxResults": BATCH,
            },
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        logger.info("youtube_api: request failed (%s)", type(exc).__name__)
        raise
    if response.status_code in {HTTPStatus.BAD_REQUEST, HTTPStatus.FORBIDDEN}:
        # Invalid key, API not enabled, or quotaExceeded: all end the run.
        raise QuotaOrKeyError(response.status_code)
    response.raise_for_status()
    return {
        entry["id"]: parse_video(entry)
        for entry in response.json().get("items") or []
        if entry.get("id")
    }


def purge_stale(now=None):
    """Delete API data older than the storage limit. Returns the rows deleted."""
    cutoff = (now or timezone.now()) - PURGE_AFTER
    deleted, _ = YouTubeApiMetadata.objects.filter(fetched_at__lt=cutoff).delete()
    return deleted


def fresh_topics(item_ids):
    """Return ``{item id: [topic labels]}`` from rows still inside the limit."""
    cutoff = timezone.now() - PURGE_AFTER
    return {
        item_id: [topic["label"] for topic in topics if topic.get("label")]
        for item_id, topics in YouTubeApiMetadata.objects.filter(
            item_id__in=item_ids, fetched_at__gte=cutoff
        ).values_list("item_id", "topics")
        if topics
    }


def _due_items(user, limit):
    """Return this viewer's YouTube items with no row, or a row due a refresh."""
    stale = timezone.now() - REFRESH_AFTER
    videos = Video.objects.filter(user=user, item__source=Sources.YOUTUBE.value)
    missing = videos.filter(item__youtube_api_metadata__isnull=True)
    due = videos.filter(item__youtube_api_metadata__fetched_at__lt=stale)
    items = []
    for queryset in (missing, due):
        remaining = limit - len(items)
        if remaining <= 0:
            break
        items.extend(
            queryset.order_by("-pk").values_list("item_id", "item__media_id")[:remaining]
        )
    return items


def refresh_for_user(user):
    """Look up one viewer's due videos with their own key. Returns rows written."""
    api_key = credentials.get("youtube", "api_key", user=user)
    if not api_key:
        return 0
    written = 0
    items = _due_items(user, BATCH * MAX_REQUESTS_PER_USER)
    changed_items = []
    for start in range(0, len(items), BATCH):
        batch = items[start : start + BATCH]
        try:
            found = fetch_videos([media_id for _, media_id in batch], api_key)
        except QuotaOrKeyError as exc:
            logger.warning("youtube_api: key rejected or quota used (HTTP %s)", exc)
            break
        except requests.RequestException:
            break
        now = timezone.now()
        for item_id, media_id in batch:
            fields = found.get(media_id)
            if fields is None:
                # Unknown to the API (private or removed): record the check so
                # it is not asked about again until the next refresh window.
                fields = {"topics": [], "default_language": "", "default_audio_language": ""}
            YouTubeApiMetadata.objects.update_or_create(
                item_id=item_id, defaults={**fields, "fetched_at": now}
            )
            written += 1
            if fields["topics"]:
                changed_items.append(item_id)
    if changed_items:
        from app.models import Item
        from app.services.youtube_game import _mark_watched_days

        for item in Item.objects.filter(pk__in=changed_items):
            _mark_watched_days(item, "youtube_api_topics")
    return written


def refresh_all():
    """Purge expired rows, then refresh every viewer who has set a key."""
    from django.contrib.auth import get_user_model

    deleted = purge_stale()
    written = 0
    for user in get_user_model().objects.filter(video__isnull=False).distinct():
        if credentials.is_configured("youtube", user):
            written += refresh_for_user(user)
    logger.info("youtube_api: refreshed=%s purged=%s", written, deleted)
    return {"refreshed": written, "purged": deleted}
