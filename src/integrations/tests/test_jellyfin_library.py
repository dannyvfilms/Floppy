"""Import library adds the movies a server already had, and follows a new match."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app.models import CollectionEntry, Item, MediaTypes, Sources
from app.providers import services
from integrations.availability import record_inventory
from integrations.imports.helpers import MediaImportError, encrypt
from integrations.jellyfin_client import JellyfinAuthError, JellyfinClientError
from integrations.jellyfin_collection import title_lock_key
from integrations.models import CollectionSourceState, JellyfinAccount, SourcePage
from integrations.tasks import _jellyfin_library
from integrations.tasks._jellyfin_collection import store_jellyfin_media_info
from integrations.webhooks.jellyfin import JellyfinWebhookProcessor

LIST = "integrations.jellyfin_client.JellyfinClient.iter_library_items"
# A DateCreated as Jellyfin sends it, and the date Floppy stores for it.
ADDED = "2021-10-06T14:23:11.1234567Z"
ADDED_AT = datetime(2021, 10, 6, 14, 23, 11, 123456, tzinfo=UTC)


def movie(jellyfin_id="a1", tmdb="603", width=1920, **extra):
    return {
        "Id": jellyfin_id,
        "Type": "Movie",
        "Name": "The Matrix",
        "ProviderIds": {"Tmdb": tmdb} if tmdb else {},
        "MediaSources": [
            {
                "Id": jellyfin_id,
                "MediaStreams": [
                    {"Type": "Video", "Width": width, "Height": width * 9 // 16},
                    {"Type": "Audio", "Codec": "dts", "Channels": 6},
                ],
            },
        ],
        **extra,
    }


class LibraryImportCase(TestCase):
    """Run the task against a stubbed library listing."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("lib", password="x")
        self.account = self._account("alice")
        self.item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="http://example.com/matrix.jpg",
        )

    def _account(self, jellyfin_user_id):
        return JellyfinAccount.objects.create(
            user=self.user,
            base_url="http://jellyfin.local",
            api_key=encrypt("key"),
            jellyfin_user_id=jellyfin_user_id,
            server_id="server",
        )

    def _import(self, listing, account=None):
        with patch(LIST, return_value=iter(listing)):
            return _jellyfin_library.import_jellyfin_library(
                self.user.id,
                (account or self.account).id,
            )

    def _copies(self):
        return list(CollectionEntry.objects.filter(user=self.user, item=self.item))


