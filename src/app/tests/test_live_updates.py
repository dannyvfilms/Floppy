"""Open pages learn about changes made elsewhere, cheaply."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app import interactive_requests
from app.live_updates import LIVE_STAMP_HEADER, live_stamp
from app.models import TV, Anime, Episode, Item, Movie, Season, Sources, Status
from app.services.episode_scores import rate_episode


class LiveBase(TestCase):
    """A signed-in user with one tracked season."""

    def setUp(self):
        """Create the user, the season and two episodes."""
        # Row ids repeat between tests, so a remembered removal would leak.
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user(
            username="live", password="12345"
        )
        self.client.login(username="live", password="12345")
        self.season = Season.objects.create(
            item=self.item("1668", "season", season_number=1),
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self.first, self.second = (
            self.item("1668", "episode", season_number=1, episode_number=number)
            for number in (1, 2)
        )
        self.season_url = reverse("episode_history_poll", args=[self.season.id])

    def item(self, media_id, media_type, **fields):
        """Create a TMDB item."""
        return Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=media_type,
            title=f"Title {media_id}",
            **fields,
        )

    def write(self, change):
        """Run a write the way a finished request would, commit hooks included."""
        with self.captureOnCommitCallbacks(execute=True):
            return change()

    def poll(self, url, stamp=None, **params):
        """Poll as the page does, repeating the last stamp."""
        headers = {LIVE_STAMP_HEADER: stamp} if stamp else {}
        return self.client.get(url, params, headers={"HX-Request": "true", **headers})


class LiveStampTests(LiveBase):
    """The stamp moves for every kind of tracking write."""

    def assert_moves(self, label, change):
        """Check one write moves the stamp."""
        before = live_stamp(self.user.id)
        self.assertEqual(before, live_stamp(self.user.id))
        self.write(change)
        with self.subTest(label):
            self.assertNotEqual(before, live_stamp(self.user.id))

    def test_every_write_moves_it(self):
        """Includes the writes Statistics has no day for."""
        movie = Movie.objects.create(
            item=self.item("5", "movie"), user=self.user, status=Status.COMPLETED.value
        )

        def rate_movie():
            movie.score = 8
            movie.save()

        self.assert_moves("movie rating", rate_movie)
        self.assert_moves(
            "undated play",
            lambda: Episode.objects.create(
                item=self.first, related_season=self.season
            ),
        )
        self.assert_moves(
            "watched episode rating", lambda: rate_episode(self.season, 1, 9)
        )
        self.assert_moves(
            "unwatched episode rating",
            lambda: rate_episode(self.season, 2, 7, item=self.second),
        )
        self.assert_moves(
            "unwatched episode rating changed",
            lambda: rate_episode(self.season, 2, 6, item=self.second),
        )
        self.assert_moves(
            "unwatched episode rating cleared",
            lambda: rate_episode(self.season, 2, None, item=self.second),
        )
        self.assert_moves(
            "play removed", lambda: Episode.objects.get(item=self.first).delete()
        )

    def test_it_is_per_user(self):
        """Someone else's change is not mine."""
        other = get_user_model().objects.create_user(username="o", password="12345")
        before = live_stamp(self.user.id)
        self.write(
            lambda: Movie.objects.create(
                item=self.item("6", "movie"), user=other, status=Status.COMPLETED.value
            )
        )
        self.assertEqual(before, live_stamp(self.user.id))

    def test_it_waits_for_the_commit(self):
        """A page must never pair the new stamp with the old data."""
        before = live_stamp(self.user.id)
        with self.captureOnCommitCallbacks() as callbacks:
            rate_episode(self.season, 2, 7, item=self.second)
            self.assertEqual(before, live_stamp(self.user.id))
        for callback in callbacks:
            callback()
        self.assertNotEqual(before, live_stamp(self.user.id))

    def test_api_returns_the_stamp(self):
        """The app reads the same stamp and does not count as a person."""
        response = self.client.get(reverse("api_live_stamp"))
        self.assertEqual(response.json(), {"stamp": live_stamp(self.user.id)})
        self.assertFalse(interactive_requests.interactive_request_active())
        self.client.logout()
        self.assertIn(self.client.get(reverse("api_live_stamp")).status_code, {401, 403})


class LivePollTests(LiveBase):
    """A decorated view runs only when something changed."""

    def test_unchanged_page_costs_no_view_work(self):
        """The second identical poll is a 204 that never reaches the view."""
        first = self.poll(self.season_url)
        self.assertEqual(first.status_code, 200)
        with mock.patch("app.save_views.get_object_or_404") as view_work:
            second = self.poll(self.season_url, stamp=first[LIVE_STAMP_HEADER])
        self.assertEqual(second.status_code, 204)
        self.assertEqual(second[LIVE_STAMP_HEADER], first[LIVE_STAMP_HEADER])
        view_work.assert_not_called()

    def test_polls_never_count_as_a_person(self):
        """An open tab must not hold back background work."""
        with mock.patch.object(interactive_requests, "_last_marked_at", None):
            self.poll(self.season_url)
            self.assertFalse(interactive_requests.interactive_request_active())

    def test_season_poll_covers_every_rating_change(self):
        """Watched, unwatched and cleared ratings all redraw their episode."""
        slot = f"episode-card-rating-{self.season.id}-2-title"
        stamp = self.poll(self.season_url)[LIVE_STAMP_HEADER]

        self.write(lambda: rate_episode(self.season, 2, 7, item=self.second))
        rated = self.poll(self.season_url, stamp=stamp)
        self.assertContains(rated, slot)
        self.assertRegex(rated.content.decode(), r">\s*7(\.0)?\s*<")

        self.write(lambda: rate_episode(self.season, 2, None, item=self.second))
        cleared = self.poll(self.season_url, stamp=rated[LIVE_STAMP_HEADER])
        self.assertContains(cleared, slot)
        self.assertNotRegex(cleared.content.decode(), r">\s*7(\.0)?\s*<")

    def test_season_poll_redraws_a_removed_play(self):
        """Deleting the only play elsewhere resets that episode's row."""
        play = self.write(
            lambda: Episode.objects.create(
                item=self.first, related_season=self.season, end_date=timezone.now()
            )
        )
        stamp = self.poll(self.season_url)[LIVE_STAMP_HEADER]
        self.write(play.delete)
        response = self.poll(self.season_url, stamp=stamp)
        self.assertContains(response, f'id="episode-track-button-{self.first.id}"')

    def test_season_poll_carries_the_season_score(self):
        """One timer per season page: the chip travels with the episodes."""
        self.season.score = 8
        self.write(self.season.save)
        slot = f"detail-score-chip-slot-season-1668-{Sources.TMDB.value}"
        self.assertContains(self.poll(self.season_url, current="6.0"), slot)
        self.assertNotContains(self.poll(self.season_url, current="8.0"), slot)

    def test_grouped_anime_show_is_not_confused_with_a_flat_anime(self):
        """The two live in different tables and may share a row number."""
        flat = Anime.objects.create(
            id=500, item=self.item("111", "anime"), user=self.user,
            status=Status.COMPLETED.value, score=3,
        )
        TV.objects.bulk_create([
            TV(
                id=flat.id, user=self.user, status=Status.IN_PROGRESS.value, score=9,
                item=self.item("222", "tv", library_media_type="anime"),
            )
        ])
        response = self.poll(
            reverse("detail_score_poll", args=["tv", flat.id]), current="8.0"
        )
        self.assertContains(
            response, f"detail-score-chip-slot-anime-222-{Sources.TMDB.value}"
        )
        self.assertContains(response, 'data-score="9.0"')
