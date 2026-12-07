from django.contrib.auth import get_user_model
from django.db.models import Q
from django.test import TestCase

from app.library_query.spec import ROUTING_MODEL
from app.library_query.trackers import AlbumSource, tracker_sources
from app.models import (
    Album,
    AlbumTracker,
    Artist,
    Item,
    MediaTypes,
    Movie,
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
