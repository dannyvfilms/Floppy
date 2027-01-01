"""Read a signed-in user's YouTube watch history.

YouTube has no supported API for watch history, so this asks the same internal
endpoint the website uses (``/youtubei/v1/browse`` with ``FEhistory``) with the
cookies of a browser session the user signed in to themselves. Nothing here
solves a challenge or works around a block: those become errors.

Responses hold private account data. Never log them, the cookies or the headers.
See docs/integrations/youtube-history.md.
"""

import datetime
import hashlib
import json
import logging
import re
import secrets
import shlex
import string
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from itertools import pairwise
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo

import requests

from integrations.imports.helpers import ConnectionAuthError, MediaImportError

logger = logging.getLogger(__name__)

ORIGIN = "https://www.youtube.com"
HISTORY_PAGE_URL = f"{ORIGIN}/feed/history?hl=en&gl=US"
BROWSE_URL = f"{ORIGIN}/youtubei/v1/browse?prettyPrint=false"
WATCH_URL = f"{ORIGIN}/watch"
# Tracking links come out of a YouTube page; cookies follow them only here.
TRACKING_HOSTS = frozenset({"s.youtube.com", "www.youtube.com"})
CPN_ALPHABET = string.ascii_letters + string.digits + "-_"
REQUEST_TIMEOUT = 20
# YouTube serves a different, unusable page to clients it does not know.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

# Only what YouTube needs to recognise the session is kept. Anything else pasted
# along with it is dropped before it is stored.
COOKIE_NAMES = frozenset(
    {
        "APISID",
        "HSID",
        "LOGIN_INFO",
        "PREF",
        "SAPISID",
        "SID",
        "SIDCC",
        "SOCS",
        "SSID",
        "VISITOR_INFO1_LIVE",
        "YSC",
        "__Secure-1PAPISID",
        "__Secure-1PSID",
        "__Secure-1PSIDCC",
        "__Secure-1PSIDTS",
        "__Secure-3PAPISID",
        "__Secure-3PSID",
        "__Secure-3PSIDCC",
        "__Secure-3PSIDTS",
    },
)
SID_SCHEMES = (
    ("SAPISIDHASH", ("SAPISID", "__Secure-3PAPISID")),
    ("SAPISID1PHASH", ("__Secure-1PAPISID",)),
    ("SAPISID3PHASH", ("__Secure-3PAPISID",)),
)
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
MONTHS = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)
PICK_REQUEST = (
    "With Network open, reload youtube.com/feed/history signed in. Use Copy as "
    "cURL on the successful youtubei/v1/guide XHR/Fetch request."
)
DATE_LABEL = re.compile(r"^([A-Za-z]{3,9})\.? (\d{1,2})(?:, (\d{4}))?$")


class YouTubeAuthError(ConnectionAuthError):
    """YouTube no longer accepts the saved session."""


class YouTubeRateLimitError(MediaImportError):
    """YouTube is refusing requests for now."""


class YouTubeNetworkError(MediaImportError):
    """YouTube could not be reached."""


class YouTubeFormatError(MediaImportError):
    """YouTube answered with something this reader does not understand."""


SIGNED_OUT = (
    "YouTube signed this session out. Copy a new request as cURL from a private "
    "window and connect again."
)
UNREADABLE = (
    "YouTube returned a page Floppy can't read. It may have changed its history "
    "page; check for a Floppy update."
)


@dataclass
class HistoryEntry:
    """One video in the history, as YouTube lists it."""

    video_id: str
    title: str
    day_label: str
    channel: str = ""
    # 0 and None mean YouTube did not say, never zero.
    length_seconds: int = 0
    percent_watched: int | None = None
    is_short: bool = False
    is_live: bool = False


@dataclass
class HistoryPage:
    """One page of history, newest first."""

    entries: list = field(default_factory=list)
    continuation: str = ""
    unreadable: int = 0


_CURL_ESCAPE = re.compile(
    r"""\\(\\|'|[nrt]|[0-7]{1,3}|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4})""",
)


