from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import TV, Episode, Item, Season
from app.services.floppy_identity import identity_for_item
from app.services.identity_watches import record_addressed_watch

COMMON = {"source": "tmdb", "media_id": "226698"}


class LegacyTvBucketSeasonTests(TestCase):
    """A season stored in the legacy "tv" bucket must stay one season."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="season-keeper")
        show = Item.objects.create(**COMMON, media_type="tv", title="Show")
        # Rows written before seasons had their own bucket carry the show's.
        self.legacy = Item.objects.create(
            **COMMON,
            media_type="season",
            season_number=3,
            library_media_type="tv",
            title="Show",
        )
        self.episode = Item.objects.create(
            **COMMON,
            media_type="episode",
            season_number=3,
            episode_number=1,
            library_media_type="tv",
            title="Show",
        )
        self.tv = TV.objects.create(user=self.user, item=show, status="In progress")
        self.season = Season.objects.create(
            user=self.user, item=self.legacy, related_tv=self.tv, status="In progress"
        )
        self.url = reverse("season_details", args=["tmdb", "226698", "show", 3])

    def _season_items(self):
        return Item.objects.filter(**COMMON, media_type="season", season_number=3)

    def _duplicate(self):
        """Recreate the shape the old episode-page watch path left behind."""
        duplicate = Item.objects.create(
            **COMMON,
            media_type="season",
            season_number=3,
            library_media_type="season",
            title="Show",
        )
        season = Season.objects.create(
            user=self.user, item=duplicate, related_tv=self.tv, status="In progress"
        )
        Episode.objects.create(
            related_season=season,
            item=self.episode,
            status="Completed",
            end_date=timezone.now(),
        )
        return duplicate, season

    def _location_identity(self, response):
        self.assertEqual(response.status_code, 302)
        return response["Location"].split("?")[0].rstrip("/").rsplit("/", 1)[-1]

    def test_episode_page_watch_reuses_the_legacy_bucket_season(self):
        play, created = record_addressed_watch(
            self.user, identity_for_item(self.episode)
        )

        self.assertTrue(created)
        self.assertEqual(play.related_season_id, self.season.pk)
        self.assertEqual(list(self._season_items()), [self.legacy])
        self.assertEqual(Season.objects.filter(related_tv=self.tv).count(), 1)

    def test_legacy_season_address_opens_one_record_not_the_picker(self):
        self._duplicate()
        self.client.force_login(self.user)

        for query in ("", "?public_view=1"):
            with self.subTest(query=query):
                response = self.client.get(self.url + query)
                self.assertEqual(
                    self._location_identity(response),
                    str(identity_for_item(self.legacy).pk),
                )

    def test_season_address_prefers_the_copy_the_viewer_tracks(self):
        duplicate, _season = self._duplicate()
        self.season.delete()
        self.client.force_login(self.user)

        response = self.client.get(self.url)

        self.assertEqual(
            self._location_identity(response), str(identity_for_item(duplicate).pk)
        )

    def test_repair_dry_run_writes_nothing_and_apply_merges(self):
        duplicate, duplicate_season = self._duplicate()
        duplicate_identity = identity_for_item(duplicate)

        out = StringIO()
        call_command("repair_duplicate_season_buckets", stdout=out)
        self.assertIn("DRY RUN", out.getvalue())
        self.assertIn(f"item {duplicate.pk} [season] -> item {self.legacy.pk} [tv]", out.getvalue())
        self.assertEqual(self._season_items().count(), 2)
        self.assertTrue(Season.objects.filter(pk=duplicate_season.pk).exists())

        call_command("repair_duplicate_season_buckets", "--apply", stdout=StringIO())

        self.assertEqual(list(self._season_items()), [self.legacy])
        self.assertFalse(Season.objects.filter(pk=duplicate_season.pk).exists())
        play = Episode.objects.get(item=self.episode)
        self.assertEqual(play.related_season_id, self.season.pk)
        # The merged copy's permanent address stays, detached, and the
        # season page still opens the surviving record without a picker.
        duplicate_identity.refresh_from_db()
        self.assertIsNone(duplicate_identity.item_id)
        self.client.force_login(self.user)
        self.assertEqual(
            self._location_identity(self.client.get(self.url)),
            str(identity_for_item(self.legacy).pk),
        )
        out = StringIO()
        call_command("repair_duplicate_season_buckets", "--apply", stdout=out)
        self.assertIn("0 duplicated season(s)", out.getvalue())
