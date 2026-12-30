import logging
from decimal import Decimal, InvalidOperation

from django.apps import apps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Q
from django.db.models.functions import TruncDate
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from app import history_cache
from app.card_events import add_card_update
from app.live_updates import live_poll
from app.media_details_views import resolve_current_instance
from app.models import (
    Album,
    BasicMedia,
    Episode,
    Item,
    MediaTypes,
    PodcastShowTracker,
    Season,
)
from app.models.music import visible_music_catalog
from app.services.episode_scores import rate_episode
from app.templatetags.derived_tv_ratings import derived_tv_rating
from integrations.state.ratings import rating_edit
from users import rating_scales

logger = logging.getLogger(__name__)


def _collect_music_history_day_keys_for_album_ids(user, album_ids):
    """Return distinct history day keys for plays tied to the given album ids."""
    normalized_album_ids = sorted(
        {album_id for album_id in album_ids or [] if album_id}
    )
    if not normalized_album_ids:
        return []

    HistoricalMusic = apps.get_model("app", "HistoricalMusic")
    history_days = (
        HistoricalMusic.objects.filter(
            Q(history_user=user) | Q(history_user__isnull=True),
            album_id__in=normalized_album_ids,
            end_date__isnull=False,
        )
        .annotate(day=TruncDate("end_date"))
        .values_list("day", flat=True)
        .distinct()
    )
    return sorted(
        {
            history_cache.history_day_key(day_value)
            for day_value in history_days
            if day_value
        },
    )


def _collect_music_history_day_keys_for_artist(user, artist):
    """Return distinct history day keys for plays tied to an artist's albums."""
    album_ids = Album.objects.filter(artist=artist).values_list("id", flat=True)
    return _collect_music_history_day_keys_for_album_ids(user, album_ids)


@require_POST
@rating_edit(implicit_clear=True)
def update_media_score(request, media_type, instance_id):
    """Update the user's score for a media item."""
    try:
        media = BasicMedia.objects.get_media(request.user, media_type, instance_id)
    except ObjectDoesNotExist as error:
        raise Http404 from error

    score_raw = request.POST.get("score")
    toggle = request.POST.get("toggle")
    score = None
    pending_rating = None
    keeps_score = False
    if request.POST.get("criteria_submitted") and request.user.custom_rating_scale_id:
        # Custom scale: the chip popup sends one value per criterion.
        body = {
            "criteria": {
                key[len("criterion:"):]: value
                for key, value in request.POST.items()
                if key.startswith("criterion:")
            },
            "score": score_raw or None,
            "score_is_manual": request.POST.get("score_is_manual"),
        }
        pending_rating, rating_error = rating_scales.criteria_from_body(
            request.user,
            body,
            media,
        )
        if rating_error:
            return HttpResponseBadRequest(rating_error)
        score_raw = None if body["score"] is None else str(body["score"])
        # Nothing filled in on an entry with only a historical score: leave it alone.
        keeps_score = pending_rating is None
        toggle = None
    elif request.user.custom_rating_scale_id and (score_raw or "").strip() not in {"", "null"}:
        # A flat score on a custom scale is a manual override of the calculation.
        existing = rating_scales.get_entry_rating(media)
        if existing is not None:
            pending_rating = {
                "user": request.user,
                "values": {k: Decimal(str(v)) for k, v in existing.values.items()},
                "computed": existing.computed_score,
                "manual": True,
                "scale": existing.scale,
            }
    if score_raw is not None:
        score_raw = score_raw.strip()
        if score_raw and score_raw.lower() != "null":
            try:
                score = Decimal(score_raw)
            except (InvalidOperation, TypeError):
                return HttpResponseBadRequest("Invalid score.")
            score = request.user.scale_score_for_storage(score)
            if score is None:
                return HttpResponseBadRequest("Invalid score.")

    if toggle and score is not None and media.score == score:
        score = None

    if not keeps_score:
        media.score = score
    media._pending_entry_rating = pending_rating
    media.save()
    logger.info(
        "%s score updated to %s",
        media,
        score,
    )

    slot_media_type = _slot_media_type(media, media_type)
    chip_html = render_to_string(
        "app/components/detail_score_chip_slot.html",
        {
            "media": media.item,
            "current_instance": media,
            "media_type": slot_media_type,
            "user": request.user,
            "user_medias": [media],
            "public_view": False,
            "csrf_token": request.META.get("CSRF_COOKIE", ""),
            "score_chip_slot_oob": True,
        },
        request=request,
    )
    card_rating_html = render_to_string(
        "app/components/media_card_rating_oob.html",
        {
            "item": media.item,
            "rating_media_type": media.item.media_type,
            "rating_value": media.formatted_score,
            "rate_url": reverse(
                "update_media_score",
                args=[media.item.media_type, media.id],
            ),
            "user": request.user,
        },
        request=request,
    )
    return add_card_update(
        HttpResponse(chip_html + card_rating_html),
        media.item,
        media,
        request.user,
    )


