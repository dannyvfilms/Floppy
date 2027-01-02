import datetime
import json
from unittest.mock import patch
from uuid import UUID, uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import (
    TV,
    Anime,
    BasicMedia,
    Book,
    Episode,
    Item,
    MediaTypes,
    Season,
    Sources,
    Status,
)

TEST_SEASON_EPISODES = [
    {
        "episode_number": 1,
        "name": "Episode 1",
        "still_path": None,
    },
    {
        "episode_number": 2,
        "name": "Episode 2",
        "still_path": None,
    },
]


def mock_get_media_metadata(
    media_type,
    _media_id,
    _source,
    _season_numbers=None,
    _episode_number=None,
):
    """Return deterministic metadata for season progress tests."""
    if media_type == MediaTypes.SEASON.value:
        return {
            "season_number": 1,
            "episodes": [episode.copy() for episode in TEST_SEASON_EPISODES],
            "max_progress": len(TEST_SEASON_EPISODES),
            "_tvdb_episode_image_map": {},
        }

    if media_type == MediaTypes.TV.value:
        return {
            "max_progress": len(TEST_SEASON_EPISODES),
            "related": {
                "seasons": [
                    {
                        "season_number": 1,
                    },
                ],
            },
        }

    if media_type == "tv_with_seasons":
        return {
            "season/1": {
                "episodes": [episode.copy() for episode in TEST_SEASON_EPISODES],
            },
        }

    raise AssertionError(f"Unexpected media type {media_type}")


def mock_find_next_episode(progress, episodes):
    """Return the next sequential episode number when available."""
    next_episode = progress + 1
    if next_episode > len(episodes):
        return None
    return next_episode


class ProgressEditSeason(TestCase):
    """Test for editing a season progress through views."""

    def setUp(self):
        """Prepare the database with a season and an episode."""
        self.get_media_metadata_patcher = patch(
            "app.models.providers.services.get_media_metadata",
            side_effect=mock_get_media_metadata,
        )
        self.find_next_episode_patcher = patch(
            "app.models.providers.tmdb.find_next_episode",
            side_effect=mock_find_next_episode,
        )
        self.get_media_metadata_patcher.start()
        self.find_next_episode_patcher.start()
        self.addCleanup(self.get_media_metadata_patcher.stop)
        self.addCleanup(self.find_next_episode_patcher.stop)

        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        self.item_season = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        self.season = Season.objects.create(
            item=self.item_season,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        item_ep = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(
            item=item_ep,
            related_season=self.season,
            end_date=datetime.datetime(2023, 6, 1, 0, 0, tzinfo=datetime.UTC),
        )

    def test_progress_increase(self):
        """Test the increase of progress for a season."""
        self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.SEASON.value,
                    "instance_id": self.season.id,
                },
            ),
            {
                "operation": "increase",
            },
        )

        self.assertEqual(
            Episode.objects.filter(item__media_id="1668").count(),
            2,
        )

        self.assertTrue(
            Episode.objects.filter(
                item__media_id="1668",
                item__episode_number=2,
            ).exists(),
        )

    def test_progress_decrease(self):
        """Test the decrease of progress for a season."""
        self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.SEASON.value,
                    "instance_id": self.season.id,
                },
            ),
            {
                "operation": "decrease",
            },
        )

        self.assertEqual(
            Episode.objects.filter(item__media_id="1668").count(),
            0,
        )


