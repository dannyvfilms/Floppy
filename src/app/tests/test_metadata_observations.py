"""Trusted provider fields on explicit refreshes and the shared Custom snapshot."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from app import custom_metadata
from app.metadata_utils import read_only_provider_counts
from app.models import (
    Item,
    MetadataFieldOverride,
    MetadataObservation,
    MetadataProviderPreference,
    Movie,
)
from app.providers import mal, services, tmdb, tvdb
from app.services import imdb_ratings, trakt_popularity
from app.services.metadata_observations import (
    capture_provider_observations,
    stored_provider_ratings,
)
from app.tasks_metadata_language import repair_metadata_language_batch
from app.tests.providers.test_tmdb_movie_external_ids import MOVIE_RESPONSE


class MetadataObservationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_signed_sync_records_actual_language_and_named_rating(self):
        viewer = get_user_model().objects.create_user(
            username="refresh", metadata_language="fr-FR"
        )
        self.client.force_login(viewer)
        cover = "/covers/" + "a" * 64 + ".png"
        Item.objects.create(
            source="tmdb",
            media_type="movie",
            media_id="550",
            title="Shared catalog",
            image=cover,
        )
        raw = MOVIE_RESPONSE | {
            "original_title": "Fight Club",
            "original_language": "en",
            "backdrop_path": "/set.jpg",
            "vote_average": 0,
            "vote_count": None,
            "images": {
                "posters": [{"file_path": "/poster.jpg", "iso_639_1": "de"}],
                "logos": [{"file_path": "/logo.png", "iso_639_1": "en"}],
            },
        }
        with (
            patch(
                "app.providers.tmdb.services.api_request", return_value=raw
            ) as request,
            patch("app.views.Item.fetch_releases"),
            patch("app.views.trakt_popularity_service.refresh_trakt_popularity"),
            patch("app.metadata_sync_views._sync_plex_rating"),
        ):
            result = self.client.post(
                reverse("sync_metadata", args=("tmdb", "movie", "550"))
            )
        self.assertEqual(result.status_code, 302)
        params = request.call_args.kwargs["params"]
        self.assertIn("translations", params["append_to_response"])
        self.assertEqual(params["language"], "fr-FR")
        record = MetadataObservation.objects.get(
            provider="tmdb", requested_language="fr-fr"
        )
        self.assertEqual(record.item.media_id, "550")
        self.assertEqual(record.item.image, cover)
        self.assertEqual(
            record.fields["title"],
            {
                "value": "Fight Club",
                "language": "en",
                "observed_at": record.observed_at.isoformat(),
            },
        )
        self.assertEqual(record.fields["description"]["language"], None)
        self.assertEqual(record.fields["poster"]["language"], "de")
        self.assertEqual(record.fields["logo"]["language"], "en")
        self.assertEqual(
            record.fields["backdrop"]["value"],
            "https://image.tmdb.org/t/p/original/set.jpg",
        )
        self.assertEqual(
            record.ratings["tmdb"],
            {
                "score": 0,
                "scale": 10,
                "vote_count": None,
                "observed_at": record.observed_at.isoformat(),
            },
        )

    @override_settings(TMDB_LANG="en-US")
    def test_personal_sync_language_and_shared_cover_survive_both_refresh_routes(self):
        viewer = get_user_model().objects.create_user(username="Viewer")
        other = get_user_model().objects.create_user(
            username="Field owner",
            metadata_field_preferences={"default_order": ["tmdb"]},
        )
        item = Item.objects.create(
            source="tmdb",
            media_type="movie",
            media_id="550",
            title="Legacy",
            image="/covers/" + "b" * 64 + ".png",
        )
        cover = item.image
        for owner in (viewer, other):
            Movie.objects.create(user=owner, item=item, status="Planning")
        MetadataProviderPreference.objects.create(
            user=viewer, item=item, language="fr-FR"
        )
        self.client.force_login(viewer)
        api = APIClient()
        api.force_authenticate(user=viewer)

        def raw(_source, _method, _url, *, params):
            lang = params["language"]
            name, synopsis = (
                ("Titre", "Résumé") if lang == "fr-FR" else ("Title", "Synopsis")
            )
            return MOVIE_RESPONSE | {
                "title": name,
                "overview": synopsis,
                "translations": {
                    "translations": [
                        {
                            "iso_639_1": lang[:2],
                            "data": {"title": name, "overview": synopsis},
                        }
                    ]
                },
            }

        for client, url, expected in (
            (self.client, reverse("sync_metadata", args=("tmdb", "movie", "550")), 302),
            (api, reverse("api_media_sync", args=("movie", "tmdb", "550")), 202),
        ):
            with self.subTest(url=url):
                cache.clear()
                with (
                    patch("app.providers.tmdb.services.api_request", side_effect=raw),
                    patch("app.views.Item.fetch_releases"),
                    patch(
                        "app.views.trakt_popularity_service.refresh_trakt_popularity"
                    ),
                    patch("app.metadata_sync_views._sync_plex_rating"),
                ):
                    response = client.post(url)
                self.assertEqual(response.status_code, expected)
                item.refresh_from_db()
                self.assertEqual(
                    (item.title, item.synopsis, item.image),
                    ("Title", "Synopsis", cover),
                )
                french = item.metadata_observations.get(requested_language="fr-fr")
                self.assertEqual(
                    (
                        french.fields["title"]["value"],
                        french.fields["description"]["value"],
                    ),
                    ("Titre", "Résumé"),
                )
                self.assertEqual(
                    item.metadata_observations.get(requested_language="en-us").fields[
                        "title"
                    ]["value"],
                    "Title",
                )

    def test_only_explicit_success_on_exact_physical_source_records(self):
        Item.objects.create(
            source="tmdb", media_id="550", media_type="movie", title="Original"
        )
        Item.objects.create(
            source="tvdb", media_id="550", media_type="tv", title="Another record"
        )
        with patch(
            "app.providers.tmdb.services.api_request", return_value=MOVIE_RESPONSE
        ) as request:
            tmdb.movie("550")
            cache.clear()
            with capture_provider_observations(), read_only_provider_counts():
                tmdb.movie("550")
            self.assertFalse(MetadataObservation.objects.exists())
            cache.clear()
            request.return_value = MOVIE_RESPONSE | {"id": 551}
            with capture_provider_observations():
                tmdb.movie("550")
            self.assertFalse(MetadataObservation.objects.exists())

    def test_outage_omission_and_explicit_withdrawal_have_distinct_results(self):
        item = Item.objects.create(
            source="tvdb", media_id="81189", media_type="tv", title="Library"
        )
        row = {
            "id": 81189,
            "name": "Base",
            "image": "https://art.example/image.jpg",
            "siteRating": "0",
            "score": 7500,
        }

        def fetch(path, **_kwargs):
            return {"data": row} if path.endswith("/extended") else {"data": {}}

        def refresh():
            cache.clear()
            with capture_provider_observations():
                tvdb.tv("81189", language="de-DE")

        with patch("app.providers.tvdb._request", side_effect=fetch):
            refresh()
            record = item.metadata_observations.get()
            self.assertEqual(
                record.ratings,
                {
                    "tvdb": {
                        "score": 0,
                        "scale": 10,
                        "vote_count": None,
                        "observed_at": record.observed_at.isoformat(),
                    }
                },
            )
            original = record.fields["poster"]
            with (
                patch(
                    "app.providers.tvdb._request",
                    side_effect=requests.ConnectionError("offline"),
                ),
                self.assertRaises(requests.ConnectionError),
            ):
                refresh()
            record.refresh_from_db()
            self.assertEqual(record.fields["poster"], original)
            del row["image"]
            del row["siteRating"]
            refresh()
            record.refresh_from_db()
            self.assertEqual(record.fields["poster"], original)
            self.assertEqual(record.ratings["tvdb"]["score"], 0)
            row.update(image=None, siteRating=None, score=8)
            refresh()
            record.refresh_from_db()
            self.assertEqual(
                record.fields["poster"],
                {
                    "value": None,
                    "language": None,
                    "observed_at": record.observed_at.isoformat(),
                },
            )
            self.assertEqual(
                record.ratings["tvdb"],
                {
                    "score": None,
                    "scale": 10,
                    "vote_count": None,
                    "observed_at": record.observed_at.isoformat(),
                },
            )

    def test_viewer_language_repair_refreshes_observations_without_shared_rewrite(self):
        first = get_user_model().objects.create_user(
            username="French", metadata_field_preferences={"default_order": ["tmdb"]}
        )
        second = get_user_model().objects.create_user(username="English")
        item = Item.objects.create(
            media_type="movie",
            media_id="550",
            source="tmdb",
            title="Catalog",
            synopsis="Shared synopsis",
            image="https://art.example/shared.jpg",
        )
        for viewer in (first, second):
            Movie.objects.create(user=viewer, item=item, status="Planning")
        self.client.force_login(first)
        with patch(
            "app.providers.tmdb.metadata_languages",
            return_value=[("fr-FR", "Français")],
        ):
            result = self.client.post(
                reverse(
                    "update_metadata_language_preference", args=("tmdb", "movie", "550")
                ),
                {"language": "fr-FR"},
            )
        self.assertEqual(result.status_code, 302)
        cache.set(tmdb._movie_cache_key("550", "fr-FR"), {"title": "Old cached name"})
        raw = MOVIE_RESPONSE | {
            "title": "Nouveau titre",
            "translations": {
                "translations": [
                    {"iso_639_1": "fr", "data": {"title": "Nouveau titre"}}
                ]
            },
        }
        with (
            patch(
                "app.tasks_metadata_language.interactive_request_active",
                return_value=False,
            ),
            patch("app.providers.tmdb.services.api_request", return_value=raw),
        ):
            self.assertEqual(
                repair_metadata_language_batch(1),
                {"attempted": 1, "success": 1, "errors": 0},
            )
        item.refresh_from_db()
        self.assertEqual(
            (item.title, item.synopsis, item.image),
            ("Catalog", "Shared synopsis", "https://art.example/shared.jpg"),
        )
        receipt = item.metadata_observations.get(requested_language="fr-fr")
        self.assertEqual(
            (receipt.fields["title"]["value"], receipt.fields["title"]["language"]),
            ("Nouveau titre", "fr"),
        )
        self.assertFalse(
            MetadataProviderPreference.objects.filter(user=second, item=item).exists()
        )

    def test_flat_mal_movie_and_failed_partial_normalization(self):
        item = Item.objects.create(
            source="mal",
            media_type="anime",
            media_id="199",
            title="Movie",
            format="Movie",
        )
        row = {
            "id": 199,
            "title": "Original",
            "alternative_titles": {"en": ["English title"]},
            "media_type": "movie",
            "status": "finished_airing",
            "num_episodes": 1,
            "average_episode_duration": 7200,
            "studios": [],
            "synopsis": "Synopsis",
            "mean": 0,
            "main_picture": {"large": "https://cdn.example/poster.jpg"},
        }
        with patch("app.providers.mal.services.api_request", return_value=row):
            with capture_provider_observations():
                result = services.get_media_metadata("anime", "199", "mal")
            record = item.metadata_observations.get()
            self.assertEqual((result["score"], result["score_count"]), (0, None))
            self.assertEqual(record.fields["title"]["language"], "en")
            self.assertEqual(record.fields["description"]["language"], None)
            self.assertEqual(record.ratings["mal"]["score"], 0)
            cache.clear()
            row.pop("status")
            row["title"] = "Incomplete"
            row["alternative_titles"] = {"en": "Incomplete English title"}
            with capture_provider_observations(), self.assertRaises(KeyError):
                services.get_media_metadata("anime", "199", "mal")
            record.refresh_from_db()
            self.assertEqual(record.fields["title"]["value"], "English title")
            row.update(status="finished_airing", mean=None, main_picture=None)
            with capture_provider_observations():
                result = mal.anime("199")
            self.assertIsNone(result["score"])
            record.refresh_from_db()
            self.assertIsNone(record.fields["poster"]["value"])
            self.assertIsNone(record.ratings["mal"]["score"])

    def test_public_aggregate_projection_requires_exact_current_subject(self):
        item = Item.objects.create(
            source="tmdb",
            media_type="movie",
            media_id="550",
            title="Movie",
            provider_external_ids={"imdb_id": "tt0137523"},
        )
        with patch(
            "app.providers.imdb_datasets.download_ratings",
            return_value={"tt0137523": (0, None)},
        ):
            self.assertEqual(imdb_ratings.sync_movie_and_show_ratings(), 1)
        raw = [
            {
                "type": "movie",
                "movie": {
                    "title": "Movie",
                    "rating": 6,
                    "votes": 0,
                    "ids": {"trakt": 62, "imdb": "tt0137523", "tmdb": 550},
                },
            }
        ]
        with (
            patch("app.providers.trakt.is_configured", return_value=True),
            patch("app.providers.trakt.services.api_request", return_value=raw),
        ):
            trakt_popularity.refresh_trakt_popularity(item, force=True)
        item.refresh_from_db()
        with self.assertNumQueries(0):
            self.assertEqual(
                stored_provider_ratings(item),
                {
                    "imdb": {"score": 0, "scale": 10, "vote_count": None},
                    "trakt": {"score": 6, "scale": 10, "vote_count": 0},
                },
            )
        item.provider_external_ids["imdb_id"] = "tt0137524"
        item.provider_external_ids["trakt_lookup"] = "none"
        self.assertEqual(stored_provider_ratings(item), {})
        item.media_type = "episode"
        item.imdb_rating_match = "position"
        self.assertEqual(stored_provider_ratings(item), {})
        item.imdb_rating_match = "provider"
        self.assertEqual(stored_provider_ratings(item)["imdb"]["score"], 0)

    def test_signed_legacy_form_separates_private_and_shared_fields(self):
        ada, bo = [
            get_user_model().objects.create_user(username=name)
            for name in ("Ada", "Bo")
        ]
        item = Item.objects.create(
            source="tmdb",
            media_type="movie",
            media_id="20",
            title="Catalog",
            synopsis="Shared catalog description",
            image="/covers/shared.jpg",
            manual_metadata={
                "title": "Old shared Custom",
                "synopsis": "Old shared description",
            },
        )
        for owner in (ada, bo):
            Movie.objects.create(user=owner, item=item, status="Planning")
        self.client.force_login(ada)
        url = reverse("update_manual_item_metadata", args=(item.pk,))
        result = self.client.post(
            url,
            {
                "metadata-title": "Ada's private title",
                "metadata-synopsis": "",
                "metadata-runtime": "95 min",
            },
        )
        self.assertEqual(result.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(
            (item.title, item.synopsis, item.image),
            ("Catalog", "Shared catalog description", "/covers/shared.jpg"),
        )
        self.assertEqual(item.manual_metadata["title"], "Old shared Custom")
        self.assertEqual(item.manual_metadata["synopsis"], "Old shared description")
        self.assertEqual(item.runtime, "95 min")
        self.assertEqual(
            dict(
                MetadataFieldOverride.objects.filter(user=ada).values_list(
                    "field", "value"
                )
            ),
            {"title": "Ada's private title", "description": ""},
        )
        self.assertFalse(MetadataFieldOverride.objects.filter(user=bo).exists())
        self.client.force_login(bo)
        self.client.post(
            reverse(
                "update_metadata_provider_preference", args=("tmdb", "movie", "20")
            ),
            {"provider": "manual"},
        )
        self.client.post(
            url,
            {
                "metadata-title": "Explicit shared Custom",
                "metadata-synopsis": "Shared edit",
            },
        )
        item.refresh_from_db()
        self.assertEqual(item.manual_metadata["title"], "Explicit shared Custom")
        self.assertEqual(item.manual_metadata["synopsis"], "Shared edit")
        self.assertEqual(item.image, "/covers/shared.jpg")
        self.assertEqual(
            MetadataFieldOverride.objects.get(user=ada, field="title").value,
            "Ada's private title",
        )

    def test_tvdb_classifies_artwork_from_provider_type_catalog(self):
        item = Item.objects.create(
            media_type="tv", source="tvdb", media_id="11", title="Show"
        )
        data = {
            "id": 11,
            "name": {"name": "Série", "language": "fra"},
            "image": "https://art.example/poster.jpg",
            "artworks": [
                {
                    "type": 70,
                    "language": "fra",
                    "image": "https://art.example/poster.jpg",
                },
                {
                    "type": 80,
                    "language": "eng",
                    "image": "https://art.example/back.jpg",
                },
                {
                    "type": 90,
                    "language": "deu",
                    "image": "https://art.example/logo.png",
                },
            ],
        }
        replies = {
            "series/11/extended": data,
            "series/11/translations/eng": {},
            "artwork/types": [
                {"id": 70, "name": "Poster"},
                {"id": 80, "name": "Background"},
                {"id": 90, "name": "ClearLogo"},
            ],
        }
        with (
            patch(
                "app.providers.tvdb._request",
                side_effect=lambda path: {"data": replies[path]},
            ),
            capture_provider_observations(),
        ):
            tvdb.tv("11", language="en-US")
        fields = item.metadata_observations.get().fields
        self.assertEqual(fields["title"]["language"], "fr")
        self.assertEqual(fields["poster"]["language"], "fr")
        self.assertEqual(fields["backdrop"]["language"], "en")
        self.assertEqual(fields["logo"]["value"], "https://art.example/logo.png")

    def test_qualified_tvdb_season_ingests_only_matching_native_child(self):
        def episode_item(number, native):
            return Item.objects.create(
                media_type="episode",
                media_id="101",
                source="tvdb",
                title="Watched",
                season_number=1,
                episode_number=number,
                provider_episode_id=native,
            )

        first = episode_item(1, "301")
        second = episode_item(2, "999")
        raws = {
            "series/101/extended": {
                "id": 101,
                "name": "Series",
                "seasons": [{"id": 201, "number": 1, "type": {"name": "Aired Order"}}],
            },
            "seasons/201/extended": {
                "id": 201,
                "number": 1,
                "episodes": [
                    {
                        "id": 301,
                        "number": 1,
                        "image": "https://art.example/one.jpg",
                        "name": "Pilot",
                    },
                    {"id": 302, "number": 2, "name": "Second"},
                ],
            },
            "series/101/episodes/default/eng": {"episodes": []},
        }
        with (
            patch(
                "app.providers.tvdb._request",
                side_effect=lambda path, **_: {"data": raws.get(path, {})},
            ),
            capture_provider_observations(),
        ):
            tvdb.tv_with_seasons("101", [1], language="en-US")
        observed = first.metadata_observations.get()
        self.assertEqual(
            observed.fields["episode_thumbnail"]["value"], "https://art.example/one.jpg"
        )
        self.assertEqual(
            observed.fields["title"],
            {
                "value": "Pilot",
                "language": None,
                "observed_at": observed.observed_at.isoformat(),
            },
        )
        self.assertNotIn("backdrop", observed.fields)
        self.assertFalse(second.metadata_observations.exists())


class SharedCustomConcurrencyTests(TransactionTestCase):
    def test_distinct_owners_select_custom_together_without_replacing_shared_content(
        self,
    ):
        owners = [
            get_user_model().objects.create_user(username=name)
            for name in ("first", "second")
        ]
        item = Item.objects.create(
            media_type="movie",
            media_id="550",
            source="tmdb",
            title="Shared",
            synopsis="Legacy description",
            image="https://art.example/cover.jpg",
        )
        url = reverse("api_media_provider_preference", args=("movie", "tmdb", "550"))
        barrier = Barrier(2, timeout=15)
        set_preference = custom_metadata.set_provider_preference

        def coordinated(*args):
            barrier.wait()
            return set_preference(*args)

        def select(owner):
            try:
                api = APIClient()
                api.force_authenticate(user=owner)
                return api.put(url, {"provider": "manual"}, format="json").status_code
            finally:
                connections.close_all()

        with (
            patch.object(
                custom_metadata, "set_provider_preference", side_effect=coordinated
            ),
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            self.assertEqual(list(workers.map(select, owners)), [200, 200])
        self.assertEqual(
            MetadataProviderPreference.objects.filter(
                item=item, provider="manual"
            ).count(),
            2,
        )
        item.refresh_from_db()
        self.assertEqual(item.manual_metadata["title"], "Shared")
        self.assertEqual(item.manual_metadata["synopsis"], "Legacy description")
        saved = {"title": "Edited", "synopsis": "Retained", "image": item.image}
        Item.objects.filter(pk=item.pk).update(manual_metadata=saved)
        with patch(
            "app.providers.services.api_request",
            side_effect=AssertionError("Custom cannot fetch"),
        ):
            self.assertEqual(select(owners[1]), 200)
        item.refresh_from_db()
        self.assertEqual(item.manual_metadata, saved)
        self.assertEqual(item.image, "https://art.example/cover.jpg")
