"""Season and episode pages stay in the library the viewer tracks (#2284)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import TV, Item, MediaTypes, Season, Sources, Status

MEDIA_ID = "42671"
IMAGE = "http://example.com/image.jpg"


def _metadata(*_args, **_kwargs):
    season = {
        "title": "Elfen Lied",
        "season_title": "Season 1",
        "season_number": 1,
        "media_id": MEDIA_ID,
        "media_type": MediaTypes.SEASON.value,
        "source": Sources.TMDB.value,
        "image": IMAGE,
        "details": {},
        "episodes": [
            {
                "episode_number": 1,
                "name": "A Chance Encounter",
                "air_date": "2004-07-25",
                "overview": "",
                "still_path": None,
                "runtime": 24,
            },
        ],
    }
    return {
        **season,
        "media_type": MediaTypes.TV.value,
        "related": {"seasons": []},
        "season/1": season,
    }


@patch("app.providers.services.get_media_metadata", side_effect=_metadata)
class SeasonLibraryChoiceTests(TestCase):
    """An address that names no library must not borrow another entry's."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",
            anime_enabled=True,
        )
        self.client.force_login(self.user)

    def _item(self, media_type, library, **numbers):
        return Item.objects.create(
            media_id=MEDIA_ID,
            source=Sources.TMDB.value,
            media_type=media_type,
            library_media_type=library,
            title="Elfen Lied",
            image=IMAGE,
            **numbers,
        )

    def _track(self, library, user=None):
        user = user or self.user
        season_library = "anime" if library == "anime" else "season"
        show = TV.objects.create(
            item=self._item(MediaTypes.TV.value, library),
            user=user,
            status=Status.IN_PROGRESS.value,
        )
        return Season.objects.create(
            item=self._item(MediaTypes.SEASON.value, season_library, season_number=1),
            user=user,
            related_tv=show,
            status=Status.IN_PROGRESS.value,
        )

    def _open(self, name="season_details", fragment="", **extra):
        url = reverse(
            name,
            kwargs={
                "source": Sources.TMDB.value,
                "media_id": MEDIA_ID,
                "title": "elfen-lied",
                "season_number": 1,
                **extra,
            },
        )
        data = {"fragment": fragment} if fragment else {}
        response = self.client.get(url, data, follow=True)
        self.assertEqual(response.status_code, 200)
        return response

    def _assert_library(self, response, library):
        self.assertEqual(response.context["parent_media_type"], library)

    def test_tv_show_ignores_an_untracked_anime_copy(self, _mock):
        self._item(MediaTypes.TV.value, "anime")
        season = self._track("tv")

        for fragment in ("", "secondary"):
            response = self._open(fragment=fragment)
            self._assert_library(response, "tv")
            self.assertNotContains(response, "/anime/42671/")
        self.assertEqual(response.context["current_instance"], season)
        self._assert_library(self._open("episode_details", episode_number=1), "tv")

    def test_other_users_anime_entry_does_not_move_my_page(self, _mock):
        other = get_user_model().objects.create_user(username="other", password="x")
        self._track("anime", user=other)
        self._track("tv")

        response = self._open(fragment="secondary")

        self._assert_library(response, "tv")
        self.assertNotContains(response, "/anime/42671/")

    def test_anime_only_show_opens_in_anime_from_a_plain_address(self, _mock):
        season = self._track("anime")

        response = self._open(fragment="secondary")

        self._assert_library(response, "anime")
        self.assertEqual(response.context["current_instance"], season)
        self._assert_library(self._open("episode_details", episode_number=1), "anime")
