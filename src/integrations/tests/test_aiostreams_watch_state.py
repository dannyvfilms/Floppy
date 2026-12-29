"""AIOStreams watch_state: manifest, permissions, push and pull."""

import json
import time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from app.mixins import disable_fetch_releases
from app.models import (
    TV,
    Episode,
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    PlaybackProgress,
    Season,
    Sources,
    Status,
)
from integrations.models import CatalogGrant
from lists.models import CustomList, CustomListItem

MOVIE_METADATA = {
    "title": "The Film",
    "image": "",
    "media_id": "700",
    "max_progress": 1,
}


class AIOStreamsTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user(
            username="streams", password="x"
        )

    def url(self, path, token=None):
        return f"/stremio-addon/{token or self.user.token}/{path}"

    def grant(self, **kwargs):
        _grant, token = CatalogGrant.generate(self.user, "test", **kwargs)
        return token

    def movie_item(self, imdb_id="tt700", media_id="700"):
        with disable_fetch_releases():
            return Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                provider_external_ids={"imdb_id": imdb_id},
                title="The Film",
                image="",
            )


class ManifestTests(AIOStreamsTestCase):
    def manifest(self, token=None):
        return self.client.get(self.url("manifest.json", token)).json()

    def test_full_install_advertises_push_and_pull(self):
        manifest = self.manifest()

        self.assertIn("watch_state", manifest["resources"])
        self.assertEqual(manifest["watchState"]["version"], 2)
        self.assertIn("stop", manifest["watchState"]["push"]["events"])
        self.assertTrue(manifest["watchState"]["pull"]["watched"])

    def test_read_only_grant_does_not_advertise_push(self):
        manifest = self.manifest(self.grant(allow_playback_start=False))

        self.assertNotIn("push", manifest["watchState"])

    def test_grant_reading_half_the_history_is_not_offered_history(self):
        token = self.grant(catalog_ids=["floppy-history-movies"])

        self.assertNotIn("pull", self.manifest(token)["watchState"])

    def test_grant_with_nothing_allowed_omits_the_resource(self):
        token = self.grant(
            catalog_ids=["floppy-history-movies"], allow_playback_start=False
        )

        manifest = self.manifest(token)

        self.assertNotIn("watch_state", manifest["resources"])
        self.assertNotIn("watchState", manifest)


class PermissionTests(AIOStreamsTestCase):
    def push(self, token, path="watch_state/push/movie/tt700.json", **body):
        return self.client.post(
            self.url(path, token),
            data=json.dumps(body),
            content_type="application/json",
        )

    def test_push_rejects_bad_token_and_read_only_grant(self):
        self.assertEqual(self.push("nope").status_code, 401)
        token = self.grant(allow_playback_start=False)
        self.assertEqual(self.push(token).status_code, 403)

    def test_pull_rejects_a_grant_that_reads_nothing(self):
        token = self.grant(catalog_ids=["floppy-planning-series"])

        response = self.client.get(self.url("watch_state/pull.json", token))

        self.assertEqual(response.status_code, 403)

    def test_revoked_grant_is_rejected(self):
        token = self.grant()
        CatalogGrant.objects.update(revoked_at="2026-01-01T00:00:00Z")

        self.assertEqual(self.push(token).status_code, 401)

    def test_unknown_viewer_is_not_served(self):
        response = self.client.get(self.url("watch_state/pull.json?viewer=kid"))

        self.assertEqual(response.status_code, 404)

    def test_malformed_body_is_discarded_and_unsupported_events_acknowledged(self):
        with patch("integrations.tasks.process_webhook.delay") as delay:
            self.assertEqual(self.push(None, id="a").status_code, 200)
            self.assertEqual(
                self.push(None, id="a", event="stop", at="soon").status_code, 400
            )
        delay.assert_not_called()

    def test_retried_delivery_is_queued_once(self):
        body = {"id": "one", "event": "played", "at": 1_700_000_000, "videoId": "tt1"}
        with patch("integrations.tasks.process_webhook.delay") as delay:
            self.push(None, **body)
            self.push(None, **body)

        delay.assert_called_once()

    def test_failed_dispatch_asks_for_a_retry_that_is_then_accepted(self):
        body = {"id": "one", "event": "played", "at": 1_700_000_000, "videoId": "tt1"}
        with patch(
            "integrations.tasks.process_webhook.delay", side_effect=OSError("down")
        ):
            self.assertEqual(self.push(None, **body).status_code, 503)
        with patch("integrations.tasks.process_webhook.delay") as delay:
            self.assertEqual(self.push(None, **body).status_code, 200)

        delay.assert_called_once()


