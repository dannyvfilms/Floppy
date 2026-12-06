"""Importing from a connected WeTrakr account, against a mocked WeTrakr."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from app.models import TV, Episode, Item, MediaTypes, Movie, Sources, Status
from integrations import wetrakr_api, wetrakr_views
from integrations.imports.helpers import MediaImportError, encrypt
from integrations.imports.wetrakr import account_importer
from integrations.models import WeTrakrAccount
from lists.models import CustomList, CustomListItem

FIRST_ACTIVITY = "2026-11-20T10:00:00.000Z"
LATER_ACTIVITY = "2026-11-21T10:00:00.000Z"


class FakeResponse:
    def __init__(self, body, status=200, headers=None):
        """Hold the canned reply."""
        self.body = body
        self.status_code = status
        self.headers = headers or {}
        self.content = b"x"

    def json(self):
        return self.body


def _movie(tmdb, watched_at, **extra):
    return {
        "type": "movie",
        "id": tmdb + 1,
        "ids": {"tmdb": tmdb},
        "play_id": f"p{tmdb}",
        "watched_at": watched_at,
        **extra,
    }


def _episode(number, watched_at, **extra):
    return {
        "type": "episode",
        "id": 900 + number,
        "ids": {"tmdb": 9000 + number},
        "show_id": 77,
        "show_ids": {"tmdb": 555},
        "season_number": 1,
        "number": number,
        "play_id": f"e{number}",
        "watched_at": watched_at,
        **extra,
    }


def _metadata(media_type, tmdb_id, _title, season_number=None):
    if media_type == MediaTypes.TV.value:
        return {
            "title": "Show",
            "image": "tv.jpg",
            "last_episode_season": 1,
            "related": {"seasons": [{"season_number": 1}]},
        }
    if media_type == MediaTypes.SEASON.value:
        return {
            "title": "Season 1",
            "image": "season.jpg",
            "max_progress": 3,
            "episodes": [
                {"episode_number": n, "still_path": f"/s{n}.jpg"} for n in (1, 2, 3)
            ],
        }
    return {"title": f"Movie {tmdb_id}", "image": "movie.jpg"}


class FakeWeTrakr:
    """Answer the read routes from ``self.data`` and record each request."""

    def __init__(self):
        """Start with an empty account."""
        self.activity = FIRST_ACTIVITY
        self.lists_activity = FIRST_ACTIVITY
        self.data = {}
        self.calls = []

    def __call__(self, method, url, *, params=None, **_kwargs):
        path = url.removeprefix(wetrakr_api.BASE_URL)
        self.calls.append((method, path, dict(params or {})))
        if path == "/sync/last_activities":
            return FakeResponse(
                {"all": self.activity, "lists": {"all": self.lists_activity}},
            )
        value = self.data.get(path, [])
        if isinstance(value, FakeResponse):
            return value
        if callable(value):
            return value(params)
        return FakeResponse(value, headers={"X-Pagination-Page-Count": "1"})

    def paths(self):
        return [path for _method, path, _params in self.calls]


class AccountImportTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="wetrakr-account",
            password="test-only",
        )
        self.account = WeTrakrAccount.objects.create(
            user=self.user,
            profile_key="profile",
            client_id="key",
            access_token=encrypt("access"),
            refresh_token=encrypt("refresh"),
            access_expires_at=timezone.now() + timedelta(days=1),
        )
        self.wetrakr = FakeWeTrakr()
        self.wetrakr.data = {
            "/sync/tracking/watched/history/movies": [
                _movie(550, "2026-11-01T20:00:00.000Z"),
            ],
            "/sync/tracking/watched/history/episodes": [
                _episode(1, "2026-11-02T20:00:00.000Z"),
            ],
        }
        for target, replacement in (
            ("integrations.wetrakr_api.requests.request", self.wetrakr),
            ("integrations.imports.trakt.services.get_media_metadata", None),
        ):
            patcher = patch(target, replacement or _fake_services_metadata)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_import(self, mode="new", **kwargs):
        counts, messages = account_importer(None, self.user, mode, **kwargs)
        self.account.refresh_from_db()
        return counts, messages


def _fake_services_metadata(media_type, tmdb_id, _source, **kwargs):
    seasons = kwargs.get("season_numbers")
    return _metadata(media_type, tmdb_id, "", seasons[0] if seasons else None)


class FirstImportTests(AccountImportTestCase):
    def test_movies_and_episodes_are_imported_with_their_dates(self):
        self.run_import()

        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.item.media_id, "550")
        self.assertEqual(movie.end_date, datetime(2026, 11, 1, 20, tzinfo=UTC))
        episode = Episode.objects.get(related_season__user=self.user)
        self.assertEqual(episode.item.media_id, "555")
        self.assertEqual(episode.item.episode_number, 1)
        self.assertEqual(
            self.account.import_cursor,
            datetime(2026, 11, 20, 10, tzinfo=UTC),
        )

    def test_reads_are_compact_and_carry_no_from_date(self):
        self.run_import()

        history = [c for c in self.wetrakr.calls if "history" in c[1]]
        self.assertTrue(history)
        for _method, _path, params in history:
            self.assertEqual(params["compact"], "true")
            self.assertNotIn("from_date", params)

    def test_compact_pages_are_walked_by_cursor(self):
        def pages(params):
            if params.get("after") == "next":
                return FakeResponse([_movie(551, "2026-10-01T20:00:00.000Z")])
            return FakeResponse(
                [_movie(550, "2026-11-01T20:00:00.000Z")],
                headers={"X-Pagination-Next": "next"},
            )

        self.wetrakr.data["/sync/tracking/watched/history/movies"] = pages

        self.run_import()

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 2)

    def test_planned_dropped_held_and_rated_titles(self):
        self.wetrakr.data.update(
            {
                "/sync/tracking/planning/movies": [
                    {"type": "movie", "id": 1, "ids": {"tmdb": 700}},
                ],
                "/sync/tracking/dropped/movies": [
                    {"type": "movie", "id": 2, "ids": {"tmdb": 701}},
                ],
                "/sync/tracking/hold/shows": [
                    {"type": "show", "id": 3, "ids": {"tmdb": 702}},
                ],
                "/sync/ratings/movies": [
                    {"type": "movie", "id": 4, "ids": {"tmdb": 550}, "rating": 8.5},
                    {"type": "movie", "id": 5, "ids": {"tmdb": 703}, "status": "removed"},
                ],
            },
        )

        self.run_import()

        statuses = {m.item.media_id: m.status for m in Movie.objects.filter(user=self.user)}
        self.assertEqual(statuses["700"], Status.PLANNING.value)
        self.assertEqual(statuses["701"], Status.DROPPED.value)
        self.assertNotIn("703", statuses)
        self.assertEqual(
            TV.objects.get(user=self.user, item__media_id="702").status,
            Status.PAUSED.value,
        )
        self.assertEqual(float(Movie.objects.get(item__media_id="550").score), 8.5)

    def test_lists_are_imported_and_a_locked_one_is_kept(self):
        kept = CustomList.objects.create(
            name="Locked",
            owner=self.user,
            source="wetrakr",
            source_id="Locked",
        )
        self.wetrakr.data.update(
            {
                "/sync/lists": [
                    {"id": 1, "name": "Favourites", "description": "d"},
                    {"id": 2, "name": "Locked", "locked": True},
                ],
                "/sync/lists/1/items": [
                    {"type": "movie", "id": 6, "title": "A", "ids": {"tmdb": 800}},
                ],
            },
        )
        with patch(
            "lists.imports.trakt._get_metadata",
            return_value={"title": "A", "image": "a.jpg"},
        ):
            _counts, messages = self.run_import()

        self.assertTrue(CustomList.objects.filter(pk=kept.pk).exists())
        created = CustomList.objects.get(owner=self.user, name="Favourites")
        self.assertEqual(CustomListItem.objects.filter(custom_list=created).count(), 1)
        self.assertIn("Locked: WeTrakr has locked this list", messages)
        self.assertNotIn("/sync/lists/2/items", self.wetrakr.paths())

    def test_a_list_item_that_cannot_be_identified_is_reported(self):
        self.wetrakr.data.update(
            {
                "/sync/lists": [{"id": 1, "name": "Mixed"}],
                "/sync/lists/1/items": [{"type": "episode", "id": 7, "number": 1}],
            },
        )

        _counts, messages = self.run_import()

        self.assertIn("Skipped 1 list item(s)", messages)

    def test_a_title_with_only_an_imdb_id_is_looked_up(self):
        self.wetrakr.data["/sync/tracking/watched/history/movies"] = [
            _movie(1, "2026-11-01T20:00:00.000Z", ids={"imdb": "tt1"}),
            _movie(2, "2026-11-01T20:00:00.000Z", ids={}),
        ]
        with patch(
            "integrations.imports.wetrakr_account.services.tmdb.find",
            return_value={"movie_results": [{"id": 603}]},
        ):
            _counts, messages = self.run_import()

        self.assertEqual(Movie.objects.get(user=self.user).item.media_id, "603")
        self.assertIn("Skipped 1 title(s)", messages)


class RepeatImportTests(AccountImportTestCase):
    def test_a_second_import_adds_nothing_twice(self):
        self.wetrakr.data["/sync/tracking/watched/history/episodes"].append(
            _episode(2, "1970-01-01T00:00:00.000Z", watched_at_unknown=True),
        )
        self.run_import()
        self.run_import()

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Episode.objects.filter(related_season__user=self.user).count(), 2)

    def test_a_play_floppy_already_has_is_not_added_again(self):
        # What sending to WeTrakr and then importing from it looks like.
        item = Item.objects.create(
            media_id="550",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Movie 550",
            image="movie.jpg",
        )
        Movie.objects.bulk_create(
            [
                Movie(
                    item=item,
                    user=self.user,
                    end_date=datetime(2026, 11, 1, 20, tzinfo=UTC),
                    status=Status.COMPLETED.value,
                    progress=1,
                ),
            ],
        )

        self.run_import()

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)

    def test_a_scheduled_run_with_no_changes_reads_only_last_activities(self):
        self.run_import(incremental=True)
        self.wetrakr.calls.clear()

        counts, _messages = self.run_import(incremental=True)

        self.assertEqual(counts, {})
        self.assertEqual(self.wetrakr.paths(), ["/sync/last_activities"])

    def test_a_scheduled_run_reads_only_what_changed_and_adds_it(self):
        self.run_import(incremental=True)
        self.wetrakr.calls.clear()
        self.wetrakr.activity = LATER_ACTIVITY
        self.wetrakr.data["/sync/tracking/watched/history/movies"] = []
        self.wetrakr.data["/sync/tracking/watched/history/episodes"] = [
            _episode(2, "2026-11-21T09:00:00.000Z"),
        ]

        self.run_import(incremental=True)

        history = next(c for c in self.wetrakr.calls if "history/episodes" in c[1])
        self.assertEqual(history[2]["from_date"], "2026-11-20T09:59:00+00:00")
        # Lists did not change, so none are read or replaced.
        self.assertNotIn("/sync/lists", self.wetrakr.paths())
        self.assertEqual(
            sorted(
                Episode.objects.filter(related_season__user=self.user).values_list(
                    "item__episode_number",
                    flat=True,
                ),
            ),
            [1, 2],
        )
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
        self.assertEqual(
            self.account.import_cursor,
            datetime(2026, 11, 21, 10, tzinfo=UTC),
        )

    def test_a_scheduled_overwrite_reads_everything(self):
        self.run_import(incremental=True)
        self.wetrakr.calls.clear()

        self.run_import("overwrite", incremental=True)

        history = next(c for c in self.wetrakr.calls if "history/movies" in c[1])
        self.assertNotIn("from_date", history[2])
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)

    def test_a_skipped_entry_keeps_the_old_mark(self):
        with patch(
            "integrations.imports.wetrakr.WeTrakrImporter.process_watched_movie",
            side_effect=RuntimeError("boom"),
        ):
            self.run_import()

        self.assertIsNone(self.account.import_cursor)


class FailureTests(AccountImportTestCase):
    def test_an_unconnected_account_is_refused(self):
        self.account.delete()

        with self.assertRaisesMessage(MediaImportError, "Connect your WeTrakr"):
            account_importer(None, self.user, "new")

    def test_a_spent_daily_quota_fails_without_waiting(self):
        self.wetrakr.data["/sync/tracking/watched/history/movies"] = FakeResponse(
            {"error": "QUOTA_EXCEEDED", "message": "Quota."},
            status=429,
            headers={"X-Quota-Remaining": "0"},
        )
        with (
            patch("integrations.imports.wetrakr_account.time") as clock,
            self.assertRaisesMessage(MediaImportError, "rate limit"),
        ):
            self.run_import()

        clock.sleep.assert_not_called()

    def test_a_short_rate_limit_is_waited_out(self):
        replies = [
            FakeResponse({}, status=429, headers={"RateLimit-Reset": "3"}),
            FakeResponse([_movie(550, "2026-11-01T20:00:00.000Z")]),
        ]
        self.wetrakr.data["/sync/tracking/watched/history/movies"] = (
            lambda _params: replies.pop(0)
        )
        # The module's own ``time``: patching ``time.sleep`` is process-wide, so a
        # background thread's naps were counted as the importer's.
        with patch("integrations.imports.wetrakr_account.time") as clock:
            self.run_import()

        clock.sleep.assert_called_once_with(3)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)


class ScheduleViewTests(AccountImportTestCase):
    def post(self, **data):
        self.client.force_login(self.user)
        return self.client.post(reverse("import_wetrakr_account"), data)

    def test_one_time_runs_the_full_import(self):
        with patch("integrations.tasks.import_wetrakr.delay") as delay:
            self.post(mode="new", frequency="once", time="04:00")

        delay.assert_called_once_with(user_id=self.user.id, mode="new")

    def test_a_schedule_is_created_and_removed_on_disconnect(self):
        self.post(mode="new", frequency="daily", time="04:00")

        schedule = PeriodicTask.objects.get(task="Import from WeTrakr (Recurring)")
        self.assertIn(str(self.user.id), schedule.kwargs)
        self.assertIn(
            schedule,
            [row["task"] for row in self.user.get_import_tasks(sources=["wetrakr"])["schedules"]],
        )

        with patch.object(wetrakr_views.wetrakr_api, "logout"):
            self.client.post(reverse("wetrakr_disconnect"))

        self.assertFalse(
            PeriodicTask.objects.filter(task="Import from WeTrakr (Recurring)").exists(),
        )

    def test_the_import_tab_offers_the_form_only_when_connected(self):
        self.client.force_login(self.user)
        url = reverse("provider_detail", args=["wetrakr"]) + "?tab=import"

        self.assertContains(self.client.get(url), reverse("import_wetrakr_account"))

        self.account.delete()
        response = self.client.get(url)
        self.assertNotContains(response, reverse("import_wetrakr_account"))
        self.assertContains(response, "Connect WeTrakr to import automatically.")

    def test_the_connection_tab_has_no_import_form(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("provider_detail", args=["wetrakr"]) + "?tab=connection",
        )

        self.assertNotContains(response, reverse("import_wetrakr_account"))
