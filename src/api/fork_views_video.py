"""Upsert a video play. The caller already applied the 45 second bar."""

import datetime
from contextlib import suppress
from http import HTTPStatus as HTTP  # noqa: N814

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from app import history_cache
from app.helpers import has_real_image
from app.models import (
    Item,
    MediaTypes,
    Status,
    Video,
    VideoGameLink,
    VideoGameTag,
    VideoPlay,
)
from app.play_duration import tracked_video_play_seconds
from app.services import video_format as video_format_service
from app.services import youtube_game
from app.tasks_youtube_game import lookup_youtube_game_tag
from app.video_helpers import approved_thumbnail_url, set_channel_as_author

from .helpers import check_source_type

# Largest value a PositiveIntegerField column stores.
MAX_SECONDS = 2_147_483_647
MAX_EXTERNAL_ID_LENGTH = 255
MAX_DESCRIPTION_LENGTH = 5000


def _end_date_from_external_id(external_id):
    """Use the trailing YYYY-MM-DD on the external id, else now.

    @param external_id - `youtube:<videoId>:<day>`.
    @returns Aware datetime at noon UTC on that day, or now.
    """
    day = external_id.rsplit(":", 1)[-1]
    parsed = parse_date(day)
    if not parsed:
        return timezone.now()
    return timezone.make_aware(datetime.datetime.combine(parsed, datetime.time(12, 0)))


def _invalidate_history_for_other_viewers(item, user):
    """Refresh History for everyone else who watched this shared item.

    The poster lives on the shared item, so another user's cached days keep the
    placeholder until their cache expires. The caller's own days are refreshed
    by the play being saved.
    """
    days_by_user = {}
    plays = VideoPlay.objects.filter(video__item=item).exclude(video__user=user)
    for user_id, end_date in plays.values_list("video__user_id", "end_date"):
        days_by_user.setdefault(user_id, set()).add(
            history_cache.history_day_key(end_date)
        )
    for user_id, day_keys in days_by_user.items():
        history_cache.invalidate_history_days(
            user_id,
            day_keys=day_keys,
            logging_styles=("sessions", "repeats"),
            reason="video_poster_change",
        )


def _tracked_video(request, source, media_id):
    """Return the caller's video for this source and id, or None."""
    return (
        Video.objects.filter(
            user=request.user,
            item__media_type=MediaTypes.VIDEO.value,
            item__source=source,
            item__media_id=media_id,
        )
        .select_related("item")
        .first()
    )


