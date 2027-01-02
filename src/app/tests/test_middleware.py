import time
from unittest.mock import MagicMock, patch

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.middleware import AuthenticationMiddleware
from django.contrib.sessions.backends.cached_db import SessionStore
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import OperationalError
from django.http import HttpResponse
from django.middleware.csrf import _mask_cipher_secret
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from app.db_retry import is_contention_error
from app.middleware import (
    AutoLoginMiddleware,
    DatabaseRetryMiddleware,
    PageEtagMiddleware,
    SessionInterruptedMiddleware,
    page_etag,
)

UserModel = get_user_model()


class DatabaseContentionMiddlewareTest(TestCase):
    def setUp(self):
        self.middleware = DatabaseRetryMiddleware(lambda _request: HttpResponse("ok"))
        self.factory = RequestFactory()

    def test_htmx_get_receives_retry_signal_without_error_page(self):
        request = self.factory.get(
            "/track_modal/tmdb/tv/1396?instance_id=7", HTTP_HX_REQUEST="true"
        )
        response = self.middleware.process_exception(
            request, OperationalError("database is locked")
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["X-Floppy-Transient-DB"], "contention")
        self.assertEqual(response.content, b"")

    def test_page_get_retries_automatically(self):
        request = self.factory.get("/medialist/tv?page=2")
        response = self.middleware.process_exception(
            request, OperationalError("database is locked")
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["X-Floppy-Transient-DB"], "contention")
        self.assertIn(b"location.replace(location.href)", response.content)
        self.assertNotIn(b"Service Unavailable", response.content)

    def test_lock_error_ends_in_automatic_page_reload(self):
        # Django hands a view's exception to process_exception; the page's own
        # reload does the retrying, so the view is never run a second time.
        response = self.middleware.process_exception(
            self.factory.get("/medialist/tv"), OperationalError("database is locked")
        )
        self.assertEqual(response["X-Floppy-Transient-DB"], "contention")

    def test_post_does_not_receive_automatic_retry(self):
        request = self.factory.post("/media_save")
        response = self.middleware.process_exception(
            request, OperationalError("database is locked")
        )
        self.assertNotIn("X-Floppy-Transient-DB", response)

    def test_postgres_transaction_conflicts_are_transient(self):
        for state in ("40P01", "40001", "55P03"):
            with self.subTest(state=state):
                error = OperationalError("transaction conflict")
                cause = Exception("postgres conflict")
                cause.sqlstate = state
                error.__cause__ = cause
                self.assertTrue(is_contention_error(error))
        self.assertFalse(is_contention_error(OperationalError("disk I/O error")))


class AutoLoginMiddlewareTest(TestCase):
    """Test cases for AutoLoginMiddleware."""

    def setUp(self):
        """Create test users."""
        self.factory = RequestFactory()
        self.existing_active_user = UserModel.objects.create_user(
            username="active_user",
            password="active_user_password",
            is_active=True,
        )
        self.existing_inactive_user = UserModel.objects.create_user(
            username="inactive_user",
            password="inactive_user_password",
            is_active=False,
        )

    def get_request(self):
        """Return a request with session and user middleware applied."""
        request = self.factory.get("/")
        SessionMiddleware(lambda _request: None).process_request(request)
        AuthenticationMiddleware(lambda _request: None).process_request(request)
        return request

    def run_middleware(self, request):
        """Run auto-login middleware against the request."""
        middleware = AutoLoginMiddleware(lambda _request: None)
        middleware(request)

    @override_settings(FLOPPY_AUTO_LOGIN_USERNAME=None)
    def test_env_var_unset(self):
        """Test that no auto-login occurs when FLOPPY_AUTO_LOGIN_USERNAME is unset."""
        request = self.get_request()

        self.run_middleware(request)

        self.assertFalse(request.user.is_authenticated)

    @override_settings(FLOPPY_AUTO_LOGIN_USERNAME="active_user")
    def test_existing_active_user(self):
        """Test that auto-login works with an existing active user."""
        request = self.get_request()

        self.run_middleware(request)

        self.assertTrue(request.user.is_authenticated)
        self.assertEqual(request.user, self.existing_active_user)

    @override_settings(FLOPPY_AUTO_LOGIN_USERNAME="missing_user")
    def test_missing_user(self):
        """Test that no auto-login occurs with a missing user."""
        request = self.get_request()

        self.run_middleware(request)

        self.assertFalse(request.user.is_authenticated)

    @override_settings(FLOPPY_AUTO_LOGIN_USERNAME="inactive_user")
    def test_inactive_user(self):
        """Test that no auto-login occurs with an inactive user."""
        request = self.get_request()

        self.run_middleware(request)

        self.assertFalse(request.user.is_authenticated)


