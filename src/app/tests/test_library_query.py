"""Self-tests for the shared library-query engine.

These pin the engine's own contract - the SQL path and the batched scan agree,
pages tile the full ordering without gaps or repeats, and the cost of a page
does not grow with the library - independent of any surface that uses it.
"""

from collections import Counter
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection, models
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from app.library_query import FilterValues, LibraryQuery, LibraryQueryExecutor, SortSpec
from app.library_query import executor as executor_module
from app.library_query.adapters import from_home_row_filters
from app.library_query.sorts import SORTS
from app.library_query.spec import STATUS_MATCH_ANY
from app.models import (
    TV,
    CollectionEntry,
    Episode,
    Game,
    Item,
    ItemTag,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
    Tag,
    Video,
)
from app.services.floppy_identity import identity_for_item, set_relationship
from app.title_sort import title_sort_key

MOVIE = MediaTypes.MOVIE.value
SQL_SORT_KEYS = [d.keys[0] for d in SORTS if d.sql is not None]


def _query(**kwargs):
    filters = kwargs.pop("filters", FilterValues())
    sort = kwargs.pop("sort", SortSpec())
    return LibraryQuery(media_types=(MOVIE,), filters=filters, sort=sort, **kwargs)


class LibraryQueryTestCase(TestCase):
    """Builds a small movie library with varied, partly tied, sort values."""

    def setUp(self):
        """Create a user and a movie library."""
        self.user = get_user_model().objects.create_user(username="lq", password="x")
        self.now = timezone.now()

    def make_movie(self, index, **overrides):
        """Create one movie item and its tracker row."""
        item = Item.objects.create(
            media_id=str(1000 + index),
            source=Sources.TMDB.value,
            media_type=MOVIE,
            title=overrides.pop("title", f"Movie {index % 7}"),
            image="https://example.com/i.jpg",
            release_datetime=overrides.pop(
                "release_datetime",
                None if index % 5 == 0 else self.now - timedelta(days=index),
            ),
            provider_rating=overrides.pop(
                "provider_rating",
                None if index % 4 == 0 else Decimal(index % 3),
            ),
            genres=overrides.pop("genres", ["Drama"] if index % 2 else ["Comedy"]),
        )
        movie = self.track(
            item,
            status=overrides.pop("status", Status.COMPLETED.value),
            score=overrides.pop("score", None if index % 3 == 0 else Decimal(index % 10)),
            start_date=self.now - timedelta(days=index % 6),
            end_date=self.now - timedelta(days=index % 4),
        )
        return item, movie

    def track(self, item, model=Movie, **fields):
        """Create a tracker row without the save signals' provider refresh."""
        return model.objects.bulk_create([model(item=item, user=self.user, **fields)])[0]

    def library(self, size, start=0):
        """Create ``size`` movies."""
        return [self.make_movie(index)[0] for index in range(start, start + size)]

    def run_query(self, query, offset=0, limit=100):
        """Return one page."""
        return LibraryQueryExecutor(self.user, query).page(offset, limit)


class LiveVisitShelfTests(LibraryQueryTestCase):
    """Home's In Progress shelf leaves out videos with nothing to resume."""

    def test_in_progress_shelf_skips_shorts_and_live_visits(self):
        """Every row stays in the library; Home hides just the brief visits."""
        rows = (
            ("live start", "live", 0, 0, "youtube"),
            ("replay at edge", "archive", 59566, 59566, "youtube"),
            ("replay partway", "archive", 4000, 1200, "youtube"),
            ("ordinary", "", 600, 0, "youtube"),
            ("added by hand", "live", 0, 0, ""),
            ("synced short", "short", 30, 0, "youtube"),
        )
        for name, kind, length, progress, source in rows:
            item = Item.objects.create(
                media_id=name, title=name, source=Sources.YOUTUBE.value,
                media_type=MediaTypes.VIDEO.value, video_format=kind,
            )
            self.track(item, Video, status=Status.IN_PROGRESS.value, length_seconds=length,
                       progress=progress, entry_source=source)

        def titles(filters):
            query = from_home_row_filters(
                self.user, filters, (MediaTypes.VIDEO.value,), sort_key="title", direction="asc",
            )
            return {item.title for item in self.run_query(query).items}

        self.assertEqual(
            titles({"status": [Status.IN_PROGRESS.value]}),
            {"replay partway", "ordinary", "added by hand"},
        )
        self.assertEqual(len(titles({"status": []})), 6)


class SqlAndScanAgreeTests(LibraryQueryTestCase):
    """Every SQL sort orders identically on the scan path."""

    def test_every_sql_sort_matches_the_scan_order(self):
        """SQL ORDER BY and the Python comparator agree, both directions."""
        self.library(30)
        for key in SQL_SORT_KEYS:
            for direction in ("asc", "desc"):
                with self.subTest(key=key, direction=direction):
                    query = _query(sort=SortSpec(key=key, direction=direction, seed=7))
                    executor = LibraryQueryExecutor(self.user, query)
                    sql_ids = [item.pk for item in executor.page(0, 100).items]
                    scan_ids = [row[-1] for row in executor._scan_ranked]
                    self.assertEqual(sql_ids, scan_ids)

    def test_pages_tile_the_full_order_without_gaps_or_repeats(self):
        """Consecutive pages concatenate to the full ordering."""
        self.library(23)
        for key in ("title", "score", "random"):
            with self.subTest(key=key):
                query = _query(sort=SortSpec(key=key, direction="desc", seed=3))
                full = [item.pk for item in self.run_query(query).items]
                paged = []
                for offset in range(0, 23, 5):
                    page = self.run_query(query, offset, 5)
                    self.assertEqual(page.total, 23)
                    paged.extend(item.pk for item in page.items)
                self.assertEqual(paged, full)
                self.assertEqual(len(set(paged)), 23)

    def test_random_order_is_fixed_per_seed(self):
        """The same seed repeats; another seed shuffles differently."""
        self.library(20)
        first = [i.pk for i in self.run_query(_query(sort=SortSpec("random", seed=1))).items]
        again = [i.pk for i in self.run_query(_query(sort=SortSpec("random", seed=1))).items]
        other = [i.pk for i in self.run_query(_query(sort=SortSpec("random", seed=2))).items]
        self.assertEqual(first, again)
        self.assertNotEqual(first, other)