def _curl_words(command):
    """Read WebKit's ANSI-C quoted words without executing the command."""
    def decode_escape(match):
        escape = match.group(1)
        if escape[0] in "01234567":
            return chr(int(escape, 8))
        if escape[0] in "xu" and len(escape) > 1:
            return chr(int(escape[1:], 16))
        return {"\\": "\\", "'": "'", "n": "\n", "r": "\r", "t": "\t"}[escape]

    def quoted_end(start):
        index = start + 1
        while index < len(command):
            if command[index] == "\\":
                index += 2
            elif command[index] == command[start]:
                return index + 1
            else:
                index += 1
        raise ValueError

    # Scan once so malformed, heavily escaped input cannot trigger regex
    # backtracking. Leave ordinary shell quotes for shlex to interpret.
    words = []
    index = 0
    while index < len(command):
        if command.startswith("$'", index):
            end = quoted_end(index + 1)
            value = _CURL_ESCAPE.sub(decode_escape, command[index + 2 : end - 1])
            words.append(shlex.quote(value))
            index = end
        elif command[index] == "'":
            end = command.find("'", index + 1)
            if end < 0:
                raise ValueError
            words.append(command[index : end + 1])
            index = end + 1
        elif command[index] == '"':
            end = quoted_end(index)
            words.append(command[index:end])
            index = end
        elif command[index] == "\\":
            if command.startswith("\\\r\n", index):
                index += 3
            elif command.startswith("\\\n", index):
                index += 2
            else:
                end = index + 1
                while end < len(command) and command[end] in " \t":
                    end += 1
                flag = end + (2 if command.startswith("--", end) else 1)
                if (
                    (index == 0 or command[index - 1].isspace())
                    and end > index + 1
                    and command.startswith("-", end)
                    and flag < len(command)
                    and command[flag].isascii()
                    and command[flag].isalpha()
                ):
                    # A single-line field can flatten a continuation before a flag.
                    words.append(command[index + 1 : end])
                    index = end
                else:
                    words.append(command[index : index + 2])
                    index += 2
        else:
            words.append(command[index])
            index += 1

    return shlex.split("".join(words))


def _curl_cookie(command):
    """Return the cookie a "Copy as cURL" command sends, or None.

    Split into words as a shell would, which stays quick on any paste.
    """
    try:
        words = _curl_words(command)
    except ValueError:
        msg = f"Floppy couldn't read that cURL command. {PICK_REQUEST}"
        raise MediaImportError(msg) from None
    for flag, word in pairwise(words):
        if flag in ("-b", "--cookie"):
            return word
        if flag in ("-H", "--header") and word.lower().startswith("cookie:"):
            return word[len("cookie:") :]
    return None


def _cookie_text(text):
    """Find the cookie in whatever was copied from the browser."""
    if '^"' in text:  # Windows "Copy as cURL (cmd)" escapes with carets.
        text = re.sub(r"\^(.)", r"\1", text, flags=re.DOTALL)
    if text.lower().startswith(("http://", "https://")):
        msg = f"A link doesn't carry your sign-in. {PICK_REQUEST}"
        raise MediaImportError(msg)
    if text.lower().startswith("curl"):
        found = _curl_cookie(text)
        if found is None:
            msg = f"That cURL copy contains no Cookie header. {PICK_REQUEST}"
            raise MediaImportError(msg)
        return found
    for line in text.splitlines():
        if line.strip().lower().startswith("cookie:"):
            return line.strip()[len("cookie:") :]
    return text


def parse_cookie_header(raw):
    """Return the session cookies in what the user copied.

    @param raw - A "Copy as cURL" command, or a ``Cookie`` header with or
        without the leading ``Cookie:``.
    @returns Allowlisted cookies by name; everything else is discarded.
    @raises MediaImportError when it is not a signed-in YouTube session.
    """
    cookies = {}
    for part in _cookie_text(str(raw or "").strip()).split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name in COOKIE_NAMES and value:
            cookies[name] = value
    if not is_signed_in_cookie_set(cookies):
        msg = f"No YouTube sign-in found in that. {PICK_REQUEST}"
        raise MediaImportError(msg)
    return cookies


def is_signed_in_cookie_set(cookies):
    """Whether the cookies can authenticate a request."""
    return "LOGIN_INFO" in cookies and any(
        name in cookies for _scheme, names in SID_SCHEMES for name in names
    )


def authorization_header(cookies, user_session_id="", timestamp=None):
    """Build the ``SAPISIDHASH`` header the website sends with each request."""
    stamp = str(int(timestamp if timestamp is not None else time.time()))
    parts = []
    for scheme, names in SID_SCHEMES:
        sid = next((cookies[name] for name in names if cookies.get(name)), "")
        if not sid:
            continue
        hashed = [stamp, sid, ORIGIN]
        if user_session_id:
            hashed.insert(0, user_session_id)
        # SHA-1 is YouTube's request signature, not something Floppy relies on.
        digest = hashlib.sha1(" ".join(hashed).encode()).hexdigest()  # noqa: S324
        suffix = "_u" if user_session_id else ""
        parts.append(f"{scheme} {stamp}_{digest}{suffix}")
    return " ".join(parts)


