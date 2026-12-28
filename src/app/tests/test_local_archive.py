"""Durable local-archive inventory, retention and failure tests."""

import os
import tempfile
import time
from io import BytesIO
from unittest.mock import Mock, patch

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from app import backdrops, carousel, image_cache, local_archive
from app.artwork_sizes import card_image_url
from app.models import (
    TV,
    ArchiveAsset,
    ArchiveAssetUrl,
    ArchiveEntry,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.providers.services import ProviderAPIError
from app.tasks_local_archive import reconcile_local_archive

User = get_user_model()
POSTER = "https://image.tmdb.org/t/p/w500/poster.jpg"
POSTER_2 = "https://image.tmdb.org/t/p/w500/poster-2.jpg"


def _png_bytes():
    output = BytesIO()
    Image.new("RGB", (2, 2), "red").save(output, format="PNG")
    return output.getvalue()


def _response(body, *, status_code=200, content_type="image/png", **headers):
    response = Mock()
    response.status_code = status_code
    response.headers = {"Content-Type": content_type, **headers}
    response.is_redirect = status_code in {301, 302, 303, 307, 308}
    response.is_permanent_redirect = status_code in {301, 308}
    response.iter_content.side_effect = lambda chunk_size: [body]
    response.close = Mock()
    return response


class LocalArchiveTests(TestCase):
    """Exercise tracked scope, pinning, failure handling and settings."""

    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(
            FLOPPY_DATA_DIR=self.data_dir.name,
            LOCAL_ARCHIVE=True,
        )
        self.settings_override.enable()
        cache.clear()
        cache.delete(image_cache.SETTING_CACHE_KEY)
        image_cache.set_enabled(False)
        self.user = User.objects.create_user(username="archive-user", password="x")
        self.other = User.objects.create_user(username="archive-other", password="x")

    def tearDown(self):
        cache.clear()
        self.settings_override.disable()
        self.data_dir.cleanup()

    def _item(self, media_id="archive-item", title="Archive Item", image=POSTER):
        return Item.objects.create(
            media_id=media_id,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title=title,
            image=image,
        )

    def _track(self, item, user=None):
        return Movie.objects.create(
            item=item,
            user=user or self.user,
            status=Status.COMPLETED.value,
        )

    def _archive(self, body=None, **response_kwargs):
        body = body or _png_bytes()
        return patch(
            "app.image_cache.requests.get",
            return_value=_response(
                body,
                **{"Content-Length": str(len(body))},
                **response_kwargs,
            ),
        )

    def test_disabled_mode_does_nothing(self):
        self._track(self._item())
        with override_settings(LOCAL_ARCHIVE=False):
            summary = local_archive.reconcile()
        self.assertFalse(summary["enabled"])
        self.assertFalse(ArchiveEntry.objects.exists())

    def test_tracked_scope_includes_show_children_not_untracked_items(self):
        show = Item.objects.create(
            media_id="show",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Show",
        )
        TV.objects.create(item=show, user=self.user, status=Status.IN_PROGRESS.value)
        season_item = Item.objects.create(
            media_id="show",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Season",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=TV.objects.get(item=show),
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id="show",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            title="Episode",
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(item=episode_item, related_season=season)
        untracked = self._item(media_id="untracked", title="Untracked")

        with patch.object(local_archive, "_process_entry", return_value={}):
            summary = local_archive.reconcile()

        self.assertEqual(summary["processed"], 3)
        ids = set(ArchiveEntry.objects.values_list("item_id", flat=True))
        self.assertEqual(ids, {show.id, season_item.id, episode_item.id})
        self.assertNotIn(untracked.id, ids)

    def test_repeated_reconcile_reuses_one_disk_copy_and_manifest(self):
        item = self._item()
        self._track(item)
        with self._archive() as fetch:
            local_archive.reconcile()
            local_archive.reconcile()
        fetch.assert_called_once()
        self.assertEqual(ArchiveAsset.objects.filter(status="ready").count(), 1)
        data_path, _metadata = image_cache._paths(POSTER)
        self.assertTrue(data_path.exists())

    def test_two_users_sharing_one_item_keep_one_entry_and_one_copy(self):
        item = self._item()
        self._track(item, self.user)
        self._track(item, self.other)
        with self._archive() as fetch:
            local_archive.reconcile()
        fetch.assert_called_once()
        self.assertEqual(ArchiveAsset.objects.count(), 1)
        self.assertEqual(local_archive.status()["tracked_items"], 1)

    def test_cleanup_and_clear_cache_protect_retained_archive(self):
        self._track(self._item())
        with self._archive():
            local_archive.reconcile()
        data_path, metadata_path = image_cache._paths(POSTER)
        old = time.time() - image_cache.CACHE_STALE_AFTER_SECONDS - 1
        os.utime(data_path, (old, old))
        os.utime(metadata_path, (old, old))

        self.assertEqual(image_cache.cleanup_stale_images()["removed_count"], 0)
        self.assertTrue(data_path.exists())
        self.assertEqual(image_cache.clear_cache()["removed_count"], 0)
        self.assertTrue(data_path.exists())

    def test_changed_url_with_failed_replacement_serves_last_good_archive(self):
        item = self._item()
        self._track(item)
        with self._archive():
            local_archive.reconcile()
        asset = ArchiveAsset.objects.get()
        old_url = asset.url

        item.image = POSTER_2
        item.save(update_fields=["image"])
        failed = _response(b"", status_code=503)
        with patch("app.image_cache.requests.get", return_value=failed):
            local_archive.reconcile()

        asset.refresh_from_db()
        self.assertEqual(asset.url, old_url)
        self.assertEqual(asset.status, ArchiveAsset.Status.READY)
        self.assertTrue(ArchiveAssetUrl.objects.filter(url_hash=local_archive._hash(POSTER_2)).exists())
        rewritten = image_cache.rewrite_image_url(POSTER_2)
        self.assertTrue(rewritten.startswith("/local-archive/"))
        response = self.client.get(rewritten)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), _png_bytes())

    def test_permanent_404_is_known_missing_and_not_retried(self):
        item = self._item(image=POSTER_2)
        self._track(item)
        with patch("app.image_cache.requests.get", return_value=_response(b"", status_code=404)):
            local_archive.reconcile()
        asset = ArchiveAsset.objects.get()
        self.assertEqual(asset.status, ArchiveAsset.Status.MISSING)
        self.assertIsNone(asset.next_attempt_at)

    def test_failed_replacement_is_remembered_until_retry_or_url_change(self):
        item = self._item()
        self._track(item)
        with self._archive():
            local_archive.reconcile()
        asset = ArchiveAsset.objects.get()
        original_url = asset.url
        item.image = POSTER_2
        item.save(update_fields=["image"])
        with patch("app.image_cache.requests.get", return_value=_response(b"", status_code=410)) as fetch:
            local_archive.reconcile()
            local_archive.reconcile()
            self.assertEqual(fetch.call_count, 1)
            local_archive.retry_unavailable()
            local_archive.reconcile()
            self.assertEqual(fetch.call_count, 2)
        asset.refresh_from_db()
        self.assertEqual(asset.url, original_url)
        self.assertEqual(asset.status, ArchiveAsset.Status.READY)
        self.assertEqual(asset.failed_url_hash, local_archive._hash(POSTER_2))
        self.assertEqual(asset.failure_reason, "missing")
        item.image = "https://image.tmdb.org/t/p/original/poster-3.jpg"
        item.save(update_fields=["image"])
        with self._archive():
            local_archive.reconcile()
        asset.refresh_from_db()
        self.assertEqual(asset.url, item.image)
        self.assertEqual(asset.failed_url_hash, "")

    def test_archived_backdrop_survives_cleared_redis_hints(self):
        item = self._item(image="")
        item.source = Sources.TMDB.value
        item.save(update_fields=["source"])
        self._track(item)
        backdrops.remember_tmdb_backdrop(item.media_type, item.media_id, "/backdrop.jpg")
        with self._archive(), patch("app.tasks_metadata_cache._fetch_item_metadata", return_value={}):
            local_archive.reconcile()
        asset = ArchiveAsset.objects.get(role="detail_backdrop")
        cache.clear()
        identity = {"source": item.source, "media_type": item.media_type, "media_id": item.media_id}
        with patch("app.backdrops.schedule_backdrop_warm") as warm:
            self.assertEqual(backdrops.cached_backdrop_or_warm(identity), asset.url)
            self.assertEqual(backdrops.resolve_backdrop(item, allow_network=False), asset.url)
        warm.assert_not_called()
        self.assertTrue(image_cache.rewrite_image_url(asset.url).startswith("/local-archive/"))
        with override_settings(LOCAL_ARCHIVE=False):
            self.assertIsNone(backdrops.cached_backdrop(item))

    def test_card_sized_cover_is_served_from_the_archive(self):
        cases = {
            "tmdb": "https://image.tmdb.org/t/p/original/still.jpg",
            "igdb": "https://images.igdb.com/igdb/image/upload/t_original/co1.jpg",
        }
        for name, url in cases.items():
            self._track(self._item(media_id=name, image=url))
        with self._archive():
            local_archive.reconcile()

        for url in cases.values():
            card_url = card_image_url(url)
            self.assertNotEqual(card_url, url)
            for shown in (url, card_url):
                self.assertTrue(
                    image_cache.rewrite_image_url(shown).startswith("/local-archive/"),
                    shown,
                )

    def test_reconcile_downloads_a_backdrop_nobody_has_viewed(self):
        item = self._item()
        item.source = Sources.TMDB.value
        item.save(update_fields=["source"])
        self._track(item)
        with (
            self._archive(),
            patch("app.tasks_metadata_cache._fetch_item_metadata", return_value={}),
            patch(
                "app.providers.services.api_request",
                return_value={"backdrop_path": "/backdrop.jpg"},
            ),
        ):
            local_archive.reconcile()

        asset = ArchiveAsset.objects.get(role="detail_backdrop")
        self.assertEqual(asset.status, ArchiveAsset.Status.READY)

        # Offline, with the provider caches long expired.
        cache.clear()
        offline = ProviderAPIError(Sources.TMDB.value, requests.ConnectionError())
        with patch("app.providers.services.api_request", side_effect=offline):
            gallery = carousel.resolve_carousel_media(
                MediaTypes.MOVIE.value,
                Sources.TMDB.value,
                item.media_id,
            )
        self.assertTrue(gallery["hero"]["url"].startswith("/local-archive/"))
        self.assertEqual(gallery["photos"][0]["url"], gallery["hero"]["url"])

    def test_offline_gallery_without_an_archived_backdrop_still_errors(self):
        offline = ProviderAPIError(Sources.TMDB.value, requests.ConnectionError())
        with (
            patch("app.providers.services.api_request", side_effect=offline),
            self.assertRaises(ProviderAPIError),
        ):
            carousel.resolve_carousel_media(
                MediaTypes.MOVIE.value,
                Sources.TMDB.value,
                "never-archived",
            )

    def test_full_reconcile_continues_until_every_entry_is_checked(self):
        for index in range(3):
            self._track(self._item(media_id=f"full-{index}"))

        with self._archive():
            reconcile_local_archive.apply(kwargs={"batch_size": 1, "full": True})

        self.assertEqual(
            ArchiveEntry.objects.filter(last_processed_at__isnull=False).count(),
            3,
        )

    def test_full_reconcile_moves_past_an_entry_that_crashes(self):
        for index in range(2):
            self._track(self._item(media_id=f"crash-{index}"))

        with patch.object(
            local_archive,
            "_process_entry",
            side_effect=ValueError("bad row"),
        ) as process:
            reconcile_local_archive.apply(kwargs={"batch_size": 1, "full": True})

        self.assertEqual(process.call_count, 2)

    def test_nightly_and_button_runs_check_the_whole_library(self):
        nightly = settings.CELERY_BEAT_SCHEDULE["reconcile_local_archive"]
        self.assertEqual(nightly["kwargs"], {"full": True})
        with patch("app.tasks_local_archive.reconcile_local_archive.apply_async") as queued:
            local_archive.request_reconcile(retry=True)
        self.assertEqual(queued.call_args.kwargs["kwargs"], {"full": True})

    def test_button_press_is_not_lost_behind_a_queued_single_batch(self):
        with patch("app.tasks_local_archive.reconcile_local_archive.apply_async") as queued:
            local_archive.request_reconcile()
            self.assertTrue(local_archive.request_reconcile(retry=True))
            self.assertFalse(local_archive.request_reconcile(retry=True))

        self.assertEqual(
            [call.kwargs["kwargs"] for call in queued.call_args_list],
            [{}, {"full": True}],
        )

    def test_offline_detail_page_gets_an_empty_gallery_not_an_error(self):
        self.client.force_login(self.user)
        for media_id, path in (("550", "movie/550/x"), ("1421", "tv/1421/x/season/1")):
            offline = ProviderAPIError(Sources.TMDB.value, requests.ConnectionError())
            with patch("app.providers.services.api_request", side_effect=offline):
                response = self.client.get(f"/details/tmdb/{path}?fragment=carousel")
            self.assertEqual(response.status_code, 200, media_id)
            self.assertNotContains(response, "data-detail-backdrop-root")

    def test_metadata_repair_preserves_populated_fields(self):
        item = self._item(image="")
        item.source = Sources.TMDB.value
        item.synopsis = "Stored synopsis"
        item.source_url = "https://example.com/stored"
        item.languages = ["en"]
        item.provider_rating = 8.5
        item.metadata_fetched_at = timezone.now()
        item.save()
        self._track(item)
        with (
            self._archive(),
            patch("app.tasks_metadata_cache._fetch_item_metadata", return_value={"image": POSTER}),
        ):
            local_archive.reconcile()
        item.refresh_from_db()
        self.assertEqual(item.image, POSTER)
        self.assertEqual(item.synopsis, "Stored synopsis")
        self.assertEqual(item.source_url, "https://example.com/stored")
        self.assertEqual(item.languages, ["en"])
        self.assertEqual(item.provider_rating, 8.5)

    def test_transient_failure_backs_off_and_keeps_existing_bytes(self):
        item = self._item()
        self._track(item)
        with self._archive():
            local_archive.reconcile()
        item.image = POSTER_2
        item.save(update_fields=["image"])
        with patch(
            "app.image_cache.requests.get",
            side_effect=requests.ConnectionError("offline"),
        ):
            local_archive.reconcile()
        asset = ArchiveAsset.objects.get()
        self.assertEqual(asset.status, ArchiveAsset.Status.READY)
        self.assertTrue(image_cache.has_cached_image(asset.url))
        self.assertIsNotNone(asset.next_attempt_at)

    def test_storage_failure_reports_unavailable_without_fetching(self):
        self._track(self._item())
        with patch.object(local_archive, "_storage_ready", return_value=False):
            with patch("app.image_cache.requests.get") as fetch:
                local_archive.reconcile()
        fetch.assert_not_called()
        asset = ArchiveAsset.objects.get()
        self.assertEqual(asset.status, ArchiveAsset.Status.UNAVAILABLE)
        self.assertIn("storage", asset.last_error)

    def test_provider_down_skips_the_socket_and_reports_unavailable(self):
        self._track(self._item())
        cache.set("provider_down:manual", True, 60)
        with patch("app.image_cache.requests.get") as fetch:
            local_archive.reconcile()
        fetch.assert_not_called()
        asset = ArchiveAsset.objects.get()
        self.assertEqual(asset.status, ArchiveAsset.Status.UNAVAILABLE)
        self.assertIn("marked down", asset.last_error)

    def test_archive_manifest_never_stores_request_credentials(self):
        self._track(self._item())
        with patch(
            "app.image_cache._authenticated",
            side_effect=lambda url: f"{url}?devid=instance-secret",
        ):
            with self._archive():
                local_archive.reconcile()
        asset = ArchiveAsset.objects.get()
        self.assertEqual(asset.url, POSTER)
        self.assertNotIn("instance-secret", asset.url)
        self.assertNotIn("instance-secret", asset.url_hash)

    def test_last_tracked_reference_releases_assets_without_deleting_shared_copy(self):
        item = self._item()
        movie = self._track(item)
        with self._archive():
            local_archive.reconcile()
        movie.delete()
        local_archive.reconcile()
        entry = ArchiveEntry.objects.get()
        self.assertFalse(entry.tracked)
        self.assertFalse(ArchiveAsset.objects.get().retained)

    def test_missing_metadata_is_filled_once_and_known_absence_is_recorded(self):
        item = self._item()
        item.source = Sources.TMDB.value
        item.synopsis = ""
        item.save(update_fields=["source", "synopsis"])
        self._track(item)
        metadata = {
            "title": item.title,
            "image": POSTER,
            "synopsis": "",
            "media_id": item.media_id,
            "source": item.source,
            "media_type": item.media_type,
        }
        with patch("app.tasks_metadata_cache._fetch_item_metadata", return_value=metadata) as fetch:
            with self._archive():
                local_archive.reconcile()
                local_archive.reconcile()
        fetch.assert_called_once()
        entry = ArchiveEntry.objects.get()
        self.assertEqual(entry.metadata_status, ArchiveEntry.MetadataStatus.COMPLETE)
        self.assertIn("synopsis", entry.missing_fields)
        item.refresh_from_db()
        self.assertIsNotNone(item.metadata_fetched_at)

    def test_genuinely_missing_image_is_a_known_absence_fetched_once(self):
        item = self._item(image="")
        item.source = Sources.TMDB.value
        item.save(update_fields=["source", "image"])
        self._track(item)
        metadata = {
            "title": item.title,
            "image": "",
            "synopsis": "A synopsis.",
            "media_id": item.media_id,
            "source": item.source,
            "media_type": item.media_type,
        }
        with patch("app.tasks_metadata_cache._fetch_item_metadata", return_value=metadata) as fetch:
            local_archive.reconcile()
            local_archive.reconcile()
        fetch.assert_called_once()
        entry = ArchiveEntry.objects.get()
        self.assertEqual(entry.metadata_status, ArchiveEntry.MetadataStatus.COMPLETE)
        self.assertIn("image", entry.missing_fields)

    def test_reconcile_fills_missing_artwork_and_normalized_metadata(self):
        item = self._item(title="", image="")
        item.source = Sources.TMDB.value
        item.save(update_fields=["source"])
        self._track(item)
        metadata = {
            "title": "Recovered title",
            "image": POSTER,
            "synopsis": "A synopsis.",
            "details": {"genres": ["Drama"], "runtime": "1h 30m"},
        }
        with (
            patch("app.tasks_metadata_cache._fetch_item_metadata", return_value=metadata) as fetch,
            self._archive(),
        ):
            local_archive.reconcile()
            local_archive.reconcile()
        fetch.assert_called_once()
        item.refresh_from_db()
        self.assertEqual(item.title, "Recovered title")
        self.assertEqual(item.image, POSTER)
        self.assertEqual(item.genres, ["Drama"])
        self.assertEqual(item.runtime_minutes, 90)
        self.assertEqual(ArchiveAsset.objects.get(url=POSTER).status, ArchiveAsset.Status.READY)
        self.assertNotIn("image", ArchiveEntry.objects.get().missing_fields)

    def test_bounded_reconcile_processes_untouched_entries_before_repeats(self):
        for number in range(3):
            self._track(self._item(media_id=f"batch-{number}"))
        with self._archive():
            for _ in range(3):
                local_archive.reconcile(batch_size=1, allow_network=False)
        self.assertEqual(
            ArchiveEntry.objects.filter(last_processed_at__isnull=False).count(), 3,
        )

    def test_empty_metadata_response_retries_without_clearing_the_item(self):
        item = self._item(image="")
        item.source = Sources.TMDB.value
        item.synopsis = "Existing synopsis"
        item.save(update_fields=["source", "synopsis"])
        self._track(item)
        with patch("app.tasks_metadata_cache._fetch_item_metadata", return_value={}) as fetch:
            local_archive.reconcile()
            local_archive.reconcile()
        fetch.assert_called_once()
        item.refresh_from_db()
        self.assertEqual(item.synopsis, "Existing synopsis")
        self.assertIsNone(item.metadata_fetched_at)
        entry = ArchiveEntry.objects.get()
        self.assertEqual(entry.metadata_status, ArchiveEntry.MetadataStatus.UNAVAILABLE)
        self.assertIsNotNone(entry.next_metadata_attempt_at)

    def test_newly_tracked_comic_issue_queues_archive_after_commit(self):
        from app.models import ComicIssue

        item = Item.objects.create(
            media_id="issue-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.COMIC_ISSUE.value,
            title="Issue One",
            image=POSTER,
        )
        with patch.object(local_archive, "request_reconcile", return_value=True) as queue:
            with self.captureOnCommitCallbacks(execute=True):
                ComicIssue.objects.create(
                    item=item,
                    user=self.user,
                    status=Status.COMPLETED.value,
                    progress=1,
                )
        queue.assert_called_once_with()

    def test_archive_status_counts_and_support_reconcile_queue(self):
        self._track(self._item())
        with self._archive():
            local_archive.reconcile()
        summary = local_archive.status()
        self.assertEqual(summary["tracked_items"], 1)
        self.assertEqual(summary["ready_assets"], 1)
        self.assertGreater(summary["bytes"], 0)
        with override_settings(LOCAL_ARCHIVE=False):
            self.assertFalse(local_archive.request_reconcile())
