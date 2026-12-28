from datetime import timedelta
from unittest.mock import Mock, patch

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import IntervalSchedule, PeriodicTask

from app.models import (
    TV,
    Anime,
    Item,
    ItemProviderLink,
    ItemTag,
    MediaTypes,
    Movie,
    Sources,
    Status,
    Tag,
)
from integrations import plex as plex_api
from integrations.models import (
    ExternalReference,
    ExternalReferenceReviewStatus,
    PlexAccount,
    PlexWatchlistSyncItem,
)
from integrations.plex_watchlist import (
    WATCHLIST_SYNC_INTERVAL_MINUTES,
    WATCHLIST_TASK_NAME,
    PlexWatchlistSyncService,
)


class PlexWatchlistProviderTests(TestCase):
    @patch("integrations.plex.requests.get")
    def test_fetch_watchlist_parses_metadata_payload(self, mock_get):
        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {
            "MediaContainer": {
                "Metadata": [{"ratingKey": "1", "type": "movie", "title": "Movie"}],
                "totalSize": 1,
            },
        }
        response.raise_for_status.return_value = None
        mock_get.return_value = response

        entries, total = plex_api.fetch_watchlist("token")

        self.assertEqual(total, 1)
        self.assertEqual(entries[0]["title"], "Movie")

    @patch("integrations.plex.requests.get")
    def test_fetch_watchlist_parses_hub_payload(self, mock_get):
        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {
            "MediaContainer": {
                "Hub": [
                    {
                        "Metadata": [
                            {"ratingKey": "2", "type": "show", "title": "Show"},
                        ],
                    },
                ],
            },
        }
        response.raise_for_status.return_value = None
        mock_get.return_value = response

        entries, total = plex_api.fetch_watchlist("token")

        self.assertEqual(total, 1)
        self.assertEqual(entries[0]["title"], "Show")

    @patch("integrations.plex.requests.get")
    def test_fetch_watchlist_metadata_parses_metadata_payload(self, mock_get):
        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {
            "MediaContainer": {
                "Metadata": [
                    {
                        "ratingKey": "1",
                        "type": "movie",
                        "title": "Movie",
                        "Guid": [{"id": "tmdb://123"}],
                    },
                ],
            },
        }
        response.raise_for_status.return_value = None
        mock_get.return_value = response

        metadata = plex_api.fetch_watchlist_metadata("token", "1")

        self.assertEqual(metadata["title"], "Movie")
        self.assertEqual(metadata["Guid"][0]["id"], "tmdb://123")

    @patch("integrations.plex.requests.get")
    def test_fetch_watchlist_metadata_wraps_404_as_client_error(self, mock_get):
        response = Mock()
        response.status_code = 404
        response.raise_for_status.side_effect = requests.HTTPError("404 Client Error")
        mock_get.return_value = response

        with self.assertRaisesMessage(plex_api.PlexClientError, "status 404"):
            plex_api.fetch_watchlist_metadata("token", "missing")

    def test_extract_external_ids_from_guids_includes_plex_guid(self):
        ids = plex_api.extract_external_ids_from_guids(
            [
                {"id": "plex://movie/abc123"},
                {"id": "imdb://tt1234567"},
                {"id": "tmdb://456"},
                {"id": "tvdb://789"},
            ],
        )

        self.assertEqual(
            ids,
            {
                "plex_guid": "movie/abc123",
                "imdb_id": "tt1234567",
                "tmdb_id": "456",
                "tvdb_id": "789",
            },
        )


class PlexWatchlistSyncServiceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="watcher", password="pw"
        )
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="watcher",
            plex_account_id="acct-1",
        )

    def _movie_entry(self, guid="tmdb://123"):
        return {
            "ratingKey": "rk-movie",
            "type": "movie",
            "title": "Movie Title",
            "Guid": [{"id": guid}],
        }

    def _show_entry(self, guid="tmdb://321"):
        return {
            "ratingKey": "rk-show",
            "type": "show",
            "title": "Show Title",
            "Guid": [{"id": guid}],
        }

    def _metadata_side_effect(self, media_type, media_id, source):
        if media_type == MediaTypes.MOVIE.value:
            return {
                "title": "Movie Title",
                "image": "https://example.com/movie.jpg",
                "max_progress": 1,
            }
        return {
            "title": "Show Title",
            "image": "https://example.com/show.jpg",
            "max_progress": 1,
        }

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_watchlist_uses_selected_status_and_tag(self, mock_fetch, mock_metadata):
        tag = Tag.objects.create(user=self.user, name="Watch later")
        self.user.watchlist_import_status = Status.COMPLETED.value
        self.user.watchlist_import_tag = tag
        self.user.save(update_fields=["watchlist_import_status", "watchlist_import_tag"])
        mock_fetch.return_value = ([self._movie_entry()], 1)
        mock_metadata.side_effect = self._metadata_side_effect
        PlexWatchlistSyncService(self.user, self.account).sync()
        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertTrue(ItemTag.objects.filter(tag=tag, item=movie.item).exists())
        movie.status = Status.PLANNING.value
        movie.save(update_fields=["status"])
        PlexWatchlistSyncService(self.user, self.account).sync()
        movie.refresh_from_db()
        self.assertEqual(movie.status, Status.PLANNING.value)
        self.assertEqual(ItemTag.objects.filter(tag=tag, item=movie.item).count(), 1)

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_first_sync_creates_planning_media_and_ledger(
        self, mock_fetch_watchlist, mock_metadata
    ):
        mock_fetch_watchlist.return_value = (
            [self._movie_entry(), self._show_entry()],
            2,
        )
        mock_metadata.side_effect = self._metadata_side_effect

        counts, warnings = PlexWatchlistSyncService(self.user, self.account).sync()

        self.assertEqual(warnings, "")
        self.assertEqual(counts["created"], 2)
        self.assertEqual(counts[MediaTypes.MOVIE.value], 1)
        self.assertEqual(counts[MediaTypes.TV.value], 1)
        self.assertEqual(
            Movie.objects.get(user=self.user).status, Status.PLANNING.value
        )
        self.assertEqual(TV.objects.get(user=self.user).status, Status.PLANNING.value)
        self.assertEqual(PlexWatchlistSyncItem.objects.count(), 2)
        self.assertTrue(
            PlexWatchlistSyncItem.objects.filter(
                user=self.user, created_by_sync=True, is_active=True
            ).count(),
        )

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_sync_reuses_tracked_flat_anime_and_preserves_it_on_removal(
        self, mock_fetch_watchlist, mock_metadata
    ):
        mock_metadata.side_effect = self._metadata_side_effect
        for index, (provider, provider_id) in enumerate(
            [(Sources.TMDB, "321"), (Sources.TVDB, "456")], start=1
        ):
            with self.subTest(provider=provider):
                item = Item.objects.create(
                    media_id=str(index),
                    source=Sources.MAL,
                    media_type=MediaTypes.ANIME,
                    title="Existing Anime",
                )
                ItemProviderLink.objects.create(
                    item=item,
                    provider=provider,
                    provider_media_type=MediaTypes.TV,
                    provider_media_id=provider_id,
                )
                anime = Anime.objects.create(
                    user=self.user, item=item, status=Status.PLANNING,
                )
                entry = self._show_entry(guid=f"{provider}://{provider_id}")
                entry["ratingKey"] = str(index)
                mock_fetch_watchlist.side_effect = [([entry], 1), ([], 0)]
                service = PlexWatchlistSyncService(self.user, self.account)

                with patch("integrations.plex_watchlist.tmdb.find") as mock_find:
                    mock_find.return_value = {"tv_results": [{"id": 654}]}
                    counts, warnings = service.sync()
                    mock_find.assert_not_called()

                self.assertEqual(warnings, "")
                self.assertEqual(counts, {"linked_existing": 1})
                mock_metadata.assert_not_called()
                self.assertFalse(Item.objects.filter(source=Sources.TMDB).exists())
                sync_item = PlexWatchlistSyncItem.objects.get(user=self.user, item=item)
                self.assertFalse(sync_item.created_by_sync)
                self.assertTrue(sync_item.is_active)

                counts, warnings = service.sync()

                self.assertEqual(warnings, "")
                self.assertEqual(counts, {"deactivated": 1})
                sync_item.refresh_from_db()
                self.assertFalse(sync_item.is_active)
                anime.refresh_from_db()
                self.assertEqual(anime.status, Status.PLANNING)
                self.assertFalse(TV.objects.filter(user=self.user).exists())

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_sync_uses_tv_bucket_and_continues_past_duplicate_tmdb_identities(
        self, mock_fetch_watchlist, mock_metadata
    ):
        items = {
            bucket: Item.objects.create(
                media_id="321",
                source=Sources.TMDB,
                media_type=MediaTypes.TV,
                library_media_type=bucket,
                title="Show Title",
            )
            for bucket in (MediaTypes.ANIME, MediaTypes.SEASON)
        }
        mock_fetch_watchlist.side_effect = [
            ([self._show_entry(), self._movie_entry()], 2),
            ([], 0),
        ]
        mock_metadata.side_effect = self._metadata_side_effect
        service = PlexWatchlistSyncService(self.user, self.account)

        counts, warnings = service.sync()

        self.assertEqual(warnings, "")
        self.assertEqual(counts["created"], 2)
        tv_item = TV.objects.get(user=self.user).item
        self.assertEqual(tv_item.media_id, "321")
        self.assertEqual(tv_item.library_media_type, MediaTypes.TV)
        self.assertTrue(Movie.objects.filter(user=self.user).exists())

        counts, warnings = service.sync()

        self.assertEqual(warnings, "")
        self.assertEqual(counts, {"removed": 2})
        self.assertFalse(TV.objects.filter(user=self.user).exists())

        grouped = TV.objects.create(
            user=self.user, item=items[MediaTypes.ANIME], status=Status.IN_PROGRESS,
        )
        mock_fetch_watchlist.side_effect = None
        mock_fetch_watchlist.return_value = ([self._show_entry()], 1)

        counts, warnings = service.sync()

        self.assertEqual(warnings, "")
        self.assertEqual(counts, {"linked_existing": 1})
        self.assertEqual(TV.objects.get(user=self.user), grouped)

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_sync_honors_a_corrected_tmdb_bucket(self, mock_fetch, mock_metadata):
        entry = self._show_entry(guid="tvdb://456")
        mock_fetch.return_value = ([entry], 1)
        mock_metadata.side_effect = self._metadata_side_effect
        item_fields = {
            "media_id": "789",
            "source": Sources.TMDB,
            "media_type": MediaTypes.TV,
            "title": "Corrected Show",
        }
        Item.objects.create(**item_fields, library_media_type=MediaTypes.TV)
        target = Item.objects.create(**item_fields, library_media_type=MediaTypes.ANIME)
        other_anime = Item.objects.create(
            media_id="100",
            source=Sources.MAL,
            media_type=MediaTypes.ANIME,
            title="Incorrect Match",
        )
        ItemProviderLink.objects.create(
            item=other_anime,
            provider=Sources.TVDB,
            provider_media_type=MediaTypes.TV,
            provider_media_id="456",
        )
        Anime.objects.create(user=self.user, item=other_anime, status=Status.PLANNING)
        ExternalReference.objects.create(
            user=self.user,
            integration="plex",
            source_account="unknown-server::acct-1",
            external_namespace="plex_rating_key",
            external_identity=entry["ratingKey"],
            media_type=MediaTypes.TV,
            corrected_item=target,
            review_status=ExternalReferenceReviewStatus.CORRECTED,
        )

        counts, warnings = PlexWatchlistSyncService(self.user, self.account).sync()

        self.assertEqual(warnings, "")
        self.assertEqual(counts, {"created": 1, "tv": 1})
        self.assertEqual(TV.objects.get(user=self.user).item, target)

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_repeat_sync_is_idempotent(self, mock_fetch_watchlist, mock_metadata):
        mock_fetch_watchlist.return_value = (
            [self._movie_entry(), self._show_entry()],
            2,
        )
        mock_metadata.side_effect = self._metadata_side_effect

        service = PlexWatchlistSyncService(self.user, self.account)
        service.sync()
        counts, _ = service.sync()

        self.assertEqual(counts.get("created", 0), 0)
        self.assertEqual(counts.get("linked_existing", 0), 2)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
        self.assertEqual(PlexWatchlistSyncItem.objects.count(), 2)

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_existing_media_is_linked_without_status_overwrite(
        self, mock_fetch_watchlist, mock_metadata
    ):
        mock_metadata.side_effect = self._metadata_side_effect
        item = Item.objects.create(
            media_id="123",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Existing Movie",
        )
        Movie.objects.create(
            user=self.user,
            item=item,
            status=Status.COMPLETED.value,
        )
        mock_fetch_watchlist.return_value = ([self._movie_entry()], 1)

        counts, _ = PlexWatchlistSyncService(self.user, self.account).sync()

        movie = Movie.objects.get(user=self.user, item=item)
        sync_item = PlexWatchlistSyncItem.objects.get(user=self.user, item=item)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(counts.get("created", 0), 0)
        self.assertEqual(counts.get("linked_existing", 0), 1)
        self.assertFalse(sync_item.created_by_sync)
        self.assertTrue(sync_item.is_active)

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_removal_deletes_pristine_synced_media(
        self, mock_fetch_watchlist, mock_metadata
    ):
        mock_fetch_watchlist.side_effect = [
            ([self._movie_entry()], 1),
            ([], 0),
        ]
        mock_metadata.side_effect = self._metadata_side_effect

        PlexWatchlistSyncService(self.user, self.account).sync()
        counts, _ = PlexWatchlistSyncService(self.user, self.account).sync()

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 0)
        sync_item = PlexWatchlistSyncItem.objects.get(user=self.user)
        self.assertFalse(sync_item.is_active)
        self.assertIsNotNone(sync_item.removed_at)
        self.assertEqual(counts.get("removed", 0), 1)
        self.assertEqual(counts.get("deactivated", 0), 0)

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_removal_preserves_modified_media_and_deactivates_link(
        self, mock_fetch_watchlist, mock_metadata
    ):
        mock_fetch_watchlist.side_effect = [
            ([self._movie_entry()], 1),
            ([], 0),
        ]
        mock_metadata.side_effect = self._metadata_side_effect

        PlexWatchlistSyncService(self.user, self.account).sync()
        movie = Movie.objects.get(user=self.user)
        movie.notes = "Keep this one"
        movie.save(update_fields=["notes"])

        counts, _ = PlexWatchlistSyncService(self.user, self.account).sync()

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)
        sync_item = PlexWatchlistSyncItem.objects.get(user=self.user)
        self.assertFalse(sync_item.is_active)
        self.assertEqual(counts.get("removed", 0), 0)
        self.assertEqual(counts.get("deactivated", 0), 1)

    @patch("integrations.plex_watchlist.tmdb.find")
    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_sync_resolves_tmdb_id_via_tvdb_lookup(
        self,
        mock_fetch_watchlist,
        mock_metadata,
        mock_tmdb_find,
    ):
        mock_fetch_watchlist.return_value = ([self._show_entry(guid="tvdb://456")], 1)
        mock_tmdb_find.return_value = {"tv_results": [{"id": 789}]}
        mock_metadata.side_effect = self._metadata_side_effect

        counts, _ = PlexWatchlistSyncService(self.user, self.account).sync()

        tv = TV.objects.get(user=self.user)
        self.assertEqual(tv.item.media_id, "789")
        self.assertEqual(counts["created"], 1)

    @patch("integrations.plex_watchlist.services.get_media_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_sync_fetches_detail_metadata_when_list_payload_lacks_external_ids(
        self,
        mock_fetch_watchlist,
        mock_fetch_watchlist_metadata,
        mock_metadata,
    ):
        mock_fetch_watchlist.return_value = (
            [
                {
                    "ratingKey": "rk-movie",
                    "type": "movie",
                    "title": "Movie Title",
                    "guid": "plex://movie/abc123",
                },
            ],
            1,
        )
        mock_fetch_watchlist_metadata.return_value = {
            "ratingKey": "rk-movie",
            "type": "movie",
            "title": "Movie Title",
            "Guid": [{"id": "tmdb://123"}],
        }
        mock_metadata.side_effect = self._metadata_side_effect

        counts, warnings = PlexWatchlistSyncService(self.user, self.account).sync()

        self.assertEqual(warnings, "")
        self.assertEqual(counts["created"], 1)
        self.assertEqual(Movie.objects.get(user=self.user).item.media_id, "123")
        mock_fetch_watchlist_metadata.assert_called_once_with(
            self.account.plex_token, "rk-movie"
        )

    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist_metadata")
    @patch("integrations.plex_watchlist.plex_api.fetch_watchlist")
    def test_sync_warns_and_skips_when_detail_metadata_returns_404(
        self,
        mock_fetch_watchlist,
        mock_fetch_watchlist_metadata,
    ):
        mock_fetch_watchlist.return_value = (
            [
                {
                    "ratingKey": "rk-movie",
                    "type": "movie",
                    "title": "Movie Title",
                    "guid": "plex://movie/abc123",
                },
            ],
            1,
        )
        mock_fetch_watchlist_metadata.side_effect = plex_api.PlexClientError(
            "Plex request failed with status 404",
        )

        counts, warnings = PlexWatchlistSyncService(self.user, self.account).sync()

        self.assertEqual(counts["skipped_missing_ids"], 1)
        self.assertIn(
            "Could not load Plex watchlist metadata for Movie Title", warnings
        )
        self.assertIn(
            "Skipped Plex watchlist entry without resolvable IDs: Movie Title.",
            warnings,
        )
        self.assertFalse(Movie.objects.filter(user=self.user).exists())