def _config_value(html, key):
    match = re.search(rf'"{key}"\s*:\s*("(?:[^"\\]|\\.)*"|true|false|\d+)', html)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except ValueError:
        return None


class YouTubeHistoryClient:
    """Fetch history pages with one saved session."""

    def __init__(self, cookies, time_zone="UTC", session=None):
        """Keep the cookies in a jar so YouTube's renewals are picked up."""
        self.session = session or requests.Session()
        for name, value in cookies.items():
            self.session.cookies.set(name, value, domain=".youtube.com", secure=True)
        self.time_zone = time_zone
        self.account_key = ""
        self._config = None

    def cookies(self):
        """Return the session cookies as they stand now."""
        return {
            cookie.name: cookie.value
            for cookie in self.session.cookies
            if cookie.name in COOKIE_NAMES
            and cookie.value
            # The dot keeps a lookalike such as notyoutube.com out.
            and f".{cookie.domain.lstrip('.')}".endswith(".youtube.com")
        }

    def _send(self, method, url, *, accept=(HTTPStatus.OK,), **kwargs):
        headers = {
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
            **kwargs.pop("headers", {}),
        }
        try:
            # Redirects are not followed: the cookies stay on youtube.com.
            response = self.session.request(
                method,
                url,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
                **kwargs,
            )
        except requests.RequestException as error:
            logger.warning(
                "YouTube %s %s failed: %s",
                method,
                urlsplit(url).path,
                type(error).__name__,
            )
            msg = "Couldn't reach YouTube. Floppy will try again."
            raise YouTubeNetworkError(msg) from error
        if response.status_code not in accept:
            # Path, status and redirect host only: nothing from the account.
            logger.warning(
                "YouTube %s %s answered %s %s",
                method,
                urlsplit(url).path,
                response.status_code,
                urlsplit(response.headers.get("Location", "")).hostname or "",
            )
            self._check(response)
        return response

    def _check(self, response):
        status = response.status_code
        if HTTPStatus.MULTIPLE_CHOICES <= status < HTTPStatus.BAD_REQUEST:
            target = urlsplit(response.headers.get("Location", ""))
            if target.hostname == "accounts.google.com":
                raise YouTubeAuthError(SIGNED_OUT)
            if "/sorry" in target.path:
                msg = (
                    "YouTube wants a human check, which Floppy does not answer. "
                    "It will wait and try again."
                )
                raise YouTubeRateLimitError(msg)
            if target.hostname == "consent.youtube.com":
                msg = (
                    "YouTube is asking for cookie consent. Accept it in the "
                    "private window, then copy the request again."
                )
                raise YouTubeAuthError(msg)
            raise YouTubeFormatError(UNREADABLE)
        if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
            raise YouTubeAuthError(SIGNED_OUT)
        if status == HTTPStatus.TOO_MANY_REQUESTS:
            msg = "YouTube is limiting requests. Floppy will wait and try again."
            raise YouTubeRateLimitError(msg)
        if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            msg = "YouTube is having trouble. Floppy will try again."
            raise YouTubeNetworkError(msg)
        if status != HTTPStatus.OK:
            raise YouTubeFormatError(UNREADABLE)

    def _load_config(self):
        """Read the client version and account ids the website itself uses."""
        if self._config is not None:
            return self._config
        html = self._send("GET", HISTORY_PAGE_URL).text
        if _config_value(html, "LOGGED_IN") is False:
            logger.warning("YouTube history page says this session is signed out")
            raise YouTubeAuthError(SIGNED_OUT)
        version = _config_value(html, "INNERTUBE_CONTEXT_CLIENT_VERSION") or (
            _config_value(html, "INNERTUBE_CLIENT_VERSION")
        )
        if not version:
            logger.warning("YouTube history page had no client version")
            raise YouTubeFormatError(UNREADABLE)
        datasync = str(_config_value(html, "DATASYNC_ID") or "")
        first, _separator, second = datasync.partition("||")
        user_session = str(
            _config_value(html, "USER_SESSION_ID") or second or first,
        )
        delegated = str(
            _config_value(html, "DELEGATED_SESSION_ID") or (first if second else ""),
        )
        index = _config_value(html, "SESSION_INDEX")
        identity = f"{user_session}|{delegated}"
        # Only a digest is kept, to notice a reconnect with another account.
        self.account_key = (
            hashlib.sha256(identity.encode()).hexdigest()
            if user_session or delegated
            else ""
        )
        self._config = {
            "version": str(version),
            "user_session": user_session,
            "delegated": delegated,
            "index": "0" if index is None else str(index),
        }
        return self._config

    def watch_tracking(self, video_id):
        """Return the watch-reporting links the website gets for one video.

        Fetching the page records nothing; only ``report_watch`` does.
        """
        config = self._load_config()
        headers = {"X-Goog-AuthUser": config["index"]}
        if config["delegated"]:
            headers["X-Goog-PageId"] = config["delegated"]
        html = self._send(
            "GET",
            WATCH_URL,
            params={"v": video_id, "hl": "en", "gl": "US"},
            headers=headers,
        ).text
        return parse_watch_tracking(html)

    def report_watch(self, tracking, watched_seconds=None, start_seconds=0):
        """Tell YouTube a video was watched, which changes the account.

        @param tracking - From ``watch_tracking``.
        @param watched_seconds - Seconds really watched, counted from
            ``start_seconds``. Without it only the history entry is reported,
            never any watch time.
        @returns ``(name, HTTP status)`` for each report sent. A success status
            does not prove YouTube recorded anything.
        """
        config = self._load_config()
        watched = f"{start_seconds + (watched_seconds or 0):.3f}"
        common = {
            "ver": "2",
            "cpn": "".join(secrets.choice(CPN_ALPHABET) for _ in range(16)),
            "cmt": watched,
            # Otherwise the link reports a Shorts feed view.
            "el": "detailpage",
        }
        reports = [("playback", tracking.playback_url, common)]
        if watched_seconds:
            reports.append(
                ("watchtime", tracking.watchtime_url, {**common, "st": f"{start_seconds:.3f}" if start_seconds else "0", "et": watched}),
            )
        headers = {
            "Referer": f"{WATCH_URL}?v={tracking.video_id}",
            "X-Goog-AuthUser": config["index"],
        }
        if config["delegated"]:
            headers["X-Goog-PageId"] = config["delegated"]
        sent = []
        for name, url, extra in reports:
            parts = urlsplit(url)
            query = parse_qs(parts.query)
            query.update({key: [value] for key, value in extra.items()})
            response = self._send(
                "GET",
                parts._replace(query=urlencode(query, doseq=True)).geturl(),
                accept=(HTTPStatus.OK, HTTPStatus.NO_CONTENT),
                headers=headers,
            )
            sent.append((name, response.status_code))
        return sent

    def history_page(self, continuation=""):
        """Return the newest page, or the one a continuation token points at."""
        return parse_history_page(self._browse("FEhistory", continuation))

    def watch_later(self, account_key):
        """Return the complete Watch Later list for the expected YouTube account."""
        self._load_config()
        if not account_key or self.account_key != account_key:
            msg = "The saved session belongs to a different YouTube account."
            raise YouTubeAccountChangedError(msg)
        videos = {}
        seen_tokens = set()
        continuation = ""
        for _ in range(100):
            payload = self._browse("VLWL", continuation)
            entries, continuation = _watch_later_page(payload, bool(continuation))
            for video in entries:
                videos.setdefault(video["id"], video)
            if not continuation:
                return videos
            if continuation in seen_tokens:
                break
            seen_tokens.add(continuation)
        raise YouTubeFormatError(WATCH_LATER_UNREADABLE)

    def _browse(self, browse_id, continuation):
        config = self._load_config()
        now = datetime.datetime.now(ZoneInfo(self.time_zone))
        # The day headings follow this time zone and language.
        body = {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": config["version"],
                    "hl": "en",
                    "gl": "US",
                    "timeZone": self.time_zone,
                    "utcOffsetMinutes": int(now.utcoffset().total_seconds() // 60),
                },
            },
        }
        if continuation:
            body["continuation"] = continuation
        else:
            body["browseId"] = browse_id
        headers = {
            "Authorization": authorization_header(
                self.cookies(),
                config["user_session"],
            ),
            "Content-Type": "application/json",
            "Origin": ORIGIN,
            "X-Origin": ORIGIN,
            "X-Goog-AuthUser": config["index"],
            "X-Youtube-Client-Name": "1",
            "X-Youtube-Client-Version": config["version"],
        }
        if config["delegated"]:
            headers["X-Goog-PageId"] = config["delegated"]
        response = self._send("POST", BROWSE_URL, headers=headers, json=body)
        try:
            return response.json()
        except ValueError as error:
            message = WATCH_LATER_UNREADABLE if browse_id == "VLWL" else UNREADABLE
            raise YouTubeFormatError(message) from error


