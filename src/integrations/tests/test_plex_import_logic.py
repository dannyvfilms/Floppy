import logging
from unittest import mock
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from app.models import (
    TV,
    Anime,
    DeletedMedia,
    Episode,
    Item,
    ItemProviderLink,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.providers import services
from app.services.grouped_anime import GroupedAnimeMatch
from integrations import tasks
from integrations.imports import helpers, plex
from integrations.imports.plex import PlexHistoryImporter
from integrations.models import (
    ExternalReference,
    ExternalReferenceReviewStatus,
    PlexAccount,
)


# Suppress logging during tests
def setUpModule():
    """Silence provider log noise for this module only."""
    logging.getLogger("integrations.imports.plex").setLevel(logging.CRITICAL)


def tearDownModule():
    """Restore the provider logger level for other modules."""
    logging.getLogger("integrations.imports.plex").setLevel(logging.NOTSET)


class TestPlexHybridImport(TestCase):
    """
    Tests for hybrid library handling (e.g., Movies in TV libraries) and ID resolution.
    Originally from test_plex_hybrid_resolution.py.
    """

    def setUp(self):
        # The section read is refused offline; do not wait between its retries.
        self.enterContext(patch("integrations.plex.time.sleep"))
        User = get_user_model()
        self.user = User.objects.create_user(username="testuser")
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="testuser",
            plex_account_id="4441952",
        )
        self.user.plex_usernames = "testuser"
        self.user.save()

    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch("integrations.imports.plex.plex_api.list_users")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    @patch("integrations.imports.plex.services.search")
    @patch("integrations.imports.plex.services.get_media_metadata")
    @patch("integrations.imports.plex.plex_api.fetch_history")
    @patch("integrations.imports.plex.plex_api.list_resources")
    @patch("integrations.imports.plex.plex_api.list_sections")
    @patch("integrations.imports.plex.plex_api.fetch_account")
    def test_movie_in_tv_library_resolution(
        self,
        mock_fetch_account,
        mock_list_sections,
        mock_list_resources,
        mock_fetch_history,
        mock_get_metadata,
        mock_search,
        _mock_tvdb_enabled,
        _mock_mapping_data,
        mock_list_users,
        mock_fetch_metadata,
    ):
        """Verify that a movie in a TV library is processed as a Movie when season info is missing."""
        mock_fetch_account.return_value = {"id": "4441952"}
        mock_list_sections.return_value = [
            {
                "id": "1",
                "machine_identifier": "machine",
                "title": "Anime",
                "type": "show",
            }
        ]
        mock_list_resources.return_value = [
            {"machine_identifier": "machine", "connections": [{"uri": "http://plex"}]}
        ]
        mock_list_users.return_value = []

        # Entry in 'show' library but missing season/episode
        entry = {
            "type": "movie",
            "title": "Jujutsu Kaisen 0",
            "guid": "tmdb://123",
            "viewedAt": 1700000000,
            "accountID": "4441952",
            "ratingKey": "rk123",
            "key": "/metadata/rk123",
        }
        mock_fetch_history.return_value = ([entry], 1)

        mock_get_metadata.return_value = {
            "title": "Jujutsu Kaisen 0",
            "media_id": 123,
            "media_type": "movie",
            "max_progress": 1,
            "image": "/p123.jpg",
            "summary": "Summary",
            "details": {"release_date": "2021-12-24"},
        }

        plex.importer("machine::1", self.user, "new")

        self.assertEqual(
            Movie.objects.filter(user=self.user, item__media_id="123").count(), 1
        )
        self.assertEqual(TV.objects.filter(user=self.user).count(), 0)

    @patch("integrations.imports.plex.services.search")
    @patch("integrations.imports.plex.plex_api.fetch_history")
    @patch("integrations.imports.plex.plex_api.list_resources")
    @patch("integrations.imports.plex.plex_api.list_sections")
    @patch("integrations.imports.plex.plex_api.fetch_account")
    @patch("integrations.imports.plex.plex_api.list_users")
    def test_skipped_user_diagnostics(
        self,
        mock_list_users,
        mock_fetch_account,
        mock_list_sections,
        mock_list_resources,
        mock_fetch_history,
        mock_search,
    ):
        """Verify that skipped users show names in logs if available."""
        mock_fetch_account.return_value = {"id": "4441952"}
        mock_list_sections.return_value = [
            {
                "id": "1",
                "machine_identifier": "machine",
                "title": "Anime",
                "type": "show",
            }
        ]
        mock_list_resources.return_value = [
            {"machine_identifier": "machine", "connections": [{"uri": "http://plex"}]}
        ]
        mock_list_users.return_value = [{"id": "999", "title": "OtherUser"}]

        entry = {
            "type": "episode",
            "title": "Ep 1",
            "accountID": "999",
            "viewedAt": 1700000000,
        }
        mock_fetch_history.return_value = ([entry], 1)

        importer = plex.PlexHistoryImporter(
            user=self.user, account=self.account, mode="new", library="machine::1"
        )
        importer._init_allowed_usernames()
        importer._init_allowed_account_ids()
        importer.import_data()

        self.assertIn("OtherUser (accountID=999)", importer._skipped_user_samples)

    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch("integrations.imports.plex.plex_api.list_users")
    @patch("integrations.imports.plex.services.search")
    @patch("integrations.imports.plex.services.get_media_metadata")
    @patch("integrations.imports.plex.plex_api.fetch_history")
    @patch("integrations.imports.plex.plex_api.list_resources")
    @patch("integrations.imports.plex.plex_api.list_sections")
    @patch("integrations.imports.plex.plex_api.fetch_account")
    def test_tvdb_resolution_fallback(
        self,
        mock_fetch_account,
        mock_list_sections,
        mock_list_resources,
        mock_fetch_history,
        mock_get_metadata,
        mock_search,
        mock_list_users,
        mock_fetch_metadata,
    ):
        """Verify that TVDB ID extraction works and falls back to title if initial find fails."""
        mock_fetch_account.return_value = {"id": "4441952"}
        mock_list_sections.return_value = [
            {
                "id": "1",
                "machine_identifier": "machine",
                "title": "Anime",
                "type": "show",
            }
        ]
        mock_list_resources.return_value = [
            {"machine_identifier": "machine", "connections": [{"uri": "http://plex"}]}
        ]
        mock_list_users.return_value = []

        entry = {
            "type": "show",
            "title": "Anime Show",
            "grandparentTitle": "Anime Show",
            "parentIndex": 1,
            "index": 1,
            "guid": "tvdb://456",
            "viewedAt": 1700000000,
            "accountID": "4441952",
            "ratingKey": "rk456",
            "key": "/metadata/rk456",
        }
        mock_fetch_history.return_value = ([entry], 1)

        # Mock search result for fallback in _record_episode_entry
        mock_search.return_value = {
            "results": [{"media_id": 789, "title": "Anime Show", "media_type": "tv"}]
        }

        # Mock metadata for the resolved ID
        def metadata_side_effect(
            media_type, media_id, source, season_numbers=None, **kwargs
        ):
            if str(media_id) == "789":
                return {
                    "title": "Anime Show",
                    "media_id": 789,
                    "media_type": "tv",
                    "max_progress": 1,
                    "image": "/tv789.jpg",
                    "summary": "TV Summary",
                    "related": {"seasons": [{"season_number": 1, "episode_count": 5}]},
                    "season/1": {
                        "episodes": [
                            {
                                "episode_number": 1,
                                "name": "Ep 1",
                                "still_path": "/p1.jpg",
                                "air_date": "2020-01-01",
                            }
                        ],
                        "name": "Season 1",
                        "season_number": 1,
                        "poster_path": "/s1.jpg",
                        "id": 789,
                    },
                }
            return None

        mock_get_metadata.side_effect = metadata_side_effect

        with (
            patch("integrations.webhooks.base.app.providers.tmdb.find") as mock_find,
            patch(
                "integrations.webhooks.base.app.providers.tmdb.search"
            ) as mock_tmdb_search,
            patch(
                "integrations.imports.plex.app.providers.tvdb.enabled",
                return_value=False,
            ),
        ):
            # First find fails
            mock_find.return_value = {"tv_results": [], "tv_episode_results": []}
            mock_tmdb_search.return_value = mock_search.return_value

            plex.importer("machine::1", self.user, "new")

        self.assertEqual(
            TV.objects.filter(user=self.user, item__media_id="789").count(), 1
        )
        self.assertEqual(
            Episode.objects.filter(
                related_season__related_tv__item__media_id="789"
            ).count(),
            1,
        )

    def test_existing_tv_import_keeps_resolved_metadata_when_cache_key_differs(self):
        """Existing-show imports should not lose fallback metadata when IDs differ."""
        tv_item = Item.objects.create(
            title="Yellowstone",
            media_id="73586",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/show.jpg",
        )
        existing_tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        importer = PlexHistoryImporter(
            user=self.user,
            account=self.account,
            mode="new",
            library="machine::1",
        )
        importer._episode_records = [
            {
                "tmdb_id": "1515183",
                "season_number": 1,
                "episode_number": 4,
                "watched_at": timezone.now().replace(second=0, microsecond=0),
                "viewed_at_ts": 1700000000,
                "plex_rating_key": "rk-yellowstone",
                "rating": None,
                "title": "Going Back to Cali",
                "series_title": "Yellowstone",
            }
        ]
        importer._tv_metadata_cache = {
            "1515183": {
                "media_id": "73586",
                "title": "Yellowstone",
                "original_title": "Yellowstone",
                "localized_title": "Yellowstone",
                "image": "https://example.com/show.jpg",
                "tvdb_id": "361315",
                "season/1": {
                    "image": "https://example.com/season1.jpg",
                    "episodes": [{"episode_number": 4}],
                },
            }
        }

        importer._build_bulk_media()

        self.assertEqual(len(importer.bulk_media[MediaTypes.SEASON.value]), 1)
        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 1)

        season = importer.bulk_media[MediaTypes.SEASON.value][0]
        episode = importer.bulk_media[MediaTypes.EPISODE.value][0]

        self.assertEqual(season.related_tv, existing_tv)
        self.assertEqual(season.item.media_id, "73586")
        self.assertEqual(season.item.title, "Yellowstone")
        self.assertEqual(episode.item.media_id, "1515183")
        self.assertEqual(episode.item.title, "Yellowstone")

    def test_new_season_of_a_dropped_or_paused_show_does_not_reopen_it(self):
        """History for a new season is recorded, but the show stays off the shelf (#1133)."""
        for status in (Status.DROPPED.value, Status.PAUSED.value):
            with self.subTest(status=status):
                TV.objects.filter(user=self.user).delete()
                tv_item, _ = Item.objects.get_or_create(
                    title="Yellowstone",
                    media_id="73586",
                    media_type=MediaTypes.TV.value,
                    source=Sources.TMDB.value,
                    image="https://example.com/show.jpg",
                )
                existing_tv = TV.objects.create(
                    item=tv_item,
                    user=self.user,
                    status=status,
                )
                importer = PlexHistoryImporter(
                    user=self.user,
                    account=self.account,
                    mode="new",
                    library="machine::1",
                )
                importer._episode_records = [
                    {
                        "tmdb_id": "73586",
                        "season_number": 2,
                        "episode_number": 1,
                        "watched_at": timezone.now().replace(second=0, microsecond=0),
                        "viewed_at_ts": 1700000000,
                        "plex_rating_key": "rk-yellowstone",
                        "rating": None,
                        "title": "Episode",
                        "series_title": "Yellowstone",
                    }
                ]
                importer._tv_metadata_cache = {
                    "73586": {
                        "media_id": "73586",
                        "title": "Yellowstone",
                        "original_title": "Yellowstone",
                        "localized_title": "Yellowstone",
                        "image": "https://example.com/show.jpg",
                        "season/2": {
                            "image": "https://example.com/season2.jpg",
                            "episodes": [{"episode_number": 1}],
                        },
                    }
                }

                importer._build_bulk_media()

                seasons = importer.bulk_media[MediaTypes.SEASON.value]
                self.assertEqual([s.status for s in seasons], [status])
                self.assertEqual(seasons[0].related_tv, existing_tv)
                self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 1)

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch("app.providers.tvdb.tv_with_seasons")
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=True)
    def test_new_tv_show_genesis_uses_tvdb_when_preferred(
        self,
        mock_tvdb_enabled,
        mock_tvdb_tv_with_seasons,
    ):
        """A never-before-tracked show is genesis'd via TVDB when preferred (#387)."""
        self.user.tv_metadata_source_default = Sources.TVDB.value
        self.user.save()

        mock_tvdb_tv_with_seasons.return_value = {
            "media_id": "555002",
            "title": "Genesis Test Show",
            "image": "",
            "season/1": {
                "image": "",
                "episodes": [{"episode_number": 4}],
            },
        }

        importer = PlexHistoryImporter(
            user=self.user,
            account=self.account,
            mode="new",
            library="machine::1",
        )
        importer._episode_records = [
            {
                "tmdb_id": "555001",
                "season_number": 1,
                "episode_number": 4,
                "watched_at": timezone.now().replace(second=0, microsecond=0),
                "viewed_at_ts": 1700000000,
                "plex_rating_key": "rk-genesis",
                "rating": None,
                "title": "Pilot",
                "series_title": "Genesis Test Show",
            }
        ]
        importer._tv_metadata_cache = {
            "555001": {
                "media_id": "555001",
                "title": "Genesis Test Show",
                "original_title": "Genesis Test Show",
                "localized_title": "Genesis Test Show",
                "image": "",
                "tvdb_id": "555002",
                "season/1": {
                    "image": "",
                    "episodes": [{"episode_number": 4}],
                },
            }
        }

        importer._build_bulk_media()

        tv_obj = importer.bulk_media[MediaTypes.TV.value][0]
        season = importer.bulk_media[MediaTypes.SEASON.value][0]
        episode = importer.bulk_media[MediaTypes.EPISODE.value][0]

        self.assertEqual(tv_obj.item.source, Sources.TVDB.value)
        self.assertEqual(tv_obj.item.media_id, "555002")
        self.assertEqual(season.item.source, Sources.TVDB.value)
        self.assertEqual(season.item.media_id, "555002")
        self.assertEqual(episode.item.source, Sources.TVDB.value)
        mock_tvdb_tv_with_seasons.assert_called_with("555002", [1])

    def test_show_tracked_under_a_linked_tvdb_id_is_reused(self):
        """Regression: a show tracked under a TVDB id that TMDB doesn't report
        (linked only through ItemProviderLink) was duplicated as a TMDB show,
        while the webhook matched it through the link.
        """
        tv_item = Item.objects.create(
            title="D.Gray-man Hallow", media_id="312878",
            media_type=MediaTypes.TV.value, source=Sources.TVDB.value,
        )
        ItemProviderLink.objects.create(
            item=tv_item, provider=Sources.TMDB.value, provider_media_id="67145",
            provider_media_type=MediaTypes.TV.value,
        )
        existing_tv = TV.objects.create(
            item=tv_item, user=self.user, status=Status.IN_PROGRESS.value,
        )
        existing_season = Season.objects.create(
            item=Item.objects.create(
                title="D.Gray-man Hallow", media_id="312878",
                media_type=MediaTypes.SEASON.value, source=Sources.TVDB.value,
                season_number=1,
            ),
            user=self.user, related_tv=existing_tv, status=Status.IN_PROGRESS.value,
        )

        importer = PlexHistoryImporter(
            user=self.user, account=self.account, mode="new", library="machine::1",
        )
        importer._episode_records = [{
            "tmdb_id": "67145",
            "season_number": 1,
            "episode_number": 1,
            "watched_at": timezone.now().replace(second=0, microsecond=0),
            "viewed_at_ts": 1700000000,
            "plex_rating_key": "rk-hallow",
            "rating": None,
            "title": "Innocence",
            "series_title": "D.Gray-man Hallow",
        }]
        importer._tv_metadata_cache = {
            "67145": {
                "media_id": "67145",
                "title": "D.Gray-man Hallow",
                "image": "",
                "tvdb_id": "79635",
                "season/1": {"image": "", "episodes": [{"episode_number": 1}]},
            },
        }

        importer._build_bulk_media()

        self.assertEqual(importer.bulk_media[MediaTypes.TV.value], [])
        self.assertEqual(importer.bulk_media[MediaTypes.SEASON.value], [])
        [episode] = importer.bulk_media[MediaTypes.EPISODE.value]
        self.assertEqual(episode.related_season, existing_season)

    def test_tvdb_id_reported_by_tmdb_does_not_match_the_parent_series(self):
        """Regression: TMDB reports D.Gray-man's TVDB id for Hallow, so matching
        on it attached Hallow plays to the original series.
        """
        parent_item = Item.objects.create(
            title="D.Gray-man", media_id="34141",
            media_type=MediaTypes.TV.value, source=Sources.TMDB.value,
        )
        ItemProviderLink.objects.create(
            item=parent_item, provider=Sources.TVDB.value, provider_media_id="79635",
            provider_media_type=MediaTypes.TV.value,
        )
        parent_tv = TV.objects.create(
            item=parent_item, user=self.user, status=Status.COMPLETED.value,
        )
        parent_season = Season.objects.create(
            item=Item.objects.create(
                title="D.Gray-man", media_id="34141",
                media_type=MediaTypes.SEASON.value, source=Sources.TMDB.value,
                season_number=1,
            ),
            user=self.user, related_tv=parent_tv, status=Status.COMPLETED.value,
        )

        importer = PlexHistoryImporter(
            user=self.user, account=self.account, mode="new", library="machine::1",
        )
        importer._episode_records = [{
            "tmdb_id": "67145",
            "season_number": 1,
            "episode_number": 1,
            "watched_at": timezone.now().replace(second=0, microsecond=0),
            "viewed_at_ts": 1700000000,
            "plex_rating_key": "rk-hallow",
            "rating": None,
            "title": "Innocence",
            "series_title": "D.Gray-man Hallow",
        }]
        importer._tv_metadata_cache = {
            "67145": {
                "media_id": "67145",
                "title": "D.Gray-man Hallow",
                "image": "",
                "tvdb_id": "79635",
                "season/1": {"image": "", "episodes": [{"episode_number": 1}]},
            },
        }

        importer._build_bulk_media()

        [episode] = importer.bulk_media[MediaTypes.EPISODE.value]
        self.assertNotEqual(episode.related_season, parent_season)

    def test_existing_season_is_reused_when_resolved_tv_id_differs(self):
        """Resolved imports should reuse an existing season instead of inserting a duplicate."""
        tv_item = Item.objects.create(
            title="Yellowstone",
            media_id="73586",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/show.jpg",
        )
        existing_tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            title="Yellowstone",
            media_id="73586",
            media_type=MediaTypes.SEASON.value,
            source=Sources.TMDB.value,
            image="https://example.com/season1.jpg",
            season_number=1,
        )
        existing_season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=existing_tv,
            status=Status.IN_PROGRESS.value,
        )

        importer = PlexHistoryImporter(
            user=self.user,
            account=self.account,
            mode="new",
            library="machine::1",
        )
        importer._episode_records = [
            {
                "tmdb_id": "1515183",
                "season_number": 1,
                "episode_number": 4,
                "watched_at": timezone.now().replace(second=0, microsecond=0),
                "viewed_at_ts": 1700000000,
                "plex_rating_key": "rk-yellowstone",
                "rating": None,
                "title": "Going Back to Cali",
                "series_title": "Yellowstone",
            }
        ]
        importer._tv_metadata_cache = {
            "1515183": {
                "media_id": "73586",
                "title": "Yellowstone",
                "original_title": "Yellowstone",
                "localized_title": "Yellowstone",
                "image": "https://example.com/show.jpg",
                "tvdb_id": "361315",
                "season/1": {
                    "image": "https://example.com/season1.jpg",
                    "episodes": [{"episode_number": 4}],
                },
            }
        }

        importer._build_bulk_media()

        self.assertEqual(len(importer.bulk_media[MediaTypes.SEASON.value]), 0)
        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 1)
        self.assertEqual(
            importer.bulk_media[MediaTypes.EPISODE.value][0].related_season,
            existing_season,
        )

        helpers.bulk_create_media(importer.bulk_media, self.user)

        self.assertEqual(
            Season.objects.filter(
                related_tv=existing_tv, item__season_number=1
            ).count(),
            1,
        )
        self.assertEqual(
            Episode.objects.filter(related_season=existing_season).count(), 1
        )

    @patch("integrations.imports.plex.plex_api.fetch_section_all_items")
    @patch("integrations.imports.plex.PlexWebhookProcessor._find_tv_media_id")
    @patch("integrations.imports.plex.services.get_media_metadata")
    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch("integrations.imports.plex.plex_api.list_users")
    @patch("integrations.imports.plex.plex_api.fetch_history")
    @patch("integrations.imports.plex.plex_api.list_resources")
    @patch("integrations.imports.plex.plex_api.list_sections")
    @patch("integrations.imports.plex.plex_api.fetch_account")
    def test_episode_import_uses_library_media_type_in_item_lookup(
        self,
        mock_fetch_account,
        mock_list_sections,
        mock_list_resources,
        mock_fetch_history,
        mock_list_users,
        mock_fetch_metadata,
        mock_get_metadata,
        mock_find_tv_media_id,
        mock_fetch_section_items,
    ):
        """Episode imports should target the normalized library media type lookup."""
        Item.objects.create(
            title="Yellowstone",
            media_id="1515183",
            media_type=MediaTypes.EPISODE.value,
            library_media_type=MediaTypes.ANIME.value,
            source=Sources.TMDB.value,
            image="https://example.com/anime-episode.jpg",
            season_number=1,
            episode_number=4,
        )
        Item.objects.create(
            title="Yellowstone",
            media_id="1515183",
            media_type=MediaTypes.EPISODE.value,
            library_media_type=MediaTypes.EPISODE.value,
            source=Sources.TMDB.value,
            image="https://example.com/episode.jpg",
            season_number=1,
            episode_number=4,
        )

        mock_fetch_account.return_value = {"id": "4441952"}
        mock_list_sections.return_value = [
            {"id": "1", "machine_identifier": "machine", "title": "TV", "type": "show"}
        ]
        mock_list_resources.return_value = [
            {"machine_identifier": "machine", "connections": [{"uri": "http://plex"}]}
        ]
        mock_list_users.return_value = []
        mock_fetch_metadata.return_value = None
        mock_fetch_section_items.return_value = ([], 0)
        mock_find_tv_media_id.return_value = ("73586", 1, 4)
        mock_fetch_history.return_value = (
            [
                {
                    "type": "episode",
                    "title": "Going Back to Cali",
                    "grandparentTitle": "Yellowstone",
                    "parentIndex": 1,
                    "index": 4,
                    "guid": "tmdb://1515183",
                    "viewedAt": 1700000000,
                    "accountID": "4441952",
                    "ratingKey": "rk-yellowstone",
                    "key": "/metadata/rk-yellowstone",
                }
            ],
            1,
        )
        mock_get_metadata.return_value = {
            "media_id": "73586",
            "title": "Yellowstone",
            "original_title": "Yellowstone",
            "localized_title": "Yellowstone",
            "image": "https://example.com/show.jpg",
            "tvdb_id": "361315",
            "season/1": {
                "image": "https://example.com/season1.jpg",
                "episodes": [
                    {
                        "episode_number": 4,
                        "still_path": "/episode4.jpg",
                    }
                ],
            },
        }

        plex.importer("machine::1", self.user, "new")

        self.assertEqual(
            Item.objects.filter(
                media_id="1515183",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
            ).count(),
            2,
        )
        imported_episode = Episode.objects.get(related_season__user=self.user)
        self.assertEqual(
            imported_episode.item.library_media_type,
            MediaTypes.EPISODE.value,
        )
        self.assertFalse(
            Episode.objects.filter(
                related_season__user=self.user,
                item__library_media_type=MediaTypes.ANIME.value,
            ).exists()
        )