class VideoPlayView(APIView):
    """GET and POST /api/v1/videos/<source>/<media_id>/plays/."""

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request, source, media_id):
        """List the caller's plays of this video, newest first."""
        video = _tracked_video(request, source, media_id)
        if video is None:
            return Response({"detail": "Video not found"}, status=HTTP.NOT_FOUND)
        plays = video.plays.select_related("video__item__video_game_tag").order_by("-end_date", "-id")
        return Response(
            {
                "count": len(plays),
                "results": [
                    {
                        "external_id": play.external_id,
                        "progress_seconds": play.progress,
                        "observed_seconds": play.observed_seconds,
                        "observed_started_at": play.observed_started_at,
                        "watch_seconds": tracked_video_play_seconds(play),
                        "duration_evidence": play.duration_evidence,
                        "end_date": play.end_date,
                        "from_takeout": play.from_takeout,
                        "from_progress_report": play.from_progress_report,
                        "from_history_sync": play.from_history_sync,
                    }
                    for play in plays
                ],
            },
        )

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request, source, media_id):
        """Create the video if needed and upsert the play by external id."""
        if not check_source_type(MediaTypes.VIDEO.value, source):
            return Response(
                {"detail": f"Cannot query `{source}` for video media type"},
                status=HTTP.BAD_REQUEST,
            )

        external_id = str(
            request.data.get("externalId") or request.data.get("external_id") or ""
        ).strip()
        title = str(request.data.get("title") or "").strip()
        if not external_id or not title:
            return Response(
                {"detail": "title and externalId are required"},
                status=HTTP.BAD_REQUEST,
            )
        if len(external_id) > MAX_EXTERNAL_ID_LENGTH:
            return Response(
                {"detail": "externalId is too long"},
                status=HTTP.BAD_REQUEST,
            )
        try:
            progress_seconds = int(
                request.data.get("progressSeconds")
                or request.data.get("progress_seconds")
                or 0
            )
            observed = request.data.get("observedSeconds", request.data.get("observed_seconds"))
            observed_seconds = min(max(int(observed), 0), MAX_SECONDS) if observed is not None else None
            length_seconds = int(
                request.data.get("lengthSeconds")
                or request.data.get("length_seconds")
                or 0
            )
        except (TypeError, ValueError):
            return Response(
                {"detail": "seconds must be integers"}, status=HTTP.BAD_REQUEST
            )
        started = request.data.get("observedStartedAt", request.data.get("observed_started_at"))
        observed_started_at = None
        if started is not None:
            with suppress(ValueError):
                observed_started_at = parse_datetime(str(started))
            if observed_started_at is None or timezone.is_naive(observed_started_at):
                return Response(
                    {"detail": "observedStartedAt must be a timestamp with a time zone"},
                    status=HTTP.BAD_REQUEST,
                )
        # Negative seconds count as zero and huge ones as the column maximum,
        # so a bad value never reaches the database.
        progress_seconds = min(max(progress_seconds, 0), MAX_SECONDS)
        length_seconds = min(max(length_seconds, 0), MAX_SECONDS)

        # Cut to the column sizes so a long value is stored, not a 500.
        channel = str(request.data.get("channel") or "")[:255]
        watch_url = str(request.data.get("url") or "")[:500]

        # The item is shared by every user who tracks this video, so a later
        # post never renames it.
        item, _created = Item.objects.get_or_create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.VIDEO.value,
            library_media_type=MediaTypes.VIDEO.value,
            defaults={"title": title},
        )
        # A Shorts route in the reported URL classifies the shared item; a
        # plain watch URL (this post or a later one) never unclassifies it.
        if video_format_service.is_shorts_url(watch_url):
            video_format_service.record(
                item, video_format_service.SHORT,
                video_format_service.SOURCE_SHORTS_URL,
            )

        # History reads item.image. Set it once, from an allowlisted host,
        # and never replace a poster that is already there.
        thumbnail_url = approved_thumbnail_url(
            request.data.get("thumbnailUrl") or request.data.get("thumbnail_url"),
            media_id,
        )
        if thumbnail_url and not has_real_image(item.image):
            item.image = thumbnail_url
            item.save(update_fields=["image"])
            _invalidate_history_for_other_viewers(item, request.user)

        # The channel is the video's author for filters, sorts and lists.
        set_channel_as_author(item, channel)

        # The description shows on the details page. It is set once, like the
        # poster, because the item is shared.
        description = str(request.data.get("description") or "").strip()
        if description and not item.synopsis:
            item.synopsis = description[:MAX_DESCRIPTION_LENGTH]
            item.save(update_fields=["synopsis"])

        # The upload date puts the video on the Calendar. It is set once, so a
        # later report never moves the event.
        published_at = parse_datetime(
            str(
                request.data.get("publishedAt")
                or request.data.get("published_at")
                or ""
            ),
        )
        if published_at and not item.release_datetime:
            if timezone.is_naive(published_at):
                published_at = timezone.make_aware(published_at)
            item.release_datetime = published_at
            # Due again on the next Calendar reload, so the event appears.
            item.calendar_checked_at = None
            item.save(update_fields=["release_datetime", "calendar_checked_at"])

        # Which game YouTube tags on the video is read from its public page, in
        # the background and once per shared item, so a post never waits on it.
        if youtube_game.lookup_due(item):
            transaction.on_commit(
                lambda: lookup_youtube_game_tag.delay(item.pk),
            )

        video, _video_created = Video.objects.get_or_create(
            item=item,
            user=request.user,
            defaults={
                # The model defaults to Completed, which would fill the
                # progress bar on creation. The first report decides.
                "status": Status.IN_PROGRESS.value,
                "channel": channel,
                "watch_url": watch_url,
                "length_seconds": length_seconds,
            },
        )
        video.channel = channel or video.channel
        video.watch_url = watch_url or video.watch_url
        if length_seconds:
            video.length_seconds = length_seconds

        play, created = video.upsert_play(
            external_id,
            progress_seconds,
            end_date=_end_date_from_external_id(external_id),
            observed_seconds=observed_seconds,
            observed_started_at=observed_started_at,
        )
        return Response(
            {"status": video.status, "external_id": play.external_id},
            status=HTTP.CREATED if created else HTTP.OK,
        )


