"""Interactive requests go ahead of deferrable and background work."""

import socket
import tempfile
import threading
from types import SimpleNamespace
from unittest import mock

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from app import request_lanes
from config.celery import _let_requests_go_first

ROW = "/api/v1/home/row/7/"
CHECKIN = "/checkin/igdb/game/1"


class LaneTests(SimpleTestCase):
    """Drive the middleware with real locks and real threads."""

    def setUp(self):
        """Keep the activity locks private to this test."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        override = override_settings(
            REQUEST_PRIORITY_ENABLED=True,
            REQUEST_PRIORITY_DIR=directory.name,
            REQUEST_PAGE_LANE_SLOTS=1,
            REQUEST_FEED_LANE_SLOTS=1,
            RUNTIME_GUNICORN_THREADS=2,
            REQUEST_LANE_MAX_WAIT_SECONDS=5,
        )
        override.enable()
        self.addCleanup(override.disable)
        self.factory = RequestFactory()
        self.release = threading.Event()
        self.entered = []
        self.middleware = request_lanes.RequestPriorityMiddleware(self._view)
        self.threads = []
        self.addCleanup(self._finish)

    def _view(self, request):
        self.entered.append(request.path)
        if request.GET.get("block"):
            self.release.wait(5)
        return HttpResponse("ok")

    def _start(self, request):
        result = []
        thread = threading.Thread(
            target=lambda: result.append(self.middleware(request)),
        )
        thread.start()
        self.threads.append(thread)
        return thread, result

    def _finish(self):
        self.release.set()
        for thread in self.threads:
            thread.join(5)

    def _wait_for_entries(self, count):
        for _ in range(100):
            if len(self.entered) >= count:
                return
            threading.Event().wait(0.02)
        self.fail(f"expected {count} requests to start, saw {self.entered}")

    def test_lanes_cover_deferrable_reads_only(self):
        """Home rows and feeds wait in their lanes; writes are never held."""
        self.assertEqual(request_lanes.lane_for("GET", ROW), request_lanes.PAGE)
        self.assertEqual(
            request_lanes.lane_for("GET", "/calendar/download/abc"),
            request_lanes.FEED,
        )
        self.assertEqual(
            request_lanes.lane_for("GET", "/details/igdb/game/1/x"),
            request_lanes.READ,
        )
        self.assertIsNone(request_lanes.lane_for("POST", CHECKIN))
        self.assertIsNone(request_lanes.lane_for("POST", f"{ROW}sort/"))

    def test_write_runs_while_a_full_lane_queues(self):
        """A Check-in does not wait behind Home rows that are already queued."""
        self._start(self.factory.get(ROW, {"block": 1}))
        self._wait_for_entries(1)
        queued, _ = self._start(self.factory.get(ROW))

        response = self.middleware(self.factory.post(CHECKIN))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.entered, [ROW, CHECKIN])
        self.assertTrue(queued.is_alive())

    def test_deferred_read_waits_for_a_running_write(self):
        """A Home row does not start while a write is using the disk."""
        self._start(self.factory.post(f"{CHECKIN}?block=1"))
        self._wait_for_entries(1)
        row, _ = self._start(self.factory.get(ROW))
        row.join(0.3)
        self.assertEqual(len(self.entered), 1)

        self.release.set()
        row.join(5)
        self.assertEqual(self.entered[-1], ROW)

    def test_abandoned_request_is_dropped_without_running(self):
        """A queued request whose client left is never computed."""
        self._start(self.factory.get(ROW, {"block": 1}))
        self._wait_for_entries(1)
        server, client = socket.socketpair()
        self.addCleanup(server.close)
        client.close()

        response = self.middleware(
            self.factory.get(ROW, **{"gunicorn.socket": server}),
        )

        self.assertEqual(response.status_code, request_lanes.CLIENT_CLOSED_REQUEST)
        self.assertEqual(len(self.entered), 1)

    def test_open_connection_is_not_reported_as_gone(self):
        """A client that is still waiting is left alone."""
        server, client = socket.socketpair()
        self.addCleanup(server.close)
        self.addCleanup(client.close)
        request = self.factory.get(ROW, **{"gunicorn.socket": server})

        self.assertFalse(request_lanes.client_gone(request))

    def test_foreground_marker_follows_requests_but_not_feed_polls(self):
        """Background work pauses for people, not for a calendar app."""
        seen = {}
        middleware = request_lanes.RequestPriorityMiddleware(
            lambda request: seen.__setitem__(
                request.path,
                request_lanes.busy("foreground"),
            )
            or HttpResponse(),
        )
        for path in (ROW, "/calendar/download/abc", "/details/x"):
            middleware(self.factory.get(path))

        self.assertEqual(
            seen,
            {ROW: True, "/calendar/download/abc": False, "/details/x": True},
        )
        self.assertFalse(request_lanes.busy("foreground"))

    def test_wait_for_quiet_is_bounded(self):
        """A server that is never idle still lets background work run."""
        with request_lanes.holding("foreground"):
            waited = request_lanes.wait_for_quiet(0.2)

        self.assertGreaterEqual(waited, 0.2)
        self.assertLess(waited, 2)
        self.assertLess(request_lanes.wait_for_quiet(5), 1)


class CeleryYieldTests(SimpleTestCase):
    """Only queued background tasks wait for requests."""

    def _task(self, **request):
        return SimpleNamespace(request=SimpleNamespace(**request))

    def test_background_task_waits(self):
        """A task from the default queue pauses first."""
        with mock.patch.object(request_lanes, "wait_for_quiet") as wait:
            _let_requests_go_first(
                task=self._task(is_eager=False, delivery_info={"routing_key": "celery"}),
            )

        wait.assert_called_once()

    def test_interactive_and_eager_tasks_do_not_wait(self):
        """Waiting here would delay a page, or wait on the caller itself."""
        with mock.patch.object(request_lanes, "wait_for_quiet") as wait:
            _let_requests_go_first(
                task=self._task(
                    is_eager=False,
                    delivery_info={"routing_key": "interactive"},
                ),
            )
            _let_requests_go_first(
                task=self._task(is_eager=True, delivery_info=None),
            )

        wait.assert_not_called()
