"""Keep requests a person is waiting on ahead of work that can wait.

Gunicorn has a few threads per worker and no notion of priority: Home rows the
user has already left, and a calendar app polling its feed, can hold every one
of them while a Check-in waits for a turn (30 s on a cold spinning disk).

Three things separate them:

* **Lanes.** Deferred reads (Home rows) and polled feeds run only a few at a
  time per worker; the rest wait without touching the database. Other reads are
  capped at the thread budget of the host, and writes are never held, so a
  Check-in or a rating always has a thread.
* **Abandonment.** A waiting request whose client has gone is dropped instead of
  computed for nobody.
* **Foreground marker.** Every request that is not a polled feed holds a shared
  file lock while it runs, so background work (the cache warmer, background
  Celery tasks) can pause. The kernel releases the lock if a process dies, so
  the marker cannot get stuck.

See docs/architecture/request-priority.md.
"""

import contextlib
import os
import re
import select
import socket
import tempfile
import threading
import time
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse

from app import request_timing

try:
    import fcntl
except ImportError:  # pragma: no cover - not a POSIX host
    fcntl = None

PAGE = "page"
FEED = "feed"
READ = "read"

# Read-only requests that can wait. Every other read shares the READ lane, which
# is as wide as the host's thread budget; writes are never held.
LANE_PATTERNS = (
    (PAGE, re.compile(r"^/api/v1/home/row/\d+/?$")),
    (FEED, re.compile(r"^/calendar/download/")),
    (FEED, re.compile(r"^/list/[^/]+/(rss|json)/?$")),
)
IGNORED_PATHS = ("/health", "/static/", "/serviceworker.js")
SAFE_METHODS = ("GET", "HEAD", "OPTIONS", "PROPFIND")
POLL_SECONDS = 0.05
CLIENT_CLOSED_REQUEST = 499


def lane_for(method, path):
    """Return the lane a request waits in, or None for a write (never held)."""
    if method not in SAFE_METHODS:
        return None
    for lane, pattern in LANE_PATTERNS:
        if pattern.match(path):
            return lane
    return READ


def _marker_path(name):
    directory = Path(settings.REQUEST_PRIORITY_DIR or tempfile.gettempdir())
    return directory / f"floppy-{name}.lock"


@contextlib.contextmanager
def holding(name):
    """Mark ``name`` activity as running, across every process on this host."""
    if fcntl is None:
        yield
        return
    try:
        descriptor = os.open(_marker_path(name), os.O_RDWR | os.O_CREAT, 0o666)
    except OSError:  # an unwritable directory must not fail the request
        yield
        return
    try:
        # A probe holds the exclusive lock for microseconds; do not wait on it.
        with contextlib.suppress(OSError):
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def busy(name):
    """Return whether any process is currently ``holding(name)``."""
    if fcntl is None:
        return False
    try:
        descriptor = os.open(_marker_path(name), os.O_RDWR | os.O_CREAT, 0o666)
    except OSError:
        return False
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(descriptor)
    return False


def wait_for_quiet(max_seconds, name="foreground"):
    """Pause background work while requests run; give up after ``max_seconds``.

    Returns the seconds waited. The bound is what keeps a busy server from
    starving background work forever.
    """
    started = time.monotonic()
    while time.monotonic() - started < max_seconds and busy(name):
        time.sleep(POLL_SECONDS)
    return time.monotonic() - started


def client_gone(request):
    """Return whether the connection behind a request has been closed.

    Nginx closes its upstream connection when the browser gives up, and
    Gunicorn exposes that socket. Other servers: assume the client is there.
    """
    connection = request.META.get("gunicorn.socket")
    if connection is None:
        return False
    try:
        readable, _, _ = select.select([connection], [], [], 0)
        return bool(readable) and connection.recv(1, socket.MSG_PEEK) == b""
    except (BlockingIOError, InterruptedError):
        return False
    except (OSError, ValueError):
        return True


class RequestPriorityMiddleware:
    """Hold deferrable requests back while the rest of the app runs freely."""

    def __init__(self, get_response):
        """Create one semaphore per lane for this worker process."""
        self.get_response = get_response
        self.lanes = {
            PAGE: threading.BoundedSemaphore(settings.REQUEST_PAGE_LANE_SLOTS),
            FEED: threading.BoundedSemaphore(settings.REQUEST_FEED_LANE_SLOTS),
            READ: threading.BoundedSemaphore(settings.RUNTIME_GUNICORN_THREADS),
        }

    def __call__(self, request):
        """Run the request now, or after its lane has room."""
        path = request.path_info
        if not settings.REQUEST_PRIORITY_ENABLED or path.startswith(IGNORED_PATHS):
            return self.get_response(request)

        lane = lane_for(request.method, path)
        if lane is None:
            with holding("foreground"), holding("write"):
                return self.get_response(request)

        deadline = time.monotonic() + settings.REQUEST_LANE_MAX_WAIT_SECONDS
        with request_timing.boundary("lane"):
            acquired = self._acquire(request, lane, deadline)
        if acquired is None:
            return HttpResponse(status=CLIENT_CLOSED_REQUEST)
        try:
            # A feed poll is not a person waiting, so it does not pause
            # background work.
            marker = contextlib.nullcontext() if lane == FEED else holding("foreground")
            with marker:
                return self.get_response(request)
        finally:
            if acquired:
                self.lanes[lane].release()

    def _acquire(self, request, lane, deadline):
        """Wait for a slot; deferrable lanes also let a running write go first.

        Returns True with a slot held, False when the wait ran out (run anyway:
        a late answer beats none), or None when the client has gone.
        """
        slots = self.lanes[lane]
        while True:
            blocked_by_write = lane != READ and busy("write")
            if not blocked_by_write and slots.acquire(blocking=False):
                return True
            if client_gone(request):
                return None
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_SECONDS)