@dataclass
class WatchTracking:
    """Where one video's watch reports go."""

    video_id: str
    length_seconds: int
    playback_url: str
    watchtime_url: str


def _tracking_url(tracking, key):
    url = str((tracking.get(key) or {}).get("baseUrl") or "")
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in TRACKING_HOSTS:
        return ""
    return url if parts.path.startswith("/api/stats/") else ""


def parse_watch_tracking(html):
    """Read the reporting links out of a watch page.

    @raises YouTubeFormatError when the video has none, such as one that is
        private, removed or behind a check.
    """
    match = re.search(r"ytInitialPlayerResponse\s*=\s*(?=\{)", html)
    try:
        player = json.JSONDecoder().raw_decode(html, match.end())[0] if match else {}
    except ValueError:
        player = {}
    details = player.get("videoDetails") or {}
    tracking = player.get("playbackTracking") or {}
    playback = _tracking_url(tracking, "videostatsPlaybackUrl")
    watchtime = _tracking_url(tracking, "videostatsWatchtimeUrl")
    length = str(details.get("lengthSeconds") or "")
    if not (playback and watchtime and details.get("videoId")):
        status = (player.get("playabilityStatus") or {}).get("status") or "no player"
        msg = f"YouTube offered no watch reporting for this video ({status})."
        raise YouTubeFormatError(msg)
    return WatchTracking(
        video_id=str(details["videoId"]),
        length_seconds=int(length) if length.isdigit() else 0,
        playback_url=playback,
        watchtime_url=watchtime,
    )


