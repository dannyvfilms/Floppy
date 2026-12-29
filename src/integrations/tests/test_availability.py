from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.card_surfaces import card_context
from app.media_card_model import card_model
from app.models import CollectionEntry, Item, MediaTypes, Movie, Sources
from integrations import inventory
from integrations.availability import (
    PROVIDERS,
    connected_providers,
    record_inventory,
)
from integrations.imports.helpers import MediaImportError, encrypt
from integrations.models import (
    CollectionSourceState,
    JellyfinAccount,
    PlexAccount,
    RadarrInstance,
)
from integrations.tasks import sync_server_availability


def _item(media_type, media_id, **extra):
    return Item.objects.create(
        media_type=media_type,
        media_id=media_id,
        source=Sources.TMDB.value,
        title=f"Title {media_id}",
        image="https://example.com/p.jpg",
        **extra,
    )


class AvailabilityCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("owner", password="pw")
        self.movie = _item(MediaTypes.MOVIE.value, "10")
        self.show = _item(MediaTypes.TV.value, "20")
        self.episode = _item(
            MediaTypes.EPISODE.value, "20", season_number=1, episode_number=1
        )
        self.missing_episode = _item(
            MediaTypes.EPISODE.value, "20", season_number=1, episode_number=2
        )

    def held(self, source):
        return set(
            CollectionSourceState.objects.filter(
                user=self.user, source=source
            ).values_list("item_id", flat=True)
        )


class JellyfinInventoryTests(AvailabilityCase):
    def setUp(self):
        super().setUp()
        self.account = JellyfinAccount.objects.create(
            user=self.user,
            base_url="http://jellyfin.local",
            api_key=encrypt("key"),
            jellyfin_user_id="abc",
        )
        self.library = [
            {"Type": "Movie", "ProviderIds": {"Tmdb": "10"}},
            {"Type": "Series", "Id": "s", "ProviderIds": {"Tmdb": "20"}},
            {
                "Type": "Episode",
                "SeriesId": "s",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
            },
            # Jellyfin lists episodes it has no file for as virtual.
            {
                "Type": "Episode",
                "SeriesId": "s",
                "ParentIndexNumber": 1,
                "IndexNumber": 2,
                "LocationType": "Virtual",
            },
        ]

    def sync(self, rows):
        with mock.patch.object(
            inventory.JellyfinClient, "iter_library_items", return_value=iter(rows)
        ):
            return inventory.inventory_jellyfin(self.user, self.account)

    def test_records_what_has_a_file_and_forgets_what_was_removed(self):
        self.sync(self.library)
        self.assertEqual(
            self.held("jellyfin"),
            {self.movie.id, self.show.id, self.episode.id},
        )

        self.sync(self.library[1:])

        self.assertEqual(self.held("jellyfin"), {self.show.id, self.episode.id})
        self.assertFalse(
            CollectionEntry.objects.filter(user=self.user, item=self.movie).exists()
        )

    def test_an_empty_listing_removes_nothing(self):
        self.sync(self.library)
        with self.assertRaises(MediaImportError):
            self.sync([])
        self.assertIn(self.movie.id, self.held("jellyfin"))

    def test_an_unreachable_server_removes_nothing(self):
        self.sync(self.library)
        self.user.card_collection_badge = True
        self.user.save()
        with mock.patch.object(
            inventory.JellyfinClient,
            "iter_library_items",
            side_effect=MediaImportError("down"),
        ):
            totals = sync_server_availability(self.user.id)
        self.assertEqual(totals["failed"], 1)
        self.assertIn(self.movie.id, self.held("jellyfin"))

    def test_users_who_show_nothing_are_not_read(self):
        with mock.patch.object(inventory.JellyfinClient, "iter_library_items") as read:
            self.assertEqual(sync_server_availability(), {"queued": 0})
        read.assert_not_called()


class PlexInventoryTests(AvailabilityCase):
    def setUp(self):
        super().setUp()
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="owner",
            sections=[
                {"machine_identifier": "mine", "id": "1", "type": "movie", "uri": "u"},
                {"machine_identifier": "mine", "id": "2", "type": "show", "uri": "u"},
                {"machine_identifier": "friend", "id": "3", "type": "movie", "uri": "f"},
            ],
        )
        self.friend_movie = _item(MediaTypes.MOVIE.value, "30")

    def sync(self, *, resources=None, fail_on=None, sections=None):
        rows = {
            ("1", None): [{"ratingKey": "1", "Guid": [{"id": "tmdb://10"}]}],
            ("2", None): [{"ratingKey": "2", "Guid": [{"id": "tmdb://20"}]}],
            ("2", 4): [{"grandparentRatingKey": "2", "parentIndex": "1", "index": "1"}],
            ("3", None): [{"ratingKey": "9", "Guid": [{"id": "tmdb://30"}]}],
            ("4", None): [{"ratingKey": "7", "Guid": [{"id": "tmdb://70"}]}],
        }

        def fetch(_token, _uri, key, *, start, size, item_type=None):
            if key == fail_on:
                msg = "down"
                raise MediaImportError(msg)
            found = rows[(key, item_type)]
            return found[start:], len(found)

        resources = resources or [
            {"machine_identifier": "mine", "owned": True},
            {"machine_identifier": "friend", "owned": False},
        ]
        with (
            mock.patch.object(
                inventory.plex_api, "list_resources", return_value=resources
            ),
            mock.patch.object(inventory.plex_api, "fetch_section_all_items", fetch),
            mock.patch.object(
                inventory.plex_api,
                "list_sections",
                return_value=sections or self.account.sections,
            ),
        ):
            return inventory.inventory_plex(self.user)

    def test_reads_only_servers_the_user_owns(self):
        self.sync()
        self.assertEqual(
            self.held("plex"), {self.movie.id, self.show.id, self.episode.id}
        )
        self.assertNotIn(self.friend_movie.id, self.held("plex"))

    def test_a_library_added_since_connecting_is_read(self):
        added = _item(MediaTypes.MOVIE.value, "70")
        new_section = {
            "machine_identifier": "mine",
            "id": "4",
            "type": "movie",
            "uri": "u",
        }
        self.sync(sections=[*self.account.sections, new_section])
        self.assertIn(added.id, self.held("plex"))

    def test_a_failed_library_removes_nothing(self):
        self.sync()
        with self.assertRaises(MediaImportError):
            self.sync(fail_on="2")
        self.assertIn(self.show.id, self.held("plex"))

    def test_an_owned_server_that_answers_nothing_removes_nothing(self):
        self.sync()
        with self.assertRaises(MediaImportError):
            self.sync(
                resources=[
                    {"machine_identifier": "mine", "owned": True},
                    {"machine_identifier": "offline", "owned": True},
                ]
            )
        self.assertIn(self.movie.id, self.held("plex"))