class ProgressEditTV(TestCase):
    """Test quick progress edits for a TV show through views."""

    def setUp(self):
        """Prepare the database with a TV show, season, and watched episode."""
        self.get_media_metadata_patcher = patch(
            "app.models.providers.services.get_media_metadata",
            side_effect=mock_get_media_metadata,
        )
        self.find_next_episode_patcher = patch(
            "app.models.providers.tmdb.find_next_episode",
            side_effect=mock_find_next_episode,
        )
        self.get_media_metadata_patcher.start()
        self.find_next_episode_patcher.start()
        self.addCleanup(self.get_media_metadata_patcher.stop)
        self.addCleanup(self.find_next_episode_patcher.stop)

        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        self.item_tv = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Friends",
            image="http://example.com/image.jpg",
        )
        self.tv = TV.objects.create(
            item=self.item_tv,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        self.item_season = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        self.season = Season.objects.create(
            item=self.item_season,
            user=self.user,
            related_tv=self.tv,
            status=Status.IN_PROGRESS.value,
        )

        item_ep = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(
            item=item_ep,
            related_season=self.season,
            end_date=datetime.datetime(2023, 6, 1, 0, 0, tzinfo=datetime.UTC),
        )

    def test_progress_increase(self):
        """Test the increase of progress for a TV show."""
        self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.TV.value,
                    "instance_id": self.tv.id,
                },
            ),
            {
                "operation": "increase",
            },
        )

        self.assertEqual(
            Episode.objects.filter(related_season=self.season).count(),
            2,
        )
        self.assertTrue(
            Episode.objects.filter(
                related_season=self.season,
                item__episode_number=2,
            ).exists(),
        )

    def test_progress_increase_retry_does_not_advance(self):
        """Retrying one rendered quick-progress request returns its original watch."""
        watch_operation_id = uuid4()
        url = reverse(
            "progress_edit",
            kwargs={
                "media_type": MediaTypes.TV.value,
                "instance_id": self.tv.id,
            },
        )

        first_response = self.client.post(
            url,
            {"operation": "increase", "watch_operation_id": watch_operation_id},
        )
        retry_response = self.client.post(
            url,
            {"operation": "increase", "watch_operation_id": watch_operation_id},
        )

        watched = Episode.objects.filter(related_season=self.season)
        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(retry_response.status_code, 200)
        self.assertEqual(watched.count(), 2)
        self.assertTrue(watched.filter(item__episode_number=2).exists())
        returned_token = retry_response.content.decode().split(
            '"watch_operation_id": "',
            1,
        )[1].split('"', 1)[0]
        self.assertEqual(str(UUID(returned_token)), returned_token)
        self.assertNotEqual(returned_token, str(watch_operation_id))

    def test_rendered_operation_id_repeats_until_it_is_used(self):
        """A page built twice holds one ID; a recorded watch retires it for good."""
        from app.media_card_model import progress_changer_model
        from app.models import BasicMedia

        url = reverse(
            "progress_edit",
            kwargs={"media_type": MediaTypes.TV.value, "instance_id": self.tv.id},
        )

        def rendered():
            media = BasicMedia.objects.get_media_prefetch(
                self.user,
                MediaTypes.TV.value,
                self.tv.id,
            )
            return progress_changer_model(media)["watchOperationId"]

        def click(token):
            response = self.client.post(
                url,
                {"operation": "increase", "watch_operation_id": token},
            )
            return response.content.decode().split('"watch_operation_id": "', 1)[1].split(
                '"',
                1,
            )[0]

        watched = Episode.objects.filter(related_season=self.season)
        first = rendered()
        self.assertEqual(first, rendered())

        second = click(first)
        self.assertNotEqual(second, first)
        self.assertEqual(second, rendered())
        self.assertEqual(watched.count(), 2)

        self.assertTrue(watched.filter(watch_operation_id=first).exists())

        # Removing an older play must not bring the used ID back, or the next
        # click would be mistaken for a repeat of the first one.
        watched.order_by("pk").first().delete()
        self.assertFalse(watched.filter(watch_operation_id=rendered()).exists())

    def test_stale_page_on_a_second_device_repeats_the_first_click(self):
        """Two open pages hold the same ID, so the second click records nothing more."""
        from app.media_card_model import progress_changer_model
        from app.models import BasicMedia

        media = BasicMedia.objects.get_media_prefetch(
            self.user,
            MediaTypes.TV.value,
            self.tv.id,
        )
        token = progress_changer_model(media)["watchOperationId"]
        url = reverse(
            "progress_edit",
            kwargs={"media_type": MediaTypes.TV.value, "instance_id": self.tv.id},
        )
        watched = Episode.objects.filter(related_season=self.season)
        before = watched.count()

        for _device in ("laptop", "phone"):
            response = self.client.post(
                url,
                {"operation": "increase", "watch_operation_id": token},
            )
            self.assertEqual(response.status_code, 200)

        self.assertEqual(watched.count(), before + 1)

    def test_progress_increase_rejects_malformed_operation_id_without_echo(self):
        malformed = "not-a-private-token"

        response = self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.TV.value,
                    "instance_id": self.tv.id,
                },
            ),
            {"operation": "increase", "watch_operation_id": malformed},
        )

        self.assertEqual(response.status_code, 400)
        self.assertNotContains(response, malformed, status_code=400)

    def test_progress_increase_uses_same_next_episode_target_as_next_ep(self):
        """Quick update follows the later tracked season selected by Next ep."""
        from app.templatetags import app_tags
        from events.models import Event

        later_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=2,
        )
        later_season = Season.objects.create(
            item=later_item,
            user=self.user,
            related_tv=self.tv,
            status=Status.PLANNING.value,
        )
        for episode_number in (1, 2):
            Event.objects.create(
                item=later_item,
                content_number=episode_number,
                datetime=datetime.datetime.now(datetime.UTC),
            )

        watched_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=2,
            episode_number=1,
        )
        Episode.objects.create(
            item=watched_item,
            related_season=later_season,
            end_date=datetime.datetime(2023, 6, 1, 0, 0, tzinfo=datetime.UTC),
        )

        next_ep_url = app_tags.next_episode_url(self.item_tv, self.tv)
        self.assertIn("/season/2/episode/2", next_ep_url)

        self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.TV.value,
                    "instance_id": self.tv.id,
                },
            ),
            {"operation": "increase"},
        )

        self.assertTrue(
            Episode.objects.filter(
                related_season=later_season,
                item__episode_number=2,
            ).exists(),
        )
        self.assertFalse(
            Episode.objects.filter(
                related_season=self.season,
                item__episode_number=2,
            ).exists(),
        )

    def test_progress_increase_resumes_a_paused_season(self):
        """Quick update advances a paused season and resumes it (#634)."""
        from app.templatetags import app_tags
        from events.models import Event

        for episode_number in (1, 2):
            Event.objects.create(
                item=self.item_season,
                content_number=episode_number,
                datetime=datetime.datetime.now(datetime.UTC),
            )
        Season.objects.filter(pk=self.season.pk).update(status=Status.PAUSED.value)

        next_ep_url = app_tags.next_episode_url(self.item_tv, self.tv)
        self.assertIn("/season/1/episode/2", next_ep_url)

        self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.TV.value,
                    "instance_id": self.tv.id,
                },
            ),
            {"operation": "increase"},
        )

        self.assertTrue(
            Episode.objects.filter(
                related_season=self.season,
                item__episode_number=2,
            ).exists(),
        )
        # The fixture season has two episodes, so watching the second one both
        # lifts the pause and completes the season. The point is that Paused
        # did not survive the watch.
        self.season.refresh_from_db()
        self.assertNotEqual(self.season.status, Status.PAUSED.value)
        self.assertEqual(self.season.status, Status.COMPLETED.value)

    def test_watching_an_episode_does_not_resume_a_dropped_season(self):
        """Dropped is the one status a new watch does not lift (#634)."""
        Season.objects.filter(pk=self.season.pk).update(status=Status.DROPPED.value)
        self.season.refresh_from_db()

        item_ep = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=2,
        )
        Episode.objects.create(
            item=item_ep,
            related_season=self.season,
            end_date=datetime.datetime(2023, 6, 1, 0, 0, tzinfo=datetime.UTC),
        )

        self.season.refresh_from_db()
        self.assertEqual(self.season.status, Status.DROPPED.value)

    def test_progress_decrease(self):
        """Test the decrease of progress for a TV show."""
        self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.TV.value,
                    "instance_id": self.tv.id,
                },
            ),
            {
                "operation": "decrease",
            },
        )

        self.assertEqual(
            Episode.objects.filter(related_season=self.season).count(),
            0,
        )


    def _library_post(self, operation="increase", media_type=None, instance_id=None):
        return self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": media_type or MediaTypes.TV.value,
                    "instance_id": instance_id or self.tv.id,
                },
            ),
            {"operation": operation, "library_card": "1"},
        )

    def test_library_page_shows_changer_only_when_preference_on(self):
        """The TV and Season library grids carry the changer behind the opt-in."""
        off = self.client.get(reverse("medialist", args=[MediaTypes.TV.value]))
        self.assertEqual(off.status_code, 200)
        self.assertNotContains(off, "data-library-progress")

        self.user.show_library_progress_controls = True
        self.user.save(update_fields=["show_library_progress_controls"])

        on = self.client.get(reverse("medialist", args=[MediaTypes.TV.value]))
        self.assertContains(on, "data-library-progress")
        self.assertContains(on, f'id="progress-tv-{self.tv.id}"')
        self.assertContains(on, '"libraryCard": true')

        seasons = self.client.get(reverse("medialist", args=[MediaTypes.SEASON.value]))
        self.assertContains(seasons, f'id="progress-season-{self.season.id}"')

    def test_library_increase_sends_card_update_for_completed_card(self):
        """Completing the final episode reports the new status, bar and lines."""
        response = self._library_post(
            media_type=MediaTypes.SEASON.value, instance_id=self.season.id,
        )
        self.assertEqual(response.status_code, 200)
        detail = json.loads(response["HX-Trigger"])["floppyCardUpdate"]
        self.assertEqual(detail["status"], Status.COMPLETED.value)
        self.assertIn("progressBar", detail)
        self.assertIn("lines", detail)
        self.assertTrue(
            Episode.objects.filter(
                related_season=self.season,
                item__episode_number=2,
            ).exists(),
        )

    def test_non_library_increase_omits_card_lines(self):
        """Home keeps the lighter update: status only, no library lines."""
        response = self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.TV.value,
                    "instance_id": self.tv.id,
                },
            ),
            {"operation": "increase"},
        )
        detail = json.loads(response["HX-Trigger"])["floppyCardUpdate"]
        self.assertNotIn("lines", detail)
        self.assertNotIn("progressBar", detail)

    def test_completed_card_leaves_the_in_progress_library_filter(self):
        """After completion the filtered Seasons library no longer lists it."""
        self.user.show_library_progress_controls = True
        self.user.save(update_fields=["show_library_progress_controls"])
        self._library_post(
            media_type=MediaTypes.SEASON.value, instance_id=self.season.id,
        )

        listing = self.client.get(
            reverse("medialist", args=[MediaTypes.SEASON.value]),
            {"status": Status.IN_PROGRESS.value},
        )
        self.assertNotContains(listing, f'id="progress-season-{self.season.id}"')

    def test_library_increase_logs_rewatch_episode(self):
        """An open rewatch pass logs its first episode again from the library."""
        self._library_post()
        self.tv.start_rewatch()

        response = self._library_post()
        self.assertEqual(response.status_code, 200)
        detail = json.loads(response["HX-Trigger"])["floppyCardUpdate"]
        self.assertEqual(detail["status"], Status.IN_PROGRESS.value)
        self.assertEqual(
            Episode.objects.filter(related_season=self.season).count(),
            3,
        )


