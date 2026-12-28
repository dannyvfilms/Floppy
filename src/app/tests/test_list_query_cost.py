"""Guards for two queries that once grew with the whole database, not the page."""

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from app.models import BasicMedia, Game, Item, MediaTypes, Sources, Status
from app.models.manager import JsonArrayHasCI
from events.models import Event


class JsonArrayHasCITests(TestCase):
    """The platform, genre and language filters' JSON array match."""

    def setUp(self):
        """Create items with mixed, missing and empty platform arrays."""
        self.items = {
            name: Item.objects.create(
                media_id=name,
                source=Sources.IGDB.value,
                media_type=MediaTypes.GAME.value,
                title=name,
                platforms=platforms,
            )
            for name, platforms in (
                ("switch", [" Nintendo Switch ", "PC"]),
                ("pc", ["PC"]),
                ("empty", []),
            )
        }

    def _ids(self, queryset):
        return set(queryset.values_list("media_id", flat=True))

    def test_matches_ignoring_case_and_spaces_and_negates(self):
        """An element matches trimmed and lower-cased; NOT keeps the rest."""
        match = JsonArrayHasCI("platforms", "nintendo switch")

        self.assertEqual(self._ids(Item.objects.filter(match)), {"switch"})
        self.assertEqual(self._ids(Item.objects.exclude(match)), {"pc", "empty"})

    def test_tests_only_the_surrounding_rows(self):
        """The match reads the outer row, with no second pass over every item."""
        matched = Item.objects.filter(
            pk__in=Item.objects.filter(media_id="pc").values("pk"),
        ).filter(JsonArrayHasCI("platforms", "pc"))

        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self._ids(matched), {"pc"})

        # The outer table and the explicit id subquery, and nothing else.
        self.assertEqual(queries[0]["sql"].count('FROM "app_item"'), 2)


class ListMaxProgressQueryTests(TestCase):
    """The release-event lookup behind list progress."""

    def test_events_are_not_read_in_date_order(self):
        """Ordering by date makes SQLite walk the date index over every event."""
        user = get_user_model().objects.create_user(username="progress")
        item = Item.objects.create(
            media_id="1",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Game",
        )
        for number in (1, 2):
            Event.objects.create(
                item=item,
                content_number=number,
                datetime=timezone.now() - timezone.timedelta(days=10 - number),
            )
        Game.objects.create(item=item, user=user, status=Status.IN_PROGRESS.value)
        media = list(Game.objects.filter(user=user).select_related("item"))

        with CaptureQueriesContext(connection) as queries:
            BasicMedia.objects.annotate_max_progress(media, MediaTypes.GAME.value)

        event_sql = [q["sql"] for q in queries if '"events_event"' in q["sql"]]
        self.assertEqual(media[0].max_progress, 2)
        self.assertEqual(len(event_sql), 1)
        self.assertNotIn("ORDER BY", event_sql[0])
