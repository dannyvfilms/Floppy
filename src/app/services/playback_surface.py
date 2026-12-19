"""Project live playback onto one revocable system surface per device."""

import base64
import hashlib
import io
import json
import logging
import secrets
from datetime import timedelta
from http import HTTPStatus
from urllib.parse import urlsplit

from cryptography.fernet import InvalidToken
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.urls import Resolver404, resolve
from django.utils import timezone
from django.utils.crypto import salted_hmac

from app import (
    carousel,
    checkin,
    checkin_session,
    image_cache,
    live_playback,
    local_covers,
)
from app.models import PlaybackSurfaceDevice, Sources
from app.services import metadata_fields
from app.services.floppy_identity import identity_for_item
from integrations import safe_fetch
from integrations.imports.helpers import decrypt, encrypt

logger = logging.getLogger(__name__)
DEVICE_LIFETIME = timedelta(days=30)
PROGRESS_INTERVAL = 15
RESEND_INTERVAL = 300
SEEK_TOLERANCE_SECONDS = 10
REMOTE_START_MIN_MAJOR = 17
ARTWORK_BYTES = 2100
DISPLAY_ARTWORK_BYTES = 160 * 1024
MAX_ARTWORK_PIXELS = 25_000_000


def digest(value):
    """Hash a high-entropy device credential or a canonical payload."""
    return hashlib.sha256(value.encode()).hexdigest()


def _reference(*parts):
    return salted_hmac(
        "floppy.playback-surface.v1",
        json.dumps(parts, separators=(",", ":")),
        secret=settings.SECRET_KEY,
        algorithm="sha256",
    ).hexdigest()


def selected_surface(user, *, with_artwork_source=False):
    """Return the newest still-playing Home card and its safe action reference."""
    candidates = []
    for slot in live_playback.active_slots(user.pk):
        state = live_playback.get_user_playback_state(user.pk, slot=slot)
        if state and state.get("status") == live_playback.PLAYBACK_STATUS_PLAYING:
            candidates.append((int(state.get("started_at_ts") or 0), slot or "", slot, state))
    if not candidates:
        return None
    started, _, slot, state = max(candidates, key=lambda candidate: candidate[:2])
    card = live_playback.build_home_playback_card(user, slot=slot)
    if not card:
        return None
    source = state.get("source") or Sources.TMDB.value
    media_type, media_id = state.get("media_type"), str(state.get("media_id"))
    session_id = _reference(user.pk, slot, source, media_type, media_id, started, state.get("checkin_token"))
    control = card.get("checkin_control")
    actions = (
        ["cancel", "pause", "finish"] if control and control["action"] == "pause"
        else ["cancel", "pause", "stop"] if control and control["action"] == "stop" and control["media_type"] == "game"
        else ["cancel", "stop"] if control and control["action"] == "stop" else []
    )
    updated = int(state.get("updated_at_ts") or started)
    expiry = [
        int(value) for value in (
            state.get("expires_at_ts"),
            state.get("scrobble_expires_at_ts"),
            updated + live_playback.PLAYBACK_HARD_STALE_SECONDS,
        ) if value
    ]
    duration, offset = int(card["duration_seconds"] or 0), int(card["offset_seconds"] or 0)
    if duration and state.get("event_type") == "media.play" and not state.get("checkin_token"):
        expiry.append(updated + max(0, duration - offset) + live_playback.PLAYBACK_END_BUFFER_SECONDS)
    image = _surface_image_source(_detail_backdrop(user, state) or "")
    if not isinstance(image, str) or not _is_surface_image(image):
        image = ""
    surface = {
        "sessionId": session_id,
        # The token stays on the server. Only explicit Floppy check-ins qualify
        # for Android Live Updates, including when started on another device.
        "isManualCheckIn": bool(state.get("checkin_token")),
        "title": card["title"],
        "episode": card["episode_title"] or card["episode_code"] or "",
        "offsetSeconds": max(0, offset),
        "durationSeconds": max(0, duration),
        "updatedAt": updated,
        "staleAt": min(expiry),
        "actions": actions,
        "actionRef": _reference("action", user.pk, session_id, state.get("checkin_token")) if actions else "",
        "actionTarget": (
            {key: control[key] for key in ("source", "media_type", "media_id")} if actions else None
        ),
        "source": source,
        "mediaType": media_type,
        "mediaId": media_id,
        "href": card["details_url"] or "",
        "artworkKey": _reference("artwork", image) if image else "",
    }
    if with_artwork_source:
        surface["_artworkSource"] = image
    return surface


