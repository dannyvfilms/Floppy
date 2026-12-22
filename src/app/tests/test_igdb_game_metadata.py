"""IGDB keywords and the role each company played, stored and used by Statistics."""

from django.test import SimpleTestCase, TestCase

from app import credits
from app.models import Item, ItemStudioCredit, MediaTypes, Sources
from app.providers import igdb
from app.statistics_rankings import _read_studios


def _company(company_id, name, **roles):
    return {"company": {"id": company_id, "name": name}, **roles}


class IgdbParsingTests(SimpleTestCase):
    def test_keywords_are_trimmed_deduplicated_and_capped(self):
        response = {
            "keywords": [{"name": "Open  World"}, {"name": "open world"}, {"name": " "}]
            + [{"name": f"k{i}"} for i in range(80)]
        }

        found = igdb.get_keywords(response)

        self.assertEqual(found[0], "Open World")
        self.assertEqual(len(found), igdb.MAX_KEYWORDS)

    def test_a_game_without_keywords_has_an_empty_list(self):
        self.assertEqual(igdb.get_keywords({}), [])

    def test_company_role_prefers_developer_and_leaves_unknown_empty(self):
        self.assertEqual(
            igdb.get_company_role({"developer": True, "publisher": True}), "developer"
        )
        self.assertEqual(igdb.get_company_role({"publisher": True}), "publisher")
        self.assertEqual(igdb.get_company_role({"porting": True}), "porting")
        self.assertEqual(igdb.get_company_role({"developer": False}), "")

    def test_company_rows_carry_their_role(self):
        rows = igdb.get_companies_full(
            {
                "involved_companies": [
                    _company(1, "Studio A", developer=True),
                    _company(2, "Publisher B", publisher=True),
                    _company(3, "Port Shop", porting=True),
                ]
            }
        )

        self.assertEqual([row["role"] for row in rows], ["developer", "publisher", "porting"])


class StudioRoleStatisticsTests(TestCase):
    def setUp(self):
        self.item = Item.objects.create(
            media_id="1", source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value, title="Game",
        )
        rows = [
            {"studio_id": "1", "name": "Studio A", "sort_order": 0, "role": "developer"},
            {"studio_id": "2", "name": "Port Shop", "sort_order": 1, "role": "porting"},
            {"studio_id": "3", "name": "Helper", "sort_order": 2, "role": "supporting"},
            {"studio_id": "4", "name": "Old Row", "sort_order": 3},
        ]
        credits.sync_item_credits_from_metadata(self.item, {"studios_full": rows})

    def test_role_is_stored_and_unknown_stays_empty(self):
        roles = dict(
            ItemStudioCredit.objects.filter(item=self.item).values_list(
                "studio__name", "role"
            )
        )

        self.assertEqual(roles["Studio A"], "developer")
        self.assertEqual(roles["Old Row"], "")

    def test_incidental_credits_are_not_creative_interests(self):
        self.assertEqual(
            _read_studios([self.item.pk])[self.item.pk], ["Studio A", "Old Row"]
        )

    def test_a_changed_role_is_rewritten(self):
        rows = [{"studio_id": "1", "name": "Studio A", "sort_order": 0, "role": "publisher"}]

        credits.sync_item_credits_from_metadata(self.item, {"studios_full": rows})

        self.assertEqual(
            list(ItemStudioCredit.objects.filter(item=self.item).values_list("role", flat=True)),
            ["publisher"],
        )