class TestPlexImportScenarios(TestCase):
    """
    Tests specific user-reported regression scenarios and edge cases.
    Originally from test_plex_regression.py.
    """

    @mock.patch("integrations.imports.helpers.get_deleted_media", return_value={})
    @mock.patch("integrations.imports.helpers.get_existing_media")
    def setUp(self, mock_get_existing_media, _mock_get_deleted_media):
        mock_get_existing_media.return_value = {}
        self.user = mock.Mock()
        self.account = mock.Mock()
        # Mock account.plex_account_id to avoid NoneType error in __init__
        self.account.plex_account_id = "12345"
        self.importer = PlexHistoryImporter(
            self.user,
            self.account,
            mode="new",
            library={"key": "1", "title": "Library"},
        )

    def _create_404_error(self):
        mock_response = mock.Mock()
        mock_response.status_code = 404
        mock_response.text = "Not Found"
        mock_error = mock.Mock()
        mock_error.response = mock_response
        return services.ProviderAPIError(Sources.TMDB.value, mock_error)

    @mock.patch("integrations.imports.plex.services.search")
    @mock.patch("integrations.imports.plex.services.get_media_metadata")
    def test_the_studio_fallback(self, mock_get_metadata, mock_search):
        """Test fallback for 'The Studio (2025)' bad IDs."""
        bad_id = "5772141"
        correct_id = "247767"
        title = "The Studio"

        # Setup mocks
        error_404 = self._create_404_error()

        # Subsequent call returns valid metadata
        valid_metadata = {"id": correct_id, "title": title}

        def side_effect(method, media_id, source, **kwargs):
            if media_id == bad_id:
                raise error_404
            if media_id == correct_id:
                return valid_metadata
            return None

        mock_get_metadata.side_effect = side_effect

        # Search returns the correct show
        mock_search.return_value = {
            "results": [{"media_id": correct_id, "title": title}]
        }

        # Execute
        result = self.importer._get_tv_metadata(bad_id, {1}, title)

        # Verify
        self.assertEqual(result, valid_metadata)
        mock_search.assert_called_with(MediaTypes.TV.value, title, page=1)

        # Verify calls to get_media_metadata
        # 1. Bad ID
        mock_get_metadata.assert_any_call(
            "tv_with_seasons", bad_id, Sources.TMDB.value, season_numbers=[1]
        )
        # 2. Correct ID
        mock_get_metadata.assert_any_call(
            "tv_with_seasons", correct_id, Sources.TMDB.value, season_numbers=[1]
        )

    @mock.patch("integrations.imports.plex.services.search")
    @mock.patch("integrations.imports.plex.services.get_media_metadata")
    def test_foundation_fallback(self, mock_get_metadata, mock_search):
        """Test fallback for 'Foundation (2021)'."""
        bad_id = "6215884"
        correct_id = "93740"
        title = "Foundation"

        error_404 = self._create_404_error()

        mock_get_metadata.side_effect = lambda m, mid, s, **Kw: (
            (_ for _ in ()).throw(error_404) if mid == bad_id else {"id": mid}
        )

        mock_search.return_value = {
            "results": [{"media_id": correct_id, "title": title}],
        }

        result = self.importer._get_tv_metadata(bad_id, {3}, title)

        self.assertEqual(result["id"], correct_id)
        mock_search.assert_called_with(MediaTypes.TV.value, title, page=1)

    @mock.patch("integrations.imports.plex.services.search")
    @mock.patch("integrations.imports.plex.services.get_media_metadata")
    def test_invincible_fallback(self, mock_get_metadata, mock_search):
        """Test fallback for 'Invincible'."""
        bad_id = "5678354"
        correct_id = "95557"
        title = "Invincible"

        error_404 = self._create_404_error()

        mock_get_metadata.side_effect = lambda m, mid, s, **kw: (
            (_ for _ in ()).throw(error_404) if mid == bad_id else {"id": mid}
        )

        mock_search.return_value = {
            "results": [{"media_id": correct_id, "title": title}],
        }

        result = self.importer._get_tv_metadata(bad_id, {2, 3}, title)

        self.assertEqual(result["id"], correct_id)

    @mock.patch("integrations.imports.plex.services.search")
    @mock.patch("integrations.imports.plex.services.get_media_metadata")
    def test_yellowstone_fallback(self, mock_get_metadata, mock_search):
        """Test fallback for 'Yellowstone (2018)'."""
        bad_id = "5605563"
        correct_id = "73586"
        title = "Yellowstone"

        error_404 = self._create_404_error()

        mock_get_metadata.side_effect = lambda m, mid, s, **kw: (
            (_ for _ in ()).throw(error_404) if mid == bad_id else {"id": mid}
        )

        mock_search.return_value = {
            "results": [{"media_id": correct_id, "title": title}],
        }

        # Test Season 5 request
        result = self.importer._get_tv_metadata(bad_id, {5}, title)
        self.assertEqual(result["id"], correct_id)

    @mock.patch("integrations.imports.plex.services.search")
    @mock.patch("integrations.imports.plex.services.get_media_metadata")
    def test_franklin_fallback_ambiguity(self, mock_get_metadata, mock_search):
        """Test fallback for 'Franklin (2024)' - verify correct ID usage."""
        bad_id = "4902608"
        returned_id = "1458"
        title = "Franklin"

        error_404 = self._create_404_error()

        mock_get_metadata.side_effect = lambda m, mid, s, **kw: (
            (_ for _ in ()).throw(error_404) if mid == bad_id else {"id": mid}
        )

        mock_search.return_value = {
            "results": [{"media_id": returned_id, "title": title}],
        }

        result = self.importer._get_tv_metadata(bad_id, {1}, title)

        self.assertEqual(result["id"], returned_id)

    @mock.patch("integrations.imports.plex.services.get_media_metadata")
    def test_sesame_street_missing_seasons(self, mock_get_metadata):
        """Test Sesame Street valid ID but missing seasons."""
        tmdb_id = "47480"
        seasons = {1940, 1950, 1960}

        # services.get_media_metadata should return whatever it finds
        # It shouldn't crash.
        # We simulate a successful return (partial or empty seasons)
        mock_get_metadata.return_value = {
            "id": tmdb_id,
            "title": "Sesame Street",
            # No season keys for 1940/1950/1960
        }

        result = self.importer._get_tv_metadata(tmdb_id, seasons, "Sesame Street")

        self.assertEqual(result["id"], tmdb_id)
        # Should not raise exception