WATCH_LATER_UNREADABLE = "YouTube returned an incomplete or unreadable Watch Later playlist."


class YouTubeAccountChangedError(MediaImportError):
    """The cookies no longer identify the expected YouTube account."""


def _watch_later_page(payload, continued):
    """Recognize playlist rows only within the expected list or its continuation."""
    if not isinstance(payload, dict) or payload.get("error") or payload.get("alerts"):
        raise YouTubeFormatError(WATCH_LATER_UNREADABLE)
    if any(
        context.get("loggedOut") is True
        for context in _find_all(payload.get("responseContext"), "mainAppWebResponseContext")
        if isinstance(context, dict)
    ):
        raise YouTubeAuthError(SIGNED_OUT)
    if continued:
        items = [
            action.get("continuationItems")
            for key in ("onResponseReceivedActions", "onResponseReceivedEndpoints", "onResponseReceivedCommands")
            for action in _find_all(payload.get(key), "appendContinuationItemsAction")
            if isinstance(action, dict)
        ]
        legacy = payload.get("continuationContents")
        if isinstance(legacy, dict) and isinstance(legacy.get("playlistVideoListContinuation"), dict):
            renderer = legacy["playlistVideoListContinuation"]
            if renderer.get("continuations"):
                raise YouTubeFormatError(WATCH_LATER_UNREADABLE)
            items.append(renderer.get("contents"))
    else:
        items = [
            renderer.get("contents")
            for renderer in _find_all(payload.get("contents"), "playlistVideoListRenderer")
            if isinstance(renderer, dict)
            and renderer.get("playlistId") == "WL"
            and not renderer.get("continuations")
        ]
    if len(items) != 1 or not isinstance(items[0], list) or (continued and not items[0]):
        raise YouTubeFormatError(WATCH_LATER_UNREADABLE)
    videos = []
    continuation = ""
    for index, item in enumerate(items[0]):
        if not isinstance(item, dict):
            raise YouTubeFormatError(WATCH_LATER_UNREADABLE)
        row = item.get("playlistVideoRenderer")
        if isinstance(row, dict):
            videos.append(_watch_later_video(row))
        elif index == len(items[0]) - 1 and isinstance(item.get("continuationItemRenderer"), dict):
            continuation = _find_first(item["continuationItemRenderer"], "token")
            if not isinstance(continuation, str) or not continuation:
                raise YouTubeFormatError(WATCH_LATER_UNREADABLE)
        else:
            raise YouTubeFormatError(WATCH_LATER_UNREADABLE)
    return videos, continuation


