"""A provider cache miss must not hide credits and streaming data held locally."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape

from app.models import (
    CreditRoleType,
    Item,
    ItemPersonCredit,
    ItemStudioCredit,
    MediaTypes,
    Person,
    Sources,
    Studio,
)
from app.providers import services
from app.services.metadata_fallback import NO_SYNOPSIS, stored_metadata_fallback

PROVIDERS = {
    "IT": {"flatrate": [{"provider_id": 8, "provider_name": "Netflix"}]},
}


def _credit(item, person_id, name, role_type, role, source=Sources.TMDB.value):
    person = Person.objects.create(
        source=source, source_person_id=person_id, name=name,
    )
    ItemPersonCredit.objects.create(
        item=item, person=person, role_type=role_type, role=role,
    )


class DetailCacheMissTests(TestCase):
    """Stored credits and availability survive a cache-only detail read."""

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="cache-miss", watch_provider_region="IT",
        )
        cls.movie = Item.objects.create(
            media_id="1280941",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Stored Movie",
            watch_providers=PROVIDERS,
        )
        _credit(cls.movie, "1", "Stored Actor", CreditRoleType.CAST.value, "Lead")
        _credit(cls.movie, "2", "Stored Director", CreditRoleType.CREW.value, "Director")

    def setUp(self):
        cache.clear()
        self.client.force_login(self.user)

    @patch("app.providers.services.session.request")
    def test_permanent_movie_page_shows_stored_credits_and_streaming(self, request):
        url = reverse(
            "floppy_identity_detail", args=["movie", self.movie.floppy_identity.pk],
        )

        response = self.client.get(url, {"fragment": "secondary"})

        self.assertContains(response, "Stored Actor")
        self.assertContains(response, "Stored Director")
        self.assertContains(response, "Netflix")
        request.assert_not_called()

    @patch("app.providers.services.session.request")
    def test_permanent_season_page_borrows_the_shows_credits_and_streaming(self, request):
        show = Item.objects.create(
            media_id="73021",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Stored Show",
            watch_providers=PROVIDERS,
        )
        _credit(show, "3", "Stored Voice", CreditRoleType.CAST.value, "Bean")
        season = Item.objects.create(
            media_id="73021",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Stored Show",
            season_number=1,
        )
        url = reverse(
            "floppy_identity_detail", args=["season", season.floppy_identity.pk],
        )

        response = self.client.get(url, {"fragment": "secondary"})

        self.assertContains(response, "Stored Voice")
        self.assertContains(response, "Netflix")
        request.assert_not_called()

    def _stored_episode_pages(self, synopsis):
        """Return the season's episode list and the episode page, read from storage."""
        shared = {"media_id": "73021", "source": Sources.TMDB.value, "season_number": 1}
        season = Item.objects.create(
            **shared, media_type=MediaTypes.SEASON.value, title="Stored Show",
        )
        episode = Item.objects.create(
            **shared,
            media_type=MediaTypes.EPISODE.value,
            episode_number=1,
            title="Stored Pilot",
            synopsis=synopsis,
        )
        with patch("app.providers.services.session.request") as request:
            pages = {
                "season": self.client.get(
                    reverse(
                        "floppy_identity_detail",
                        args=["season", season.floppy_identity.pk],
                    ),
                    {"fragment": "secondary"},
                ),
                "episode": self.client.get(
                    reverse(
                        "floppy_identity_detail",
                        args=["episode", episode.floppy_identity.pk],
                    ),
                ),
            }
        request.assert_not_called()
        return pages

    def test_permanent_pages_show_the_saved_episode_description(self):
        pages = self._stored_episode_pages("Bean's first day away from the castle.")

        for name, response in pages.items():
            with self.subTest(page=name):
                self.assertContains(response, "Stored Pilot")
                self.assertContains(
                    response, escape("Bean's first day away from the castle."),
                )

    def test_permanent_pages_hide_a_saved_placeholder_description(self):
        pages = self._stored_episode_pages(NO_SYNOPSIS)

        season_row = pages["season"].context["media"]["episodes"][0]
        self.assertEqual(season_row["title"], "Stored Pilot")
        self.assertEqual(season_row["overview"], "")
        self.assertEqual(pages["episode"].context["media"]["synopsis"], "")

    @patch("app.providers.services.get_media_metadata")
    def test_missing_season_keeps_borrowed_data_on_later_visits(self, metadata):
        metadata.return_value = {"title": "Stored Show"}
        show = Item.objects.create(
            media_id="73021",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Stored Show",
            watch_providers=PROVIDERS,
        )
        _credit(show, "3", "Stored Voice", CreditRoleType.CAST.value, "Bean")
        url = reverse("season_details", args=["tmdb", "73021", "stored-show", 1])

        for _ in range(2):
            response = self.client.get(url, {"fragment": "secondary"})

            self.assertContains(response, "Stored Voice")
            self.assertContains(response, "Netflix")

        season = Item.objects.get(
            media_id="73021", media_type=MediaTypes.SEASON.value,
        )
        # The later visit took the saved local-only path, not the first one.
        self.assertEqual(season.provider_metadata_status, "local_only_missing_season")
        # The shared fallback the app's API uses borrows from the show too.
        fallback = stored_metadata_fallback(season)
        self.assertEqual(fallback["cast"][0]["name"], "Stored Voice")
        self.assertEqual(fallback["providers"], PROVIDERS)

    @patch("app.providers.services.get_media_metadata")
    def test_provider_failure_keeps_stored_credit_rows(self, metadata):
        metadata.side_effect = services.ProviderCacheMissError(Sources.TMDB.value)
        show = Item.objects.create(
            media_id="73021",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Stored Show",
        )
        studio = Studio.objects.create(
            source=Sources.TMDB.value, source_studio_id="9", name="Stored Studio",
        )
        ItemStudioCredit.objects.create(item=show, studio=studio)

        response = self.client.get(
            reverse("media_details", args=["tmdb", "tv", "73021", "stored-show"]),
            {"fragment": "secondary"},
        )

        self.assertEqual(response.status_code, 200)
        # No stored people, so the old code synced the empty fallback over the studio.
        self.assertTrue(show.studio_credits.exists())

    def test_fallback_omits_person_link_from_another_provider(self):
        game = Item.objects.create(
            media_id="7",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Stored Game",
        )
        _credit(
            game, "nm1", "Voice Actor", CreditRoleType.CAST.value, "Hero",
            source=Sources.IMDB.value,
        )

        cast = stored_metadata_fallback(game)["cast"]

        self.assertEqual(cast[0]["name"], "Voice Actor")
        self.assertNotIn("person_id", cast[0])