class TestPlexAnimeImportRouting(TestCase):
    """Regression coverage for Plex imports that mix TV and anime history."""

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="plexanime")
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="plexanime",
            plex_account_id="111",
        )
        self.user.plex_usernames = "plexanime"
        self.user.save()

    def _importer(self):
        return PlexHistoryImporter(
            user=self.user,
            account=self.account,
            mode="new",
            library="machine::1",
        )

    def _record(
        self,
        tmdb_id,
        season,
        episode,
        *,
        tvdb_id=None,
        title="Episode",
        series_title="Series",
        viewed_at=1700000000,
    ):
        return {
            "tmdb_id": str(tmdb_id),
            "external_ids": {
                "tmdb_id": str(tmdb_id),
                "tvdb_id": str(tvdb_id) if tvdb_id else None,
                "imdb_id": None,
                "anidb_id": None,
                "plex_guid": None,
            },
            "season_number": season,
            "episode_number": episode,
            "watched_at": timezone.datetime.fromtimestamp(
                viewed_at,
                tz=timezone.get_current_timezone(),
            ).replace(second=0, microsecond=0),
            "viewed_at_ts": viewed_at,
            "plex_rating_key": f"rk-{tmdb_id}-{season}-{episode}",
            "rating": None,
            "title": title,
            "series_title": series_title,
            "guid": [{"id": f"tmdb://{tmdb_id}"}],
        }

    def _metadata(self, tmdb_id, title, *, tvdb_id=None, seasons=None):
        metadata = {
            "media_id": str(tmdb_id),
            "title": title,
            "original_title": title,
            "localized_title": title,
            "image": "https://example.com/show.jpg",
            "tvdb_id": str(tvdb_id) if tvdb_id else None,
        }
        for season, episodes in (seasons or {}).items():
            metadata[f"season/{season}"] = {
                "image": f"https://example.com/{tmdb_id}/s{season}.jpg",
                "max_progress": max(episodes),
                "episodes": [{"episode_number": episode} for episode in episodes],
            }
        return metadata

    def _create_mal_mapping(self, mal_id, provider, provider_id, *, season, offset=0):
        item = Item.objects.create(
            media_id=str(mal_id),
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title=f"Anime {mal_id}",
            image="https://example.com/anime.jpg",
        )
        ItemProviderLink.objects.create(
            item=item,
            provider=provider,
            provider_media_id=str(provider_id),
            provider_media_type=MediaTypes.TV.value,
            season_number=season,
            episode_offset=offset,
        )
        return item

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    @patch("integrations.imports.plex.app.providers.mal.anime")
    def test_mixed_tv_and_anime_imports_do_not_share_tv_rows(
        self,
        mock_mal,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """A mixed Plex show library should keep TV rows and Anime progress separate."""
        mock_mal.return_value = {
            "title": "One Piece Anime",
            "image": "https://example.com/one-piece-anime.jpg",
            "max_progress": 37,
        }
        self._create_mal_mapping(
            "21",
            Sources.TVDB.value,
            "tvdb-anime",
            season=2,
        )
        importer = self._importer()
        importer._episode_records = [
            self._record(
                "tmdb-live-action",
                2,
                episode,
                title=f"Live Action {episode}",
                series_title="ONE PIECE",
                viewed_at=1700000000 + episode,
            )
            for episode in range(1, 9)
        ] + [
            self._record(
                "tmdb-anime",
                2,
                episode,
                tvdb_id="tvdb-anime",
                title=f"Anime {episode}",
                series_title="One Piece",
                viewed_at=1700001000 + episode,
            )
            for episode in range(1, 9)
        ]
        importer._tv_metadata_cache = {
            "tmdb-live-action": self._metadata(
                "tmdb-live-action",
                "ONE PIECE",
                seasons={2: range(1, 9)},
            ),
            "tmdb-anime": self._metadata(
                "tmdb-anime",
                "One Piece",
                tvdb_id="tvdb-anime",
                seasons={1: range(1, 37)},
            ),
        }

        importer._build_bulk_media()

        self.assertEqual(len(importer.bulk_media[MediaTypes.TV.value]), 1)
        self.assertEqual(len(importer.bulk_media[MediaTypes.SEASON.value]), 1)
        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 8)
        self.assertEqual(
            Anime.objects.get(user=self.user, item__media_id="21").progress,
            8,
        )
        self.assertFalse(
            any("season 2 not found" in warning for warning in importer.warnings),
        )
        self.assertFalse(
            Item.objects.filter(
                source=Sources.TMDB.value,
                media_id="tmdb-anime",
                media_type__in=[MediaTypes.TV.value, MediaTypes.SEASON.value],
            ).exists(),
        )

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    @patch("integrations.imports.plex.app.providers.mal.anime")
    def test_anime_mapping_advances_to_highest_imported_episode(
        self,
        mock_mal,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """Multiple Plex anime history rows should not stop at the first episode."""
        mock_mal.return_value = {
            "title": "Progress Anime",
            "image": "https://example.com/progress.jpg",
            "max_progress": 91,
        }
        self._create_mal_mapping("91", Sources.TVDB.value, "tvdb-progress", season=3)
        importer = self._importer()
        importer._episode_records = [
            self._record(
                "tmdb-progress",
                3,
                episode,
                tvdb_id="tvdb-progress",
                viewed_at=1700010000 + episode,
            )
            for episode in range(1, 90)
        ]
        importer._tv_metadata_cache = {
            "tmdb-progress": self._metadata(
                "tmdb-progress",
                "Progress Anime",
                tvdb_id="tvdb-progress",
                seasons={1: range(1, 13)},
            ),
        }

        importer._build_bulk_media()

        self.assertEqual(
            Anime.objects.get(user=self.user, item__media_id="91").progress,
            89,
        )
        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 0)

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch(
        "integrations.imports.plex.app.providers.tvdb.series_has_anime_genre",
        return_value=True,
    )
    @patch("integrations.imports.plex.app.providers.tvdb.tv")
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=True)
    def test_unmapped_anime_special_is_skipped_without_tv_progress(
        self,
        _mock_tvdb_enabled,
        mock_tvdb_tv,
        _mock_has_anime_genre,
        _mock_mapping_data,
    ):
        """Season-0 anime rows need explicit mapping and should not corrupt TV rows."""
        mock_tvdb_tv.return_value = {
            "title": "Special Anime",
            "genres": ["Anime"],
            "provider_external_ids": {"mal_id": "999"},
        }
        importer = self._importer()
        importer._episode_records = [
            self._record(
                "tmdb-special",
                0,
                1,
                tvdb_id="tvdb-special",
                title="Special",
                series_title="Special Anime",
            )
        ]
        importer._tv_metadata_cache = {
            "tmdb-special": self._metadata(
                "tmdb-special",
                "Special Anime",
                tvdb_id="tvdb-special",
                seasons={0: [1]},
            ),
        }

        importer._build_bulk_media()

        self.assertFalse(Anime.objects.filter(user=self.user).exists())
        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 0)
        self.assertIn("no MAL episode mapping found", "\n".join(importer.warnings))

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_normal_tv_import_creates_all_history_episodes(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """A normal TV show with 16 watched entries should import all 16 episodes."""
        importer = self._importer()
        importer._episode_records = [
            self._record(
                "tmdb-tv",
                1,
                episode,
                title=f"Episode {episode}",
                series_title="Sixteen Episode Show",
                viewed_at=1700020000 + episode,
            )
            for episode in range(1, 17)
        ]
        importer._tv_metadata_cache = {
            "tmdb-tv": self._metadata(
                "tmdb-tv",
                "Sixteen Episode Show",
                seasons={1: range(1, 17)},
            ),
        }

        importer._build_bulk_media()

        self.assertEqual(len(importer.bulk_media[MediaTypes.TV.value]), 1)
        self.assertEqual(len(importer.bulk_media[MediaTypes.SEASON.value]), 1)
        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 16)
        self.assertFalse(Anime.objects.filter(user=self.user).exists())

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    @patch("integrations.imports.plex.plex_api.fetch_section_all_items")
    def test_library_ratings_do_not_mark_unwatched_movies_completed(
        self,
        mock_fetch_section_items,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """Ratings/collection scans alone must not create watched Movie rows."""
        mock_fetch_section_items.return_value = (
            [
                {
                    "title": "Unwatched Rated Movie",
                    "userRating": 8,
                    "Guid": [{"id": "com.plexapp.agents.themoviedb://12345?lang=en"}],
                }
            ],
            1,
        )
        importer = self._importer()
        importer._import_ratings_from_library(
            {
                "id": "1",
                "key": "1",
                "title": "Movies",
                "type": "movie",
            },
            "http://plex",
            token="token",
        )
        importer._build_bulk_media()

        self.assertFalse(Movie.objects.filter(user=self.user).exists())
        self.assertEqual(
            importer._library_ratings[("tmdb", "12345")],
            8,
        )

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    @patch("integrations.imports.plex.app.providers.tmdb.find")
    def test_tvdb_numbering_remapped_to_tmdb(
        self,
        mock_find,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """An episode-level Guid should recover TMDB numbering for split seasons."""
        mock_find.return_value = {
            "tv_episode_results": [
                {"show_id": "tmdb-split", "season_number": 3, "episode_number": 1},
            ],
        }
        importer = self._importer()
        record = self._record(
            "tmdb-split",
            2,
            8,
            series_title="Split Show",
        )
        record["external_ids"]["tvdb_id"] = "9000123"
        importer._episode_records = [record]
        importer._tv_metadata_cache = {
            "tmdb-split": self._metadata(
                "tmdb-split",
                "Split Show",
                seasons={2: range(1, 8), 3: range(1, 12)},
            ),
        }

        importer._build_bulk_media()

        episodes = importer.bulk_media[MediaTypes.EPISODE.value]
        self.assertEqual(len(episodes), 1)
        self.assertEqual(episodes[0].item.season_number, 3)
        self.assertEqual(episodes[0].item.episode_number, 1)
        self.assertFalse(
            any("not found" in warning for warning in importer.warnings),
        )

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_cumulative_numbering_remap_for_split_seasons(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """TVDB S2E8 should land on TMDB S3E1 when TMDB splits the season."""
        importer = self._importer()
        record = self._record(
            "tmdb-demon",
            2,
            8,
            series_title="Demon Slayer",
        )
        importer._episode_records = [record]
        metadata = self._metadata(
            "tmdb-demon",
            "Demon Slayer",
            seasons={2: range(1, 8), 3: range(1, 12)},
        )
        metadata["related"] = {
            "seasons": [
                {"season_number": 1, "episode_count": 26},
                {"season_number": 2, "episode_count": 7},
                {"season_number": 3, "episode_count": 11},
            ],
        }
        importer._tv_metadata_cache = {"tmdb-demon": metadata}

        importer._build_bulk_media()

        episodes = importer.bulk_media[MediaTypes.EPISODE.value]
        self.assertEqual(len(episodes), 1)
        self.assertEqual(episodes[0].item.season_number, 3)
        self.assertEqual(episodes[0].item.episode_number, 1)
        self.assertFalse(
            any("not found" in warning for warning in importer.warnings),
        )

    @patch(
        "integrations.webhooks.anime_mappings.fetch_mapping_data",
        return_value={
            "tvdb_show:305089:s4": {
                "tmdb_show:tmdb-rezero:s1": {"1-19": "67-85"},
            },
        },
    )
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_anibridge_numbering_remap_for_anime_split_season(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """Plex import maps Re:Zero TVDB S4E19 onto TMDB S1E85."""
        self.user.anime_enabled = True
        self.user.save(update_fields=["anime_enabled"])
        importer = self._importer()
        importer._episode_records = [
            self._record(
                "tmdb-rezero",
                4,
                19,
                tvdb_id="305089",
                series_title="Re:ZERO",
            ),
        ]
        importer._tv_metadata_cache = {
            "tmdb-rezero": self._metadata(
                "tmdb-rezero",
                "Re:ZERO",
                tvdb_id="305089",
                seasons={1: range(1, 86)},
            ),
        }

        importer._build_bulk_media()

        episodes = importer.bulk_media[MediaTypes.EPISODE.value]
        self.assertEqual(len(episodes), 1)
        self.assertEqual(episodes[0].item.season_number, 1)
        self.assertEqual(episodes[0].item.episode_number, 85)
        self.assertFalse(
            any("numbering mismatch" in warning for warning in importer.warnings),
        )

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    @patch("integrations.imports.plex.app.providers.mal.anime")
    def test_anime_routing_not_blocked_by_stale_global_items(
        self,
        mock_mal,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """A leftover global TV Item must not pin another user's show to TV."""
        mock_mal.return_value = {
            "title": "Stale Item Anime",
            "image": "https://example.com/stale.jpg",
            "max_progress": 12,
        }
        # Global TV item from an old/buggy import; this user has no TV row.
        Item.objects.create(
            media_id="tmdb-stale",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Stale Item Anime",
            image="https://example.com/stale.jpg",
        )
        self._create_mal_mapping("777", Sources.TVDB.value, "tvdb-stale", season=1)
        importer = self._importer()
        importer._episode_records = [
            self._record(
                "tmdb-stale",
                1,
                1,
                series_title="Stale Item Anime",
            ),
        ]
        importer._tv_metadata_cache = {
            "tmdb-stale": self._metadata(
                "tmdb-stale",
                "Stale Item Anime",
                tvdb_id="tvdb-stale",
                seasons={1: range(1, 13)},
            ),
        }

        importer._build_bulk_media()

        self.assertTrue(
            Anime.objects.filter(user=self.user, item__media_id="777").exists(),
        )
        self.assertEqual(len(importer.bulk_media[MediaTypes.TV.value]), 0)
        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 0)

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    @patch("integrations.imports.plex.app.providers.mal.anime")
    def test_user_tracked_tv_show_stays_tv(
        self,
        mock_mal,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """A show the user tracks as TV must not be rerouted to anime."""
        mock_mal.return_value = {
            "title": "Tracked Show",
            "image": "https://example.com/tracked.jpg",
            "max_progress": 12,
        }
        tv_item = Item.objects.create(
            media_id="tmdb-tracked",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Tracked Show",
            image="https://example.com/tracked.jpg",
        )
        TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self._create_mal_mapping("778", Sources.TVDB.value, "tvdb-tracked", season=1)
        importer = self._importer()
        importer._episode_records = [
            self._record(
                "tmdb-tracked",
                1,
                1,
                series_title="Tracked Show",
            ),
        ]
        importer._tv_metadata_cache = {
            "tmdb-tracked": self._metadata(
                "tmdb-tracked",
                "Tracked Show",
                tvdb_id="tvdb-tracked",
                seasons={1: range(1, 13)},
            ),
        }

        importer._build_bulk_media()

        self.assertFalse(
            Anime.objects.filter(user=self.user, item__media_id="778").exists(),
        )
        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 1)

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    @patch("integrations.imports.plex.app.providers.mal.anime")
    def test_anime_section_hint_routes_to_anime(
        self,
        mock_mal,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """Records from an anime library route to anime despite TV tracking."""
        mock_mal.return_value = {
            "title": "Hinted Anime",
            "image": "https://example.com/hinted.jpg",
            "max_progress": 12,
        }
        tv_item = Item.objects.create(
            media_id="tmdb-hinted",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Hinted Anime",
            image="https://example.com/hinted.jpg",
        )
        TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self._create_mal_mapping("779", Sources.TVDB.value, "tvdb-hinted", season=1)
        importer = self._importer()
        record = self._record(
            "tmdb-hinted",
            1,
            1,
            series_title="Hinted Anime",
        )
        record["anime_section"] = True
        importer._episode_records = [record]
        importer._tv_metadata_cache = {
            "tmdb-hinted": self._metadata(
                "tmdb-hinted",
                "Hinted Anime",
                tvdb_id="tvdb-hinted",
                seasons={1: range(1, 13)},
            ),
        }

        importer._build_bulk_media()

        self.assertTrue(
            Anime.objects.filter(user=self.user, item__media_id="779").exists(),
        )
        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 0)

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_unmappable_anime_marked_anime_library_type(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """Anime-library shows without a MAL mapping land in the anime view."""
        importer = self._importer()
        record = self._record(
            "tmdb-unmapped",
            1,
            1,
            series_title="Unmapped Anime",
        )
        record["anime_section"] = True
        importer._episode_records = [record]
        importer._tv_metadata_cache = {
            "tmdb-unmapped": self._metadata(
                "tmdb-unmapped",
                "Unmapped Anime",
                seasons={1: range(1, 13)},
            ),
        }

        importer._build_bulk_media()

        tv_rows = importer.bulk_media[MediaTypes.TV.value]
        self.assertEqual(len(tv_rows), 1)
        self.assertEqual(
            tv_rows[0].item.library_media_type,
            MediaTypes.ANIME.value,
        )
        episodes = importer.bulk_media[MediaTypes.EPISODE.value]
        self.assertEqual(len(episodes), 1)
        self.assertEqual(
            episodes[0].item.library_media_type,
            MediaTypes.ANIME.value,
        )


class TestPlexPostImportSideEffects(TestCase):
    """Plex imports should refresh dependent caches and queue collection refresh."""

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="plexsideeffects")

    @patch("integrations.tasks.update_collection_metadata_from_plex.apply_async")
    @patch("app.statistics_cache.invalidate_all_statistics_days")
    @patch("app.history_cache.invalidate_history_cache")
    @patch("integrations.tasks._media_imports.events.tasks.reload_calendar.delay")
    @patch("integrations.imports.plex.importer")
    def test_plex_import_schedules_history_statistics_and_collection_refresh(
        self,
        mock_importer,
        mock_reload_calendar,
        mock_invalidate_history,
        mock_schedule_stats,
        mock_collection_refresh,
    ):
        mock_importer.return_value = ({"created": 1}, "")

        result = tasks.import_media(mock_importer, "all", self.user.id, "new")

        self.assertIn("1 created", result)
        mock_reload_calendar.assert_called_once()
        mock_invalidate_history.assert_called_once_with(self.user.id, force=True)
        mock_schedule_stats.assert_called_once_with(
            self.user.id, reason="media_import"
        )
        mock_collection_refresh.assert_called_once_with(
            args=("all", self.user.id),
            countdown=60,
        )

    @patch("integrations.tasks.update_collection_metadata_from_plex.apply_async")
    @patch("app.statistics_cache.invalidate_all_statistics_days")
    @patch("app.history_cache.invalidate_history_cache")
    @patch("integrations.tasks._media_imports.events.tasks.reload_calendar.delay")
    @patch("integrations.imports.plex.importer")
    def test_import_that_creates_nothing_does_not_reload_the_calendar(
        self,
        mock_importer,
        mock_reload_calendar,
        mock_invalidate_history,
        mock_schedule_stats,
        mock_collection_refresh,
    ):
        """Recurring importers poll every 2 hours and usually import nothing.

        Firing an unscoped global calendar reload each time re-walked the whole
        library and monopolised the single celery-queue worker for no benefit.
        """
        mock_importer.return_value = ({"movie": 0, "tv": 0}, "")

        tasks.import_media(mock_importer, "all", self.user.id, "new")

        mock_reload_calendar.assert_not_called()
        # No tracked rows changed, so the existing history/statistics payloads
        # remain valid and recurring polling must not rebuild them.
        mock_invalidate_history.assert_not_called()
        mock_schedule_stats.assert_not_called()


class TestPlexUsernameImportBehavior(TestCase):
    """Plex imports must not rewrite the user's configured username filters."""

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="plex-import-user")
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="server-user",
            plex_account_id="9999",
        )
        self.user.plex_usernames = "user1, user2"
        self.user.save(update_fields=["plex_usernames"])

    def test_successful_import_preserves_explicit_username_list(self):
        """A completed import must not add the connected server account."""
        with (
            patch("integrations.imports.plex.plex_api.list_users", return_value=[]),
            patch(
                "integrations.imports.plex.plex_api.list_sections",
                return_value=[
                    {
                        "id": "1",
                        "machine_identifier": "machine",
                        "title": "Movies",
                        "type": "movie",
                        "uri": "http://plex",
                    }
                ],
            ),
            patch(
                "integrations.imports.plex.plex_api.list_resources",
                return_value=[
                    {
                        "machine_identifier": "machine",
                        "connections": [{"uri": "http://plex"}],
                    }
                ],
            ),
            patch(
                "integrations.imports.plex.plex_api.fetch_history",
                return_value=([], 0),
            ),
            patch(
                "integrations.imports.plex.plex_api.fetch_section_all_items",
                return_value=([], 0),
            ),
        ):
            plex.importer("all", self.user, "new")

        self.user.refresh_from_db()
        self.assertEqual(self.user.plex_usernames, "user1, user2")

    def test_failed_import_preserves_explicit_username_list(self):
        """An early Plex failure must not add the connected server account."""
        from integrations.plex import PlexAuthError

        with (
            patch("integrations.imports.plex.plex_api.list_users", return_value=[]),
            patch(
                "integrations.imports.plex.plex_api.list_resources",
                side_effect=PlexAuthError("token expired"),
            ),
        ):
            with self.assertRaises(helpers.MediaImportError):
                plex.importer("all", self.user, "new")

        self.user.refresh_from_db()
        self.assertEqual(self.user.plex_usernames, "user1, user2")

    def test_empty_username_list_uses_connected_account_without_persisting(self):
        """An empty list still filters to the connected account without saving it."""
        self.user.plex_usernames = ""
        self.user.save(update_fields=["plex_usernames"])
        importer = PlexHistoryImporter(
            user=self.user,
            account=self.account,
            mode="new",
            library="all",
        )

        with patch("integrations.imports.plex.plex_api.list_users", return_value=[]):
            importer._init_allowed_usernames()
            importer._init_allowed_account_ids()

        self.assertEqual(importer._allowed_usernames, ["server-user"])
        self.assertEqual(importer._allowed_account_ids, {"9999"})
        self.assertTrue(importer._is_allowed_history_user({"accountID": "9999"}))
        self.user.refresh_from_db()
        self.assertEqual(self.user.plex_usernames, "")


class TestPlexMultiServerImport(TestCase):
    """Tests for multi-server / shared-library import resilience."""

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="multiserveruser")
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="personal-token",
            plex_username="multiserveruser",
            plex_account_id="9999",
        )
        self.user.plex_usernames = "multiserveruser"
        self.user.save()

    # ------------------------------------------------------------------
    # Test 1: section access_token is used instead of the personal token
    # ------------------------------------------------------------------
    @patch("integrations.imports.plex.plex_api.fetch_section_all_items")
    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch("integrations.imports.plex.plex_api.list_users")
    @patch("integrations.imports.plex.plex_api.fetch_history")
    @patch("integrations.imports.plex.plex_api.list_resources")
    @patch("integrations.imports.plex.plex_api.list_sections")
    @patch("integrations.imports.plex.plex_api.fetch_account")
    def test_friend_server_section_uses_server_access_token(
        self,
        mock_fetch_account,
        mock_list_sections,
        mock_list_resources,
        mock_fetch_history,
        mock_list_users,
        mock_fetch_metadata,
        mock_fetch_section_items,
    ):
        """fetch_history must be called with the section's access_token, not the personal token."""
        mock_fetch_account.return_value = {"id": "9999"}
        mock_list_users.return_value = []
        mock_fetch_metadata.return_value = None
        mock_fetch_section_items.return_value = ([], 0)

        # Section from a friend's server carries a server-specific access_token
        friend_token = "friend-server-token"
        mock_list_sections.return_value = [
            {
                "id": "5",
                "machine_identifier": "friend-machine",
                "title": "Friend Movies",
                "type": "movie",
                "access_token": friend_token,
                "uri": "http://friend-plex",
            }
        ]
        mock_list_resources.return_value = [
            {
                "machine_identifier": "friend-machine",
                "access_token": friend_token,
                "connections": [{"uri": "http://friend-plex"}],
            }
        ]
        mock_fetch_history.return_value = ([], 0)

        plex.importer("friend-machine::5", self.user, "new")

        # The token passed to fetch_history must be the friend-server token
        calls = mock_fetch_history.call_args_list
        self.assertTrue(len(calls) >= 1, "fetch_history should have been called")
        for call in calls:
            token_used = call[0][0]
            self.assertEqual(
                token_used,
                friend_token,
                f"Expected friend-server token, got '{token_used}'",
            )

    # ------------------------------------------------------------------
    # Test 2: auth failure on one section becomes a warning, not a crash
    # ------------------------------------------------------------------
    @patch("integrations.imports.plex.plex_api.fetch_section_all_items")
    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch("integrations.imports.plex.plex_api.list_users")
    @patch("integrations.imports.plex.plex_api.fetch_history")
    @patch("integrations.imports.plex.plex_api.list_resources")
    @patch("integrations.imports.plex.plex_api.list_sections")
    @patch("integrations.imports.plex.plex_api.fetch_account")
    def test_section_auth_failure_becomes_warning_not_exception(
        self,
        mock_fetch_account,
        mock_list_sections,
        mock_list_resources,
        mock_fetch_history,
        mock_list_users,
        mock_fetch_metadata,
        mock_fetch_section_items,
    ):
        """A PlexAuthError from a single section must not abort the whole import."""
        from integrations.plex import PlexAuthError

        mock_fetch_account.return_value = {"id": "9999"}
        mock_list_users.return_value = []
        mock_fetch_metadata.return_value = None
        mock_fetch_section_items.return_value = ([], 0)

        mock_list_sections.return_value = [
            {
                "id": "1",
                "machine_identifier": "my-machine",
                "title": "My Movies",
                "type": "movie",
                "access_token": "my-token",
                "server_name": "My Server",
                "uri": "http://my-plex",
            },
            {
                "id": "2",
                "machine_identifier": "friend-machine",
                "title": "Friend TV",
                "type": "show",
                "access_token": "bad-friend-token",
                "server_name": "Friend Server",
                "uri": "http://friend-plex",
            },
        ]
        mock_list_resources.return_value = [
            {
                "machine_identifier": "my-machine",
                "access_token": "my-token",
                "connections": [{"uri": "http://my-plex"}],
            },
            {
                "machine_identifier": "friend-machine",
                "access_token": "bad-friend-token",
                "connections": [{"uri": "http://friend-plex"}],
            },
        ]

        def history_side_effect(token, uri, *args, **kwargs):
            if "friend" in uri:
                raise PlexAuthError("token rejected by friend server")
            return ([], 0)

        mock_fetch_history.side_effect = history_side_effect

        # Should not raise — auth failure on one section must become a warning
        counts, warnings = plex.importer("all", self.user, "new")

        self.assertIn("Friend TV", warnings)
        self.assertIn("Friend Server", warnings)