@patch(
    "app.providers.tmdb.find",
    return_value={"movie_results": [{"id": 700}]},
)
@patch("app.providers.tmdb.movie", return_value=MOVIE_METADATA)
class MoviePushTests(AIOStreamsTestCase):
    def push(self, event, event_id, **extra):
        body = {
            "id": event_id,
            "event": event,
            "scope": "movie",
            "at": extra.pop("at", time.time()),
            "metaId": "tt700",
            "videoId": "tt700",
            "positionMs": 0,
            **extra,
        }
        with disable_fetch_releases():
            response = self.client.post(
                self.url("watch_state/push/movie/tt700.json"),
                data=json.dumps(body),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)

    def plays(self):
        return MoviePlay.objects.filter(movie__user=self.user).count() + (
            Movie.objects.filter(
                user=self.user, end_date__isnull=False, plays__isnull=True
            ).count()
        )

    def test_start_pause_and_stop_record_one_play_and_a_resume_point(self, *_):
        now = time.time()
        duration = 6_000_000
        self.push("start", "1", at=now - 5400, durationMs=duration)
        self.assertEqual(
            Movie.objects.get(user=self.user).status, Status.IN_PROGRESS.value
        )

        self.push(
            "pause", "2", at=now - 4000, positionMs=1_200_000, durationMs=duration
        )
        progress = PlaybackProgress.objects.get(user=self.user)
        self.assertEqual(progress.position_seconds, 1200)
        self.assertFalse(progress.completed)

        answer = self.client.get(self.url("watch_state/pull.json")).json()
        self.assertEqual(answer["items"][0]["videoId"], "tt700")
        self.assertEqual(answer["items"][0]["positionMs"], 1_200_000)

        self.push(
            "stop",
            "3",
            at=now,
            positionMs=5_900_000,
            durationMs=duration,
            played=True,
        )
        self.assertEqual(self.plays(), 1)
        self.assertEqual(
            Movie.objects.get(user=self.user).status, Status.COMPLETED.value
        )
        answer = self.client.get(self.url("watch_state/pull.json")).json()
        self.assertEqual(answer["items"], [])
        self.assertEqual(answer["watched"]["movies"], ["tt700"])

    def test_unfinished_stop_is_not_a_play(self, *_):
        self.push("start", "1", at=time.time() - 100)
        self.push("stop", "2", positionMs=90_000, durationMs=6_000_000, played=False)

        self.assertEqual(self.plays(), 0)

    def test_late_pause_does_not_reopen_a_finished_title(self, *_):
        now = time.time()
        self.push("start", "1", at=now - 7000)
        self.push(
            "stop",
            "2",
            at=now - 10,
            positionMs=5_900_000,
            durationMs=6_000_000,
            played=True,
        )
        self.push(
            "pause", "3", at=now - 3000, positionMs=600_000, durationMs=6_000_000
        )

        self.assertFalse(
            PlaybackProgress.objects.filter(user=self.user, completed=False).exists()
        )
        self.assertEqual(self.plays(), 1)

    def test_late_start_does_not_reopen_a_finished_title(self, *_):
        now = time.time()
        self.push("stop", "1", at=now - 10, positionMs=1, played=True)

        self.push("start", "2", at=now - 3000)

        self.assertEqual(
            list(Movie.objects.values_list("status", flat=True)),
            [Status.COMPLETED.value],
        )

    def test_late_unwatch_does_not_remove_a_newer_play(self, *_):
        now = time.time()
        self.push("played", "1", at=now - 10)

        self.push("unplayed", "2", at=now - 3000)

        self.assertEqual(self.plays(), 1)

    def test_marking_watched_twice_is_one_play_and_unwatched_removes_it(self, *_):
        self.push("played", "1", at=time.time() - 86_400)
        self.push("played", "2")
        self.assertEqual(self.plays(), 1)

        self.push("unplayed", "3")

        self.assertEqual(self.plays(), 0)