class JellyfinLibraryImportTests(LibraryImportCase):
    """What an import adds, updates and leaves alone."""

    def test_adds_ownership_page_and_media_info(self):
        message = self._import([movie()])

        [copy] = self._copies()
        self.assertEqual(copy.media_type, "Digital")
        self.assertEqual(copy.resolution, "1080p")
        self.assertTrue(
            CollectionSourceState.objects.filter(
                user=self.user, item=self.item, source="jellyfin"
            ).exists(),
        )
        page = SourcePage.objects.get(user=self.user, source="jellyfin")
        self.assertEqual(page.path, "web/#/details?id=a1")
        self.assertIn("1 new in your collection", message)

    def test_second_run_changes_nothing(self):
        self._import([movie()])
        [before] = self._copies()

        message = self._import([movie()])

        [after] = self._copies()
        self.assertEqual((after.pk, after.updated_at), (before.pk, before.updated_at))
        self.assertIn("0 new in your collection, 0 updated", message)

    def test_upgraded_file_updates_the_copy(self):
        self._import([movie(width=1920)])

        message = self._import([movie(width=3840)])

        [copy] = self._copies()
        self.assertEqual(copy.resolution, "4K")
        self.assertIn("1 updated", message)

    def test_missing_movie_is_not_removed(self):
        self._import([movie()])

        self._import([])

        self.assertEqual(len(self._copies()), 1)
        self.assertTrue(CollectionSourceState.objects.filter(user=self.user).exists())

    def test_hand_added_disc_copy_is_left_alone(self):
        disc = CollectionEntry.objects.create(
            user=self.user, item=self.item, media_type="Blu-ray"
        )

        self._import([movie()])

        disc.refresh_from_db()
        self.assertEqual((disc.media_type, disc.resolution), ("Blu-ray", ""))
        self.assertEqual(len(self._copies()), 2)

    def test_movie_without_ids_is_counted_not_guessed(self):
        message = self._import([movie(tmdb=None)])

        self.assertEqual(self._copies(), [])
        self.assertIn("1 had no TMDB, IMDb or TVDB match", message)

    def test_virtual_movie_is_skipped(self):
        self._import([movie(LocationType="Virtual")])

        self.assertEqual(self._copies(), [])

    def test_failed_lookup_does_not_stop_the_import(self):
        error = services.ProviderAPIError.__new__(services.ProviderAPIError)
        with patch(
            "integrations.webhooks.jellyfin.services.get_media_metadata",
            side_effect=error,
        ):
            message = self._import([movie("b2", tmdb="999"), movie()])

        self.assertIn("1 could not be looked up", message)
        self.assertEqual(len(self._copies()), 1)

    def test_second_profile_on_one_server_adds_no_duplicate_copy(self):
        other = self._account("bob")
        self._import([movie()])

        self._import([movie()], account=other)

        self.assertEqual(len(self._copies()), 1)

    def test_second_profile_refreshes_the_shared_copy(self):
        other = self._account("bob")
        self._import([movie(width=1920)])

        message = self._import([movie(width=3840)], account=other)

        [copy] = self._copies()
        self.assertEqual(copy.resolution, "4K")
        self.assertIn("1 updated", message)

    def test_busy_title_adds_no_duplicate_for_a_second_profile(self):
        other = self._account("bob")
        self._import([movie()])
        lock = title_lock_key(self.user.id, self.item.id)
        cache.add(lock, "webhook")

        with patch.object(store_jellyfin_media_info, "apply_async") as queued:
            self._import([movie()], account=other)
        cache.delete(lock)
        with patch(
            "integrations.jellyfin_client.JellyfinClient.get_item",
            return_value=movie(),
        ):
            store_jellyfin_media_info(**queued.call_args.kwargs["kwargs"])

        self.assertEqual(len(self._copies()), 1)

    def test_listing_failure_keeps_what_was_added(self):
        def listing():
            yield movie()
            raise JellyfinClientError("boom")

        with (
            patch(LIST, return_value=listing()),
            self.assertRaises(MediaImportError),
        ):
            _jellyfin_library.import_jellyfin_library(self.user.id, self.account.id)

        self.assertEqual(len(self._copies()), 1)
        # The claim was released, so the next run is allowed.
        self.assertIn("Checked 1 movies", self._import([movie()]))

    def test_rejected_key_marks_the_connection_broken(self):
        with (
            patch(LIST, side_effect=JellyfinAuthError("401")),
            self.assertRaises(MediaImportError),
        ):
            _jellyfin_library.import_jellyfin_library(self.user.id, self.account.id)

        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)

    def test_long_library_continues_in_a_new_task(self):
        with (
            patch.object(_jellyfin_library, "RUN_BUDGET_SECONDS", -1),
            patch.object(
                _jellyfin_library.import_jellyfin_library, "apply_async"
            ) as queued,
        ):
            self._import([movie(), movie("b2")])

        kwargs = queued.call_args.kwargs["kwargs"]
        self.assertEqual(kwargs["start_index"], 1)
        self.assertEqual(kwargs["counts"]["scanned"], 1)

    def test_button_queues_only_the_users_own_connection(self):
        stranger = get_user_model().objects.create_user("other", password="x")
        self.client.force_login(stranger)
        with patch.object(
            _jellyfin_library.import_jellyfin_library, "delay"
        ) as queued:
            self.client.post(
                reverse("jellyfin_library_import"), {"account_id": self.account.id}
            )
            queued.assert_not_called()

            self.client.force_login(self.user)
            self.client.post(
                reverse("jellyfin_library_import"), {"account_id": self.account.id}
            )
            queued.assert_called_once_with(
                user_id=self.user.id, account_id=self.account.id
            )


