"""Volume covers and wanted volumes from a CLZ manga export (#2205)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import CollectionEntry, Manga, MediaTypes, WantedCopy
from app.services import wanted_copies
from integrations import exports
from integrations.imports import clz, yamtrack
from integrations.tests.imports.test_clz import upload
from lists.models import CustomListItem

HEADER = "Series,Volume,Format,Cover URL,Collection Status\n"


def row(volume, status="In Collection", cover=None):
    return (
        f'"Berserk",{volume},"Manga",'
        f'"{cover or f"https://covers.example/{volume}.jpg"}","{status}"\n'
    )


class CLZVolumeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="collector", password="12345"
        )
        # Keep covers as links: no downloads in tests.
        patcher = patch(
            "app.local_covers.fetch_cover", side_effect=lambda url: url
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_import(self, body, mode="new"):
        return clz.importer(
            upload("manga.csv", HEADER + body),
            self.user,
            mode,
            media_type=MediaTypes.MANGA.value,
        )

    def wanted_labels(self):
        rows = wanted_copies.serialize_wanted(
            self.user, wanted_copies.pending(self.user)
        )
        return [(r["label"], r["image"]) for r in rows]

    def test_each_volume_keeps_its_own_cover(self):
        self.run_import(row(1) + row(2))
        entries = CollectionEntry.objects.order_by("id")
        self.assertEqual(
            [e.image for e in entries],
            ["https://covers.example/1.jpg", "https://covers.example/2.jpg"],
        )
        self.assertEqual(entries[0].item_id, entries[1].item_id)

    def test_wanted_volumes_stay_apart_and_unowned(self):
        self.run_import(row(3, "On Wishlist") + row(4, "On Order"))
        self.assertFalse(CollectionEntry.objects.exists())
        self.assertFalse(Manga.objects.filter(progress__gt=0).exists())
        self.assertEqual(
            self.wanted_labels(),
            [
                ("Vol. 3", "https://covers.example/3.jpg"),
                ("Vol. 4", "https://covers.example/4.jpg"),
            ],
        )
        # The series is still on the CLZ wishlist, once.
        self.assertEqual(CustomListItem.objects.count(), 1)

    def test_reimport_adds_nothing(self):
        body = row(1) + row(3, "On Wishlist")
        self.run_import(body)
        self.run_import(body)
        self.run_import(body, mode="overwrite")
        self.assertEqual(CollectionEntry.objects.count(), 1)
        self.assertEqual(WantedCopy.objects.count(), 1)

    def test_overwrite_keeps_a_cover_the_user_chose(self):
        self.run_import(row(1) + row(3, "On Wishlist"))
        CollectionEntry.objects.update(image="https://mine.example/a.jpg")
        WantedCopy.objects.update(image="https://mine.example/b.jpg")
        self.run_import(row(1) + row(3, "On Wishlist"), mode="overwrite")
        self.assertEqual(
            CollectionEntry.objects.get().image, "https://mine.example/a.jpg"
        )
        self.assertEqual(
            WantedCopy.objects.get().image, "https://mine.example/b.jpg"
        )

    def test_bought_in_clz_becomes_owned_once(self):
        self.run_import(row(3, "On Wishlist"))
        self.run_import(row(3))
        self.assertEqual(CollectionEntry.objects.count(), 1)
        self.assertEqual(self.wanted_labels(), [])
        self.run_import(row(3))
        self.assertEqual(CollectionEntry.objects.count(), 1)

    def test_bought_in_floppy_first(self):
        self.run_import(row(3, "On Wishlist"))
        entry = wanted_copies.acquire(self.user, WantedCopy.objects.get().id)
        self.assertEqual(entry.image, "https://covers.example/3.jpg")
        # CLZ still says wanted, then catches up: still one copy, nothing wanted.
        self.run_import(row(3, "On Wishlist"), mode="overwrite")
        self.run_import(row(3))
        self.assertEqual(CollectionEntry.objects.count(), 1)
        self.assertEqual(self.wanted_labels(), [])

    def test_wanting_a_second_copy_of_an_owned_volume(self):
        body = row(1) + row(1, "On Wishlist")
        self.run_import(body)
        self.run_import(body, mode="overwrite")
        self.assertEqual(CollectionEntry.objects.count(), 1)
        self.assertEqual(WantedCopy.objects.filter(acquired_entry=None).count(), 1)

    def test_csv_backup_round_trip(self):
        self.run_import(row(1) + row(3, "On Wishlist"))
        backup = "".join(exports.generate_rows(self.user))
        other = get_user_model().objects.create_user(
            username="restored", password="12345"
        )
        yamtrack.importer(upload("backup.csv", backup), other, "new")
        self.assertEqual(
            CollectionEntry.objects.get(user=other).image,
            "https://covers.example/1.jpg",
        )
        self.assertEqual(
            wanted_copies.pending(other).get().image,
            "https://covers.example/3.jpg",
        )

    def test_api_cover_acquire_and_ownership(self):
        self.run_import(row(1) + row(3, "On Wishlist"))
        entry = CollectionEntry.objects.get()
        wanted = WantedCopy.objects.get()
        stranger = get_user_model().objects.create_user(
            username="stranger", password="12345"
        )
        self.client.force_login(stranger)
        cover = reverse("api_collection_entry_cover", args=[entry.id])
        self.assertEqual(self.client.delete(cover).status_code, 404)
        acquire = reverse("api_wanted_copy_acquire", args=[wanted.id])
        self.assertEqual(self.client.post(acquire).status_code, 404)

        self.client.force_login(self.user)
        self.assertEqual(self.client.delete(cover).status_code, 204)
        entry.refresh_from_db()
        self.assertEqual(entry.image, "")
        self.assertEqual(self.client.post(acquire).status_code, 201)
        self.assertEqual(self.client.post(acquire).status_code, 404)
        self.assertEqual(CollectionEntry.objects.count(), 2)