def _detail_backdrop(user, state):
    """Use the detail page's selected, logo-free backdrop, never its poster."""
    item = live_playback._resolve_state_item(state)
    selection = metadata_fields.select_metadata_fields(item, user) if item and identity_for_item(item) else None
    if selection and "backdrop" in selection["active_fields"]:
        return image_cache.rewrite_image_url(selection["field_selection"]["backdrop"]["value"] or "")

    source = item.source if item else state.get("source") or Sources.TMDB.value
    media_type = item.media_type if item else state.get("media_type")
    media_id = item.media_id if item else state.get("media_id")
    try:
        gallery = carousel.resolve_carousel_media(
            media_type, source, media_id, season_number=state.get("season_number"), cached_only=True,
        )
        if gallery:
            return (gallery.get("hero") or {}).get("url") or (gallery.get("overview") or {}).get("url")
        if source == Sources.IGDB.value and media_type == "game":
            # The detail carousel can be cold while its resolved game artwork is already stored.
            from app.game_artwork import peek

            artwork = peek(media_id)
            if artwork and artwork["backdrop"]:
                return image_cache.rewrite_image_url(artwork["backdrop"].url)
    except Exception:
        logger.exception("Unable to resolve Now Playing backdrop for %s/%s", source, media_id)
    return None


def _surface_image_source(image):
    """Unwrap the signed image-cache URL used by the detail gallery."""
    if isinstance(image, str) and image.startswith("/") and not local_covers.is_local(image):
        try:
            match = resolve(image)
        except Resolver404:
            return ""
        if match.url_name == "image_cache":
            return image_cache._url_for_token(match.kwargs["token"]) or ""
        return ""
    return image


def _is_surface_image(image):
    if local_covers.is_local(image) or image_cache.is_approved_url(image):
        return True
    try:
        url = urlsplit(image)
        return url.scheme in {"http", "https"} and bool(url.hostname) and not (url.username or url.password)
    except ValueError:
        return False


def artwork_thumbnail(source, key, *, display=False):
    """Return a bounded, metadata-free landscape thumbnail for system surfaces."""
    if not source or not key:
        return b""
    cache_key = f"playback-surface-artwork:{'display' if display else 'push'}:{key}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    if local_covers.is_local(source) or image_cache.is_approved_url(source):
        raw = image_cache.cover_bytes(source)
    else:
        import requests

        try:
            response, raw = safe_fetch.safe_fetch(source, headers={"Accept": "image/*"},
                                                  max_bytes=image_cache.MAX_IMAGE_BYTES, total_timeout=6)
            if not HTTPStatus.OK <= response.status_code < HTTPStatus.MULTIPLE_CHOICES:
                raw = b""
        except (safe_fetch.UnsafeUrlError, requests.RequestException):
            raw = b""
    if not raw:
        cache.set(cache_key, b"", 60)
        return b""
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(raw)) as original:
            if original.width * original.height > MAX_ARTWORK_PIXELS:
                return b""
            image = ImageOps.exif_transpose(original).convert("RGB")
            sizes = ((800, 450), (640, 360), (480, 270)) if display else (
                (240, 135), (192, 108), (144, 81), (96, 54),
            )
            limit = DISPLAY_ARTWORK_BYTES if display else ARTWORK_BYTES
            for target_size in sizes:
                # Preserve the source resolution when a provider supplies a small image.
                if display:
                    scale = min(1, image.width / target_size[0], image.height / target_size[1])
                    size = (max(1, int(target_size[0] * scale)), max(1, int(target_size[1] * scale)))
                else:
                    size = target_size
                thumbnail = ImageOps.fit(image, size, method=Image.Resampling.LANCZOS)
                for quality in ((88, 78, 65) if display else (65, 45, 30)):
                    output = io.BytesIO()
                    thumbnail.save(output, format="JPEG", quality=quality, optimize=True)
                    if output.tell() <= limit:
                        result = output.getvalue()
                        cache.set(cache_key, result, 86400)
                        return result
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        logger.warning("Unable to prepare Now Playing artwork")
    cache.set(cache_key, b"", 60)
    return b""


