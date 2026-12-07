"""Requests and plays for anime land on one Anime library entry (#1598)."""

import json
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from app.models import TV, Anime, Item, MediaTypes, Movie, Sources, Status
from app.services import grouped_anime, metadata_resolution
from integrations.webhooks.anime_mappings import get_mal_ids_for_series
from integrations.webhooks.seerr import SeerrWebhookProcessor
from users.models import MetadataSourceDefaultChoices, User

# TMDB files one long season where TVDB (and MAL) split it.
MAPPING = {
    "tmdb_show:95479:s0": {"mal:48561": {"1": "1"}},
    "tmdb_show:95479:s1": {
        "mal:40748": {"1-24": "1-24"},
        "mal:51009": {"25-47": "1-23"},
    },
    "tmdb_movie:555": {"mal:48561": {}},
}
SHOW = {"title": "Jujutsu Kaisen", "image": "https://example.com/jjk.jpg"}
MAL_TITLE = {
    "title": "Jujutsu Kaisen",
    "image": "https://example.com/mal.jpg",
    "max_progress": 24,
}


def _anime_verdict(*_args, **_kwargs):
    return grouped_anime.GroupedAnimeMatch(decision="move", reason="test")


@override_settings(ANIBRIDGE_MAPPING_DATA_OVERRIDE=MAPPING)
@patch("app.services.grouped_anime.classify", _anime_verdict)
@patch("app.providers.mal.anime", return_value=MAL_TITLE)
@patch("app.providers.services.get_media_metadata", return_value=SHOW)
class AnimeRequestRoutingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="anime", password="pw")
        self.user.anime_enabled = True
        self.user.jellyseerr_enabled = True
        self.user.save()

    def _prefer(self, provider):
        self.user.anime_metadata_source_default = provider
        self.user.save(update_fields=["anime_metadata_source_default"])

    def _request(self, media_type="tv", tmdb_id="95479"):
        SeerrWebhookProcessor().process_payload(
            {
                "media_type": media_type,
                "media_tmdbid": tmdb_id,
                "media_status": "PENDING",
            },
            self.user,
        )

    def _track_mal(self, mal_id="40748"):
        item = Item.objects.create(
            media_id=mal_id,
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Jujutsu Kaisen",
            image="https://example.com/mal.jpg",
        )
        return Anime.objects.create(
            user=self.user,
            item=item,
            status=Status.PLANNING.value,
        )

    def test_request_creates_mal_title_when_user_keeps_mal(self, *_mocks):
        self._prefer(MetadataSourceDefaultChoices.MAL)
        self._request()

        anime = Anime.objects.get(user=self.user)
        self.assertEqual(anime.item.media_id, "40748")
        self.assertEqual(anime.status, Status.PLANNING.value)
        self.assertFalse(TV.objects.filter(user=self.user).exists())

    def test_request_creates_tmdb_show_in_anime_library(self, *_mocks):
        self._prefer(MetadataSourceDefaultChoices.TMDB)
        self._request()

        tv = TV.objects.get(user=self.user)
        self.assertEqual(tv.item.source, Sources.TMDB.value)
        self.assertEqual(tv.item.library_media_type, MediaTypes.ANIME.value)

    def test_request_keeps_the_tracked_mal_title(self, *_mocks):
        for provider in (
            MetadataSourceDefaultChoices.MAL,
            MetadataSourceDefaultChoices.TMDB,
        ):
            with self.subTest(provider=provider):
                Anime.objects.all().delete()
                Item.objects.all().delete()
                self._prefer(provider)
                self._track_mal()
                self._request()

                self.assertEqual(Anime.objects.filter(user=self.user).count(), 1)
                self.assertFalse(TV.objects.filter(user=self.user).exists())

    def test_request_leaves_a_show_tracked_in_tv(self, *_mocks):
        item = Item.objects.create(
            media_id="95479",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Jujutsu Kaisen",
            image="https://example.com/jjk.jpg",
        )
        TV.objects.create(user=self.user, item=item, status=Status.PLANNING.value)
        self._request()

        self.assertEqual(TV.objects.get(user=self.user).item, item)
        self.assertFalse(Anime.objects.filter(user=self.user).exists())

    def test_request_still_files_when_classification_is_unavailable(self, *_mocks):
        with patch(
            "app.services.grouped_anime.AnimeRouteResolver.route_for_show",
            side_effect=ValueError("no snapshot"),
        ):
            self._request()

        self.assertEqual(
            TV.objects.get(user=self.user).item.library_media_type,
            MediaTypes.TV.value,
        )

    def test_movie_request_creates_mal_title(self, *_mocks):
        self._request("movie", "555")

        self.assertEqual(Anime.objects.get(user=self.user).item.media_id, "48561")
        self.assertFalse(Movie.objects.filter(user=self.user).exists())

    def test_mal_title_is_home_without_a_stored_link(self, *_mocks):
        anime = self._track_mal()

        home = metadata_resolution.find_existing_anime_home(
            self.user,
            tmdb_id="95479",
        )

        self.assertEqual(home, ("flat", anime.item))

    def test_a_tracked_special_does_not_claim_the_show(self, *_mocks):
        self._track_mal("48561")

        self.assertIsNone(
            metadata_resolution.find_existing_anime_home(self.user, tmdb_id="95479"),
        )
        self.assertNotIn("48561", get_mal_ids_for_series(MAPPING, tmdb_id="95479"))


