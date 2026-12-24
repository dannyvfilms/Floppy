import http.client
import socket
import threading
from unittest.mock import patch

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import SimpleTestCase

from app.tests.live_server import (
    SerialRequestHandler,
    SerialStaticLiveServerTestCase,
    SerialWSGIServer,
)


class SerialLiveServerAddressTests(SimpleTestCase):
    def test_browsers_only_dial_the_address_the_server_listens_on(self):
        """An address with no listener lets a browser socket connect to itself."""
        host = SerialStaticLiveServerTestCase.host
        server = SerialWSGIServer(
            (host, 0), SerialRequestHandler, allow_reuse_address=False
        )
        self.addCleanup(server.server_close)
        address, port = server.server_address
        dialled = {info[4][0] for info in socket.getaddrinfo(host, port)}
        self.assertEqual(dialled, {address})


class SerialLiveServerTeardownLockTests(SimpleTestCase):
    def test_post_teardown_waits_for_active_wsgi_request_to_close(self):
        in_request = threading.Event()
        release_request = threading.Event()
        teardown_started = threading.Event()
        teardown_finished = threading.Event()
        order = []

        class ClosingBody:
            def __iter__(self):
                yield b"ok"

            def close(self):
                order.append("request_closed")

        def slow_app(_environ, start_response):
            in_request.set()
            release_request.wait(timeout=5)
            start_response(
                "200 OK",
                [("Content-Type", "text/plain"), ("Content-Length", "2")],
            )
            return ClosingBody()

        server = SerialWSGIServer(
            ("127.0.0.1", 0),
            SerialRequestHandler,
            allow_reuse_address=False,
        )
        server.set_app(slow_app)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            port = server.server_address[1]
            response_body = []

            def send_request():
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request("GET", "/")
                    response_body.append(conn.getresponse().read())
                finally:
                    conn.close()

            client_thread = threading.Thread(target=send_request)
            client_thread.start()
            self.assertTrue(in_request.wait(timeout=5))

            fake_case = SerialStaticLiveServerTestCase.__new__(
                SerialStaticLiveServerTestCase
            )
            fake_case.server_thread = type("ServerThread", (), {"httpd": server})()

            def fake_post_teardown(_self):
                teardown_started.set()
                order.append("teardown")

            def run_teardown():
                with patch.object(
                    StaticLiveServerTestCase,
                    "_post_teardown",
                    fake_post_teardown,
                ):
                    fake_case._post_teardown()
                teardown_finished.set()

            teardown_thread = threading.Thread(target=run_teardown)
            teardown_thread.start()

            self.assertFalse(teardown_started.wait(timeout=0.05))
            release_request.set()

            self.assertTrue(teardown_finished.wait(timeout=5))
            client_thread.join(timeout=5)
            self.assertEqual(response_body, [b"ok"])
            self.assertEqual(order, ["request_closed", "teardown"])
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=5)
