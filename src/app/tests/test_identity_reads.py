import csv
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from app.history_cache_day_builder import build_history_day
from app.history_cache_range_prefetch import HistoryRangePrefetch
from app.history_cache_utils import history_day_key
from app.models import TV, Episode, Item, Movie, Season
from app.services.floppy_identity import identity_for_item
from app.services.identity_watches import (
    completed_addresses,
    episode_plays,
    episode_watch_summary,
)
from app.statistics_aggregator import _group_catalog_statistics, _RangeAccumulators
from app.statistics_day_builder import _movie_stat_rows
from integrations.exports import generate_rows
from integrations.external_references import (
    bind_source_play,
    retain_playback_event,
    set_playback_source_target,
)
from integrations.models import ExternalReference


class IdentityReadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.admin = users.objects.create_superuser("catalog-editor")
        cls.viewer = users.objects.create_user("viewer")
        cls.other = users.objects.create_user("other-viewer")
        cls.shows, cls.seasons, cls.episodes = {}, {}, {}
        for source, media_id in (("tmdb", "46648"), ("tvdb", "270633")):
            cls.shows[source] = Item.objects.create(
                source=source,
                media_id=media_id,
                media_type="tv",
                title="True Detective",
            )
            cls.seasons[source] = Item.objects.create(
                source=source,
                media_id=media_id,
                media_type="season",
                season_number=1,
                title="Season 1",
            )
            for number in range(1, 9):
                cls.episodes[source, number] = Item.objects.create(
                    source=source,
                    media_id=media_id,
                    media_type="episode",
                    season_number=1,
                    episode_number=number,
                    title=f"Episode {number}",
                )

    def track(self, source, viewer):
        show = TV.objects.create(item=self.shows[source], user=viewer)
        season = Season.objects.create(
            item=self.seasons[source],
            related_tv=show,
            user=viewer,
        )
        return show, season

    def play(self, source, number, tracker):
        return Episode.objects.create(
            item=self.episodes[source, number],
            related_season=tracker,
            end_date=timezone.now(),
        )

    def link(self, left, right, action="link"):
        from app.services.floppy_identity import identity_for_item, set_relationship

        left, right = identity_for_item(left), identity_for_item(right)
        set_relationship(self.admin, left, right, action, shared=True)
        return left, right

    def test_each_address_reads_all_three_plays_for_its_viewer(self):
        _, local = self.track("tmdb", self.viewer)
        _, peer = self.track("tvdb", self.viewer)
        _, other = self.track("tvdb", self.other)
        individual = {
            self.play("tmdb", 8, local).pk,
            self.play("tmdb", 8, local).pk,
            self.play("tvdb", 8, peer).pk,
        }
        private = self.play("tvdb", 8, other)
        self.link(self.shows["tmdb"], self.shows["tvdb"])
        self.link(self.seasons["tmdb"], self.seasons["tvdb"])
        for address in self.link(self.episodes["tmdb", 8], self.episodes["tvdb", 8]):
            seen = episode_plays(address, self.viewer)
            self.assertEqual(set(seen.values_list("pk", flat=True)), individual)
            self.assertEqual(list(episode_plays(address, self.other)), [private])

    def test_reading_one_episode_never_resolves_the_viewers_other_plays(self):
        """The play rules cost seconds on a long history, so only candidates get them (#2649)."""
        _, local = self.track("tmdb", self.viewer)
        plays = {number: self.play("tmdb", number, local) for number in range(1, 9)}
        addressed = identity_for_item(self.episodes["tmdb", 8])
        reads = {
            "episode page": (
                lambda: list(episode_plays(addressed, self.viewer)), [plays[8]],
            ),
            "season rows": (
                lambda: episode_watch_summary(self.viewer, [addressed.item_id]),
                {addressed.item_id: (1, plays[8].end_date)},
            ),
        }
        for name, (read, expected) in reads.items():
            with self.subTest(name), CaptureQueriesContext(connection) as queries:
                self.assertEqual(read(), expected)
            resolving = [
                query["sql"] for query in queries
                if "CASE WHEN" in query["sql"] and 'FROM "app_episode"' in query["sql"]
            ]
            self.assertEqual(len(resolving), 1, name)
            self.assertIn(f'"app_episode"."id" IN ({plays[8].pk})', resolving[0], name)

    def test_watch_summary_reports_the_latest_dated_play(self):
        _, local = self.track("tmdb", self.viewer)
        older, latest, undated = (self.play("tmdb", 8, local) for _ in range(3))
        Episode.objects.filter(pk=older.pk).update(
            end_date=latest.end_date - timedelta(days=1), notes="older",
        )
        Episode.objects.filter(pk=undated.pk).update(end_date=None, notes="undated")
        item_id = self.episodes["tmdb", 8].pk
        self.assertEqual(
            episode_watch_summary(self.viewer, [item_id], include_latest=True),
            {item_id: {
                "count": 3, "end_date": latest.end_date,
                "start_date": latest.start_date, "notes": False,
            }},
        )
        self.assertEqual(
            episode_watch_summary(self.viewer, [item_id]), {item_id: (3, latest.end_date)},
        )

    def test_progress_counts_episode_members_and_history_counts_plays(self):
        tv, local = self.track("tmdb", self.viewer)
        _, peer = self.track("tvdb", self.viewer)
        self.link(self.shows["tmdb"], self.shows["tvdb"])
        self.link(self.seasons["tmdb"], self.seasons["tvdb"])
        for number in (1, 2, 3):
            self.link(self.episodes["tmdb", number], self.episodes["tvdb", number])
        for number in (1, 2, 1):
            self.play("tmdb", number, local)
        overlap = self.play("tvdb", 1, peer)
        self.assertEqual(completed_addresses(tv)[0], {1: {1, 2}})
        self.assertEqual(
            Episode.objects.filter(related_season__user=self.viewer).count(), 4
        )
        self._assert_api_season_watches(self.viewer, {1: 3, 2: 1})

        overlap.delete()
        self.play("tvdb", 3, peer)
        self.assertEqual(completed_addresses(tv)[0], {1: {1, 2, 3}})
        self.assertEqual(
            Episode.objects.filter(related_season__user=self.viewer).count(), 4
        )
        self._assert_api_season_watches(self.viewer, {1: 2, 2: 1, 3: 1})
        _, other = self.track("tvdb", self.other)
        self.play("tvdb", 3, other)
        self._assert_api_season_watches(self.other, {3: 1})

    def _assert_api_season_watches(self, viewer, counts):
        self.client.force_login(viewer)
        with patch(
            "api.views.services.get_media_metadata",
            return_value={
                "episodes": [
                    {"episode_number": number, "season_number": 1, "show_id": "46648"}
                    for number in range(1, 9)
                ],
            },
        ):
            response = self.client.get(
                reverse("api_media_season_episodes", args=["tv", "tmdb", "46648", 1]),
            )
        self.assertEqual(response.status_code, 200)
        rows = response.json()["results"]
        self.assertEqual(len(rows), 8)
        for number, row in enumerate(rows, 1):
            self.assertEqual(row["watched"], number in counts)
            self.assertEqual(row["watch_count"], counts.get(number, 0))
            self.assertEqual(row["last_watched_at"] is not None, number in counts)

    def test_statistics_merge_title_totals_and_preserve_four_plays(self):
        self.link(self.shows["tmdb"], self.shows["tvdb"])
        stats = _RangeAccumulators()
        for provider, count in (("tmdb", 3), ("tvdb", 1)):
            item_id = self.shows[provider].pk
            stats.top_played_by_type["tv"][item_id] = {
                "item_id": item_id,
                "plays": count,
                "episode_count": count,
                "minutes": count * 50,
            }
        _group_catalog_statistics(stats, self.viewer, {})
        merged = list(stats.top_played_by_type["tv"].values())
        self.assertEqual(len(merged), 1)
        self.assertEqual(
            (merged[0]["plays"], merged[0]["episode_count"], merged[0]["minutes"]),
            (4, 4, 200),
        )

    def test_progress_collapses_an_explicit_duplicate_within_the_same_catalog(self):
        tv, tracker = self.track("tmdb", self.viewer)
        self.link(self.episodes["tmdb", 1], self.episodes["tmdb", 2])
        self.play("tmdb", 2, tracker)
        completed, duplicates = completed_addresses(tv, listed={(1, 1), (1, 2)})
        self.assertEqual(completed, {1: {1}})
        self.assertEqual(duplicates, {1: {2}})

    def test_progress_follows_a_corrected_source_play(self):
        shown, _ = self.track("tmdb", self.viewer)
        played, tracker = self.track("tvdb", self.viewer)
        watch = self.play("tvdb", 1, tracker)
        reference = ExternalReference.objects.create(
            user=self.viewer, integration="jellyfin", source_account="test-account",
            external_namespace="server-item", external_identity="native-episode",
            media_type="episode",
        )
        event = retain_playback_event(
            reference, account_key="test-account", server_key="test-server",
            event_id="one-episode-play", occurred_at=watch.end_date,
        )
        bind_source_play(event, watch)
        self.assertEqual(completed_addresses(shown)[0], {})
        self.assertEqual(completed_addresses(played)[0], {1: {1}})

        set_playback_source_target(self.viewer, reference.pk, self.episodes["tmdb", 3])
        self.assertEqual(completed_addresses(shown)[0], {1: {3}})
        self.assertEqual(completed_addresses(played)[0], {})

    def test_progress_never_builds_one_oversized_statement(self):
        """PostgreSQL took 9 seconds to compile the former 48,000 character query."""
        tv, tracker = self.track("tmdb", self.viewer)
        self.play("tmdb", 1, tracker)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(completed_addresses(tv)[0], {1: {1}})
        self.assertLess(max(len(query["sql"]) for query in queries), 15_000)
        self.assertLessEqual(len(queries), 9)

    def test_daily_history_follows_the_viewers_source_binding_but_preserves_its_play(self):
        _, physical = self.track("tmdb", self.viewer)
        _, another_viewer = self.track("tmdb", self.other)
        watch = self.play("tmdb", 1, physical)
        other = self.play("tmdb", 1, another_viewer)
        reference = ExternalReference.objects.create(
            user=self.viewer, integration="jellyfin", source_account="test-account",
            external_namespace="server-item", external_identity="native-episode",
            media_type="episode",
        )
        event = retain_playback_event(
            reference, account_key="test-account", server_key="test-server",
            event_id="one-episode-play", occurred_at=watch.end_date,
        )
        bind_source_play(event, watch)
        day = timezone.localdate(watch.end_date)
        key = history_day_key(day)
        target = self.episodes["tvdb", 3]

        def read(viewer, pk):
            page = build_history_day(viewer, key, media_types=["episode"])
            window = HistoryRangePrefetch(
                viewer, [key], viewer.game_logging_style, {key: ["episode"]}
            )
            batch = build_history_day(viewer, key, media_types=["episode"], prefetch=window)
            self.assertEqual(batch["entries"], page["entries"])
            self.assertEqual(len(page["entries"]), 1)
            entry = page["entries"][0]
            self.assertEqual(entry["instance_id"], pk)
            return entry

        self.assertTrue(set_playback_source_target(self.viewer, reference.pk, target))
        corrected = read(self.viewer, watch.pk)
        self.assertEqual(corrected["tracking_item"]["id"], watch.item_id)
        self.assertEqual(corrected["item"]["floppy_id"], str(target.floppy_identity.pk))
        self.assertEqual(corrected["episode_label"], "S01E03")
        self.assertEqual(read(self.other, other.pk)["item"]["id"], other.item_id)

        self.assertTrue(set_playback_source_target(self.viewer, reference.pk))
        detached = read(self.viewer, watch.pk)
        self.assertIsNone(detached["item"])
        self.assertEqual(detached["tracking_item"]["id"], watch.item_id)
        self.assertEqual(detached["played_at_local"], corrected["played_at_local"])
        self.assertEqual(read(self.other, other.pk)["item"]["id"], other.item_id)

    def test_export_keeps_source_and_stable_address_for_an_owned_play(self):
        from app.services.floppy_identity import identity_for_item

        _, local = self.track("tmdb", self.viewer)
        _, private = self.track("tvdb", self.other)
        mine = self.play("tmdb", 8, local)
        theirs = self.play("tvdb", 8, private)
        self.link(self.shows["tmdb"], self.shows["tvdb"])
        self.link(self.seasons["tmdb"], self.seasons["tvdb"])
        mine_id, their_id = self.link(mine.item, theirs.item)
        self.assertEqual(identity_for_item(mine.item).pk, mine_id.pk)
        rows = list(
            csv.DictReader(
                StringIO(
                    "".join(
                        generate_rows(
                            self.viewer,
                            media_types=["episode"],
                            include_lists=False,
                            include_collection=False,
                        )
                    )
                )
            )
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "tmdb")
        self.assertEqual(rows[0]["floppy_kind"], "episode")
        self.assertEqual(rows[0]["floppy_id"], str(mine_id.pk))
        self.assertNotEqual(rows[0]["floppy_id"], str(their_id.pk))

    def test_statistics_reads_real_movie_rewatches_once_each(self):
        film = Item.objects.create(
            source="tmdb",
            media_type="movie",
            media_id="603",
            title="The Matrix",
            runtime_minutes=136,
        )
        now = timezone.now()
        movie = Movie.objects.create(item=film, user=self.viewer)
        play_times = [now - timedelta(hours=4), now - timedelta(hours=1)]
        for moment in play_times:
            movie.watch(moment)
        other = Movie.objects.create(item=film, user=self.other)
        other.watch(now)

        rows = list(_movie_stat_rows(self.viewer, now - timedelta(days=1), now))
        self.assertEqual({row["end_date"] for row in rows}, set(play_times))
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["id"] for row in rows}, {movie.pk})
        self.assertEqual(sum(row["item__runtime_minutes"] for row in rows), 272)