class TestOverwriteMetadataFailureSafety(TestCase):
    """Regression tests for issue #252: overwrite import must not permanently delete media
    when TMDB metadata is unavailable (404) or when the import aborts mid-run.
    """

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="testuser")
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="testuser",
            plex_account_id="111",
        )
        self.user.plex_usernames = "testuser"
        self.user.save()

    def _make_base_patches(self):
        """Return common patcher objects used by every test in this class."""
        return [
            patch(
                "integrations.imports.plex.plex_api.fetch_account",
                return_value={"id": "111"},
            ),
            patch("integrations.imports.plex.plex_api.list_users", return_value=[]),
            patch(
                "integrations.imports.plex.plex_api.fetch_metadata", return_value=None
            ),
            patch(
                "integrations.imports.plex.plex_api.fetch_section_all_items",
                return_value=([], 0),
            ),
            patch(
                "integrations.imports.plex.plex_api.list_sections",
                return_value=[
                    {
                        "id": "1",
                        "machine_identifier": "m",
                        "title": "TV",
                        "type": "show",
                    },
                ],
            ),
            patch(
                "integrations.imports.plex.plex_api.list_resources",
                return_value=[
                    {
                        "machine_identifier": "m",
                        "connections": [{"uri": "http://plex"}],
                    },
                ],
            ),
        ]

    def test_tv_show_preserved_when_tmdb_returns_404_in_overwrite(self):
        """A TV show that TMDB can no longer resolve (404) must survive an overwrite import."""
        # Pre-create the show in Floppy as if previously imported
        item = Item.objects.create(
            media_id="9999",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="For All Mankind",
        )
        tv = TV.objects.create(
            user=self.user, item=item, status=Status.IN_PROGRESS.value
        )

        episode_history_entry = {
            "type": "episode",
            "grandparentTitle": "For All Mankind",
            "parentIndex": 1,
            "index": 1,
            "guid": "tmdb://9999",
            "viewedAt": 1700000000,
            "accountID": "111",
        }

        def metadata_side_effect(media_type, media_id, source, **kwargs):
            # Simulate TMDB returning 404 for this show
            from app.providers.services import ProviderAPIError

            err = ProviderAPIError("tmdb", Exception("Not Found"))
            err.status_code = 404
            raise err

        patches = self._make_base_patches() + [
            patch(
                "integrations.imports.plex.plex_api.fetch_history",
                return_value=([episode_history_entry], 1),
            ),
            patch(
                "integrations.imports.plex.services.get_media_metadata",
                side_effect=metadata_side_effect,
            ),
            patch(
                "integrations.imports.plex.services.search",
                return_value={"results": []},
            ),
        ]
        for p in patches:
            p.start()
        try:
            plex.importer("m::1", self.user, "overwrite")
        finally:
            for p in patches:
                p.stop()

        # The show must still exist — it could not be re-created so it should not have been deleted
        self.assertTrue(
            TV.objects.filter(user=self.user, item__media_id="9999").exists(),
            "TV show was deleted during overwrite import despite TMDB 404 — data loss bug",
        )

    def test_tv_show_preserved_when_tmdb_raises_during_metadata_warm(self):
        """If TMDB raises a non-404 error during metadata warm-up, the import must abort
        before deleting any existing records.
        """
        item = Item.objects.create(
            media_id="8888",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="For All Mankind",
        )
        tv = TV.objects.create(
            user=self.user, item=item, status=Status.IN_PROGRESS.value
        )

        episode_history_entry = {
            "type": "episode",
            "grandparentTitle": "For All Mankind",
            "parentIndex": 1,
            "index": 1,
            "guid": "tmdb://8888",
            "viewedAt": 1700000000,
            "accountID": "111",
        }

        call_count = {"n": 0}

        def metadata_side_effect(media_type, media_id, source, **kwargs):
            call_count["n"] += 1
            from app.providers.services import ProviderAPIError

            err = ProviderAPIError("tmdb", Exception("Rate limit exceeded"))
            err.status_code = 429
            raise err

        patches = self._make_base_patches() + [
            patch(
                "integrations.imports.plex.plex_api.fetch_history",
                return_value=([episode_history_entry], 1),
            ),
            patch(
                "integrations.imports.plex.services.get_media_metadata",
                side_effect=metadata_side_effect,
            ),
            patch(
                "integrations.imports.plex.services.search",
                return_value={"results": []},
            ),
        ]
        started = [p.start() for p in patches]
        try:
            with self.assertRaises(Exception):
                plex.importer("m::1", self.user, "overwrite")
        finally:
            for p in patches:
                p.stop()

        # The show must survive — the import should have aborted before cleanup
        self.assertTrue(
            TV.objects.filter(user=self.user, item__media_id="8888").exists(),
            "TV show was deleted before TMDB error propagated — delete happened too early",
        )


