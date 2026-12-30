"""A browser-test live server that handles one request at a time.

The test database is SQLite in memory, so Django hands the live server the
test thread's single connection. Its default threaded server then runs
overlapping browser requests (a page plus its htmx, manifest or service
worker fetches) on that one connection at once, and SQLite answers with
"bad parameter or other API misuse": a random 500 that failed a different
Playwright test on each CI run. Serving requests one at a time removes the
overlap; Django closes each connection after the response when the server
is not threaded, so the browser cannot hold it open.
"""

import threading

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.servers.basehttp import ServerHandler, WSGIServer
from django.test.testcases import LiveServerThread, QuietWSGIRequestHandler


class SerialRequestHandler(QuietWSGIRequestHandler):
    """Request handler that drops a connection left idle."""

    # Chromium opens spare connections it may never send a request on; a server
    # that handles one connection at a time would wait on such a socket forever.
    timeout = 0.5

    def handle_one_request(self):
        try:
            self.raw_requestline = self.rfile.readline(65537)
            if not self.raw_requestline:
                self.close_connection = True
                return
            if len(self.raw_requestline) > 65536:
                self.requestline = ""
                self.request_version = ""
                self.command = ""
                self.send_error(414)
                return
            if not self.parse_request():
                return
            with self.server.request_lock:
                handler = ServerHandler(
                    self.rfile, self.wfile, self.get_stderr(), self.get_environ()
                )
                handler.request_handler = self
                handler.run(self.server.get_app())
        except TimeoutError:
            self.close_connection = True


class SerialWSGIServer(WSGIServer):
    """WSGIServer exposing a lock held while a WSGI request executes."""

    def __init__(self, *args, **kwargs):
        """Initialize the server with a lock shared with teardown."""
        self.request_lock = threading.Lock()
        super().__init__(*args, **kwargs)


class SerialLiveServerThread(LiveServerThread):
    """Live server thread whose server is not threaded."""

    def _create_server(self, connections_override=None):
        # run() has already pointed this thread at the shared connections, and
        # every request is handled on this thread.
        return SerialWSGIServer(
            (self.host, self.port),
            SerialRequestHandler,
            allow_reuse_address=False,
        )


class SerialStaticLiveServerTestCase(StaticLiveServerTestCase):
    """StaticLiveServerTestCase that serves one request at a time."""

    server_thread_class = SerialLiveServerThread

    # Django's default, "localhost", also resolves to ::1, where nothing
    # listens. Chromium tries ::1 first, and when the system picks the server's
    # own port number as the source port, that socket connects to itself: the
    # browser reads its request back as the reply, and a random script or
    # stylesheet fails with ERR_INVALID_HTTP_RESPONSE.
    host = "127.0.0.1"

    def _post_teardown(self):
        httpd = getattr(getattr(self, "server_thread", None), "httpd", None)
        if httpd is None:
            super()._post_teardown()
            return
        with httpd.request_lock:
            super()._post_teardown()