class PlexWatchlistViewTests(TestCase):
    def setUp(self):
        self.credentials = {"username": "watchview", "password": "pw"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="watchview",
            plex_account_id="acct-1",
            watchlist_sync_enabled=False,
            sections_refreshed_at=timezone.now(),
        )

    @patch("integrations.views.tasks.sync_plex_watchlist.delay")
    def test_import_plex_watchlist_mode_creates_interval_schedule(self, mock_delay):
        before_request = timezone.now()
        response = self.client.post(
            reverse("import_plex"),
            {
                "mode": "watchlist",
                "frequency": "daily",
                "time": "04:30",
                "plex_usernames": "watchview, WatchView",
            },
        )

        self.assertRedirects(response, reverse("import_data"), fetch_redirect_response=False)
        mock_delay.assert_called_once_with(user_id=self.user.id, mode="watchlist")

        self.user.refresh_from_db()
        self.assertEqual(self.user.plex_usernames, "watchview")
        self.assertTrue(self.user.plex_account.watchlist_sync_enabled)

        task = PeriodicTask.objects.get(task=WATCHLIST_TASK_NAME)
        self.assertIsNotNone(task.interval)
        self.assertEqual(task.interval.every, WATCHLIST_SYNC_INTERVAL_MINUTES)
        self.assertEqual(task.interval.period, IntervalSchedule.MINUTES)
        self.assertIn('"mode": "watchlist"', task.kwargs)
        self.assertGreaterEqual(
            task.start_time,
            before_request
            + timedelta(minutes=WATCHLIST_SYNC_INTERVAL_MINUTES)
            - timedelta(seconds=5),
        )

    def test_disable_watchlist_sync_removes_schedule(self):
        interval = IntervalSchedule.objects.create(
            every=WATCHLIST_SYNC_INTERVAL_MINUTES,
            period=IntervalSchedule.MINUTES,
        )
        PeriodicTask.objects.create(
            name="Sync Plex Watchlist for watchview (every 15 minutes)",
            task=WATCHLIST_TASK_NAME,
            interval=interval,
            kwargs=f'{{"user_id": {self.user.id}, "mode": "watchlist"}}',
            enabled=True,
        )
        self.account.watchlist_sync_enabled = True
        self.account.save(update_fields=["watchlist_sync_enabled"])

        response = self.client.post(reverse("plex_disable_watchlist"))

        self.assertRedirects(response, reverse("import_data"), fetch_redirect_response=False)
        self.account.refresh_from_db()
        self.assertFalse(self.account.watchlist_sync_enabled)
        self.assertFalse(PeriodicTask.objects.filter(task=WATCHLIST_TASK_NAME).exists())

    @patch("users.views.plex.fetch_account")
    def test_import_page_shows_watchlist_mode_ui(self, mock_fetch_account):
        mock_fetch_account.return_value = {"username": "watchview", "id": "acct-1"}
        interval = IntervalSchedule.objects.create(
            every=WATCHLIST_SYNC_INTERVAL_MINUTES,
            period=IntervalSchedule.MINUTES,
        )
        PeriodicTask.objects.create(
            name="Sync Plex Watchlist for watchview (every 15 minutes)",
            task=WATCHLIST_TASK_NAME,
            interval=interval,
            kwargs=f'{{"user_id": {self.user.id}, "mode": "watchlist"}}',
            enabled=True,
        )
        self.account.watchlist_sync_enabled = True
        self.account.watchlist_last_synced_at = timezone.now()
        self.account.save(
            update_fields=["watchlist_sync_enabled", "watchlist_last_synced_at"],
        )

        response = self.client.get(reverse("provider_detail", args=["plex"]) + "?tab=import")

        self.assertContains(response, "Import Watchlist Data Only")
        form = response.context["provider_detail"]["forms"]["plex_watchlist_off"]
        self.assertEqual(form["title"], "Watchlist sync")
        self.assertIn("every 15 minutes", form["intro"])

    @patch("users.views.plex.fetch_account")
    def test_import_page_hides_disable_action_when_watchlist_sync_disabled(
        self, mock_fetch_account
    ):
        mock_fetch_account.return_value = {"username": "watchview", "id": "acct-1"}

        response = self.client.get(reverse("provider_detail", args=["plex"]) + "?tab=import")

        forms = response.context["provider_detail"]["forms"]
        self.assertIn("plex_import", forms)
        self.assertNotIn("plex_watchlist_off", forms)
