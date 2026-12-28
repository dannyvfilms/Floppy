"""A list entry saved under a release id the album no longer holds still resolves."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app.models import Album, Artist, Item, MediaTypes, Sources
from app.services import music
from lists.models import CustomList, CustomListItem

OLD_RELEASE = "de0e1482-d8a6-4afe-9cd1-dc9e1a53941e"
NEW_RELEASE = "11111111-1111-4111-8111-111111111111"
GROUP = "22222222-2222-4222-8222-222222222222"


class StaleReleaseIdTests(TestCase):
    """The album's release id changed after the list entry was saved."""

    def setUp(self):
        cache.clear()
        artist = Artist.objects.create(name="Angine de Poitrine")
        self.album = Album.objects.create(
            title="Vol.1",
            artist=artist,
            musicbrainz_release_id=NEW_RELEASE,
            musicbrainz_release_group_id=GROUP,
        )
        self.item = Item.objects.create(
            media_id=OLD_RELEASE,
            source=Sources.MUSICBRAINZ.value,
            media_type=MediaTypes.MUSIC.value,
            title="Vol.1",
            image="none.svg",
        )

    @patch("app.providers.musicbrainz.get_release_group_id")
    def test_album_found_through_release_group(self, get_release):
        get_release.return_value = GROUP
        self.assertEqual(music.album_for_media_id(OLD_RELEASE), self.album)

    @patch("app.providers.musicbrainz.get_release_group_id")
    def test_lookup_failure_is_remembered(self, get_release):
        get_release.side_effect = RuntimeError("offline")
        self.assertIsNone(music.album_for_media_id(OLD_RELEASE))
        self.assertIsNone(music.album_for_media_id(OLD_RELEASE))
        self.assertEqual(get_release.call_count, 1)

    @patch("app.providers.musicbrainz.get_release_group_id")
    def test_list_item_is_repointed_at_the_album(self, get_release):
        get_release.return_value = GROUP
        self.assertEqual(music.repair_stale_album_list_items(None, [self.item]), 1)
        self.item.refresh_from_db()
        self.assertEqual(self.item.media_id, NEW_RELEASE)

    @patch("app.providers.musicbrainz.get_release_group_id")
    def test_matching_item_is_not_looked_up(self, get_release):
        self.item.media_id = NEW_RELEASE
        self.item.save()
        self.assertEqual(music.repair_stale_album_list_items(None, [self.item]), 0)
        get_release.assert_not_called()

    @patch("app.providers.musicbrainz.get_release_group_id")
    def test_unresolved_items_cost_at_most_limit_requests(self, get_release):
        get_release.side_effect = RuntimeError("not a release")
        items = [
            Item.objects.create(
                media_id=f"00000000-0000-4000-8000-{n:012d}",
                source=Sources.MUSICBRAINZ.value,
                media_type=MediaTypes.MUSIC.value,
                title=f"Track {n}",
                image="none.svg",
            )
            for n in range(10)
        ]
        music.repair_stale_album_list_items(None, items, limit=3)
        self.assertEqual(get_release.call_count, 3)
        # Remembered misses are free, so the next render reaches further.
        music.repair_stale_album_list_items(None, items, limit=3)
        self.assertEqual(get_release.call_count, 6)


class ReleaseGroupEntryTests(TestCase):
    """An album listed under its release group and again under its release (#2636)."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="album-owner",
            password="test-password",
        )
        self.album = Album.objects.create(
            title="Pista Nera",
            artist=Artist.objects.create(name="Post Nebbia"),
            musicbrainz_release_id=NEW_RELEASE,
            musicbrainz_release_group_id=GROUP,
        )
        self.custom_list = CustomList.objects.create(name="Album", owner=self.user)
        self.group_item = self._item(GROUP)

    def _item(self, media_id):
        return Item.objects.create(
            media_id=media_id,
            source=Sources.MUSICBRAINZ.value,
            media_type=MediaTypes.MUSIC.value,
            title="Pista Nera",
            image="none.svg",
        )

    def _add(self, item):
        CustomListItem.objects.create(custom_list=self.custom_list, item=item)

    def _listed_ids(self):
        return list(
            self.custom_list.items.values_list("media_id", flat=True),
        )

    def test_two_entries_for_one_album_become_one(self):
        self._add(self.group_item)
        self._add(self._item(NEW_RELEASE))

        self.assertEqual(music.repair_album_list(self.user, self.custom_list), 1)

        self.assertEqual(self._listed_ids(), [NEW_RELEASE])
        self.assertFalse(Item.objects.filter(media_id=GROUP).exists())

    def test_loading_cards_never_deletes_an_entry(self):
        release_item = self._item(NEW_RELEASE)
        self._add(self.group_item)
        self._add(release_item)
        items = [self.group_item, release_item]

        music.album_trackers_for_list_items(self.user, items)

        self.assertEqual(
            sorted(self.custom_list.items.values_list("pk", flat=True)),
            sorted(item.pk for item in items),
        )

    def test_group_entry_alone_moves_to_the_release(self):
        self._add(self.group_item)

        music.repair_album_list(self.user, self.custom_list)

        self.assertEqual(self._listed_ids(), [NEW_RELEASE])

    def test_album_without_a_release_keeps_its_group_id(self):
        self.album.musicbrainz_release_id = None
        self.album.save()
        self._add(self.group_item)

        self.assertEqual(music.repair_album_list(self.user, self.custom_list), 0)
        self.assertEqual(self._listed_ids(), [GROUP])

    def test_list_page_shows_one_entry(self):
        self._add(self.group_item)
        self._add(self._item(NEW_RELEASE))
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("list_detail", args=[self.custom_list.public_reference]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._listed_ids(), [NEW_RELEASE])

    def test_list_picker_opened_from_the_old_entry_uses_the_current_one(self):
        self._add(self.group_item)
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "lists_modal",
                args=[Sources.MUSICBRAINZ.value, MediaTypes.MUSIC.value, GROUP],
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["item"].media_id, NEW_RELEASE)
        self.assertEqual(self._listed_ids(), [NEW_RELEASE])

    @patch("app.providers.musicbrainz.get_release_group_id")
    def test_folding_a_recording_id_costs_no_request(self, get_release):
        recording = "33333333-3333-4333-8333-333333333333"

        self.assertEqual(music.fold_album_media_id(self.user, recording), recording)
        get_release.assert_not_called()