class LastWatchedSortTests(LibraryQueryTestCase):
    """Last watched means recent activity, not only a completion date."""

    def setUp(self):
        """Create one old completion and one recently played entry."""
        super().setUp()
        completed_item = Item.objects.create(
            media_id="last-watched-completed",
            source=Sources.TMDB.value,
            media_type=MOVIE,
            title="Finished Long Ago",
            image="https://example.com/i.jpg",
        )
        self.completed = self.track(
            completed_item,
            status=Status.COMPLETED.value,
            end_date=self.now - timedelta(days=10),
            progressed_at=self.now - timedelta(days=10),
        )
        active_item = Item.objects.create(
            media_id="last-watched-active",
            source=Sources.TMDB.value,
            media_type=MOVIE,
            title="Playing Now",
            image="https://example.com/i.jpg",
        )
        self.active = self.track(
            active_item,
            status=Status.IN_PROGRESS.value,
            end_date=None,
            progressed_at=self.now,
        )

    def test_last_watched_orders_in_progress_by_progressed_at(self):
        """A recently played in-progress item sorts above an older completion."""
        items = self.run_query(
            _query(sort=SortSpec("last_watched", "desc")),
        ).items
        self.assertEqual(
            [item.pk for item in items],
            [self.active.item_id, self.completed.item_id],
        )

    def test_unplayed_planning_entry_has_no_last_watched_value(self):
        """A just-added planned entry was never played (#1797).

        Its progress time is its creation time, so it sorts after an entry
        actually in progress, in both directions, on the SQL and scan paths.
        """
        planned_item = Item.objects.create(
            media_id="last-watched-planned",
            source=Sources.TMDB.value,
            media_type=MOVIE,
            title="Added To Planning Today",
            image="https://example.com/i.jpg",
        )
        planned = self.track(
            planned_item,
            status=Status.PLANNING.value,
            end_date=None,
            progressed_at=self.now,
        )
        for direction in ("desc", "asc"):
            with self.subTest(direction=direction):
                executor = LibraryQueryExecutor(
                    self.user,
                    _query(sort=SortSpec("last_watched", direction)),
                )
                sql_ids = [item.pk for item in executor.page(0, 100).items]
                scan_ids = [row[-1] for row in executor._scan_ranked]
                self.assertEqual(sql_ids, scan_ids)
                self.assertEqual(sql_ids[-1], planned_item.pk)

    def test_duplicate_rows_use_the_latest_activity(self):
        """An in-progress row wins over an older completed row for one item."""
        item = Item.objects.create(
            media_id="last-watched-repeated",
            source=Sources.TMDB.value,
            media_type=MOVIE,
            title="Watched Again",
            image="https://example.com/i.jpg",
        )
        self.track(
            item,
            status=Status.COMPLETED.value,
            end_date=self.now - timedelta(days=20),
            progressed_at=self.now - timedelta(days=20),
        )
        self.track(
            item,
            status=Status.IN_PROGRESS.value,
            end_date=None,
            progressed_at=self.now + timedelta(days=1),
        )

        items = self.run_query(
            _query(sort=SortSpec("last_watched", "desc")),
        ).items
        self.assertEqual(items[0].pk, item.pk)

    def _undated_completed(self):
        item = Item.objects.create(
            media_id="last-watched-undated",
            source=Sources.TMDB.value,
            media_type=MOVIE,
            title="Logged Today Without Date",
            image="https://example.com/i.jpg",
        )
        self.track(
            item,
            status=Status.COMPLETED.value,
            end_date=None,
            progressed_at=self.now,
        )
        return item

    def test_undated_completion_does_not_count_as_recent(self):
        """A completed item with no watch date sorts last, not first."""
        undated = self._undated_completed()
        for direction in ("desc", "asc"):
            with self.subTest(direction=direction):
                ids = [
                    item.pk
                    for item in self.run_query(
                        _query(sort=SortSpec("last_watched", direction)),
                    ).items
                ]
                self.assertEqual(ids[-1], undated.pk)
        newest_first = [
            item.pk
            for item in self.run_query(
                _query(sort=SortSpec("last_watched", "desc")),
            ).items
        ]
        self.assertEqual(
            newest_first,
            [self.active.item_id, self.completed.item_id, undated.pk],
        )

    def test_later_edit_does_not_change_the_order(self):
        """Touching a row after its watch does not move it."""
        older = self.track(
            Item.objects.create(
                media_id="last-watched-edited",
                source=Sources.TMDB.value,
                media_type=MOVIE,
                title="Edited Later",
                image="https://example.com/i.jpg",
            ),
            status=Status.COMPLETED.value,
            end_date=self.now - timedelta(days=30),
            progressed_at=self.now - timedelta(days=30),
        )
        Movie.objects.filter(pk=older.pk).update(score=9)
        ids = [
            item.pk
            for item in self.run_query(
                _query(sort=SortSpec("last_watched", "desc")),
            ).items
        ]
        self.assertEqual(ids[-1], older.item_id)

    def test_end_date_stays_a_completion_sort(self):
        """Custom lists keep the literal end date ordering."""
        items = self.run_query(
            _query(sort=SortSpec("end_date", "desc")),
        ).items
        self.assertEqual(items[0].pk, self.completed.item_id)


class DateAddedSortTests(LibraryQueryTestCase):
    """Date added is when the item was first tracked, not its latest row."""

    def test_rewatch_does_not_make_an_old_item_look_new(self):
        """A later tracker row must not move an item to the top of Date Added."""
        old_item, old_row = self.make_movie(0)
        Movie.objects.filter(pk=old_row.pk).update(
            created_at=self.now - timedelta(days=30),
        )
        rewatch = self.track(old_item, status=Status.COMPLETED.value)
        Movie.objects.filter(pk=rewatch.pk).update(created_at=self.now)
        new_item, new_row = self.make_movie(1)
        Movie.objects.filter(pk=new_row.pk).update(
            created_at=self.now - timedelta(days=1),
        )

        ids = [
            item.pk
            for item in self.run_query(
                _query(sort=SortSpec("date_added", "desc")),
            ).items
        ]
        self.assertEqual(ids, [new_item.pk, old_item.pk])


