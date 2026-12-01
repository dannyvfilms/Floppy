from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings

from app.detail_builders import _build_game_lengths_context
from app.models import Item, MediaTypes, Sources
from app.providers import services, vndb
from app.services import metadata_resolution

SAFE = {"url": "https://t.vndb.org/cv/1.jpg", "sexual": 0, "violence": 0, "votecount": 5}
ENTRY = {
    "id": "v17",
    "title": "Ever17",
    "alttitle": "エバー17",
    "released": "2002-08-29",
    "image": SAFE,
    "description": "[b]Trapped[/b] [spoiler]ending[/spoiler]under the sea. "
    "[url=https://example.com]Source[/url]",
    "devstatus": 0,
    "platforms": ["win", "ps2"],
    "rating": 86.4,
    "votecount": 9000,
    "length_minutes": 1830,
    "developers": [{"name": "KID"}],
    "tags": [
        {"name": "Mystery", "rating": 2.8, "spoiler": 0, "category": "cont"},
        {"name": "Twist", "rating": 3, "spoiler": 2, "category": "cont"},
        {"name": "Adult Scene", "rating": 2.5, "spoiler": 0, "category": "ero"},
        {"name": "Weak", "rating": 0.5, "spoiler": 0, "category": "cont"},
    ],
    "extlinks": [
        {"name": "howlongtobeat", "url": "https://howlongtobeat.com/game/1"},
        {"name": "wine", "url": "https://example.com/wine"},
    ],
    "relations": [
        {"id": "v18", "title": "Never7", "relation_official": True, "released": "2000"},
        {"id": "v19", "title": "Fan disc", "relation_official": False},
    ],
}


def reply(*entries, count=None):
    return {"results": list(entries), "more": False, "count": count or len(entries)}


class VNDBProviderTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch("app.providers.services.api_request")
    def test_game_metadata(self, api_request):
        api_request.return_value = reply(ENTRY)

        data = services.get_media_metadata(
            MediaTypes.GAME.value, "v17", Sources.VNDB.value,
        )

        self.assertEqual(data["media_id"], "v17")
        self.assertEqual(data["source_url"], "https://vndb.org/v17")
        self.assertEqual(data["score"], 8.6)
        self.assertEqual(data["synopsis"], "Trapped under the sea. Source")
        self.assertEqual(data["details"]["release_date"], "2002-08-29")
        self.assertEqual(data["details"]["length"], "30h 30min")
        self.assertEqual(data["details"]["platforms"], ["Windows", "PlayStation 2"])
        self.assertEqual(data["details"]["tags"], ["Mystery"])
        self.assertEqual(data["original_title"], "エバー17")
        self.assertEqual(list(data["external_links"]), ["HowLongToBeat"])
        self.assertEqual(
            [row["media_id"] for row in data["related"]["related_games"]], ["v18"],
        )

    def test_related_titles_ask_for_their_ids(self):
        self.assertIn("relations.id", vndb.DETAIL_FIELDS.split(","))

    @patch("app.providers.services.api_request")
    def test_explicit_and_unrated_art_needs_the_flag(self, api_request):
        explicit = {**SAFE, "sexual": 1.8}
        unrated = {**SAFE, "votecount": 0}
        api_request.return_value = reply({**ENTRY, "image": explicit})
        self.assertEqual(vndb.game("v17")["image"], settings.IMG_NONE)
        self.assertEqual(vndb.get_image_url({"image": unrated}), settings.IMG_NONE)

        # The cached entry is unfiltered, so turning the flag on needs no refetch.
        with override_settings(VNDB_NSFW=True):
            data = vndb.game("v17")
        self.assertEqual(data["image"], explicit["url"])
        self.assertIn("Adult Scene", data["details"]["tags"])
        api_request.assert_called_once()

    @patch("app.providers.services.api_request")
    def test_search_uses_vndb_and_keeps_adult_titles(self, api_request):
        api_request.return_value = reply(
            {**ENTRY, "image": {**SAFE, "sexual": 2}, "released": "TBA"}, count=41,
        )

        response = services.search(
            MediaTypes.GAME.value, "ever", 1, Sources.VNDB.value,
        )

        self.assertEqual(response["total_results"], 41)
        self.assertEqual(response["results"][0]["media_id"], "v17")
        self.assertEqual(response["results"][0]["image"], settings.IMG_NONE)
        self.assertIsNone(response["results"][0]["year"])
        self.assertEqual(api_request.call_args.args[0], Sources.VNDB.value)

    @patch("app.providers.igdb.game")
    @patch("app.providers.services.api_request")
    def test_ids(self, api_request, igdb_game):
        api_request.return_value = reply(ENTRY)

        found = services.search_by_id(MediaTypes.GAME.value, "v17", Sources.VNDB.value)
        number = services.search_by_id(MediaTypes.GAME.value, "17", Sources.VNDB.value)

        self.assertEqual(found["results"][0]["media_id"], "v17")
        self.assertIsNone(number)
        igdb_game.assert_not_called()

    @patch("app.providers.services.api_request")
    def test_missing_entry(self, api_request):
        api_request.return_value = reply()

        for media_id in ("v999999", "17"):
            with self.assertRaises(services.ProviderAPIError):
                vndb.game(media_id)

    @patch("app.providers.services._source_can_search")
    def test_never_stands_in_for_an_unconfigured_igdb(self, can_search):
        can_search.side_effect = lambda provider, _user=None: provider != "igdb"

        self.assertEqual(
            services._resolve_search_source(MediaTypes.GAME.value), "igdb",
        )
        with patch(
            "app.services.metadata_resolution.provider_is_enabled",
            side_effect=lambda provider, _user=None: provider != "igdb",
        ):
            self.assertEqual(
                metadata_resolution.metadata_default_source(None, MediaTypes.GAME.value),
                "igdb",
            )

    def test_no_time_to_beat(self):
        item = Item(source=Sources.VNDB.value, media_type=MediaTypes.GAME.value)

        self.assertIsNone(_build_game_lengths_context(item))

    def test_item_accepts_vndb(self):
        item = Item.objects.create(
            media_id="v17",
            source=Sources.VNDB.value,
            media_type=MediaTypes.GAME.value,
            title="Ever17",
            image=settings.IMG_NONE,
        )
        item.full_clean()