class CollectionBadgeTests(AvailabilityCase):
    def setUp(self):
        super().setUp()
        self.instance = RadarrInstance.objects.create(
            user=self.user, base_url="http://radarr.local", api_key=encrypt("key")
        )
        record_inventory(
            user=self.user,
            source="radarr",
            instance_id=self.instance.id,
            found={self.movie.id: (self.movie, "1080p")},
        )
        self.user.card_collection_badge = True
        self.user.save()

    def chip(self, item=None, **page):
        model = card_model(
            card_context(
                {"user": self.user, **page}, "library", {"item": item or self.movie}
            )
        )
        chip = model["statusChip"]
        return chip and chip["label"]

    def test_a_held_title_names_its_servers(self):
        self.assertEqual(self.chip(), "Radarr")

    def test_a_copy_added_by_hand_names_its_format(self):
        disc = _item(MediaTypes.MOVIE.value, "40")
        CollectionEntry.objects.create(user=self.user, item=disc, media_type="Blu-ray")
        self.assertEqual(self.chip(disc), "Blu-ray")

    def test_a_show_counts_when_one_of_its_episodes_is_held(self):
        record_inventory(
            user=self.user,
            source="jellyfin",
            instance_id=1,
            found={self.episode.id: (self.episode, "")},
        )
        self.assertEqual(self.chip(self.show), "Jellyfin")

    def test_a_title_that_is_not_collected_has_no_chip(self):
        self.assertIsNone(self.chip(_item(MediaTypes.MOVIE.value, "50")))

    def test_visitors_and_users_on_status_never_see_it(self):
        self.assertIsNone(self.chip(public_view=True))
        self.user.card_collection_badge = False
        self.assertIsNone(self.chip())

    def test_every_collection_source_has_a_provider(self):
        # A new server type must be connectable here before it can be filtered.
        self.assertEqual(
            set(PROVIDERS),
            {key for key, _label in CollectionSourceState.SOURCE_CHOICES},
        )
        with self.assertNumQueries(1):
            connected = connected_providers(self.user)
        self.assertEqual([provider.key for provider in connected], ["radarr"])


class ServerFilterTests(AvailabilityCase):
    def setUp(self):
        super().setUp()
        RadarrInstance.objects.create(
            user=self.user, base_url="http://radarr.local", api_key=encrypt("key")
        )
        self.other = _item(MediaTypes.MOVIE.value, "60")
        for item in (self.movie, self.other):
            Movie.objects.bulk_create([Movie(user=self.user, item=item, status="Completed")])
        record_inventory(
            user=self.user,
            source="radarr",
            instance_id=1,
            found={self.movie.id: (self.movie, "")},
        )
        CollectionEntry.objects.create(user=self.user, item=self.other)
        self.client.force_login(self.user)

    def ids(self, collection):
        response = self.client.get(
            "/api/v1/media/movie/item-ids/", {"collection": collection}
        )
        self.assertEqual(response.status_code, 200, response.content)
        return set(response.json()["item_ids"])

    def test_on_a_server_is_narrower_than_collected(self):
        self.assertEqual(self.ids("collected"), {self.movie.id, self.other.id})
        self.assertEqual(self.ids("on_radarr"), {self.movie.id})
        self.assertEqual(self.ids("on_jellyfin"), set())

    def test_the_menu_offers_only_connected_servers(self):
        options = self.client.get("/api/v1/media/movie/filter-options/").json()
        self.assertEqual(
            options["servers"], [{"value": "on_radarr", "label": "On Radarr"}]
        )
        page = self.client.get(reverse("medialist", args=["movie"]))
        self.assertContains(page, "On Radarr")
        self.assertNotContains(page, "On Jellyfin")


class SettingsTests(AvailabilityCase):
    def test_turning_it_on_in_the_web_page_reads_the_servers_once(self):
        self.client.force_login(self.user)
        url = reverse("cards")
        with mock.patch("integrations.tasks.queue_availability_sync") as queue:
            for _ in range(2):
                self.client.post(
                    url, {"card_metadata": "{}", "card_collection_badge": "on"}
                )
        self.user.refresh_from_db()
        self.assertTrue(self.user.card_collection_badge)
        queue.assert_called_once_with(self.user.id)

    def test_the_api_reads_and_saves_the_same_choice(self):
        self.client.force_login(self.user)
        with mock.patch("integrations.tasks.queue_availability_sync"):
            response = self.client.put(
                "/api/v1/user/cards/",
                {"card_collection_badge": True},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["card_collection_badge"])