class UpdatedSortTests(LibraryQueryTestCase):
    """Updated reads progressed_at off the newest row, in SQL and on a scan."""

    def _item(self, key):
        return Item.objects.create(
            media_id=f"updated-{key}",
            source=Sources.TMDB.value,
            media_type=MOVIE,
            title=f"Updated {key}",
            image="https://example.com/i.jpg",
        )

    def _row(self, item, *, created, progressed):
        row = self.track(item, status=Status.COMPLETED.value)
        Movie.objects.filter(pk=row.pk).update(
            created_at=self.now - timedelta(days=created),
            progressed_at=self.now - timedelta(days=progressed),
        )
        return row

    def _orders(self, direction):
        executor = LibraryQueryExecutor(
            self.user, _query(sort=SortSpec("updated", direction)),
        )
        page = executor.page(0, 100)
        return page, [item.pk for item in page.items], [row[-1] for row in executor._scan_ranked]

    def test_newest_row_wins_over_the_latest_progress(self):
        """Repeat rows: the newest row's value counts, not the maximum."""
        # The older row has the most recent progress; the newest row does not.
        repeated = self._item("repeated")
        self._row(repeated, created=30, progressed=1)
        self._row(repeated, created=2, progressed=20)
        self._row(repeated, created=10, progressed=5)
        middle = self._item("middle")
        self._row(middle, created=3, progressed=10)
        # Two rows created together: the higher id is the newest.
        tied = self._item("tied")
        first = self._row(tied, created=4, progressed=2)
        second = self._row(tied, created=4, progressed=15)
        self.assertGreater(second.pk, first.pk)
        self.library(6)

        for direction in ("desc", "asc"):
            with self.subTest(direction=direction):
                page, sql_ids, scan_ids = self._orders(direction)
                self.assertTrue(page.used_sql)
                self.assertEqual(sql_ids, scan_ids)
                ours = [pk for pk in sql_ids if pk in {repeated.pk, middle.pk, tied.pk}]
                expected = [middle.pk, tied.pk, repeated.pk]
                self.assertEqual(ours, expected if direction == "desc" else expected[::-1])

    def test_tracked_podcast_show_has_no_value(self):
        """A show tracker replaces the podcast row, and it has no progressed_at."""
        from app.models import Podcast, PodcastShow, PodcastShowTracker

        podcast = MediaTypes.PODCAST.value
        for index in range(4):
            item = Item.objects.create(
                media_id=f"pod-{index}",
                source=Sources.POCKETCASTS.value,
                media_type=podcast,
                title=f"Podcast {index}",
                image="https://example.com/i.jpg",
            )
            row = self.track(item, model=Podcast, status=Status.IN_PROGRESS.value)
            Podcast.objects.filter(pk=row.pk).update(progressed_at=self.now - timedelta(days=index))
        show = PodcastShow.objects.create(
            podcast_uuid="pod-1", source=Sources.POCKETCASTS.value, title="Show", image="/c.jpg",
        )
        PodcastShowTracker.objects.create(user=self.user, show=show)
        for include_shows in (False, True):
            for direction in ("desc", "asc"):
                with self.subTest(include_shows=include_shows, direction=direction):
                    query = LibraryQuery(
                        media_types=(podcast,),
                        sort=SortSpec("updated", direction),
                        include_podcast_shows=include_shows,
                    )
                    executor = LibraryQueryExecutor(self.user, query)
                    page = executor.page(0, 100)
                    self.assertTrue(page.used_sql)
                    sql_ids = [item.pk for item in page.items]
                    self.assertEqual(sql_ids, [row[-1] for row in executor._scan_ranked])
                    self.assertEqual(
                        Item.objects.get(pk=sql_ids[-1]).media_id, "pod-1",
                    )

    def test_shows_scan_and_agree(self):
        """TV derives progressed_at from episodes, so it stays on the scan path."""
        query = LibraryQuery(
            media_types=(MediaTypes.TV.value,), sort=SortSpec("updated", "desc"),
        )
        self.assertFalse(LibraryQueryExecutor(self.user, query).uses_sql)


class StatusSemanticsTests(LibraryQueryTestCase):
    """``latest`` follows the newest row; ``any`` accepts any row."""

    def setUp(self):
        """Create an item completed once, then re-watched and dropped."""
        super().setUp()
        self.item, first = self.make_movie(1, status=Status.COMPLETED.value)
        Movie.objects.filter(pk=first.pk).update(end_date=self.now - timedelta(days=30))
        self.track(self.item, status=Status.DROPPED.value, end_date=self.now)

    def ids(self, **filter_kwargs):
        """Return matching ids."""
        query = _query(filters=FilterValues(**filter_kwargs))
        return LibraryQueryExecutor(self.user, query).ids()

    def test_latest_uses_the_newest_row(self):
        """The item's status is Dropped now."""
        self.assertEqual(self.ids(statuses=(Status.DROPPED.value,)), {self.item.pk})
        self.assertEqual(self.ids(statuses=(Status.COMPLETED.value,)), set())

    def test_any_accepts_an_older_row(self):
        """Smart lists saved before the engine match any row."""
        self.assertEqual(
            self.ids(statuses=(Status.COMPLETED.value,), status_match=STATUS_MATCH_ANY),
            {self.item.pk},
        )

    def test_statusless_rows_are_not_in_all(self):
        """An imported rating with no status only appears with "no status"."""
        rated_only = Item.objects.create(
            media_id="9", source=Sources.TMDB.value, media_type=MOVIE, title="Rated",
            image="https://example.com/i.jpg",
        )
        self.track(rated_only, status=None, score=7)
        self.assertNotIn(rated_only.pk, self.ids())
        self.assertEqual(self.ids(include_no_status=True), {rated_only.pk})
        self.assertIn(
            rated_only.pk,
            self.ids(statuses=(Status.DROPPED.value,), include_no_status=True),
        )


