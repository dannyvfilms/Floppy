"""APNs ActivityKit and FCM HTTP v1 delivery for Now Playing."""

import json
import time
from http import HTTPStatus
from pathlib import Path

import httpx
import jwt
import requests
from django.conf import settings
from google.auth.transport.requests import Request
from google.oauth2 import service_account

PUSH_TOKEN_OPTIONS_MIN_OS = 18
MAX_PUSH_STATE_BYTES = 3500


class PushRejectedError(Exception):
    """A provider rejected a request without exposing its token."""

    def __init__(self, status, *, invalid_token=False):
        """Retain the response status without retaining provider secrets."""
        super().__init__(f"Push provider returned {status}")
        self.status = status
        self.invalid_token = invalid_token


def _empty_state():
    return {
        "sessionId": "", "title": "", "episode": "", "offsetSeconds": 0,
        "durationSeconds": 0, "updatedAt": 0, "staleAt": 0, "actions": [],
        "actionRef": "", "source": "", "mediaType": "", "mediaId": "", "href": "",
    }


def activity_payload(device_id, kind, state, revision, *, now=None, os_major=0):
    """Build a WidgetKit-compatible payload without placing credentials in it."""
    timestamp = int(time.time() if now is None else now)
    content = state or _empty_state()
    aps = {"timestamp": timestamp, "event": kind, "content-state": content}
    if kind == "start":
        aps.update({
            "attributes-type": "PlaybackSurfaceAttributes",
            "attributes": {"deviceId": str(device_id)},
            "alert": {"title": "Now Playing", "body": "Playback is in progress"},
        })
        if os_major >= PUSH_TOKEN_OPTIONS_MIN_OS:
            aps["input-push-token"] = 1
    if kind == "end":
        aps["dismissal-date"] = timestamp
    elif state:
        aps["stale-date"] = state["staleAt"]
    return {"aps": aps}


def _send_apns(device, token, kind, state, revision, *, urgent):
    key = Path(settings.NOW_PLAYING_APNS_KEY_FILE).read_text(encoding="utf-8")
    provider = jwt.encode(
        {"iss": settings.NOW_PLAYING_APNS_TEAM_ID, "iat": int(time.time())},
        key, algorithm="ES256", headers={"kid": settings.NOW_PLAYING_APNS_KEY_ID},
    )
    host = "api.sandbox.push.apple.com" if settings.NOW_PLAYING_APNS_ENVIRONMENT == "sandbox" else "api.push.apple.com"
    headers = {
        "authorization": f"bearer {provider}",
        "apns-push-type": "liveactivity",
        "apns-topic": f"{settings.NOW_PLAYING_APNS_BUNDLE_ID}.push-type.liveactivity",
        "apns-priority": "10" if urgent or kind != "update" else "5",
        "apns-expiration": str(state["staleAt"] if state else int(time.time()) + 60),
    }
    with httpx.Client(http2=True, timeout=8) as client:
        response = client.post(
            f"https://{host}/3/device/{token}", headers=headers,
            json=activity_payload(device.pk, kind, state, revision, os_major=device.os_major),
        )
    if response.status_code != HTTPStatus.OK:
        try:
            reason = response.json().get("reason")
        except ValueError:
            reason = ""
        raise PushRejectedError(response.status_code, invalid_token=reason in {
            "BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic",
        })


def _send_fcm(device, token, kind, state, revision, *, urgent):
    credentials = service_account.Credentials.from_service_account_file(
        settings.NOW_PLAYING_FCM_CREDENTIALS_FILE,
        scopes=["https://www.googleapis.com/auth/firebase.messaging"],
    )
    credentials.refresh(Request())
    data = {
        "kind": "end" if kind == "end" else "update",
        "deviceId": str(device.pk), "revision": str(revision),
        "state": json.dumps(state, separators=(",", ":"), ensure_ascii=False),
    }
    response = requests.post(
        f"https://fcm.googleapis.com/v1/projects/{settings.NOW_PLAYING_FCM_PROJECT_ID}/messages:send",
        headers={"Authorization": f"Bearer {credentials.token}"},
        json={"message": {
            "token": token, "data": data,
            "android": {"priority": "high" if urgent else "normal", "ttl": "60s"},
        }},
        timeout=8,
    )
    if not response.ok:
        try:
            details = response.json().get("error", {}).get("details", [])
        except ValueError:
            details = []
        invalid = any(detail.get("errorCode") == "UNREGISTERED" for detail in details)
        raise PushRejectedError(response.status_code, invalid_token=invalid)


def send_surface(device, token, kind, state, revision, *, urgent):
    """Deliver a single latest-state message using the configured provider."""
    if state:
        # Action targets remain on the server. Keep both providers' payloads below 4 KB.
        state = {key: value for key, value in state.items() if key != "actionTarget"}
        if len(json.dumps(state, ensure_ascii=False).encode()) > MAX_PUSH_STATE_BYTES:
            state.pop("artwork", None)
        if len(json.dumps(state, ensure_ascii=False).encode()) > MAX_PUSH_STATE_BYTES:
            state.update(title=state["title"][:120], episode=state["episode"][:120], href="")
    if device.platform == "ios":
        _send_apns(device, token, kind, state, revision, urgent=urgent)
    else:
        _send_fcm(device, token, kind, state, revision, urgent=urgent)