class TestPlexIdentityAndScorePreservation(TestCase):
    """Friend-server identity filtering and overwrite-mode score preservation."""

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="identityuser")
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="identityuser",
            plex_account_id="111",
        )
        self.user.plex_usernames = "identityuser"
        self.user.save()

    def _importer(self, mode="new"):
        return PlexHistoryImporter(
            user=self.user,
            account=self.account,
            mode=mode,
            library="machine::1",
        )

    def _configured_importer(self, *, owned):
        importer = self._importer()
        importer._allowed_usernames = ["identityuser"]
        importer._allowed_account_ids = {"111"}
        importer._current_server_owned = owned
        return importer

    def test_episode_order_identity_check_is_cached(self):
        """A normal import must not query active orders once per episode."""
        importer = self._importer()

        with self.assertNumQueries(1):
            self.assertFalse(importer._has_active_episode_order("123", "tmdb"))
            self.assertFalse(importer._has_active_episode_order("456", "tmdb"))

    def test_friend_server_owner_history_skipped(self):
        """Treat accountID 1 on a shared server as the friend, never this user."""
        importer = self._configured_importer(owned=False)

        allowed = importer._is_allowed_history_user({"accountID": "1"})

        self.assertFalse(allowed)
        self.assertEqual(importer._skipped_user_count, 1)

    def test_owned_server_owner_history_imported(self):
        """Treat accountID 1 on the user's own server as the user."""
        importer = self._configured_importer(owned=True)

        allowed = importer._is_allowed_history_user({"accountID": "1"})

        self.assertTrue(allowed)
        self.assertEqual(importer._skipped_user_count, 0)

    def test_unverified_identity_skipped_on_shared_server(self):
        """Without filters, shared-server history must not import blindly."""
        importer = self._importer()
        importer._allowed_usernames = []
        importer._account_id = None
        importer._current_server_owned = False

        allowed = importer._is_allowed_history_user({"accountID": "5"})

        self.assertFalse(allowed)
        self.assertTrue(
            any("Could not verify" in warning for warning in importer.warnings),
        )

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_overwrite_import_preserves_yamtrack_scores(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """Scores set in Floppy survive periodic overwrite imports."""
        movie_item, _ = Item.objects.get_or_create(
            media_id="501",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            defaults={"title": "Scored Movie", "image": "https://example.com/m.jpg"},
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            score=9.5,
        )
        tv_item, _ = Item.objects.get_or_create(
            media_id="601",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={"title": "Scored Show", "image": "https://example.com/t.jpg"},
        )
        tv_row = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=8.0,
        )
        season_item, _ = Item.objects.get_or_create(
            media_id="601",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            defaults={"title": "Scored Show", "image": "https://example.com/t.jpg"},
        )
        Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv_row,
            status=Status.IN_PROGRESS.value,
            score=7.0,
        )

        importer = self._importer(mode="overwrite")
        importer.to_delete[MediaTypes.MOVIE.value][Sources.TMDB.value].add("501")
        importer.to_delete[MediaTypes.TV.value][Sources.TMDB.value].add("601")
        importer._capture_existing_scores()
        helpers.cleanup_existing_media(importer.to_delete, self.user)

        watched_at = timezone.now().replace(second=0, microsecond=0)
        importer._movie_records = [
            {
                "tmdb_id": "501",
                "imdb_id": None,
                "watched_at": watched_at,
                "rating": None,
                "title": "Scored Movie",
            },
        ]
        importer._movie_metadata_cache = {
            "501": {
                "media_id": "501",
                "title": "Scored Movie",
                "image": "https://example.com/m.jpg",
            },
        }
        importer._episode_records = [
            {
                "tmdb_id": "601",
                "external_ids": {},
                "season_number": 1,
                "episode_number": 1,
                "watched_at": watched_at,
                "viewed_at_ts": None,
                "plex_rating_key": "rk601",
                "rating": None,
                "title": "Episode 1",
                "series_title": "Scored Show",
                "guid": None,
            },
        ]
        importer._tv_metadata_cache = {
            "601": {
                "media_id": "601",
                "title": "Scored Show",
                "original_title": "Scored Show",
                "localized_title": "Scored Show",
                "image": "https://example.com/t.jpg",
                "season/1": {
                    "image": "https://example.com/t-s1.jpg",
                    "max_progress": 10,
                    "episodes": [{"episode_number": 1}],
                },
            },
        }

        importer._build_bulk_media()

        movie_obj = importer.bulk_media[MediaTypes.MOVIE.value][0]
        self.assertEqual(movie_obj.score, 9.5)
        tv_obj = importer.bulk_media[MediaTypes.TV.value][0]
        self.assertEqual(tv_obj.score, 8.0)
        season_obj = importer.bulk_media[MediaTypes.SEASON.value][0]
        self.assertEqual(season_obj.score, 7.0)

    @patch("integrations.imports.plex.services.search")
    @patch("integrations.webhooks.base.app.providers.tmdb.search")
    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    def test_title_fallback_uses_grandparent_show_ids(
        self,
        mock_fetch_metadata,
        mock_tmdb_search,
        mock_services_search,
    ):
        """Show-level Plex Guids resolve the show before any title search."""
        mock_fetch_metadata.return_value = {
            "type": "show",
            "title": "ONE PIECE",
            "year": 2023,
            "Guid": [{"id": "tmdb://111110"}],
        }
        importer = self._importer()
        importer._current_section_uri = "http://plex"
        metadata = {
            "type": "episode",
            "title": "Romance Dawn",
            "grandparentTitle": "ONE PIECE",
            "grandparentRatingKey": "gp1",
            "parentIndex": 1,
            "index": 1,
            "viewedAt": 1700000000,
            "ratingKey": "rk-op-1",
        }
        ids = {
            "tmdb_id": None,
            "tvdb_id": None,
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        recorded = importer._record_episode_entry(metadata, ids)

        self.assertTrue(recorded)
        self.assertEqual(importer._episode_records[0]["tmdb_id"], "111110")
        mock_tmdb_search.assert_not_called()
        mock_services_search.assert_not_called()

    @patch("integrations.webhooks.base.app.providers.tmdb.search")
    @patch("integrations.imports.plex.services.search")
    @patch("integrations.webhooks.base.app.providers.tmdb.find")
    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    def test_tv_history_prefers_show_guids_before_title_search(
        self,
        mock_fetch_metadata,
        mock_tmdb_find,
        mock_services_search,
        mock_tmdb_search,
    ):
        """TV history must use Plex show IDs before its ambiguous title fallback."""
        tv_item = Item.objects.create(
            title="Reacher",
            media_id="108978",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/reacher.jpg",
        )
        existing_tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        def fetch_metadata(_token, _uri, rating_key):
            if str(rating_key) == "28795":
                return {
                    "type": "show",
                    "title": "Reacher",
                    "year": 2022,
                    "Guid": [
                        {"id": "imdb://tt9288030"},
                        {"id": "tmdb://108978"},
                        {"id": "tvdb://366924"},
                    ],
                }
            return {
                "type": "episode",
                "Guid": [{"id": "plex://episode/reacher"}],
            }

        mock_fetch_metadata.side_effect = fetch_metadata
        mock_tmdb_find.return_value = {"tv_results": [{"id": "108978"}]}
        mock_services_search.return_value = {
            "results": [{"media_id": "273207", "title": "Reacher"}],
        }
        mock_tmdb_search.return_value = {
            "results": [{"media_id": "273207", "title": "Reacher"}],
        }

        importer = self._importer()
        importer._current_section_uri = "http://plex"
        for episode_number in range(1, 5):
            importer._process_entry(
                {
                    "type": "episode",
                    "title": f"Reacher S04E{episode_number:02d}",
                    "grandparentTitle": "Reacher",
                    "grandparentKey": "/library/metadata/28795",
                    "parentIndex": 4,
                    "index": episode_number,
                    "ratingKey": f"episode-rk-{episode_number}",
                    "guid": "plex://episode/reacher",
                    "accountID": "111",
                    "viewedAt": 1700000000 + episode_number,
                },
                "http://plex",
                "show",
            )

        self.assertEqual(len(importer._episode_records), 4)
        self.assertEqual(
            {record["tmdb_id"] for record in importer._episode_records},
            {"108978"},
        )
        self.assertEqual(
            {record["tvdb_show_id"] for record in importer._episode_records},
            {"366924"},
        )
        mock_services_search.assert_not_called()
        mock_tmdb_search.assert_not_called()

        importer._tv_metadata_cache = {
            "108978": {
                "media_id": "108978",
                "title": "Reacher",
                "original_title": "Reacher",
                "localized_title": "Reacher",
                "image": "https://example.com/reacher.jpg",
                "tvdb_id": "366924",
                "season/4": {
                    "image": "https://example.com/reacher-s4.jpg",
                    "episodes": [
                        {"episode_number": episode_number}
                        for episode_number in range(1, 5)
                    ],
                },
            },
        }
        importer._build_bulk_media()

        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 4)
        self.assertEqual(
            importer.bulk_media[MediaTypes.SEASON.value][0].related_tv.pk,
            existing_tv.pk,
        )
        self.assertFalse(Item.objects.filter(media_id="273207").exists())
    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    def test_show_level_tmdb_id_is_not_re_resolved_via_tvdb_episode_result(
        self,
        mock_fetch_metadata,
    ):
        """A show-level TVDB ID must not override Plex's show-level TMDB ID."""
        mock_fetch_metadata.return_value = {
            "type": "show",
            "title": "Grey's Anatomy",
            "year": 2005,
            "Guid": [
                {"id": "imdb://tt0413573"},
                {"id": "tmdb://1416"},
                {"id": "tvdb://73762"},
            ],
        }
        importer = self._importer()
        importer._current_section_uri = "http://plex"
        importer.processor._find_tv_media_id = mock.Mock(
            side_effect=[
                ("1416", None, None),
                ("2221", None, None),
            ],
        )
        metadata = {
            "type": "episode",
            "title": "Get Lucky",
            "grandparentTitle": "Grey's Anatomy",
            "grandparentRatingKey": "gp1",
            "parentIndex": 22,
            "index": 12,
            "viewedAt": 1700000000,
            "ratingKey": "rk-ga-1",
        }
        ids = {
            "tmdb_id": "1416",
            "tvdb_id": None,
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        recorded = importer._record_episode_entry(metadata, ids)

        self.assertTrue(recorded)
        self.assertEqual(importer._episode_records[0]["tmdb_id"], "1416")
        importer.processor._find_tv_media_id.assert_called_once()

    def _episode_row(self, **extra):
        return {
            "type": "episode",
            "title": "Night of the Lizard",
            "grandparentTitle": "Spider-Man",
            "parentIndex": 1,
            "index": 2,
            "viewedAt": 1723919050,
            "ratingKey": "rk-876",
            **extra,
        }

    @patch("app.providers.tvdb.enabled", return_value=False)
    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_results": [], "tv_episode_results": []},
    )
    def test_episode_tmdb_id_is_never_used_as_show_id(self, *_mocks):
        """An unresolved episode must not become /tv/<episode tmdb id> (#876)."""
        importer = self._importer()
        ids = {
            "tmdb_id": "999001",
            "tvdb_id": "283512",
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        recorded = importer._record_episode_entry(self._episode_row(), ids)

        self.assertFalse(recorded)
        self.assertEqual(importer._episode_records, [])

    def _show_metadata(self):
        return {
            "type": "show",
            "title": "Spider-Man",
            "year": 1994,
            "Guid": [{"id": "tmdb://888"}],
        }

    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch("app.providers.tmdb.find")
    def test_tvdb_episode_id_colliding_with_a_series_is_ignored(
        self,
        mock_find,
        mock_fetch_metadata,
    ):
        """A TVDB episode ID that is also a series ID must not pick that series."""
        mock_find.return_value = {
            "tv_results": [{"id": 5555}],
            "tv_episode_results": [],
        }
        mock_fetch_metadata.return_value = self._show_metadata()
        importer = self._importer()
        importer._current_section_uri = "http://plex"
        ids = {
            "tmdb_id": None,
            "tvdb_id": "283512",
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        recorded = importer._record_episode_entry(
            self._episode_row(grandparentRatingKey="gp1"),
            ids,
        )

        self.assertTrue(recorded)
        record = importer._episode_records[0]
        self.assertEqual(record["tmdb_id"], "888")
        self.assertEqual((record["season_number"], record["episode_number"]), (1, 2))

    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch("app.providers.tmdb.find")
    def test_agreeing_episode_lookup_keeps_tmdb_numbering(
        self,
        mock_find,
        mock_fetch_metadata,
    ):
        """Episode-level numbering is still used when it belongs to the show."""
        mock_find.return_value = {
            "tv_results": [],
            "tv_episode_results": [
                {"show_id": 888, "season_number": 2, "episode_number": 5},
            ],
        }
        mock_fetch_metadata.return_value = self._show_metadata()
        importer = self._importer()
        importer._current_section_uri = "http://plex"
        ids = {
            "tmdb_id": None,
            "tvdb_id": "283512",
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        importer._record_episode_entry(
            self._episode_row(grandparentRatingKey="gp1"),
            ids,
        )

        record = importer._episode_records[0]
        self.assertEqual(record["tmdb_id"], "888")
        self.assertEqual((record["season_number"], record["episode_number"]), (2, 5))

    @override_settings(ANIBRIDGE_MAPPING_DATA_OVERRIDE={
        "tvdb_show:76906:s2": {"anilist:1138": {"1-26": "27-52"}},
        "tmdb_show:888:s1": {"anilist:1138": {"1-52": "1-52"}, "mal:1138": {"1-52": "1-52"}},
        "tmdb_show:888:s2": {"mal:4052": {"1-39": "1-39"}},
    })
    @patch.object(PlexHistoryImporter, "_ensure_season_payload")
    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_results": [], "tv_episode_results": []},
    )
    def test_tvdb_season_that_tmdb_fills_differently_is_translated(
        self,
        _mock_find,
        mock_fetch_metadata,
        mock_season_payload,
    ):
        """Plex S2E1 of Medabots is TMDB S1E27, though TMDB has an S2 too.

        Regression: the play was filed as TMDB S2E1, which belongs to the
        sequel, and pushed the sequel's MAL entry to 26. A translation onto an
        episode TMDB does not list is refused and keeps Plex's numbering.
        """
        mock_fetch_metadata.return_value = {
            **self._show_metadata(),
            "Guid": [{"id": "tmdb://888"}, {"id": "tvdb://76906"}],
        }
        ids = {
            "tmdb_id": None,
            "tvdb_id": "220131",
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }
        row = self._episode_row(grandparentRatingKey="gp1", parentIndex=2, index=1)

        for season_one_length, expected in ((26, (2, 1)), (52, (1, 27))):
            mock_season_payload.side_effect = lambda _id, season, *_args, n=season_one_length: (
                {"episodes": [{"episode_number": e} for e in range(1, n + 1)]}
                if season == 1
                else None
            )
            importer = self._importer()
            importer._current_section_uri = "http://plex"
            importer._record_episode_entry(row, ids)
            record = importer._episode_records[0]
            self.assertEqual(record["tmdb_id"], "888")
            self.assertEqual(
                (record["season_number"], record["episode_number"]), expected,
            )
            self.assertEqual(
                (record["plex_season_number"], record["plex_episode_number"]), (2, 1),
            )

    @patch("app.providers.tvdb.enabled", return_value=False)
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_results": [], "tv_episode_results": []},
    )
    def test_legacy_agent_tmdb_guid_still_names_the_show(self, *_mocks):
        """themoviedb://<show>/<season>/<episode> carries the show's TMDB ID."""
        importer = self._importer()
        ids = {
            "tmdb_id": "1416",
            "tvdb_id": None,
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        recorded = importer._record_episode_entry(
            self._episode_row(
                guid="com.plexapp.agents.themoviedb://1416/1/2?lang=en",
            ),
            ids,
        )

        self.assertTrue(recorded)
        self.assertEqual(importer._episode_records[0]["tmdb_id"], "1416")

    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch("app.providers.tmdb.find")
    def test_episode_hit_under_another_tmdb_show_is_trusted(
        self,
        mock_find,
        mock_fetch_metadata,
    ):
        """TMDB can split one Plex show; a real episode hit keeps its show."""
        mock_find.return_value = {
            "tv_results": [],
            "tv_episode_results": [
                {"show_id": 239770, "season_number": 1, "episode_number": 1},
            ],
        }
        mock_fetch_metadata.return_value = self._show_metadata()
        importer = self._importer()
        importer._current_section_uri = "http://plex"
        ids = {
            "tmdb_id": None,
            "tvdb_id": None,
            "imdb_id": "tt27526113",
            "anidb_id": None,
            "plex_guid": None,
        }

        importer._record_episode_entry(
            self._episode_row(grandparentRatingKey="gp1"),
            ids,
        )

        self.assertEqual(importer._episode_records[0]["tmdb_id"], "239770")

    def _auto_reference(self, *, corrected):
        wrong, _ = Item.objects.get_or_create(
            media_id="5555",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={"title": "Wrong Show"},
        )
        return ExternalReference.objects.create(
            user=self.user,
            integration="plex",
            source_account="machine::111",
            external_namespace="plex_rating_key",
            external_identity="rk-876",
            media_type=MediaTypes.TV.value,
            matched_item=None if corrected else wrong,
            corrected_item=wrong if corrected else None,
            review_status=(
                ExternalReferenceReviewStatus.CORRECTED.value
                if corrected
                else ExternalReferenceReviewStatus.RESOLVED.value
            ),
        )

    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_results": [], "tv_episode_results": []},
    )
    def test_wrong_automatic_match_heals_on_reimport(
        self,
        _mock_find,
        mock_fetch_metadata,
    ):
        """An earlier wrong auto-match must not pin later imports (#876)."""
        mock_fetch_metadata.return_value = self._show_metadata()
        importer = self._importer()
        importer._current_section_uri = "http://plex"
        ids = {
            "tmdb_id": None,
            "tvdb_id": "283512",
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        importer._record_episode_entry(
            self._episode_row(grandparentRatingKey="gp1"),
            ids,
            reference=self._auto_reference(corrected=False),
        )

        self.assertEqual(importer._episode_records[0]["tmdb_id"], "888")

    @patch("integrations.imports.plex.plex_api.fetch_metadata")
    def test_saved_correction_still_wins(self, mock_fetch_metadata):
        """A user's correction overrides the show's own provider IDs."""
        mock_fetch_metadata.return_value = self._show_metadata()
        importer = self._importer()
        importer._current_section_uri = "http://plex"
        ids = {
            "tmdb_id": None,
            "tvdb_id": "283512",
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        importer._record_episode_entry(
            self._episode_row(grandparentRatingKey="gp1"),
            ids,
            reference=self._auto_reference(corrected=True),
        )

        self.assertEqual(importer._episode_records[0]["tmdb_id"], "5555")
        mock_fetch_metadata.assert_not_called()

class TestPlexEpisodeResyncForExistingShow(TestCase):
    """Regression test for issue #541.

    A manual Plex resync ("new" mode) must not blanket-skip every episode
    entry of a show that's already tracked (e.g. from an earlier Trakt
    import) — it should still create newly watched episodes while skipping
    exact-duplicate watch events already recorded.
    """

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="resyncuser")
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="resyncuser",
            plex_account_id="222",
        )

        self.tv_item, _ = Item.objects.get_or_create(
            media_id="701",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={"title": "Resync Show", "image": "https://example.com/t.jpg"},
        )
        self.tv_row = TV.objects.create(
            item=self.tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self.season_item, _ = Item.objects.get_or_create(
            media_id="701",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            defaults={"title": "Resync Show", "image": "https://example.com/t.jpg"},
        )
        self.season_row = Season.objects.create(
            item=self.season_item,
            user=self.user,
            related_tv=self.tv_row,
            status=Status.IN_PROGRESS.value,
        )
        # Episode 1 was already imported previously (e.g. via Trakt import).
        self.existing_watched_at = timezone.now().replace(
            second=0,
            microsecond=0,
            hour=10,
            minute=0,
        )
        episode1_item, _ = Item.objects.get_or_create(
            media_id="701",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            defaults={"title": "Episode 1", "image": "https://example.com/t.jpg"},
        )
        Episode.objects.create(
            item=episode1_item,
            related_season=self.season_row,
            end_date=self.existing_watched_at,
        )

    def _importer(self, mode="new"):
        return PlexHistoryImporter(
            user=self.user,
            account=self.account,
            mode=mode,
            library="machine::1",
        )

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_resync_creates_new_episode_without_blanket_skip(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        importer = self._importer()

        duplicate_metadata = {
            "type": "episode",
            "title": "Episode 1",
            "grandparentTitle": "Resync Show",
            "parentIndex": 1,
            "index": 1,
            "viewedAt": int(self.existing_watched_at.timestamp()),
            "ratingKey": "rk-dup",
            "guid": "com.plexapp.agents.themoviedb://701/1/1?lang=en",
        }
        new_watched_at = self.existing_watched_at + timezone.timedelta(hours=1)
        new_metadata = {
            "type": "episode",
            "title": "Episode 2",
            "grandparentTitle": "Resync Show",
            "parentIndex": 1,
            "index": 2,
            "viewedAt": int(new_watched_at.timestamp()),
            "ratingKey": "rk-new",
            "guid": "com.plexapp.agents.themoviedb://701/1/2?lang=en",
        }
        ids = {
            "tmdb_id": "701",
            "tvdb_id": None,
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        recorded_dup = importer._record_episode_entry(duplicate_metadata, ids)
        recorded_new = importer._record_episode_entry(new_metadata, ids)

        # Neither call is blanket-skipped just because the show already exists.
        self.assertTrue(recorded_dup)
        self.assertTrue(recorded_new)
        self.assertEqual(importer.summary_counts["skipped_existing"], 0)
        self.assertEqual(len(importer._episode_records), 2)

        importer._tv_metadata_cache = {
            "701": {
                "media_id": "701",
                "title": "Resync Show",
                "original_title": "Resync Show",
                "localized_title": "Resync Show",
                "image": "https://example.com/t.jpg",
                "season/1": {
                    "image": "https://example.com/t-s1.jpg",
                    "max_progress": 10,
                    "episodes": [{"episode_number": 1}, {"episode_number": 2}],
                },
            },
        }

        importer._build_existing_dedupe_sets()
        importer._build_bulk_media()

        # The exact-duplicate watch event is still filtered out per-episode,
        # while the genuinely new watch is queued for creation.
        self.assertEqual(importer.summary_counts["created"], 1)
        self.assertEqual(importer.summary_counts["skipped_existing"], 1)

        helpers.bulk_create_media(importer.bulk_media, self.user)

        episodes = Episode.objects.filter(related_season=self.season_row).order_by(
            "item__episode_number",
        )
        self.assertEqual(episodes.count(), 2)
        self.assertEqual(episodes.last().item.episode_number, 2)

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_deleted_show_is_not_brought_back_by_history(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """A show the user deleted stays deleted when Plex history lists it (#1133)."""
        DeletedMedia.objects.create(
            user=self.user,
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            media_id="702",
        )
        importer = self._importer()
        metadata = {
            "type": "episode",
            "title": "Episode 1",
            "grandparentTitle": "Deleted Show",
            "parentIndex": 1,
            "index": 1,
            "viewedAt": int(self.existing_watched_at.timestamp()),
            "ratingKey": "rk-deleted",
            "guid": "com.plexapp.agents.themoviedb://702/1/1?lang=en",
        }
        ids = {
            "tmdb_id": "702",
            "tvdb_id": None,
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        recorded = importer._record_episode_entry(metadata, ids)

        self.assertTrue(recorded)
        self.assertEqual(importer._episode_records, [])
        self.assertEqual(importer.summary_counts["skipped_existing"], 1)


class TestPlexImportCrossSourceDedup(TestCase):
    """Regression test for issue #415.

    A live webhook and a later Plex history import use different timestamp
    sources for the same real watch (a live webhook's own capture time vs.
    Plex's official per-history-entry viewedAt), so they can differ by up
    to roughly the item's runtime. The import's existing-row check must
    catch that as a duplicate instead of only matching an exact minute,
    while a genuine rewatch well outside that window must still import.
    """

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="dedupuser")
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="dedupuser",
            plex_account_id="333",
        )
        self.webhook_watched_at = timezone.now().replace(
            second=0,
            microsecond=0,
            hour=8,
            minute=0,
        )

    def _importer(self, mode="new"):
        return PlexHistoryImporter(
            user=self.user,
            account=self.account,
            mode=mode,
            library="machine::1",
        )

    def _movie_ids(self, tmdb_id="900"):
        return {
            "tmdb_id": tmdb_id,
            "tvdb_id": None,
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

    def test_should_skip_movie_record_true_within_dedupe_window(self):
        """`_should_skip_movie_record` flags an import record as a
        duplicate when a pre-existing row (e.g. one already created by a
        live webhook) for the same movie has an end_date within the
        cross-source dedupe window (here, ~2h14m, matching the drift
        observed in issue #415).

        Exercised directly against `_should_skip_movie_record` rather than
        the full `_record_movie_entry`/`_build_bulk_media` pipeline: Movie
        imports have a separate, pre-existing "new mode + already tracked"
        shortcut (`skip_existing=True` in `_should_process_media`) that
        bails out before recording a record at all once any row exists for
        the movie, which would mask whether the dedupe-window check itself
        is correct.
        """
        movie_item, _ = Item.objects.get_or_create(
            media_id="900",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            defaults={"title": "Dedup Movie", "image": "https://example.com/m.jpg"},
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=self.webhook_watched_at,
        )

        importer = self._importer()
        importer._movie_ids.add("900")
        importer._build_existing_dedupe_sets()

        import_watched_at = self.webhook_watched_at + timezone.timedelta(
            hours=2,
            minutes=14,
        )
        record = {"tmdb_id": "900", "watched_at": import_watched_at}
        self.assertTrue(importer._should_skip_movie_record(record))
        self.assertEqual(importer.summary_counts["skipped_existing"], 1)

    def test_should_skip_movie_record_false_outside_dedupe_window(self):
        """A genuine rewatch well outside the dedupe window is not flagged
        as a duplicate of the earlier watch.
        """
        movie_item, _ = Item.objects.get_or_create(
            media_id="900",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            defaults={"title": "Dedup Movie", "image": "https://example.com/m.jpg"},
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=self.webhook_watched_at,
        )

        importer = self._importer()
        importer._movie_ids.add("900")
        importer._build_existing_dedupe_sets()

        rewatch_at = self.webhook_watched_at + timezone.timedelta(hours=5)
        record = {"tmdb_id": "900", "watched_at": rewatch_at}
        self.assertFalse(importer._should_skip_movie_record(record))
        self.assertEqual(importer.summary_counts["skipped_existing"], 0)

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_import_skips_episode_within_dedupe_window_of_webhook_row(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """Same cross-source dedup behavior for TV episodes."""
        tv_item, _ = Item.objects.get_or_create(
            media_id="901",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={"title": "Dedup Show", "image": "https://example.com/t.jpg"},
        )
        tv_row = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item, _ = Item.objects.get_or_create(
            media_id="901",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            defaults={"title": "Dedup Show", "image": "https://example.com/t.jpg"},
        )
        season_row = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv_row,
            status=Status.IN_PROGRESS.value,
        )
        episode_item, _ = Item.objects.get_or_create(
            media_id="901",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=8,
            defaults={"title": "Episode 8", "image": "https://example.com/t.jpg"},
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season_row,
            end_date=self.webhook_watched_at,
        )

        importer = self._importer()
        import_watched_at = self.webhook_watched_at + timezone.timedelta(
            hours=2,
            minutes=14,
        )
        metadata = {
            "type": "episode",
            "title": "Episode 8",
            "grandparentTitle": "Dedup Show",
            "parentIndex": 1,
            "index": 8,
            "viewedAt": int(import_watched_at.timestamp()),
            "ratingKey": "rk-ep-dup",
            "guid": "com.plexapp.agents.themoviedb://901/1/1?lang=en",
        }
        ids = {
            "tmdb_id": "901",
            "tvdb_id": None,
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        recorded = importer._record_episode_entry(metadata, ids)
        self.assertTrue(recorded)

        importer._tv_metadata_cache = {
            "901": {
                "media_id": "901",
                "title": "Dedup Show",
                "original_title": "Dedup Show",
                "localized_title": "Dedup Show",
                "image": "https://example.com/t.jpg",
                "season/1": {
                    "image": "https://example.com/t-s1.jpg",
                    "max_progress": 10,
                    "episodes": [{"episode_number": 8}],
                },
            },
        }

        importer._build_existing_dedupe_sets()
        importer._build_bulk_media()

        self.assertEqual(importer.summary_counts["created"], 0)
        self.assertEqual(importer.summary_counts["skipped_existing"], 1)
        self.assertEqual(
            Episode.objects.filter(related_season=season_row).count(),
            1,
        )

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_import_creates_episode_rewatch_outside_dedupe_window(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """A genuine rewatch of the same episode well outside the dedupe
        window still imports as a second watch.
        """
        tv_item, _ = Item.objects.get_or_create(
            media_id="902",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            defaults={"title": "Rewatch Show", "image": "https://example.com/t.jpg"},
        )
        tv_row = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item, _ = Item.objects.get_or_create(
            media_id="902",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            defaults={"title": "Rewatch Show", "image": "https://example.com/t.jpg"},
        )
        season_row = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv_row,
            status=Status.IN_PROGRESS.value,
        )
        episode_item, _ = Item.objects.get_or_create(
            media_id="902",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            defaults={"title": "Episode 1", "image": "https://example.com/t.jpg"},
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season_row,
            end_date=self.webhook_watched_at,
        )

        importer = self._importer()
        rewatch_at = self.webhook_watched_at + timezone.timedelta(hours=5)
        metadata = {
            "type": "episode",
            "title": "Episode 1",
            "grandparentTitle": "Rewatch Show",
            "parentIndex": 1,
            "index": 1,
            "viewedAt": int(rewatch_at.timestamp()),
            "ratingKey": "rk-ep-rewatch",
            "guid": "com.plexapp.agents.themoviedb://902/1/1?lang=en",
        }
        ids = {
            "tmdb_id": "902",
            "tvdb_id": None,
            "imdb_id": None,
            "anidb_id": None,
            "plex_guid": None,
        }

        recorded = importer._record_episode_entry(metadata, ids)
        self.assertTrue(recorded)

        importer._tv_metadata_cache = {
            "902": {
                "media_id": "902",
                "title": "Rewatch Show",
                "original_title": "Rewatch Show",
                "localized_title": "Rewatch Show",
                "image": "https://example.com/t.jpg",
                "season/1": {
                    "image": "https://example.com/t-s1.jpg",
                    "max_progress": 10,
                    "episodes": [{"episode_number": 1}],
                },
            },
        }

        importer._build_existing_dedupe_sets()
        importer._build_bulk_media()

        self.assertEqual(importer.summary_counts["created"], 1)
        self.assertEqual(importer.summary_counts["skipped_existing"], 0)
        helpers.bulk_create_media(importer.bulk_media, self.user)
        self.assertEqual(
            Episode.objects.filter(related_season=season_row).count(),
            2,
        )

    def _stored_episode_play(self, source, media_id, season, episode, end_date):
        """Store one watched episode, with its show and season rows."""
        defaults = {"title": "Stored Show", "image": "https://example.com/t.jpg"}
        tv_item, _ = Item.objects.get_or_create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.TV.value,
            defaults=defaults,
        )
        tv_row, _ = TV.objects.get_or_create(
            item=tv_item,
            user=self.user,
            defaults={"status": Status.IN_PROGRESS.value},
        )
        season_item, _ = Item.objects.get_or_create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.SEASON.value,
            season_number=season,
            defaults=defaults,
        )
        season_row = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv_row,
            status=Status.IN_PROGRESS.value,
        )
        episode_item, _ = Item.objects.get_or_create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.EPISODE.value,
            season_number=season,
            episode_number=episode,
            defaults=defaults,
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season_row,
            end_date=end_date,
        )
        return season_row

    def _episode_record(self, tmdb_id, season, episode, watched_at):
        return {
            "tmdb_id": tmdb_id,
            "external_ids": {
                "tmdb_id": tmdb_id,
                "tvdb_id": "9000123",
                "imdb_id": None,
                "anidb_id": None,
                "plex_guid": None,
            },
            "season_number": season,
            "episode_number": episode,
            "watched_at": watched_at,
            "viewed_at_ts": int(watched_at.timestamp()),
            "plex_rating_key": f"rk-{tmdb_id}-{season}-{episode}",
            "rating": None,
            "title": "Episode",
            "series_title": "Stored Show",
            "guid": [{"id": f"tmdb://{tmdb_id}"}],
        }

    def _show_metadata(self, tmdb_id, seasons, tvdb_id=None):
        metadata = {
            "media_id": tmdb_id,
            "title": "Stored Show",
            "original_title": "Stored Show",
            "localized_title": "Stored Show",
            "image": "https://example.com/t.jpg",
            "tvdb_id": tvdb_id,
        }
        for season, episodes in seasons.items():
            metadata[f"season/{season}"] = {
                "image": "https://example.com/t-s.jpg",
                "max_progress": max(episodes),
                "episodes": [{"episode_number": number} for number in episodes],
            }
        return metadata

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    @patch("integrations.imports.plex.app.providers.tmdb.find")
    def test_import_skips_remapped_episode_already_stored(
        self,
        mock_find,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """A play stored at remapped TMDB numbering is not imported again.

        Plex reports S2E8 (TVDB numbering). The stored play is at TMDB S3E1.
        Before the fix, each "new" import created the play again.
        """
        mock_find.return_value = {
            "tv_episode_results": [
                {"show_id": "903", "season_number": 3, "episode_number": 1},
            ],
        }
        season_row = self._stored_episode_play(
            Sources.TMDB.value, "903", 3, 1, self.webhook_watched_at,
        )
        importer = self._importer()
        importer._episode_records = [
            self._episode_record("903", 2, 8, self.webhook_watched_at),
        ]
        importer._tv_ids = {"903"}
        importer._tv_metadata_cache = {
            "903": self._show_metadata("903", {2: range(1, 8), 3: range(1, 12)}),
        }

        importer._build_existing_dedupe_sets()
        importer._build_bulk_media()

        self.assertEqual(importer.summary_counts["created"], 0)
        self.assertEqual(importer.summary_counts["skipped_existing"], 1)
        self.assertEqual(importer.bulk_media[MediaTypes.EPISODE.value], [])
        self.assertEqual(
            Episode.objects.filter(related_season=season_row).count(),
            1,
        )

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_import_skips_episode_already_stored_under_tvdb(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """A play of a show stored under TVDB is not imported again."""
        season_row = self._stored_episode_play(
            Sources.TVDB.value, "77777", 1, 2, self.webhook_watched_at,
        )
        importer = self._importer()
        importer._episode_records = [
            self._episode_record("904", 1, 2, self.webhook_watched_at),
        ]
        importer._tv_ids = {"904"}
        importer._tv_metadata_cache = {
            "904": self._show_metadata("904", {1: range(1, 5)}, tvdb_id="77777"),
        }

        importer._build_existing_dedupe_sets()
        importer._build_bulk_media()

        self.assertEqual(importer.summary_counts["created"], 0)
        self.assertEqual(importer.summary_counts["skipped_existing"], 1)
        self.assertEqual(importer.bulk_media[MediaTypes.EPISODE.value], [])
        self.assertEqual(
            Episode.objects.filter(related_season=season_row).count(),
            1,
        )

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("integrations.imports.plex.app.providers.tvdb.enabled", return_value=False)
    def test_import_creates_one_play_for_two_rows_at_same_final_episode(
        self,
        _mock_tvdb_enabled,
        _mock_mapping_data,
    ):
        """Two Plex rows that land on one episode at one time create one play."""
        importer = self._importer()
        first = self._episode_record("905", 1, 3, self.webhook_watched_at)
        second = self._episode_record("905", 1, 3, self.webhook_watched_at)
        second["plex_rating_key"] = "rk-905-other-server"
        second["viewed_at_ts"] += 60
        second["watched_at"] = self.webhook_watched_at + timezone.timedelta(minutes=1)
        importer._episode_records = [first, second]
        importer._tv_ids = {"905"}
        importer._tv_metadata_cache = {
            "905": self._show_metadata("905", {1: range(1, 5)}),
        }

        importer._build_existing_dedupe_sets()
        importer._build_bulk_media()

        self.assertEqual(len(importer.bulk_media[MediaTypes.EPISODE.value]), 1)
        self.assertEqual(importer.summary_counts["skipped_existing"], 1)


class TestPlexAnimeSectionHint(TestCase):
    """A Plex section named "Anime" is a folder name, not evidence.

    It may still route a title the classifier knows nothing about, but it must
    not outrank a positive "this is not animation" verdict.
    """

    def setUp(self):
        """Create a TMDB-preferring user with the Anime library enabled."""
        User = get_user_model()
        self.user = User.objects.create_user(username="plex-section-hint")
        self.user.anime_metadata_source_default = Sources.TMDB.value
        self.user.save()
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="plex-section-hint",
            plex_account_id="222",
        )
        self.tv_metadata = {"media_id": "1396", "title": "Show", "tvdb_id": None}

    def _importer(self):
        return PlexHistoryImporter(
            user=self.user,
            account=self.account,
            mode="new",
            library="machine::1",
        )

    def test_not_animation_verdict_beats_the_section_name(self):
        """Western animation in an "Anime" section now stays in TV Shows."""
        verdict = GroupedAnimeMatch(
            decision="leave",
            reason="tmdb_metadata_is_not_tagged_animation",
            tmdb_id="1396",
        )
        with patch(
            "app.services.grouped_anime.classify_tv_metadata",
            return_value=verdict,
        ):
            bucket = self._importer()._anime_library_bucket(
                {"anime_section": True},
                self.tv_metadata,
                "1396",
            )

        self.assertIsNone(bucket)

    def test_section_name_still_routes_an_unmapped_title(self):
        """With no verdict at all the folder name is the only signal there is."""
        verdict = GroupedAnimeMatch(
            decision="leave",
            reason="no_exact_anime_ids_external_id_match",
            tmdb_id="1396",
        )
        with patch(
            "app.services.grouped_anime.classify_tv_metadata",
            return_value=verdict,
        ):
            bucket = self._importer()._anime_library_bucket(
                {"anime_section": True},
                self.tv_metadata,
                "1396",
            )

        self.assertEqual(bucket, MediaTypes.ANIME.value)

    def test_section_name_routes_when_the_snapshot_is_unavailable(self):
        """A mapping outage must not silently empty the Anime library."""
        with patch(
            "app.services.grouped_anime.classify_tv_metadata",
            return_value=None,
        ):
            bucket = self._importer()._anime_library_bucket(
                {"anime_section": True},
                self.tv_metadata,
                "1396",
            )

        self.assertEqual(bucket, MediaTypes.ANIME.value)

    def test_classifier_match_routes_without_any_section_hint(self):
        """A confirmed anime is grouped whatever the section is called."""
        verdict = GroupedAnimeMatch(
            decision="move",
            reason="exact_external_id_and_animation_genre",
            tmdb_id="1396",
            mal_ids=("12345",),
        )
        with patch(
            "app.services.grouped_anime.classify_tv_metadata",
            return_value=verdict,
        ):
            bucket = self._importer()._anime_library_bucket(
                {"anime_section": False},
                self.tv_metadata,
                "1396",
            )

        self.assertEqual(bucket, MediaTypes.ANIME.value)

    def test_ordinary_tv_outside_an_anime_section_is_untouched(self):
        """No verdict and no hint means the show is not anime."""
        with patch(
            "app.services.grouped_anime.classify_tv_metadata",
            return_value=None,
        ):
            bucket = self._importer()._anime_library_bucket(
                {"anime_section": False},
                self.tv_metadata,
                "1396",
            )

        self.assertIsNone(bucket)

    def test_disabled_anime_library_never_buckets(self):
        """With the Anime library off nothing routes there."""
        self.user.anime_enabled = False
        self.user.save(update_fields=["anime_enabled"])

        bucket = self._importer()._anime_library_bucket(
            {"anime_section": True},
            self.tv_metadata,
            "1396",
        )

        self.assertIsNone(bucket)


class TestGetTargetSections(TestCase):
    """Tests for multi-library selection in _get_target_sections (issue #1079)."""

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="multilibraryuser")
        self.sections = [
            {"id": "1", "machine_identifier": "machine", "title": "Movies"},
            {"id": "2", "machine_identifier": "machine", "title": "TV Shows"},
            {"id": "3", "machine_identifier": "machine", "title": "Music"},
        ]
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="multilibraryuser",
            sections=self.sections,
        )

    def _importer(self, library):
        return PlexHistoryImporter(
            user=self.user, account=self.account, mode="new", library=library
        )

    def test_multiple_specific_libraries_returns_only_matches(self):
        """Selecting several specific libraries returns exactly those sections."""
        sections = self._importer(
            ["machine::1", "machine::3"]
        )._get_target_sections()

        self.assertEqual({s["id"] for s in sections}, {"1", "3"})

    def test_all_sentinel_in_list_returns_every_section(self):
        """"all" alongside other values still means every library."""
        sections = self._importer(["all", "machine::1"])._get_target_sections()

        self.assertEqual(len(sections), 3)

    def test_bare_string_all_is_normalized_for_backward_compatibility(self):
        """Pre-existing scheduled imports stored library as a bare string."""
        sections = self._importer("all")._get_target_sections()

        self.assertEqual(len(sections), 3)

    def test_bare_string_single_library_is_normalized(self):
        """Pre-existing scheduled imports stored a single library as a string."""
        sections = self._importer("machine::2")._get_target_sections()

        self.assertEqual([s["id"] for s in sections], ["2"])

    def test_unmatched_libraries_raise(self):
        """An unknown library selection still raises, same as before."""
        with self.assertRaises(helpers.MediaImportError):
            self._importer(["machine::99"])._get_target_sections()