class PullTests(AIOStreamsTestCase):
    def pull(self, query=""):
        response = self.client.get(self.url(f"watch_state/pull.json{query}"))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def watch_episode(self):
        with disable_fetch_releases():
            common = {"media_id": "900", "source": Sources.TMDB.value}
            show = TV.objects.create(
                user=self.user,
                status=Status.IN_PROGRESS.value,
                item=Item.objects.create(
                    **common,
                    media_type=MediaTypes.TV.value,
                    provider_external_ids={"imdb_id": "tt900"},
                    title="Show",
                    image="",
                ),
            )
            season = Season.objects.create(
                user=self.user,
                related_tv=show,
                status=Status.IN_PROGRESS.value,
                item=Item.objects.create(
                    **common,
                    media_type=MediaTypes.SEASON.value,
                    season_number=1,
                    title="Show",
                    image="",
                ),
            )
            Episode.objects.create(
                related_season=season,
                status=Status.COMPLETED.value,
                end_date="2026-01-01T00:00:00Z",
                item=Item.objects.create(
                    **common,
                    media_type=MediaTypes.EPISODE.value,
                    season_number=1,
                    episode_number=1,
                    title="Show",
                    image="",
                ),
            )

    def test_episode_history_is_addressed_by_the_show_imdb_id(self):
        self.watch_episode()

        self.assertEqual(self.pull()["watched"]["episodes"], ["tt900:1:1"])

    def test_show_without_a_release_calendar_is_still_in_next_up(self):
        self.watch_episode()

        [entry] = self.pull()["watched"]["nextUp"]

        self.assertEqual(entry["metaId"], "tt900")
        self.assertEqual(entry["videoId"], "tt900:1:2")

    def test_archived_history_newer_than_the_active_plays_is_ignored(self):
        self.watch_episode()
        season = Season.objects.get()
        with disable_fetch_releases():
            Episode.objects.create(
                related_season=season,
                status=Status.COMPLETED.value,
                end_date="2026-06-01T00:00:00Z",
                item=Item.objects.create(
                    media_id="900",
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.EPISODE.value,
                    season_number=1,
                    episode_number=2,
                    title="Show",
                    image="",
                ),
            )
        Episode.all_objects.filter(item__episode_number=2).update(order_archived=True)

        [entry] = self.pull()["watched"]["nextUp"]

        self.assertEqual(entry["videoId"], "tt900:1:2")

    def test_unchanged_version_leaves_history_out(self):
        self.watch_episode()
        first = self.pull()

        second = self.pull(f"?since={first['version']}")

        self.assertNotIn("watched", second)
        self.assertEqual(second["version"], first["version"])
        self.assertIn("items", second)

    def test_version_changes_when_history_changes(self):
        first = self.pull()
        self.watch_episode()

        second = self.pull(f"?since={first['version']}")

        self.assertNotEqual(second["version"], first["version"])
        self.assertIn("watched", second)

    def test_watchlist_is_omitted_without_source_lists(self):
        self.assertNotIn("watchlist", self.pull())

    def test_watchlist_uses_the_catalog_source_list(self):
        watchlist = CustomList.objects.create(name="Watchlist", owner=self.user)
        CustomListItem.objects.create(custom_list=watchlist, item=self.movie_item())

        self.assertEqual(
            self.pull()["watchlist"], [{"type": "movie", "metaId": "tt700"}]
        )

    def test_another_user_is_not_included(self):
        other = get_user_model().objects.create_user(username="other", password="x")
        with disable_fetch_releases():
            Movie.objects.create(
                item=self.movie_item(), user=other, status=Status.COMPLETED.value
            )

        self.assertEqual(self.pull()["watched"]["movies"], [])


SEASON_METADATA = {
    "season/1": {
        "image": "",
        "title": "Season 1",
        "season_number": 1,
        "max_progress": 2,
        "episodes": [
            {
                "episode_number": number,
                "name": f"Episode {number}",
                "still_path": None,
                "air_date": "2020-01-01",
                "runtime": 40,
            }
            for number in (1, 2)
        ],
    },
    "title": "Show",
    "image": "",
    "media_id": "900",
    "max_progress": 2,
    "provider_external_ids": {"imdb_id": "tt900"},
    "details": {"seasons": 1, "status": "Ended"},
    "related": {"seasons": []},
    "episodes": [],
}


@patch(
    "app.providers.tmdb.find",
    return_value={"tv_results": [{"id": 900}], "tv_episode_results": []},
)
@patch("app.providers.tmdb.tv_with_seasons", return_value=SEASON_METADATA)
@patch("app.providers.tmdb.tv", return_value=SEASON_METADATA)
@patch("app.providers.services.get_media_metadata", return_value=SEASON_METADATA)
class EpisodePushTests(AIOStreamsTestCase):
    def push(self, event, event_id, **extra):
        body = {
            "id": event_id,
            "event": event,
            "scope": "episode",
            "at": time.time(),
            "metaId": "tt900",
            "videoId": "tt900:1:1",
            "season": 1,
            "episode": 1,
            "positionMs": 0,
            **extra,
        }
        with disable_fetch_releases():
            response = self.client.post(
                self.url("watch_state/push/series/tt900%3A1%3A1.json"),
                data=json.dumps(body),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)

    def test_new_show_resumes_then_completes_then_unmarks(self, *_):
        self.push("start", "1")
        self.push("pause", "2", positionMs=600_000, durationMs=2_400_000)
        answer = self.client.get(self.url("watch_state/pull.json")).json()
        self.assertEqual(
            [item["videoId"] for item in answer["items"]], ["tt900:1:1"]
        )

        self.push("dismissed", "2b")
        answer = self.client.get(self.url("watch_state/pull.json")).json()
        self.assertEqual(answer["items"], [])

        self.push(
            "stop", "3", positionMs=2_300_000, durationMs=2_400_000, played=True
        )
        plays = Episode.objects.filter(
            Episode.watch_q(), related_season__user=self.user
        )
        self.assertEqual(plays.count(), 1)
        answer = self.client.get(self.url("watch_state/pull.json")).json()
        self.assertEqual(answer["watched"]["episodes"], ["tt900:1:1"])

        self.push("unplayed", "4")
        self.assertEqual(plays.count(), 0)
