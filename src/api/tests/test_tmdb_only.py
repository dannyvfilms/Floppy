"""Test for TMDB-only scenario: primary TMDB season without TVDB provider.

When TVDB is disabled, pure TMDB payloads should resolve correctly
without requiring any TVDB provider calls.
"""

from unittest.mock import Mock, patch

from app.models import TV, Item, PlaybackProgress, Season

from .base import FloppyApiTestCase


class TmdbOnlyTests(FloppyApiTestCase):
    """Test TMDB-only scenario where TVDB provider is disabled."""

    def setUp(self):
        super().setUp()
        self.show = Item.objects.create(
            media_type="tv",
            source="tmdb",
            media_id="91001",
            title="TMDB Only Series",
            provider_external_ids={"tmdb_id": "91001"},
        )
        self.tv = TV.objects.create(
            user=self.user1,
            item=self.show,
            status="In progress",
        )
        self.season_item = Item.objects.create(
            media_type="season",
            source="tmdb",
            media_id="91001",
            title="TMDB Only Series Season 1",
            season_number=1,
        )
        self.season = Season.objects.create(
            user=self.user1,
            item=self.season_item,
            related_tv=self.tv,
            status="In progress",
        )
        self.episode_item = Item.objects.create(
            media_type="episode",
            source="tmdb",
            media_id="91001",
            title="Episode 1",
            season_number=1,
            episode_number=1,
            provider_episode_id="tmdb_ep_1",
        )

    def test_tmdb_payload_works_without_tvdb_provider(self):
        """When TVDB is disabled, a pure TMDB payload should resolve to the
        correct episode item and return 200.
        """
        catalogue = Mock()
        catalogue.revisions = []
        catalogue.identity.return_value = ("tmdb_ep_1", False)
        catalogue.foreign_id.return_value = (None, False)

        with (
            patch(
                "app.providers.tmdb.find",
                return_value={"tv_results": [{"id": 91001}]},
            ),
            patch("app.providers.tvdb.enabled", return_value=False),
            patch(
                "api.fork_views_playback.EpisodeCatalogue",
                return_value=catalogue,
            ),
        ):
            response = self.call_api(
                "put",
                "api_playback_progress",
                payload={
                    "media_type": "episode",
                    "ids": {"tmdb": "91001"},
                    "season_number": 1,
                    "episode_number": 1,
                    "position_seconds": 60,
                },
                headers=self.auth_headers,
            )
            self.assertEqual(response.status_code, 200, response.data)
            progress = PlaybackProgress.objects.get(user=self.user1)
            self.assertEqual(progress.item, self.episode_item)
            # No duplicate items created for this specific series
            episode_count = Item.objects.filter(
                media_type="episode",
                source="tmdb",
                media_id="91001",
                season_number=1,
                episode_number=1,
            ).count()
            self.assertEqual(episode_count, 1)
