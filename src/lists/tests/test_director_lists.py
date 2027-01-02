from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import Item, MediaTypes, Movie, Sources
from lists import director_lists
from lists.models import CustomList, CustomListItem
from lists.tasks import sync_director_lists_task

PERSON_ID = "608"


def _credit(media_id, role="Director", media_type="movie", credit_type="crew"):
    return {
        "media_id": media_id,
        "source": Sources.TMDB.value,
        "media_type": media_type,
        "title": f"Film {media_id}",
        "image": "none.svg",
        "year": 2000 + int(media_id),
        "release_date": None,
        "credit_type": credit_type,
        "role": role,
        "department": "Directing" if credit_type == "crew" else "Acting",
    }


def _person(*entries):
    return {"name": "Hayao Miyazaki", "filmography": list(entries)}


FILMOGRAPHY = _person(
    _credit("1"),
    # Acted in and directed: counts.
    _credit("2", role="Himself", credit_type="cast"),
    _credit("2"),
    # Not a film, not the Director job, or only acted in.
    _credit("3", media_type="tv"),
    _credit("4", role="Continuity"),
    _credit("5", role="Narrator", credit_type="cast"),
)


@patch("app.providers.tmdb.person", return_value=FILMOGRAPHY)
class DirectorListTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="fan", password="x")
        self.client.force_login(self.user)

    def _follow(self):
        return self.client.post(reverse("person_follow_director", args=[PERSON_ID]))

    def _ids(self, custom_list):
        return sorted(custom_list.items.values_list("media_id", flat=True))

    def test_follow_lists_only_directed_films_without_tracking_them(self, _person_mock):
        response = self._follow()

        custom_list = CustomList.objects.get()
        self.assertEqual(response.json()["listId"], custom_list.id)
        self.assertEqual(custom_list.name, "Directed by Hayao Miyazaki")
        self.assertEqual(self._ids(custom_list), ["1", "2"])
        self.assertFalse(Movie.objects.exists())
        page = self.client.get(reverse("list_detail", args=[custom_list.id]))
        self.assertContains(page, "Film 1")

    def test_follow_twice_reuses_the_list(self, _person_mock):
        first = self._follow().json()["listId"]
        self.assertEqual(self._follow().json()["listId"], first)
        self.assertEqual(CustomList.objects.count(), 1)

    def test_daily_sync_adds_and_removes_but_keeps_manual_additions(self, person_mock):
        self._follow()
        custom_list = CustomList.objects.get()
        manual = Item.objects.create(
            media_id="99",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Added by hand",
        )
        CustomListItem.objects.create(
            custom_list=custom_list, item=manual, added_by=self.user
        )
        person_mock.return_value = _person(_credit("2"), _credit("6"))

        sync_director_lists_task()

        self.assertEqual(self._ids(custom_list), ["2", "6", "99"])

    def test_empty_provider_answer_removes_nothing(self, person_mock):
        self._follow()
        person_mock.return_value = _person()

        sync_director_lists_task()

        self.assertEqual(self._ids(CustomList.objects.get()), ["1", "2"])

    def test_nobody_to_follow(self, person_mock):
        person_mock.return_value = _person(_credit("4", role="Continuity"))

        self.assertEqual(self._follow().status_code, 404)
        self.assertFalse(CustomList.objects.exists())

    def test_api_follow(self, _person_mock):
        response = self.client.post(f"/api/v1/people/tmdb/{PERSON_ID}/director-list/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["listId"], CustomList.objects.get().id)

    def test_person_page_filter_and_button(self, _person_mock):
        url = reverse("person_detail", args=[Sources.TMDB.value, PERSON_ID, "x"])

        data = self.client.get(url, {"format": "json"}).json()
        self.assertIn("Director (movies)", data["filters"]["departments"])
        self.assertIsNone(data["followDirector"]["listId"])

        data = self.client.get(
            url, {"format": "json", "department": "Director (movies)"}
        ).json()
        self.assertEqual(
            sorted(entry["mediaId"] for entry in data["filmography"]), ["1", "2"]
        )

        self.assertEqual(director_lists.find_list(self.user, PERSON_ID), None)
        self._follow()
        data = self.client.get(url, {"format": "json"}).json()
        self.assertEqual(data["followDirector"]["listId"], CustomList.objects.get().id)
