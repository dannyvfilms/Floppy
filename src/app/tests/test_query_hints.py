"""Shelf and feed queries seek by item and leave the heavy columns behind."""

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from app.library_query import executor
from app.library_query import filters as filter_registry
from app.models import Item, MediaTypes
from app.query_hints import off_index, off_index_int


class QueryHintTests(TestCase):
    """The hints filter the same rows as the plain columns."""

    def test_hinted_filters_match_the_same_rows(self):
        """Wrapping a column changes the plan, not the answer."""
        item = Item.objects.create(
            media_id="1",
            source="manual",
            media_type=MediaTypes.MOVIE.value,
            title="Title",
            image="",
        )
        found = Item.objects.alias(
            _kind=off_index("media_type"),
            _key=off_index_int("id"),
        ).filter(_kind=MediaTypes.MOVIE.value, _key=item.pk)

        self.assertEqual(list(found), [item])
        self.assertFalse(
            Item.objects.alias(_kind=off_index("media_type")).filter(_kind="tv"),
        )

    def test_unranked_columns_exist_and_follow_the_needs(self):
        """A renamed column fails here, and provider filters keep the blob."""
        names = {field.attname for field in Item._meta.concrete_fields}
        columns = executor._unranked_columns(set(), (MediaTypes.TV.value,))

        self.assertLessEqual(set(columns), names)
        self.assertIn("watch_providers", columns)
        self.assertNotIn(
            "provider_franchise_name",
            executor._unranked_columns(set(), (MediaTypes.GAME.value,)),
        )
        self.assertEqual(
            executor._unranked_columns(
                {filter_registry.NEEDS_WATCH_PROVIDERS},
                (MediaTypes.TV.value,),
            ),
            (),
        )


class ShelfScanTests(TestCase):
    """A ranking scan must not reload deferred columns row by row."""

    def test_shelf_queries_do_not_grow_with_the_library(self):
        """Twice the titles costs the same number of queries."""
        from app.library_query.executor import LibraryQueryExecutor
        from app.library_query.spec import FilterValues, LibraryQuery, SortSpec
        from app.models import Movie, Status

        user = get_user_model().objects.create_user(username="shelf")

        def add(start, count):
            items = Item.objects.bulk_create(
                [
                    Item(
                        media_id=str(number),
                        source="manual",
                        media_type=MediaTypes.MOVIE.value,
                        title=f"Title {number}",
                        image="",
                    )
                    for number in range(start, start + count)
                ],
            )
            Movie.objects.bulk_create(
                [
                    Movie(item=item, user=user, status=Status.IN_PROGRESS.value)
                    for item in items
                ],
            )

        def scan():
            query = LibraryQuery(
                media_types=(MediaTypes.MOVIE.value,),
                filters=FilterValues(statuses=(Status.IN_PROGRESS.value,)),
                sort=SortSpec(key="end_date", direction="desc"),
            )
            with CaptureQueriesContext(connection) as queries:
                ids = LibraryQueryExecutor(user, query).ranked_ids()
            return len(ids), len(queries)

        add(0, 3)
        _, small = scan()
        add(3, 12)
        total, large = scan()

        self.assertEqual(total, 15)
        self.assertEqual(small, large)


class MixedShelfRankingTests(TestCase):
    """Types ranked from SQL keep the order Python gave them."""

    def test_mixed_shelf_order_matches_python_ranking(self):
        """Movies from SQL sort among shows ranked in Python exactly as before."""
        import datetime
        from unittest import mock

        from app.library_query.executor import LibraryQueryExecutor
        from app.library_query.spec import FilterValues, LibraryQuery, SortSpec
        from app.models import TV, Movie, Status

        user = get_user_model().objects.create_user(username="mixed")

        def item(media_type, number):
            return Item.objects.create(
                media_id=f"{media_type}-{number}",
                source="manual",
                media_type=media_type,
                title=f"{media_type} {number}",
                image="",
            )

        def when(day):
            return datetime.datetime(2026, 1, day, tzinfo=datetime.UTC)

        for number, days in enumerate(((3,), (9, 2), ()), start=1):
            movie = item(MediaTypes.MOVIE.value, number)
            Movie.objects.bulk_create(
                [
                    Movie(
                        item=movie,
                        user=user,
                        status=Status.COMPLETED.value,
                        end_date=when(day) if day else None,
                    )
                    for day in (days or (None,))
                ],
            )
        TV.objects.bulk_create(
            [
                TV(
                    item=item(MediaTypes.TV.value, 1),
                    user=user,
                    status=Status.COMPLETED.value,
                ),
            ],
        )
        query = LibraryQuery(
            media_types=(MediaTypes.TV.value, MediaTypes.MOVIE.value),
            filters=FilterValues(statuses=(Status.COMPLETED.value,)),
            sort=SortSpec(key="end_date", direction="desc"),
        )

        executor_under_test = LibraryQueryExecutor(user, query)
        self.assertFalse(executor_under_test.uses_sql)
        self.assertIn(
            MediaTypes.MOVIE.value,
            executor_under_test._sql_values_by_type(),
        )
        fast = executor_under_test.ranked_ids()
        with mock.patch.object(
            LibraryQueryExecutor,
            "_sql_values_by_type",
            return_value={},
        ):
            slow = LibraryQueryExecutor(user, query).ranked_ids()

        self.assertEqual(fast, slow)
        self.assertEqual(len(fast), 4)

    def test_type_without_an_sql_value_stays_on_the_python_ranking(self):
        """A show beside an episode, sorted by progress, ranks without error."""
        from app.library_query.executor import LibraryQueryExecutor
        from app.library_query.spec import LibraryQuery, SortSpec

        user = get_user_model().objects.create_user(username="untyped")
        query = LibraryQuery(
            media_types=(MediaTypes.TV.value, MediaTypes.EPISODE.value),
            sort=SortSpec(key="progress", direction="desc"),
        )

        executor_under_test = LibraryQueryExecutor(user, query)

        self.assertNotIn(
            MediaTypes.EPISODE.value,
            executor_under_test._sql_values_by_type(),
        )
        self.assertEqual(executor_under_test.ranked_ids(), [])