class FilterSemanticsTests(LibraryQueryTestCase):
    """Representative filters from each evaluation form."""

    def ids(self, **kwargs):
        """Return matching ids."""
        return LibraryQueryExecutor(self.user, _query(**kwargs)).ids()

    def test_rating_uses_the_latest_scored_row(self):
        """A later unscored rewatch keeps the earlier score."""
        item, movie = self.make_movie(1, score=Decimal(8))
        self.track(item, status=Status.COMPLETED.value)
        unrated, _ = self.make_movie(3, score=None)
        self.assertIn(item.pk, self.ids(filters=FilterValues(rating="rated")))
        self.assertIn(unrated.pk, self.ids(filters=FilterValues(rating="not_rated")))
        self.assertEqual(
            self.ids(filters=FilterValues(rating_min="7.5", rating_max="9")),
            {item.pk},
        )

    def test_tags_modes(self):
        """Tag modes and, or and not match names case-insensitively."""
        a, _ = self.make_movie(1)
        b, _ = self.make_movie(2)
        c, _ = self.make_movie(3)
        red = Tag.objects.create(user=self.user, name="Red")
        blue = Tag.objects.create(user=self.user, name="Blue")
        ItemTag.objects.create(tag=red, item=a)
        ItemTag.objects.create(tag=blue, item=a)
        ItemTag.objects.create(tag=red, item=b)
        tags = ("red", "BLUE")
        self.assertEqual(self.ids(filters=FilterValues(tags=tags, tag_mode="and")), {a.pk})
        self.assertEqual(
            self.ids(filters=FilterValues(tags=tags, tag_mode="or")),
            {a.pk, b.pk},
        )
        self.assertEqual(self.ids(filters=FilterValues(tags=tags, tag_mode="not")), {c.pk})

    def test_genre_matches_case_insensitively(self):
        """JSON-array filters compile to SQL."""
        drama, _ = self.make_movie(1, genres=["Drama"])
        self.make_movie(2, genres=["Comedy"])
        self.assertEqual(self.ids(filters=FilterValues(genres=("drama",))), {drama.pk})

    def test_collected_platform_overrides_item_platforms(self):
        """A collected copy's platform wins over the provider's list, for every type."""
        item, _ = self.make_movie(1)
        Item.objects.filter(pk=item.pk).update(platforms=["Blu-ray"])
        other, _ = self.make_movie(2)
        Item.objects.filter(pk=other.pk).update(platforms=["Blu-ray"])
        CollectionEntry.objects.create(user=self.user, item=item, resolution="4K UHD")
        self.assertEqual(
            self.ids(filters=FilterValues(platforms=("blu-ray",))),
            {other.pk},
        )
        self.assertEqual(
            self.ids(filters=FilterValues(platforms=("4k uhd",))),
            {item.pk},
        )

    def test_collection_only_items_join_only_when_allowed(self):
        """Untracked collected items appear unless a status or rating is asked for."""
        tracked, _ = self.make_movie(1)
        untracked = Item.objects.create(
            media_id="77", source=Sources.TMDB.value, media_type=MOVIE, title="Shelf",
            image="https://example.com/i.jpg",
        )
        CollectionEntry.objects.create(user=self.user, item=untracked)
        self.assertEqual(
            self.ids(include_collection_only=True, filters=FilterValues(include_no_status=True)),
            {untracked.pk},
        )
        self.assertEqual(
            self.ids(
                include_collection_only=True,
                filters=FilterValues(
                    statuses=(Status.COMPLETED.value,),
                    include_no_status=True,
                ),
            ),
            {tracked.pk, untracked.pk},
        )
        self.assertEqual(
            self.ids(
                include_collection_only=True,
                filters=FilterValues(statuses=(Status.COMPLETED.value,)),
            ),
            {tracked.pk},
        )

    def test_author_predicate_uses_the_scan_path(self):
        """A Python-only filter narrows correctly and pages from the scan."""
        items = self.library(6)
        Item.objects.filter(pk=items[2].pk).update(authors=[{"name": "Le Guin"}])
        executor = LibraryQueryExecutor(self.user, _query(filters=FilterValues(author="le guin")))
        page = executor.page(0, 10)
        self.assertFalse(page.used_sql)
        self.assertEqual([item.pk for item in page.items], [items[2].pk])
        self.assertEqual(page.total, 1)

    def test_union_lists_bypass_filters(self):
        """The smart-list ``list`` rule adds members whatever the filters say."""
        from lists.models import CustomList, CustomListItem

        item, _ = self.make_movie(1, genres=["Comedy"])
        pinned, _ = self.make_movie(2, genres=["Horror"])
        linked = CustomList.objects.create(owner=self.user, name="Linked")
        CustomListItem.objects.create(custom_list=linked, item=pinned)
        self.assertEqual(
            self.ids(filters=FilterValues(genres=("comedy",)), union_list_ids=(linked.pk,)),
            {item.pk, pinned.pk},
        )


class CrossProviderAliasTests(LibraryQueryTestCase):
    def link(self, first, second):
        set_relationship(self.user, identity_for_item(first), identity_for_item(second), "link")

    def test_legacy_external_ids_do_not_hide_an_item(self):
        tvdb = Item.objects.create(media_id="555", source=Sources.TVDB.value,
                                   media_type=MediaTypes.TV.value, title="Show")
        tmdb = Item.objects.create(media_id="42", source=Sources.TMDB.value,
                                   media_type=MediaTypes.TV.value, title="Show",
                                   provider_external_ids={"tvdb_id": "555"})
        for item in (tvdb, tmdb):
            self.track(item, model=TV, status=Status.IN_PROGRESS.value)
        query = LibraryQuery(media_types=(MediaTypes.TV.value,))
        self.assertEqual(self.run_query(query).total, 2)
        self.link(tmdb, tvdb)
        engine = LibraryQueryExecutor(self.user, query)
        self.assertEqual(engine.ids(), {tmdb.pk, tvdb.pk})
        self.assertEqual(engine.count(), 1)

    def test_pages_filter_then_rank_linked_rows_in_viewer_order(self):
        left, _ = self.make_movie(1, title="Twin", score=4)
        right, _ = self.make_movie(2, title="Twin", score=9)
        tied, _ = self.make_movie(3, title="Twin", score=9)
        self.link(left, right)
        for direction, first in (("asc", left), ("desc", tied)):
            query = _query(sort=SortSpec("score", direction))
            engine = LibraryQueryExecutor(self.user, query)
            expected = [left.pk, tied.pk] if direction == "asc" else [tied.pk, right.pk]
            self.assertEqual(engine.ranked_ids(), expected)
            self.assertEqual([row[-1] for row in engine._scan_ranked], expected)
            self.assertEqual(engine.page(0, 1).items, [first])
            self.assertEqual(engine.page(1, 1).items[0].pk, expected[1])
            self.assertEqual(engine.page(2, 1).items, [])
            self.assertEqual(engine.count(), 2)
            self.assertEqual(engine.bulk_item_ids(), sorted(expected))
        for direction, chosen in (("asc", left), ("desc", right)):
            engine = LibraryQueryExecutor(self.user, _query(sort=SortSpec("runtime", direction)))
            winners = [left.pk, tied.pk] if direction == "asc" else [tied.pk, right.pk]
            self.assertFalse(engine.uses_sql)
            self.assertEqual(engine.ranked_ids(), winners)
            self.assertEqual(engine.page(1, 1).items[0].pk, winners[1])
            self.assertIn(chosen.pk, engine.bulk_item_ids())
        filtered = LibraryQueryExecutor(self.user, _query(filters=FilterValues(rating_max="5")))
        self.assertEqual(filtered.ranked_ids(), [left.pk])
        self.assertEqual(filtered.bulk_item_ids(separate=True), [left.pk])
        second = get_user_model().objects.create_user(username="other")
        Movie.objects.bulk_create([Movie(user=second, item=item, status=Status.PLANNING) for item in (left, right)])
        self.assertEqual(LibraryQueryExecutor(second, _query()).count(), 2)

    def test_linked_progress_and_last_watch_choose_the_requested_entry(self):
        left, original = self.make_movie(1)
        right, single = self.make_movie(2)
        Movie.objects.filter(pk=original.pk).update(end_date=self.now - timedelta(days=10))
        self.track(left, status=Status.COMPLETED.value, end_date=self.now - timedelta(days=5))
        Movie.objects.filter(pk=single.pk).update(end_date=self.now)
        self.link(left, right)
        for key, ascending, descending in (("progress", right, left), ("last_watched", left, right)):
            for direction, winner in (("asc", ascending), ("desc", descending)):
                engine = LibraryQueryExecutor(self.user, _query(sort=SortSpec(key, direction)))
                self.assertEqual(engine.page(0, 1).items, [winner])
                self.assertEqual(engine.bulk_item_ids(), [winner.pk])
                self.assertEqual(engine.bulk_item_ids(separate=True), sorted([left.pk, right.pk]))

    def test_combined_filters_require_one_matching_tracker(self):
        item, movie = self.make_movie(1, score=9, status=Status.COMPLETED.value)
        Movie.objects.filter(pk=movie.pk).update(created_at=self.now - timedelta(days=30))
        self.track(item, score=None, status=Status.PLANNING.value)
        filters = FilterValues(statuses=(Status.PLANNING.value,), rating_min="8",
                               date_added_from=self.now.date().isoformat())
        engine = LibraryQueryExecutor(self.user, _query(filters=filters))
        self.assertEqual(engine.ranked_ids(), [])
        self.assertEqual(engine.bulk_item_ids(separate=True), [])