def push_configured(platform):
    """Whether this instance has the provider configuration for a platform."""
    if platform == PlaybackSurfaceDevice.Platform.IOS:
        return bool(
            settings.NOW_PLAYING_APNS_TEAM_ID and settings.NOW_PLAYING_APNS_KEY_ID
            and settings.NOW_PLAYING_APNS_KEY_FILE and settings.NOW_PLAYING_APNS_BUNDLE_ID
            and settings.NOW_PLAYING_APNS_ENVIRONMENT in {"production", "sandbox"}
        )
    return bool(settings.NOW_PLAYING_FCM_PROJECT_ID and settings.NOW_PLAYING_FCM_CREDENTIALS_FILE)


def set_push_token(device, field, value):
    """Store provider tokens encrypted, including on token rotation."""
    if field not in {"start_token", "activity_token", "fcm_token"}:
        msg = "Unknown push token field"
        raise ValueError(msg)
    setattr(device, field, encrypt(value) if value else "")


def get_push_token(device, field):
    """Return an encrypted token, or an empty value after a secret rotation."""
    value = getattr(device, field)
    if not value:
        return ""
    try:
        return decrypt(value)
    except InvalidToken:
        logger.warning("Now Playing push token cannot be decrypted device=%s", device.pk)
        return ""


def queue_refresh(user_id):
    """Schedule delivery without making playback writes depend on the broker."""
    if not any(push_configured(platform) for platform in ("ios", "android")):
        return
    def enqueue():
        try:
            if not PlaybackSurfaceDevice.objects.filter(user_id=user_id, expires_at__gt=timezone.now()).exists():
                return
            from app.tasks_playback_surface import refresh_playback_surfaces

            refresh_playback_surfaces.delay(user_id)
        except Exception:
            logger.exception("Could not queue Now Playing refresh user=%s", user_id)

    transaction.on_commit(enqueue)


def perform_action(device, action_ref, action):
    """Execute only an action still offered by the selected check-in."""
    lock_key = f"playback-surface-action:{device.user_id}"
    lock = secrets.token_hex(16)
    if not cache.add(lock_key, lock, timeout=30):
        return False
    try:
        surface = selected_surface(device.user)
        if not surface or action not in surface["actions"] or not secrets.compare_digest(
            surface["actionRef"], action_ref,
        ):
            return False
        target = surface["actionTarget"]
        source, media_type, media_id = target["source"], target["media_type"], target["media_id"]
        if action == "pause" and media_type == "game":
            checkin_session.pause(device.user, source, media_type, media_id)
        elif action == "pause":
            checkin.pause(device.user, media_type, media_id, source=source)
        elif action == "finish":
            checkin.finish(device.user, media_type, media_id, source=source)
        elif action == "stop":
            checkin_session.stop(device.user, source, media_type, media_id)
        elif action == "cancel" and checkin_session.supports(media_type):
            checkin_session.cancel(device.user, source, media_type, media_id)
        elif action == "cancel" and "pause" in surface["actions"]:
            checkin.cancel(device.user, media_type, media_id, source=source)
        else:
            checkin_session.cancel(device.user, source, media_type, media_id)
        return True
    finally:
        if cache.get(lock_key) == lock:
            cache.delete(lock_key)


def _hash_payload(payload):
    return digest(json.dumps(payload, sort_keys=True, separators=(",", ":")))


