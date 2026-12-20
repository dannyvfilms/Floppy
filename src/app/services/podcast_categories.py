"""Fill a tracked podcast's empty genres from its feed's Apple categories.

Shows reach Floppy by several routes (iTunes, Pocket Casts, GPodder, Podcast
Index, RSS) and only some carry categories. Every feed can state them, so a
small bounded pass reads the channel of tracked shows that have none. A feed
that names none is marked checked and left alone for 90 days.
"""

import logging
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from app.models import PodcastShow, PodcastShowTracker
from integrations import podcast_rss

logger = logging.getLogger(__name__)

BATCH = 10
RECHECK_AFTER = timedelta(days=90)


def backfill_show_categories(limit=BATCH):
    """Read the feed categories of up to ``limit`` tracked shows. Returns the count."""
    cutoff = timezone.now() - RECHECK_AFTER
    shows = (
        PodcastShow.objects.filter(
            genres=[],
            pk__in=PodcastShowTracker.objects.values("show_id"),
        )
        .exclude(rss_feed_url="")
        .filter(Q(genres_checked_at__isnull=True) | Q(genres_checked_at__lt=cutoff))
        .order_by("pk")[:limit]
    )
    checked = 0
    for show in shows:
        genres = podcast_rss.fetch_show_metadata_from_rss(show.rss_feed_url).get(
            "genres"
        )
        show.genres_checked_at = timezone.now()
        fields = ["genres_checked_at"]
        if genres:
            show.genres = genres
            fields.append("genres")
        show.save(update_fields=fields)
        checked += 1
    logger.info("podcast_categories: checked=%s", checked)
    return checked
