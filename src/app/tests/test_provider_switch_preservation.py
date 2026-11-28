"""Provider switches must preserve the identity and owner of retained rows."""

from contextlib import contextmanager
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.interactive_requests import INTERACTIVE_REQUEST_CACHE_KEY
from app.models import (
    TV,
    Episode,
    Item,
    MetadataBackfillField,
    MetadataBackfillState,
    Season,
    Status,
)
from app.models.episode_order import EpisodeOrderChange
from app.providers import tmdb, tvdb
from app.services import library_migration, tv_switch_decision
from app.services.episode_ordering import (
    apply_change,
    persist_order,
    preview_change,
    revert_change,
)
from app.services.episode_scores import rate_episode
from app.tasks_tv_provider_migration import migrate_tv_shows_to_preferred_provider_task
from app.tests.test_tv_provider_switch import _show_metadata


class ProviderSwitchPreservationTests(TestCase):
    """The two catalogues publish the same episodes in opposite orders."""

    series = {"tmdb": "401", "tvdb": "402"}
    catalogues = {
        "tmdb": (("51", "Alpha", "tt0000101"), ("52", "Beta", "tt0000102")),
        "tvdb": (("81", "Beta", "tt0000102"), ("82", "Alpha", "tt0000101")),
    }

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="viewer")
        self.client.force_login(self.user)
        self.enterContext(self.provider_responses())

    def track_show(self, source, user):
        other = "tvdb" if source == "tmdb" else "tmdb"
        show, _ = Item.objects.get_or_create(
            media_id=self.series[source],
            source=source,
            media_type="tv",
            defaults={
                "title": "Show",
                "provider_external_ids": {f"{other}_id": self.series[other]},
            },
        )
        return show, TV.objects.create(
            user=user, item=show, status=Status.IN_PROGRESS.value
        )

    def track(self, source, *, watches=True, user=None):
        user = user or self.user
        show, tracker = self.track_show(source, user)
        fields = {"media_id": show.media_id, "source": source}
        season_item, _ = Item.objects.get_or_create(
            **fields,
            media_type="season",
            season_number=1,
            defaults={"title": "Season 1"},
        )
        season = Season.objects.create(
            user=user,
            item=season_item,
            related_tv=tracker,
            status=Status.IN_PROGRESS.value,
        )
        for number, (native, title, imdb) in enumerate(
            self.catalogues[source], start=1
        ):
            item, _ = Item.objects.get_or_create(
                **fields,
                media_type="episode",
                season_number=1,
                episode_number=number,
                defaults={
                    "title": title,
                    "provider_episode_id": native,
                    "provider_external_ids": {"imdb_id": imdb},
                },
            )
            if watches:
                Episode.objects.create(related_season=season, item=item)
        return show, tracker, season

    @contextmanager
    def provider_responses(self, *, missing_season=False):
        def verified_series(source, method, url, **kwargs):
            self.assertEqual(
                (source, method, url),
                (
                    "tmdb",
                    "GET",
                    f"{tmdb.base_url}/tv/{self.series['tmdb']}/external_ids",
                ),
            )
            return {"id": int(self.series["tmdb"]), "tvdb_id": int(self.series["tvdb"])}

        def catalog(media_type, series_id, source, *args, **kwargs):
            self.assertNotEqual(media_type, "episode")
            show = _show_metadata(source, series_id, "Show")
            if media_type != "tv_with_seasons":
                return show
            if missing_season:
                return show
            return {
                **show,
                "season/1": {
                    "season_number": 1,
                    "episodes": [
                        {
                            "episode_number": n,
                            "id": native,
                            "provider_episode_id": native,
                            "name": title,
                            "imdb_id": imdb,
                        }
                        for n, (native, title, imdb) in enumerate(
                            self.catalogues[source], start=1
                        )
                    ],
                },
            }

        with (
            patch.object(tmdb.services, "api_request", side_effect=verified_series),
            patch.object(
                tmdb, "tv", return_value=catalog("tv", self.series["tmdb"], "tmdb")
            ),
            patch.object(
                tvdb,
                "_get_series_extended",
                return_value={
                    "id": int(self.series["tvdb"]),
                    "remoteIds": [
                        {"sourceName": "TheMovieDB.com", "id": self.series["tmdb"]}
                    ],
                },
            ),
            patch.object(
                library_migration.metadata_resolution,
                "provider_is_enabled",
                return_value=True,
            ),
            patch.object(
                library_migration.services, "get_media_metadata", side_effect=catalog
            ),
            patch.object(tvdb, "enabled", return_value=True),
            patch.object(
                tmdb,
                "tv_with_seasons",
                return_value=catalog("tv_with_seasons", self.series["tmdb"], "tmdb"),
            ),
            patch.object(
                tvdb,
                "tv_with_seasons",
                return_value=catalog("tv_with_seasons", self.series["tvdb"], "tvdb"),
            ),
        ):
            yield

    @staticmethod
    def retained_rows():
        return list(
            Episode.ratings.order_by("pk").values_list(
                "pk",
                "related_season__user_id",
                "related_season_id",
                "item_id",
                "item__source",
                "item__provider_episode_id",
                "rating_only",
                "score",
                "order_archived",
            )
        )

    def assert_settings_holds(self, show):
        url = reverse("switch_tv_provider", args=[show.pk])
        before = self.retained_rows()
        preview = self.client.get(url)
        self.assertEqual(self.retained_rows(), before)
        result = self.client.post(url)
        self.assertEqual(self.retained_rows(), before)
        self.assertEqual((preview.status_code, result.status_code), (200, 200))
        self.assertIsNone(preview.context["switch"].plan)
        self.assertEqual(
            preview.context["switch"].missing, result.context["switch"].missing
        )
        self.assertTrue(preview.context["switch"].missing)

    def test_settings_holds_swapped_tmdb_episodes(self):
        show, _, _ = self.track("tmdb")
        self.assert_settings_holds(show)

    def test_settings_holds_swapped_tvdb_episodes(self):
        show, _, _ = self.track("tvdb")
        self.assert_settings_holds(show)

    def test_shared_worker_holds_swapped_episodes(self):
        show, _, _ = self.track("tmdb")
        before = self.retained_rows()
        result = tv_switch_decision.migrate_tv_item_to_tvdb(show)
        self.assertEqual(self.retained_rows(), before)
        self.assertFalse(result.migrated)

    def test_worker_retries_provider_outage_once_for_both_owners(self):
        cache.delete(INTERACTIVE_REQUEST_CACHE_KEY)
        show, first = self.track_show("tmdb", self.user)
        other = get_user_model().objects.create_user(
            username="other",
            tv_metadata_source_default="tvdb",
            tv_auto_move_to_default_provider=True,
        )
        _, second = self.track_show("tmdb", other)
        get_user_model().objects.filter(pk=self.user.pk).update(
            tv_metadata_source_default="tvdb",
            tv_auto_move_to_default_provider=True,
        )
        TV.objects.filter(pk=first.pk).update(notes="First viewer's note", score=7)
        TV.objects.filter(pk=second.pk).update(notes="Other viewer's note", score=4)
        trackers = TV.objects.order_by("pk")
        notes = list(trackers.values_list("pk", "user_id", "notes", "score"))

        with patch.object(tmdb.services, "api_request", side_effect=requests.Timeout()):
            held = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual((held["skipped"], held["errored"]), (1, 0))
        self.assertEqual(
            list(trackers.values_list("item_id", flat=True)), [show.pk, show.pk]
        )
        pending = MetadataBackfillState.objects.get(
            item=show, field=MetadataBackfillField.TVDB_MIGRATION
        )
        self.assertFalse(pending.give_up)
        self.assertGreater(pending.next_retry_at, timezone.now())
        self.assertEqual(migrate_tv_shows_to_preferred_provider_task()["migrated"], 0)

        due = pending.next_retry_at + timedelta(seconds=1)
        with patch.object(timezone, "now", return_value=due):
            self.assertEqual(
                migrate_tv_shows_to_preferred_provider_task()["migrated"], 1
            )
            self.assertEqual(
                migrate_tv_shows_to_preferred_provider_task()["migrated"], 0
            )
        self.assertEqual(
            list(trackers.values_list("pk", "user_id", "notes", "score")), notes
        )
        target = Item.objects.get(
            source="tvdb", media_type="tv", media_id=self.series["tvdb"]
        )
        self.assertEqual(
            list(trackers.values_list("item_id", "provider_switch_origin_id")),
            [(target.pk, show.pk), (target.pk, show.pk)],
        )

    def test_cli_dry_run_and_apply_hold_both_viewers_plays(self):
        self.track("tmdb")
        other = get_user_model().objects.create_user(username="other")
        self.track("tmdb", user=other)
        self.track("tvdb")
        before = self.retained_rows()
        reports = {}
        for apply in (False, True):
            with self.subTest(apply=apply):
                output = StringIO()
                call_command(
                    "merge_duplicate_provider_items",
                    username=self.user.username,
                    apply=apply,
                    stdout=output,
                )
                self.assertEqual(self.retained_rows(), before)
                self.assertIn("Skipped: 1", output.getvalue())
                self.assertIn("Errored: 0", output.getvalue())
                report = [
                    line
                    for line in output.getvalue().splitlines()
                    if line.startswith("Skipped ")
                ]
                self.assertEqual(len(report), 1)
                reports[apply] = report[0]
        self.assertEqual(reports.get(False), reports.get(True))

    def assert_orphan_holds(self, source):
        show, tracker = self.track_show("tmdb", self.user)
        native_id = self.catalogues[source][0][0]
        orphan = Item.objects.create(
            media_type="episode",
            source=source,
            media_id=self.series[source],
            season_number=1,
            episode_number=1,
            provider_episode_id=native_id,
        )
        with self.provider_responses(missing_season=True):
            result = tv_switch_decision.migrate_tv_item_to_tvdb(show)
        self.assertFalse(result.migrated)
        self.assertEqual(TV.objects.get(pk=tracker.pk).item_id, show.pk)
        self.assertEqual(Item.objects.get(pk=show.pk).source, "tmdb")
        orphan.refresh_from_db()
        self.assertEqual(
            (orphan.source, orphan.provider_episode_id), (source, native_id)
        )

    def test_shared_move_holds_source_episode_without_season_item(self):
        self.assert_orphan_holds("tmdb")

    def test_shared_move_holds_destination_episode_without_season_item(self):
        self.assert_orphan_holds("tvdb")

    def test_shared_move_retains_an_episode_addressed_only_by_an_order(self):
        show, _ = self.track_show("tmdb", self.user)
        order = persist_order(
            show,
            "tmdb",
            "401",
            "dvd",
            "DVD",
            {
                "episodes": [
                    {
                        "provider_episode_id": "51",
                        "season_number": 4,
                        "episode_number": 6,
                        "title": "Alpha",
                    },
                ]
            },
        )
        orphan = Item.objects.create(
            source="tmdb",
            media_id=order.media_id,
            media_type="episode",
            season_number=4,
            episode_number=6,
            episode_order=order,
            provider_episode_id="51",
        )
        result = tv_switch_decision.migrate_tv_item_to_tvdb(show)
        self.assertFalse(result.migrated)
        self.assertEqual(Item.objects.get(pk=show.pk).source, "tmdb")
        orphan.refresh_from_db()
        self.assertEqual(
            (orphan.episode_order_id, orphan.media_id, orphan.provider_episode_id),
            (order.pk, order.media_id, "51"),
        )

    def test_unwatched_rating_survives_missing_season(self):
        show, _, season = self.track("tmdb", watches=False)
        with self.provider_responses(missing_season=True):
            self.assertTrue(rate_episode(season, 1, 8))
            self.assertEqual(Episode.ratings.get(rating_only=True).score, 8)
            self.assertFalse(Episode.objects.exists())
            self.assert_settings_holds(show)

    def test_archived_season_watch_and_undo_record_survive_target_collision(self):
        show, tracker, season = self.track("tmdb")
        watches = list(Episode.objects.filter(related_season=season).order_by("pk"))
        order = persist_order(
            show,
            "tmdb",
            self.series["tmdb"],
            "dvd",
            "DVD",
            {
                "episodes": [
                    {
                        "provider_episode_id": "99",
                        "season_number": 1,
                        "episode_number": 1,
                        "title": "Combined",
                        "image": "",
                    }
                ],
            },
        )
        preview = preview_change(tracker, order)
        journal = apply_change(
            tracker,
            order,
            token=preview["token"],
            resolutions=[
                {"watch_ids": [watch.pk], "episode_ids": [], "archive": True}
                for watch in watches
            ],
        )
        self.assertTrue(Season.all_objects.get(pk=season.pk).order_archived)
        self.assertEqual(
            Episode.ratings.filter(order_archived=True).count(), len(watches)
        )
        self.track("tvdb")
        self.assert_settings_holds(show)
        self.assertTrue(Season.all_objects.get(pk=season.pk).order_archived)
        saved = EpisodeOrderChange.objects.get(pk=journal.pk)
        self.assertEqual(
            (
                saved.user_id,
                saved.tv_id,
                saved.order_id,
                saved.before_state,
                saved.mappings,
            ),
            (
                self.user.pk,
                tracker.pk,
                order.pk,
                journal.before_state,
                journal.mappings,
            ),
        )
        revert_change(tracker)
        self.assertEqual(
            list(
                Episode.objects.filter(related_season=season)
                .order_by("pk")
                .values_list("pk", "item_id")
            ),
            [(watch.pk, watch.item_id) for watch in watches],
        )