def deliver_device(device_id):
    """Send the latest projection once, serializing concurrent deliveries per device."""
    from app.services.playback_push import PushRejectedError, send_surface

    lock_key = f"playback-surface-delivery:{device_id}"
    lock = secrets.token_hex(16)
    if not cache.add(lock_key, lock, timeout=45):
        return
    try:
        device = PlaybackSurfaceDevice.objects.select_related("user").filter(
            pk=device_id, expires_at__gt=timezone.now(), user__is_active=True,
        ).first()
        if not device or not push_configured(device.platform):
            return
        state = selected_surface(device.user, with_artwork_source=True)
        source = state.pop("_artworkSource", "") if state else ""
        if state and state["sessionId"] == device.dismissed_session:
            return
        if not state and not device.last_session:
            return
        if state and source:
            thumbnail = artwork_thumbnail(source, state.get("artworkKey", ""))
            if thumbnail:
                state["artwork"] = base64.b64encode(thumbnail).decode("ascii")
        now = timezone.now()
        fingerprint = _hash_payload(state)
        semantic = _hash_payload({
            key: value for key, value in (state or {}).items()
            if key not in {"offsetSeconds", "updatedAt", "staleAt"}
        })
        age = (now - device.last_sent_at).total_seconds() if device.last_sent_at else RESEND_INTERVAL
        if fingerprint == device.last_fingerprint and age < RESEND_INTERVAL:
            return
        routine = (
            state and semantic == device.last_semantic and device.last_update_ts
            and abs(state["offsetSeconds"] - (
                device.last_offset + state["updatedAt"] - device.last_update_ts
            )) <= SEEK_TOLERANCE_SECONDS
        )
        if routine and age < PROGRESS_INTERVAL:
            return
        if device.platform == "ios":
            activity_token = get_push_token(device, "activity_token")
            start_token = get_push_token(device, "start_token")
            if activity_token:
                kind, token = ("update" if state else "end"), activity_token
            elif state and start_token and device.os_major >= REMOTE_START_MIN_MAJOR:
                # A start may have succeeded before the activity token arrived.
                if device.start_pending_at and (
                    device.last_session == state["sessionId"]
                    or now - device.start_pending_at < timedelta(minutes=2)
                ):
                    return
                kind, token = "start", start_token
            else:
                return
            # ActivityKit compares whole-second timestamps.
            if device.last_sent_at and int(now.timestamp()) <= int(device.last_sent_at.timestamp()):
                return
        else:
            token = get_push_token(device, "fcm_token")
            if not token:
                return
            kind = "update" if state else "end"
        revision = device.revision + 1
        try:
            send_surface(device, token, kind, state, revision, urgent=not routine)
        except PushRejectedError as exc:
            if exc.invalid_token:
                field = (
                    "activity_token" if device.platform == "ios" and kind != "start"
                    else "start_token" if device.platform == "ios" else "fcm_token"
                )
                updates = {field: ""}
                if field == "activity_token":
                    updates.update(dismissed_session=device.last_session, activity_id="")
                PlaybackSurfaceDevice.objects.filter(pk=device.pk, **{field: getattr(device, field)}).update(**updates)
            logger.warning("Now Playing push rejected device=%s status=%s", device.pk, exc.status)
            return
        except Exception as exc:
            # Provider exceptions can contain URLs or credentials.
            logger.warning("Now Playing push failed device=%s error=%s", device.pk, type(exc).__name__)
            return
        device.revision = revision
        device.last_sent_at = now
        device.last_fingerprint = fingerprint
        device.last_semantic = semantic
        device.last_offset = state["offsetSeconds"] if state else 0
        device.last_update_ts = state["updatedAt"] if state else 0
        device.last_session = state["sessionId"] if state else ""
        if kind == "start":
            device.start_pending_at = now
        elif kind == "end" and device.platform == "ios":
            device.start_pending_at = None
        fields = ["revision", "last_sent_at", "last_fingerprint", "last_semantic",
                  "last_offset", "last_update_ts", "last_session", "start_pending_at"]
        device.save(update_fields=fields)
        if kind == "end" and device.platform == "ios":
            PlaybackSurfaceDevice.objects.filter(pk=device.pk, activity_id=device.activity_id).update(
                activity_id="", activity_token="",
            )
    finally:
        if cache.get(lock_key) == lock:
            cache.delete(lock_key)
