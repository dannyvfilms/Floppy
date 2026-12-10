from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import Q
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from app.library_query.spec import ROUTING_MODEL
from app.library_query.trackers import AlbumSource, tracker_sources
from app.models import (
    TV,
    Album,
    AlbumTracker,
    Artist,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.services.floppy_identity import identity_for_item, set_relationship
from lists.models import CustomList, CustomListItem
from lists.views_helpers import _get_list_completed_counts


class ListCompletedCountTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.admin = users.objects.create_superuser("catalog-editor")
        self.user = users.objects.create_user("viewer")
        self.watched, self.twin, self.other = (
            Item.objects.create(
                media_id=media_id,
                source=source,
                media_type=MediaTypes.MOVIE.value,
                title="Movie",
                image="http://example.com/image.jpg",
            )
            for media_id, source in (
                ("1", Sources.TMDB.value),
                ("2", Sources.TVDB.value),
                ("3", Sources.TMDB.value),
            )
        )
        Movie.objects.bulk_create(
            [Movie(item=self.watched, user=self.user, status=Status.COMPLETED.value)],
        )
        set_relationship(
            self.admin,
            identity_for_item(self.watched),
            identity_for_item(self.twin),
            "link",
            shared=True,
        )
        self.list = CustomList.objects.create(name="List", owner=self.user)
        for item in (self.twin, self.other):
            CustomListItem.objects.create(custom_list=self.list, item=item)

    def test_counts_a_title_completed_through_a_linked_peer(self):
        counts = _get_list_completed_counts(self.user, [self.list.pk])

        self.assertEqual(counts, {self.list.pk: 1})

    def test_completion_is_viewer_specific(self):
        other = get_user_model().objects.create_user("other-viewer")

        # No completion of their own: the viewer's watched peer does not count.
        self.assertEqual(_get_list_completed_counts(other, [self.list.pk]), {})

        # Their own completion of the watched peer counts through the link.
        Movie.objects.create(
            item=self.watched, user=other, status=Status.COMPLETED.value
        )
        self.assertEqual(
            _get_list_completed_counts(other, [self.list.pk]),
            {self.list.pk: 1},
        )

    def test_empty_lists_have_no_counts(self):
        empty = CustomList.objects.create(name="Empty", owner=self.user)

        self.assertEqual(_get_list_completed_counts(self.user, []), {})
        self.assertEqual(_get_list_completed_counts(self.user, [empty.pk]), {})

    def test_unrelated_completed_items_do_not_change_query_count_or_counts(self):
        # A large unrelated completed library must not leak into the counts
        # or grow the number of statements: work is bounded by memberships.
        unrelated = [
            Item(
                media_id=f"unrelated-{index}",
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Unrelated {index}",
                image="http://example.com/image.jpg",
            )
            for index in range(300)
        ]
        Item.objects.bulk_create(unrelated)
        unrelated_ids = list(
            Item.objects.filter(title__startswith="Unrelated ")
            .order_by("id")
            .values_list("id", flat=True)
        )
        Movie.objects.bulk_create(
            [
                Movie(item_id=item_id, user=self.user, status=Status.COMPLETED.value)
                for item_id in unrelated_ids
            ]
        )

        with CaptureQueriesContext(connection) as queries:
            counts = _get_list_completed_counts(self.user, [self.list.pk])

        self.assertEqual(counts, {self.list.pk: 1})
        self.assertLessEqual(len(queries.captured_queries), 8)


class ListCompletedEpisodeCountTests(TestCase):
    def test_dropped_episode_does_not_count_but_completed_does(self):
        user = get_user_model().objects.create_user("episode-viewer")
        show_item = Item.objects.create(
            media_id="show-1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Show",
            image="http://example.com/image.jpg",
        )
        tv = TV.objects.create(
            item=show_item, user=user, status=Status.IN_PROGRESS.value
        )
        season_item = Item.objects.create(
            media_id="show-1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Show",
            season_number=1,
            image="http://example.com/image.jpg",
        )
        season = Season.objects.create(
            item=season_item,
            user=user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode_items = [
            Item.objects.create(
                media_id="show-1",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Episode {number}",
                season_number=1,
                episode_number=number,
                image="http://example.com/image.jpg",
            )
            for number in (1, 2)
        ]
        Episode.objects.bulk_create(
            [
                Episode(
                    item=episode_items[0],
                    related_season=season,
                    status=Status.COMPLETED.value,
                    dropped=True,
                ),
                Episode(
                    item=episode_items[1],
                    related_season=season,
                    status=Status.COMPLETED.value,
                    dropped=False,
                ),
            ]
        )
        custom_list = CustomList.objects.create(name="Episodes", owner=user)
        for item in episode_items:
            CustomListItem.objects.create(custom_list=custom_list, item=item)

        counts = _get_list_completed_counts(user, [custom_list.pk])

        self.assertEqual(counts, {custom_list.pk: 1})


class ListCompletedAlbumCountTests(TestCase):
    def test_counts_every_address_of_a_completed_album(self):
        user = get_user_model().objects.create_user("listener")
        artist = Artist.objects.create(name="Artist")
        tracked = Album.objects.create(
            title="Tracked", artist=artist,
            musicbrainz_release_id="r1", musicbrainz_release_group_id="g1",
        )
        Album.objects.create(
            title="Reissue", artist=Artist.objects.create(name="Reissue label"),
            musicbrainz_release_id="r2", musicbrainz_release_group_id="g1",
        )
        local = Album.objects.create(title="Local", artist=artist)
        AlbumTracker.objects.bulk_create(
            AlbumTracker(user=user, album=album, status=Status.COMPLETED.value)
            for album in (tracked, local)
        )
        custom_list = CustomList.objects.create(name="Albums", owner=user)
        for media_id in ("r1", "r2", "g1", f"album-{local.pk}", "untracked"):
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.MUSICBRAINZ.value,
                media_type=MediaTypes.MUSIC.value,
                title=media_id,
                image="http://example.com/image.jpg",
            )
            CustomListItem.objects.create(custom_list=custom_list, item=item)

        counts = _get_list_completed_counts(user, [custom_list.pk])

        self.assertEqual(counts, {custom_list.pk: 4})

        # Older SQLite overflows its parser when the album matching is nested in
        # the list query. CI's SQLite does not, so check the SQL shape.
        sources = tracker_sources(
            user, MediaTypes.MUSIC.value, ROUTING_MODEL, include_albums=True,
        )
        albums = next(s for s in sources if isinstance(s, AlbumSource))
        album_ids = albums.item_ids(user, Q(status=Status.COMPLETED.value))
        self.assertNotIn("app_album", str(album_ids.query))
