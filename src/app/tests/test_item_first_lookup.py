"""Looking up one title must seek by item, not walk the user's whole library."""

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from app.models import BasicMedia, Game, Item, MediaTypes, Movie, Sources, Status


class ItemFirstLookupTests(TestCase):
    """Cover the types that used to drive the join from the user's rows."""

    def setUp(self):
        """Track one game and one movie for two users."""
        self.user = get_user_model().objects.create_user(username="seeker")
        other = get_user_model().objects.create_user(username="other")
        self.rows = {}
        for model, media_type in (
            (Game, MediaTypes.GAME.value),
            (Movie, MediaTypes.MOVIE.value),
        ):
            item = Item.objects.create(
                media_id="1",
                source=Sources.MANUAL.value,
                media_type=media_type,
                title="Title",
                image="",
            )
            # bulk_create: no metadata fetch or history side effects wanted
            mine, _ = model.objects.bulk_create(
                [
                    model(item=item, user=owner, status=Status.PLANNING.value)
                    for owner in (self.user, other)
                ],
            )
            self.rows[media_type] = mine

    def test_lookup_resolves_the_item_before_the_tracking_table(self):
        """The tracking query filters by item id and returns only my row."""
        for media_type, row in self.rows.items():
            with self.subTest(media_type), CaptureQueriesContext(connection) as queries:
                found = list(
                    BasicMedia.objects.filter_media(
                        self.user,
                        "1",
                        media_type,
                        Sources.MANUAL.value,
                    ),
                )

            self.assertEqual([entry.pk for entry in found], [row.pk])
            lookup = queries.captured_queries[-1]["sql"]
            self.assertIn(f'"app_{media_type}"."item_id" IN (', lookup)

    def test_unknown_title_finds_nothing(self):
        """An id with no item row returns an empty result."""
        self.assertFalse(
            BasicMedia.objects.filter_media(
                self.user,
                "404",
                MediaTypes.GAME.value,
                Sources.MANUAL.value,
            ),
        )
