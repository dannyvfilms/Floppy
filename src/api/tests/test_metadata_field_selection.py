"""Exercise stored field selection through owner, public and integration-token requests."""

from unittest.mock import patch

from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from api.tests.base import FloppyApiTestCase
from app.models import (
    TV,
    EpisodeOrder,
    Item,
    MetadataObservation,
    MetadataProviderPreference,
    Movie,
    MoviePlay,
)
from app.providers import services
from app.services.floppy_identity import identity_for_item
from app.services.metadata_fields import FIELDS
from integrations.models import IntegrationToken


class MetadataSelectionTests(FloppyApiTestCase):
    def setUp(self):
        super().setUp()
        self.item = self.items_by_type["movie"][0]
        identity = identity_for_item(self.item)
        self.canonical = reverse("api_floppy_identity", args=("movie", identity.pk))
        self.normalized = reverse("api_media_metadata", args=("movie", "tmdb", self.item.media_id))
        self.preferences = reverse("api_metadata_preferences")
        self.field = reverse("api_floppy_metadata_field", args=("movie", identity.pk, "title"))
        for provider, title, score in (("tmdb", "First source", 0), ("tvdb", "Second source", 8)):
            MetadataObservation.objects.create(
                item=self.item, provider=provider,
                fields={"title": {"value": title, "language": "es"}},
                ratings={provider: {"score": score, "scale": 10, "vote_count": None}},
            )
        self._metadata_mock.return_value = {
            "title": self.item.title, "image": self.item.image, "related": {}, "details": {}, "max_progress": None,
        }

    def test_personal_selection_displayed_through_both_existing_reads(self):
        response = self.client.patch(self.preferences, {
            "default_order": ["tvdb", "tmdb"], "rating_visibility": {"tvdb": False},
        }, format="json", **self.auth_headers)
        self.assertEqual(response.status_code, 200, response.data)
        for path in (self.canonical, self.normalized, reverse("api_item_metadata", args=[self.item.pk])):
            response = self.client.get(path, **self.auth_headers)
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
            body = response.json()
            self.assertEqual((body.get("fields") or body)["title"], "Second source")
            self.assertEqual(set(body["field_selection"]), set(FIELDS))
            winner = body["field_selection"]["title"]
            self.assertEqual((winner["origin"], winner["provider"], winner["language"]), ("provider", "tvdb", "es"))
            self.assertEqual((winner["source_kind"], winner["source_id"]), ("movie", str(self.item.floppy_identity.pk)))
            self.assertEqual(body["provider_ratings"], {"tmdb": {"score": 0, "scale": 10, "vote_count": None}})
            self.assertEqual(body["metadata_field_url_template"].replace("{field}", "title"), self.field)
        for headers, query in ((self.auth_headers2, {}), (self.auth_headers, {"public_view": "1"}), ({}, {})):
            other = self.client.get(self.canonical, query, **headers).json()
            self.assertEqual(other["title"], "First source")
            self.assertEqual(other["metadata_active_fields"], ["title"])
            self.assertEqual(other["field_selection"]["title"]["origin"], "provider")
            self.assertIn("tvdb", other["provider_ratings"])
            self.assertNotIn("metadata_field_url_template", other)

    def test_stored_cross_provider_and_rotten_tomatoes_ratings_reach_the_top_row(self):
        browser = Client()
        browser.force_login(self.user1)
        self._metadata_mock.return_value.update(
            media_id=self.item.media_id, media_type="movie", source="tmdb",
        )
        web = reverse("floppy_identity_detail", args=("movie", self.item.floppy_identity.pk))
        scores = reverse("api_media_scores", args=("movie", "tmdb", self.item.media_id))
        rt = {
            "url": "https://www.rottentomatoes.com/m/film",
            "tomatometer": {"value": 94, "suffix": "%"},
            "popcornmeter": {"value": 90, "suffix": "%"},
        }

        with patch("app.providers.rottentomatoes.cached_scores", return_value=rt):
            for path, field in ((self.canonical, "score_chips"), (scores, "chips")):
                response = self.client.get(path, **self.auth_headers)
                self.assertEqual(response.status_code, 200)
                self.assertTrue({"tvdb", "tomatometer", "popcornmeter"} <= {
                    row["key"] for row in response.json()[field] if "key" in row
                })
            result = browser.get(web)
            self.assertContains(result, 'data-score-provider="tvdb"')
            self.assertContains(result, "Rotten Tomatoes Tomatometer")
            self.client.patch(self.preferences, {
                "rating_visibility": {"tvdb": False, "rottentomatoes": False},
            }, format="json", **self.auth_headers)
            self.assertNotContains(browser.get(web), "Rotten Tomatoes Tomatometer")
            for path, field in ((self.canonical, "score_chips"), (scores, "chips")):
                response = self.client.get(path, **self.auth_headers)
                self.assertFalse({"tvdb", "tomatometer", "popcornmeter"} & {
                    row["key"] for row in response.json()[field] if "key" in row
                })

    def test_opencritic_visibility_applies_to_games(self):
        game = Item.objects.create(
            source="igdb", media_type="game", media_id="23871", title="Game",
            opencritic_score=79, opencritic_url="https://opencritic.com/game/150/game",
        )
        url = reverse("api_media_scores", args=("game", "igdb", game.media_id))

        self.assertIn("opencritic", {chip["key"] for chip in self.client.get(url, **self.auth_headers).json()["chips"]})
        response = self.client.patch(
            self.preferences, {"rating_visibility": {"opencritic": False}},
            format="json", **self.auth_headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("opencritic", {chip["key"] for chip in self.client.get(url, **self.auth_headers).json()["chips"]})

    def test_canonical_detail_reuses_the_viewers_item_preference(self):
        browser = Client()
        browser.force_login(self.user1)
        web = reverse("floppy_identity_detail", args=("movie", self.item.floppy_identity.pk))
        preference_table = MetadataProviderPreference._meta.db_table
        self._metadata_mock.return_value.update(
            media_id=self.item.media_id, media_type="movie", source="tmdb",
        )

        for language in (None, "ja"):
            if language:
                MetadataProviderPreference.objects.create(
                    user=self.user1, item=self.item, provider="tmdb", language=language,
                )
            for client, path, headers in (
                (browser, web, {}),
                (self.client, self.canonical, self.auth_headers),
            ):
                with self.subTest(path=path, language=language):
                    self._metadata_mock.reset_mock()
                    with CaptureQueriesContext(connection) as queries:
                        response = client.get(path, **headers)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(sum(preference_table in query["sql"] for query in queries), 1)
                    if language:
                        provider_languages = {
                            call.kwargs.get("language")
                            for call in self._metadata_mock.call_args_list
                            if call.args[:3] == ("movie", self.item.media_id, "tmdb")
                            and "language" in call.kwargs
                        }
                        self.assertEqual(provider_languages, {language})

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.canonical, {"public_view": "1"}, **self.auth_headers)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(any(preference_table in query["sql"] for query in queries))

    def test_setting_blank_and_clearing_only_affects_the_exact_owner(self):
        self.client.patch(self.preferences, {"field_orders": {"title": ["tvdb"]}}, format="json", **self.auth_headers)
        response = self.client.put(self.field, {"value": ""}, format="json", **self.auth_headers)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["field_selection"]["title"]["origin"], "manual")
        self.assertEqual(self.client.get(self.canonical, **self.auth_headers).json()["title"], "")
        self.assertEqual(self.client.get(self.normalized, **self.auth_headers).json()["fields"]["title"], "")
        denied = self.client.delete(self.field, **self.auth_headers2)
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(self.client.put(self.field, {"value": "neighbor"}, format="json", **self.auth_headers2).status_code, 404)
        self.item.refresh_from_db()
        self.assertEqual(self.item.title, "Movie 1")
        cleared = self.client.delete(self.field, **self.auth_headers)
        self.assertEqual(cleared.data["field_selection"]["title"]["value"], "Second source")

    def test_field_order_patch_reset_and_invalid_requests_are_atomic(self):
        original = {"field_orders": {"poster": ["tmdb"], "title": ["tvdb"]}, "rating_visibility": {"imdb": False}}
        self.client.patch(self.preferences, original, format="json", **self.auth_headers)
        response = self.client.patch(self.preferences, {"field_orders": {"poster": []}}, format="json", **self.auth_headers)
        self.assertEqual(response.data["field_orders"], {"title": ["tvdb"]})
        for invalid in (
            {"field_orders": {"title": None}}, {"default_order": ["invented"]},
            {"rating_visibility": {"imdb": 1}}, {"default_order": ["tmdb", "tmdb"]},
            {"default_order": ["tmdb"], "field_orders": {"invented": ["tvdb"]}},
        ):
            result = self.client.patch(self.preferences, invalid, format="json", **self.auth_headers)
            self.assertEqual(result.status_code, 400, invalid)
        self.assertEqual(self.client.get(self.preferences, **self.auth_headers).json(), response.data)
        self.assertEqual(self.client.get(self.preferences, **self.auth_headers2).json()["field_orders"], {})

    def test_read_scope_cannot_set_preferences_or_fields(self):
        _, token = IntegrationToken.generate(user=self.user1, name="reader", scopes=["watchlist:read", "user:read", "metadata:read"])
        headers = {"HTTP_X_API_KEY": token}
        self.assertEqual(self.client.get(self.preferences, **headers).status_code, 200)
        self.assertNotIn("metadata_field_url_template", self.client.get(self.normalized, **headers).json())
        self.assertNotIn("metadata_field_url_template", self.client.get(self.canonical, **headers).json())
        self.assertEqual(self.client.patch(self.preferences, {}, format="json", **headers).status_code, 403)
        self.assertEqual(self.client.put(self.field, {"value": "No"}, format="json", **headers).status_code, 403)
        self.assertEqual(self.client.delete(self.field, **headers).status_code, 403)

    def test_private_source_requires_owner_even_on_normalized_reads(self):
        item = Item.objects.create(media_id="private-field-test", source="manual", media_type="movie", title="Private title")
        Movie.objects.create(user=self.user1, item=item)
        path = reverse("api_media_metadata", args=("movie", "manual", item.media_id))
        self.assertEqual(self.client.get(path, **self.auth_headers).status_code, 200)
        self.assertEqual(self.client.get(path, **self.auth_headers2).status_code, 404)
        self.assertEqual(self.client.get(path, {"public_view": "1"}, **self.auth_headers).status_code, 404)
        numeric = reverse("api_item_metadata", args=[item.pk])
        self.assertEqual(self.client.get(numeric, {"public_view": "1"}, **self.auth_headers).status_code, 404)

    def test_active_cold_detail_performs_no_provider_transport(self):
        self.client.patch(self.preferences, {"default_order": ["tvdb"]}, format="json", **self.auth_headers)
        self._metadata_patcher.stop()
        with patch.object(services.session, "get") as outbound:
            response = self.client.get(self.canonical, **self.auth_headers)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()["title"], "Second source")
            outbound.assert_not_called()

    def test_rating_only_preferences_keep_legacy_fields_and_skip_cold_requests(self):
        MetadataObservation.objects.filter(item=self.item).delete()
        self.client.patch(self.preferences, {"rating_visibility": {"imdb": False}}, format="json", **self.auth_headers)
        self._metadata_patcher.stop()
        with patch.object(services.session, "get") as outbound:
            body = self.client.get(self.canonical, **self.auth_headers).json()
            self.assertEqual(body["metadata_active_fields"], [])
            self.assertEqual(body["title"], self.item.title)
            self.assertEqual(body["rating_visibility"], {"imdb": False})
            outbound.assert_not_called()

    @override_settings(TRAKT_API="test-only")
    def test_season_trakt_rating_is_visible_only_when_enabled(self):
        season = self.season_medias[0].item
        Item.objects.filter(pk=season.pk).update(
            trakt_rating=7.88048,
            trakt_rating_count=1849,
            trakt_popularity_fetched_at=timezone.now(),
        )
        identity = identity_for_item(season)
        web_path = reverse("floppy_identity_detail", args=("season", identity.pk))
        detail_path = reverse("api_floppy_identity", args=("season", identity.pk))
        scores_path = reverse(
            "api_media_season_scores",
            args=("tv", season.source, season.media_id, season.season_number),
        )
        self.client.patch(
            self.preferences, {"rating_visibility": {"trakt": False}},
            format="json", **self.auth_headers,
        )

        browser = Client()
        browser.force_login(self.user1)
        for params, headers, visible in (
            ({}, self.auth_headers, False),
            ({"public_view": "1"}, self.auth_headers, True),
            ({}, self.auth_headers2, True),
        ):
            with self.subTest(params=params, visible=visible):
                if headers == self.auth_headers2:
                    browser.force_login(self.user2)
                page = browser.get(web_path, params)
                self.assertEqual(page.status_code, 200)
                self.assertEqual(b"detail-provider-score-card--trakt" in page.content, visible)
                detail = self.client.get(detail_path, params, **headers)
                self.assertEqual(detail.status_code, 200)
                self.assertEqual(
                    any(chip["label"] == "Trakt" for chip in detail.json()["score_chips"]),
                    visible,
                )
                scores = self.client.get(scores_path, params, **headers)
                self.assertEqual(scores.status_code, 200)
                self.assertEqual(
                    any(chip["key"] == "trakt" for chip in scores.json()["chips"]),
                    visible,
                )

    def test_legacy_patch_applies_private_fields_without_mutating_shared_title_or_score(self):
        path = reverse("api_item_metadata", args=[self.item.pk])
        old_score = self.movie_medias[0].score
        response = self.client.patch(path, {"title": "Personal name", "genres": "Mystery"}, format="json", **self.auth_headers)
        self.assertEqual(response.status_code, 200, response.data)
        self.item.refresh_from_db()
        self.movie_medias[0].refresh_from_db()
        self.assertEqual((self.item.title, self.item.genres, self.movie_medias[0].score), ("Movie 1", ["Mystery"], old_score))
        other = self.client.get(self.normalized, **self.auth_headers2).json()
        self.assertEqual(other["fields"]["title"], "First source")
        updated = self.client.patch(path, {"synopsis": "Just my notes"}, format="json", **self.auth_headers)
        self.assertEqual(updated.status_code, 200, updated.data)
        own = self.client.get(self.canonical, **self.auth_headers).json()
        self.assertEqual((own["title"], own["synopsis"]), ("Personal name", "Just my notes"))

    def test_intentionally_shared_custom_source_displays_on_lookup_and_clear(self):
        MetadataProviderPreference.objects.create(item=self.item, user=self.user1, provider="manual")
        path = reverse("api_item_metadata", args=[self.item.pk])
        response = self.client.patch(path, {"title": "Shared snapshot"}, format="json", **self.auth_headers)
        self.assertEqual(response.status_code, 200, response.data)
        self.item.refresh_from_db()
        self.assertEqual(self.item.title, "Shared snapshot")
        body = self.client.get(self.canonical, **self.auth_headers).json()
        self.assertEqual(body["title"], "Shared snapshot")
        self.assertEqual(body["field_selection"]["title"]["origin"], "shared")
        normalized = self.client.get(self.normalized, **self.auth_headers).json()
        self.assertEqual(normalized["fields"]["title"], "Shared snapshot")
        self.assertEqual(normalized["field_selection"]["title"]["origin"], "shared")

    def test_shared_local_cover_survives_warm_provider_art_in_both_reads(self):
        cover = "/covers/" + "0" * 64 + ".jpg"
        Item.objects.filter(pk=self.item.pk).update(image=cover)
        for headers in (self.auth_headers, self.auth_headers2):
            detail = self.client.get(self.canonical, **headers).json()
            normalized = self.client.get(self.normalized, **headers).json()
            self.assertEqual(detail["artwork"]["src"], cover)
            self.assertEqual(normalized["fields"]["image"], f"http://testserver{cover}")
            for body in (detail, normalized):
                self.assertEqual(body["field_selection"]["poster"]["origin"], "shared")

    def test_hidden_source_is_removed_from_supplemental_scores_and_deferred_gallery_is_stored(self):
        MetadataObservation.objects.filter(item=self.item).delete()
        Item.objects.filter(pk=self.item.pk).update(imdb_rating=8, imdb_rating_count=5)
        self.client.patch(self.preferences, {"rating_visibility": {"imdb": False}}, format="json", **self.auth_headers)
        base = f"/api/v1/media/movie/tmdb/{self.item.media_id}/"
        mine = self.client.get(base + "scores/", **self.auth_headers).json()["chips"]
        public = self.client.get(base + "scores/", {"public_view": "1"}, **self.auth_headers).json()["chips"]
        self.assertNotIn("imdb", [chip["key"] for chip in mine])
        self.assertIn("imdb", [chip["key"] for chip in public])
        with patch("api.fork_views_detail.carousel.resolve_carousel_media", return_value=None) as gallery:
            self.assertEqual(self.client.get(base + "detail/gallery/", **self.auth_headers).status_code, 200)
            self.assertTrue(gallery.call_args.kwargs["cached_only"])
            self.assertEqual(self.client.get(base + "detail/gallery/", {"public_view": "1"}, **self.auth_headers).status_code, 200)
            self.assertFalse(gallery.call_args.kwargs["cached_only"])

    def test_default_provider_receipt_is_served_without_network_or_preferences(self):
        self._metadata_patcher.stop()
        with patch.object(services.session, "get") as outbound:
            body = self.client.get(self.canonical).json()
            self.assertEqual(body["title"], "First source")
            self.assertEqual(body["field_selection"]["title"]["provider"], "tmdb")
            self.assertEqual(body["metadata_active_fields"], ["title"])
            outbound.assert_not_called()

    def test_cold_canonical_detail_with_only_the_legacy_item_never_fetches(self):
        MetadataObservation.objects.filter(item=self.item).delete()
        self._metadata_patcher.stop()
        with patch.object(services.session, "get") as outbound:
            response = self.client.get(self.canonical)
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["title"], self.item.title)
            self.assertEqual(response.data["field_selection"]["title"]["origin"], "unknown")
            self.assertEqual(response.data["metadata_active_fields"], [])
            outbound.assert_not_called()

    def test_cold_canonical_details_expose_selected_date_to_native_facts(self):
        self._metadata_patcher.stop()
        date = "2002-01-23"
        for item, key in (
            (self.item, "release_date"),
            (self.tv_medias[0].item, "first_air_date"),
            (self.season_medias[0].item, "first_air_date"),
            (self.episode_medias[0].item, "air_date"),
        ):
            identity = identity_for_item(item)
            args = (identity.kind, identity.pk)
            url = reverse("api_floppy_identity", args=args)
            field = reverse("api_floppy_metadata_field", args=(*args, "release_date"))
            with self.subTest(kind=identity.kind):
                for value in (date, ""):
                    written = self.client.put(
                        field, {"value": value}, format="json", **self.auth_headers
                    )
                    self.assertEqual(written.status_code, 200, written.data)
                    response = self.client.get(url, **self.auth_headers)
                    self.assertEqual(response.status_code, 200, response.data)
                    body = response.json()
                    fact = {"label": key, "value": date}
                    if value:
                        self.assertEqual(body["media_details"].get(key), value)
                        self.assertIn(fact, body["facts"])
                    else:
                        self.assertNotIn(fact, body["facts"])

    def test_cold_canonical_catalog_retains_only_children_of_its_bucket_and_order(self):
        common = {"source": "tmdb", "media_id": "cold-episode-index"}
        show = Item.objects.create(**common, media_type="tv", title="Stored show")
        season = Item.objects.create(**common, media_type="season", title="Stored season", season_number=0)
        episode = Item.objects.create(**common, media_type="episode", title="Stored special", season_number=0, episode_number=1)
        order = EpisodeOrder.objects.create(
            show=show, provider="tmdb", series_id=show.media_id, key="dvd", revision="dvd-1",
            catalogue={"episodes": [{"title": "DVD premiere", "season_number": 9, "episode_number": 1, "provider_episode_id": "42"}]},
        )
        tracker = TV.objects.create(user=self.user1, item=show, status="Planning")
        TV.objects.filter(pk=tracker.pk).update(active_episode_order=order)
        for extra in ({"episode_order": order}, {"library_media_type": "anime"}):
            Item.objects.create(**common, **extra, media_type="episode", title="Other catalog episode", season_number=0, episode_number=3)
        self._metadata_patcher.stop()
        with patch.object(services.session, "get") as outbound:
            for parent, child, section in ((show, season, "seasons"), (season, episode, "episodes")):
                identity = identity_for_item(parent)
                url = reverse("api_floppy_identity", args=[identity.kind, identity.pk])
                for headers in ({}, self.auth_headers):
                    body = self.client.get(url, **headers).json()
                    self.assertEqual([row["title"] for row in body["children"][section]], [child.title])
                    self.assertEqual(body["children"][section][0]["identity"]["floppy_id"], str(identity_for_item(child).pk))
            outbound.assert_not_called()
        physical_url = reverse("api_media_detail_page", args=["tv", show.source, show.media_id])
        with patch.object(services, "resilient_request", side_effect=services.ProviderNotConfiguredError("tmdb", "No live service")):
            legacy = self.client.get(physical_url, **self.auth_headers).json()
        self.assertEqual([row["number"] for row in legacy["children"]["seasons"]], [9])

    def test_native_episode_thumbnail_reaches_both_older_image_slots(self):
        episode = self.items_by_type["episode"][0]
        still = "https://example.com/published-episode-still.jpg"
        MetadataObservation.objects.create(
            item=episode, provider="tmdb", fields={"episode_thumbnail": {"value": still, "language": None}},
        )
        path = reverse("api_media_episode_metadata", args=["tv", episode.source, episode.media_id, episode.season_number, episode.episode_number])
        physical = self.client.get(path, **self.auth_headers).json()
        self.assertEqual(physical["fields"]["image"], still)
        canonical = self.client.get(reverse("api_floppy_identity", args=["episode", episode.floppy_identity.pk]), **self.auth_headers).json()
        self.assertEqual(canonical["artwork"]["src"], still)
        self.assertEqual(canonical["field_selection"]["episode_thumbnail"]["source_kind"], "episode")

    def test_archived_exact_override_remains_private_and_clearable(self):
        self.client.put(self.field, {"value": ""}, format="json", **self.auth_headers)
        event = MoviePlay.objects.create(
            movie=self.movie_medias[1], end_date=timezone.now(), addressed_identity=self.item.floppy_identity,
        )
        self.item.delete()
        body = self.client.get(self.canonical, **self.auth_headers).json()
        self.assertEqual((body["title"], body["unavailable_title"], body["metadata_archived"]), ("", "Movie 1", True))
        self.assertEqual([row["play_id"] for row in body["watches"]], [event.pk])
        self.assertEqual(body["field_selection"]["title"]["origin"], "manual")
        self.assertEqual(body["metadata_field_url_template"].replace("{field}", "title"), self.field)
        public = self.client.get(self.canonical, {"public_view": "1"}, **self.auth_headers).json()
        self.assertEqual(public["title"], "Movie 1")
        self.assertNotIn("metadata_field_url_template", public)
        self.assertEqual(self.client.delete(self.field, **self.auth_headers2).status_code, 404)
        self.assertEqual(self.client.put(self.field, {"value": "new"}, format="json", **self.auth_headers).status_code, 404)
        restored = self.client.delete(self.field, **self.auth_headers)
        self.assertEqual(restored.status_code, 200, restored.data)
        self.assertEqual(restored.data["field_selection"]["title"]["value"], "Movie 1")
        self.assertNotIn("metadata_field_url_template", restored.data)
