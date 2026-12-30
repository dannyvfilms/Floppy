"""A game played more than once reports its total beside the entry's own."""

from django.urls import reverse

from app.models import Game, Item, MediaTypes, Sources, Status

from .base import FloppyApiTestCase


class TotalProgressTests(FloppyApiTestCase):
    def setUp(self):
        super().setUp()
        item = Item.objects.create(
            media_id="1001",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Game",
            image="",
        )
        Game.objects.bulk_create(
            Game(item=item, user=self.user1, progress=minutes, status=Status.PAUSED.value)
            for minutes in (63, 42)
        )

    def rows(self, **params):
        response = self.call_api(
            "get",
            "api_media_type_list",
            headers=self.auth_headers,
            args=(MediaTypes.GAME.value,),
            payload=params,
        )
        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        return [row for row in results if row["item"]["media_id"] == "1001"]

    def test_merged_row_totals_the_plays_and_keeps_the_entry_value(self):
        (row,) = self.rows()
        self.assertEqual(row["total_progress"], 105)
        self.assertIn(row["progress"], {42, 63})

    def test_separate_entries_carry_no_total(self):
        rows = self.rows(separate_entries="1")
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["total_progress"] for row in rows], [None, None])