def _watch_later_video(row):
    video_id = row.get("videoId")
    if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise YouTubeFormatError(WATCH_LATER_UNREADABLE)
    byline = row.get("shortBylineText") or {}
    author = _find_first(byline, "browseId")
    duration = str(row.get("lengthSeconds", ""))
    return {
        "id": video_id,
        "title": _text(row.get("title")),
        "author": _text(byline),
        "authorId": author if isinstance(author, str) else "",
        "len": int(duration) if re.fullmatch(r"[0-9]{1,9}", duration) else 0,
    }


def _text(value):
    """Read YouTube's three ways of writing a string."""
    if not isinstance(value, dict):
        return ""
    if isinstance(value.get("content"), str):
        return value["content"].strip()
    if isinstance(value.get("simpleText"), str):
        return value["simpleText"].strip()
    runs = value.get("runs")
    if isinstance(runs, list):
        return "".join(str(run.get("text", "")) for run in runs).strip()
    return ""


def _find_all(node, key):
    """Yield every value stored under ``key``, in page order."""
    if isinstance(node, dict):
        for name, child in node.items():
            if name == key:
                yield child
            else:
                yield from _find_all(child, key)
    elif isinstance(node, list):
        for child in node:
            yield from _find_all(child, key)


def _find_first(node, key):
    return next(_find_all(node, key), None)


def clock_seconds(text):
    """Turn a duration badge (``12:34``, ``1:02:03``) into seconds, else 0."""
    parts = str(text or "").strip().split(":")
    if len(parts) not in (2, 3) or not all(part.isdigit() for part in parts):
        return 0
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds


def _percent(value):
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value) if 0 <= value <= 100 else None  # noqa: PLR2004


def _layout_names(node, found=None):
    """Collect the renderer and view model names used in a response."""
    found = set() if found is None else found
    if isinstance(node, dict):
        for name, child in node.items():
            if name.endswith(("Renderer", "ViewModel")):
                found.add(name)
            _layout_names(child, found)
    elif isinstance(node, list):
        for child in node:
            _layout_names(child, found)
    return found


def _opens_as_short(endpoint):
    """Whether a row links to the Shorts player rather than the watch page."""
    if _find_first(endpoint, "reelWatchEndpoint") is not None:
        return True
    return any(str(url).startswith("/shorts/") for url in _find_all(endpoint, "url"))


def _shows_live_badge(renderer):
    """Whether YouTube marks a row as broadcasting now.

    Read from the badge's style, because its text is translated.
    """
    styles = [badge.get("badgeStyle") for badge in _find_all(renderer, "thumbnailBadgeViewModel")]
    styles += [
        overlay.get("style")
        for overlay in _find_all(renderer, "thumbnailOverlayTimeStatusRenderer")
    ]
    return "THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE" in styles or "LIVE" in styles


def _from_video_renderer(renderer, day_label):
    overlay = _find_first(renderer, "thumbnailOverlayResumePlaybackRenderer") or {}
    return HistoryEntry(
        video_id=str(renderer.get("videoId") or ""),
        title=_text(renderer.get("title")),
        channel=_text(renderer.get("shortBylineText"))
        or _text(renderer.get("ownerText")),
        length_seconds=clock_seconds(_text(renderer.get("lengthText"))),
        percent_watched=_percent(overlay.get("percentDurationWatched")),
        day_label=day_label,
        is_short=_opens_as_short(renderer.get("navigationEndpoint")),
        is_live=_shows_live_badge(renderer),
    )


def _from_lockup(lockup, day_label):
    metadata = _find_first(lockup.get("metadata"), "lockupMetadataViewModel") or {}
    rows = _find_first(metadata.get("metadata"), "metadataRows") or []
    first = ""
    if rows and isinstance(rows[0], dict):
        parts = rows[0].get("metadataParts") or [{}]
        first = _text(parts[0].get("text"))
    # A row without a channel starts with the view count.
    channel = "" if re.search(r"\b(views|watching)$", first) else first
    image = lockup.get("contentImage")
    length = 0
    for badge in _find_all(image, "thumbnailBadgeViewModel"):
        length = clock_seconds(badge.get("text")) or length
    bar = _find_first(image, "thumbnailOverlayProgressBarViewModel") or {}
    return HistoryEntry(
        video_id=str(lockup.get("contentId") or ""),
        title=_text(metadata.get("title")),
        channel=channel,
        length_seconds=length,
        percent_watched=_percent(bar.get("startPercent")),
        day_label=day_label,
        is_short=_opens_as_short(lockup.get("rendererContext")),
        is_live=_shows_live_badge(image),
    )