class ProgressEditAnime(TestCase):
    """Test for editing an anime progress through views."""

    def setUp(self):
        """Prepare the database with an anime."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        self.item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Cowboy Bebop",
            image="http://example.com/image.jpg",
        )
        self.anime = Anime.objects.create(
            item=self.item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=2,
        )

    def test_progress_increase(self):
        """Test the increase of progress for an anime."""
        self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.ANIME.value,
                    "instance_id": self.anime.id,
                },
            ),
            {
                "operation": "increase",
            },
        )

        self.assertEqual(Anime.objects.get(item__media_id="1").progress, 3)

    def test_progress_decrease(self):
        """Test the decrease of progress for an anime."""
        self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.ANIME.value,
                    "instance_id": self.anime.id,
                },
            ),
            {
                "operation": "decrease",
            },
        )

        self.assertEqual(Anime.objects.get(item__media_id="1").progress, 1)


class ProgressEditBook(TestCase):
    """Test quick progress edits for a book through views."""

    def setUp(self):
        """Prepare the database with a 200-page book in progress."""
        self.enterContext(
            patch(
                "app.models.providers.services.get_media_metadata",
                return_value={"max_progress": 200},
            ),
        )
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        self.item = Item.objects.create(
            media_id="1",
            source=Sources.OPENLIBRARY.value,
            media_type=MediaTypes.BOOK.value,
            title="Dune",
            image="http://example.com/image.jpg",
            number_of_pages=200,
        )
        self.book = Book.objects.create(
            item=self.item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=50,
        )

    def _post(self, operation):
        return self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.BOOK.value,
                    "instance_id": self.book.id,
                },
            ),
            {"operation": operation},
        )

    def test_progress_increase_by_page(self):
        """Without the percentage preference, increase steps by 1 page."""
        self._post("increase")
        self.assertEqual(Book.objects.get(id=self.book.id).progress, 51)

    def test_quick_increase_preserves_existing_start(self):
        """Later progress must not reset a manually entered start."""
        start = datetime.datetime(2025, 6, 1, tzinfo=datetime.UTC)
        self.book.start_date = start
        self.book.save()
        self._post("increase")
        self.book.refresh_from_db()
        self.assertEqual(self.book.start_date, start)

    def test_increase_does_not_start_after_an_existing_end(self):
        """An earlier end date must not acquire a later start."""
        self.book.end_date = datetime.datetime(2025, 6, 1, tzinfo=datetime.UTC)
        self.book.save()
        self._post("increase")
        self.book.refresh_from_db()
        self.assertEqual(self.book.progress, 51)
        self.assertIsNone(self.book.start_date)

    def test_quick_increase_records_the_start_in_the_viewers_time(self):
        """A start recorded by + uses the browser's clock, not the server's."""
        instant = datetime.datetime(2026, 1, 31, 23, 30, 45, tzinfo=datetime.UTC)
        with patch("django.utils.timezone.now", return_value=instant):
            self.client.post(
                reverse("progress_edit", args=[MediaTypes.BOOK.value, self.book.id]),
                {"operation": "increase"},
                headers={"x-timezone": "America/New_York"},
            )
        self.book.refresh_from_db()
        self.assertEqual(
            self.book.start_date,
            datetime.datetime(2026, 1, 31, 18, 30, tzinfo=datetime.UTC),
        )

    def test_increase_that_finishes_a_book_does_not_start_it_today(self):
        """Finishing something already under way leaves its start empty."""
        self.book.progress = 199
        self.book.save()
        self._post("increase")
        self.book.refresh_from_db()
        self.assertEqual(self.book.progress, 200)
        self.assertIsNone(self.book.start_date)

    def test_progress_decrease_by_page(self):
        """Without the percentage preference, decrease steps by 1 page."""
        self._post("decrease")
        self.book.refresh_from_db()
        self.assertEqual(self.book.progress, 49)
        self.assertIsNone(self.book.start_date)

    def test_progress_increase_by_percentage(self):
        """With the percentage preference, increase steps by 1% of the page count."""
        self.user.book_comic_manga_progress_percentage = True
        self.user.save(update_fields=["book_comic_manga_progress_percentage"])

        response = self._post("increase")

        updated_book = Book.objects.get(id=self.book.id)
        self.assertEqual(updated_book.progress, 52)
        self.assertIsNotNone(updated_book.start_date)
        self.assertIn("26%", response.content.decode())

    def test_progress_decrease_by_percentage(self):
        """With the percentage preference, decrease steps by 1% of the page count."""
        self.user.book_comic_manga_progress_percentage = True
        self.user.save(update_fields=["book_comic_manga_progress_percentage"])

        response = self._post("decrease")

        updated_book = Book.objects.get(id=self.book.id)
        self.assertEqual(updated_book.progress, 48)
        self.assertIn("24%", response.content.decode())


class ProgressEditAudiobook(TestCase):
    """Audiobooks track minutes, so their total comes from runtime, not pages."""

    def setUp(self):
        """Prepare a 600-minute audiobook with no page count."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        self.item = Item.objects.create(
            media_id="1",
            source=Sources.AUDIOBOOKSHELF.value,
            media_type=MediaTypes.BOOK.value,
            title="Dune",
            image="http://example.com/image.jpg",
            format="audiobook",
            runtime_minutes=600,
        )
        self.book = Book.objects.create(
            item=self.item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=150,
        )

    def _post(self, operation):
        return self.client.post(
            reverse(
                "progress_edit",
                kwargs={
                    "media_type": MediaTypes.BOOK.value,
                    "instance_id": self.book.id,
                },
            ),
            {"operation": operation},
        )

    def test_item_max_progress_uses_runtime(self):
        """An audiobook's total is its runtime, not its (absent) page count."""
        self.assertEqual(self.item.book_max_progress, 600)

    def test_formatted_progress_is_percentage(self):
        """The percentage preference is honoured for audiobooks."""
        self.user.book_comic_manga_progress_percentage = True
        self.user.save(update_fields=["book_comic_manga_progress_percentage"])

        book = Book.objects.get(id=self.book.id)
        BasicMedia.objects.annotate_max_progress([book], MediaTypes.BOOK.value)

        self.assertEqual(book.max_progress, 600)
        self.assertTrue(book.progress_is_percentage)
        self.assertEqual(book.formatted_progress, "25%")

    def test_formatted_progress_falls_back_to_listening_time(self):
        """Without the preference, progress and total both render as h/min."""
        book = Book.objects.get(id=self.book.id)
        BasicMedia.objects.annotate_max_progress([book], MediaTypes.BOOK.value)

        self.assertEqual(book.formatted_progress, "2h 30min")
        self.assertEqual(book.formatted_max_progress, "10h 00min")

    def test_progress_increase_by_percentage(self):
        """With the percentage preference, one step is 1% of the runtime."""
        self.user.book_comic_manga_progress_percentage = True
        self.user.save(update_fields=["book_comic_manga_progress_percentage"])

        self._post("increase")

        self.assertEqual(Book.objects.get(id=self.book.id).progress, 156)

    def test_progress_completes_at_runtime(self):
        """Reaching the runtime completes the audiobook instead of overshooting."""
        self.book.progress = 700
        self.book.save()

        updated_book = Book.objects.get(id=self.book.id)
        self.assertEqual(updated_book.progress, 600)
        self.assertEqual(updated_book.status, Status.COMPLETED.value)