def _slot_media_type(media, media_type):
    """Return the type the page put in the score slot's id.

    The slot carries the library type while score URLs carry the tracking type.
    They differ for a grouped anime show (a TV row in the anime library), and an
    out-of-band swap only lands when the ids match.
    """
    if media.item.media_type == MediaTypes.TV.value and media.item.library_media_type:
        return media.item.library_media_type
    return media_type


def changed_score_chip(request, media, media_type):
    """Return the score chip as an OOB swap, or "" when the page is up to date.

    The page sends the score it shows (``current``) and, for shows and seasons,
    the rating derived from episode scores (``derived``).
    """
    if not request.user.ratings_enabled:
        return ""
    slot_media_type = _slot_media_type(media, media_type)
    current_raw = (request.GET.get("current") or "").strip()
    try:
        shown_score = None if current_raw in {"", "null"} else Decimal(current_raw)
    except InvalidOperation:
        # Never comparable; stay silent instead of swapping on every poll.
        return ""

    item = media.item
    user_medias, current_instance = resolve_current_instance(
        request.user,
        item.media_id,
        slot_media_type,
        item.source,
        item_id=item.pk,
    )
    stored_score = current_instance.score if current_instance is not None else None
    stored_derived = ""
    if slot_media_type in {MediaTypes.TV.value, MediaTypes.SEASON.value}:
        derived = derived_tv_rating(request.user, slot_media_type, item)
        if derived:
            stored_derived = (
                f"{derived['score'] or ''}|{derived['rated']}|{derived['total']}"
            )
    shown_derived = (request.GET.get("derived") or "").strip()
    if stored_score == shown_score and stored_derived == shown_derived:
        return ""

    return render_to_string(
        "app/components/detail_score_chip_slot.html",
        {
            "media": item,
            "current_instance": current_instance,
            "media_type": slot_media_type,
            "user": request.user,
            "user_medias": user_medias,
            "public_view": False,
            "csrf_token": request.META.get("CSRF_COOKIE", ""),
            "score_chip_slot_oob": True,
        },
        request=request,
    )


@login_required
@require_GET
@live_poll
def detail_score_poll(request, media_type, instance_id):
    """Redraw the score chip when the rating changed outside this page.

    Ratings from the API or a webhook have no open page to answer, so the page
    asks. Season pages ask through ``episode_history_poll`` instead, which also
    covers their episodes.
    """
    try:
        media = BasicMedia.objects.get_media(request.user, media_type, instance_id)
    except ObjectDoesNotExist as error:
        raise Http404 from error
    return HttpResponse(changed_score_chip(request, media, media_type))


@require_POST
def update_podcast_show_score(request, tracker_id):
    """Update the user's score for a podcast show tracker.

    Podcasts are rated per show, so this cannot go through update_media_score,
    which would look the id up among episode plays.
    """
    tracker = get_object_or_404(
        PodcastShowTracker.objects.select_related("show"),
        id=tracker_id,
        user=request.user,
    )

    score_raw = (request.POST.get("score") or "").strip()
    score = None
    if score_raw and score_raw.lower() != "null":
        try:
            score = Decimal(score_raw)
        except (InvalidOperation, TypeError):
            return HttpResponseBadRequest("Invalid score.")
        score = request.user.scale_score_for_storage(score)
        if score is None:
            return HttpResponseBadRequest("Invalid score.")
    if request.POST.get("toggle") and score is not None and tracker.score == score:
        score = None

    tracker.score = score
    tracker.save(update_fields=["score", "updated_at"])
    logger.info("%s score updated to %s", tracker.show, score)

    item = Item.objects.filter(
        media_id=tracker.show.podcast_uuid,
        source=tracker.show.source,
        media_type=MediaTypes.PODCAST.value,
    ).first()
    chip_html = render_to_string(
        "app/components/detail_score_chip_slot.html",
        {
            "media": item,
            "current_instance": tracker,
            "media_type": MediaTypes.PODCAST.value,
            "user": request.user,
            "user_medias": [tracker],
            "public_view": False,
            "csrf_token": request.META.get("CSRF_COOKIE", ""),
            "score_chip_slot_oob": True,
        },
        request=request,
    )
    card_rating_html = ""
    if item:
        card_rating_html = render_to_string(
            "app/components/media_card_rating_oob.html",
            {
                "item": item,
                "rating_media_type": MediaTypes.PODCAST.value,
                "rating_value": tracker.score,
                "rate_url": reverse("update_podcast_show_score", args=[tracker.id]),
                "user": request.user,
            },
            request=request,
        )
    response = HttpResponse(chip_html + card_rating_html)
    return add_card_update(response, item, tracker, request.user) if item else response


