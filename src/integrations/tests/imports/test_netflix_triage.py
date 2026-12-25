"""Grouping, previewing and applying parked Netflix rows."""

import json
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import Movie
from integrations import netflix_triage
from integrations.imports import netflix
from integrations.models import NetflixPendingRow

OFFICE_S3 = {1: "gaywitchhunt", 2: "theconvict", 13: "safetytraining"}


def _season_metadata(media_type, tmdb_id, title, season_number=None, language=None):
    if media_type == "season":
        return {
            "episodes": [
                {"episode_number": number, "name": name}
                for number, name in OFFICE_S3.items()
            ],
        }
    return {"title": "The Office", "related": {"seasons": [{"season_number": 3}]}}


class TriageTestCase(TestCase):
    """Shared user and row factory."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="test", password="12345",
        )

    def row(self, title, day=11, media_type="tv", **extra):
        extra.setdefault("watched_at", date(2023, 4, day) if day else None)
        return NetflixPendingRow.objects.create(
            user=self.user, title=title, media_type=media_type, **extra,
        )


class GroupingTests(TriageTestCase):
    """Which rows land together."""

    def test_series_rows_group_by_name_and_biggest_group_leads(self):
        self.row("Dune", media_type="movie", reason="no_match")
        self.row("The Office: Season 3: The Convict", day=12, series_key="The Office")
        self.row("The Office: Season 3: Gay Witch Hunt", series_key="The Office")

        groups = netflix_triage.group_rows(netflix_triage.pending_rows(self.user))

        self.assertEqual(
            [(summary["kind"], summary["name"], summary["count"])
             for summary, _rows in groups],
            [("show", "The Office", 2), ("title", "Dune", 1)],
        )
        self.assertEqual(groups[0][0]["firstWatched"], "2023-04-11")
        self.assertEqual(groups[0][0]["lastWatched"], "2023-04-12")

    def test_unlabelled_colon_titles_sharing_a_prefix_form_a_show(self):
        self.row("Black Lagoon: Eagle Hunting", media_type="movie")
        self.row("Black Lagoon: Chase", day=12, media_type="movie")
        self.row("Black Lagoon: Ring-Ding Ship", day=13, media_type="movie")
        self.row("Mission: Impossible - Fallout", day=14, media_type="movie")
        self.row("Mission: Impossible - Rogue Nation", day=15, media_type="movie")

        groups = netflix_triage.group_rows(netflix_triage.pending_rows(self.user))

        self.assertEqual(
            [(summary["kind"], summary["name"]) for summary, _rows in groups],
            [
                ("show", "Black Lagoon"),
                ("title", "Mission: Impossible - Fallout"),
                ("title", "Mission: Impossible - Rogue Nation"),
            ],
        )

    def test_an_unreadable_date_stays_with_its_title(self):
        self.row("The Office: Season 3: The Convict", day=None, series_key="The Office")
        self.row("The Office: Season 3: Gay Witch Hunt", series_key="The Office")

        groups = netflix_triage.group_rows(netflix_triage.pending_rows(self.user))

        self.assertEqual(
            [(summary["kind"], summary["count"]) for summary, _rows in groups],
            [("show", 2)],
        )

    def test_a_suggestion_lists_only_the_plays_ready_to_add(self):
        match = {"id": "2316", "title": "The Office", "year": 2005,
                 "image": "", "mediaType": "tv"}
        ready = self.row("The Office: Season 3: The Convict", series_key="The Office",
                         suggestion={**match, "season": 3, "episode": 9})
        self.row("The Office: Season 3: Extended", day=12, series_key="The Office",
                 suggestion={**match, "season": None, "episode": None})
        self.row("The Office: Season 3: Undated", day=None, series_key="The Office",
                 suggestion={**match, "season": 3, "episode": 10})

        group = netflix_triage.overview(self.user)["groups"][0]

        self.assertEqual(group["match"], match)
        self.assertEqual(group["ready"], [
            {"row_id": ready.id, "tmdb_id": 2316, "media_type": "tv",
             "season": 3, "episode": 9},
        ])

    def test_other_users_and_resolved_rows_are_left_out(self):
        other = get_user_model().objects.create_user(username="other", password="x")
        NetflixPendingRow.objects.create(user=other, title="Theirs", media_type="movie")
        self.row("Done", media_type="movie", status="resolved")

        self.assertEqual(netflix_triage.overview(self.user), {"groups": [], "total": 0})


@patch.object(netflix.NetflixResolver, "_get_metadata", side_effect=_season_metadata)
class PreviewTests(TriageTestCase):
    """What one show choice would do to a group."""

    def preview(self, rows, **kwargs):
        return netflix_triage.preview(self.user, rows, "The Office", "2316", **kwargs)

    def test_episode_titles_match_and_the_odd_one_is_reported(self, _meta):
        rows = [
            self.row("The Office: Season 3: The Convict"),
            self.row("The Office: Season 3: Extended Cut", day=12),
        ]

        first, second = self.preview(rows)

        self.assertEqual(
            (first["ok"], first["season"], first["episode"], first["episodeName"]),
            (True, 3, 2, "theconvict"),
        )
        self.assertEqual((second["ok"], second["problem"]), (False, "episode_not_found"))

    def test_watch_order_numbers_rows_that_name_no_episode(self, _meta):
        rows = [self.row("The Office"), self.row("The Office", day=12)]

        results = self.preview(rows, season=3, start_episode=1)

        self.assertEqual([(r["episode"], r["ok"]) for r in results], [(1, True), (2, True)])

    def test_numbering_past_the_season_is_not_clean(self, _meta):
        results = self.preview([self.row("The Office")], season=3, start_episode=99)

        self.assertEqual((results[0]["ok"], results[0]["problem"]), (False, "missing_episode"))

    def test_a_row_without_a_date_is_matched_but_not_clean(self, _meta):
        results = self.preview(
            [self.row("The Office: Season 3: The Convict", day=None)],
        )

        self.assertEqual((results[0]["ok"], results[0]["problem"]), (False, "date"))
        self.assertEqual(results[0]["episode"], 2)

    def test_preview_never_records(self, _meta):
        row = self.row("The Office: Season 3: The Convict")

        self.preview([row])

        row.refresh_from_db()
        self.assertEqual(row.status, "pending")


class ApplyAndDismissTests(TriageTestCase):
    """Recording a reviewed slice, and dismissing."""

    @patch.object(netflix.NetflixResolver, "_get_metadata")
    def test_apply_records_with_a_typed_date_and_reports_the_failures(self, mock_meta):
        mock_meta.return_value = {"title": "Dune", "image": "x", "media_id": "438631"}
        dated = self.row("Dune", day=None, media_type="movie", raw_date="13/31/23")
        unchosen = self.row("Heat", media_type="movie")

        result = netflix_triage.apply_items(
            self.user,
            [
                {"row_id": dated.id, "tmdb_id": 438631, "media_type": "movie",
                 "date": "2023-06-01"},
                {"row_id": unchosen.id, "media_type": "movie"},
                {"row_id": 999999, "tmdb_id": 1, "media_type": "movie"},
            ],
        )

        self.assertEqual(result["recorded"], [dated.id])
        self.assertEqual([error["id"] for error in result["errors"]], [unchosen.id])
        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.end_date.date(), date(2023, 6, 1))
        dated.refresh_from_db()
        self.assertEqual(dated.status, "resolved")

    def test_apply_refuses_a_row_with_no_date_at_all(self):
        row = self.row("Dune", day=None, media_type="movie")

        result = netflix_triage.apply_items(
            self.user, [{"row_id": row.id, "tmdb_id": 1, "media_type": "movie"}],
        )

        self.assertEqual(result["recorded"], [])
        self.assertIn("date", result["errors"][0]["message"])

    def test_dismiss_only_touches_the_users_pending_rows(self):
        other = get_user_model().objects.create_user(username="other", password="x")
        theirs = NetflixPendingRow.objects.create(
            user=other, title="Theirs", media_type="movie",
        )
        mine = self.row("Mine", media_type="movie")

        self.assertEqual(netflix_triage.dismiss(self.user, [mine.id, theirs.id, "x"]), [mine.id])
        theirs.refresh_from_db()
        self.assertEqual(theirs.status, "pending")

    def test_restore_undoes_a_dismissal_once(self):
        row = self.row("Mine", media_type="movie")
        netflix_triage.dismiss(self.user, [row.id])
        # The same play was parked again by a later import.
        again = self.row("Mine", media_type="movie")

        self.assertEqual(netflix_triage.restore(self.user, [row.id]), [])
        again.delete()
        self.assertEqual(netflix_triage.restore(self.user, [row.id]), [row.id])
        row.refresh_from_db()
        self.assertEqual((row.status, row.resolved_at), ("pending", None))


class TriageViewTests(TriageTestCase):
    """The JSON endpoints the review page calls."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def post(self, name, body):
        return self.client.post(
            reverse(name), json.dumps(body), content_type="application/json",
        )

    def test_groups_then_one_groups_rows(self):
        self.row("The Office: Season 3: The Convict", reason="ambiguous")

        overview = self.client.get(reverse("netflix_triage_groups")).json()
        group = overview["groups"][0]
        detail = self.client.get(
            reverse("netflix_triage_groups"), {"group": group["id"]},
        ).json()

        self.assertEqual(overview["total"], 1)
        self.assertEqual(detail["rows"][0]["reason"], "ambiguous")

    def test_preview_rejects_an_unknown_group(self):
        response = self.post("netflix_triage_preview", {"group": "nope", "tmdb_id": 1})

        self.assertEqual(response.status_code, 400)

    def test_dismiss_endpoint(self):
        row = self.row("Mine", media_type="movie")

        response = self.post("netflix_triage_dismiss", {"row_ids": [row.id]})

        self.assertEqual(response.json(), {"dismissed": [row.id]})

    def test_restore_endpoint(self):
        row = self.row("Mine", media_type="movie", status="dismissed")

        response = self.post("netflix_triage_restore", {"row_ids": [row.id]})

        self.assertEqual(response.json(), {"restored": [row.id]})

    def test_history_says_what_each_reviewed_play_became(self):
        self.row("Still waiting", media_type="movie")
        skipped = self.row("Skipped", media_type="movie", status="dismissed")

        response = self.client.get(reverse("netflix_triage_history"))

        self.assertEqual(
            [(row["id"], row["skipped"]) for row in response.json()["rows"]],
            [(skipped.id, True)],
        )

    @patch("integrations.tasks.retry_netflix_pending.delay")
    def test_matching_again_is_queued_for_this_person(self, mock_delay):
        response = self.post("netflix_triage_rematch", {})

        self.assertEqual(response.json(), {"queued": True})
        mock_delay.assert_called_once_with(user_id=self.user.id)

    def test_writes_require_post(self):
        for name in ("netflix_triage_restore", "netflix_triage_apply", "netflix_triage_dismiss",
                     "netflix_triage_preview", "netflix_triage_rematch"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 405)


class ParkReasonTests(TriageTestCase):
    """The importer records why it parked a row."""

    @patch("integrations.imports.trakt.services.search")
    def test_ambiguous_title_keeps_reason_name_and_candidates(self, mock_search):
        mock_search.return_value = {
            "results": [
                {"media_id": 1, "title": "The Office", "year": 2005},
                {"media_id": 2, "title": "The Office", "year": 2001},
            ],
        }
        importer = netflix.NetflixImporter(None, self.user, "new")

        importer._add_pending(
            "The Office: Season 3: The Convict", None, "bad", "tv", 3, None,
        )

        row = NetflixPendingRow.objects.get()
        self.assertEqual(row.series_key, "The Office")
        self.assertEqual(row.reason, "date")
        self.assertEqual([c["year"] for c in row.candidates], [2005, 2001])
