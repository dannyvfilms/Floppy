"""REST writes for a show stored in the Anime library bucket (issue #1532)."""

from unittest.mock import patch

from django.urls import reverse

from app.models import (
    TV,
    Anime,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from lists.models import CustomList

from .base import FloppyApiTestCase

MEDIA_ID = "209867"
ANIME = MediaTypes.ANIME.value


class AnimeBucketWriteTests(FloppyApiTestCase):
    """A TMDB show whose rows all sit in the anime bucket."""

    def setUp(self):
        """Create a tracked show, season and watched episode in the anime bucket."""
        super().setUp()
        metadata_patcher = patch(
            "api.views.services.get_media_metadata",
            return_value={
                "title": "Frieren",
                "image": "https://example.com/x.jpg",
                "episodes": [{"episode_number": 1}, {"episode_number": 2}],
                "related": {"seasons": [{"season_number": 1}]},
            },
        )
        metadata_patcher.start()
        self.addCleanup(metadata_patcher.stop)
        common = {
            "media_id": MEDIA_ID,
            "source": Sources.TMDB.value,
            "library_media_type": ANIME,
            "image": "https://example.com/x.jpg",
        }
        tv_item = Item.objects.create(
            media_type=MediaTypes.TV.value,
            title="Frieren",
            **common,
        )
        self.season_item = Item.objects.create(
            media_type=MediaTypes.SEASON.value,
            title="Frieren S1",
            season_number=1,
            **common,
        )
        episode_item = Item.objects.create(
            media_type=MediaTypes.EPISODE.value,
            title="Frieren E2",
            season_number=1,
            episode_number=2,
            **common,
        )
        tv = TV.objects.create(item=tv_item, user=self.user1, status=Status.COMPLETED.value)
        self.season = Season.objects.create(
            item=self.season_item,
            user=self.user1,
            related_tv=tv,
            status=Status.COMPLETED.value,
        )
        self.season_payload = {
            "source": Sources.TMDB.value,
            "media_id": MEDIA_ID,
            "season_number": 1,
            "status": 0,
            "score": 7,
            "library_media_type": ANIME,
        }
        self.episode = Episode.objects.create(
            item=episode_item,
            related_season=self.season,
            end_date="2026-01-02T10:00:00Z",
        )

    def _season_state(self):
        response = self.call_api(
            "get",
            "api_media_season_state",
            args=(MediaTypes.TV.value, Sources.TMDB.value, MEDIA_ID, 1),
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        return response.json()

    def test_anime_only_season_reads_as_tracked_without_a_library(self):
        """A client that names no library still finds the only tracker."""
        state = self._season_state()
        self.assertTrue(state["tracked"])
        self.assertEqual(len(state["consumptions"]), 1)

    def test_tv_tracker_wins_over_anime_without_a_library(self):
        """With both libraries tracked, no library still means TV."""
        tv_item = Item.objects.create(
            media_id=MEDIA_ID,
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Frieren S1",
            library_media_type=MediaTypes.SEASON.value,
            image="https://example.com/x.jpg",
        )
        Season.objects.create(
            item=tv_item,
            user=self.user1,
            related_tv=self.season.related_tv,
            status=Status.PLANNING.value,
        )
        entry = self._season_state()["consumptions"]
        self.assertEqual(len(entry), 1)
        self.assertNotEqual(entry[0]["consumption_id"], self.season.id)

    def test_episode_history_entry_delete_in_anime_bucket(self):
        """DELETE a specific episode history entry with the anime bucket."""
        response = self.call_api(
            "delete",
            "api_media_episode_consumption_entry_detail",
            args=(MediaTypes.TV.value, Sources.TMDB.value, MEDIA_ID, 1, 2, self.episode.id),
            params={"library_media_type": ANIME},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Episode.objects.filter(id=self.episode.id).exists())

    def test_season_score_patch_in_anime_bucket(self):
        """PATCH a season score with the anime bucket."""
        response = self.call_api(
            "patch",
            "api_media_season_detail",
            args=(MediaTypes.TV.value, Sources.TMDB.value, MEDIA_ID, 1),
            params={"library_media_type": ANIME},
            payload={"score": 6},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.season.refresh_from_db()
        self.assertEqual(self.season.score, 6)

    def test_season_post_in_anime_bucket_creates_season(self):
        """POST a season that is not tracked yet, in the anime bucket."""
        self.season.delete()
        response = self.call_api(
            "post",
            "api_media_type_list",
            args=(MediaTypes.SEASON.value,),
            payload=self.season_payload,
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 201, response.content[:300])
        self.assertEqual(Season.objects.get(user=self.user1, item__media_id=MEDIA_ID).item.id, self.season_item.id)

    def test_season_post_when_already_tracked_returns_conflict(self):
        """POST a season that is already tracked is a 409, not a 500."""
        response = self.call_api(
            "post",
            "api_media_type_list",
            args=(MediaTypes.SEASON.value,),
            payload=self.season_payload,
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 409, response.content[:300])
        self.assertEqual(
            response.json(),
            {"detail": "Conflict. Media is already tracked."},
        )

    def test_season_history_entry_delete_in_anime_bucket(self):
        """DELETE a season history entry with the anime bucket."""
        response = self.call_api(
            "delete",
            "api_media_season_consumption_entry_detail",
            args=(MediaTypes.TV.value, Sources.TMDB.value, MEDIA_ID, 1, self.season.id),
            params={"library_media_type": ANIME},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Season.objects.filter(id=self.season.id).exists())

    def test_season_delete_in_anime_bucket(self):
        """DELETE a tracked season with the anime bucket."""
        response = self.call_api(
            "delete",
            "api_media_season_detail",
            args=(MediaTypes.TV.value, Sources.TMDB.value, MEDIA_ID, 1),
            params={"library_media_type": ANIME},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Season.objects.filter(id=self.season.id).exists())

    def test_season_patch_reports_lists_of_the_anime_bucket_item(self):
        """The PATCH response lists the anime item's lists, not the TV item's."""
        favorites = CustomList.objects.create(name="Anime picks", owner=self.user1)
        favorites.items.add(self.season_item)

        response = self.call_api(
            "patch",
            "api_media_season_detail",
            args=(MediaTypes.TV.value, Sources.TMDB.value, MEDIA_ID, 1),
            params={"library_media_type": ANIME},
            payload={"score": 6},
            headers=self.auth_headers,
        )

        self.assertEqual(response.status_code, 200)
        list_ids = [entry["list_id"] for entry in response.json()["lists"]]
        self.assertEqual(list_ids, [favorites.id])


class MovieAnimeFilmTests(FloppyApiTestCase):
    """An anime film tracked through the Movie API stays a Movie (#2284)."""

    def setUp(self):
        """Patch provider metadata; each test sets ``self.metadata``."""
        super().setUp()
        self.metadata = {}
        patcher = patch(
            "api.consumption_create.services.get_media_metadata",
            side_effect=lambda *args, **kwargs: dict(self.metadata),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _movie_metadata(self, **extra):
        metadata = {
            "media_id": MEDIA_ID,
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.MOVIE.value,
            "title": "Your Name.",
            "image": "https://example.com/your-name.jpg",
            "max_progress": 1,
            "genres": ["Animation", "Drama"],
            "related": {},
        }
        metadata.update(extra)
        return metadata

    def _post_movie(self):
        return self.call_api(
            "post",
            "api_media_type_list",
            args=(MediaTypes.MOVIE.value,),
            payload={
                "source": Sources.TMDB.value,
                "media_id": MEDIA_ID,
                "status": "Planning",
            },
            headers=self.auth_headers,
        )

    def _list_media_ids(self, media_type):
        response = self.call_api(
            "get",
            "api_media_type_list",
            args=(media_type,),
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 200)
        return [
            str(entry["item"]["media_id"])
            for entry in response.json()["results"]
            if str(entry["item"]["media_id"]) == MEDIA_ID
        ]

    def test_anime_classified_metadata_does_not_rebucket_a_movie(self):
        """Provider metadata naming the Anime bucket cannot move a Movie."""
        self.metadata = self._movie_metadata(library_media_type=ANIME)

        response = self._post_movie()

        self.assertEqual(response.status_code, 201, response.content[:300])
        item = Item.objects.get(media_id=MEDIA_ID)
        self.assertEqual(item.media_type, MediaTypes.MOVIE.value)
        self.assertEqual(item.library_media_type, MediaTypes.MOVIE.value)
        self.assertEqual(
            Movie.objects.filter(user=self.user1, item=item).count(),
            1,
        )
        self.assertFalse(
            Anime.objects.filter(user=self.user1, item__media_id=MEDIA_ID).exists()
        )
        self.assertEqual(self._list_media_ids(MediaTypes.MOVIE.value), [MEDIA_ID])
        self.assertEqual(self._list_media_ids(MediaTypes.ANIME.value), [])
        self.client.force_login(self.user1)
        web_anime = self.client.get(reverse("medialist", args=[ANIME]))
        self.assertNotContains(web_anime, "Your Name")

    def test_ordinary_movie_metadata_stays_a_movie(self):
        """A plain movie takes the same path and the same bucket."""
        self.metadata = self._movie_metadata(genres=["Drama"])

        response = self._post_movie()

        self.assertEqual(response.status_code, 201, response.content[:300])
        item = Item.objects.get(media_id=MEDIA_ID)
        self.assertEqual(item.library_media_type, MediaTypes.MOVIE.value)
        self.assertEqual(self._list_media_ids(MediaTypes.MOVIE.value), [MEDIA_ID])
        self.assertEqual(self._list_media_ids(MediaTypes.ANIME.value), [])

    def test_repeated_movie_post_reuses_the_one_item(self):
        """Repeating the request appends a consumption, not a second item."""
        self.metadata = self._movie_metadata(library_media_type=ANIME)

        self.assertEqual(self._post_movie().status_code, 201)
        self.assertEqual(self._post_movie().status_code, 201)

        self.assertEqual(Item.objects.filter(media_id=MEDIA_ID).count(), 1)
        self.assertEqual(
            Movie.objects.filter(user=self.user1, item__media_id=MEDIA_ID).count(),
            2,
        )

    def test_batch_plan_resolves_the_movie_item_not_an_anime_bucket(self):
        """Dry-run planning follows the same bucket rule as creation."""
        from api.consumption_create import plan_consumption

        self.metadata = self._movie_metadata(library_media_type=ANIME)
        self.assertEqual(self._post_movie().status_code, 201)

        plan = plan_consumption(
            self.user1,
            {
                "media_type": MediaTypes.MOVIE.value,
                "source": Sources.TMDB.value,
                "media_id": MEDIA_ID,
                "status": "Planning",
            },
        )

        self.assertEqual(plan.outcome, "would_append")
        self.assertEqual(plan.item.library_media_type, MediaTypes.MOVIE.value)