class JellyfinLibraryDateTests(LibraryImportCase):
    """A new copy is dated by when Jellyfin added the movie."""

    def _dates(self):
        copies = CollectionEntry.objects.filter(user=self.user).order_by("pk")
        return [copy.collected_at for copy in copies]

    def test_the_listing_is_asked_for_the_date(self):
        with patch(LIST, return_value=iter([])) as listed:
            _jellyfin_library.import_jellyfin_library(self.user.id, self.account.id)

        self.assertIn("DateCreated", listed.call_args.kwargs["Fields"].split(","))

    def test_every_version_gets_the_date_jellyfin_added_the_movie(self):
        two_versions = movie(DateCreated=ADDED)
        two_versions["MediaSources"] += movie("b2", width=3840)["MediaSources"]

        self._import([two_versions])

        self.assertEqual(self._dates(), [ADDED_AT, ADDED_AT])

    def test_an_existing_copy_keeps_its_date(self):
        bought = datetime(2019, 4, 2, tzinfo=UTC)
        for media_type, expected in (
            ("", [bought]),
            ("Digital", [bought]),
            ("Blu-ray", [bought, ADDED_AT]),
        ):
            with self.subTest(media_type=media_type):
                CollectionEntry.objects.all().delete()
                CollectionEntry.objects.create(
                    user=self.user, item=self.item, media_type=media_type
                )
                CollectionEntry.objects.update(collected_at=bought)

                self._import([movie(DateCreated=ADDED)])

                self.assertEqual(self._dates(), expected)

    def test_a_second_import_never_changes_a_date(self):
        self._import([movie(DateCreated=ADDED)])

        self._import([movie(DateCreated="2024-01-01T00:00:00.0000000Z")])

        self.assertEqual(self._dates(), [ADDED_AT])

    # Not UTC, so a date without a zone read as local time would show.
    @override_settings(TIME_ZONE="America/Chicago")
    def test_a_date_without_a_zone_is_utc(self):
        self._import([movie(DateCreated=ADDED.removesuffix("Z"))])

        self.assertEqual(self._dates(), [ADDED_AT])

    def test_without_a_usable_date_a_copy_is_dated_now(self):
        tomorrow = (timezone.now() + timedelta(days=1)).isoformat()
        for extra in (
            {},
            {"DateCreated": None},
            {"DateCreated": "2021-02-30T00:00:00.0000000Z"},
            {"DateCreated": "0001-01-01T00:00:00.0000000Z"},
            {"DateCreated": "1601-01-01T00:00:00.0000000Z"},
            {"DateCreated": "1970-01-01T00:00:00.0000000Z"},
            {"DateCreated": tomorrow},
        ):
            with self.subTest(extra):
                CollectionEntry.objects.all().delete()
                CollectionSourceState.objects.all().delete()
                start = timezone.now()

                self._import([movie(**extra)])

                [collected_at] = self._dates()
                self.assertTrue(start <= collected_at <= timezone.now())

    def test_item_added_still_dates_a_copy_now(self):
        # A single item always comes with its DateCreated.
        start = timezone.now()
        with patch(
            "integrations.jellyfin_client.JellyfinClient.get_item",
            return_value=movie(DateCreated=ADDED),
        ):
            store_jellyfin_media_info(
                user_id=self.user.id,
                account_id=self.account.id,
                item_id=self.item.id,
                jellyfin_item_id="a1",
            )

        [collected_at] = self._dates()
        self.assertGreaterEqual(collected_at, start)


