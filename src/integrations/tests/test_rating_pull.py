"""Bringing TMDb ratings in: nothing disagreeing is ever overwritten."""

from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from app.models import Episode, Movie, Status
from integrations.models import (
    CAPABILITY_RATING_PULL,
    CAPABILITY_RATING_PUSH,
    OutboundStateDelivery,
    RatingSyncBaseline,
)
from integrations.state import rating_pull
from integrations.state.adapters.base import TransientAdapterError
from integrations.state.identity import activate_binding
from integrations.tasks import (
    deliver_watched_state,
    schedule_incoming_rating_sync,
    sync_incoming_ratings,
)
from integrations.tests.test_rating_sync import RatingSyncTestCase
from integrations.tmdb_api import TMDbClient


class FakeTMDb:
    """The account endpoints the sync reads, plus the rating writes."""

    def __init__(self):
        """Start with an unrated account."""
        self.ratings = {}
        self.writes = []
        self.broken_page = False

    def request(self, method, path, *, query=None, **kwargs):
        """Answer one call the way TMDb shapes it."""
        if "/rated/" in path:
            if self.broken_page:
                message = "TMDb could not be reached."
                raise TransientAdapterError(message)
            kind = path.rsplit("/", 1)[-1]
            rows = []
            for external_id, score in self.ratings.items():
                parts = external_id.split("/")
                if kind == "episodes" and len(parts) == 6:
                    rows.append({
                        "show_id": int(parts[1]), "season_number": int(parts[3]),
                        "episode_number": int(parts[5]), "rating": score,
                    })
                elif len(parts) == 2 and parts[0] == kind.rstrip("s"):
                    rows.append({"id": int(parts[1]), "rating": score})
            # One row a page, so paging is exercised.
            page = query["page"]
            return {"results": rows[page - 1:page], "total_pages": max(len(rows), 1)}
        external_id = path.removesuffix("/account_states").removesuffix("/rating")
        if method == "GET":
            score = self.ratings.get(external_id)
            return {"rated": False if score is None else {"value": score}}
        self.writes.append((method, external_id, kwargs.get("json")))
        if method == "DELETE":
            self.ratings.pop(external_id, None)
        else:
            self.ratings[external_id] = kwargs["json"]["value"]
        return {"success": True}