class HtmxAuthRedirectMiddlewareTest(TestCase):
    """Test cases for HtmxAuthRedirectMiddleware (#386)."""

    def setUp(self):
        """Use a logged-out client against a login-required fragment."""
        self.client = Client()
        self.url = reverse("active_playback_fragment")

    def test_htmx_request_gets_hx_redirect(self):
        """An htmx request must get 204 + HX-Redirect, not a followable 302.

        Following the 302 returns the whole login page with a 200, which htmx
        would happily swap into the fragment slot that made the request.
        """
        response = self.client.get(self.url, HTTP_HX_REQUEST="true")

        self.assertEqual(response.status_code, 204)
        self.assertIn(
            reverse("account_login"),
            response.headers["HX-Redirect"],
        )
        self.assertEqual(response.content, b"")

    def test_plain_request_still_redirects(self):
        """A non-htmx request keeps the normal 302 to the login page."""
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("HX-Redirect", response.headers)
        self.assertIn(reverse("account_login"), response.headers["Location"])

    def test_non_login_redirect_is_untouched(self):
        """Redirects that aren't to the login page pass through unchanged."""
        user = UserModel.objects.create_user(
            username="htmx_user",
            password="htmx_user_password",
        )
        self.client.force_login(user)

        response = self.client.get(self.url, HTTP_HX_REQUEST="true")

        self.assertNotEqual(response.status_code, 204)