class JellyfinNewMatchTests(LibraryImportCase):
    """A wrong match fixed in Jellyfin: the file keeps its id, not its title."""

    def setUp(self):
        super().setUp()
        self.other = Item.objects.create(
            media_id="604",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix Reloaded",
            image="http://example.com/reloaded.jpg",
        )

    def _state(self, item):
        """Return a title's linked versions, claim and Jellyfin page."""
        copies = CollectionEntry.objects.filter(user=self.user, item=item)
        page = SourcePage.objects.filter(user=self.user, media_id=item.media_id).first()
        return (
            sorted(
                link.source_record_id if link else "no link"
                for copy in copies
                for link in list(copy.source_records.all()) or [None]
            ),
            CollectionSourceState.objects.filter(user=self.user, item=item).exists(),
            page and page.path.rpartition("=")[2],
        )

    def _sync_availability(self, *items):
        found = {item.id: (item, "") for item in items}
        record_inventory(
            user=self.user, source="jellyfin", instance_id=None, found=found
        )

    def _correct_in_floppy(self, source, destination):
        """Move the copies as a match correction does; claims and pages stay."""
        CollectionEntry.objects.filter(item=source).update(item=destination)

    def test_the_copy_follows_the_new_match_with_its_date(self):
        self._import([movie(tmdb="604")])
        collected = datetime(2019, 4, 2, tzinfo=UTC)
        CollectionEntry.objects.update(collected_at=collected)

        message = self._import([movie(tmdb="603", DateCreated=ADDED)])

        self.assertIn("1 new in your collection", message)
        self.assertEqual(self._state(self.other), ([], False, None))
        self.assertEqual(self._state(self.item), (["0:a1"], True, "a1"))
        [copy] = self._copies()
        self.assertEqual((copy.media_type, copy.resolution), ("Digital", "1080p"))
        self.assertEqual(copy.collected_at, collected)
        self.assertIn("0 new in your collection, 0 updated", self._import([movie()]))

    def test_the_former_title_keeps_its_other_file(self):
        for files in (["a1", "b2"], ["b2", "a1"]):
            with self.subTest(order=files):
                self._import([movie(file, tmdb="604") for file in files])

                self._import(
                    [movie(f, tmdb="603" if f == "a1" else "604") for f in files]
                )

                self.assertEqual(self._state(self.other), (["0:b2"], True, "b2"))
                self.assertEqual(self._state(self.item), (["0:a1"], True, "a1"))

    def test_it_is_followed_after_an_availability_sync(self):
        # The new title was already there with a file of its own.
        self._import([movie("b2", tmdb="603"), movie("a1", tmdb="604")])
        self._sync_availability(self.item)

        self._import([movie("b2", tmdb="603"), movie("a1", tmdb="603")])

        self.assertEqual(self._state(self.other), ([], False, None))
        self.assertEqual(self._state(self.item), (["0:a1", "0:b2"], True, "a1"))

    def test_two_files_leave_the_same_former_title(self):
        for files in (["a1", "b2"], ["b2", "a1"]):
            for synced in (False, True):
                with self.subTest(order=files, synced=synced):
                    self._import([movie(file, tmdb="604") for file in files])
                    if synced:
                        self._sync_availability(self.item)

                    self._import([movie(file, tmdb="603") for file in files])

                    self.assertEqual(self._state(self.other), ([], False, None))
                    self.assertEqual(self._state(self.item)[0], ["0:a1", "0:b2"])

    def test_every_profile_on_the_server_leaves_the_former_title(self):
        bob = self._account("bob")
        self._import([movie(tmdb="604")])
        self._import([movie(tmdb="604")], account=bob)

        self._import([movie(tmdb="603")], account=bob)

        self.assertEqual(self._state(self.other), ([], False, None))
        self.assertEqual(self._state(self.item), ([f"{bob.id}:a1"], True, "a1"))

    def test_a_late_task_for_the_former_title_changes_nothing(self):
        # ItemAdded claimed the wrong title; its media info task still waits.
        # The webhook writes the id with dashes, the listing without.
        file_id = "a1" * 16
        sent_id = str(UUID(file_id))
        processor = JellyfinWebhookProcessor()
        processor.add_library_movie(self.user, self.account, movie(sent_id, tmdb="604"))
        self._import([movie(file_id, tmdb="603")])

        with patch(
            "integrations.jellyfin_client.JellyfinClient.get_item",
            return_value=movie(file_id, tmdb="603"),
        ):
            store_jellyfin_media_info(
                user_id=self.user.id,
                account_id=self.account.id,
                item_id=self.other.id,
                jellyfin_item_id=file_id,
            )

        self.assertEqual(self._state(self.other), ([], False, None))
        self.assertEqual(self._state(self.item), ([f"0:{file_id}"], True, file_id))

    def test_a_copy_corrected_in_floppy_stays(self):
        # The server has the right title too, as another file.
        files = [movie("b2", tmdb="604"), movie("a1", tmdb="603")]
        self._import(files)
        self._correct_in_floppy(self.item, self.other)

        self._import(files)
        self._import(files, account=self._account("bob"))

        self.assertEqual(self._state(self.other)[0], ["0:a1", "0:b2"])

    def test_a_corrected_copy_stays_after_a_restore(self):
        self._import([movie()])
        self._correct_in_floppy(self.item, self.other)
        # A backup has copies and their links, not claims or pages.
        CollectionSourceState.objects.all().delete()
        SourcePage.objects.all().delete()

        self._import([movie()])

        self.assertEqual(self._state(self.other)[0], ["0:a1"])

    def test_a_match_fixed_in_floppy_and_then_in_jellyfin(self):
        self._import([movie(tmdb="604")])
        self._correct_in_floppy(self.other, self.item)
        self._import([movie(tmdb="604")])

        self._import([movie(tmdb="603")])

        self.assertEqual(self._state(self.other), ([], False, None))
        self.assertEqual(self._state(self.item), (["0:a1"], True, "a1"))