class RatingPullTests(RatingSyncTestCase):
    """Drive the real adapter against a fake account."""

    def setUp(self):
        """Approve both directions and replace the transport."""
        super().setUp()
        self.tmdb = FakeTMDb()
        transport = patch.object(
            TMDbClient, "request", autospec=True,
            side_effect=lambda _client, *args, **kwargs: self.tmdb.request(*args, **kwargs),
        )
        transport.start()
        self.addCleanup(transport.stop)
        self.allow("inbound", "outbound")

    def allow(self, *directions):
        """Approve exactly these directions."""
        capability = {"inbound": CAPABILITY_RATING_PULL, "outbound": CAPABILITY_RATING_PUSH}
        activate_binding(
            self.binding,
            capabilities=[capability[direction] for direction in directions],
            directions=list(directions),
        )

    def run_sync(self, mode):
        """Run one comparison and return its report."""
        sync_incoming_ratings(self.binding.pk, mode)
        self.binding.refresh_from_db()
        return self.binding.rating_report

    def set_local(self, score):
        """Give the movie a rating without queueing anything."""
        self.movie.refresh_from_db()
        self.movie.score = score
        self.movie.save()

    def local(self):
        """Read the stored movie score."""
        return Movie.objects.get(pk=self.movie.pk).score

    def test_compare_changes_nothing(self):
        """A comparison reports without writing to either side."""
        self.tmdb.ratings = {"movie/550": 8.0, "movie/1": 3.0}

        report = self.run_sync("compare")

        self.assertEqual((report["imported"], report["unmatched"]), (1, 1))
        self.assertIsNone(self.local())
        self.assertFalse(RatingSyncBaseline.objects.exists())
        self.assertIsNone(self.binding.last_reconciled_at)

    def test_import_fills_an_unrated_title_and_queues_nothing_back(self):
        """The imported score is stored without echoing to TMDb."""
        self.tmdb.ratings = {"movie/550": 8.5}

        report = self.run_sync("import")

        self.assertEqual(report["imported"], 1)
        self.assertEqual(self.local(), Decimal("8.5"))
        self.assertEqual(Movie.objects.get().status, Status.PLANNING.value)
        self.assertFalse(OutboundStateDelivery.objects.exists())
        self.assertIsNotNone(self.binding.last_reconciled_at)

    def test_different_ratings_become_a_conflict(self):
        """Neither side is overwritten until the user chooses."""
        self.set_local(Decimal(6))
        self.tmdb.ratings = {"movie/550": 9.0}

        report = self.run_sync("merge")

        self.assertEqual(report["conflicts"], 1)
        self.assertEqual(self.local(), Decimal(6))
        self.assertEqual(self.tmdb.writes, [])
        self.assertEqual(RatingSyncBaseline.objects.get().remote_score, Decimal(9))

    def test_exact_local_score_survives_a_half_point_match(self):
        """7.3 and TMDb's 7.5 agree, so the local precision is kept."""
        self.set_local(Decimal("7.3"))
        self.tmdb.ratings = {"movie/550": 7.5}

        report = self.run_sync("merge")

        self.assertEqual(report["conflicts"], 0)
        self.assertEqual(self.local(), Decimal("7.3"))

    def test_later_runs_follow_tmdb_changes_and_confirmed_clears(self):
        """After an agreement, a change on TMDb alone is brought in."""
        self.tmdb.ratings = {"movie/550": 8.0}
        self.run_sync("import")

        self.tmdb.ratings["movie/550"] = 4.0
        self.assertEqual(self.run_sync("automatic")["imported"], 1)
        self.assertEqual(self.local(), Decimal(4))

        del self.tmdb.ratings["movie/550"]
        self.assertEqual(self.run_sync("automatic")["cleared"], 1)
        self.assertIsNone(self.local())
        self.assertEqual(Movie.objects.count(), 1)

    def test_an_unreadable_list_changes_nothing(self):
        """A failed page must not look like a cleared rating."""
        self.tmdb.ratings = {"movie/550": 8.0}
        self.run_sync("import")
        first_run = self.binding.last_reconciled_at

        self.tmdb.broken_page = True
        report = self.run_sync("automatic")

        self.assertIn("error", report)
        self.assertEqual(self.local(), Decimal(8))
        self.assertEqual(self.binding.last_reconciled_at, first_run)

    def test_export_sends_only_what_tmdb_lacks(self):
        """Filling gaps never replaces a rating TMDb already holds."""
        self.set_local(Decimal(6))

        with self.captureOnCommitCallbacks(execute=True):
            report = self.run_sync("export")

        self.assertEqual(report["exported"], 1)
        self.assertEqual(self.tmdb.ratings, {"movie/550": 6.0})
        self.assertEqual(RatingSyncBaseline.objects.get().score, Decimal(6))

    def test_import_only_never_writes_to_tmdb(self):
        """Without the outbound direction nothing is queued."""
        self.allow("inbound")
        self.set_local(Decimal(6))

        report = self.run_sync("import")

        self.assertEqual(report["exported"], 0)
        self.assertFalse(OutboundStateDelivery.objects.exists())

    def test_an_episode_rating_reaches_its_plays(self):
        """Episode ids map by show, season and episode numbers."""
        season, episode_item = self.episode_fixture()
        Episode.objects.create(related_season=season, item=episode_item)
        self.tmdb.ratings = {"tv/100/season/1/episode/2": 9.0}

        report = self.run_sync("import")

        self.assertEqual(report["imported"], 1)
        self.assertEqual(Episode.ratings.get(item=episode_item).score, Decimal(9))

    def test_resolving_a_conflict_either_way(self):
        """The user's choice is applied to the other side only."""
        for keep, expected_local, expected_remote in (
            ("provider", Decimal(9), 9.0),
            ("floppy", Decimal(6), 6.0),
        ):
            with self.subTest(keep=keep):
                RatingSyncBaseline.objects.all().delete()
                self.set_local(Decimal(6))
                self.tmdb.ratings = {"movie/550": 9.0}
                self.run_sync("merge")
                conflict = RatingSyncBaseline.objects.get(conflict=True)

                with self.captureOnCommitCallbacks(execute=True):
                    self.client.post(
                        reverse("tmdb_resolve_conflicts"),
                        {f"conflict_{conflict.pk}": keep},
                    )

                self.assertEqual(self.local(), expected_local)
                self.assertEqual(self.tmdb.ratings["movie/550"], expected_remote)
                self.assertFalse(RatingSyncBaseline.objects.filter(conflict=True).exists())

    def test_delivery_task_result_is_storable(self):
        """The task returns plain text, not the delivery row."""
        self.set_local(Decimal(6))

        with self.captureOnCommitCallbacks() as callbacks:
            self.run_sync("export")
        delivery = OutboundStateDelivery.objects.get()

        self.assertEqual(deliver_watched_state(delivery.pk), "delivered")
        self.assertTrue(callbacks)

    def test_using_tmdbs_score_drops_the_queued_edit(self):
        """A send still waiting must not put the rejected score back."""
        self.set_local(Decimal(6))
        self.tmdb.ratings = {"movie/550": 9.0}
        self.run_sync("merge")
        conflict = RatingSyncBaseline.objects.get(conflict=True)
        with self.captureOnCommitCallbacks():
            self.edit("7")
        delivery = OutboundStateDelivery.objects.get()

        self.client.post(
            reverse("tmdb_resolve_conflicts"), {f"conflict_{conflict.pk}": "provider"}
        )
        deliver_watched_state(delivery.pk)

        self.assertEqual(self.local(), Decimal(9))
        self.assertEqual(self.tmdb.ratings["movie/550"], 9.0)

    def test_schedule_waits_for_a_first_import(self):
        """Turning import on does not pull history by itself."""
        self.tmdb.ratings = {"movie/550": 8.0}

        self.assertEqual(schedule_incoming_rating_sync(), 0)

        self.assertIsNone(self.local())

    def test_settings_keep_each_direction_independent(self):
        """The two switches approve their own capability."""
        self.client.post(reverse("tmdb_settings"), {"import_enabled": "on"})
        self.binding.refresh_from_db()

        self.assertTrue(rating_pull.can_pull(self.binding))
        self.assertFalse(rating_pull.can_push(self.binding))

    def test_sync_tab_offers_runs_and_conflicts(self):
        """Web and native render these same form models."""
        self.set_local(Decimal(6))
        self.tmdb.ratings = {"movie/550": 9.0}
        self.run_sync("merge")

        response = self.client.get(
            reverse("provider_detail", args=["tmdb"]) + "?tab=sync"
        )

        forms = response.context["provider_forms"]
        self.assertEqual(
            [option["value"] for option in forms["tmdb_run"]["fields"][0]["options"]],
            ["compare", "import", "export", "merge"],
        )
        self.assertEqual(
            [option["label"] for option in forms["tmdb_conflicts"]["fields"][0]["options"]],
            ["Decide later", "Keep Floppy: 6", "Use TMDB: 9"],
        )

    def test_explanatory_text_fits_one_phone_line(self):
        """C-ROW: text under a heading, group or row is about 44 characters."""
        self.set_local(Decimal(6))
        self.tmdb.ratings = {"movie/550": 9.0}
        self.run_sync("merge")

        for tab in ("connection", "sync"):
            forms = self.client.get(
                reverse("provider_detail", args=["tmdb"]) + f"?tab={tab}"
            ).context["provider_forms"]
            for form in forms.values():
                texts = [form.get("intro", "")]
                texts += [field.get("help", "") for field in form["fields"]]
                for text in texts:
                    with self.subTest(tab=tab, text=str(text)):
                        self.assertLessEqual(len(str(text)), 44)

    def test_activity_lists_the_run_as_short_rows(self):
        """Each count is its own row rather than a paragraph."""
        self.tmdb.ratings = {"movie/550": 8.0, "movie/1": 3.0}
        self.run_sync("compare")

        response = self.client.get(
            reverse("provider_detail", args=["tmdb"]) + "?tab=activity"
        )

        groups = response.context["provider_detail"]["statusGroups"]
        rows = next(g["rows"] for g in groups if g["title"] == "Last comparison")
        self.assertEqual(
            [(row["label"], row["value"]) for row in rows][-3:],
            [("Conflicts", "0"), ("Not in your library", "1"), ("No TMDB match", "0")],
        )

    def test_display_switch_needs_no_account(self):
        """Hiding TMDb's community score is a viewer preference."""
        self.account.delete()

        self.client.post(reverse("tmdb_display_ratings"), {})
        self.user.refresh_from_db()

        self.assertFalse(self.user.metadata_field_preferences["rating_visibility"]["tmdb"])
        response = self.client.get(
            reverse("provider_detail", args=["tmdb"]) + "?tab=connection"
        )
        self.assertFalse(
            response.context["provider_forms"]["tmdb_display"]["fields"][0]["value"]
        )

    def test_the_native_app_saves_through_the_same_forms(self):
        """The form API reaches the same views the web page posts to."""
        response = self.client.post(
            "/api/v1/providers/tmdb/forms/tmdb_sync/",
            {"tab": "sync", "values": {"enabled": False, "import_enabled": True}},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.binding.refresh_from_db()
        self.assertTrue(rating_pull.can_pull(self.binding))
        self.assertFalse(rating_pull.can_push(self.binding))
