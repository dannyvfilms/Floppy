"""Conversion of MAL titles the bundled anime mapping does not list (#2309)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import (
    TV,
    Anime,
    Episode,
    Item,
    ItemProviderLink,
    MediaTypes,
    MetadataProviderPreference,
    Sources,
    Status,
)
from app.services import anime_migration, metadata_resolution


class UnmappedAnimeConversionTests(TestCase):
    """A stored TVDB link is enough only when the season is unambiguous."""

    def setUp(self):
        self.seasons = [
            {"season_number": 0, "max_progress": 23},
            {"season_number": 1, "max_progress": 12},
        ]
        for target, replacement in (
            ("app.providers.services.get_media_metadata", self._metadata),
            ("integrations.anime_mapping.find_entries_for_mal_id", lambda _: []),
        ):
            patcher = patch(target, side_effect=replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.user = get_user_model().objects.create_user(
            username="unmapped",
            password="pw12345",
        )
        self.item = self._flat_item("63403", "Chainsmoker Cat")
        Anime.objects.create(
            item=self.item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=3,
        )

    def _flat_item(self, media_id, title):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title=title,
            image="https://example.com/cat.jpg",
        )
        ItemProviderLink.objects.create(
            item=item,
            provider=Sources.TVDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="473423",
        )
        return item

    def _metadata(self, media_type, _media_id, _source, *_args, **_kwargs):
        season = {
            "season_number": 1,
            "season_title": "Season 1",
            "title": "Chainsmoker Cat",
            "image": "https://example.com/season.jpg",
            "max_progress": 12,
            "details": {"episodes": 12},
            "episodes": [
                {"episode_number": number, "name": f"Episode {number}"}
                for number in range(1, 13)
            ],
        }
        if media_type == "tv_with_seasons":
            return {"related": {"seasons": self.seasons}, "season/1": season}
        return {
            "title": "Chainsmoker Cat",
            "image": "https://example.com/cat.jpg",
            "max_progress": 12,
            "details": {"episodes": 12},
            "related": {"seasons": self.seasons},
        }

    def _migrate(self):
        return anime_migration.migrate_flat_anime_to_grouped(
            self.user,
            self.item,
            Sources.TVDB.value,
        )

    def _preview_target(self):
        return metadata_resolution._grouped_preview_target(
            item=self.item,
            media_id=self.item.media_id,
            provider=Sources.TVDB.value,
            provider_media_id="473423",
            base_metadata={"details": {"episodes": 12}},
            grouped_preview={"related": {"seasons": self.seasons}},
        )

    def _editor_offers_conversion(self):
        MetadataProviderPreference.objects.update_or_create(
            user=self.user,
            item=self.item,
            defaults={"provider": Sources.TVDB.value},
        )
        self.client.force_login(self.user)
        url = reverse(
            "track_modal",
            kwargs={
                "source": Sources.MAL.value,
                "media_type": MediaTypes.ANIME.value,
                "media_id": self.item.media_id,
            },
        )
        with patch(
            "app.services.metadata_resolution.provider_is_enabled",
            return_value=True,
        ):
            return self.client.get(url).context["can_migrate_grouped_anime"]

    def test_editor_offers_conversion_only_with_a_known_season(self):
        self.assertTrue(self._editor_offers_conversion())

        self.seasons.append({"season_number": 2, "max_progress": 12})

        self.assertFalse(self._editor_offers_conversion())

    def test_converts_into_the_only_season(self):
        self.assertEqual(self._preview_target()["season_number"], 1)

        result = self._migrate()

        self.assertEqual(result.grouped_tv.item.media_id, "473423")
        self.assertEqual(
            sorted(
                Episode.objects.filter(
                    related_season__user=self.user,
                    related_season__item__season_number=1,
                ).values_list("item__episode_number", flat=True)
            ),
            [1, 2, 3],
        )

    def test_refuses_when_the_season_is_ambiguous(self):
        self.seasons.append({"season_number": 2, "max_progress": 12})

        self.assertIsNone(self._preview_target())
        with self.assertRaisesMessage(
            anime_migration.AnimeMigrationError,
            "cannot tell which TVDB season",
        ):
            self._migrate()
        self.assertFalse(TV.objects.exists())

    def test_refuses_when_the_episode_counts_differ(self):
        self.seasons[1]["max_progress"] = 24

        self.assertIsNone(self._preview_target())
        with self.assertRaises(anime_migration.AnimeMigrationError):
            self._migrate()
        self.assertFalse(TV.objects.exists())

    def test_refuses_when_another_title_shares_the_series(self):
        Anime.objects.create(
            item=self._flat_item("1", "Sequel"),
            user=self.user,
            status=Status.PLANNING.value,
        )

        with self.assertRaises(anime_migration.AnimeMigrationError):
            self._migrate()
        self.assertFalse(TV.objects.exists())

    def test_refuses_when_the_show_is_tracked_under_the_linked_provider(self):
        ItemProviderLink.objects.create(
            item=self.item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="999",
        )
        show = Item.objects.create(
            media_id="999",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Chainsmoker Cat",
            image="https://example.com/cat.jpg",
        )
        TV.objects.create(item=show, user=self.user, status=Status.PLANNING.value)

        with self.assertRaisesMessage(
            anime_migration.AnimeMigrationError,
            "AMBIGUOUS",
        ):
            self._migrate()
