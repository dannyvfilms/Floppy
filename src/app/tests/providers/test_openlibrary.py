"""Tests for Open Library provider error handling."""

import asyncio
from unittest.mock import MagicMock, patch

import aiohttp
from django.test import SimpleTestCase

from app.models import Sources
from app.providers import openlibrary, services


def _failing_session(error):
    """Build an aiohttp.ClientSession mock whose .get() raises ``error``."""
    session = MagicMock()
    session.__aenter__.return_value = session
    session.__aexit__.return_value = None
    session.get.side_effect = error
    return session


def _connector_error():
    return aiohttp.ClientConnectorError(
        MagicMock(),
        OSError("Connection reset by peer"),
    )


class OpenLibraryAiohttpErrorTests(SimpleTestCase):
    """Ensure aiohttp connection and timeout failures surface as ProviderAPIError."""

    def test_get_ratings_wraps_client_connector_error(self):
        session = _failing_session(_connector_error())
        with (
            patch("aiohttp.ClientSession", return_value=session),
            self.assertRaises(services.ProviderAPIError) as exc_info,
        ):
            asyncio.run(openlibrary.get_ratings({"key": "/works/OL1W"}))

        self.assertEqual(exc_info.exception.provider, Sources.OPENLIBRARY.value)

    def test_get_ratings_wraps_timeout_error(self):
        session = _failing_session(TimeoutError())
        with (
            patch("aiohttp.ClientSession", return_value=session),
            self.assertRaises(services.ProviderAPIError) as exc_info,
        ):
            asyncio.run(openlibrary.get_ratings({"key": "/works/OL1W"}))

        self.assertEqual(exc_info.exception.provider, Sources.OPENLIBRARY.value)

    def test_get_editions_wraps_client_connector_error(self):
        session = _failing_session(_connector_error())
        with (
            patch("aiohttp.ClientSession", return_value=session),
            self.assertRaises(services.ProviderAPIError) as exc_info,
        ):
            asyncio.run(
                openlibrary.get_editions(
                    {"key": "/books/OL1M"},
                    {"key": "/works/OL1W"},
                ),
            )

        self.assertEqual(exc_info.exception.provider, Sources.OPENLIBRARY.value)

    def test_get_authors_full_wraps_client_connector_error(self):
        work = {"authors": [{"author": {"key": "/authors/OL1A"}}]}
        session = _failing_session(_connector_error())
        with (
            patch("aiohttp.ClientSession", return_value=session),
            self.assertRaises(services.ProviderAPIError) as exc_info,
        ):
            asyncio.run(openlibrary.get_authors_full(work))

        self.assertEqual(exc_info.exception.provider, Sources.OPENLIBRARY.value)

    @patch("app.providers.openlibrary.cache.set")
    @patch("app.providers.openlibrary.cache.get", return_value=None)
    @patch(
        "app.providers.openlibrary.services.api_request",
        side_effect=[
            {"title": "Book 1", "works": [{"key": "/works/OL1W"}]},
            {"key": "/works/OL1W"},
        ],
    )
    def test_book_wraps_aiohttp_error_without_caching_partial_metadata(
        self,
        mock_request,
        mock_cache_get,
        mock_cache_set,
    ):
        session = _failing_session(_connector_error())
        with (
            patch("aiohttp.ClientSession", return_value=session),
            self.assertRaises(services.ProviderAPIError) as exc_info,
        ):
            openlibrary.book("OL1M")

        self.assertEqual(exc_info.exception.provider, Sources.OPENLIBRARY.value)
        mock_cache_set.assert_not_called()
