"""Stored Rotten Tomatoes scores (#2671)."""

from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from app.models import Item, MediaTypes, Sources
from app.services import rottentomatoes_scores
from lists.models import CustomList, CustomListItem

PROVIDER = "app.providers.rottentomatoes"


@override_settings(ROTTEN_TOMATOES=True)
class RottenTomatoesBackfillTests(TestCase):
    """The background lookup saves scores and survives failures."""

    def setUp(self):
        """List two titles; one other title is in no one's library."""
        user = get_user_model().objects.create_user(username="rt", password="12345")
        custom = CustomList.objects.create(name="Films", owner=user)
        self.items = []
        for media_id, title in (("1", "First"), ("2", "Second"), ("3", "Unlisted")):
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=title,
            )
            self.items.append(item)
        for item in self.items[:2]:
            CustomListItem.objects.create(custom_list=custom, item=item)

    def test_backfill_saves_scores_once(self):
        """Listed titles get scores and are not asked about again."""
        page = {
            "tomatometer": {"value": 91},
            "popcornmeter": {"value": 77},
        }
        with (
            mock.patch(f"{PROVIDER}.find_match", return_value={"url": "https://rt/m"}),
            mock.patch(f"{PROVIDER}.page_scores", return_value=page),
        ):
            self.assertEqual(rottentomatoes_scores.backfill(), 2)
            self.assertEqual(rottentomatoes_scores.backfill(), 0)

        first, _, unlisted = (Item.objects.get(pk=item.pk) for item in self.items)
        self.assertEqual((first.rt_tomatometer, first.rt_popcornmeter), (91, 77))
        self.assertEqual(first.critic_rating, 9.1)
        self.assertIsNone(unlisted.rt_checked_at)

    def test_a_title_page_fetch_is_saved(self):
        """Opening a page saves its scores; a grouped anime is found too."""
        anime = Item.objects.create(
            media_id="9",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Grouped",
        )

        rottentomatoes_scores.store_fetched(
            MediaTypes.ANIME.value,
            "9",
            Sources.TMDB.value,
            {"tomatometer": {"value": 80}, "url": "https://rt/tv/grouped"},
        )

        anime.refresh_from_db()
        self.assertEqual((anime.rt_tomatometer, anime.rt_popcornmeter), (80, None))

    def test_no_match_is_remembered(self):
        """A title the site does not have is not searched again soon."""
        with mock.patch(f"{PROVIDER}.find_match", return_value=None):
            rottentomatoes_scores.backfill()

        self.assertFalse(rottentomatoes_scores.candidates().exists())

    def test_a_failing_site_stops_the_run_and_is_retried_later(self):
        """Errors do not record a no-match or hammer the site."""
        with (
            mock.patch.object(rottentomatoes_scores, "MAX_FAILURES_IN_A_ROW", 1),
            mock.patch(
                f"{PROVIDER}.find_match",
                side_effect=requests.exceptions.ConnectionError,
            ) as search,
        ):
            self.assertEqual(rottentomatoes_scores.backfill(), 0)

        self.assertEqual(search.call_count, 1)

    @override_settings(ROTTEN_TOMATOES=False)
    def test_nothing_is_looked_up_when_switched_off(self):
        """The server setting turns the lookup off."""
        with mock.patch(f"{PROVIDER}.find_match") as search:
            self.assertEqual(rottentomatoes_scores.backfill(), 0)
        search.assert_not_called()
