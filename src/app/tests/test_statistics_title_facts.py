from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from app import statistics_rankings, statistics_title_facts
from app.models import Item, ItemTag, MediaTypes, Sources, Tag


class TitleFactsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user(username="facts", password="x")
        self.item = Item.objects.create(
            media_id="facts-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="First",
        )

    def _read(self):
        items, tags = statistics_rankings._read_metadata(self.user, [self.item.pk])
        return items[self.item.pk]["title"], tags.get(self.item.pk, [])

    def test_a_second_read_queries_nothing(self):
        self._read()
        with self.assertNumQueries(0):
            self.assertEqual(self._read(), ("First", []))

    def test_saving_the_title_or_its_tags_is_seen_on_the_next_read(self):
        self._read()
        self.item.title = "Renamed"
        self.item.save()
        tag = Tag.objects.create(user=self.user, name="Comfort")
        link = ItemTag.objects.create(tag=tag, item=self.item)
        self.assertEqual(self._read(), ("Renamed", ["Comfort"]))
        link.delete()
        self.assertEqual(self._read(), ("Renamed", []))

    def test_forgetting_makes_the_next_read_load_again(self):
        self._read()
        # A bulk update sends no signal; the day rebuild forgets the title.
        Item.objects.filter(pk=self.item.pk).update(title="Bulk")
        self.assertEqual(self._read()[0], "First")
        statistics_title_facts.forget([self.item.pk], [self.user.pk])
        self.assertEqual(self._read()[0], "Bulk")

    def test_a_new_game_retires_kept_video_game_answers(self):
        before = statistics_title_facts.games_kind()
        Item.objects.create(
            media_id="facts-game",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.GAME.value,
            title="A game",
        )
        self.assertNotEqual(statistics_title_facts.games_kind(), before)

    def test_a_title_with_nothing_to_report_is_remembered(self):
        loads = []

        def load(missing):
            loads.append(missing)
            return {}

        for _ in range(2):
            self.assertEqual(statistics_title_facts.read_through("studios", [7], load), {})
        self.assertEqual(loads, [[7]])
