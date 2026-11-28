"""Metadata choices must preserve provider evidence and isolate viewer edits."""

from datetime import UTC, datetime
from unittest.mock import call, patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app.models import TV, Item, ItemProviderLink, MetadataObservation
from app.providers import tvdb
from app.services.episode_evidence import replace_provider_observations
from app.services.episode_matching import EpisodeCatalogue
from app.services.episode_ordering import persist_order
from app.services.floppy_identity import set_relationship
from app.services.metadata_fields import (
    apply_carousel_fields,
    apply_metadata_fields,
    archived_metadata_fields,
    clear_metadata_override,
    display_field_sources,
    metadata_preferences,
    select_metadata_fields,
    update_metadata_preferences,
    write_metadata_override,
)
from app.services.metadata_observations import (
    refresh_secondary_provider_observations,
    tvdb_record,
)
from app.services.metadata_sync import refresh_synced_episodes
from app.templatetags.app_tags import display_title


class MetadataFieldTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.viewer = users.objects.create_user("field-owner", metadata_language="en")
        cls.other = users.objects.create_user(
            "other-field-viewer", metadata_language="fr"
        )
        cls.admin = users.objects.create_superuser("field-catalog-editor")
        cls.tmdb = Item.objects.create(
            source="tmdb", media_type="tv", media_id="46648", title="Legacy title"
        )
        cls.tvdb = Item.objects.create(
            source="tvdb", media_type="tv", media_id="270633", title="Catalog peer"
        )
        TV.objects.create(user=cls.viewer, item=cls.tmdb)
        TV.objects.create(user=cls.other, item=cls.tvdb)
        set_relationship(
            cls.admin,
            cls.tmdb.floppy_identity,
            cls.tvdb.floppy_identity,
            "link",
            shared=True,
        )
        cls.image = "https://image.tmdb.org/t/p/w500/tmdb-image.jpg"
        cls.peer_image = "https://artworks.thetvdb.com/banners/posters/tvdb-image.jpg"
        for item, tag, title, image in (
            (cls.tmdb, "en", "Original title", cls.image),
            (cls.tmdb, "fr", "Titre du catalogue", cls.image),
            (cls.tvdb, "en", "TMDB alternative", cls.peer_image),
        ):
            MetadataObservation.objects.create(
                item=item,
                provider=item.source,
                requested_language=tag,
                fields={
                    "title": {"value": title, "language": tag},
                    "poster": {"value": image, "language": None},
                },
                ratings={item.source: {"score": 0, "scale": 10, "vote_count": None}},
            )

    def fields(self, viewer=None):
        return select_metadata_fields(self.tmdb, viewer or self.viewer)[
            "field_selection"
        ]

    def test_thumbnail_override_rejects_show_and_artwork_rejects_credentials(self):
        identity = self.tmdb.floppy_identity
        with self.assertRaisesMessage(ValidationError, "only available for episodes"):
            write_metadata_override(identity, self.viewer, "episode_thumbnail", self.image)
        for url in ("https://name@example.com/cover.jpg", "https://:secret@example.com/cover.jpg"):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                write_metadata_override(identity, self.viewer, "poster", url)

    def test_logo_override_renders_without_backdrop(self):
        selection = {
            "active_fields": {"logo", "backdrop"},
            "field_selection": {"logo": {"value": self.image}, "backdrop": {"value": ""}},
        }
        carousel = apply_carousel_fields(None, selection)
        self.assertEqual(carousel["hero"]["logo_url"], self.image)
        self.assertFalse(carousel["hero"]["url"])
        self.assertIsNone(carousel["overview"])
        html = render_to_string("app/components/detail_carousel_fragment.html", {"carousel": carousel})
        self.assertIn(self.image, html)
        self.assertNotIn("detail-mobile-hero__backdrop", html)
        self.assertNotIn("detail-carousel-content", html)

    def test_old_rating_and_catalog_preferences_are_ignored_on_read(self):
        self.viewer.metadata_field_preferences = {
            "default_order": ["imdb", "tvdb", "tmdb"],
            "field_orders": {"poster": ["imdb"], "title": ["imdb", "mal"]},
            "rating_visibility": {"simkl": False, "imdb": False},
        }
        self.assertEqual(metadata_preferences(self.viewer), {
            "default_order": ["tvdb", "tmdb"],
            "field_orders": {"title": ["mal"]},
            "rating_visibility": {"imdb": False},
        })
        with self.assertRaises(ValidationError):
            update_metadata_preferences(self.viewer, {"default_order": ["imdb"]})

    def test_secondary_observation_without_a_peer_item_uses_the_stored_source(self):
        item = Item.objects.create(
            source="tmdb", media_type="tv", media_id="1423",
            title="Only tracked source", provider_external_ids={"tvdb_id": "1432"},
            image=self.image,
        )
        TV.objects.create(user=self.viewer, item=item)
        update_metadata_preferences(self.viewer, {"field_orders": {"poster": ["tvdb", "tmdb"]}})

        def fetch(kind, media_id, source, *args, **kwargs):
            self.assertEqual((kind, media_id, source), ("tv", "1432", "tvdb"))
            tvdb_record("tv", media_id, {"id": "1432", "image": poster}, kwargs["language"])
            tvdb_record("tv", "999", {"id": "999", "image": self.image}, kwargs["language"])
            return {}

        with (
            patch("app.providers.credentials.is_configured", return_value=True),
            patch("app.providers.services.get_media_metadata", side_effect=fetch),
        ):
            poster = self.peer_image
            refresh_secondary_provider_observations(item, self.viewer)
            selected = select_metadata_fields(item, self.viewer)["field_selection"]["poster"]
            self.assertEqual((selected["value"], selected["provider"]), (self.peer_image, "tvdb"))
            self.assertFalse(Item.objects.filter(source="tvdb", media_id="1432").exists())
            item.refresh_from_db()
            self.assertEqual(item.image, self.image)

            poster = ""
            refresh_secondary_provider_observations(item, self.viewer)
            selected = select_metadata_fields(item, self.viewer)["field_selection"]["poster"]
            self.assertEqual((selected["value"], selected["origin"]), (self.image, "unknown"))

    def test_mal_refresh_requires_a_tmdb_id_in_the_matching_namespace(self):
        update_metadata_preferences(self.viewer, {"default_order": ["tmdb"]})

        for format_name, kind, opposite_type, route_type in (
            ("OVA", "show", "movie", "tv"),
            ("Movie", "movie", "tv", "movie"),
        ):
            with self.subTest(format=format_name):
                item = Item.objects.create(
                    source="mal",
                    media_type="anime",
                    media_id="1423" if kind == "show" else "1424",
                    format=format_name,
                    title="Original anime",
                    provider_external_ids={"tmdb_id": "1432"},
                )
                self.assertEqual(item.floppy_identity.kind, kind)
                ItemProviderLink.objects.create(
                    item=item,
                    provider="tmdb",
                    provider_media_type=opposite_type,
                    provider_media_id="1432",
                )

                with (
                    patch("app.providers.credentials.is_configured", return_value=True),
                    patch("app.providers.services.get_media_metadata") as outbound,
                ):
                    refresh_secondary_provider_observations(item, self.viewer)
                    outbound.assert_not_called()
                    ItemProviderLink.objects.create(
                        item=item,
                        provider="tmdb",
                        provider_media_type=route_type,
                        provider_media_id="1433",
                    )
                    refresh_secondary_provider_observations(item, self.viewer)
                    outbound.assert_called_once_with(
                        route_type, "1433", "tmdb", None, None, language="en"
                    )

    def test_season_sync_captures_only_the_verified_episode_observation(self):
        first, second, unverified = [
            Item.objects.create(
                source="tmdb",
                media_type="episode",
                media_id=self.tmdb.media_id,
                season_number=1,
                episode_number=number,
                provider_episode_id=native,
                title=f"Episode {number}",
            )
            for number, native in [(1, "66"), (2, "67"), (3, "68")]
        ]
        Item.objects.create(
            source="tmdb",
            media_type="season",
            media_id=first.media_id,
            season_number=1,
            title="Season 1",
        )
        target = "270633"
        now = timezone.now()
        for provider, series, season, season_native, episodes in (
            (
                "tmdb",
                self.tmdb.media_id,
                1,
                "1082",
                [
                    (1, "66", {"tvdb": "99"}),
                    (2, "67", {"tvdb": "101"}),
                    (3, "68", {}),
                ],
            ),
            (
                "tvdb",
                target,
                2,
                "1083",
                [
                    (3, "99", {}),
                    (4, "101", {}),
                    (5, "102", {}),
                ],
            ),
        ):
            replace_provider_observations(
                provider,
                series,
                season,
                issuer=f"{provider}_season_listing",
                subject=f"season:{season}",
                order_key="default",
                edition="default",
                observations=[
                    {
                        "entity_type": "season",
                        "native_id": season_native,
                        "episode_number": None,
                        "cross_ids": {},
                    },
                    *[
                        {
                            "entity_type": "episode",
                            "native_id": native,
                            "episode_number": number,
                            "cross_ids": references,
                        }
                        for number, native, references in episodes
                    ],
                ],
                started_at=now,
            )
        self.tmdb.provider_external_ids = {"tvdb_id": target}
        self.tmdb.save(update_fields=["provider_external_ids"])
        update_metadata_preferences(
            self.viewer, {"field_orders": {"episode_thumbnail": ["tvdb", "tmdb"]}}
        )

        def fetch(kind, series, provider, *args, language, **kwargs):
            if kind == "season":
                self.assertEqual((series, provider), (first.media_id, "tmdb"))
                return {"title": "Season 1", "image": self.image, "episodes": []}
            self.assertEqual(
                (kind, series, provider), ("tv_with_seasons", target, "tvdb")
            )
            self.assertEqual(args, ([2], None))
            for number, native, image in (
                (3, "100", self.image),
                (3, "99", self.peer_image),
                (4, "101", self.peer_image),
                (5, "102", self.peer_image),
            ):
                tvdb_record(
                    "episode",
                    series,
                    {"id": native, "number": number, "image": image},
                    language,
                    season=2,
                    episode=number,
                )
            return {}

        self.client.force_login(self.viewer)
        with (
            patch("app.providers.credentials.is_configured", return_value=True),
            patch(
                "app.providers.services.get_media_metadata", side_effect=fetch
            ) as outbound,
            patch(
                "app.providers.tmdb.process_episodes",
                return_value=[
                    {
                        "episode_number": number,
                        "title": f"Episode {number}",
                        "image": self.image,
                    }
                    for number in (1, 2, 3)
                ],
            ),
            patch.object(Item, "fetch_releases"),
        ):
            for url, status in (
                (
                    reverse(
                        "sync_metadata", args=("tmdb", "season", first.media_id, 1)
                    ),
                    302,
                ),
                (
                    reverse(
                        "api_media_season_sync", args=("tv", "tmdb", first.media_id, 1)
                    ),
                    202,
                ),
            ):
                with self.subTest(url=url):
                    outbound.reset_mock()
                    MetadataObservation.objects.filter(
                        item__in=[first, second, unverified]
                    ).delete()
                    self.assertEqual(self.client.post(url).status_code, status)
                    self.assertEqual(
                        sum(call.args[2] == "tvdb" for call in outbound.call_args_list),
                        1,
                    )
                    for item in (first, second):
                        selection = select_metadata_fields(item, self.viewer)
                        self.assertEqual(
                            selection["field_selection"]["episode_thumbnail"]["value"],
                            self.peer_image,
                        )
                    self.assertFalse(
                        MetadataObservation.objects.filter(
                            item=unverified, provider="tvdb"
                        ).exists()
                    )
        self.assertFalse(
            Item.objects.filter(source="tvdb", media_type="episode").exists()
        )

    @override_settings(TVDB_API_KEY="fixture")
    def test_twelve_episode_refresh_bounds_catalogue_reads_and_provider_requests(self):
        tmdb_series = self.tmdb.media_id
        tvdb_series = self.tvdb.media_id
        tmdb_slot = {
            "id": 100,
            "season_number": 1,
            "name": "Season 1",
            "air_date": "",
            "episode_count": 12,
        }
        tvdb_slot = {
            "id": 200,
            "number": 1,
            "name": "Season 1",
            "type": {"name": "Aired Order"},
        }
        tmdb_episodes = [
            {
                "id": 1000 + number,
                "season_number": 1,
                "episode_number": number,
                "name": f"TMDB episode {number}",
                "air_date": "",
                "runtime": 42,
                "vote_count": 0,
                "still_path": f"/still-{number}.jpg",
            }
            for number in range(1, 13)
        ]
        tvdb_episodes = [
            {
                "id": 2000 + number,
                "seasonNumber": 1,
                "number": number,
                "name": f"TVDB episode {number}",
                "image": self.peer_image,
            }
            for number in range(1, 13)
        ]
        tmdb_show = {
            "id": int(tmdb_series),
            "name": "Series",
            "original_name": "Series",
            "number_of_episodes": 12,
            "number_of_seasons": 1,
            "vote_average": 0,
            "vote_count": 0,
            "first_air_date": "",
            "last_air_date": "",
            "status": "Ended",
            "episode_run_time": [],
            "production_companies": [],
            "production_countries": [],
            "spoken_languages": [],
            "poster_path": None,
            "overview": "",
            "genres": [],
            "external_ids": {"tvdb_id": int(tvdb_series)},
            "seasons": [tmdb_slot],
            "season/1": {
                **tmdb_slot,
                "episodes": tmdb_episodes,
                "poster_path": None,
                "overview": "",
                "vote_average": 0,
            },
        }
        tvdb_paths = {
            f"series/{tvdb_series}/extended": {
                "id": int(tvdb_series),
                "name": "Series",
                "seasons": [tvdb_slot],
            },
            f"series/{tvdb_series}/translations/eng": {
                "name": "Series",
                "language": "eng",
            },
            "seasons/200/extended": {**tvdb_slot, "episodes": tvdb_episodes},
            "seasons/200/translations/eng": {"name": "Season 1", "language": "eng"},
            f"series/{tvdb_series}/episodes/default/eng": {"episodes": tvdb_episodes},
        }

        def fetch(provider, method, url, **_kwargs):
            self.assertEqual(method, "GET")
            if provider == "tmdb":
                self.assertTrue(url.endswith(f"/tv/{tmdb_series}"), url)
                return tmdb_show
            self.assertEqual(provider, "tvdb")
            return {"data": tvdb_paths[url.removeprefix(f"{tvdb.base_url}/")]}

        for show, peer, own_offset, peer_offset in (
            (self.tmdb, self.tvdb, 1000, 2000),
            (self.tvdb, self.tmdb, 2000, 1000),
        ):
            with self.subTest(target=peer.source):
                cache.clear()
                cache.set(tvdb._token_cache_key(), "fixture-token")
                show.provider_external_ids = {f"{peer.source}_id": peer.media_id}
                show.save(update_fields=["provider_external_ids"])
                update_metadata_preferences(
                    self.viewer, {"default_order": [peer.source]}
                )
                now = timezone.now()
                for parent, offset, aliases in (
                    (show, own_offset, {peer.source: peer_offset}),
                    (peer, peer_offset, {}),
                ):
                    replace_provider_observations(
                        parent.source,
                        parent.media_id,
                        1,
                        issuer=f"{parent.source}_season_listing",
                        subject="season:1",
                        order_key="default",
                        edition="default",
                        started_at=now,
                        observations=[
                            {
                                "entity_type": "season",
                                "native_id": str(offset // 10),
                                "episode_number": None,
                                "cross_ids": {},
                            },
                            *[
                                {
                                    "entity_type": "episode",
                                    "native_id": str(offset + number),
                                    "episode_number": number,
                                    "cross_ids": {
                                        provider: str(peer_id + number)
                                        for provider, peer_id in aliases.items()
                                    },
                                }
                                for number in range(1, 13)
                            ],
                        ],
                    )
                episodes = Item.objects.bulk_create(
                    [
                        Item(
                            source=show.source,
                            media_type="episode",
                            media_id=show.media_id,
                            season_number=1,
                            episode_number=number,
                            provider_episode_id=str(own_offset + number),
                        )
                        for number in range(1, 13)
                    ]
                )
                with (
                    patch(
                        "app.providers.services.api_request", side_effect=fetch
                    ) as outbound,
                    patch(
                        "app.services.episode_matching.EpisodeCatalogue",
                        wraps=EpisodeCatalogue,
                    ) as catalogue,
                ):
                    refresh_synced_episodes(episodes, self.viewer)

                self.assertEqual(
                    catalogue.call_args_list,
                    [
                        call(show.source, show.media_id, peer.source),
                        call(peer.source, peer.media_id, show.source),
                    ],
                )
                paths = [entry.args[2] for entry in outbound.call_args_list]
                if peer.source == "tmdb":
                    self.assertEqual(len(paths), 1)
                else:
                    self.assertEqual(
                        paths, [f"{tvdb.base_url}/{path}" for path in tvdb_paths]
                    )
                stored = MetadataObservation.objects.filter(
                    item__in=episodes, provider=peer.source
                )
                self.assertEqual(stored.count(), 12)
                self.assertEqual(
                    {entry.fields["title"]["value"] for entry in stored},
                    {
                        f"{peer.source.upper()} episode {number}"
                        for number in range(1, 13)
                    },
                )

    def test_episode_refresh_keeps_going_after_a_series_address_failure(self):
        update_metadata_preferences(self.viewer, {"default_order": ["tvdb"]})
        episodes = [
            Item.objects.create(
                source="tmdb",
                media_type="episode",
                media_id=show.media_id,
                season_number=1,
                episode_number=number,
                provider_episode_id=native,
            )
            for show, number, native in (
                (self.tmdb, 1, "101"),
                (self.tmdb, 2, "102"),
                (
                    Item.objects.create(source="tmdb", media_type="tv", media_id="732"),
                    1,
                    "701",
                ),
            )
        ]
        with (
            patch("app.providers.credentials.is_configured", return_value=True),
            patch(
                "app.services.metadata_resolution.resolve_provider_media_id",
                side_effect=[requests.Timeout(), "733"],
            ) as resolve,
            patch(
                "app.services.episode_matching.match_episode",
                return_value=(1, 1, "801"),
            ),
            patch("app.providers.services.get_media_metadata") as fetch,
        ):
            refresh_synced_episodes(episodes, self.viewer)

        self.assertEqual(resolve.call_count, 2)
        fetch.assert_called_once_with(
            "tv_with_seasons", "733", "tvdb", [1], None, language="en"
        )

    @override_settings(ROTTEN_TOMATOES=True)
    def test_untracked_custom_order_season_uses_stored_show_for_rt(self):
        root = Item.objects.create(
            source="tmdb",
            media_type="tv",
            media_id="51717",
            title="Series with an order",
            release_datetime=datetime(2024, 11, 17, tzinfo=UTC),
        )
        order = persist_order(
            root,
            "tmdb",
            root.media_id,
            "alt",
            "Alternate",
            {
                "episodes": [
                    {
                        "season_number": 2,
                        "episode_number": 1,
                        "provider_episode_id": "891",
                        "title": "Pilot",
                    },
                ]
            },
        )
        season = Item.objects.create(
            source="tmdb",
            media_type="season",
            media_id=order.media_id,
            title=root.title,
            episode_order=order,
            season_number=2,
        )
        url = "https://www.rottentomatoes.com/tv/series_with_an_order"
        cache.set("rt_match_tvSeries_series with an order_2024", {"url": url})
        stored = {"tomatometer": {"value": "83"}}
        cache.set(f"rt_season_scores_{url}_2", stored)
        self.client.force_login(self.viewer)

        response = self.client.get(
            reverse(
                "floppy_identity_detail",
                args=["season", season.floppy_identity.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["rt_scores"], stored)
        self.assertIn(
            f"{url}/s02",
            [
                link["url"]
                for section in response.context["detail_link_sections"]
                for link in section["entries"]
            ],
        )

    def test_cold_older_canonical_item_needs_no_provider_network(self):
        MetadataObservation.objects.all().delete()
        self.client.force_login(self.viewer)
        url = reverse(
            "floppy_identity_detail", args=["show", self.tmdb.floppy_identity.pk]
        )
        with patch("requests.sessions.Session.request") as outbound:
            response = self.client.get(url)
        outbound.assert_not_called()
        self.assertEqual(response.context["media"]["title"], "Legacy title")

    def test_cold_canonical_show_exposes_selected_date_to_web_details(self):
        identity = self.tmdb.floppy_identity
        write_metadata_override(identity, self.viewer, "release_date", "2002-01-23")
        self.viewer.date_format = "month_d_yyyy"
        self.viewer.save(update_fields=["date_format"])
        self.client.force_login(self.viewer)
        url = reverse("floppy_identity_detail", args=["show", identity.pk])

        response = self.client.get(url, {"fragment": "secondary"})

        self.assertContains(response, "Jan 23, 2002")
        self.assertEqual(
            response.context["media"].get("details", {}).get("first_air_date"),
            "2002-01-23",
        )

    @patch("app.views.tmdb.episode")
    @patch("app.views.services.get_media_metadata")
    def test_web_episode_title_and_rating_visibility(self, season, episode):
        item = Item.objects.create(
            source="tmdb", media_type="episode", media_id=self.tmdb.media_id,
            season_number=1, episode_number=1, title="Pilot",
        )
        season.return_value = {
            "title": "Show title",
            "season/1": {
                "media_id": item.media_id,
                "season_number": 1,
                "episodes": [{"title": "Pilot", "episode_number": 1}],
            },
        }
        episode.return_value = {
            "title": "Show title", "episode_title": "Pilot",
            "score": 8.3, "score_count": 150,
        }
        self.client.force_login(self.viewer)
        url = reverse("floppy_identity_detail", args=["episode", item.floppy_identity.pk])
        baseline = self.client.get(url)
        self.assertContains(baseline, "Open TMDB episode page")
        self.assertContains(
            baseline,
            reverse("floppy_identity_detail", args=["show", self.tmdb.floppy_identity.pk]),
        )

        update_metadata_preferences(self.viewer, {"rating_visibility": {"tmdb": False}})
        response = self.client.get(url)
        self.assertNotContains(response, "Open TMDB episode page")
        self.assertEqual(response.context["episode_title"], "Pilot")
        fields = response.wsgi_request.floppy_controls["model"]["field_selection"]
        self.assertEqual(fields["title"]["value"], "Pilot")

    def test_catalog_priority_preserves_unobserved_fields_and_withdrawal_falls_back(
        self,
    ):
        update_metadata_preferences(
            self.viewer, {"field_orders": {"poster": ["tvdb", "tmdb"]}}
        )
        self.assertEqual(self.fields()["poster"]["value"], self.peer_image)
        self.assertEqual(self.fields()["title"]["value"], "Original title")
        merged = apply_metadata_fields(
            {"title": "Legacy title", "synopsis": "Other legacy description"},
            select_metadata_fields(self.tmdb, self.viewer),
        )
        self.assertEqual(merged["title"], "Original title")
        self.assertEqual(merged["image"], self.peer_image)
        self.assertEqual(
            display_field_sources(
                merged, select_metadata_fields(self.tmdb, self.viewer)
            )["description"]["origin"],
            "unknown",
        )
        MetadataObservation.objects.create(
            item=self.tvdb,
            provider="tvdb",
            requested_language="fr",
            fields={"poster": {"value": self.peer_image, "language": None}},
        )
        MetadataObservation.objects.filter(
            item=self.tvdb, requested_language="en"
        ).update(fields={"poster": {"value": None, "language": None}})
        self.assertEqual(self.fields()["poster"]["value"], self.image)
        update_metadata_preferences(self.viewer, {"field_orders": {"poster": []}})
        self.assertEqual(self.fields()["poster"]["value"], self.image)

    def test_private_explicit_blanks_and_titles_preserve_shared_cover_and_other_viewer(
        self,
    ):
        identity = self.tmdb.floppy_identity
        cover = f"/covers/{'a' * 64}.jpg"
        self.tmdb.image = cover
        self.tmdb.save(update_fields=["image"])
        write_metadata_override(identity, self.viewer, "title", "My private title")
        write_metadata_override(identity, self.viewer, "poster", "")
        update_metadata_preferences(self.other, {"default_order": ["tmdb", "tvdb"]})
        self.assertEqual(self.fields()["poster"]["value"], "")
        self.assertEqual(self.fields()["poster"]["origin"], "manual")
        self.assertEqual(self.fields()["title"]["value"], "My private title")
        self.assertEqual(
            self.fields(self.other)["title"]["value"], "Titre du catalogue"
        )
        self.assertEqual(self.fields(self.other)["poster"]["value"], cover)
        with self.assertRaises(PermissionDenied):
            write_metadata_override(identity, self.other, "title", "Wrong owner")
        clear_metadata_override(identity, self.viewer, "title")
        clear_metadata_override(identity, self.viewer, "poster")
        self.assertEqual(self.fields()["title"]["value"], "Original title")
        self.assertEqual(self.fields()["poster"]["value"], cover)
        self.tmdb.refresh_from_db()
        self.assertEqual((self.tmdb.title, self.tmdb.image), ("Legacy title", cover))

    def test_linked_overrides_inherit_exact_blanks_and_clear_for_viewer_only(self):
        left, right = self.tmdb.floppy_identity, self.tvdb.floppy_identity
        TV.objects.create(user=self.viewer, item=self.tvdb)
        write_metadata_override(left, self.viewer, "title", "My show")
        write_metadata_override(right, self.other, "title", "Another viewer's title")

        def title(item, viewer):
            return select_metadata_fields(item, viewer)["field_selection"]["title"]

        self.assertEqual(title(self.tvdb, self.viewer)["value"], "My show")
        self.assertEqual(title(self.tmdb, self.other)["value"], "Another viewer's title")
        write_metadata_override(right, self.viewer, "title", "")
        self.assertEqual(title(self.tvdb, self.viewer)["value"], "")
        self.assertEqual(title(self.tmdb, self.viewer)["value"], "My show")

        clear_metadata_override(right, self.viewer, "title")
        for item in (self.tmdb, self.tvdb):
            self.assertNotEqual(title(item, self.viewer)["origin"], "manual")
        self.assertEqual(title(self.tvdb, self.other)["value"], "Another viewer's title")

    def test_clearing_live_field_keeps_linked_archived_override(self):
        left, right = self.tmdb.floppy_identity, self.tvdb.floppy_identity
        TV.objects.create(user=self.viewer, item=self.tvdb)
        write_metadata_override(left, self.viewer, "title", "My current title")
        write_metadata_override(right, self.viewer, "title", "My archived title")
        self.tvdb.delete()
        right.refresh_from_db()

        clear_metadata_override(left, self.viewer, "title")

        self.assertNotEqual(self.fields()["title"]["origin"], "manual")
        self.assertEqual(
            archived_metadata_fields(right, self.viewer)["field_selection"]["title"][
                "value"
            ],
            "My archived title",
        )
        clear_metadata_override(right, self.viewer, "title")
        self.assertFalse(archived_metadata_fields(right, self.viewer)["active"])

    def test_provider_rating_visibility_retains_zero_and_missing_count_independently(
        self,
    ):
        update_metadata_preferences(self.viewer, {"rating_visibility": {"tvdb": False}})
        selection = select_metadata_fields(self.tmdb, self.viewer)
        self.assertEqual(selection["active_fields"], {"title", "poster"})
        self.assertEqual(
            selection["provider_ratings"],
            {"tmdb": {"score": 0, "scale": 10, "vote_count": None}},
        )
        self.assertIn(
            "tvdb", select_metadata_fields(self.tmdb, self.other)["provider_ratings"]
        )
        with self.assertRaises(ValidationError):
            update_metadata_preferences(
                self.viewer, {"rating_visibility": {"tvdb": "false"}}
            )

    def test_canonical_web_displays_private_title_and_real_poster_without_cold_fetch(
        self,
    ):
        update_metadata_preferences(
            self.viewer, {"field_orders": {"poster": ["tvdb", "tmdb"]}}
        )
        write_metadata_override(
            self.tmdb.floppy_identity, self.viewer, "title", "My private title"
        )
        self.viewer.title_display_preference = "original"
        self.viewer.save(update_fields=["title_display_preference"])
        self.tmdb.original_title = "Original catalog title"
        self.tmdb.save(update_fields=["original_title"])
        self.client.force_login(self.viewer)
        url = reverse(
            "floppy_identity_detail", args=["show", self.tmdb.floppy_identity.pk]
        )
        with patch("requests.sessions.Session.request") as outbound:
            response = self.client.get(url)
        outbound.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My private title")
        self.assertEqual(
            display_title(response.context["media"], self.viewer), "My private title"
        )
        self.assertEqual(response.context["media"]["image"], self.peer_image)
        write_metadata_override(self.tmdb.floppy_identity, self.viewer, "title", "")
        response = self.client.get(url)
        self.assertEqual(display_title(response.context["media"], self.viewer), "")
        response = self.client.get(f"{url}?public_view=1")
        self.assertNotContains(response, "My private title")
