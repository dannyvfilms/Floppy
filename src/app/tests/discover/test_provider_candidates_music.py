"""Music chart rows work with and without a Last.fm key."""

from unittest.mock import patch

from django.test import TestCase, override_settings

from app.discover import provider_candidates

PAYLOAD = {
    "payload": {
        "recordings": [
            {
                "recording_mbid": "rec-1",
                "track_name": "Schism",
                "artist_name": "Tool",
                "caa_release_mbid": "rel-1",
                "listen_count": 12,
            },
            {"track_name": "Unmapped", "artist_name": "Nobody"},
        ],
    },
}


class MusicChartTests(TestCase):
    """The default chart is ListenBrainz; a supplied Last.fm key still wins."""

    @override_settings(LASTFM_API_KEY="")
    def test_uses_listenbrainz_without_a_lastfm_key(self):
        with patch(
            "app.discover.provider_candidates.services.api_request",
            return_value=PAYLOAD,
        ) as mock_request:
            items = provider_candidates._music_chart_candidates(
                row_key="trending_right_now",
                source_reason="Last.fm chart top tracks",
                stats_range="week",
            )

        mock_request.assert_called_once()
        self.assertEqual(mock_request.call_args.args[0], "LISTENBRAINZ")
        self.assertEqual([item.media_id for item in items], ["rec-1"])
        self.assertEqual(items[0].title, "Schism - Tool")
        self.assertEqual(items[0].source_reason, "ListenBrainz most played")

    @override_settings(LASTFM_API_KEY="")
    def test_one_artist_cannot_fill_the_chart(self):
        rows = [
            {"recording_mbid": f"rec-{n}", "track_name": f"Song {n}", "artist_name": "BTS"}
            for n in range(5)
        ]
        with patch(
            "app.discover.provider_candidates.services.api_request",
            return_value={"payload": {"recordings": rows}},
        ):
            items = provider_candidates._listenbrainz_top_recordings_candidates(
                row_key="all_time_greats_unseen",
                stats_range="all_time",
            )

        self.assertEqual([item.media_id for item in items], ["rec-0", "rec-1"])
