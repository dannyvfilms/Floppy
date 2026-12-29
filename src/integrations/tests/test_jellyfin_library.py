"""Import library adds the movies a server already had, and never removes any."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app.models import CollectionEntry, Item, MediaTypes, Sources
from app.providers import services
from integrations.imports.helpers import MediaImportError, encrypt
from integrations.jellyfin_client import JellyfinAuthError, JellyfinClientError
from integrations.jellyfin_collection import title_lock_key
from integrations.models import CollectionSourceState, JellyfinAccount, SourcePage
from integrations.tasks import _jellyfin_library
from integrations.tasks._jellyfin_collection import store_jellyfin_media_info

LIST = "integrations.jellyfin_client.JellyfinClient.iter_library_items"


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


class JellyfinLibraryImportTests(TestCase):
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
