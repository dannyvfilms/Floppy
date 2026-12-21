from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from app.models import (
    Album,
    Artist,
    Book,
    Game,
    Item,
    MediaTypes,
    Movie,
    Music,
    Podcast,
    PodcastEpisode,
    PodcastPlay,
    PodcastShow,
    Sources,
    Status,
    Video,
)
from app.statistics_cache import get_statistics_data
from app.statistics_insights import build_insights
from app.statistics_scope import scope_statistics_data
from app.statistics_streaks import (
    append_day_run,
    range_context,
    streak_from_runs,
)


def days_ago(today, offsets):
    numbers = sorted((today - timedelta(days=offset) - date(1970, 1, 1)).days for offset in offsets)
    runs = []
    for number in numbers:
        append_day_run(runs, number)
    return runs


class StreakModelTests(SimpleTestCase):
    def test_gaps_duplicates_and_live_yesterday_grace(self):
        today = date(2026, 6, 10)
        context = range_context(today - timedelta(days=9), today, today=today)
        self.assertTrue(context["live"])
        runs = days_ago(today, [3, 3, 2, 1])
        streak = streak_from_runs(runs, context)
        self.assertEqual(streak["longest_streak"], 3)
        self.assertEqual(streak["current_streak"], 3)
        self.assertEqual(streak["current_streak_end"], "2026-06-09")
        self.assertEqual(streak["active_days"], 3)

        extended = streak_from_runs(
            days_ago(today, [3, 3, 2, 1, 0]), context
        )
        self.assertEqual(extended["current_streak"], 4)
        self.assertEqual(extended["current_streak_start"], "2026-06-07")

        broken = streak_from_runs(days_ago(today, [3, 2]), context)
        self.assertEqual(broken["current_streak"], 0)
        self.assertEqual(broken["longest_streak"], 2)

    def test_historical_end_day_and_clipping(self):
        end = date(2026, 5, 31)
        context = range_context(date(2026, 5, 1), end, today=date(2026, 6, 10))
        self.assertFalse(context["live"])
        active_every_day = days_ago(end, range(40))
        streak = streak_from_runs(active_every_day, context)
        self.assertEqual(streak["longest_streak"], 31)
        self.assertEqual(streak["current_streak"], 31)
        self.assertEqual(streak["longest_streak_start"], "2026-05-01")
        self.assertEqual(streak["longest_streak_end"], "2026-05-31")

        no_end_day = days_ago(end, range(1, 10))
        streak = streak_from_runs(no_end_day, context)
        self.assertEqual(streak["current_streak"], 0)
        self.assertEqual(streak["longest_streak"], 9)

    def test_longest_tie_prefers_most_recent_record(self):
        today = date(2026, 6, 10)
        context = range_context(today - timedelta(days=20), today, today=today)
        runs = days_ago(today, [15, 16, 17, 3, 4, 5])
        streak = streak_from_runs(runs, context)
        self.assertEqual(streak["longest_streak"], 3)
        self.assertEqual(streak["longest_streak_end"], "2026-06-07")


class StreakIntegrationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="streak-user", password="password123"
        )
        self.today = timezone.localdate()

    def tearDown(self):
        cache.clear()

    def _when(self, offset, hour=12):
        tz = timezone.get_current_timezone()
        return timezone.make_aware(
            datetime.combine(self.today - timedelta(days=offset), datetime.min.time()),
            tz,
        ) + timedelta(hours=hour)

    def _stats(self):
        return get_statistics_data(self.user, None, None)

    def test_summary_and_streak_insight_share_calendar_day_semantics(self):
        yesterday = self._when(1)
        movie_item = Item.objects.create(
            media_id="m1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Yesterday Movie",
            runtime_minutes=0,
        )
        for _ in range(2):
            Movie.objects.create(
                user=self.user,
                item=movie_item,
                status=Status.COMPLETED.value,
                end_date=yesterday,
            )

        book_item = Item.objects.create(
            media_id="b1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            title="Reading Book",
            number_of_pages=300,
        )
        book = Book.objects.create(
            user=self.user,
            item=book_item,
            status=Status.IN_PROGRESS.value,
            progress=0,
        )
        book.progress = 30
        book.reading_time = 20
        book.save()

        data = self._stats()
        summary = data["summary_stats_by_type"]
        self.assertEqual(summary["all"]["current_streak"], 2)
        self.assertEqual(summary["all"]["longest_streak"], 2)
        self.assertEqual(summary["movie"]["current_streak"], 1)
        self.assertEqual(summary["book"]["current_streak"], 1)
        self.assertEqual(data["streaks"]["overall"]["current_streak"], 2)
        self.assertEqual(
            build_insights(data, self.user)["streaks"]["overall"]["current_streak"], 2
        )

    def test_non_consumption_writes_do_not_qualify(self):
        item = Item.objects.create(
            media_id="plan",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            title="Planning Book",
            number_of_pages=300,
        )
        book = Book.objects.create(
            user=self.user,
            item=item,
            status=Status.PLANNING.value,
            progress=0,
        )
        book.status = Status.COMPLETED.value
        book.score = 8
        book.save()
        data = self._stats()
        self.assertEqual(data["streaks"]["overall"]["longest_streak"], 0)

    def test_multi_day_game_span_counts_only_its_activity_anchor(self):
        item = Item.objects.create(
            media_id="g1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.GAME.value,
            title="Spanning Game",
        )
        Game.objects.create(
            user=self.user,
            item=item,
            status=Status.IN_PROGRESS.value,
            progress=600,
            start_date=self._when(5),
            end_date=self._when(2),
        )
        data = self._stats()
        game = data["summary_stats_by_type"]["game"]
        self.assertEqual(game["longest_streak"], 1)
        self.assertEqual(game["longest_streak_end"], (self.today - timedelta(days=2)).isoformat())

    def test_inferred_podcast_date_is_excluded_but_dated_zero_duration_play_counts(self):
        show = PodcastShow.objects.create(
            podcast_uuid="show-streak", title="Show", slug="show"
        )
        for key, inferred in (("real", False), ("inferred", True)):
            item = Item.objects.create(
                media_id=key,
                source=Sources.MANUAL.value,
                media_type=MediaTypes.PODCAST.value,
                title=key,
            )
            episode = PodcastEpisode.objects.create(
                show=show, episode_uuid=f"ep-{key}", title=f"Episode {key}"
            )
            podcast = Podcast.objects.create(
                user=self.user, item=item, show=show, episode=episode,
                status=Status.COMPLETED.value,
            )
            PodcastPlay.objects.create(
                podcast=podcast,
                status=Status.COMPLETED.value,
                end_date=self._when(3 if inferred else 1),
                progress=0,
                is_end_date_inferred=inferred,
            )
        data = self._stats()
        self.assertEqual(data["streaks"]["overall"]["longest_streak"], 1)
        self.assertEqual(
            data["streaks"]["overall"]["latest_activity"],
            (self.today - timedelta(days=1)).isoformat(),
        )

    def test_streak_payload_ranks_distinct_titles_and_top_content(self):
        for index, offset in enumerate((1, 2, 3)):
            item = Item.objects.create(
                media_id=f"director-{index}",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Film {index}",
            )
            for day_offset in range(offset):
                Movie.objects.create(
                    user=self.user,
                    item=item,
                    status=Status.COMPLETED.value,
                    end_date=self._when(day_offset),
                )
        data = self._stats()
        streaks = data["streaks"]
        rows = streaks["by_type"]["movie"]["rankings"]["title"]
        self.assertEqual([row["title"] for row in rows], ["Film 2", "Film 1", "Film 0"])
        self.assertEqual(streaks["by_type"]["movie"]["rankings"]["title"][1]["longest_streak"], 2)
        self.assertEqual(len(streaks["top_content"]), 1)
        self.assertEqual(streaks["top_content"][0]["title"], "Film 2")

    def test_identical_streaks_keep_distinct_titles_and_top_content_stays_one_per_type(self):
        for index in range(2):
            item = Item.objects.create(
                media_id=f"tie-{index}",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Tie {index}",
            )
            for offset in (1, 2):
                Movie.objects.create(
                    user=self.user,
                    item=item,
                    status=Status.COMPLETED.value,
                    end_date=self._when(offset),
                )
        rows = self._stats()["streaks"]["by_type"]["movie"]["rankings"]["title"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["longest_streak"], rows[1]["longest_streak"])
        self.assertEqual(
            len(self._stats()["streaks"]["top_content"]), 1
        )

    def test_music_track_album_and_artist_groupings_union_the_same_days(self):
        artist = Artist.objects.create(name="Streak Artist")
        album = Album.objects.create(title="Streak Album", artist=artist)
        for index, offset in enumerate((1, 2)):
            item = Item.objects.create(
                media_id=f"track-{index}",
                source=Sources.MUSICBRAINZ.value,
                media_type=MediaTypes.MUSIC.value,
                title=f"Track {index}",
            )
            Music.objects.create(
                user=self.user,
                item=item,
                artist=artist,
                album=album,
                status=Status.COMPLETED.value,
                progress=1,
                end_date=self._when(offset),
            )
        music = self._stats()["streaks"]["by_type"]["music"]
        self.assertEqual(music["grouping"], "track")
        self.assertEqual(len(music["rankings"]["track"]), 2)
        self.assertEqual(len(music["rankings"]["album"]), 1)
        self.assertEqual(len(music["rankings"]["artist"]), 1)
        self.assertEqual(music["rankings"]["album"][0]["longest_streak"], 2)
        self.assertEqual(music["rankings"]["artist"][0]["longest_streak"], 2)

    def test_video_channel_grouping_is_scoped_to_the_video_drilldown(self):
        channel = "Streak Channel"
        for index, offset in enumerate((1, 2)):
            item = Item.objects.create(
                media_id=f"video-{index}",
                source=Sources.YOUTUBE.value,
                media_type=MediaTypes.VIDEO.value,
                title=f"Video {index}",
            )
            video = Video.objects.create(
                user=self.user,
                item=item,
                channel=channel,
                status=Status.COMPLETED.value,
            )
            video.upsert_play(f"youtube:video-{index}:{offset}", 60, end_date=self._when(offset))
        payload = self._stats()["streaks"]
        video = payload["by_type"]["video"]
        self.assertEqual(video["grouping"], "video")
        self.assertEqual(len(video["rankings"]["video"]), 2)
        self.assertEqual(len(video["rankings"]["channel"]), 1)
        self.assertEqual(video["rankings"]["channel"][0]["title"], channel)
        self.assertEqual(video["rankings"]["channel"][0]["longest_streak"], 2)
        self.assertEqual(payload["top_content"][0]["grouping"], "video")

    def test_historical_range_requires_activity_on_its_end_day_and_clips(self):
        item = Item.objects.create(
            media_id="historical",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Historical Film",
        )
        for offset in (2, 3):
            Movie.objects.create(
                user=self.user,
                item=item,
                status=Status.COMPLETED.value,
                end_date=self._when(offset),
            )
        end = self._when(1)
        start = self._when(6)
        data = get_statistics_data(self.user, start, end)
        self.assertFalse(data["streaks"]["range"]["live"])
        self.assertEqual(data["streaks"]["by_type"]["movie"]["rankings"]["title"][0]["longest_streak"], 2)
        self.assertEqual(data["streaks"]["overall"]["current_streak"], 0)
        at_end = get_statistics_data(self.user, start, self._when(2))
        self.assertEqual(at_end["streaks"]["overall"]["current_streak"], 2)
        self.assertEqual(at_end["summary_stats_by_type"]["all"]["current_streak"], 2)

    def test_dst_and_local_midnight_boundaries_use_local_calendar_days(self):
        item = Item.objects.create(
            media_id="dst-movie",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="DST Movie",
        )
        # 2026-03-08 is the US spring-forward day (23 local hours).
        instants = (
            datetime(2026, 3, 8, 4, 30, tzinfo=ZoneInfo("UTC")),   # Mar 7 23:30 EST
            datetime(2026, 3, 8, 7, 30, tzinfo=ZoneInfo("UTC")),   # Mar 8 03:30 EDT
            datetime(2026, 3, 9, 3, 30, tzinfo=ZoneInfo("UTC")),   # Mar 8 23:30 EDT
        )
        for instant in instants:
            Movie.objects.create(
                user=self.user,
                item=item,
                status=Status.COMPLETED.value,
                end_date=instant,
            )
        cache.clear()
        with timezone.override(ZoneInfo("America/New_York")):
            start = timezone.make_aware(datetime(2026, 3, 7), ZoneInfo("America/New_York"))
            end = timezone.make_aware(
                datetime(2026, 3, 8, 23, 59), ZoneInfo("America/New_York")
            )
            data = get_statistics_data(self.user, start, end)
        streak = data["streaks"]["overall"]
        self.assertEqual(streak["longest_streak"], 2)
        self.assertEqual(streak["current_streak"], 2)
        self.assertEqual(streak["longest_streak_start"], "2026-03-07")
        self.assertEqual(streak["longest_streak_end"], "2026-03-08")

    def test_scoped_statistics_keep_only_the_selected_type_streaks(self):
        for kind, title in ((MediaTypes.MOVIE, "Scope Movie"), (MediaTypes.BOOK, "Scope Book")):
            item = Item.objects.create(
                media_id=f"scope-{kind}",
                source=Sources.MANUAL.value,
                media_type=kind,
                title=title,
                number_of_pages=200,
            )
            if kind == MediaTypes.MOVIE:
                Movie.objects.create(
                    user=self.user, item=item, status=Status.COMPLETED.value,
                    end_date=self._when(1),
                )
            else:
                book = Book.objects.create(
                    user=self.user, item=item, status=Status.IN_PROGRESS.value,
                    progress=0,
                )
                book.progress = 15
                book.save()
        data = self._stats()
        scoped = scope_statistics_data(data, MediaTypes.MOVIE.value)
        insights = build_insights(scoped, self.user)
        streaks = insights["streaks"]
        self.assertEqual(set(streaks["by_type"]), {MediaTypes.MOVIE.value})
        self.assertEqual(
            streaks["overall"], streaks["by_type"][MediaTypes.MOVIE.value]["streak"]
        )
        self.assertEqual(
            [row["kind"] for row in streaks["top_content"]], [MediaTypes.MOVIE.value]
        )
        self.assertEqual(set(insights["types"]), {MediaTypes.MOVIE.value})

    def test_progress_edit_and_delete_refresh_cached_days_and_ranges(self):
        item = Item.objects.create(
            media_id="edit-book",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            title="Editable Book",
            number_of_pages=300,
        )
        book = Book.objects.create(
            user=self.user,
            item=item,
            status=Status.IN_PROGRESS.value,
            progress=0,
        )
        book.progress = 20
        book.save()
        first = self._stats()
        self.assertEqual(first["streaks"]["overall"]["longest_streak"], 1)
        self.assertEqual(first["summary_stats_by_type"]["book"]["current_streak"], 1)

        book.progress = 45
        book.save()
        second = self._stats()
        self.assertEqual(second["streaks"]["overall"]["longest_streak"], 1)
        self.assertEqual(second["streaks"]["overall"]["active_days"], 1)

        book.delete()
        third = self._stats()
        self.assertEqual(third["streaks"]["overall"]["longest_streak"], 0)
        self.assertEqual(third["streaks"]["by_type"], {})
        self.assertEqual(third["summary_stats_by_type"].get("book", {}).get("current_streak", 0), 0)
