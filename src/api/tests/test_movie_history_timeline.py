from datetime import UTC, datetime

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from api.tests.base import FloppyApiTestCase
from app import history_cache
from app.media_card_model import history_actions
from app.models import Item, Movie, MoviePlay
from app.services.floppy_identity import identity_for_item
from integrations.models import ExternalReference, SourcePlaybackEvent


def when(day):
    return datetime(2026, 5, day, 15, tzinfo=UTC)


@override_settings(TEST_RUN_HISTORY_REFRESH=True)
class MovieHistoryTimelineTests(FloppyApiTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.legacy, self.movie = self.movie_medias[:2]
        self.legacy.end_date = when(4)
        self.legacy.save(update_fields=["end_date"])
        self.first = MoviePlay.objects.create(
            pk=self.legacy.pk, movie=self.movie, end_date=when(2)
        )
        self.second = MoviePlay.objects.create(movie=self.movie, end_date=when(3))
        self.third = MoviePlay.objects.create(movie=self.movie, end_date=when(3))
        self.movie.end_date = when(3)
        self.movie.save(update_fields=["end_date"])

    def rows(self, day):
        response = self.client.get(
            reverse("api_history_day", args=[f"202605{day:02d}"]), **self.auth_headers
        )
        return (
            []
            if response.status_code == 404
            else [
                row
                for row in response.data["day"]["entries"]
                if row["media_type"] == "movie"
            ]
        )

    def web_row(self, day):
        return history_cache.get_cached_history_day(self.user1, f"202605{day:02d}")[
            "entries"
        ][0]

    def test_both_date_readers_show_concrete_children_and_childless_legacy_fallback(
        self,
    ):
        rows = self.rows(2) + self.rows(3) + self.rows(4)
        self.assertCountEqual(
            [(r["record_type"], r["instance_id"]) for r in rows],
            [("movie_play", -p.pk) for p in (self.first, self.second, self.third)]
            + [("movie_tracker", self.legacy.pk)],
        )
        self.assertEqual({r["play_count"] for r in self.rows(3)}, {1})
        direct = history_cache.build_history_days(
            self.user1, filters={"media_type": "movie"}
        )
        direct_rows = [r for day in direct for r in day["entries"]]
        self.assertCountEqual(
            [r["entry_key"] for r in direct_rows], [r["entry_key"] for r in rows]
        )
        self.assertEqual(
            rows[0]["item"]["floppy_id"], str(self.movie.item.floppy_identity.pk)
        )

    def test_history_endpoints_use_the_same_signed_play_ids(self):
        filters = {
            "media_type": "movie",
            "start_date": "2026-05-02",
            "end_date": "2026-05-04",
        }
        expected = [-self.first.pk, -self.second.pk, -self.third.pk, self.legacy.pk]
        for flat in (False, True):
            response = self.client.get(
                reverse("api_history"),
                {**filters, "flat": int(flat), "artwork": "list"},
                **self.auth_headers,
            )
            self.assertEqual(response.status_code, 200, response.data)
            rows = response.data["results"]
            if not flat:
                rows = [row for day in rows for row in day["entries"]]
                for row in rows:
                    self.assertIn("landscape", row)
            self.assertCountEqual([row["instance_id"] for row in rows], expected)

        response = self.client.get(
            reverse("api_history_sessions"),
            {
                "media_type": "movie",
                "media_id": self.movie.item.media_id,
                "source": self.movie.item.source,
            },
            **self.auth_headers,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertCountEqual(
            [row["instance_id"] for row in response.data["sessions"]],
            [-self.first.pk, -self.second.pk, -self.third.pk],
        )
        self.assertEqual(self.web_row(2)["instance_id"], self.first.pk)
        self.assertEqual(self.rows(2)[0]["instance_id"], -self.first.pk)

    def test_archived_manual_address_stays_navigable_from_its_selected_edition(self):
        anchor = identity_for_item(
            Item.objects.create(
                media_type="movie",
                source="tmdb",
                media_id="archived-012",
                title="Archived edition",
            )
        )
        play = MoviePlay.objects.create(
            movie=self.movie,
            addressed_identity=anchor,
            selected_edition=identity_for_item(self.movie.item),
            end_date=when(6),
        )
        anchor.item.delete()
        row = self.rows(6)[0]
        self.assertEqual(row["instance_id"], -play.pk)
        self.assertEqual(row["item"]["floppy_id"], str(anchor.pk))
        self.assertEqual(row["item"]["media_id"], self.movie.item.media_id)

    def test_global_rest_edits_selected_child_updates_tracker_fields_and_refreshes_days(
        self,
    ):
        url = reverse("api_history_entry", args=["movie", self.first.pk])
        self.assertEqual(
            self.client.delete(
                url + "?record_type=movie_play", **self.auth_headers2
            ).status_code,
            404,
        )
        self.rows(2)
        with self.captureOnCommitCallbacks(execute=True):
            edited = self.client.patch(
                url + "?record_type=movie_play",
                {"date": "2026-05-05T15:00:00Z", "score": 8},
                format="json",
                **self.auth_headers,
            )
        self.assertEqual(edited.status_code, 200, edited.content)
        self.movie.refresh_from_db()
        self.legacy.refresh_from_db()
        self.assertEqual((self.movie.end_date, self.movie.score), (when(5), 8))
        self.assertEqual(self.legacy.end_date, when(4))
        self.assertFalse(self.rows(2))
        self.assertEqual([r["instance_id"] for r in self.rows(5)], [-self.first.pk])
        signed_url = reverse("api_history_entry", args=["movie", -self.first.pk])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(
                self.client.delete(
                    signed_url + "?record_type=movie_play", **self.auth_headers
                ).status_code,
                204,
            )
        self.assertFalse(self.rows(5))
        self.assertEqual(MoviePlay.objects.filter(movie=self.movie).count(), 2)
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.end_date, when(3))

    def test_untyped_requests_mutate_only_the_exact_play_or_tracker(self):
        play_url = reverse(
            "api_history_entry", args=["movie", self.rows(2)[0]["instance_id"]]
        )
        tracker_url = reverse(
            "api_history_entry", args=["movie", self.rows(4)[0]["instance_id"]]
        )
        for url in (play_url, tracker_url):
            self.assertEqual(
                self.client.delete(url, **self.auth_headers2).status_code, 404
            )

        signed_tracker = play_url + "?record_type=movie_tracker"
        self.assertEqual(
            self.client.delete(signed_tracker, **self.auth_headers).status_code, 400
        )
        negative_episode = reverse(
            "api_history_entry", args=["episode", -self.first.pk]
        )
        self.assertEqual(
            self.client.delete(negative_episode, **self.auth_headers).status_code, 400
        )

        with self.captureOnCommitCallbacks(execute=True):
            play = self.client.patch(
                play_url,
                {"end_date": when(5).isoformat(), "score": 8},
                format="json",
                **self.auth_headers,
            )
        self.assertEqual(play.status_code, 200, play.data)
        self.assertEqual(play.data["instance_id"], -self.first.pk)
        tracker = self.client.patch(
            tracker_url,
            {"score": 6},
            format="json",
            **self.auth_headers,
        )
        self.assertEqual(tracker.status_code, 200, tracker.data)
        self.first.refresh_from_db()
        self.movie.refresh_from_db()
        self.legacy.refresh_from_db()
        self.assertEqual((self.first.end_date, self.movie.score), (when(5), 8))
        self.assertEqual((self.legacy.end_date, self.legacy.score), (when(4), 6))

        self.assertEqual(
            self.client.delete(play_url, **self.auth_headers).status_code, 204
        )
        self.assertFalse(MoviePlay.objects.filter(pk=self.first.pk).exists())
        self.assertTrue(Movie.objects.filter(pk=self.legacy.pk).exists())
        self.assertEqual(
            self.client.delete(tracker_url, **self.auth_headers).status_code, 204
        )
        self.assertFalse(Movie.objects.filter(pk=self.legacy.pk).exists())
        self.assertEqual(MoviePlay.objects.filter(movie=self.movie).count(), 2)

    def test_source_correction_changes_the_card_and_keeps_its_physical_edit_target(
        self,
    ):
        ref = ExternalReference.objects.create(
            user=self.user1,
            integration="jellyfin",
            source_account="server",
            external_namespace="movie",
            external_identity="provider-movie",
            media_type="movie",
            matched_item=self.movie.item,
            review_status="corrected",
            corrected_item=self.legacy.item,
        )
        SourcePlaybackEvent.objects.create(
            user=self.user1,
            provider="jellyfin",
            account_key="profile",
            server_key="server",
            event_id="original",
            reference=ref,
            movie_play=self.first,
            source_item=self.movie.item,
            occurred_at=when(2),
            status="applied",
        )
        row = self.web_row(2)
        self.assertEqual(row["item"]["id"], self.legacy.item_id)
        self.assertEqual(row["tracking_item"]["id"], self.movie.item_id)
        actions = history_actions(row, "logged", self.user1, None)
        self.assertEqual(
            actions["items"][0]["vals"]["movie_play_id"], str(self.first.pk)
        )
        ref.review_status = "ignored"
        ref.save(update_fields=["review_status"])
        cache.clear()
        row = self.web_row(2)
        self.assertIsNone(row["item"])
        self.assertEqual(row["display_title"], "Unlinked watch")
        self.assertEqual(row["tracking_item"]["id"], self.movie.item_id)
        detached_actions = history_actions(row, "logged", self.user1, None)["items"]
        self.assertEqual([action["modal"] for action in detached_actions], ["track"])
        self.assertEqual(detached_actions[0]["url"], actions["items"][0]["url"])

    def test_signed_history_modal_saves_and_deletes_only_its_selected_play(self):
        self.client.force_login(self.user1)
        activity = self.client.get(
            reverse("activity_sessions_modal"),
            {
                "media_type": "movie",
                "source": self.movie.item.source,
                "media_id": self.movie.item.media_id,
            },
        )
        self.assertContains(
            activity,
            f'"instance_id": "{self.movie.pk}", "movie_play_id": "{self.first.pk}"',
        )
        row = self.web_row(2)
        track = history_actions(row, "logged", self.user1, None)["items"][0]
        self.assertEqual(track["vals"]["instance_id"], str(self.movie.pk))
        self.assertEqual(track["vals"]["movie_play_id"], str(self.first.pk))
        modal = self.client.get(track["url"], track["vals"])
        self.assertEqual(modal.status_code, 200)
        self.assertEqual(modal.context["form"].initial["end_date"], when(2))
        body = {
            **track["vals"],
            "media_type": "movie",
            "source": self.movie.item.source,
            "media_id": self.movie.item.media_id,
            "end_date": "2026-05-05T15:00:00Z",
            "status": "Completed",
            "notes": "Selected movie",
            "score": "7",
        }
        self.assertEqual(self.client.post(reverse("media_save"), body).status_code, 302)
        self.first.refresh_from_db()
        self.movie.refresh_from_db()
        self.assertEqual(
            (self.first.end_date, self.movie.score, self.movie.notes),
            (when(5), 7, "Selected movie"),
        )
        self.assertEqual(
            self.client.post(
                reverse("media_delete"), {**body, "instance_id": self.legacy.pk}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(reverse("media_delete"), body).status_code, 302
        )
        self.assertTrue(Movie.objects.filter(pk=self.legacy.pk).exists())
        self.assertTrue(MoviePlay.objects.filter(pk=self.second.pk).exists())
        self.assertFalse(MoviePlay.objects.filter(pk=self.first.pk).exists())