class VideoPlayDetailView(APIView):
    """DELETE /api/v1/videos/<source>/<media_id>/plays/<external_id>/."""

    @extend_schema(request=None, responses={204: None})
    def delete(self, request, source, media_id, external_id):
        """Remove one play. The video stays tracked with its status and score.

        The video's last watched date follows the plays that remain, and clears
        when none are left.
        """
        video = _tracked_video(request, source, media_id)
        if video is None:
            return Response({"detail": "Video not found"}, status=HTTP.NOT_FOUND)
        with transaction.atomic():
            Video.objects.select_for_update().filter(pk=video.pk).first()
            deleted, _ = VideoPlay.objects.filter(
                video=video, external_id=external_id
            ).delete()
            if not deleted:
                return Response({"detail": "Play not found"}, status=HTTP.NOT_FOUND)
            latest = (
                video.plays.order_by("-end_date")
                .values_list("end_date", flat=True)
                .first()
            )
            video.end_date = latest
            video.save(update_fields=["end_date"])
        return Response(status=HTTP.NO_CONTENT)


def _game_payload(video):
    """Return the YouTube tag and the viewer's link for one video."""
    tag = VideoGameTag.objects.filter(item_id=video.item_id).first()
    link = VideoGameLink.objects.filter(video=video).select_related("game_item").first()
    game = link.game_item if link else None
    if link is None:
        state = "tag" if tag and tag.status == VideoGameTag.Status.FOUND else "none"
    else:
        state = "linked" if game else "unlinked"
    return {
        "state": state,
        "youtube_tag": (
            {"title": tag.game_title, "game_id": tag.game_id, "year": tag.release_year}
            if tag and tag.status == VideoGameTag.Status.FOUND
            else None
        ),
        "game": (
            {"source": game.source, "media_id": game.media_id, "title": game.title}
            if game
            else None
        ),
    }


class VideoGameView(APIView):
    """GET, PUT and DELETE /api/v1/videos/<source>/<media_id>/game/.

    The link is the caller's own and never changes the game's playtime, status
    or progress; it only moves the video's watch time to that game's page.
    """

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request, source, media_id):
        """Return YouTube's game tag and the caller's link for this video."""
        video = _tracked_video(request, source, media_id)
        if video is None:
            return Response({"detail": "Video not found"}, status=HTTP.NOT_FOUND)
        return Response(_game_payload(video))

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def put(self, request, source, media_id):
        """Link (or relink) the video to a game Floppy already knows."""
        video = _tracked_video(request, source, media_id)
        if video is None:
            return Response({"detail": "Video not found"}, status=HTTP.NOT_FOUND)
        game_source = str(request.data.get("source") or "").strip()
        game_id = str(request.data.get("mediaId") or request.data.get("media_id") or "")
        game = Item.objects.filter(
            media_type=MediaTypes.GAME.value,
            source=game_source,
            media_id=game_id.strip(),
        ).first()
        if game is None:
            return Response({"detail": "Game not found"}, status=HTTP.NOT_FOUND)
        VideoGameLink.objects.update_or_create(
            video=video, defaults={"game_item": game}
        )
        return Response(_game_payload(video))

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def delete(self, request, source, media_id):
        """Unlink the video, so YouTube's tag no longer counts for the caller."""
        video = _tracked_video(request, source, media_id)
        if video is None:
            return Response({"detail": "Video not found"}, status=HTTP.NOT_FOUND)
        VideoGameLink.objects.update_or_create(
            video=video, defaults={"game_item": None}
        )
        return Response(_game_payload(video))
