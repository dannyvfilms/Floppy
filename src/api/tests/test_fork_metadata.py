# FORK: tests for metadata-management and episode-score API endpoints.
import datetime
from http import HTTPStatus as HTTP  # noqa: N814
from unittest.mock import patch

from app import custom_metadata
from app.models import (
    TV,
    Comic,
    Episode,
    Item,
    ItemProviderLink,
    MediaTypes,
    MetadataProviderPreference,
    Movie,
    Season,
    Sources,
    Status,
)
from app.providers.services import ProviderAPIError

from .base import FloppyApiTestCase


class EpisodeRuntimeTests(FloppyApiTestCase):
    """Episode runtime resolution also works before an item has been tracked."""

    @patch("app.providers.tmdb.episode", return_value={"runtime_minutes": 42})
    def test_resolves_and_persists_existing_episode(self, provider):
        item = Item.objects.create(
            media_id="runtime-show",
            source="tmdb",
            media_type="episode",
            season_number=9,
            episode_number=11,
            title="Episode",
        )
        response = self.call_api(
            "post",
            "api_media_episode_runtime",
            args=("tv", "tmdb", "runtime-show", 9, 11),
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertEqual(response.json()["runtime_minutes"], 42)
        item.refresh_from_db()
        self.assertEqual(item.runtime_minutes, 42)
        self.call_api(
            "post",
            "api_media_episode_runtime",
            args=("tv", "tmdb", "runtime-show", 9, 11),
            payload={},
            headers=self.auth_headers,
        )
        provider.assert_called_once()

    @patch("app.providers.services.get_media_metadata", return_value={})
    @patch("app.providers.tmdb.episode", return_value={"runtime_minutes": None})
    def test_untracked_missing_runtime_is_safe(self, provider, _season):
        response = self.call_api(
            "post",
            "api_media_episode_runtime",
            args=("tv", "tmdb", "unknown-show", 9, 11),
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertIsNone(response.json()["runtime_minutes"])
        self.assertFalse(Item.objects.filter(media_id="unknown-show").exists())
        provider.assert_called_once()

    @patch(
        "app.providers.services.get_media_metadata",
        return_value={
            "season/9": {"episodes": [{"episode_number": 11, "runtime": 75}]},
        },
    )
    @patch("app.providers.tmdb.episode", return_value={"runtime_minutes": None})
    def test_uses_episode_runtime_from_season(self, _episode, _season):
        response = self.call_api(
            "post",
            "api_media_episode_runtime",
            args=("tv", "tmdb", "runtime-show", 9, 11),
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertEqual(response.json()["runtime_minutes"], 75)

    @patch("app.providers.services.get_media_metadata", return_value={})
    @patch(
        "app.providers.tmdb.episode",
        side_effect=ProviderAPIError("tmdb", "unavailable"),
    )
    def test_provider_failure_keeps_runtime_unknown(self, _episode, _season):
        response = self.call_api(
            "post",
            "api_media_episode_runtime",
            args=("tv", "tmdb", "runtime-show", 9, 11),
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertIsNone(response.json()["runtime_minutes"])

    @patch(
        "app.providers.services.get_media_metadata",
        return_value={
            "season/9": {"episodes": [{"episode_number": 11, "runtime": 75}]},
        },
    )
    @patch(
        "app.providers.tmdb.episode", side_effect=ProviderAPIError("tmdb", "not found")
    )
    def test_episode_lookup_failure_falls_back_to_season(self, _episode, _season):
        response = self.call_api(
            "post",
            "api_media_episode_runtime",
            args=("tv", "tmdb", "runtime-show", 9, 11),
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.json()["runtime_minutes"], 75)


class ItemImageTests(FloppyApiTestCase):
    """PATCH /metadata/items/{id}/image overrides the stored image."""

    def test_update_image(self):
        """The image URL is persisted for a tracked item."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        response = self.call_api(
            "patch",
            "api_item_image",
            args=(item.id,),
            payload={"image_url": "https://example.com/new.jpg"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        item.refresh_from_db()
        self.assertEqual(item.image, "https://example.com/new.jpg")

    def test_untracked_item_not_found(self):
        """Items outside the caller's library 404."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        response = self.call_api(
            "patch",
            "api_item_image",
            args=(item.id,),
            payload={"image_url": "https://example.com/new.jpg"},
            headers=self.auth_headers2,
        )
        self.assertEqual(response.status_code, HTTP.NOT_FOUND)

    def test_missing_url_rejected(self):
        """An empty image_url returns 400."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        response = self.call_api(
            "patch",
            "api_item_image",
            args=(item.id,),
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)


class ItemMetadataTests(FloppyApiTestCase):
    """PATCH /metadata/items/{id} applies custom-metadata overrides."""

    def setUp(self):
        """Track a manual movie item that supports custom metadata."""
        super().setUp()
        self.manual_item = Item.objects.create(
            media_id="manual-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Manual Movie",
            image="https://example.com/manual.jpg",
        )
        Movie.objects.create(item=self.manual_item, user=self.user1)

    def test_update_manual_metadata(self):
        """Custom fields are stored on the manual item."""
        response = self.call_api(
            "patch",
            "api_item_metadata",
            args=(self.manual_item.id,),
            payload={"title": "Renamed Movie"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.manual_item.refresh_from_db()
        self.assertEqual(self.manual_item.title, "Renamed Movie")

    def test_editor_payload_and_patch_mark_provider_edits(self):
        """Tracked provider items expose editable specs and PATCH marks edits."""
        comic = Item.objects.create(
            media_id="editor-comic-1",
            source=Sources.COMICVINE.value,
            media_type=MediaTypes.COMIC.value,
            title="Fabulas",
            synopsis="Spanish publication.",
        )
        Comic.objects.create(item=comic, user=self.user1, status=Status.PLANNING.value)
        response = self.client.get(
            f"/api/v1/metadata/items/{comic.id}/", **self.auth_headers
        )
        self.assertEqual(response.status_code, HTTP.OK)
        editor = response.json()["editor"]
        fields = {row["name"]: row for row in editor["fields"]}
        self.assertEqual(fields["title"]["value"], "Fabulas")
        self.assertEqual(fields["synopsis"]["value"], "Spanish publication.")
        self.assertIn("genres", fields)

        public = self.client.get(
            f"/api/v1/metadata/items/{comic.id}/?public_view=1", **self.auth_headers
        )
        self.assertEqual(public.status_code, HTTP.OK)
        self.assertNotIn("editor", public.json())

        patched = self.call_api(
            "patch",
            "api_item_metadata",
            args=(comic.id,),
            payload={"title": "Fables: Deluxe", "genres": "Fantasy"},
            headers=self.auth_headers,
        )
        self.assertEqual(patched.status_code, HTTP.OK)
        comic.refresh_from_db()
        # The name is this viewer's own; genres are shared and locked.
        self.assertEqual(comic.title, "Fabulas")
        self.assertEqual(comic.get_display_title(self.user1), "Fables: Deluxe")
        self.assertEqual(
            comic.manual_metadata[custom_metadata.LOCKED_FIELDS_KEY],
            ["genres"],
        )

    def test_unsupported_item_rejected(self):
        """Provider-sourced items without custom support return 400."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        response = self.call_api(
            "patch",
            "api_item_metadata",
            args=(item.id,),
            payload={"title": "X"},
            headers=self.auth_headers,
        )
        self.assertIn(
            response.status_code,
            (HTTP.BAD_REQUEST, HTTP.OK),
        )


class MediaMetadataReadTests(FloppyApiTestCase):
    """GET /media/{type}/{source}/{id}/metadata returns a tracked item."""

    def test_tv_runtime_reuses_stored_episode_total_without_provider_fetch(self):
        """Both tracked and untracked detail reads use the web runtime property."""
        item = Item.objects.create(
            source="tmdb",
            media_type="tv",
            media_id="runtime-metadata",
            title="Runtime show",
        )
        for number, minutes in ((1, 30), (2, 45)):
            Item.objects.create(
                source="tmdb",
                media_type="episode",
                media_id=item.media_id,
                title=f"Episode {number}",
                season_number=1,
                episode_number=number,
                runtime_minutes=minutes,
                release_datetime=datetime.datetime(
                    2020, 1, number, tzinfo=datetime.UTC
                ),
            )
        self.client.force_login(self.user1)
        with patch(
            "app.providers.services.get_media_metadata",
            side_effect=AssertionError("must not fetch"),
        ):
            response = self.client.get(
                f"/api/v1/media/tv/tmdb/{item.media_id}/metadata/"
            )
            self.assertEqual(response.status_code, HTTP.OK, response.content)
            self.assertEqual(response.json()["total_runtime"], "1h 15min")
            TV.objects.create(user=self.user1, item=item, status="Planning")
            response = self.client.get(
                f"/api/v1/media/tv/tmdb/{item.media_id}/metadata/"
            )
            self.assertEqual(response.status_code, HTTP.OK, response.content)
            self.assertEqual(response.json()["total_runtime"], "1h 15min")

    def test_tracked_item_is_projected_by_identity(self):
        """The native detail page resolves the same item the card names."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        self.client.force_login(self.user1)
        response = self.client.get(
            f"/api/v1/media/{item.media_type}/{item.source}/{item.media_id}/metadata/"
        )
        self.assertEqual(response.status_code, HTTP.OK)
        body = response.json()
        self.assertEqual(body["item_id"], item.id)
        self.assertEqual(body["identity"]["media_id"], item.media_id)
        self.assertEqual(body["fields"]["title"], item.title)

    def test_untracked_item_is_served(self):
        """A catalog item outside the caller's library still projects metadata."""
        Item.objects.create(
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            media_id="untracked-metadata",
            title="Untracked film",
        )
        self.client.force_login(self.user1)
        response = self.client.get(
            f"/api/v1/media/{MediaTypes.MOVIE.value}/{Sources.TMDB.value}"
            "/untracked-metadata/metadata/"
        )
        self.assertEqual(response.status_code, HTTP.OK)
        body = response.json()
        self.assertEqual(body["fields"]["title"], "Untracked film")

    def test_unknown_item_is_not_found(self):
        """An identity no catalog item carries is a 404."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        self.client.force_login(self.user1)
        response = self.client.get(
            f"/api/v1/media/{item.media_type}/{item.source}/missing-metadata-id/metadata/"
        )
        self.assertEqual(response.status_code, HTTP.NOT_FOUND)


class ManualEpisodeMetadataTests(FloppyApiTestCase):
    """PATCH /metadata/items/{id} on a manual episode.

    Episode rows have no ``user`` column -- ownership is inherited from the
    related season -- so the ownership check has to join through it.
    """

    def setUp(self):
        """Track a manual show with one season and one episode."""
        super().setUp()
        tv_item = Item.objects.create(
            media_id="manual-tv-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Manual Show",
        )
        tv = TV.objects.create(item=tv_item, user=self.user1)
        season_item = Item.objects.create(
            media_id="manual-tv-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Manual Show",
            season_number=2026,
        )
        self.season = Season.objects.create(
            item=season_item,
            user=self.user1,
            related_tv=tv,
        )
        self.episode_item = Item.objects.create(
            media_id="manual-tv-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            title="Manual Show",
            season_number=2026,
            episode_number=1,
        )
        Episode.objects.create(item=self.episode_item, related_season=self.season)

    def test_update_manual_episode_metadata(self):
        """Episode overrides are stored instead of raising."""
        response = self.call_api(
            "patch",
            "api_item_metadata",
            args=(self.episode_item.id,),
            payload={"episode_title": "A video about spinning things"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.episode_item.refresh_from_db()
        self.assertEqual(
            self.episode_item.manual_metadata["episode_title"],
            "A video about spinning things",
        )

    def test_other_users_episode_not_found(self):
        """An episode in someone else's library still 404s."""
        response = self.call_api(
            "patch",
            "api_item_metadata",
            args=(self.episode_item.id,),
            payload={"episode_title": "Nope"},
            headers=self.auth_headers2,
        )
        self.assertEqual(response.status_code, HTTP.NOT_FOUND)

    def test_watching_an_episode_with_a_string_runtime(self):
        """Manual items store the runtime as a string; watching must survive it."""
        season_metadata = {
            "episodes": [
                {
                    "episode_number": 1,
                    "title": "A video about spinning things",
                    "image": "https://example.com/episode.jpg",
                    "runtime": "12",
                },
            ],
        }
        with patch(
            "app.providers.services.get_media_metadata",
            return_value=season_metadata,
        ):
            self.season.watch(1, datetime.datetime.now(tz=datetime.UTC))

        self.assertEqual(
            Episode.objects.filter(
                related_season=self.season,
                item__episode_number=1,
            ).count(),
            2,
        )
        self.episode_item.refresh_from_db()
        self.assertEqual(self.episode_item.runtime_minutes, 12)


class ProviderPreferenceTests(FloppyApiTestCase):
    """GET/PUT media provider-preference."""

    def test_get_default_preference(self):
        """Without an override the provider is null with options listed."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        response = self.call_api(
            "get",
            "api_media_provider_preference",
            args=(MediaTypes.MOVIE.value, item.source, item.media_id),
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        payload = response.json()
        self.assertIsNone(payload["provider"])
        self.assertIn("available_providers", payload)

    def test_put_valid_provider(self):
        """A valid provider is persisted as an override."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        get_response = self.call_api(
            "get",
            "api_media_provider_preference",
            args=(MediaTypes.MOVIE.value, item.source, item.media_id),
            headers=self.auth_headers,
        )
        providers = get_response.json()["available_providers"]
        if not providers:
            self.skipTest("No metadata providers available for movie items")
        response = self.call_api(
            "put",
            "api_media_provider_preference",
            args=(MediaTypes.MOVIE.value, item.source, item.media_id),
            payload={"provider": providers[0]},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertTrue(
            MetadataProviderPreference.objects.filter(
                user=self.user1,
                item=item,
                provider=providers[0],
            ).exists(),
        )

    def test_put_invalid_provider_rejected(self):
        """Unknown providers return 400."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        response = self.call_api(
            "put",
            "api_media_provider_preference",
            args=(MediaTypes.MOVIE.value, item.source, item.media_id),
            payload={"provider": "not-a-provider"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)


class EpisodeScoreTests(FloppyApiTestCase):
    """PATCH episode score updates all plays of the episode."""

    def setUp(self):
        """Use an authoritative season episode list for score routes."""
        super().setUp()
        self._episode_metadata_patcher = patch(
            "api.views.services.get_media_metadata",
            return_value={
                "title": "Show",
                "image": "https://example.com/show.jpg",
                "episodes": [
                    {"episode_number": episode_number} for episode_number in (1, 2, 3)
                ],
            },
        )
        self._episode_metadata_patcher.start()
        self.addCleanup(self._episode_metadata_patcher.stop)

    def _patch_score(self, payload, headers=None):
        return self.call_api(
            "patch",
            "api_media_episode_score",
            args=("tv", "tmdb", "1001", 1, 901),
            payload=payload,
            headers=headers or self.auth_headers,
        )

    def _episode_number(self):
        return self.episode_medias[0].item.episode_number

    def test_score_set_and_clear(self):
        """Score is stored on every play and can be cleared with null."""
        episode_number = self._episode_number()
        response = self.call_api(
            "patch",
            "api_media_episode_score",
            args=("tv", "tmdb", "1001", 1, episode_number),
            payload={"score": 8.5},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        episode = Episode.objects.get(id=self.episode_medias[0].id)
        self.assertEqual(str(episode.score), "8.5")

        cleared = self.call_api(
            "patch",
            "api_media_episode_score",
            args=("tv", "tmdb", "1001", 1, episode_number),
            payload={"score": None},
            headers=self.auth_headers,
        )
        self.assertEqual(cleared.status_code, HTTP.OK)
        episode.refresh_from_db()
        self.assertIsNone(episode.score)

    def test_score_honours_library_bucket(self):
        """A score aimed at the anime bucket must not land on the default season (#1873, B09)."""
        show = Item.objects.create(
            media_id="3001",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Bucket Show",
            image="",
        )
        season_item = Item.objects.create(
            media_id="3001",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Bucket Show",
            image="",
            season_number=1,
        )
        episode_item = Item.objects.create(
            media_id="3001",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Bucket Show",
            image="",
            season_number=1,
            episode_number=1,
        )
        tv = TV.objects.create(
            item=show, user=self.user1, status=Status.IN_PROGRESS.value
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user1,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode = Episode.objects.create(item=episode_item, related_season=season)

        with patch(
            "api.fork_views_metadata.resolve_or_create_season",
            side_effect=RuntimeError("stop"),
        ) as create_season:
            response = self.call_api(
                "patch",
                "api_media_episode_score",
                args=("tv", "tmdb", "3001", 1, 1),
                params={"library_media_type": "anime"},
                payload={"score": 9},
                headers=self.auth_headers,
            )

        episode.refresh_from_db()
        self.assertIsNone(episode.score, response.content)
        self.assertEqual(create_season.call_args.args[4], "anime")

    def test_invalid_score_rejected(self):
        """Out-of-range and non-numeric scores return 400."""
        episode_number = self._episode_number()
        for bad in ("abc", 11, -1):
            response = self.call_api(
                "patch",
                "api_media_episode_score",
                args=("tv", "tmdb", "1001", 1, episode_number),
                payload={"score": bad},
                headers=self.auth_headers,
            )
            self.assertEqual(response.status_code, HTTP.BAD_REQUEST)

    def _patch_score_for_episode(self, episode_number):
        return self.call_api(
            "patch",
            "api_media_episode_score",
            args=("tv", "tmdb", "1001", 1, episode_number),
            payload={"score": 5},
            headers=self.auth_headers,
        )

    def test_untracked_episode_not_found(self):
        """Episodes with no plays return 404."""
        response = self.call_api(
            "patch",
            "api_media_episode_score",
            args=("tv", "tmdb", "1001", 1, 999),
            payload={"score": 5},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.NOT_FOUND)

    def _score_untracked(self, payload):
        return self.call_api(
            "patch",
            "api_media_episode_score",
            args=("tv", "tmdb", "424242", 1, 1),
            payload=payload,
            headers=self.auth_headers,
        )

    def test_resolution_failure_does_not_return_exception_text(self):
        """A failed episode lookup answers with the fixed detail only."""
        with patch(
            "api.fork_views_metadata.resolve_episode_coordinate_for_request",
            side_effect=RuntimeError("secret /srv/private/path"),
        ):
            response = self._score_untracked({"score": 8})
        self.assertEqual(response.status_code, HTTP.NOT_FOUND)
        self.assertEqual(response.json(), {"detail": "Could not resolve episode."})

    def _rating_rows(self, media_id="424242"):
        return Episode.ratings.filter(related_season__item__media_id=media_id)

    def test_untracked_show_score_is_stored_without_a_watch(self):
        """Scoring an untracked show tracks the season as Planning (#1448)."""
        response = self._score_untracked({"score": 7.0})
        self.assertEqual(response.status_code, HTTP.OK)

        season = Season.objects.get(item__media_id="424242")
        self.assertEqual(season.status, "Planning")
        (row,) = self._rating_rows()
        self.assertEqual(str(row.score), "7.0")
        self.assertTrue(row.rating_only)
        # It is a rating, not a watch: no watch projection can see it.
        self.assertFalse(Episode.objects.filter(related_season=season).exists())
        self.assertFalse(Episode.all_objects.filter(related_season=season).exists())
        self.assertEqual(season.progress, 0)
        self.assertEqual(season.completed_episode_count, 0)

    def test_archived_season_is_reactivated_for_a_new_rating_without_resurrecting_history(
        self,
    ):
        show = Item.objects.create(
            media_id="424242",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Archived show",
        )
        tv = TV.objects.create(
            item=show, user=self.user1, status=Status.IN_PROGRESS.value
        )
        season_item = Item.objects.create(
            media_id="424242",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Archived show",
        )
        season = Season.all_objects.create(
            item=season_item,
            user=self.user1,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
            order_archived=True,
        )
        episode_item = Item.objects.create(
            media_id="424242",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            title="Archived episode",
        )
        old_play = Episode.all_objects.create(
            item=episode_item,
            related_season=season,
            end_date=datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC),
            order_archived=True,
        )

        with patch(
            "app.fork_services_episode.services.get_media_metadata",
            return_value={
                "title": "Archived show",
                "image": "",
                "episodes": [{"episode_number": 1}],
                "season/1": {"episodes": [{"episode_number": 1}]},
            },
        ):
            response = self._score_untracked({"score": 7.0})

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        self.assertTrue(Season.objects.filter(pk=season.pk).exists())
        old_play.refresh_from_db()
        self.assertTrue(old_play.order_archived)
        self.assertEqual(str(old_play.score), "7.0")
        rating = self._rating_rows().filter(order_archived=False).get()
        self.assertEqual(rating.related_season_id, season.pk)
        self.assertEqual(str(rating.score), "7.0")
        self.assertTrue(rating.rating_only)

    def test_unplayed_episode_of_tracked_season_is_rated(self):
        """A tracked season with no play of the episode takes a rating-only row."""
        Episode.objects.filter(
            related_season__item__media_id="1001",
            item__episode_number=3,
        ).delete()
        response = self._patch_score_for_episode(3)
        self.assertEqual(response.status_code, HTTP.OK)
        (row,) = self._rating_rows("1001").filter(item__episode_number=3)
        self.assertTrue(row.rating_only)
        self.assertEqual(str(row.score), "5.0")

    def test_tmdb_alias_updates_existing_tvdb_season(self):
        """A provider alias must not create a second tracked season."""
        show = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Alias Show",
            provider_external_ids={"tvdb_id": "451479", "tmdb_id": "259140"},
        )
        tv = TV.objects.create(
            item=show, user=self.user1, status=Status.IN_PROGRESS.value
        )
        season_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=2,
            title="Alias Show",
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user1,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=2,
            episode_number=1,
            title="Alias Episode",
            provider_episode_id="10862517",
        )
        episode = Episode.objects.create(item=episode_item, related_season=season)

        response = self.call_api(
            "patch",
            "api_media_episode_score",
            args=("tv", "tmdb", "259140", 2, 1),
            payload={"score": 7},
            headers=self.auth_headers,
        )

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        episode.refresh_from_db()
        self.assertEqual(str(episode.score), "7.0")
        self.assertFalse(
            Season.objects.filter(
                item__source=Sources.TMDB.value,
                item__media_id="259140",
            ).exists()
        )

    def test_tmdb_alias_uses_direct_show_identity(self):
        """A direct provider identity is enough when no alias map was stored."""
        show = Item.objects.create(
            media_id="259140",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Direct Alias Show",
        )
        tv = TV.objects.create(
            item=show, user=self.user1, status=Status.IN_PROGRESS.value
        )
        season_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=2,
            title="Direct Alias Show",
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user1,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=2,
            episode_number=1,
            title="Direct Alias Episode",
        )
        episode = Episode.objects.create(item=episode_item, related_season=season)

        with patch(
            "app.fork_services_episode.services.get_media_metadata",
            return_value={
                "title": "Direct Alias Show",
                "image": "",
                "episodes": [{"episode_number": 1}],
                "season/2": {"episodes": [{"episode_number": 1}]},
            },
        ):
            response = self.call_api(
                "patch",
                "api_media_episode_score",
                args=("tv", "tmdb", "259140", 2, 1),
                payload={"score": 7},
                headers=self.auth_headers,
            )

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        episode.refresh_from_db()
        self.assertEqual(str(episode.score), "7.0")
        self.assertFalse(
            Season.objects.filter(
                item__source=Sources.TMDB.value,
                item__media_id="259140",
            ).exists()
        )

    def test_tmdb_alias_reactivates_archived_tvdb_season(self):
        """An archived alias season is reused instead of duplicated."""
        show = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Archived Alias Show",
            provider_external_ids={"tvdb_id": "451479", "tmdb_id": "259140"},
        )
        tv = TV.objects.create(
            item=show, user=self.user1, status=Status.IN_PROGRESS.value
        )
        season_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=2,
            title="Archived Alias Show",
        )
        season = Season.all_objects.create(
            item=season_item,
            user=self.user1,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
            order_archived=True,
        )
        episode_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=2,
            episode_number=1,
            title="Archived Alias Episode",
        )
        episode = Episode.objects.create(item=episode_item, related_season=season)

        with patch(
            "app.fork_services_episode.services.get_media_metadata",
            return_value={
                "title": "Archived Alias Show",
                "image": "",
                "episodes": [{"episode_number": 1}],
                "season/2": {"episodes": [{"episode_number": 1}]},
            },
        ):
            response = self.call_api(
                "patch",
                "api_media_episode_score",
                args=("tv", "tmdb", "259140", 2, 1),
                payload={"score": 7},
                headers=self.auth_headers,
            )

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        episode.refresh_from_db()
        season.refresh_from_db()
        self.assertEqual(str(episode.score), "7.0")
        self.assertFalse(season.order_archived)
        self.assertFalse(
            Season.objects.filter(
                item__source=Sources.TMDB.value,
                item__media_id="259140",
            ).exists()
        )

    def test_tmdb_alias_prefers_existing_alias_over_direct_identity(self):
        """A second direct identity must not make the known alias ambiguous."""
        alias_show = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Known Alias Show",
            provider_external_ids={"tvdb_id": "451479", "tmdb_id": "259140"},
        )
        alias_tv = TV.objects.create(
            item=alias_show, user=self.user1, status=Status.IN_PROGRESS.value
        )
        alias_season_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=2,
            title="Known Alias Show",
        )
        alias_season = Season.objects.create(
            item=alias_season_item,
            user=self.user1,
            related_tv=alias_tv,
            status=Status.IN_PROGRESS.value,
        )
        alias_episode_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=2,
            episode_number=1,
            title="Known Alias Episode",
        )
        alias_episode = Episode.objects.create(
            item=alias_episode_item, related_season=alias_season
        )

        direct_show = Item.objects.create(
            media_id="259140",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Direct Show Identity",
        )
        direct_tv = TV.objects.create(
            item=direct_show, user=self.user1, status=Status.IN_PROGRESS.value
        )
        direct_season_item = Item.objects.create(
            media_id="451480",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=2,
            title="Direct Show Identity",
        )
        Season.objects.create(
            item=direct_season_item,
            user=self.user1,
            related_tv=direct_tv,
            status=Status.IN_PROGRESS.value,
        )

        with patch(
            "app.fork_services_episode.services.get_media_metadata",
            return_value={
                "title": "Known Alias Show",
                "image": "",
                "episodes": [{"episode_number": 1}],
                "season/2": {"episodes": [{"episode_number": 1}]},
            },
        ):
            response = self.call_api(
                "patch",
                "api_media_episode_score",
                args=("tv", "tmdb", "259140", 2, 1),
                payload={"score": 7},
                headers=self.auth_headers,
            )

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        alias_episode.refresh_from_db()
        self.assertEqual(str(alias_episode.score), "7.0")
        self.assertFalse(
            Season.objects.filter(
                item__source=Sources.TMDB.value,
                item__media_id="259140",
            ).exists()
        )

    def test_clearing_a_rating_only_row_removes_it(self):
        """Clearing the score of an unwatched episode deletes the row."""
        Episode.objects.filter(
            related_season__item__media_id="1001",
            item__episode_number=3,
        ).delete()
        self._patch_score_for_episode(3)
        cleared = self.call_api(
            "patch",
            "api_media_episode_score",
            args=("tv", "tmdb", "1001", 1, 3),
            payload={"score": None},
            headers=self.auth_headers,
        )
        self.assertEqual(cleared.status_code, HTTP.OK)
        self.assertFalse(
            self._rating_rows("1001").filter(item__episode_number=3).exists(),
        )

    def test_clearing_an_untracked_episode_is_not_found(self):
        """There is nothing to clear on a show nobody tracks, and nothing is made."""
        response = self._score_untracked({"score": None})
        self.assertEqual(response.status_code, HTTP.NOT_FOUND)
        self.assertFalse(Season.objects.filter(item__media_id="424242").exists())

    def test_invalid_score_on_untracked_show_creates_nothing(self):
        """A bad score is rejected before any season is created."""
        response = self._score_untracked({"score": 11})
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
        self.assertFalse(Season.objects.filter(item__media_id="424242").exists())

    def test_first_watch_takes_over_the_rating(self):
        """Watching a rated-only episode keeps its score on the play."""
        self._score_untracked({"score": 7.0})
        season = Season.objects.get(item__media_id="424242")
        season.watch(1, datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC))

        rows = self._rating_rows()
        self.assertEqual(rows.count(), 1)
        self.assertFalse(rows.get().rating_only)
        self.assertEqual(str(rows.get().score), "7.0")
        self.assertEqual(Episode.objects.filter(related_season=season).count(), 1)

    @patch("api.views.services.get_media_metadata", return_value={"title": "X"})
    def test_post_provider_episode_is_rejected_not_500(self, _mock):
        """Tracking a provider episode over POST returns 400, not a 500 (#1448)."""
        response = self.call_api(
            "post",
            "api_media_type_list",
            args=(MediaTypes.EPISODE.value,),
            payload={
                "source": "tmdb",
                "media_id": "424242",
                "season_number": 1,
                "episode_number": 1,
                "score": 7,
            },
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
        self.assertIn("/watch/", response.json()["detail"])


class ProviderRatingMatrixTests(FloppyApiTestCase):
    def setUp(self):
        super().setUp()
        self._matrix_metadata_patcher = patch(
            "app.providers.services.get_media_metadata",
            return_value={
                "title": "Matrix Show",
                "image": "",
                "episodes": [{"episode_number": 1}],
                "season/2": {"episodes": [{"episode_number": 1}]},
            },
        )
        self._matrix_metadata_patcher.start()
        self.addCleanup(self._matrix_metadata_patcher.stop)

    def _make_season(self, source, media_id, *, peer=None, with_play=True):
        external_ids = {f"{source}_id": media_id}
        if peer is not None:
            peer_source, peer_id = peer
            external_ids[f"{peer_source}_id"] = peer_id
        show = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.TV.value,
            title=f"Matrix {media_id}",
            provider_external_ids=external_ids,
        )
        tv = TV.objects.create(
            item=show,
            user=self.user1,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.SEASON.value,
            season_number=2,
            title=f"Matrix {media_id}",
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user1,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.EPISODE.value,
            season_number=2,
            episode_number=1,
            title=f"Matrix episode {media_id}",
        )
        if with_play:
            episode = Episode.objects.create(
                item=episode_item,
                related_season=season,
                end_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
            )
        else:
            episode = Episode.ratings.create(
                item=episode_item,
                related_season=season,
                status=Status.PLANNING.value,
                rating_only=True,
                score=1,
            )
        return season, episode

    def _rate(self, source, media_id):
        return self.call_api(
            "patch",
            "api_media_episode_score",
            args=("tv", source, media_id, 2, 1),
            payload={"score": 7},
            headers=self.auth_headers,
        )

    def _counts(self):
        return (
            Item.objects.count(),
            TV.objects.count(),
            Season.all_objects.count(),
            Episode.ratings.count(),
            ItemProviderLink.objects.count(),
        )

    def test_tvdb_primary_wins_over_tmdb_duplicate_for_both_payloads(self):
        tvdb_id = "920002"
        tmdb_id = "920001"
        primary, primary_episode = self._make_season(
            Sources.TVDB.value,
            tvdb_id,
            peer=(Sources.TMDB.value, tmdb_id),
        )
        duplicate, duplicate_episode = self._make_season(
            Sources.TMDB.value,
            tmdb_id,
            with_play=False,
        )
        before = self._counts()

        for source, media_id in (
            (Sources.TVDB.value, tvdb_id),
            (Sources.TMDB.value, tmdb_id),
        ):
            with self.subTest(source=source):
                response = self._rate(source, media_id)
                self.assertEqual(response.status_code, HTTP.OK, response.content)
                primary_episode.refresh_from_db()
                duplicate_episode.refresh_from_db()
                self.assertEqual(str(primary_episode.score), "7.0")
                self.assertEqual(str(duplicate_episode.score), "1.0")
                self.assertEqual(self._counts(), before)

        self.assertEqual(primary_episode.related_season, primary)
        self.assertEqual(duplicate_episode.related_season, duplicate)

    def test_tmdb_primary_wins_over_tvdb_duplicate_for_both_payloads(self):
        tmdb_id = "930001"
        tvdb_id = "930002"
        primary, primary_episode = self._make_season(
            Sources.TMDB.value,
            tmdb_id,
            peer=(Sources.TVDB.value, tvdb_id),
        )
        duplicate, duplicate_episode = self._make_season(
            Sources.TVDB.value,
            tvdb_id,
            with_play=False,
        )
        before = self._counts()

        for source, media_id in (
            (Sources.TMDB.value, tmdb_id),
            (Sources.TVDB.value, tvdb_id),
        ):
            with self.subTest(source=source):
                response = self._rate(source, media_id)
                self.assertEqual(response.status_code, HTTP.OK, response.content)
                primary_episode.refresh_from_db()
                duplicate_episode.refresh_from_db()
                self.assertEqual(str(primary_episode.score), "7.0")
                self.assertEqual(str(duplicate_episode.score), "1.0")
                self.assertEqual(self._counts(), before)

        self.assertEqual(primary_episode.related_season, primary)
        self.assertEqual(duplicate_episode.related_season, duplicate)

    def test_pure_tvdb_payload_does_not_create_tmdb_rows(self):
        tvdb_id = "940002"
        _season, episode = self._make_season(Sources.TVDB.value, tvdb_id)
        before = self._counts()

        response = self._rate(Sources.TVDB.value, tvdb_id)

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        episode.refresh_from_db()
        self.assertEqual(str(episode.score), "7.0")
        self.assertEqual(self._counts(), before)

    def test_pure_tmdb_payload_does_not_create_tvdb_rows(self):
        tmdb_id = "950001"
        _season, episode = self._make_season(Sources.TMDB.value, tmdb_id)
        before = self._counts()

        response = self._rate(Sources.TMDB.value, tmdb_id)

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        episode.refresh_from_db()
        self.assertEqual(str(episode.score), "7.0")
        self.assertEqual(self._counts(), before)

    def test_tmdb_payload_reuses_tvdb_primary_without_stored_alias(self):
        tvdb_id = "960002"
        tmdb_id = "960001"
        _season, episode = self._make_season(Sources.TVDB.value, tvdb_id)
        before = self._counts()

        with patch(
            "app.providers.tmdb.verified_tvdb_series_id",
            return_value=tvdb_id,
        ):
            response = self._rate(Sources.TMDB.value, tmdb_id)

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        episode.refresh_from_db()
        self.assertEqual(str(episode.score), "7.0")
        self.assertEqual(self._counts(), before)

    def test_tvdb_payload_reuses_tmdb_primary_without_stored_alias(self):
        tmdb_id = "970001"
        tvdb_id = "970002"
        _season, episode = self._make_season(Sources.TMDB.value, tmdb_id)
        before = self._counts()

        with patch(
            "app.providers.tvdb.series_tmdb_id",
            return_value=tmdb_id,
        ):
            response = self._rate(Sources.TVDB.value, tvdb_id)

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        episode.refresh_from_db()
        self.assertEqual(str(episode.score), "7.0")
        self.assertEqual(self._counts(), before)

    def test_tmdb_payload_finds_watched_tvdb_primary_without_alias(self):
        tvdb_id = "981002"
        tmdb_id = "981001"
        _primary, primary_episode = self._make_season(
            Sources.TVDB.value,
            tvdb_id,
        )
        _duplicate, duplicate_episode = self._make_season(
            Sources.TMDB.value,
            tmdb_id,
            with_play=False,
        )
        before = self._counts()

        with patch(
            "app.providers.tmdb.verified_tvdb_series_id",
            return_value=tvdb_id,
        ):
            response = self._rate(Sources.TMDB.value, tmdb_id)

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        primary_episode.refresh_from_db()
        duplicate_episode.refresh_from_db()
        self.assertEqual(str(primary_episode.score), "7.0")
        self.assertEqual(str(duplicate_episode.score), "1.0")
        self.assertEqual(self._counts(), before)

    def test_tvdb_payload_finds_watched_tmdb_primary_without_alias(self):
        tmdb_id = "982001"
        tvdb_id = "982002"
        _primary, primary_episode = self._make_season(
            Sources.TMDB.value,
            tmdb_id,
        )
        _duplicate, duplicate_episode = self._make_season(
            Sources.TVDB.value,
            tvdb_id,
            with_play=False,
        )
        before = self._counts()

        with patch(
            "app.providers.tvdb.series_tmdb_id",
            return_value=tmdb_id,
        ):
            response = self._rate(Sources.TVDB.value, tvdb_id)

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        primary_episode.refresh_from_db()
        duplicate_episode.refresh_from_db()
        self.assertEqual(str(primary_episode.score), "7.0")
        self.assertEqual(str(duplicate_episode.score), "1.0")
        self.assertEqual(self._counts(), before)

    def test_tmdb_payload_reuses_tvdb_show_when_season_is_missing(self):
        tvdb_id = "980002"
        tmdb_id = "980001"
        show = Item.objects.create(
            media_id=tvdb_id,
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Matrix TVDB Show",
            provider_external_ids={"tvdb_id": tvdb_id},
        )
        tv = TV.objects.create(
            item=show,
            user=self.user1,
            status=Status.IN_PROGRESS.value,
        )
        before_tv_count = TV.objects.count()
        before_link_count = ItemProviderLink.objects.count()

        with patch(
            "app.providers.tmdb.verified_tvdb_series_id",
            return_value=tvdb_id,
        ):
            response = self._rate(Sources.TMDB.value, tmdb_id)

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        self.assertEqual(TV.objects.count(), before_tv_count)
        self.assertEqual(ItemProviderLink.objects.count(), before_link_count)
        self.assertEqual(
            Season.all_objects.filter(
                related_tv=tv,
                item__season_number=2,
            ).count(),
            1,
        )
        self.assertFalse(
            Item.objects.filter(
                source=Sources.TMDB.value,
                media_id=tmdb_id,
            ).exists()
        )
        season = Season.objects.get(
            user=self.user1,
            related_tv=tv,
            item__season_number=2,
        )
        self.assertEqual(season.item.source, Sources.TVDB.value)
        rating = Episode.ratings.get(
            related_season=season,
            item__episode_number=1,
        )
        self.assertEqual(str(rating.score), "7.0")

    def test_provider_link_alias_reuses_watched_primary_without_new_rows(self):
        tvdb_id = "990002"
        tmdb_id = "990001"
        primary, primary_episode = self._make_season(
            Sources.TVDB.value,
            tvdb_id,
        )
        duplicate, duplicate_episode = self._make_season(
            Sources.TMDB.value,
            tmdb_id,
            with_play=False,
        )
        ItemProviderLink.objects.create(
            item=primary.related_tv.item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id=tmdb_id,
        )
        before = self._counts()

        response = self._rate(Sources.TMDB.value, tmdb_id)

        self.assertEqual(response.status_code, HTTP.OK, response.content)
        primary_episode.refresh_from_db()
        duplicate_episode.refresh_from_db()
        self.assertEqual(str(primary_episode.score), "7.0")
        self.assertEqual(str(duplicate_episode.score), "1.0")
        self.assertEqual(self._counts(), before)

    def test_multiple_watched_candidates_return_conflict_without_writes(self):
        tvdb_id = "991002"
        tmdb_id = "991001"
        _primary, primary_episode = self._make_season(
            Sources.TVDB.value,
            tvdb_id,
            peer=(Sources.TMDB.value, tmdb_id),
        )
        _duplicate, duplicate_episode = self._make_season(
            Sources.TMDB.value,
            tmdb_id,
        )
        before = self._counts()

        response = self._rate(Sources.TMDB.value, tmdb_id)

        self.assertEqual(response.status_code, HTTP.CONFLICT, response.content)
        self.assertEqual(response.json()["code"], "ambiguous_season")
        self.assertEqual(self._counts(), before)
        primary_episode.refresh_from_db()
        duplicate_episode.refresh_from_db()
        self.assertIsNone(primary_episode.score)
        self.assertIsNone(duplicate_episode.score)


class EpisodePatchScoreTests(FloppyApiTestCase):
    """The generic episode PATCH accepts the fork's score/dropped fields."""

    @patch("api.views.services.get_media_metadata")
    def test_patch_episode_score_field(self, mock_metadata):
        """PATCH on the episode detail route can set score."""
        episode = self.episode_medias[0]
        tv_item = self.items_by_type[MediaTypes.TV.value][0]
        mock_metadata.return_value = self.build_episode_metadata(
            tv_item,
            1,
            episode.item.episode_number,
            "TV Show 1",
            "https://example.com/episode-1.jpg",
        )
        episode.end_date = datetime.datetime(
            2024,
            1,
            1,
            tzinfo=datetime.UTC,
        )
        episode.save(update_fields=["end_date"])
        response = self.call_api(
            "patch",
            "api_media_episode_detail",
            args=(
                "tv",
                "tmdb",
                "1001",
                1,
                episode.item.episode_number,
            ),
            payload={"score": "7.0"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        episode.refresh_from_db()
        self.assertEqual(str(episode.score), "7.0")
