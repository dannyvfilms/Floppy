"""Resolve and change a viewer's video game attribution without changing tracking."""

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils.text import slugify

from app.models import (
    Game,
    Item,
    MediaTypes,
    Sources,
    Video,
    VideoGameLink,
    VideoGameTag,
    VideoPlay,
)
from app.services import youtube_game_watch


def visible_games(user):
    """Catalogue games plus this viewer's own manual games."""
    tracked = Game.objects.filter(user=user, item_id=OuterRef("pk"))
    return Item.objects.filter(media_type=MediaTypes.GAME.value).filter(
        ~Q(source=Sources.MANUAL.value) | Q(Exists(tracked)),
    )


def resolve_tag_game(tag, user):
    """Resolve a single unambiguous tag without creating or fetching a game."""
    identities = {(signal.get("game_id"), signal.get("title")) for signal in tag.game_signals or []}
    if len(identities) > 1:
        return None, "ambiguous"
    games = visible_games(user)
    identity = youtube_game_watch.YOUTUBE_GAME_IDENTITIES.get(tag.game_id)
    if identity:
        game = games.filter(source=identity[0], media_id=identity[1]).first()
        return game, "resolved" if game else "unresolved"
    matches = [game for game in games.filter(title__iexact=tag.game_title)
               if youtube_game_watch.tag_matches_game(tag.game_title, tag.release_year, game)]
    if len(matches) > 1:
        return None, "ambiguous"
    return (matches[0], "resolved") if matches else (None, "unresolved")


def video_game_payload(video):
    """Describe stored evidence and the effective association for this viewer."""
    tag = VideoGameTag.objects.filter(item_id=video.item_id).first()
    link = VideoGameLink.objects.filter(video=video).select_related("game_item").first()
    game, source = None, None
    status = "unchecked" if tag is None or tag.status == VideoGameTag.Status.UNAVAILABLE else "not_found"
    if tag and tag.status == VideoGameTag.Status.FOUND and tag.game_title:
        game, status = resolve_tag_game(tag, video.user)
        source = "youtube" if game else None
    if link:
        game = link.game_item
        source = link.source if game else "manual"
        status = "resolved" if game else "rejected"
        if game and not visible_games(video.user).filter(pk=game.pk).exists():
            game, source, status = None, None, "unresolved"
    tag_data = ({"title": tag.game_title, "game_id": tag.game_id, "year": tag.release_year,
                 "signals": tag.game_signals or []}
                if tag and tag.status == VideoGameTag.Status.FOUND else None)
    return {
        # Preserve the original endpoint's state and identity fields.
        "state": ("linked" if game else "unlinked") if link else ("tag" if tag_data else "none"),
        "youtube_tag": tag_data,
        "game": ({"id": game.pk, "source": game.source, "media_id": game.media_id,
                  "title": game.title, "year": game.release_datetime.year if game.release_datetime else None,
                  "href": reverse("media_details", kwargs={"source": game.source,
                      "media_type": MediaTypes.GAME.value, "media_id": game.media_id,
                      "title": slugify(game.title)})} if game else None),
        "source": source,
        "lookup_status": status,
        "operations": {"link": True, "reject": bool(game or tag_data), "reset": bool(link)},
    }


def video_game_detail(user, item):
    """Return private detail controls only for a viewer's tracked YouTube video."""
    if not user or not item or item.media_type != MediaTypes.VIDEO.value or item.source != Sources.YOUTUBE.value:
        return None
    if getattr(user, "is_demo", False):
        return None
    video = Video.objects.filter(user=user, item=item).first()
    if video is None:
        return None
    video.user = user
    return {**video_game_payload(video), "video": {"source": item.source, "media_id": item.media_id}}


def _mark_story_days(videos):
    """Rebuild Media Story days whose game interests may have changed."""
    from collections import defaultdict

    from app import history_cache, statistics_sync

    days = defaultdict(set)
    for user_id, when in VideoPlay.objects.filter(video_id__in=[v.pk for v in videos]).values_list(
        "video__user_id", "end_date",
    ):
        days[user_id].add(history_cache.history_day_key(when))
    for user_id, values in days.items():
        statistics_sync.mark_days(user_id, values, reason="video_game_association")


@transaction.atomic
def set_video_games(videos, game):
    """Write manual choices (including rejection) and invalidate only their viewer."""
    videos = list(videos)
    VideoGameLink.objects.bulk_create(
        [VideoGameLink(video=video, game_item=game, source=VideoGameLink.Source.MANUAL) for video in videos],
        update_conflicts=True, update_fields=["game_item", "source", "evidence_count", "updated_at"],
        unique_fields=["video"],
    )
    for user_id in {video.user_id for video in videos}:
        youtube_game_watch.invalidate_watch_summaries(user_id)
    _mark_story_days(videos)


@transaction.atomic
def reset_video_game(video):
    """Remove a personal choice and re-evaluate stored series evidence locally."""
    from app.services.youtube_game_inference import infer_series, series_key

    VideoGameLink.objects.filter(video=video).delete()
    key = series_key(video.item.title)
    if key and video.channel:
        infer_series(video.user_id, video.channel, key)
    youtube_game_watch.invalidate_watch_summaries(video.user_id)
    _mark_story_days([video])
