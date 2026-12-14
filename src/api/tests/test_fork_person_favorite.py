from http import HTTPStatus as HTTP  # noqa: N814

from app import favorites
from app.models import MediaTypes, Person, PersonTag, Tag

from .base import FloppyApiTestCase


class PersonFavoriteApiTests(FloppyApiTestCase):
    """A person favorite is membership of the same reserved tag media uses."""

    def setUp(self):
        super().setUp()
        self.person = Person.objects.create(
            source="tmdb",
            source_person_id="287",
            name="Actor With No Plays",
        )
        self.args = ("tmdb", "287")

    def _favorite(self, favorited, headers=None):
        return self.call_api(
            "post",
            "api_person_favorite",
            args=self.args,
            payload={"favorited": favorited},
            headers=headers or self.auth_headers,
        )

    def test_first_favorite_creates_the_one_shared_reserved_tag(self):
        """An actor with no watched content can be favorited; media shares the tag."""
        movie = self.items_by_type[MediaTypes.MOVIE.value][0]
        favorites.set_favorite(self.user1, movie, True)
        before = favorites.favorite_tag(self.user1)

        response = self._favorite(True)

        self.assertEqual(response.status_code, HTTP.OK)
        self.assertTrue(response.json()["favorited"])
        self.assertEqual(
            Tag.objects.filter(user=self.user1, kind=Tag.Kind.FAVORITES).count(),
            1,
        )
        self.assertEqual(favorites.favorite_tag(self.user1), before)
        self.assertTrue(favorites.is_favorite(self.user1, self.person))
        self.assertTrue(favorites.is_favorite(self.user1, movie))

    def test_first_use_creates_exactly_one_tag_when_none_exists(self):
        self.assertIsNone(favorites.favorite_tag(self.user1))
        read = self.call_api(
            "get", "api_person_favorite", args=self.args, headers=self.auth_headers,
        )
        self.assertFalse(read.json()["favorited"])
        self.assertIsNone(favorites.favorite_tag(self.user1))  # reading creates nothing

        self._favorite(True)
        self._favorite(True)  # retry is harmless
        self.assertEqual(Tag.objects.filter(user=self.user1).count(), 1)
        self.assertEqual(PersonTag.objects.count(), 1)

    def test_unfavorite_keeps_other_tags_and_media_favorites(self):
        movie = self.items_by_type[MediaTypes.MOVIE.value][0]
        favorites.set_favorite(self.user1, movie, True)
        other = Tag.objects.create(user=self.user1, name="Rewatch")
        PersonTag.objects.create(tag=other, person=self.person)
        self._favorite(True)

        response = self._favorite(False)

        self.assertFalse(response.json()["favorited"])
        self.assertTrue(favorites.is_favorite(self.user1, movie))
        self.assertTrue(PersonTag.objects.filter(tag=other, person=self.person).exists())

    def test_heart_follows_the_reserved_tag_not_its_name(self):
        """Renaming Favorites does not change the heart; deleting it clears both kinds."""
        movie = self.items_by_type[MediaTypes.MOVIE.value][0]
        favorites.set_favorite(self.user1, movie, True)
        self._favorite(True)
        tag = favorites.favorite_tag(self.user1)

        renamed = self.call_api(
            "patch", "api_tag_detail", args=(tag.id,),
            payload={"name": "Best"}, headers=self.auth_headers,
        )
        self.assertEqual(renamed.status_code, HTTP.OK)
        self.assertTrue(favorites.is_favorite(self.user1, self.person))

        deleted = self.call_api(
            "delete", "api_tag_detail", args=(tag.id,), headers=self.auth_headers,
        )
        self.assertEqual(deleted.status_code, HTTP.NO_CONTENT)
        self.assertFalse(favorites.is_favorite(self.user1, self.person))
        self.assertFalse(favorites.is_favorite(self.user1, movie))
        self.assertEqual(PersonTag.objects.count(), 0)

    def test_tag_editor_and_heart_stay_in_sync(self):
        """Putting the reserved tag on a person through the tag API fills the heart."""
        self._favorite(True)
        self._favorite(False)
        tag = favorites.ensure_favorite_tag(self.user1)

        put = self.call_api(
            "put", "api_person_tag_detail", args=(*self.args, tag.id),
            headers=self.auth_headers,
        )
        self.assertEqual(put.status_code, HTTP.OK)
        self.assertTrue(put.json()["favorited"])
        listed = {row["id"]: row for row in put.json()["tags"]}
        self.assertTrue(listed[tag.id]["hasTag"])
        self.assertTrue(listed[tag.id]["reserved"])

        gone = self.call_api(
            "delete", "api_person_tag_detail", args=(*self.args, tag.id),
            headers=self.auth_headers,
        )
        self.assertFalse(gone.json()["favorited"])

    def test_ordinary_person_tags(self):
        tag = Tag.objects.create(user=self.user1, name="Directors")
        put = self.call_api(
            "put", "api_person_tag_detail", args=(*self.args, tag.id),
            headers=self.auth_headers,
        )
        self.assertFalse(put.json()["favorited"])
        read = self.call_api(
            "get", "api_person_tags", args=self.args, headers=self.auth_headers,
        )
        self.assertEqual(
            [(row["name"], row["hasTag"]) for row in read.json()["tags"]],
            [("Directors", True)],
        )

    def test_two_accounts_are_independent(self):
        self._favorite(True)
        other = self.call_api(
            "get", "api_person_favorite", args=self.args, headers=self.auth_headers2,
        )
        self.assertFalse(other.json()["favorited"])
        self._favorite(True, headers=self.auth_headers2)
        self.assertEqual(PersonTag.objects.count(), 2)

    def test_wrong_owner_tag_unknown_person_and_bad_body_are_rejected(self):
        foreign = Tag.objects.create(user=self.user2, name="Theirs")
        response = self.call_api(
            "put", "api_person_tag_detail", args=(*self.args, foreign.id),
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.NOT_FOUND)
        self.assertEqual(PersonTag.objects.count(), 0)

        missing = self.call_api(
            "post", "api_person_favorite", args=("tmdb", "0"),
            payload={"favorited": True}, headers=self.auth_headers,
        )
        self.assertEqual(missing.status_code, HTTP.NOT_FOUND)
        self.assertEqual(Tag.objects.filter(user=self.user1).count(), 0)

        bad = self.call_api(
            "post", "api_person_favorite", args=self.args,
            payload={"favorited": "yes"}, headers=self.auth_headers,
        )
        self.assertEqual(bad.status_code, HTTP.BAD_REQUEST)

    def test_unauthenticated_is_rejected(self):
        response = self.call_api("post", "api_person_favorite", args=self.args,
                                 payload={"favorited": True})
        self.assertIn(response.status_code, {HTTP.UNAUTHORIZED, HTTP.FORBIDDEN})
        self.assertEqual(PersonTag.objects.count(), 0)

    def test_tag_index_counts_people_and_lists_them_per_owner(self):
        self._favorite(True)
        tag = favorites.favorite_tag(self.user1)

        index = self.call_api("get", "api_tags", headers=self.auth_headers).json()
        row = next(t for t in index["results"] if t["id"] == tag.id)
        self.assertEqual(row["person_count"], 1)
        self.assertIn({"media_type": "people", "count": 1}, row["type_breakdown"])

        people = self.call_api(
            "get", "api_tag_people", args=(tag.id,), headers=self.auth_headers,
        ).json()
        self.assertEqual([p["personId"] for p in people["results"]], ["287"])

        foreign = self.call_api(
            "get", "api_tag_people", args=(tag.id,), headers=self.auth_headers2,
        )
        self.assertEqual(foreign.status_code, HTTP.NOT_FOUND)