class PageCostTests(LibraryQueryTestCase):
    """A page costs the same however large the library is."""

    def _queries_for_page(self, query):
        with CaptureQueriesContext(connection) as ctx:
            LibraryQueryExecutor(self.user, query).page(0, 10)
        return ctx.captured_queries

    def test_sql_path_query_count_does_not_scale(self):
        """Filtering, ordering, COUNT and LIMIT all run in the database."""
        query = _query(
            filters=FilterValues(statuses=(Status.COMPLETED.value,), genres=("drama",)),
            sort=SortSpec("score", "desc"),
        )
        self.library(12)
        small = self._queries_for_page(query)
        self.library(120, start=12)
        big = self._queries_for_page(query)
        self.assertEqual(len(small), len(big))
        self.assertTrue(any("LIMIT 10" in q["sql"] for q in big))

    def test_scan_path_hydrates_only_batches_and_the_page(self):
        """Tracker rows are loaded per batch, never for the whole library at once."""
        self.library(60)
        seen_batch_sizes = []
        original = executor_module._attach_media

        def spy(user, batch, needs, **kwargs):
            seen_batch_sizes.append(len(batch))
            return original(user, batch, needs, **kwargs)

        query = _query(sort=SortSpec("runtime", "asc"))
        with mock.patch.object(executor_module, "_attach_media", spy):
            page = LibraryQueryExecutor(self.user, query, batch_size=16).page(0, 10)
        self.assertFalse(page.used_sql)
        self.assertEqual(page.total, 60)
        self.assertEqual(len(page.items), 10)
        self.assertTrue(seen_batch_sizes)
        self.assertLessEqual(max(seen_batch_sizes), 16)

    def test_a_sort_that_reads_only_the_item_loads_no_tracker(self):
        """Time to beat and author scan the candidate items alone."""
        self.library(60)
        for key in ("time_to_beat", "author"):
            with self.subTest(sort=key), mock.patch.object(
                executor_module, "_attach_media", side_effect=AssertionError(key),
            ):
                page = LibraryQueryExecutor(
                    self.user, _query(sort=SortSpec(key, "asc")), batch_size=16,
                ).page(0, 10)
                self.assertFalse(page.used_sql)
                self.assertEqual(page.total, 60)


class ItemOnlySortPageTests(TestCase):
    """Ordering games by time to beat hydrates one page of trackers."""

    def test_time_to_beat_builds_trackers_for_the_page_only(self):
        """The scan reads game items; Game rows are built for the cards."""
        user = get_user_model().objects.create_user(username="ttb", password="x")
        items = Item.objects.bulk_create(
            Item(
                media_id=str(5000 + index),
                source=Sources.IGDB.value,
                media_type=MediaTypes.GAME.value,
                title=f"Game {index}",
                image="https://example.com/i.jpg",
                provider_game_lengths={"igdb": {"summary": {"normally_seconds": index * 600}}} if index % 3 else {},
            )
            for index in range(90)
        )
        Game.objects.bulk_create(
            Game(item=item, user=user, status=Status.COMPLETED.value) for item in items
        )
        self.client.force_login(user)
        built = Counter()
        original = models.Model.from_db.__func__

        def from_db(cls, db, field_names, values):
            built[cls.__name__] += 1
            return original(cls, db, field_names, values)

        with mock.patch.object(models.Model, "from_db", classmethod(from_db)):
            response = self.client.get("/medialist/game?sort=time_to_beat&direction=asc&status=All")
        page = response.context["media_list"]
        self.assertEqual(page.paginator.count, 90)
        self.assertLessEqual(built["Game"], len(page.object_list))