def _from_short(item, day_label):
    """Read a Short, which carries only an id and a title."""
    endpoint = _find_first(item.get("onTap"), "reelWatchEndpoint") or {}
    overlay = item.get("overlayMetadata") or {}
    return HistoryEntry(
        video_id=str(item.get("videoId") or endpoint.get("videoId") or ""),
        title=_text(item.get("headline")) or _text(overlay.get("primaryText")),
        day_label=day_label,
        is_short=True,
    )


def _read_items(node, day_label, page):
    """Collect the videos under one day heading."""
    if isinstance(node, list):
        for child in node:
            _read_items(child, day_label, page)
        return
    if not isinstance(node, dict):
        return
    for name, child in node.items():
        entry = None
        if name == "videoRenderer":
            entry = _from_video_renderer(child, day_label)
        elif name == "lockupViewModel":
            if child.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO":
                continue
            entry = _from_lockup(child, day_label)
        elif name in ("shortsLockupViewModel", "reelItemRenderer"):
            entry = _from_short(child, day_label)
        else:
            _read_items(child, day_label, page)
            continue
        if VIDEO_ID.match(entry.video_id) and entry.title:
            page.entries.append(entry)
        else:
            page.unreadable += 1


def parse_history_page(payload):
    """Turn one browse response into videos with their day headings.

    @param payload - Decoded JSON from ``/youtubei/v1/browse``.
    @returns HistoryPage.
    @raises YouTubeAuthError for a signed-out answer, YouTubeFormatError for
        anything that is not recognisably a history page.
    """
    if not isinstance(payload, dict):
        raise YouTubeFormatError(UNREADABLE)
    context = payload.get("responseContext") or {}
    if (context.get("mainAppWebResponseContext") or {}).get("loggedOut"):
        logger.warning("YouTube history response says this session is signed out")
        raise YouTubeAuthError(SIGNED_OUT)
    page = HistoryPage()
    sections = list(_find_all(payload, "itemSectionRenderer"))
    for command in _find_all(payload, "continuationItemRenderer"):
        token = _find_first(command, "token")
        if isinstance(token, str):
            page.continuation = token
    for section in sections:
        header = _find_first(section.get("header"), "itemSectionHeaderRenderer") or {}
        _read_items(section.get("contents"), _text(header.get("title")), page)

    # An empty or paused history says so in a message; silence is a new layout.
    explained = _find_first(payload, "messageRenderer") is not None
    empty = not page.entries and not explained
    if empty and (page.unreadable or not page.continuation):
        # Layout names only, never their contents, to see what changed.
        logger.warning(
            "YouTube history layout not understood: sections=%s unreadable=%s "
            "layout=%s",
            len(sections),
            page.unreadable,
            ",".join(sorted(_layout_names(payload)))[:1500],
        )
        raise YouTubeFormatError(UNREADABLE)
    return page


def parse_day_label(label, today):
    """Return the date a history heading stands for, or None.

    YouTube writes ``Today``, ``Yesterday``, a weekday for the past week, then
    ``Mar 5`` or ``Mar 5, 2025``. An unknown heading is never guessed at.
    """
    text = " ".join(str(label or "").split())
    lower = text.lower()
    if lower == "today":
        return today
    if lower == "yesterday":
        return today - datetime.timedelta(days=1)
    if lower in WEEKDAYS:
        back = (today.weekday() - WEEKDAYS.index(lower)) % 7 or 7
        return today - datetime.timedelta(days=back)
    match = DATE_LABEL.match(text)
    if not match or match.group(1)[:3].lower() not in MONTHS:
        return None
    month = MONTHS.index(match.group(1)[:3].lower()) + 1
    day = int(match.group(2))
    if match.group(3):
        try:
            return datetime.date(int(match.group(3)), month, day)
        except ValueError:
            return None
    # No year means the latest such date that has happened (leap days included).
    for year in range(today.year, today.year - 8, -1):
        try:
            found = datetime.date(year, month, day)
        except ValueError:
            continue
        if found <= today:
            return found
    return None
