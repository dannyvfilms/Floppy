import json
import re
from datetime import date
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from app.anime_seasons import ANIME_SEASON_MIN_YEAR
from app.models import Anime, Item, MediaTypes, Sources, Status
from app.providers.services import ProviderAPIError

CONFIGURED = "app.anime_seasons.credentials.is_configured"
SEASONAL = "app.anime_seasons.mal.seasonal_anime"
LOCALDATE = "app.anime_seasons.timezone.localdate"


def anime(media_id, title, anime_format="tv", score=8.0, popularity=10):
    return {
        "media_id": str(media_id),
        "source": Sources.MAL.value,
        "media_type": MediaTypes.ANIME.value,
        "title": title,
        "original_title": title,
        "localized_title": title,
        "image": f"https://example.com/{media_id}.jpg",
        "release_date": "2026-01-01",
        "format": anime_format,
        "score": score,
        "popularity_rank": popularity,
    }


class AnimeSeasonsTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="anime-seasons-user",
            password="secret123",
        )
        self.client.login(username=self.user.username, password="secret123")

    @staticmethod
    def _track_action(model):
        return next(
            action
            for action in model["actions"]["items"]
            if action.get("modal") == "track"
        )


class AnimeSeasonsPageTests(AnimeSeasonsTestCase):
    """The web page: the shared page model as props over server media cards."""

    @staticmethod
    def _props(response):
        return json.loads(
            re.search(
                r'<script id="anime-seasons-page-props" type="application/json">'
                r"(.*?)</script>",
                response.content.decode(),
                re.DOTALL,
            ).group(1),
        )

    @staticmethod
    def _card_models(response):
        """Return the React card models the page embeds via json_script."""
        scripts = re.findall(
            r'<script id="media-card-[0-9a-f]+" type="application/json">(.*?)</script>',
            response.content.decode(),
            re.DOTALL,
        )
        return [json.loads(script)["model"] for script in scripts]

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_page_mounts_the_shared_view_over_the_server_card_grid(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_seasonal_anime.return_value = [
            anime(2, "TV Second", score=7.0, popularity=1),
            anime(1, "Movie First", "movie", score=9.0, popularity=2),
        ]

        response = self.client.get(
            reverse("anime_seasons"),
            {"year": 2026, "season": "winter", "format": "movie", "sort": "score"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-anime-seasons-page-root")
        self.assertContains(response, 'data-page-slot="anime-seasons-content"')
        self.assertContains(response, '<div class="media-grid">')
        self.assertEqual(
            [entry["title"] for entry in response.context["entries"]],
            ["Movie First"],
        )
        self.assertContains(response, "/details/mal/anime/1/movie-first")
        props = self._props(response)
        self.assertEqual(props["state"], "ready")
        self.assertEqual(props["count"], 1)
        self.assertEqual(props["season"]["label"], "Winter 2026")
        self.assertEqual(props["options"]["summary"], "Released: Winter 2026")
        self.assertEqual(props["options"]["summaryShort"], "Winter 2026")
        self.assertEqual(
            props["filters"]["fields"],
            {
                "releaseYear": "2026",
                "releaseSeason": "winter",
                "releaseMonth": "all",
                "format": "movie",
            },
        )
        self.assertEqual(props["filters"]["sort"], "score")
        self.assertEqual(props["filters"]["direction"], "desc")
        mock_seasonal_anime.assert_called_once_with(2026, "winter")

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_tracked_cards_show_their_status_and_edit_the_entry(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Planned Anime",
        )
        tracked = Anime.objects.create(
            user=self.user,
            item=item,
            status=Status.PLANNING.value,
        )
        mock_seasonal_anime.return_value = [anime(1, "Planned Anime")]

        response = self.client.get(reverse("anime_seasons"))

        (model,) = self._card_models(response)
        self.assertEqual(model["statusChip"]["status"], Status.PLANNING.value)
        self.assertEqual(
            self._track_action(model)["vals"]["instance_id"],
            str(tracked.id),
        )

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_untracked_card_explicitly_opens_create_mode(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_seasonal_anime.return_value = [anime(1, "Untracked Anime")]

        response = self.client.get(reverse("anime_seasons"))

        # No instance_id (not even an empty one) so the track modal opens in
        # create mode instead of editing some other entry.
        (model,) = self._card_models(response)
        self.assertIsNone(model["statusChip"])
        self.assertNotIn("instance_id", self._track_action(model)["vals"])

    @override_settings(DEBUG=True)
    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_untracked_card_renders_in_debug_mode(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_seasonal_anime.return_value = [anime(1, "Untracked Anime")]

        response = self.client.get(reverse("anime_seasons"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'alt="Untracked Anime"')

    @patch(CONFIGURED, return_value=False)
    def test_missing_credentials_link_to_the_provider_settings(
        self,
        _mock_is_configured,
    ):
        props = self._props(self.client.get(reverse("anime_seasons")))

        self.assertEqual(props["state"], "error")
        self.assertIn("Add a MyAnimeList client ID", props["error"]["body"])
        self.assertEqual(
            props["error"]["settingsUrl"],
            reverse("provider_detail", kwargs={"slug": "mal"}),
        )

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_rejected_credentials_show_the_provider_error(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        response = requests.Response()
        response.status_code = 400
        response._content = b"{}"
        mock_seasonal_anime.side_effect = ProviderAPIError(
            Sources.MAL.value,
            requests.HTTPError(response=response),
            "Invalid API key",
        )

        page = self.client.get(reverse("anime_seasons"))

        self.assertEqual(page.status_code, 200)
        props = self._props(page)
        self.assertIn("Invalid API key", props["error"]["body"])
        self.assertEqual(
            props["error"]["settingsUrl"],
            reverse("provider_detail", kwargs={"slug": "mal"}),
        )

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL, return_value=[])
    @patch(LOCALDATE)
    def test_invalid_params_fall_back_to_the_current_cour(
        self,
        mock_localdate,
        _mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_localdate.return_value = date(2026, 7, 15)

        props = self._props(
            self.client.get(
                reverse("anime_seasons"),
                {
                    "year": "bad",
                    "season": "monsoon",
                    "format": "invalid",
                    "sort": "new",
                    "direction": "sideways",
                    "statuses": "Planning,bogus",
                },
            ),
        )

        self.assertEqual(
            props["query"],
            {
                "year": 2026,
                "season": "summer",
                "month": "all",
                "format": "all",
                "sort": "popularity",
                "direction": "desc",
                "statuses": ["Planning"],
            },
        )

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL, return_value=[])
    @patch(LOCALDATE)
    def test_release_filters_follow_todays_date(
        self,
        mock_localdate,
        _mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_localdate.return_value = date(2030, 1, 10)

        props = self._props(self.client.get(reverse("anime_seasons")))

        sections = {
            section["key"]: section["options"]
            for section in props["options"]["sections"]
        }
        self.assertEqual(sections["releaseYear"][0]["value"], "2031")
        self.assertEqual(
            sections["releaseYear"][-1]["value"], str(ANIME_SEASON_MIN_YEAR)
        )
        self.assertEqual(
            [option["value"] for option in sections["releaseSeason"]],
            ["all", "winter", "spring", "summer", "fall"],
        )
        self.assertEqual(len(sections["releaseMonth"]), 13)

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_a_whole_year_lists_each_title_once(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_seasonal_anime.side_effect = lambda _year, season: [
            anime(1, "Long Runner"),
            anime(len(season), season.title()),
        ]

        response = self.client.get(
            reverse("anime_seasons"),
            {"year": 2026, "season": "all", "sort": "title"},
        )

        titles = [entry["title"] for entry in response.context["entries"]]
        self.assertEqual(titles.count("Long Runner"), 1)
        self.assertEqual(mock_seasonal_anime.call_count, 4)
        self.assertEqual(self._props(response)["season"]["label"], "2026")

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_season_keeps_still_airing_and_month_shows_premieres(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_seasonal_anime.return_value = [
            {**anime(1, "Long Runner"), "release_date": "1999-10-20"},
            {**anime(2, "October Show"), "release_date": "2026-10-03"},
            {**anime(3, "November Show"), "release_date": "2026-11-01"},
        ]

        def titles(**params):
            response = self.client.get(
                reverse("anime_seasons"), {"year": 2026, "sort": "title", **params}
            )
            return [entry["title"] for entry in response.context["entries"]]

        self.assertIn("Long Runner", titles(season="fall"))
        # The month picks its season even when another is named.
        self.assertEqual(titles(season="spring", month=10), ["October Show"])
        mock_seasonal_anime.assert_called_with(2026, "fall")

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL, return_value=[])
    @patch(LOCALDATE)
    def test_named_seasons_resolve_from_today(
        self,
        mock_localdate,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_localdate.return_value = date(2026, 12, 22)

        self.client.get(reverse("anime_seasons"), {"season": "next"})

        mock_seasonal_anime.assert_called_once_with(2027, "winter")

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_empty_states_tell_an_empty_season_from_filters_that_match_nothing(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_seasonal_anime.return_value = []
        empty = self._props(self.client.get(reverse("anime_seasons")))
        mock_seasonal_anime.return_value = [anime(1, "TV Only")]
        filtered = self._props(
            self.client.get(reverse("anime_seasons"), {"format": "movie"}),
        )

        self.assertEqual(empty["state"], "empty")
        self.assertEqual(
            empty["empty"]["body"],
            "MyAnimeList has no anime listed for this season yet.",
        )
        self.assertEqual(filtered["state"], "empty")
        self.assertEqual(filtered["empty"]["body"], "No anime match these filters.")

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_status_filter_and_sort_directions(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        item = Item.objects.create(
            media_id="3",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Gamma",
        )
        Anime.objects.create(user=self.user, item=item, status=Status.PLANNING.value)
        mock_seasonal_anime.return_value = [
            anime(1, "Alpha", score=None, popularity=3),
            anime(2, "Beta", score=7.5, popularity=1),
            anime(3, "Gamma", score=9.0, popularity=None),
        ]

        def titles(**params):
            response = self.client.get(reverse("anime_seasons"), params)
            return [entry["title"] for entry in response.context["entries"]]

        self.assertEqual(titles(), ["Beta", "Alpha", "Gamma"])
        self.assertEqual(titles(direction="asc"), ["Alpha", "Beta", "Gamma"])
        self.assertEqual(titles(sort="score"), ["Gamma", "Beta", "Alpha"])
        self.assertEqual(
            titles(sort="title", direction="desc"), ["Gamma", "Beta", "Alpha"]
        )
        self.assertEqual(titles(statuses="untracked"), ["Beta", "Alpha"])
        self.assertEqual(titles(statuses="Planning"), ["Gamma"])

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_filters_do_not_mutate_the_cached_listing(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        listing = [
            anime(1, "Zeta", popularity=2),
            anime(2, "Alpha", "movie", popularity=1),
        ]
        mock_seasonal_anime.return_value = listing

        self.client.get(reverse("anime_seasons"), {"sort": "title", "format": "tv"})

        self.assertEqual([entry["title"] for entry in listing], ["Zeta", "Alpha"])
        self.assertNotIn("item", listing[0])

    def test_discover_anime_tab_loads_the_season_row(self):
        response = self.client.get(reverse("discover"), {"media_type": "anime"})

        self.assertContains(response, reverse("anime_season_row"))
        self.assertContains(response, "data-discover-header-root", count=1)

        other = self.client.get(reverse("discover"), {"media_type": "movie"})
        self.assertNotContains(other, reverse("anime_season_row"))

    @patch(CONFIGURED, return_value=False)
    def test_no_place_is_held_for_a_season_row_that_cannot_load(self, _configured):
        response = self.client.get(reverse("discover_rows"), {"media_type": "anime"})

        self.assertNotContains(response, reverse("anime_season_row"))

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    @patch(LOCALDATE)
    def test_season_row_shows_next_season_and_links_its_title_to_the_grid(
        self,
        mock_localdate,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_localdate.return_value = date(2026, 12, 22)
        mock_seasonal_anime.return_value = [anime(1, "Winter Show")]

        response = self.client.get(reverse("anime_season_row"))

        self.assertContains(response, "data-rails-row-root")
        self.assertContains(response, "Winter 2027")
        self.assertContains(response, "Winter Show")
        self.assertContains(response, "year=2027&amp;season=winter")
        self.assertContains(response, "Select the title to see the whole season.")

    @patch(CONFIGURED, return_value=False)
    def test_season_row_is_left_out_without_a_listing(self, _mock_is_configured):
        response = self.client.get(reverse("anime_season_row"))

        self.assertEqual(response.content, b"")

    def test_anime_seasons_requires_login(self):
        self.client.logout()

        response = self.client.get(reverse("anime_seasons"))

        self.assertEqual(response.status_code, 302)


class AnimeSeasonsAPITests(AnimeSeasonsTestCase):
    """/api/v1/discover/anime-seasons/: the same page model plus card models."""

    url = "/api/v1/discover/anime-seasons/"

    @patch(CONFIGURED, return_value=True)
    @patch(SEASONAL)
    def test_returns_the_page_model_with_native_card_models(
        self,
        mock_seasonal_anime,
        _mock_is_configured,
    ):
        mock_seasonal_anime.return_value = [
            anime(1, "First", popularity=2),
            anime(2, "Second", "movie", popularity=1),
        ]

        response = self.client.get(
            self.url,
            {"year": 2025, "season": "spring", "format": "tv"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["season"]["label"], "Spring 2025")
        self.assertEqual(payload["count"], 1)
        (result,) = payload["results"]
        self.assertEqual(result["key"], "mal-1")
        self.assertEqual(result["card"]["title"], "First")
        identity = result["card"]["quickStatus"]["identity"]
        self.assertEqual(
            (identity["source"], identity["mediaId"]),
            (Sources.MAL.value, "1"),
        )
        self.assertNotIn("instance_id", self._track_action(result["card"])["vals"])

    @patch(CONFIGURED, return_value=False)
    def test_missing_credentials_return_the_error_state(self, _mock_is_configured):
        payload = self.client.get(self.url).json()

        self.assertEqual(payload["state"], "error")
        self.assertEqual(payload["results"], [])
        self.assertEqual(
            payload["error"]["settingsUrl"],
            reverse("provider_detail", kwargs={"slug": "mal"}),
        )

    def test_is_hidden_when_discover_is_off(self):
        self.user.show_discover = False
        self.user.save(update_fields=["show_discover"])

        self.assertEqual(self.client.get(self.url).status_code, 404)