class MovieRowOrderTests(LibraryQueryTestCase):
    """Runtime and time watched rank movies from their columns, as from models."""

    def setUp(self):
        """Movies with every kind of runtime and repeat viewing."""
        super().setUp()
        runtimes = [(95, ""), (None, "1h 30m"), (999998, "2h"), (999999, ""), (None, ""), (0, "45min"), (120, "")]
        for index in range(42):
            item, _movie = self.make_movie(index)
            minutes, text = runtimes[index % len(runtimes)]
            Item.objects.filter(pk=item.pk).update(runtime_minutes=minutes, runtime=text)
            Movie.objects.filter(item=item).update(progress=index % 3)
            for repeat in range(index % 4):
                self.track(
                    item,
                    status=Status.COMPLETED.value if repeat % 2 else Status.IN_PROGRESS.value,
                    progress=repeat,
                    end_date=self.now - timedelta(days=repeat) if repeat % 3 else None,
                )

    def test_light_rows_order_like_hydrated_movies(self):
        """Both directions agree, and the light path builds no Movie model."""
        attach = executor_module._attach_media

        def hydrated(user, batch, needs, **kwargs):
            kwargs.pop("light_movies", None)
            return attach(user, batch, needs, **kwargs)

        orders = set()
        for key in ("runtime", "time_watched"):
            query = _query(sort=SortSpec(key, "asc"))
            built = Counter()
            original = models.Model.from_db.__func__

            def from_db(cls, db, field_names, values, built=built, original=original):
                built[cls.__name__] += 1
                return original(cls, db, field_names, values)

            with self.subTest(sort=key):
                with mock.patch.object(models.Model, "from_db", classmethod(from_db)):
                    light = LibraryQueryExecutor(self.user, query).ranked_ids_both_directions()
                with mock.patch.object(executor_module, "_attach_media", hydrated):
                    reference = LibraryQueryExecutor(self.user, query).ranked_ids_both_directions()
                self.assertEqual(light, reference)
                self.assertEqual(set(built), {"Item"})
                orders.add(tuple(light["asc"]))
        # The two sorts differ, so the fixture exercises the play count.
        self.assertEqual(len(orders), 2)

    def test_list_page_builds_movies_for_its_cards_only(self):
        """The media list ordered by runtime hydrates one page of trackers."""
        self.library(200, start=42)
        self.client.force_login(self.user)
        for key in ("runtime", "time_watched"):
            built = Counter()
            original = models.Model.from_db.__func__

            def from_db(cls, db, field_names, values, built=built, original=original):
                built[cls.__name__] += 1
                return original(cls, db, field_names, values)

            with mock.patch.object(models.Model, "from_db", classmethod(from_db)):
                response = self.client.get(f"/medialist/movie?sort={key}&direction=asc&status=All")
            page = response.context["media_list"]
            with self.subTest(sort=key):
                self.assertEqual(page.paginator.count, 242)
                # The cards' rows and repeat viewings, not the library's.
                self.assertLess(built["Movie"], Movie.objects.count() // 2)


class LargeTvBatchTests(LibraryQueryTestCase):
    """A batch with over 1000 episodes loads on SQLite (#1450)."""

    def test_tv_batch_with_over_a_thousand_episode_items_loads(self):
        """Django 5.2 turns a forward-FK prefetch into an OR chain SQLite caps at depth 1000."""
        shows, seasons_per_show = 4, 300
        tv_items = Item.objects.bulk_create(
            Item(media_id=str(n), source=Sources.TMDB.value, media_type=MediaTypes.TV.value, title=f"Show {n}", image="x")
            for n in range(shows)
        )
        tvs = TV.objects.bulk_create(
            TV(item=item, user=self.user, status=Status.IN_PROGRESS.value) for item in tv_items
        )
        season_items = Item.objects.bulk_create(
            Item(media_id=str(n), source=Sources.TMDB.value, media_type=MediaTypes.SEASON.value, season_number=number, title=f"Show {n}", image="x")
            for n in range(shows)
            for number in range(1, seasons_per_show + 1)
        )
        season_rows = Season.objects.bulk_create(
            Season(item=item, related_tv=tvs[index // seasons_per_show], user=self.user, status=Status.IN_PROGRESS.value)
            for index, item in enumerate(season_items)
        )
        episode_items = Item.objects.bulk_create(
            Item(media_id=str(item.media_id), source=Sources.TMDB.value, media_type=MediaTypes.EPISODE.value, season_number=item.season_number, episode_number=1, title=item.title, image="x")
            for item in season_items
        )
        Episode.objects.bulk_create(
            Episode(item=item, related_season=season) for item, season in zip(episode_items, season_rows)
        )
        # Episode.item is nullable: such a row must not break the batch.
        Episode.objects.bulk_create([Episode(item=None, related_season=season_rows[0])])

        batch = [executor_module.Candidate(item) for item in tv_items]
        executor_module._attach_media(self.user, batch, {executor_module.filter_registry.NEEDS_MEDIA})

        self.assertTrue(all(candidate.media is not None for candidate in batch))
        episodes = [
            episode
            for candidate in batch
            for season in candidate.media.seasons.all()
            for episode in season.episodes.all()
        ]
        with_items = [episode for episode in episodes if episode.item_id]
        self.assertEqual(len(with_items), shows * seasons_per_show)
        self.assertEqual(len(episodes), len(with_items) + 1)
        with self.assertNumQueries(0):
            self.assertTrue(all(episode.item.episode_number == 1 for episode in with_items))


class SeasonScanShowBlobTests(LibraryQueryTestCase):
    """A season scan leaves each show's provider blob in the database."""

    def test_season_rows_do_not_decode_their_shows_provider_blob(self):
        """Every season row joins its show; the show's watch providers stay unread."""
        from django.db import models

        from app.library_query import filters as filter_registry

        blob = {
            f"R{region:03d}": {"flatrate": [{"provider_name": f"P{region}-{k}"} for k in range(16)]}
            for region in range(96)
        }
        show = Item.objects.create(
            media_id="77", source=Sources.TMDB.value, media_type=MediaTypes.TV.value,
            title="Wide Show", image="x", watch_providers=blob,
        )
        tv = TV.objects.create(item=show, user=self.user, status=Status.COMPLETED.value)
        season_items = [
            Item.objects.create(
                media_id="77", source=Sources.TMDB.value, media_type=MediaTypes.SEASON.value,
                season_number=number, title="Wide Show", image="x",
            )
            for number in (1, 2, 3)
        ]
        seasons = Season.objects.bulk_create(
            Season(item=item, related_tv=tv, user=self.user, status=Status.COMPLETED.value)
            for item in season_items
        )
        for season in seasons:
            episode = Item.objects.create(
                media_id="77", source=Sources.TMDB.value, media_type=MediaTypes.EPISODE.value,
                season_number=season.item.season_number, episode_number=1, title="Wide Show", image="x",
                # The provider is unreachable in tests, so the season's episode
                # count comes from its released episodes.
                release_datetime=self.now - timedelta(days=30),
            )
            Episode.objects.create(item=episode, related_season=season, status=Status.COMPLETED.value, end_date=self.now)

        decoded = []
        original = models.JSONField.from_db_value

        def counting(field, value, expression, conn):
            if isinstance(value, (str, bytes)):
                decoded.append(len(value))
            return original(field, value, expression, conn)

        batch = [executor_module.Candidate(item) for item in season_items]
        with mock.patch.object(models.JSONField, "from_db_value", counting):
            executor_module._attach_media(
                self.user, batch, {filter_registry.NEEDS_MEDIA, filter_registry.NEEDS_MAX_PROGRESS},
            )

        self.assertGreater(len(str(blob)), 40_000)
        self.assertLess(sum(decoded), 10_000)
        for candidate in batch:
            show_item = candidate.media.related_tv.item
            self.assertIn("watch_providers", show_item.get_deferred_fields())
            self.assertEqual(show_item.title, "Wide Show")
            self.assertEqual(candidate.media.max_progress, 1)
            self.assertEqual(
                filter_registry.season_effective_status(candidate.media), Status.COMPLETED.value,
            )


class TitleSortIgnoresLeadingArticleTests(LibraryQueryTestCase):
    """A title sort orders "The Bear" under B; the displayed title is untouched."""

    TITLES = ("The Bear", "Andor", "A Few Good Men", "An Education", "Therapy", "Blade")

    def test_title_sort_skips_a_leading_article_in_sql_and_scan(self):
        """Both paths agree; "Therapy" and "Andor" keep their own letter."""
        for index, title in enumerate(self.TITLES, start=1):
            self.make_movie(index, title=title)
        ascending = [
            "Andor",
            "The Bear",
            "Blade",
            "An Education",
            "A Few Good Men",
            "Therapy",
        ]
        for direction, titles in (("asc", ascending), ("desc", ascending[::-1])):
            with self.subTest(direction=direction):
                executor = LibraryQueryExecutor(
                    self.user, _query(sort=SortSpec("title", direction))
                )
                page = executor.page(0, 100).items
                self.assertEqual([item.title for item in page], titles)
                scan = {row[-1]: row[1] for row in executor._scan_ranked}
                self.assertEqual(
                    [scan[item.pk] for item in page],
                    [title_sort_key(title) for title in titles],
                )


class ActivityOrReleaseTests(LibraryQueryTestCase):
    """Activity & Releases: the later of last activity and latest eligible release."""

    def _days_ago(self, days):
        return self.now - timedelta(days=days)

    def _movie(self, title, *, release=None, status=Status.COMPLETED.value,
               end=None, progressed=None):
        item = Item.objects.create(
            media_id=f"aor-{title}",
            source=Sources.TMDB.value,
            media_type=MOVIE,
            title=title,
            image="https://example.com/i.jpg",
            release_datetime=release,
        )
        row = self.track(item, status=status, end_date=end)
        if progressed is not None:
            Movie.objects.filter(pk=row.pk).update(progressed_at=progressed)
            row.refresh_from_db()
        return item, row

    def _order(self, media_types=(MOVIE,), direction="desc"):
        executor = LibraryQueryExecutor(
            self.user,
            LibraryQuery(
                media_types=media_types,
                filters=FilterValues(),
                sort=SortSpec("activity_or_release", direction),
            ),
        )
        page = executor.page(0, 100)
        return page, [item.title for item in page.items]

    def test_movies_rank_by_the_later_of_activity_and_release(self):
        """New release beats older activity; newer activity beats older release."""
        self._movie("Fresh Progress", release=self._days_ago(60),
                    status=Status.IN_PROGRESS.value, progressed=self._days_ago(1))
        self._movie("New Release", release=self._days_ago(2), end=self._days_ago(20))
        self._movie("Steady Watch", release=self._days_ago(60), end=self._days_ago(3))
        # Completed with no watch date: logging time is not activity, so the
        # release date carries it.
        self._movie("Done Undated", release=self._days_ago(4),
                    progressed=self._days_ago(1))
        self._movie("Planned Release", release=self._days_ago(5),
                    status=Status.PLANNING.value, progressed=self._days_ago(90))
        self._movie("Future Dated", release=self.now + timedelta(days=10),
                    end=self._days_ago(10))
        # Completed undated with a future release: neither side counts.
        self._movie("Future Only", release=self.now + timedelta(days=10),
                    progressed=self._days_ago(50))

        page, titles = self._order(direction="desc")
        self.assertTrue(page.used_sql)
        self.assertEqual(
            titles,
            ["Fresh Progress", "New Release", "Steady Watch", "Done Undated",
             "Planned Release", "Future Dated", "Future Only"],
        )
        _page, titles = self._order(direction="asc")
        self.assertEqual(
            titles,
            ["Future Dated", "Planned Release", "Done Undated", "Steady Watch",
             "New Release", "Fresh Progress", "Future Only"],
        )

    def test_movie_batch_values_match_the_sql_order(self):
        """The Python scan prices a movie exactly as its SQL expression does."""
        from app.library_query.executor import Candidate
        from app.library_query.sorts import sort_def

        rows = {}
        for title, kwargs in (
            ("Fresh Progress", {"release": self._days_ago(60),
                                "status": Status.IN_PROGRESS.value,
                                "progressed": self._days_ago(1)}),
            ("New Release", {"release": self._days_ago(2), "end": self._days_ago(20)}),
            ("Future Only", {"release": self.now + timedelta(days=10),
                             "progressed": self._days_ago(50)}),
        ):
            item, row = self._movie(title, **kwargs)
            rows[item] = row
        candidates = [Candidate(item, row) for item, row in rows.items()]
        values = sort_def("activity_or_release").batch_values(
            self.user, candidates, "desc"
        )
        by_title = {candidate.item.title: value
                    for candidate, value in zip(candidates, values, strict=True)}
        self.assertEqual(by_title["Fresh Progress"], self._days_ago(1))
        self.assertEqual(by_title["New Release"], self._days_ago(2))
        self.assertIsNone(by_title["Future Only"])

    def test_mixed_types_do_not_leak_release_dates(self):
        """One type's release date never ranks another type's rows."""
        from app.models import Book

        movie, _row = self._movie(
            "Leaky Movie", release=self._days_ago(2), end=self._days_ago(20)
        )
        book_item = Item.objects.create(
            media_id="aor-book",
            source=Sources.OPENLIBRARY.value,
            media_type=MediaTypes.BOOK.value,
            title="Steady Book",
            image="https://example.com/i.jpg",
            release_datetime=self._days_ago(60),
        )
        self.track(book_item, model=Book, status=Status.COMPLETED.value,
                   end_date=self._days_ago(1))
        self.assertIsNotNone(movie.pk)
        _page, titles = self._order(
            media_types=(MediaTypes.MOVIE.value, MediaTypes.BOOK.value)
        )
        # The book's value is its activity yesterday (-1d); the movie's is its
        # release two days ago. Without the per-type gate the movie branch
        # would lend its release to the book and still rank it first here, so
        # also check the reverse pairing order.
        self.assertEqual(titles, ["Steady Book", "Leaky Movie"])
        _page, titles = self._order(
            media_types=(MediaTypes.BOOK.value, MediaTypes.MOVIE.value)
        )
        self.assertEqual(titles, ["Steady Book", "Leaky Movie"])

    def test_equal_values_tile_pages(self):
        """Ties break by title the same way on every page."""
        for title in ("Tie Alpha", "Tie Bravo", "Tie Charlie", "Tie Delta"):
            self._movie(title, release=self._days_ago(2),
                        status=Status.PLANNING.value, progressed=self._days_ago(30))
        executor = LibraryQueryExecutor(
            self.user, _query(sort=SortSpec("activity_or_release", "desc"))
        )
        full = [item.title for item in executor.page(0, 100).items]
        paged = []
        for offset in range(0, 4, 2):
            paged.extend(
                item.title for item in executor.page(offset, 2).items
            )
        self.assertEqual(paged, full)
        self.assertEqual(
            full, ["Tie Delta", "Tie Charlie", "Tie Bravo", "Tie Alpha"]
        )

    def _show(self, key, *, status, season_status=None, watched=0, watch_days_ago=None,
              aired=(), catalogue_only=(), track_season=True):
        """A show whose season aired the given (episode, days ago) episodes."""
        from events.models import Event

        show = Item.objects.create(
            media_id=f"aor-tv-{key}",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title=key,
            image="x",
        )
        tv = self.track(show, model=TV, status=status)
        if season_status is None and not aired and not catalogue_only:
            return show
        if not track_season:
            for number, days_ago in catalogue_only:
                Item.objects.create(
                    media_id=show.media_id,
                    source=show.source,
                    media_type=MediaTypes.EPISODE.value,
                    library_media_type=MediaTypes.EPISODE.value,
                    season_number=1,
                    episode_number=number,
                    title=key,
                    image="x",
                    release_datetime=self._days_ago(days_ago),
                )
            return show
        season_item = Item.objects.create(
            media_id=show.media_id,
            source=show.source,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title=key,
            image="x",
        )
        season = Season.objects.bulk_create([
            Season(item=season_item, related_tv=tv, user=self.user,
                   status=season_status or status)
        ])[0]
        if aired:
            Event.objects.bulk_create([
                Event(item=season_item, content_number=number,
                      datetime=self._days_ago(days_ago) if days_ago >= 0
                      else self.now + timedelta(days=-days_ago))
                for number, days_ago in aired
            ])
        for number in range(1, watched + 1):
            episode_item = Item.objects.create(
                media_id=show.media_id,
                source=show.source,
                media_type=MediaTypes.EPISODE.value,
                library_media_type=MediaTypes.EPISODE.value,
                season_number=1,
                episode_number=number,
                title=key,
                image="x",
            )
            Episode.objects.bulk_create([
                Episode(item=episode_item, related_season=season,
                        status=Status.COMPLETED.value,
                        end_date=self._days_ago(watch_days_ago))
            ])
        for number, days_ago in catalogue_only:
            Item.objects.create(
                media_id=show.media_id,
                source=show.source,
                media_type=MediaTypes.EPISODE.value,
                library_media_type=MediaTypes.EPISODE.value,
                season_number=1,
                episode_number=number,
                title=key,
                image="x",
                release_datetime=self._days_ago(days_ago),
            )
        return show

    def test_shows_rank_by_latest_eligible_released_episode(self):
        """Backlog surfaces on a new episode; future and dropped never promote."""
        in_progress = Status.IN_PROGRESS.value
        # Several episodes behind: episode 3 released yesterday outranks a
        # show watched two days ago.
        self._show("Backlog", status=in_progress, season_status=in_progress,
                   watched=1, watch_days_ago=30,
                   aired=[(1, 40), (2, 2), (3, 1)])
        self._show("Fresh Watch", status=in_progress, season_status=in_progress,
                   watched=1, watch_days_ago=2, aired=[(1, 40)])
        # Planned and unwatched: the premiere (catalogue only) carries it.
        self._show("Planned New", status=Status.PLANNING.value,
                   season_status=None, catalogue_only=[(1, 3)], track_season=False)
        self._show("Mid Show", status=in_progress, season_status=in_progress,
                   watched=1, watch_days_ago=10, aired=[(1, 60)])
        # Episode 2 airs in five days: only the activity twenty days ago counts.
        self._show("Future Show", status=in_progress, season_status=in_progress,
                   watched=1, watch_days_ago=20, aired=[(1, 50), (2, -5)])
        # A dropped season's new episode does not promote the show.
        self._show("Dropped Season", status=in_progress,
                   season_status=Status.DROPPED.value,
                   watched=1, watch_days_ago=25, aired=[(1, 40), (2, 1)])
        self._show("Old Show", status=in_progress, season_status=in_progress,
                   watched=1, watch_days_ago=30, aired=[(1, 70)])

        page, titles = self._order(media_types=(MediaTypes.TV.value,))
        self.assertFalse(page.used_sql)
        self.assertEqual(
            titles,
            ["Backlog", "Fresh Watch", "Planned New", "Mid Show",
             "Future Show", "Dropped Season", "Old Show"],
        )

    def test_season_library_ranks_by_its_latest_released_episode(self):
        """A season with a new episode beats a season watched more recently."""
        in_progress = Status.IN_PROGRESS.value
        self._show("Season New Episode", status=in_progress,
                   season_status=in_progress, watched=1, watch_days_ago=30,
                   aired=[(1, 40), (2, 2)])
        self._show("Season Watched", status=in_progress,
                   season_status=in_progress, watched=1, watch_days_ago=4,
                   aired=[(1, 40)])

        _page, titles = self._order(media_types=(MediaTypes.SEASON.value,))
        self.assertEqual(titles, ["Season New Episode", "Season Watched"])
