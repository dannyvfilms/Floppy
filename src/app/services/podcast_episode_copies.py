"""Fold stand-alone copies of a podcast episode into the real episode.

A sync that could not match a listen to its feed once stored the episode again
under its audio URL, titled "Unknown Episode", with its own Item and tracker.
"""

from datetime import timedelta

from django.db import transaction

from app.models import (
    Item,
    MediaTypes,
    Podcast,
    PodcastPlay,
    PodcastShowTracker,
    Status,
)
from app.services import item_merge, podcast_plays
from app.services.tracker_fold import fold_tracker_into


def _episode_item(episode):
    return Item.objects.filter(
        media_id=episode.episode_uuid,
        source=episode.show.source,
        media_type=MediaTypes.PODCAST.value,
    ).first()


@transaction.atomic
def merge_episode_copy(copy, episode):
    """Move a copy's listens, ratings and list entries onto ``episode``."""
    copy_item = _episode_item(copy)
    item = _episode_item(episode)
    # The saves below move rows between episodes; they are not new listens.
    with podcast_plays.service_write():
        if copy_item is not None:
            if item is None:
                item, _ = podcast_plays.ensure_episode_item(episode.show, episode)
            if copy_item.pk != item.pk:
                item_merge.merge_item(copy_item, item)
        for tracker in Podcast.objects.filter(episode=copy):
            tracker.show = episode.show
            tracker.episode = episode
            tracker.save(update_fields=["show", "episode"])
        for user_id in set(
            Podcast.objects.filter(episode=episode).values_list("user_id", flat=True)
        ):
            PodcastShowTracker.objects.get_or_create(
                user_id=user_id,
                show=episode.show,
                defaults={"status": Status.IN_PROGRESS.value},
            )
    if item is not None:
        _drop_repeated_plays(item)
    copy.delete()


def _drop_repeated_plays(item):
    """Keep one of each listen that two trackers of an episode both hold."""
    window = timedelta(seconds=podcast_plays.DUPLICATE_PLAY_WINDOW_SECONDS)
    kept = []
    plays = (
        PodcastPlay.objects.filter(podcast__item=item)
        .select_related("podcast")
        .order_by("end_date", "id")
    )
    for play in plays:
        twin = next(
            (
                other
                for other in kept
                if other.podcast.user_id == play.podcast.user_id
                and other.podcast_id != play.podcast_id
                and (
                    abs(other.end_date - play.end_date) < window
                    if play.end_date and other.end_date
                    else play.end_date is None and other.end_date is None
                )
            ),
            None,
        )
        if twin is None:
            kept.append(play)
            continue
        spare = play.podcast
        podcast_plays.delete_play(play)
        if not spare.plays.exists():
            with podcast_plays.service_write():
                fold_tracker_into(spare, twin.podcast)
                spare.delete()
            podcast_plays.sync_tracker(twin.podcast, keep_status=True)


@transaction.atomic
def drop_empty_show(show, *, into, title):
    """Delete a placeholder show once its last episode has moved to ``into``.

    ``title`` is the placeholder's name: a show with any other name, or one
    still holding episodes or anything a person wrote on it, is left alone.
    """
    if (
        show.title != title
        or show.episodes.exists()
        or show.podcast_entries.exists()
        or Item.objects.filter(
            media_id=show.podcast_uuid, media_type=MediaTypes.PODCAST.value
        ).exists()
    ):
        return
    written = [
        tracker
        for tracker in PodcastShowTracker.objects.filter(show=show)
        if tracker.score is not None or tracker.notes
    ]
    if PodcastShowTracker.objects.filter(
        show=into, user_id__in=[tracker.user_id for tracker in written]
    ).exists():
        return
    for tracker in written:
        tracker.show = into
        tracker.save(update_fields=["show"])
    show.delete()
