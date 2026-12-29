import json
from datetime import timedelta
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app.detail_builders import _build_backloggd_context
from app.models import Game, Item, MediaTypes, Sources
from app.providers import backloggd, services
from app.services import backloggd_scores

FETCH = "app.providers.backloggd.services.api_request"
METADATA = "app.services.backloggd_scores.services.get_media_metadata"
SLUG_URL = "https://www.igdb.com/games/elden-ring"


def page(game_id="119133", rating="4.54", count="136324", *, rated=True):
    """Return the parts of a Backloggd game page that Floppy reads."""
    block = json.dumps(
        {"@type": "AggregateRating", "ratingValue": rating, "ratingCount": count},
    )
    script = f'<script type="application/ld+json">{block}</script>' if rated else ""
    return (
        f'{script}<div id="game-page-meta"></div>'
        f'<div class="card game-cover" game_id="{game_id}"></div>'
    )


# What Backloggd serves for a missing game: a normal page showing other games.
NOT_FOUND_PAGE = '<div class="card game-cover" game_id="119133"></div>'


class ParsePageTests(TestCase):
    def test_reads_id_rating_and_count(self):
        self.assertEqual(
            backloggd.parse_game_page(page()),
            {"game_id": "119133", "rating": 4.54, "count": 136324},
        )

    def test_missing_game_page_is_never_read(self):
        self.assertIsNone(backloggd.parse_game_page(NOT_FOUND_PAGE))

    def test_unrated_game_has_no_rating(self):
        self.assertIsNone(backloggd.parse_game_page(page(rated=False))["rating"])

    def test_a_changed_page_raises_instead_of_clearing(self):
        for html in (page(rating="87"), page(count="many"), '<i id="game-page-meta">'):
            with self.subTest(html=html), self.assertRaises(backloggd.PageFormatError):
                backloggd.parse_game_page(html)

    def test_slug_comes_only_from_an_igdb_address(self):
        self.assertEqual(backloggd.slug_from_igdb_url(SLUG_URL), "elden-ring")
        self.assertIsNone(backloggd.slug_from_igdb_url("https://x.test/games/a b"))


@override_settings(BACKLOGGD_ENABLED=True)
@patch(METADATA, return_value={"source_url": SLUG_URL})
class RefreshTests(TestCase):
    def setUp(self):
        cache.clear()
        self.item = Item.objects.create(
            media_id="119133",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Elden Ring",
        )

    def stale(self):
        self.item.backloggd_checked_at = timezone.now() - timedelta(days=60)

    def test_matching_page_is_stored(self, _metadata):
        with patch(FETCH, return_value=page()) as fetch:
            self.assertEqual(backloggd_scores.refresh_item(self.item), "updated")
            self.assertEqual(backloggd_scores.refresh_item(self.item), "skipped")
        fetch.assert_called_once()
        self.item.refresh_from_db()
        self.assertEqual(self.item.backloggd_rating, 4.54)
        self.assertEqual(self.item.backloggd_rating_count, 136324)
        self.assertEqual(
            self.item.backloggd_url,
            "https://backloggd.com/games/elden-ring/",
        )

    def test_another_games_page_is_rejected(self, _metadata):
        with patch(FETCH, return_value=page(game_id="3668")):
            self.assertEqual(backloggd_scores.refresh_item(self.item), "unmatched")
        self.assertIsNone(self.item.backloggd_rating)
        self.assertIsNone(self.item.backloggd_url)

    def test_failure_keeps_the_cached_score(self, _metadata):
        with patch(FETCH, return_value=page()):
            backloggd_scores.refresh_item(self.item)
        self.stale()
        with (
            patch(FETCH, return_value=page(rating="nonsense")),
            self.assertRaises(backloggd.PageFormatError),
        ):
            backloggd_scores.refresh_item(self.item)
        self.item.refresh_from_db()
        self.assertEqual(self.item.backloggd_rating, 4.54)

    def test_a_refusal_pauses_every_game(self, _metadata):
        # Fake the web response itself, so the error is whatever api_request raises.
        for status in (403, 429):
            with self.subTest(status=status):
                cache.clear()
                response = requests.Response()
                response.status_code = status
                response.headers["Retry-After"] = "0"
                with patch(
                    "app.providers.services.resilient_request",
                    return_value=response,
                ) as request:
                    with self.assertRaises(
                        (services.ProviderAPIError, requests.exceptions.HTTPError),
                    ):
                        backloggd_scores.refresh_item(self.item)
                    asked = request.call_count
                    self.assertFalse(backloggd_scores.queue_refresh(self.item))
                    self.assertEqual(
                        backloggd_scores.refresh_item(self.item),
                        "skipped",
                    )
                self.assertEqual(request.call_count, asked)

    def test_the_app_scores_request_queues_a_refresh(self, _metadata):
        user = get_user_model().objects.create_user(username="a", password="p")
        Game.objects.bulk_create([Game(item=self.item, user=user)])
        self.client.force_login(user)
        with patch(FETCH, return_value=page()) as fetch:
            response = self.client.get("/api/v1/media/game/igdb/119133/scores/")
        self.assertEqual(response.status_code, 200)
        fetch.assert_called_once()

    def test_queued_once(self, _metadata):
        with patch(FETCH, side_effect=ValueError) as fetch:
            self.assertTrue(backloggd_scores.queue_refresh(self.item))
            self.assertFalse(backloggd_scores.queue_refresh(self.item))
        fetch.assert_called_once()

    def test_off_by_default_means_no_request_and_no_chip(self, _metadata):
        self.item.backloggd_rating = 4.5
        with override_settings(BACKLOGGD_ENABLED=False), patch(FETCH) as fetch:
            self.assertFalse(backloggd_scores.queue_refresh(self.item))
            self.assertEqual(backloggd_scores.refresh_item(self.item), "skipped")
            self.assertIsNone(_build_backloggd_context(self.item, "game"))
        fetch.assert_not_called()

    def test_game_page_and_api_show_the_stored_score(self, _metadata):
        user = get_user_model().objects.create_user(username="u", password="p")
        Game.objects.bulk_create([Game(item=self.item, user=user)])
        self.item.backloggd_url = "https://backloggd.com/games/elden-ring/"
        self.item.backloggd_rating = 4.54
        self.item.backloggd_rating_count = 136324
        self.item.backloggd_checked_at = timezone.now()
        self.item.save()
        self.client.force_login(user)
        details = {
            "media_id": "119133",
            "source": "igdb",
            "media_type": "game",
            "title": "Elden Ring",
            "image": "none.png",
            "related": {},
            "details": {},
        }
        with patch(
            "app.providers.services.get_media_metadata", return_value=details,
        ):
            response = self.client.get(
                reverse(
                    "media_details",
                    args=["igdb", "game", "119133", "elden-ring"],
                ),
            )
        self.assertContains(response, "Backloggd score")
        self.assertContains(response, "136,324 ratings")