class SessionInterruptedMiddlewareTest(TestCase):
    """A session row deleted mid-request must redirect, not 400 (#622)."""

    def setUp(self):
        """Use a request factory to drive the middleware directly."""
        self.factory = RequestFactory()

    def test_session_interrupted_redirects_instead_of_500(self):
        """A stale tab's session race is recovered instead of propagating."""

        def get_response(_request):
            raise SessionInterrupted("The request's session was deleted.")

        middleware = SessionInterruptedMiddleware(get_response)
        request = self.factory.post("/import/simkl-oauth")

        response = middleware(request)

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            reverse(django_settings.LOGIN_REDIRECT_URL),
            response.headers["Location"],
        )

    @override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cached_db")
    def test_cached_db_session_save_race_redirects_without_logging_secret(self):
        """The real session middleware save path is recovered safely."""

        def view(request):
            request.session["oauth_state"] = "super-secret-state"
            return HttpResponse("ok")

        request = self.factory.post("/import/simkl-oauth")
        session_middleware = SessionMiddleware(view)

        middleware = SessionInterruptedMiddleware(session_middleware)
        with (
            patch.object(
                SessionStore,
                "save",
                side_effect=SessionInterrupted(
                    "The request's session was deleted before the request completed."
                ),
            ),
            self.assertLogs("app.middleware", level="WARNING") as logs,
        ):
            response = middleware(request)

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse(django_settings.LOGIN_REDIRECT_URL), response.url)
        log_output = "\n".join(logs.output)
        self.assertIn("POST /import/simkl-oauth", log_output)
        self.assertNotIn("super-secret-state", log_output)

    def test_unaffected_requests_pass_through(self):
        """Requests that don't hit the race are untouched."""

        def get_response(_request):
            return HttpResponse("ok")

        middleware = SessionInterruptedMiddleware(get_response)
        request = self.factory.get("/")

        response = middleware(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")


class SessionDurabilityTest(TestCase):
    """A cache loss must not log the user out (#386)."""

    def test_session_survives_cache_flush(self):
        """Redis restart/eviction falls back to the database session row."""
        from django.core.cache import cache

        user = UserModel.objects.create_user(
            username="session_user",
            password="session_user_password",
        )
        self.client.force_login(user)
        self.assertEqual(self.client.get("/").status_code, 200)

        cache.clear()

        self.assertEqual(self.client.get("/").status_code, 200)


class PageEtagMiddlewareTest(TestCase):
    """Full pages are kept by the browser but revalidated; the rest is not kept."""

    def setUp(self):
        """Create a logged-in client and a bare request factory."""
        self.factory = RequestFactory()
        self.user = UserModel.objects.create_user(
            username="no_store_user",
            password="no_store_password",
        )
        self.client = Client()
        self.client.force_login(self.user)

    def _apply(self, response, path="/", **headers):
        middleware = PageEtagMiddleware(lambda _request: response)
        return middleware(self.factory.get(path, headers=headers))

    def test_full_page_is_kept_but_revalidated(self):
        """A rendered page may be saved, and must be checked before reuse."""
        response = self._apply(HttpResponse("<html></html>"))

        self.assertEqual(response["Cache-Control"], "private, no-cache")
        self.assertTrue(response.has_header("ETag"))

    def test_unchanged_page_answers_304(self):
        """The browser's own ETag gets a bodiless not-modified reply."""
        etag = self._apply(HttpResponse("<html>a</html>"))["ETag"]

        same = self._apply(HttpResponse("<html>a</html>"), if_none_match=etag)
        changed = self._apply(HttpResponse("<html>b</html>"), if_none_match=etag)

        self.assertEqual(same.status_code, 304)
        self.assertEqual(same.content, b"")
        self.assertEqual(same["Cache-Control"], "private, no-cache")
        self.assertEqual(changed.status_code, 200)

    def test_etag_ignores_random_props_ids_only(self):
        """Per-render mount IDs do not count; a title's own ID still does."""
        page = (
            b'<script id="media-card-%(uid)s">{"t": "#track-movie-%(title)s-%(uid)s"}'
            b'</script><div data-props-id="media-card-%(uid)s"></div>'
            b'<script id="bar-%(long)s"></script><div data-props-id="bar-%(long)s">'
        )
        first = {b"uid": b"0a1b2c3d", b"title": b"12345678", b"long": b"a" * 32}
        rerender = {b"uid": b"9f8e7d6c", b"title": b"12345678", b"long": b"b" * 32}
        other_title = {**rerender, b"title": b"87654321"}

        self.assertEqual(page_etag(page % first, ""), page_etag(page % rerender, ""))
        self.assertNotEqual(
            page_etag(page % first, ""),
            page_etag(page % other_title, ""),
        )

    def test_etag_ignores_a_data_only_cards_named_ending(self):
        """Home's shelves carry cards as JSON; their random ending is named."""
        page = b'{"target": "#track-tv-7-%(uid)s", "cardUid": "%(uid)s", "t": "%(title)s"}'
        first = {b"uid": b"0a1b2c3d", b"title": b"A"}

        self.assertEqual(
            page_etag(page % first, ""),
            page_etag(page % {**first, b"uid": b"9f8e7d6c"}, ""),
        )
        self.assertNotEqual(
            page_etag(page % first, ""),
            page_etag(page % {**first, b"title": b"B"}, ""),
        )

    def test_etag_ignores_only_this_cookies_csrf_tokens(self):
        """A re-masked token is noise; another secret or value is a change."""
        secret, other = "a" * 32, "b" * 32
        page = b'<input name="csrfmiddlewaretoken" value="%s"><i>%s</i>'

        def render(token_secret, text=b"x"):
            return page % (_mask_cipher_secret(token_secret).encode(), text)

        self.assertEqual(
            page_etag(render(secret), secret),
            page_etag(render(secret), secret),
        )
        self.assertNotEqual(
            page_etag(render(secret), secret),
            page_etag(render(secret, b"y"), secret),
        )
        self.assertNotEqual(
            page_etag(render(other), secret),
            page_etag(render(other), secret),
        )
        self.assertNotEqual(
            page_etag(render(secret), secret),
            page_etag(render(other), other),
        )

    def test_fragments_errors_and_secret_pages_stay_no_store(self):
        """Anything that is not a plain full page is never kept."""
        cases = {
            "htmx fragment": self._apply(HttpResponse("<p></p>"), hx_request="true"),
            "error": self._apply(HttpResponse("<html></html>", status=404)),
            "settings": self._apply(HttpResponse("<html></html>"), path="/settings/x"),
            # The calendar prints the account token in its feed links.
            "calendar": self._apply(HttpResponse("<html></html>"), path="/calendar"),
            "setup": self._apply(HttpResponse("<html></html>"), path="/setup/integrations/"),
            "device code": self._apply(
                HttpResponse("<html></html>"),
                path="/oauth/device",
            ),
            "post": PageEtagMiddleware(lambda _r: HttpResponse("<html></html>"))(
                self.factory.post("/"),
            ),
        }
        triggering = HttpResponse("<html></html>")
        triggering.headers["HX-Trigger"] = "saved"
        cases["htmx response header"] = self._apply(triggering)

        for name, response in cases.items():
            with self.subTest(name):
                self.assertEqual(response["Cache-Control"], "no-store, must-revalidate")
                self.assertFalse(response.has_header("ETag"))

    def test_boosted_navigation_counts_as_a_full_page(self):
        """A sidebar click (hx-boost) swaps the whole page, so it is kept too."""
        response = self._apply(
            HttpResponse("<html></html>"),
            hx_request="true",
            hx_boosted="true",
        )

        self.assertEqual(response["Cache-Control"], "private, no-cache")

    def test_static_assets_keep_their_cache_headers(self):
        """Cache-busted static files stay cacheable."""
        response = self._apply(
            HttpResponse("<html></html>"),
            path="/static/css/main.css",
        )

        self.assertFalse(response.has_header("Cache-Control"))

    def test_non_html_responses_are_untouched(self):
        """JSON API responses are left alone."""
        response = self._apply(HttpResponse("{}", content_type="application/json"))

        self.assertFalse(response.has_header("Cache-Control"))

    def test_existing_cache_control_is_preserved(self):
        """A view that set its own policy wins."""
        existing = HttpResponse("<html></html>")
        existing.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"

        response = self._apply(existing)

        self.assertEqual(
            response["Cache-Control"],
            "no-cache, no-store, must-revalidate",
        )
        self.assertFalse(response.has_header("ETag"))

    def test_logout_clears_saved_pages(self):
        """A shared browser keeps no saved page past the session."""
        response = self.client.post(reverse("account_logout"))

        self.assertEqual(response["Clear-Site-Data"], '"cache"')
        self.assertNotIn("Clear-Site-Data", self.client.get(reverse("account_login")))

    def test_back_reload_is_left_off_pages_that_are_never_stored(self):
        """A page with no saved copy is not reloaded on Back, so typed text survives."""
        marker = b'nav.type === "back_forward"'

        self.assertIn(marker, self.client.get(reverse("home")).content)
        self.assertNotIn(marker, self.client.get(reverse("account")).content)

    def test_real_page_revalidates_end_to_end(self):
        """Through the real stack: same page twice is a 304, a change is not."""
        first = self.client.get(reverse("home"))
        again = self.client.get(reverse("home"), headers={"if-none-match": first["ETag"]})

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first["Cache-Control"], "private, no-cache")
        self.assertEqual(again.status_code, 304)

        other = Client()
        other.force_login(
            UserModel.objects.create_user(username="other", password="other_password"),
        )
        self.assertNotEqual(other.get(reverse("home"))["ETag"], first["ETag"])
