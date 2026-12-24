from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from app.helpers import collected_ids, collected_items
from app.models import CollectionEntry, Item, PlaybackProgress
from app.services.floppy_identity import identity_for_item, set_relationship


def item(media_id, kind="movie", **kwargs):
    return Item.objects.create(
        source="tmdb",
        media_id=media_id,
        media_type=kind,
        title=f"Title {media_id}",
        image="http://example.com/image.jpg",
        **kwargs,
    )


class CollectedIds(TestCase):
    """``collected_ids`` must answer exactly as ``collected_items`` does."""

    def test_matches_collected_items_for_direct_and_linked_ownership(self):
        users = get_user_model().objects
        admin = users.create_superuser(username="admin", password="x")
        owner = users.create_user(username="owner", password="x")
        other = users.create_user(username="other", password="x")
        items = [item(str(number)) for number in range(8)]
        identities = [identity_for_item(row) for row in items]
        for row in items:
            # Only a title in your own library can be linked.
            PlaybackProgress.objects.create(user=owner, item=row, position_seconds=1)
        # A shared link, a private link, a chain, and an unrelated owned row.
        set_relationship(admin, identities[0], identities[1], "link", shared=True)
        set_relationship(owner, identities[2], identities[3], "link")
        set_relationship(owner, identities[3], identities[4], "link")
        for row in (items[1], items[2], items[5]):
            CollectionEntry.objects.create(user=owner, item=row)
        CollectionEntry.objects.create(user=other, item=items[0])

        ids = [row.pk for row in items]
        for viewer in (owner, other):
            for asked in [ids, *[[pk] for pk in ids]]:
                with self.subTest(viewer=viewer.username, asked=asked):
                    self.assertEqual(
                        collected_ids(viewer, asked),
                        set(
                            collected_items(viewer)
                            .filter(pk__in=asked)
                            .values_list("pk", flat=True),
                        ),
                    )
        self.assertEqual(
            collected_ids(owner, ids),
            {row.pk for row in items[:6]},
        )


class CollectionPageCost(TestCase):
    """The collection list must not expand links across the whole collection."""

    def test_completeness_is_looked_up_from_the_page_rows(self):
        user = get_user_model().objects.create_user(username="u", password="x")
        show = item("show", "tv")
        episodes = [
            item("show", "episode", season_number=1, episode_number=number)
            for number in range(1, 4)
        ]
        item("show", "season", season_number=1)
        for row in (show, episodes[0]):
            CollectionEntry.objects.create(user=user, item=row)
        client = APIClient()
        client.force_authenticate(user)

        with CaptureQueriesContext(connection) as queries:
            response = client.get("/api/v1/collection/?item_media_type=tv")

        self.assertEqual(
            response.json()["results"][0]["completeness"],
            {"collected": 1, "total": 3, "is_partial": True},
        )
        # Peer expansion of the whole collection selects every owned item_id
        # inside a subquery. On a 118,000 row library that took seconds, once
        # per 500 episodes.
        whole_collection = (
            'IN (SELECT U0."item_id" AS "item_id" FROM "app_collectionentry"'
        )
        self.assertEqual(
            [q["sql"][:200] for q in queries if whole_collection in q["sql"]],
            [],
        )
