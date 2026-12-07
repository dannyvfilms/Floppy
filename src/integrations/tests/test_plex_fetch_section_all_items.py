from unittest.mock import Mock, patch

from django.test import TestCase
from requests import RequestException

from integrations import plex as plex_api


class FetchSectionAllItemsTests(TestCase):
    """fetch_section_all_items() must request full external-id Guids in bulk."""

    def _response(self, entries, total=None):
        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {
            "MediaContainer": {
                "Metadata": entries,
                "totalSize": total if total is not None else len(entries),
            },
        }
        return response

    @patch("integrations.plex.requests.get")
    def test_requests_include_guids_in_bulk(self, mock_get):
        """The list endpoint must ask for includeGuids so the Guid[] array
        comes back per item, avoiding a per-item detail fetch fallback.
        """
        mock_get.return_value = self._response(
            [{"ratingKey": "1", "Guid": [{"id": "tmdb://254013"}]}]
        )

        entries, total = plex_api.fetch_section_all_items(
            "token", "http://plex.example.com", "1"
        )

        self.assertEqual(total, 1)
        self.assertEqual(entries[0]["Guid"], [{"id": "tmdb://254013"}])
        mock_get.assert_called_once()
        self.assertEqual(mock_get.call_args.kwargs["params"]["includeGuids"], 1)

    @patch("time.sleep")
    @patch("integrations.plex.requests.get")
    def test_a_successful_retry_returns_the_items(self, mock_get, _sleep):
        """One timeout followed by a good reply is a successful read."""
        mock_get.side_effect = [
            RequestException("timed out"),
            self._response([{"ratingKey": "1"}]),
        ]

        entries, _total = plex_api.fetch_section_all_items(
            "token", "http://plex.example.com", "1"
        )

        self.assertEqual([entry["ratingKey"] for entry in entries], ["1"])

    @patch("integrations.plex.requests.get")
    def test_an_error_reply_is_not_an_empty_library(self, mock_get):
        """A server error raises, so callers know nothing was read."""
        mock_get.return_value = self._response([])
        mock_get.return_value.status_code = 500

        with self.assertRaises(plex_api.PlexClientError):
            plex_api.fetch_section_all_items("token", "http://plex.example.com", "1")
