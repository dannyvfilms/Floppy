from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db.models import Prefetch
from django.test import TestCase
from django.utils import timezone

from app.helpers import progress_activity
from app.models import (
    TV,
    Anime,
    Book,
    Episode,
    Game,
    Item,
    Manga,
    MediaManager,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from events.calendar.helpers import date_parser
from events.models import Event
from users.models import HomeSortChoices, MediaStatusChoices

mock_path = Path(__file__).resolve().parent.parent / "mock_data"


class MediaManagerTests(TestCase):
    """Test case for the MediaManager class."""

    def setUp(self):
        """Set up test data for MediaManager tests."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        # Enable all media types for the user
        for media_type in MediaTypes.values:
            setattr(self.user, f"{media_type.lower()}_enabled", True)
        self.user.save()

        self.movie_item = Item.objects.create(
            media_id="550",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Fight Club",
            image="http://example.com/fightclub.jpg",
        )

        self.anime_item = Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Cowboy Bebop",
            image="http://example.com/bebop.jpg",
        )

        self.game_item = Item.objects.create(
            media_id="1234",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.GAME.value,
            title="The Last of Us",
            image="http://example.com/tlou.jpg",
        )

        self.book_item = Item.objects.create(
            media_id="OL21733390M",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            title="1984",
            image="http://example.com/1984.jpg",
        )

        self.manga_item = Item.objects.create(
            media_id="2",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MANGA.value,
            title="Berserk",
            image="http://example.com/berserk.jpg",
        )

        self.movie = Movie.objects.create(
            item=self.movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            score=9,
        )

        self.anime = Anime.objects.create(
            item=self.anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=10,
            progress=13,
        )

        self.game = Game.objects.create(
            item=self.game_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=7,
            progress=120,
        )

        self.book = Book.objects.create(
            item=self.book_item,
            user=self.user,
            status=Status.PLANNING.value,
            score=0,
        )

        self.manga = Manga.objects.create(
            item=self.manga_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=10,
            progress=100,
        )

        self.season1_item = Item.objects.create(
            media_id="1668",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends",
            image="http://example.com/image.jpg",
            season_number=1,
        )

        self.season1 = Season.objects.create(
            item=self.season1_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=8,
        )

        self.tv = TV.objects.get(user=self.user)

        for i in range(1, 5):
            episode_item = Item.objects.create(
                media_id="1668",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Friends S1E{i}",
                image="http://example.com/image.jpg",
                season_number=1,
                episode_number=i,
            )

            watched_episodes = 3
            if i <= watched_episodes:
                Episode.objects.create(
                    item=episode_item,
                    related_season=self.season1,
                    end_date=datetime(2023, 6, i, 0, 0, tzinfo=UTC),
                )

        for i in range(4, 7):
            Event.objects.create(
                item=self.anime_item,
                content_number=i + 13,
                datetime=timezone.now() + timedelta(days=i),
                notification_sent=False,
            )

    def test_get_historical_models(self):
        """Test the get_historical_models method."""
        manager = MediaManager()
        historical_models = manager.get_historical_models()

        expected_models = [
            f"historical{media_type}" for media_type in MediaTypes.values
        ]
        self.assertEqual(historical_models, expected_models)

    def test_get_media_list_with_status_filter(self):
        """Test the get_media_list method with status filter."""
        manager = MediaManager()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=Status.IN_PROGRESS.value,
            sort_filter="score",
        )

        self.assertEqual(len(media_list), 1)
        self.assertEqual(media_list[0], self.anime)

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )

        self.assertEqual(len(media_list), 1)

    def test_get_media_list_with_completed_date_filter(self):
        """Completed-date filter matches on end_date, not release year."""
        manager = MediaManager()

        movie_completed_date = timezone.localdate()
        Movie.objects.filter(id=self.movie.id).update(
            end_date=timezone.now(),
        )

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="",
            list_sql_filters={
                "completed_date_from": movie_completed_date.isoformat(),
                "completed_date_to": movie_completed_date.isoformat(),
            },
        )
        self.assertEqual(list(media_list), [self.movie])

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="",
            list_sql_filters={
                "completed_date_from": "1999-01-01",
                "completed_date_to": "1999-01-02",
            },
        )
        self.assertEqual(list(media_list), [])

    def test_get_media_list_completed_date_filter_uses_episode_dates_for_tv(self):
        """TV/Season have no persisted end_date; filter via episode Exists."""
        manager = MediaManager()

        season_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="",
            list_sql_filters={
                "completed_date_from": "2023-06-01",
                "completed_date_to": "2023-06-03",
            },
        )
        self.assertEqual(list(season_list), [self.season1])

        tv_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.TV.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="",
            list_sql_filters={
                "completed_date_from": "2023-06-01",
                "completed_date_to": "2023-06-03",
            },
        )
        self.assertEqual(list(tv_list), [self.tv])

        # A range that misses every watched episode excludes the season/show,
        # even though the show's release year (unset here) can't disambiguate.
        season_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="",
            list_sql_filters={
                "completed_date_from": "2024-01-01",
                "completed_date_to": "2024-01-02",
            },
        )
        self.assertEqual(list(season_list), [])

    def test_get_in_progress_excludes_latest_completed(self):
        """Ensure home in-progress list ignores items whose latest status is completed."""
        manager = MediaManager()

        # Make the existing in-progress entry older
        Game.objects.filter(id=self.game.id).update(
            created_at=timezone.now() - timedelta(days=2),
        )

        # Create a newer completed entry for the same item
        completed_entry = Game.objects.create(
            item=self.game_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=200,
            end_date=timezone.now(),
        )
        Game.objects.filter(id=completed_entry.id).update(
            created_at=timezone.now() - timedelta(days=1),
        )

        list_by_type = manager.get_in_progress(
            self.user,
            HomeSortChoices.RECENT,
            items_limit=10,
        )

        self.assertNotIn(MediaTypes.GAME.value, list_by_type)

    def test_get_media_list_with_search(self):
        """Test the get_media_list method with search parameter."""
        manager = MediaManager()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
            search="Cowboy",
        )

        self.assertEqual(len(media_list), 1)

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
            search="Naruto",
        )

        self.assertEqual(len(media_list), 0)

    def test_apply_prefetch_related(self):
        """Test the _apply_prefetch_related method."""
        manager = MediaManager()

        queryset = TV.objects.filter(user=self.user.id)
        prefetched_queryset = manager._apply_prefetch_related(
            queryset,
            MediaTypes.TV.value,
        )

        self.assertTrue(hasattr(prefetched_queryset, "_prefetch_related_lookups"))
        prefetch_lookups = prefetched_queryset._prefetch_related_lookups
        self.assertEqual(len(prefetch_lookups), 4)

        queryset = Season.objects.filter(user=self.user.id)
        prefetched_queryset = manager._apply_prefetch_related(
            queryset,
            MediaTypes.SEASON.value,
        )

        self.assertTrue(hasattr(prefetched_queryset, "_prefetch_related_lookups"))
        prefetch_lookups = prefetched_queryset._prefetch_related_lookups
        self.assertEqual(len(prefetch_lookups), 3)

        queryset = Movie.objects.filter(user=self.user.id)
        prefetched_queryset = manager._apply_prefetch_related(
            queryset,
            MediaTypes.MOVIE.value,
        )

        self.assertTrue(hasattr(prefetched_queryset, "_prefetch_related_lookups"))
        prefetch_lookups = prefetched_queryset._prefetch_related_lookups
        self.assertEqual(len(prefetch_lookups), 2)

    def test_get_media_list_with_prefetch_related(self):
        """Test the get_media_list method with prefetch_related for TV and Season."""
        manager = MediaManager()

        tv_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.TV.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )

        tv_list = list(tv_list)

        for tv in tv_list:
            seasons = list(tv.seasons.all())
            for season in seasons:
                list(season.episodes.all())

        with self.assertNumQueries(0):  # No additional queries should be made
            for tv in tv_list:
                seasons = list(tv.seasons.all())
                for season in seasons:
                    list(season.episodes.all())

        season_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )

        season_list = list(season_list)

        for season in season_list:
            list(season.episodes.all())

        with self.assertNumQueries(0):  # No additional queries should be made
            for season in season_list:
                list(season.episodes.all())

    def test_sort_media_list(self):
        """Test the _sort_media_list method."""
        manager = MediaManager()

        season2_item = Item.objects.create(
            media_id="1668",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends Season 2",
            image="http://example.com/image.jpg",
            season_number=2,
        )

        season2 = Season.objects.create(
            item=season2_item,
            related_tv=self.tv,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=7,
        )

        for i in range(1, 3):
            episode_item = Item.objects.create(
                media_id="1668",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Friends S2E{i}",
                image="http://example.com/image.jpg",
                season_number=2,
                episode_number=i,
            )

            Episode.objects.create(
                item=episode_item,
                related_season=season2,
                end_date=datetime(2023, 7, i, 0, 0, tzinfo=UTC),
            )

        season3_item = Item.objects.create(
            media_id="1668",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Friends Season 3",
            image="http://example.com/image.jpg",
            season_number=3,
        )

        Season.objects.create(
            item=season3_item,
            related_tv=self.tv,
            user=self.user,
            status=Status.PLANNING.value,
            score=0,
        )

        queryset = Season.objects.filter(user=self.user).select_related("item")
        queryset = manager._apply_prefetch_related(queryset, MediaTypes.SEASON.value)

        sorted_queryset = manager._sort_media_list(
            queryset,
            "start_date",
            MediaTypes.SEASON.value,
        )
        seasons = list(sorted_queryset)

        self.assertEqual(seasons[0].item.title, "Friends")
        self.assertEqual(seasons[1].item.title, "Friends Season 2")
        self.assertEqual(seasons[2].item.title, "Friends Season 3")

        sorted_queryset = manager._sort_media_list(
            queryset,
            "end_date",
            MediaTypes.SEASON.value,
        )
        seasons = list(sorted_queryset)

        self.assertEqual(seasons[0].item.title, "Friends Season 2")
        self.assertEqual(seasons[1].item.title, "Friends")
        self.assertEqual(seasons[2].item.title, "Friends Season 3")

        sorted_queryset = manager._sort_media_list(
            queryset,
            "score",
            MediaTypes.SEASON.value,
        )
        seasons = list(sorted_queryset)

        self.assertEqual(seasons[0].score, 8)  # Season 1
        self.assertEqual(seasons[1].score, 7)  # Season 2
        self.assertEqual(seasons[2].score, 0)  # Season 3

        tv_queryset = TV.objects.filter(user=self.user).select_related("item")
        tv_queryset = manager._apply_prefetch_related(tv_queryset, MediaTypes.TV.value)

        sorted_tv = manager._sort_media_list(
            tv_queryset,
            "progress",
            MediaTypes.TV.value,
        )
        tv_shows = list(sorted_tv)

        self.assertEqual(tv_shows[0].item.title, "Friends")

        sorted_tv = manager._sort_media_list(
            tv_queryset,
            "start_date",
            MediaTypes.TV.value,
        )
        tv_shows = list(sorted_tv)

        self.assertEqual(tv_shows[0].item.title, "Friends")

        movie_queryset = Movie.objects.filter(user=self.user).select_related("item")
        sorted_movies = manager._sort_media_list(
            movie_queryset,
            "title",
            MediaTypes.MOVIE.value,
        )
        movies = list(sorted_movies)

        self.assertEqual(movies[0].item.title, "Fight Club")

    def test_get_media_list_sort_by_item_field(self):
        """Test the get_media_list method with sorting by item field."""
        manager = MediaManager()

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="title",
        )

        self.assertEqual(media_list[0], self.movie)

    def test_get_media_list_sort_by_regular_field(self):
        """Test the get_media_list method with sorting by regular field."""
        manager = MediaManager()

        anime_item2 = Item.objects.create(
            media_id="5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Naruto",
            image="http://example.com/naruto.jpg",
        )

        anime2 = Anime.objects.create(
            item=anime_item2,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=6,
        )

        media_list = manager.get_media_list(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            status_filter=MediaStatusChoices.ALL,
            sort_filter="score",
        )

        self.assertEqual(media_list[0], self.anime)
        self.assertEqual(media_list[-1], anime2)

    def test_get_media_types_to_process(self):
        """Test the _get_media_types_to_process method."""
        manager = MediaManager()

        media_types = manager._get_media_types_to_process(
            self.user,
            MediaTypes.ANIME.value,
        )
        self.assertEqual(media_types, [MediaTypes.ANIME.value])

        media_types = manager._get_media_types_to_process(self.user, None)

        self.assertNotIn(MediaTypes.TV.value, media_types)
        self.assertIn(MediaTypes.ANIME.value, media_types)
        self.assertIn(MediaTypes.MOVIE.value, media_types)
        self.assertIn(MediaTypes.GAME.value, media_types)
        self.assertIn(MediaTypes.BOOK.value, media_types)
        self.assertIn(MediaTypes.MANGA.value, media_types)

        # Disable some media types
        self.user.anime_enabled = False
        self.user.manga_enabled = False
        self.user.save()

        media_types = manager._get_media_types_to_process(self.user, None)
        self.assertNotIn(MediaTypes.ANIME.value, media_types)
        self.assertNotIn(MediaTypes.MANGA.value, media_types)
        self.assertIn(MediaTypes.MOVIE.value, media_types)

    def test_get_media_types_to_process_keeps_seasons_on_home_when_tv_enabled(self):
        """Home processing should include seasons when TV is enabled."""
        manager = MediaManager()

        self.user.tv_enabled = True
        self.user.season_enabled = False
        self.user.save(update_fields=["tv_enabled", "season_enabled"])

        media_types = manager._get_media_types_to_process(self.user, None)
        self.assertIn(MediaTypes.SEASON.value, media_types)
        self.assertNotIn(MediaTypes.TV.value, media_types)

        self.user.tv_enabled = False
        self.user.season_enabled = False
        self.user.save(update_fields=["tv_enabled", "season_enabled"])

        media_types = manager._get_media_types_to_process(self.user, None)
        self.assertNotIn(MediaTypes.SEASON.value, media_types)
        self.assertNotIn(MediaTypes.TV.value, media_types)

    def test_annotate_next_event(self):
        """Test the _annotate_next_event method."""
        manager = MediaManager()

        queryset = Anime.objects.filter(user=self.user.id).select_related("item")
        anime_list = list(queryset)

        # Prefetch events
        for anime in anime_list:
            anime.item.prefetched_events = list(Event.objects.filter(item=anime.item))

        # Annotate next_event
        manager._annotate_next_event(anime_list)

        self.assertIsNotNone(anime_list[0].next_event)
        self.assertEqual(anime_list[0].next_event.item, self.anime_item)

        anime_item2 = Item.objects.create(
            media_id="5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Naruto",
            image="http://example.com/naruto.jpg",
        )

        Anime.objects.create(
            item=anime_item2,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=6,
        )

        Event.objects.create(
            item=anime_item2,
            content_number=1,
            datetime=timezone.now() - timedelta(days=1),
            notification_sent=True,
        )

        queryset = Anime.objects.filter(
            user=self.user.id,
            item=anime_item2,
        ).select_related("item")
        anime_list = list(queryset)

        # Prefetch events
        for anime in anime_list:
            anime.item.prefetched_events = list(Event.objects.filter(item=anime.item))

        # Annotate next_event
        manager._annotate_next_event(anime_list)

        self.assertIsNone(anime_list[0].next_event)

    def test_annotate_next_event_keeps_date_only_release_until_day_ends(self):
        """Today's date-only episode is still the next event, not a past one."""
        manager = MediaManager()
        item = Item.objects.create(
            media_id="date-only-next-event",
            source=Sources.TMDB.value,
            media_type=MediaTypes.ANIME.value,
            title="Date Only Next Event",
            image="http://example.com/date-only.jpg",
        )
        anime = Anime.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        today = timezone.localdate()
        event = Event.objects.create(
            item=item,
            content_number=1,
            datetime=date_parser(today),
        )
        item.prefetched_events = [event]
        now = datetime(today.year, today.month, today.day, 14, tzinfo=UTC)

        with patch("django.utils.timezone.now", return_value=now):
            manager._annotate_next_event([anime])

        self.assertEqual(anime.next_event, event)

    def test_released_episode_count_prefers_a_precise_event_over_item_date(self):
        """A date-only item must not release an episode before its precise event."""
        manager = MediaManager()
        tv_item = Item.objects.create(
            media_id="greys-1588",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Grey's Anatomy",
            image="http://example.com/greys.jpg",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="greys-1588",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Grey's Anatomy Season 23",
            image="http://example.com/greys-season.jpg",
            season_number=23,
        )
        Season.objects.create(
            item=season_item,
            related_tv=tv,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        Item.objects.create(
            media_id="greys-1588",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Collide",
            image="http://example.com/greys-episode.jpg",
            season_number=23,
            episode_number=1,
            release_datetime=date_parser("2026-10-15"),
        )
        Event.objects.create(
            item=season_item,
            content_number=1,
            datetime=datetime(2026, 10, 16, 2, 0, tzinfo=UTC),
        )

        with timezone.override("Europe/Lisbon"):
            manager._annotate_tv_released_episodes(
                [tv],
                datetime(2026, 10, 16, 1, 0, tzinfo=UTC),
            )
            self.assertIsNone(tv.max_progress)

            manager._annotate_tv_released_episodes(
                [tv],
                datetime(2026, 10, 16, 2, 0, tzinfo=UTC),
            )
            self.assertEqual(tv.max_progress, 1)

    def test_released_episode_count_ignores_year_one_unknown_dates(self):
        """Undated episodes must not crash the count west of UTC (#1717)."""
        manager = MediaManager()
        tv_item = Item.objects.create(
            media_id="262819",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="LOL: Last One Laughing UK",
            image="http://example.com/lol.jpg",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="262819",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="LOL: Last One Laughing UK Season 3",
            image="http://example.com/lol-season.jpg",
            season_number=3,
        )
        Season.objects.create(
            item=season_item,
            related_tv=tv,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        Event.objects.create(
            item=season_item,
            content_number=9,
            datetime=datetime(1, 1, 1, tzinfo=UTC),
        )
        for number in (1, 2):
            Event.objects.create(
                item=season_item,
                content_number=number,
                datetime=datetime(2026, 1, 1, tzinfo=UTC),
            )

        with timezone.override("America/Toronto"):
            manager._annotate_tv_released_episodes(
                [tv],
                datetime(2026, 10, 16, 2, 0, tzinfo=UTC),
            )

        self.assertEqual(tv.max_progress, 2)

    def test_sort_in_progress_media(self):
        """Test the _sort_in_progress_media method."""
        manager = MediaManager()

        anime_list = []

        # Anime with next event and high completion
        anime1 = self.anime
        anime1.max_progress = 20
        anime1.progress = 13
        anime1.next_event = Event.objects.filter(item=self.anime_item).first()
        anime_list.append(anime1)

        # Anime with no next event and low completion
        anime_item2 = Item.objects.create(
            media_id="5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Naruto",
            image="http://example.com/naruto.jpg",
        )

        anime2 = Anime.objects.create(
            item=anime_item2,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=6,
            progress=5,
        )
        anime2.max_progress = 100
        anime2.next_event = None
        anime_list.append(anime2)

        # Anime with next event and medium completion
        anime_item3 = Item.objects.create(
            media_id="6",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Attack on Titan",
            image="http://example.com/aot.jpg",
        )

        anime3 = Anime.objects.create(
            item=anime_item3,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=9,
            progress=30,
        )
        anime3.max_progress = 50
        anime3.next_event = Event.objects.create(
            item=anime_item3,
            content_number=31,
            datetime=timezone.now() + timedelta(days=10),  # Further in the future
            notification_sent=False,
        )
        anime_list.append(anime3)

        sorted_list = manager._sort_in_progress_media(anime_list, "upcoming")
        # Items with next_event should come first, sorted by datetime
        self.assertEqual(sorted_list, [anime1, anime3, anime2])

        sorted_list = manager._sort_in_progress_media(anime_list, "title")
        self.assertEqual(
            sorted_list,
            sorted(anime_list, key=lambda x: x.item.title.lower()),
        )

        sorted_list = manager._sort_in_progress_media(anime_list, "completion")
        self.assertEqual(sorted_list, [anime1, anime3, anime2])

        sorted_list = manager._sort_in_progress_media(anime_list, "episodes_left")
        self.assertEqual(sorted_list, [anime1, anime3, anime2])

        sorted_list = manager._sort_in_progress_media(anime_list, sort_by="recent")
        self.assertEqual(sorted_list, [anime3, anime2, anime1])

    def test_sort_in_progress_media_recent_excludes_unstarted_created_at(self):
        """Regression for #990: a zero-progress row's created_at must not
        outrank an actively-watched row's progressed_at in the Recent sort.
        """
        manager = MediaManager()

        # Actively-watched: real progress, older progressed_at.
        watched_item = Item.objects.create(
            media_id="990-watched",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Silo",
        )
        watched = Anime.objects.create(
            item=watched_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=5,
        )
        watched.progressed_at = timezone.now() - timedelta(days=5)
        watched.created_at = timezone.now() - timedelta(days=10)
        watched.max_progress = 10
        watched.next_event = None

        # Auto-created, never watched: no progress, but a newer created_at.
        unstarted_item = Item.objects.create(
            media_id="990-unstarted",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Sakamoto Days",
        )
        unstarted = Anime.objects.create(
            item=unstarted_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=0,
        )
        unstarted.progressed_at = None
        unstarted.created_at = timezone.now() - timedelta(days=1)
        unstarted.max_progress = 10
        unstarted.next_event = None

        sorted_list = manager._sort_in_progress_media(
            [unstarted, watched], sort_by="recent"
        )
        self.assertEqual(sorted_list, [watched, unstarted])

    def test_sort_in_progress_media_recent_puts_unplayed_planning_last(self):
        """Regression for #1797: a just-added planned row keeps its creation
        progress time in the database, and must not outrank a row that was
        actually progressed days ago.
        """
        manager = MediaManager()

        watched_item = Item.objects.create(
            media_id="1797-watched",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Watched Days Ago",
        )
        watched = Anime.objects.create(
            item=watched_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=5,
        )
        watched.progressed_at = timezone.now() - timedelta(days=5)
        watched.created_at = timezone.now() - timedelta(days=10)
        watched.max_progress = 10
        watched.next_event = None

        # A new planned row: nothing recorded against it, so the field
        # default leaves progressed_at at its creation time (now).
        planned_item = Item.objects.create(
            media_id="1797-planned",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Just Added To Planning",
        )
        planned = Anime.objects.create(
            item=planned_item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=0,
        )
        planned.max_progress = 10
        planned.next_event = None
        # The field default really does leave a creation progress time;
        # without it this test would pass against the old code too.
        self.assertIsNotNone(planned.progressed_at)
        self.assertGreater(planned.progressed_at, watched.progressed_at)

        sorted_list = manager._sort_in_progress_media(
            [planned, watched], sort_by="recent"
        )
        self.assertEqual(sorted_list, [watched, planned])

    def test_last_watched_skips_dropped_entry_with_no_dates(self):
        """Regression for #2740: clearing a dropped entry's dates with "Don't
        remember" must not show the logging time in their place, in the card
        date or in either Last Watched sort.
        """
        manager = MediaManager()
        logged = timezone.now()

        def dropped(media_id, **dates):
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.MANUAL.value,
                media_type=MediaTypes.ANIME.value,
                title=media_id,
            )
            entry = Anime.objects.create(
                item=item, user=self.user, status=Status.DROPPED.value, **dates
            )
            Anime.objects.filter(pk=entry.pk).update(progressed_at=logged)
            entry.refresh_from_db()
            return entry

        undated = dropped("2740-undated")
        started = dropped("2740-started", start_date=logged - timedelta(days=9))

        self.assertIsNone(progress_activity(undated))
        self.assertEqual(progress_activity(started), logged)

        manager._aggregate_item_data(undated, [undated])
        self.assertIsNone(undated.aggregated_last_watched)

        queryset = Anime.objects.filter(pk__in=[undated.pk, started.pk])
        ordered = manager._sort_generic_media_list(queryset, "last_watched", "desc")
        self.assertEqual(list(ordered), [started, undated])
        annotated = queryset.annotate(
            watched=manager._aggregated_sort_subquery(
                Anime, self.user, MediaTypes.ANIME.value, "last_watched"
            )
        ).values_list("pk", "watched")
        self.assertEqual(dict(annotated), {undated.pk: None, started.pk: logged})

    def test_sort_in_progress_media_completion_uses_completed_count_for_tv(self):
        """Regression for #527: completion sort should use watched count, not position."""
        manager = MediaManager()

        # Skip-ahead season: only episode 9 of 10 watched (furthest position is
        # high, but only 1 episode actually watched).
        skip_ahead_item = Item.objects.create(
            media_id="8892",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Skip Ahead Show",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        skip_ahead_season = Season.objects.create(
            item=skip_ahead_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        ep9_item = Item.objects.create(
            media_id="8892",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Skip Ahead Show",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=9,
        )
        Episode.objects.create(
            item=ep9_item,
            related_season=skip_ahead_season,
            end_date=datetime(2023, 6, 9, 0, 0, tzinfo=UTC),
        )
        skip_ahead_season.max_progress = 10

        # In-order season: episodes 1-3 of 10 watched (lower furthest position,
        # but more episodes actually watched).
        in_order_item = Item.objects.create(
            media_id="8893",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="In Order Show",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        in_order_season = Season.objects.create(
            item=in_order_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        for ep_num in (1, 2, 3):
            item = Item.objects.create(
                media_id="8893",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title="In Order Show",
                image="http://example.com/image.jpg",
                season_number=1,
                episode_number=ep_num,
            )
            Episode.objects.create(
                item=item,
                related_season=in_order_season,
                end_date=datetime(2023, 6, ep_num, 0, 0, tzinfo=UTC),
            )
        in_order_season.max_progress = 10

        sorted_list = manager._sort_in_progress_media(
            [skip_ahead_season, in_order_season],
            "completion",
        )

        # By furthest position (9/10=90% vs 3/10=30%) skip_ahead would sort
        # first; by actual watched count (1/10=10% vs 3/10=30%) it should not.
        self.assertEqual(sorted_list, [in_order_season, skip_ahead_season])

    def _mal_anime(self, media_id, status, provider_episode_count=12):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title=f"MAL {media_id}",
            image="http://example.com/mal.jpg",
            status=status,
            provider_episode_count=provider_episode_count,
            runtime_minutes=24,
        )
        return Anime.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=1,
        )

    def test_annotate_max_progress_finished_anime_without_events(self):
        """A finished MAL anime with no schedule events uses its episode count."""
        anime = self._mal_anime("9001", "Finished")

        MediaManager().annotate_max_progress([anime], MediaTypes.ANIME.value)

        self.assertEqual(anime.max_progress, 12)
        self.assertEqual(anime.total_runtime_minutes, 12 * 24)
        self.assertNotEqual(anime.formatted_total_runtime, "--")

    def test_annotate_max_progress_airing_anime_without_events(self):
        """An airing anime waits for real events instead of the planned total."""
        anime = self._mal_anime("9002", "Airing")

        MediaManager().annotate_max_progress([anime], MediaTypes.ANIME.value)

        self.assertIsNone(anime.max_progress)

    def test_annotate_max_progress_anime_events_beat_episode_count(self):
        """Released events stay authoritative over the provider episode count."""
        anime = self._mal_anime("9003", "Finished")
        Event.objects.create(
            item=anime.item,
            content_number=10,
            datetime=timezone.now() - timedelta(days=1),
        )

        MediaManager().annotate_max_progress([anime], MediaTypes.ANIME.value)

        self.assertEqual(anime.max_progress, 10)

    def test_released_counts_use_episode_count_for_continued_numbering(self):
        """A season numbered 51-100 has 50 episodes, not 100 (#1754)."""
        past = timezone.now() - timedelta(days=30)
        show_id = "anime-continued"
        tv_item = Item.objects.create(
            media_id=show_id,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Continued Numbering",
            image="http://example.com/tv.jpg",
        )
        tv = TV.objects.create(item=tv_item, user=self.user, status=Status.IN_PROGRESS.value)
        seasons = []
        for season_number, first in ((1, 1), (2, 51)):
            season_item = Item.objects.create(
                media_id=show_id,
                source=Sources.MANUAL.value,
                media_type=MediaTypes.SEASON.value,
                title="Continued Numbering",
                image="http://example.com/tv.jpg",
                season_number=season_number,
            )
            seasons.append(
                Season.objects.create(
                    item=season_item,
                    user=self.user,
                    related_tv=tv,
                    status=Status.IN_PROGRESS.value,
                ),
            )
            for number in range(first, first + 50):
                Item.objects.create(
                    media_id=show_id,
                    source=Sources.MANUAL.value,
                    media_type=MediaTypes.EPISODE.value,
                    title="Continued Numbering",
                    image="http://example.com/tv.jpg",
                    season_number=season_number,
                    episode_number=number,
                    release_datetime=past,
                )

        manager = MediaManager()
        manager._annotate_season_released_episodes(seasons, timezone.now())
        manager._annotate_tv_released_episodes([tv], timezone.now())

        self.assertEqual([season.max_progress for season in seasons], [50, 50])
        self.assertEqual(tv.max_progress, 100)

    def test_annotate_max_progress(self):
        """Test the annotate_max_progress method."""
        manager = MediaManager()

        movie_list = list(Movie.objects.filter(user=self.user.id))
        manager.annotate_max_progress(movie_list, MediaTypes.MOVIE.value)
        self.assertEqual(movie_list[0].max_progress, 1)

        anime_list = list(
            Anime.objects.filter(user=self.user.id).select_related("item"),
        )

        Event.objects.create(
            item=self.anime_item,
            content_number=20,
            datetime=timezone.now() - timedelta(days=20),
            notification_sent=True,
        )

        # Prefetch events
        for anime in anime_list:
            anime.item.prefetched_events = list(Event.objects.filter(item=anime.item))

        manager.annotate_max_progress(anime_list, MediaTypes.ANIME.value)
        self.assertEqual(anime_list[0].max_progress, 20)

        tv_list = TV.objects.filter(user=self.user.id)

        for number in range(1, 11):
            Event.objects.create(
                item=self.season1_item,
                content_number=number,
                datetime=timezone.now() - timedelta(days=10),
            )

        # Prefetch events
        tv_list = tv_list.prefetch_related(
            Prefetch(
                "seasons__item__event_set",
                queryset=Event.objects.all(),
                to_attr="prefetched_events",
            ),
        )

        manager._annotate_tv_released_episodes(tv_list, timezone.now())
        self.assertEqual(tv_list[0].max_progress, 10)

    @patch("app.models.providers.services.get_media_metadata")
    def test_annotate_max_progress_for_books_uses_stored_pages_only(
        self, mock_get_media_metadata
    ):
        manager = MediaManager()

        self.book_item.number_of_pages = None
        self.book_item.save(update_fields=["number_of_pages"])

        book_list = list(Book.objects.filter(user=self.user.id).select_related("item"))
        manager.annotate_max_progress(book_list, MediaTypes.BOOK.value)

        self.assertIsNone(book_list[0].max_progress)
        mock_get_media_metadata.assert_not_called()

        self.book_item.number_of_pages = 328
        self.book_item.save(update_fields=["number_of_pages"])
        mock_get_media_metadata.reset_mock()

        book_list = list(Book.objects.filter(user=self.user.id).select_related("item"))
        manager.annotate_max_progress(book_list, MediaTypes.BOOK.value)

        self.assertEqual(book_list[0].max_progress, 328)
        mock_get_media_metadata.assert_not_called()

    def test_get_in_progress(self):
        """Test the get_in_progress method."""
        manager = MediaManager()

        Event.objects.create(
            item=self.anime_item,
            content_number=20,
            datetime=timezone.now() - timedelta(days=20),
            notification_sent=True,
        )

        in_progress = manager.get_in_progress(
            user=self.user,
            sort_by="title",
            items_limit=10,
        )

        self.assertIn(MediaTypes.ANIME.value, in_progress)
        self.assertEqual(len(in_progress[MediaTypes.ANIME.value]["items"]), 1)
        self.assertEqual(in_progress[MediaTypes.ANIME.value]["total"], 1)

        in_progress = manager.get_in_progress(
            user=self.user,
            sort_by="title",
            items_limit=5,
        )

        self.assertIn(MediaTypes.ANIME.value, in_progress)
        self.assertIn(MediaTypes.GAME.value, in_progress)
        self.assertIn(MediaTypes.MANGA.value, in_progress)
        self.assertNotIn(MediaTypes.MOVIE.value, in_progress)  # Completed
        self.assertNotIn(MediaTypes.BOOK.value, in_progress)  # Planned

        for i in range(10):
            anime_item = Item.objects.create(
                media_id=f"100{i}",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.ANIME.value,
                title=f"Test Anime {i}",
                image=f"http://example.com/anime{i}.jpg",
            )

            Anime.objects.create(
                item=anime_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )

        in_progress = manager.get_in_progress(
            user=self.user,
            sort_by="title",
            items_limit=5,
        )

        self.assertEqual(len(in_progress[MediaTypes.ANIME.value]["items"]), 5)
        self.assertEqual(
            in_progress[MediaTypes.ANIME.value]["total"],
            11,
        )  # 1 original + 10 new

        in_progress = manager.get_in_progress(
            user=self.user,
            sort_by="title",
            items_limit=5,
            specific_media_type=MediaTypes.ANIME.value,
        )

        self.assertEqual(
            len(in_progress[MediaTypes.ANIME.value]["items"]),
            6,
        )  # 11 total - 5 offset
        self.assertEqual(in_progress[MediaTypes.ANIME.value]["total"], 11)

    def test_get_media(self):
        """Test the get_media method."""
        manager = MediaManager()

        tv = manager.get_media(
            user=self.user,
            media_type=MediaTypes.TV.value,
            instance_id=self.tv.id,
        )

        self.assertEqual(tv, self.tv)

        season = manager.get_media(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            instance_id=self.season1.id,
        )

        self.assertEqual(season, self.season1)

        episode = manager.get_media(
            user=self.user,
            media_type=MediaTypes.EPISODE.value,
            instance_id=self.season1.episodes.first().id,
        )

        self.assertIsNotNone(episode)
        self.assertEqual(episode.item.episode_number, 1)

        with self.assertRaises(Movie.DoesNotExist):
            manager.get_media(
                user=self.user,
                media_type=MediaTypes.MOVIE.value,
                instance_id=9999,  # Non-existent ID
            )

    def test_filter_media(self):
        """Test the filter_media method."""
        manager = MediaManager()

        tv = manager.filter_media(
            user=self.user,
            media_id="1668",
            media_type=MediaTypes.TV.value,
            source=Sources.MANUAL.value,
        ).first()

        self.assertEqual(tv, self.tv)

        season = manager.filter_media(
            user=self.user,
            media_id="1668",
            media_type=MediaTypes.SEASON.value,
            source=Sources.MANUAL.value,
            season_number=1,
        ).first()

        self.assertEqual(season, self.season1)

        episode = manager.filter_media(
            user=self.user,
            media_id="1668",
            media_type=MediaTypes.EPISODE.value,
            source=Sources.MANUAL.value,
            season_number=1,
            episode_number=1,
        ).first()

        self.assertIsNotNone(episode)
        self.assertEqual(episode.item.episode_number, 1)

        non_existent = manager.filter_media(
            user=self.user,
            media_id="9999",
            media_type=MediaTypes.MOVIE.value,
            source=Sources.MANUAL.value,
        ).first()

        self.assertIsNone(non_existent)
