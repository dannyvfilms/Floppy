"""The watch-provider catalog is a page-render read with an offline fallback."""

from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from app.models import Sources
from app.providers import services, tmdb


class GlobalWatchProviderCatalogTests(TestCase):
    """A provider outage empties the "More" panel without failing the page."""

    def setUp(self):
        cache.clear()

    @patch("app.providers.tmdb.services.api_request")
    def test_outage_degrades_to_an_empty_cached_catalog(self, api_request):
        api_request.side_effect = services.ProviderAPIError(
            Sources.TMDB.value,
            RuntimeError("offline"),
        )

        self.assertEqual(tmdb.global_watch_provider_catalog(), [])
        self.assertEqual(api_request.call_count, 2)

        # The empty answer is cached briefly so the outage does not repeat two
        # full-timeout requests on every media-list render.
        key = f"{Sources.TMDB.value}_watch_provider_catalog"
        self.assertEqual(cache.get(key), [])
        self.assertEqual(tmdb.global_watch_provider_catalog(), [])
        self.assertEqual(api_request.call_count, 2)

    @patch("app.providers.tmdb.services.api_request")
    def test_catalog_request_uses_the_interactive_timeout(self, api_request):
        def fetch(*_args, **_kwargs):
            self.assertLessEqual(
                services.request_timeout(),
                services.REQUEST_TIMEOUT_INTERACTIVE,
            )
            return {"results": []}

        api_request.side_effect = fetch

        tmdb.global_watch_provider_catalog()

        self.assertEqual(api_request.call_count, 2)