@override_settings(ANIBRIDGE_MAPPING_DATA_OVERRIDE=MAPPING)
class AnimeTMDBNumberedPlayTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="jelly", password="pw")
        self.user.anime_enabled = True
        self.user.anime_metadata_source_default = MetadataSourceDefaultChoices.MAL
        self.user.token = "t" * 32
        self.user.save()

    def _play(self, season, episode):
        return self.client.post(
            reverse("jellyfin_webhook", kwargs={"token": self.user.token}),
            data=json.dumps(
                {
                    "Event": "Stop",
                    "Item": {
                        "Type": "Episode",
                        "Name": "Episode",
                        "SeriesName": "Jujutsu Kaisen",
                        "ProviderIds": {"Tmdb": "1000030"},
                        "ParentIndexNumber": season,
                        "IndexNumber": episode,
                        "UserData": {"Played": True},
                    },
                },
            ),
            content_type="application/json",
        )

    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch(
        "integrations.webhooks.base.BaseWebhookProcessor._find_tv_media_id",
        return_value=("95479", 1, 30),
    )
    def test_long_tmdb_season_reaches_the_later_mal_title(
        self, _find, mock_tv, mock_mal
    ):
        mock_tv.return_value = {
            "media_id": "95479",
            "title": "Jujutsu Kaisen",
            "tvdb_id": 377543,
            "season/1": {"episodes": [{"episode_number": 30}]},
        }
        mock_mal.return_value = {**MAL_TITLE, "max_progress": 23}

        self.assertEqual(self._play(1, 30).status_code, 200)

        anime = Anime.objects.get(user=self.user)
        self.assertEqual(anime.item.media_id, "51009")
        self.assertEqual(anime.progress, 6)
        self.assertFalse(TV.objects.filter(user=self.user).exists())

    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch(
        "integrations.webhooks.base.BaseWebhookProcessor._find_tv_media_id",
        return_value=("95479", 1, 3),
    )
    def test_an_old_request_row_does_not_take_the_play(
        self, _find, mock_tv, mock_mal
    ):
        item = Item.objects.create(
            media_id="95479",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Jujutsu Kaisen",
            image="https://example.com/jjk.jpg",
        )
        TV.objects.create(
            user=self.user,
            item=item,
            status=Status.PLANNING.value,
            entry_source="jellyseerr",
        )
        mock_tv.return_value = {
            "media_id": "95479",
            "title": "Jujutsu Kaisen",
            "tvdb_id": 377543,
            "season/1": {"episodes": [{"episode_number": 3}]},
        }
        mock_mal.return_value = MAL_TITLE

        self.assertEqual(self._play(1, 3).status_code, 200)

        anime = Anime.objects.get(user=self.user)
        self.assertEqual(anime.item.media_id, "40748")
        self.assertEqual(anime.progress, 3)