@login_required
@require_POST
@rating_edit(implicit_clear=True)
def update_episode_score(request, season_id, episode_number):
    """Update the user's score for a specific episode."""
    season = get_object_or_404(Season, id=season_id, user=request.user)

    score_raw = request.POST.get("score")
    toggle = request.POST.get("toggle")
    score = None
    if score_raw is not None:
        score_raw = score_raw.strip()
        if score_raw and score_raw.lower() != "null":
            try:
                score = Decimal(score_raw)
            except (InvalidOperation, TypeError):
                return HttpResponseBadRequest("Invalid score.")
            score = request.user.scale_score_for_storage(score)
            if score is None:
                return HttpResponseBadRequest("Invalid score.")

    if toggle and score is not None:
        existing = (
            Episode.ratings.filter(
                related_season=season,
                item__episode_number=episode_number,
            )
            .values_list("score", flat=True)
            .first()
        )
        if existing == score:
            score = None

    rate_episode(season, episode_number, score)
    logger.info(
        "Episode S%sE%s score updated to %s for user %s",
        season.item.season_number,
        episode_number,
        score,
        request.user,
    )

    return JsonResponse(
        {
            "success": True,
            "score": request.user.format_score_for_display(score)
            if score is not None
            else None,
        },
    )


@login_required
@require_POST
def update_track_score(request, music_id):
    """Update the user's score for a music track."""
    from app.models import Music

    music = get_object_or_404(Music, id=music_id, user=request.user)

    score_raw = request.POST.get("score")
    toggle = request.POST.get("toggle")
    score = None
    if score_raw is not None:
        score_raw = score_raw.strip()
        if score_raw and score_raw.lower() != "null":
            try:
                score = Decimal(score_raw)
            except (InvalidOperation, TypeError):
                return HttpResponseBadRequest("Invalid score.")
            score = request.user.scale_score_for_storage(score)
            if score is None:
                return HttpResponseBadRequest("Invalid score.")

    if toggle and score is not None and music.score == score:
        score = None

    music.score = score
    music.save()
    logger.info("%s score updated to %s", music, score)

    return JsonResponse(
        {
            "success": True,
            "score": request.user.format_score_for_display(score)
            if score is not None
            else None,
        }
    )


@require_POST
def update_artist_score(request, artist_id):
    """Update the user's score for an artist."""
    from app.models import Artist, ArtistTracker

    artist = get_object_or_404(
        visible_music_catalog(Artist.objects.all(), request.user), id=artist_id,
    )

    tracker, _ = ArtistTracker.objects.get_or_create(
        user=request.user,
        artist=artist,
    )

    score_raw = request.POST.get("score")
    if score_raw is None:
        return HttpResponseBadRequest("Invalid score.")
    try:
        score = Decimal(score_raw)
    except (InvalidOperation, TypeError):
        return HttpResponseBadRequest("Invalid score.")
    score = request.user.scale_score_for_storage(score)
    if score is None:
        return HttpResponseBadRequest("Invalid score.")
    if request.POST.get("toggle") and tracker.score == score:
        score = None
    tracker.score = score
    tracker.save()
    logger.info(
        "%s score updated to %s",
        artist,
        score,
    )

    history_day_keys = _collect_music_history_day_keys_for_artist(request.user, artist)
    if history_day_keys:
        history_cache.invalidate_history_days(
            request.user.id,
            day_keys=history_day_keys,
            logging_styles=("sessions", "repeats"),
            reason="artist_score_change",
        )

    return JsonResponse(
        {
            "success": True,
            "score": request.user.format_score_for_display(score)
            if score is not None
            else None,
        },
    )


@require_POST
def update_album_score(request, album_id):
    """Update the user's score for an album."""
    from app.models import Album, AlbumTracker

    album = get_object_or_404(
        visible_music_catalog(Album.objects.all(), request.user), id=album_id,
    )

    tracker, _ = AlbumTracker.objects.get_or_create(
        user=request.user,
        album=album,
    )

    score_raw = request.POST.get("score")
    if score_raw is None:
        return HttpResponseBadRequest("Invalid score.")
    try:
        score = Decimal(score_raw)
    except (InvalidOperation, TypeError):
        return HttpResponseBadRequest("Invalid score.")
    score = request.user.scale_score_for_storage(score)
    if score is None:
        return HttpResponseBadRequest("Invalid score.")
    if request.POST.get("toggle") and tracker.score == score:
        score = None
    tracker.score = score
    tracker.save()
    logger.info(
        "%s score updated to %s",
        album,
        score,
    )

    history_day_keys = _collect_music_history_day_keys_for_album_ids(
        request.user,
        [album.id],
    )
    if history_day_keys:
        history_cache.invalidate_history_days(
            request.user.id,
            day_keys=history_day_keys,
            logging_styles=("sessions", "repeats"),
            reason="album_score_change",
        )

    return JsonResponse(
        {
            "success": True,
            "score": request.user.format_score_for_display(score)
            if score is not None
            else None,
        },
    )
