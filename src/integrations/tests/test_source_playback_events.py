from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from io import BytesIO
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connections
from django.db.models.deletion import ProtectedError
from django.test import TransactionTestCase, override_settings

from app import live_playback
from app.models import TV, Episode, Item, Movie, MoviePlay, Season, Status
from app.services.floppy_identity import identity_for_item, set_relationship
from integrations import external_references
from integrations.imports.jellyfin_playback_reporting import (
    JellyfinPlaybackReportingImporter,
)
from integrations.models import (
    EmbyAccount,
    ExternalReference,
    JellyfinAccount,
    PlexAccount,
    RestoredPlaybackObservation,
    SourcePlaybackEvent,
)
from integrations.state.adapters.jellyfin import JellyfinStateAdapter
from integrations.tasks import process_webhook, pull_jellyfin_history
from integrations.webhooks.plex import PlexWebhookProcessor


class PlaybackEventTests(TransactionTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="viewer")
        self.account = JellyfinAccount.objects.create(
            user=self.user,
            base_url="https://jellyfin.invalid",
            api_key="test-data",
            jellyfin_user_id="profile",
            server_id="server-one",
            playback_reporting_available=True,
        )
        item = Item.objects.create(
            media_id="101", source="tmdb", media_type="movie", title="Film"
        )
        self.movie = Movie.objects.create(
            item=item, user=self.user, status="In progress"
        )
        self.library = self.enterContext(
            patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
        )
        self.library.return_value = []
        for path in (
            "integrations.imports.jellyfin_playback_reporting",
            "integrations.tasks._jellyfin_pull",
        ):
            self.enterContext(
                patch(f"{path}.decrypt_or_raise", return_value="test-only")
            )
        self.fetch = self.enterContext(
            patch("integrations.jellyfin_client.JellyfinClient.fetch_playback_activity")
        )
        self.enterContext(patch("events.tasks.reload_calendar.delay"))
        self.row = {
            "rowid": 5,
            "date_created": "2024-01-02 03:04:05",
            "user_id": "profile",
            "item_id": "server-object",
            "item_type": "Movie",
            "play_duration": 120,
        }
        self.film = {
            "Id": "server-object",
            "Type": "Movie",
            "RunTimeTicks": 1_200_000_000,
            "ProviderIds": {"Tmdb": "101"},
        }

    def test_pending_and_cursor_commit_as_one_and_retries_preserve_deletion(self):
        self.fetch.return_value = [self.row, dict(self.row, rowid=6)]
        retain = external_references.retain_playback_event

        def interrupted(*args, **kwargs):
            if kwargs["event_id"] == 6:
                raise RuntimeError("simulated persistence failure")
            return retain(*args, **kwargs)

        with (
            patch.object(
                external_references, "retain_playback_event", side_effect=interrupted
            ),
            self.assertRaises(RuntimeError),
        ):
            pull_jellyfin_history(self.user.pk, self.account.pk)
        self.account.refresh_from_db()
        self.assertIsNone(self.account.playback_reporting_last_rowid)
        self.assertFalse(SourcePlaybackEvent.objects.exists())
        pull_jellyfin_history(self.user.pk, self.account.pk)
        self.account.refresh_from_db()
        self.assertEqual(self.account.playback_reporting_last_rowid, 6)
        self.assertEqual(
            SourcePlaybackEvent.objects.filter(status="pending").count(), 2
        )
        self.fetch.return_value = []
        self.library.return_value = [self.film]
        with (
            patch.object(
                external_references,
                "bind_source_play",
                side_effect=RuntimeError("write failed"),
            ),
            self.assertRaises(RuntimeError),
        ):
            pull_jellyfin_history(self.user.pk, self.account.pk)
        self.assertFalse(MoviePlay.objects.exists())
        self.assertEqual(
            SourcePlaybackEvent.objects.filter(status="pending").count(), 2
        )
        pull_jellyfin_history(self.user.pk, self.account.pk)
        self.assertEqual(MoviePlay.objects.count(), 2)
        event = SourcePlaybackEvent.objects.get(event_id="5")
        original = event.movie_play_id
        event.movie_play.delete()
        self.fetch.return_value = [self.row]
        pull_jellyfin_history(self.user.pk, self.account.pk)
        event.refresh_from_db()
        self.assertEqual(
            (event.status, event.original_play_id, event.movie_play_id),
            ("deleted", original, None),
        )
        self.assertIsNotNone(event.deleted_at)
        self.assertEqual(MoviePlay.objects.count(), 1)

    def test_two_retries_create_one_play(self):
        importer = JellyfinPlaybackReportingImporter(self.user, self.account)
        importer.import_activity_rows([self.row, self.row])
        self.assertEqual(SourcePlaybackEvent.objects.count(), 1)
        self.library.return_value = [self.film]
        both = Barrier(2)

        def retry():
            try:
                owner = get_user_model().objects.get(pk=self.user.pk)
                account = JellyfinAccount.objects.get(pk=self.account.pk)
                both.wait(timeout=15)
                return JellyfinPlaybackReportingImporter(
                    owner, account
                ).import_activity_rows([])[0]["movie"]
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(retry) for _ in range(2)]
            self.assertEqual(sorted(f.result(timeout=30) for f in jobs), [0, 1])
        self.assertEqual(
            SourcePlaybackEvent.objects.get().movie_play_id, MoviePlay.objects.get().pk
        )

    def test_two_servers_same_catalog_item_can_be_corrected_separately(self):
        self.library.return_value = [self.film]
        self.fetch.return_value = [self.row]
        pull_jellyfin_history(self.user.pk, self.account.pk)
        second = JellyfinAccount.objects.create(
            user=self.user,
            base_url="https://other.invalid",
            api_key="test-data",
            jellyfin_user_id="profile",
            server_id="server-two",
            playback_reporting_available=True,
        )
        pull_jellyfin_history(self.user.pk, second.pk)
        first_event, other_event = SourcePlaybackEvent.objects.order_by("server_key")
        manual, _ = self.movie.watch(first_event.occurred_at)
        self.assertNotEqual(first_event.reference_id, other_event.reference_id)
        stranger = get_user_model().objects.create_user(username="stranger")
        with self.assertRaises(ExternalReference.DoesNotExist):
            external_references.set_playback_source_target(
                stranger, other_event.reference_id
            )
        self.assertTrue(
            external_references.set_playback_source_target(
                self.user,
                other_event.reference_id,
                addressed=self.movie.item.floppy_identity,
            )
        )
        self.assertFalse(
            external_references.set_playback_source_target(
                self.user,
                other_event.reference_id,
                addressed=self.movie.item.floppy_identity,
            )
        )
        addressed = MoviePlay.objects.filter(movie__user=self.user).annotate(
            catalog=external_references.source_playback_item_id(
                fallback="movie__item_id"
            )
        )
        self.assertEqual(
            set(
                addressed.filter(catalog=self.movie.item_id).values_list(
                    "pk", flat=True
                )
            ),
            {manual.pk, first_event.movie_play_id},
        )
        self.assertEqual(addressed.get(catalog=None).pk, other_event.movie_play_id)
        replacement = Item.objects.create(
            source="tmdb", media_id="202", media_type="movie", title="Other edition"
        )
        external_references.set_playback_source_target(
            self.user,
            other_event.reference_id,
            replacement,
            addressed=replacement.floppy_identity,
        )
        self.assertEqual(
            addressed.get(catalog=replacement.pk).pk, other_event.movie_play_id
        )
        self.assertEqual(other_event.source_item_id, self.movie.item_id)

    def test_explicit_owner_correction_retries_without_another_pull(self):
        from integrations.tasks._jellyfin_pull import retry_jellyfin_source_events

        self.library.return_value = [dict(self.film, ProviderIds={})]
        self.fetch.return_value = [self.row]
        pull_jellyfin_history(self.user.pk, self.account.pk)
        event = SourcePlaybackEvent.objects.get()
        self.assertEqual(event.status, "pending")
        with patch.object(
            retry_jellyfin_source_events,
            "delay",
            side_effect=retry_jellyfin_source_events.run,
        ) as dispatch:
            external_references.set_playback_source_target(
                self.user, event.reference_id, self.movie.item
            )
        dispatch.assert_called_once_with(self.user.pk, self.account.pk)
        event.refresh_from_db()
        self.assertEqual(
            (event.status, event.movie_play.movie.item_id),
            ("played", self.movie.item_id),
        )
        self.assertEqual(self.fetch.call_count, 1)

    def test_unidentified_deliveries_remain_uncertain(self):
        self.library.return_value = [self.film]
        self.fetch.return_value = [
            dict(self.row, rowid=None),
            dict(self.row, rowid=None),
        ]
        pull_jellyfin_history(self.user.pk, self.account.pk)
        self.fetch.assert_called_once()
        self.assertEqual(
            SourcePlaybackEvent.objects.filter(status="uncertain", event_id="").count(),
            2,
        )
        self.assertFalse(MoviePlay.objects.exists())

    def test_unidentified_backfill_respects_detach_and_deletion(self):
        self.enterContext(
            patch(
                "integrations.jellyfin_client.JellyfinClient.iter_library_items",
                side_effect=lambda **_: self.library.return_value,
            )
        )
        importer = JellyfinPlaybackReportingImporter(self.user, self.account)
        self.library.return_value = [
            {
                **self.film,
                "UserData": {"Played": True, "LastPlayedDate": "2024-01-02T03:04:05Z"},
            }
        ]
        importer.import_library_backfill()
        event = SourcePlaybackEvent.objects.get()
        event.movie_play.delete()
        importer.import_library_backfill()
        self.assertEqual(MoviePlay.objects.count(), 0)
        self.assertEqual(
            sorted(SourcePlaybackEvent.objects.values_list("status", flat=True)),
            ["deleted", "uncertain"],
        )
        external_references.set_playback_source_target(self.user, event.reference_id)
        self.library.return_value[0]["UserData"]["LastPlayedDate"] = (
            "2024-02-03T00:00:00Z"
        )
        importer.import_library_backfill()
        self.assertFalse(MoviePlay.objects.exists())
        self.assertEqual(
            SourcePlaybackEvent.objects.filter(status="uncertain").count(), 2
        )

    def test_withdrawn_native_membership_keeps_the_same_retained_episode_pending(self):
        from app.services.episode_evidence import (
            lock_episode_series,
            replace_provider_observations,
        )

        def publish(rows):
            return replace_provider_observations(
                "tmdb",
                "101",
                1,
                subject="season:1",
                issuer="tmdb_season_listing",
                observations=rows,
                order_key="default",
                edition="default",
            )

        native = {"entity_type": "episode", "native_id": "789", "episode_number": 1}
        publish([native])
        self.library.return_value = [
            {"Type": "Series", "Id": "series", "ProviderIds": {"Tmdb": "101"}},
            {
                "Type": "Episode",
                "Id": "remote",
                "SeriesId": "series",
                "ProviderIds": {"Tmdb": "789"},
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "RunTimeTicks": 1_200_000_000,
            },
        ]
        self.fetch.return_value = [
            dict(self.row, item_type="Episode", item_id="remote")
        ]

        def withdraw(pairs):
            publish([])
            lock_episode_series(pairs)

        with patch(
            "integrations.imports.jellyfin_playback_reporting.lock_episode_series",
            side_effect=withdraw,
        ):
            pull_jellyfin_history(self.user.pk, self.account.pk)
        receipt = SourcePlaybackEvent.objects.get(event_id="5")
        self.assertEqual((receipt.status, receipt.episode_play_id), ("pending", None))
        self.assertEqual(
            (receipt.candidate_provider, receipt.candidate_series), ("tmdb", "101")
        )
        with patch(
            "integrations.tasks._jellyfin_pull.retry_jellyfin_source_events.delay"
        ) as queue:
            publish([{**native, "cross_ids": {"imdb": "tt0000789"}}])
        queue.assert_called_once_with(self.user.pk, self.account.pk)

        from uuid import NAMESPACE_URL, uuid5

        from app.models import TV, Episode, Season

        self.account.identity_scope = "old-connection"
        self.account.save(update_fields=["identity_scope"])
        tv = TV.objects.create(
            user=self.user,
            item=Item.objects.create(
                source="tmdb", media_id="101", media_type="tv", title="Show"
            ),
            status="In progress",
        )
        season = Season.objects.create(
            user=self.user,
            related_tv=tv,
            item=Item.objects.create(
                source="tmdb",
                media_id="101",
                media_type="season",
                season_number=1,
                title="Season",
            ),
            status="In progress",
        )
        original = Episode.objects.create(
            related_season=season,
            item=Item.objects.create(
                source="tmdb",
                media_id="101",
                media_type="episode",
                season_number=1,
                episode_number=1,
                provider_episode_id="999",
                title="Earlier edition",
            ),
            end_date=receipt.occurred_at,
            watch_operation_id=uuid5(
                NAMESPACE_URL, "jellyfin-playback-reporting:old-connection:rowid:5"
            ),
        )
        self.fetch.return_value = []
        pull_jellyfin_history(self.user.pk, self.account.pk)
        receipt.refresh_from_db()
        self.assertEqual((receipt.status, receipt.episode_play_id), ("pending", None))
        self.assertEqual(Episode.objects.get().pk, original.pk)
        self.assertEqual(original.item.provider_episode_id, "999")

    def test_backfill_saves_an_episode_recorded_without_a_provider_id(self):
        """#2710: an older episode row with a blank ID rolled the watch back."""
        from app.services.episode_evidence import replace_provider_observations

        replace_provider_observations(
            "tmdb",
            "101",
            1,
            subject="season:1",
            issuer="tmdb_season_listing",
            observations=[
                {"entity_type": "episode", "native_id": "789", "episode_number": 1}
            ],
            order_key="default",
            edition="default",
        )
        item = Item.objects.create(
            source="tmdb",
            media_id="101",
            media_type="episode",
            season_number=1,
            episode_number=1,
            title="Pilot",
        )
        season = {
            "title": "Show",
            "image": "",
            "season_number": 1,
            "max_progress": 1,
            "episodes": [{"episode_number": 1, "id": 789, "name": "Pilot"}],
        }

        def metadata(media_type, *_args, **_kwargs):
            if media_type == "season":
                return season
            return {"title": "Show", "image": "", "season/1": season}

        self.library.return_value = [
            {"Type": "Series", "Id": "series", "ProviderIds": {"Tmdb": "101"}}
        ]
        played = {
            "Type": "Episode",
            "Id": "remote",
            "SeriesId": "series",
            "ProviderIds": {"Tmdb": "789"},
            "ParentIndexNumber": 1,
            "IndexNumber": 1,
            "UserData": {"Played": True, "LastPlayedDate": "2024-01-02T03:04:05Z"},
        }
        self.account.playback_reporting_available = False
        self.account.save(update_fields=["playback_reporting_available"])
        with (
            patch(
                "integrations.jellyfin_client.JellyfinClient.iter_library_items",
                return_value=[played],
            ),
            patch(
                "integrations.jellyfin_client.JellyfinClient.probe_playback_reporting",
                return_value=False,
            ),
            patch("app.providers.services.get_media_metadata", side_effect=metadata),
        ):
            pull_jellyfin_history(self.user.pk, self.account.pk)
            pull_jellyfin_history(self.user.pk, self.account.pk)

        play = Episode.objects.get()
        self.assertEqual(play.item_id, item.pk)
        self.assertEqual(play.entry_source, "jellyfin")
        self.assertTrue(
            SourcePlaybackEvent.objects.filter(episode_play_id=play.pk).exists()
        )

    def test_private_archive_roundtrip_never_claims_authenticated_events(self):
        import csv
        import json
        from io import StringIO

        from integrations.exports import generate_rows
        from integrations.imports.yamtrack import importer
        from integrations.playback_portable import restore_source, source_rows

        self.fetch.return_value = [self.row]
        self.library.return_value = [self.film]
        pull_jellyfin_history(self.user.pk, self.account.pk)
        event = SourcePlaybackEvent.objects.get()
        external_references.set_playback_source_target(self.user, event.reference_id)
        rows = list(source_rows(self.user, media_types=["movie"]))
        self.assertEqual({r["kind"] for r in rows}, {"event", "decision"})
        self.assertEqual(list(source_rows(self.user, media_types=["episode"])), [])
        self.assertNotIn("server-one", json.dumps(rows))
        other = get_user_model().objects.create_user(username="restoring")
        self.assertFalse(list(source_rows(other)))
        data = StringIO()
        writer = csv.DictWriter(data, fieldnames=("row_type", "source_playback_data"))
        writer.writeheader()
        exported = "".join(
            generate_rows(
                self.user, ["movie"], include_collection=False, include_lists=False
            )
        )
        receipts = [
            row
            for row in csv.DictReader(StringIO(exported))
            if row["row_type"] == "source_playback_event"
        ]
        self.assertEqual(
            [json.loads(row["source_playback_data"]) for row in receipts], rows
        )
        for row in receipts:
            writer.writerow({key: row[key] for key in writer.fieldnames})
        for _ in range(2):
            importer(BytesIO(data.getvalue().encode()), other, "new")
        archived = RestoredPlaybackObservation.objects.filter(user=other)
        self.assertEqual(archived.count(), 2)
        self.assertEqual(
            archived.get(data__kind="event").source_identity.item_id, self.movie.item_id
        )
        self.assertFalse(SourcePlaybackEvent.objects.filter(user=other).exists())
        self.assertFalse(MoviePlay.objects.filter(movie__user=other).exists())
        self.assertTrue(all(r["restored"] for r in source_rows(other)))
        forged = dict(rows[0], status=["played"])
        self.assertFalse(restore_source(other, forged))
        real_connection = JellyfinAccount.objects.create(
            user=other,
            server_id="server-one",
            jellyfin_user_id="profile",
            base_url=self.account.base_url,
            api_key="test-only",
            playback_reporting_available=True,
        )
        Movie.objects.create(user=other, item=self.movie.item, status="In progress")
        pull_jellyfin_history(other.pk, real_connection.pk)
        self.assertEqual(SourcePlaybackEvent.objects.get(user=other).status, "played")
        self.assertEqual(MoviePlay.objects.filter(movie__user=other).count(), 1)

    def test_physical_merge_preserves_the_record_and_its_original_binding(self):
        from app.services.item_merge import merge_item

        self.fetch.return_value = [self.row]
        self.library.return_value = [self.film]
        pull_jellyfin_history(self.user.pk, self.account.pk)
        event = SourcePlaybackEvent.objects.get()
        keeper = Item.objects.create(
            source="tmdb", media_id="202", media_type="movie", title="Other"
        )
        with self.assertRaises(ProtectedError):
            merge_item(self.movie.item, keeper)
        event.refresh_from_db()
        self.assertEqual(event.status, "played")
        self.assertEqual(event.source_item_id, event.movie_play.movie.item_id)
        self.assertEqual(event.source_item_id, self.movie.item_id)

    def test_warm_history_and_statistics_drop_only_the_owners_play_days_after_commit(
        self,
    ):
        from django.core.cache import cache
        from django.db import transaction
        from django.utils import timezone

        from app import history_cache
        from app.history_cache_day_builder import _build_and_cache_history_day
        from app.models import StatisticsDirtyDay
        from app.statistics_day_builder import build_stats_for_day
        from app.statistics_day_cache import _day_cache_key as stats_key

        self.enterContext(patch("app.statistics_sync.ensure_sync"))
        self.enterContext(
            patch(
                "app.history_cache_lifecycle.schedule_history_refresh",
                return_value=True,
            )
        )
        self.fetch.return_value = [self.row]
        self.library.return_value = [self.film]
        pull_jellyfin_history(self.user.pk, self.account.pk)
        event = SourcePlaybackEvent.objects.get()
        day = timezone.localdate(event.movie_play.end_date)
        day_key = history_cache.history_day_key(day)
        target = Item.objects.create(
            media_id="202", source="tmdb", media_type="movie", title="Alternate"
        )
        other = get_user_model().objects.create_user("other-history-viewer")

        def warm(user):
            style = user.game_logging_style
            _build_and_cache_history_day(user, day_key, logging_style_override=style)
            build_stats_for_day(user.pk, day, user=user)
            keys = (
                history_cache._day_cache_key(user.pk, style, day_key),
                stats_key(user.pk, day),
            )
            for key in keys:
                self.assertIsNotNone(cache.get(key))
            return keys

        unaffected = warm(other)
        for destination in (target, None):
            affected = warm(self.user)
            StatisticsDirtyDay.objects.filter(user=self.user).delete()
            with transaction.atomic():
                self.assertTrue(
                    external_references.set_playback_source_target(
                        self.user, event.reference_id, destination
                    )
                )
                for key in affected:
                    self.assertIsNotNone(cache.get(key))
            for key in affected:
                self.assertIsNone(cache.get(key))
            self.assertEqual(
                list(
                    StatisticsDirtyDay.objects.filter(user=self.user).values_list(
                        "day", flat=True
                    )
                ),
                [day],
            )
            for key in unaffected:
                self.assertIsNotNone(cache.get(key))
        self.assertEqual(MoviePlay.objects.count(), 1)

    def _watch_flat_anime_movie(self):
        self.user.anime_enabled = True
        self.user.group_scrobbled_anime = False
        self.user.save(update_fields=["anime_enabled", "group_scrobbled_anime"])
        # The shared fixture's shell Movie row would now claim this play
        # (#2284: existing Movie tracking beats MAL classification). This
        # helper exercises untracked-as-movie diversion, so drop the row;
        # its item stays as the later rebind target.
        Movie.objects.filter(pk=self.movie.pk).delete()
        mappings = "integrations.webhooks.base.anime_mappings"
        self.enterContext(patch(f"{mappings}.fetch_mapping_data", return_value=[]))
        self.enterContext(
            patch(f"{mappings}.get_mal_id_from_tmdb_movie", return_value="437")
        )
        self.enterContext(patch(f"{mappings}.find_entries_for_mal_id", return_value=[]))
        metadata = self.enterContext(
            patch(
                "app.providers.mal.anime",
                return_value={
                    "source": "mal",
                    "media_type": "anime",
                    "media_id": "437",
                    "title": "Film",
                    "image": "",
                    "max_progress": 1,
                    "details": {"format": "Movie"},
                },
            )
        )
        payload = {
            "Event": "Stop",
            "ServerId": "server-one",
            "UserId": "profile",
            "Item": {**self.film, "Name": "Film", "UserData": {"Played": True}},
        }

        def send(key, when):
            process_webhook(
                "jellyfin", payload, self.user.pk, event_id=key, received_at=when
            )

        send("movie-operation", "2024-01-02T03:04:05Z")
        return send, metadata, payload

    def test_flat_anime_movie_receipt_follows_its_record_and_preserves_real_play_minutes(
        self,
    ):
        from django.utils import timezone

        from app.models import Anime
        from app.statistics_day_builder import SpanPrefetches, build_stats_for_day
        from integrations.playback_portable import restore_source, source_rows

        send, metadata, payload = self._watch_flat_anime_movie()
        receipt = SourcePlaybackEvent.objects.get()
        self.assertEqual(receipt.status, "played")
        play = receipt.anime_play
        self.assertEqual(
            (play.user_id, play.status, play.item.floppy_identity.kind),
            (self.user.pk, "Completed", "movie"),
        )
        self.assertEqual(receipt.original_play_id, play.pk)
        Item.objects.filter(pk=play.item_id).update(runtime_minutes=75)
        day = timezone.localdate(play.end_date)

        def totals():
            outputs = []
            for prefetch in (None, SpanPrefetches(self.user, [day]).for_day(day)):
                stats = build_stats_for_day(
                    self.user.pk, day, user=self.user, prefetch=prefetch
                )
                outputs.append(
                    (
                        {int(pk) for pk in stats["items"].get("anime", {})},
                        stats["daily_minutes_by_type"]["anime"],
                    )
                )
            self.assertEqual(outputs[0], outputs[1])
            return outputs[0]

        self.assertEqual(totals(), ({play.item_id}, 75))
        self.assertTrue(
            external_references.set_playback_source_target(
                self.user, receipt.reference_id, self.movie.item
            )
        )
        self.assertEqual(totals(), ({self.movie.item_id}, 75))
        self.assertTrue(
            external_references.set_playback_source_target(
                self.user, receipt.reference_id
            )
        )
        self.assertEqual(totals(), (set(), 75))
        data = next(r for r in source_rows(self.user) if r["kind"] == "event")
        self.assertTrue(restore_source(self.user, data))
        self.assertEqual(
            RestoredPlaybackObservation.objects.get().source_identity_id,
            play.item.floppy_identity.pk,
        )
        play.delete()
        send("movie-operation", "2024-01-02T03:04:05Z")
        receipt.refresh_from_db()
        self.assertEqual((receipt.status, receipt.anime_play_id), ("deleted", None))
        self.assertFalse(Anime.objects.exists())
        metadata.return_value = {
            **metadata.return_value,
            "max_progress": 2,
            "details": {"format": "Anime"},
        }
        payload["Item"] = {**payload["Item"], "Id": "another-record"}
        send("show-progress", "2024-02-01T00:00:00Z")
        progress = SourcePlaybackEvent.objects.get(delivery_id="show-progress")
        self.assertEqual((progress.status, progress.anime_play_id), ("uncertain", None))
        self.assertFalse(Anime.objects.exists())

    @override_settings(TEST_RUN_HISTORY_REFRESH=True)
    def test_history_reads_follow_anime_movie_binding_but_edit_the_recorded_watch(self):
        from datetime import timedelta

        from django.core.cache import cache
        from django.urls import reverse
        from django.utils import timezone
        from rest_framework.test import APIClient

        from app import history_cache
        from app.history_cache_range_prefetch import HistoryRangePrefetch
        from app.history_entry_builders import history_anime_rows, history_bound_items
        from app.models import Anime

        cache.clear()
        Item.objects.create(
            media_id="437",
            source="mal",
            media_type="anime",
            title="Film",
            format="Movie",
            runtime_minutes=75,
        )
        self._watch_flat_anime_movie()
        # The rebind target needs its tracking row for the non-mutation
        # assertions below; recreating it now cannot reroute the play.
        self.movie = Movie.objects.create(
            item=self.movie.item, user=self.user, status="In progress"
        )
        receipt = SourcePlaybackEvent.objects.get()
        play = receipt.anime_play
        Item.objects.filter(pk=self.movie.item_id).update(
            title="Corrected movie", runtime_minutes=90
        )
        key = history_cache.history_day_key(play.end_date)
        previous = history_cache.history_day_key(
            timezone.localdate(play.end_date) - timedelta(days=1)
        )
        keys = [previous, key]
        client = APIClient()
        client.force_authenticate(self.user)
        day_url = reverse("api_history_day", args=[key])
        play_url = (
            reverse("api_history_entry", args=["anime", play.pk])
            + "?record_type=anime_movie_play"
        )

        def check_reads(target, title):
            prefetched = HistoryRangePrefetch(
                self.user, keys, "repeats", dict.fromkeys(keys, ("anime",))
            )
            direct = history_cache.build_history_day(
                self.user, key, media_types=["anime"]
            )
            ranged = history_cache.build_history_day(
                self.user, key, media_types=["anime"], prefetch=prefetched
            )
            self.assertIsNone(
                history_cache.build_history_day(
                    self.user, previous, media_types=["anime"], prefetch=prefetched
                )
            )
            self.assertEqual(
                history_cache.build_history_index(self.user, media_types=["anime"]),
                [key],
            )
            whole = history_cache.build_history_days(self.user, {"media_type": "anime"})
            cached = history_cache.get_cached_history_day(self.user, key)
            response = client.get(day_url, {"media_type": "anime"})
            self.assertEqual(response.status_code, 200, response.content)
            public = response.json()["day"]
            self.assertEqual(public["entry_count"], 1)
            self.assertEqual(len(whole), 1)
            for reader, day in (
                ("direct", direct),
                ("ranged", ranged),
                ("full", whole[0]),
                ("direct-unfiltered", history_cache.build_history_day(self.user, key)),
                ("cached", cached),
                ("public", public),
            ):
                self.assertEqual(
                    (len(day["entries"]), day["total_minutes"]),
                    (1, 75),
                    (
                        reader,
                        [
                            (e["entry_key"], e["display_title"], e["episode_code"])
                            for e in day["entries"]
                        ],
                    ),
                )
                entry = day["entries"][0]
                self.assertEqual(
                    (
                        entry["media_type"],
                        entry["instance_id"],
                        entry["episode_code"],
                        entry["display_title"],
                    ),
                    ("anime", play.pk, None, title),
                )
                self.assertEqual((entry["item"] or {}).get("id"), target)
                self.assertEqual(entry["record_type"], "anime_movie_play")
                if target != play.item_id:
                    self.assertEqual(entry["tracking_item"]["id"], play.item_id)

        check_reads(play.item_id, "Film")
        external_references.set_playback_source_target(
            self.user, receipt.reference_id, self.movie.item
        )
        check_reads(self.movie.item_id, "Corrected movie")
        edit = client.patch(play_url, {"score": 8}, format="json")
        self.assertEqual(edit.status_code, 200, edit.content)
        play.refresh_from_db()
        self.movie.refresh_from_db()
        self.assertEqual(play.score, 8)
        self.assertIsNone(self.movie.score)
        self.assertEqual(
            client.patch(play_url, {"status": "Paused"}, format="json").status_code, 400
        )
        play.refresh_from_db()
        self.assertEqual(play.status, "Completed")
        external_references.set_playback_source_target(self.user, receipt.reference_id)
        check_reads(None, "Unlinked watch")
        other = get_user_model().objects.create_user(
            username="other-movie-history", anime_enabled=True
        )
        client.force_authenticate(other)
        self.assertEqual(
            client.get(day_url, {"media_type": "anime"}).json()["day"]["entry_count"], 0
        )
        self.assertEqual(client.delete(play_url).status_code, 404)
        legacy = Anime.objects.create(
            user=other,
            item_id=play.item_id,
            progress=1,
            status="Completed",
            start_date=play.start_date,
            end_date=play.end_date,
        )
        other_day = history_cache.build_history_day(other, key, media_types=["anime"])
        legacy_rows = list(history_anime_rows(Anime.objects.filter(user=other)))
        with self.assertNumQueries(0):
            self.assertEqual(history_bound_items(legacy_rows), {})
        self.assertEqual(
            [
                (entry["item"]["id"], entry["episode_code"])
                for entry in other_day["entries"]
            ],
            [(play.item_id, "E01")],
        )
        legacy_url = reverse("api_history_entry", args=["anime", legacy.pk])
        self.assertEqual(client.delete(legacy_url).status_code, 400)
        self.assertEqual(
            client.delete(legacy_url + "?record_type=anime_movie_play").status_code, 404
        )
        client.force_authenticate(self.user)
        self.assertEqual(client.delete(play_url).status_code, 204)
        self.assertFalse(Anime.objects.filter(pk=play.pk).exists())
        self.assertTrue(Anime.objects.filter(pk=legacy.pk).exists())
        self.assertTrue(Movie.objects.filter(pk=self.movie.pk).exists())
        self.assertEqual(
            client.get(day_url, {"media_type": "anime"}).json()["day"]["entry_count"], 0
        )
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, "deleted")

    def test_manual_anime_movie_history_keeps_archived_address_and_physical_edition(
        self,
    ):
        from django.utils import timezone

        from app import history_cache
        from app.models import Anime
        from app.services.floppy_identity import identity_for_item, set_relationship
        from app.services.identity_watches import record_addressed_watch

        original = Item.objects.create(
            source="tmdb", media_type="movie", media_id="3101", title="Original movie"
        )
        edition = Item.objects.create(
            source="mal",
            media_type="anime",
            media_id="4101",
            title="Festival edition",
            format="Movie",
            runtime_minutes=92,
        )
        anchor = identity_for_item(original)
        chosen = identity_for_item(edition)
        Movie.objects.create(user=self.user, item=original, status="Planning")
        Anime.objects.create(user=self.user, item=edition, status="Planning")
        set_relationship(self.user, anchor, chosen, "link_edition")
        watch, created = record_addressed_watch(
            self.user, anchor, chosen, played_at=timezone.now()
        )
        self.assertTrue(created)
        original.delete()
        anchor.refresh_from_db()
        self.assertIsNone(anchor.item_id)
        day = history_cache.build_history_day(
            self.user, watch.end_date.date(), media_types=["anime"]
        )
        self.assertEqual(len(day["entries"]), 1)
        row = day["entries"][0]
        self.assertEqual(
            (row["display_title"], row["runtime_minutes"], row["instance_id"]),
            ("Festival edition", 92, watch.pk),
        )
        self.assertEqual(
            (row["item"]["id"], row["item"]["floppy_id"]), (edition.pk, str(anchor.pk))
        )
        filtered = history_cache.build_history_days(
            self.user,
            {
                "media_type": "anime",
                "media_id": edition.media_id,
                "source": edition.source,
            },
        )
        self.assertIn(
            watch.pk,
            [entry["instance_id"] for day in filtered for entry in day["entries"]],
        )

    def test_webhook_media_versions_of_one_server_object_have_independent_bindings(
        self,
    ):
        self.enterContext(
            patch(
                "app.providers.tmdb.movie",
                return_value={"title": "Film", "image": "", "max_progress": 1},
            )
        )
        payload = {
            "Event": "Stop",
            "ServerId": "server-one",
            "UserId": "profile",
            "Item": {**self.film, "Name": "Film", "UserData": {"Played": True}},
        }
        for index, version in enumerate(("cut-a", "cut-b"), start=1):
            when = f"2024-01-0{index}T03:04:05Z"
            process_webhook(
                "jellyfin",
                {**payload, "MediaSourceId": version},
                self.user.pk,
                received_at=when,
                event_id=version,
            )
        events = list(
            SourcePlaybackEvent.objects.select_related("reference").order_by("pk")
        )
        self.assertEqual(
            [e.reference.metadata["media_source_id"] for e in events],
            ["cut-a", "cut-b"],
        )
        self.assertEqual(
            {e.reference.external_identity for e in events}, {"server-object"}
        )
        self.assertEqual({e.source_item_id for e in events}, {self.movie.item_id})
        self.assertNotEqual(events[0].reference_id, events[1].reference_id)
        external_references.set_playback_source_target(
            self.user, events[0].reference_id
        )
        effective = MoviePlay.objects.annotate(
            item_pk=external_references.source_playback_item_id(
                fallback="movie__item_id"
            )
        )
        self.assertEqual(effective.filter(item_pk=self.movie.item_id).count(), 1)

    def test_saved_jellyfin_player_links_follow_the_linked_title(self):
        from integrations.arr_library import server_link_groups
        from integrations.models import SourcePage

        source = self.movie.item
        peer = Item.objects.create(source="tvdb", media_type="movie", media_id="395")
        admin = get_user_model().objects.create_superuser("catalog-admin")
        set_relationship(admin, source.floppy_identity, peer.floppy_identity, "link", shared=True)
        another = JellyfinAccount.objects.create(
            user=self.user, name="Den", base_url="https://den.invalid",
            api_key="test-data", jellyfin_user_id="profile", server_id="server-two",
        )
        for account, external_id in ((self.account, "film room"), (another, "film-den")):
            scope = external_references.server_account_scope(account.jellyfin_user_id, account.server_id)
            external_references.save_observation(
                self.user, "jellyfin", scope, "item_id", external_id, "movie", matched_item=source,
            )
        with patch("requests.sessions.Session.request") as outbound:
            players = dict(server_link_groups(self.user, peer.source, "movie", peer.media_id, item=peer))["Players"]
        outbound.assert_not_called()
        self.assertEqual(
            {url for _, url, brand in players if brand == "jellyfin"},
            {
                "https://jellyfin.invalid/web/#/details?id=film+room&serverId=server-one",
                "https://den.invalid/web/#/details?id=film-den&serverId=server-two",
            },
        )
        SourcePage.objects.create(
            user=self.user, source="jellyfin", source_instance_id=self.account.pk,
            provider="tmdb", media_type="movie", media_id=source.media_id,
            path="web/#/details?id=saved-movie-page",
        )
        players = dict(server_link_groups(self.user, peer.source, "movie", peer.media_id, item=peer))["Players"]
        self.assertEqual(
            {url for _, url, brand in players if brand == "jellyfin"},
            {
                "https://jellyfin.invalid/web/#/details?id=saved-movie-page&serverId=server-one",
                "https://den.invalid/web/#/details?id=film-den&serverId=server-two",
            },
        )

    def test_jellyfin_adapter_uses_only_its_own_registered_item(self):
        scope = external_references.server_account_scope("profile", "server-one")
        external_references.save_observation(
            self.user, "jellyfin", scope, "item_id", "correct-copy", "movie",
            matched_item=self.movie.item,
        )
        wrong_scope = external_references.server_account_scope("another-profile", "server-one")
        external_references.save_observation(
            self.user, "jellyfin", wrong_scope, "item_id", "wrong-copy", "movie",
            matched_item=self.movie.item,
        )
        with patch("integrations.jellyfin_client.JellyfinClient.find_item_by_provider_id") as lookup:
            self.assertEqual(JellyfinStateAdapter(self.account).resolve_external_id(self.movie.item), "correct-copy")
        lookup.assert_not_called()

    def test_published_episode_mapping_completes_and_binds_an_open_checkin(self):
        show = Item.objects.create(source="tvdb", media_type="tv", media_id="7900")
        season = Item.objects.create(
            source=show.source, media_type="season", media_id=show.media_id, season_number=2,
        )
        item = Item.objects.create(
            source=show.source, media_type="episode", media_id=show.media_id,
            season_number=2, episode_number=3,
        )
        tv = TV.objects.create(user=self.user, item=show, status=Status.IN_PROGRESS)
        parent = Season.objects.create(user=self.user, item=season, related_tv=tv, status=Status.IN_PROGRESS)
        play = Episode.objects.create(item=item, related_season=parent, status=Status.IN_PROGRESS)
        scope = external_references.server_account_scope(
            self.account.jellyfin_user_id, self.account.server_id,
        )
        reference = external_references.save_observation(
            self.user, "jellyfin", scope, "item_id", "mapped-episode", "episode",
            matched_item=item,
        )
        payload = {
            "Event": "Stop", "ServerId": self.account.server_id, "UserId": self.account.jellyfin_user_id,
            "Item": {
                "Id": "mapped-episode", "Type": "Episode", "Name": "Episode",
                "ParentIndexNumber": 1, "IndexNumber": 1, "ProviderIds": {},
                "UserData": {"Played": True},
            },
        }

        def deliver(event_id):
            process_webhook(
                "jellyfin", payload, self.user.pk,
                received_at="2024-01-02T03:04:05+00:00", event_id=event_id,
            )

        with patch("requests.sessions.Session.request") as outbound:
            deliver("complete-checkin")
        outbound.assert_not_called()
        play.refresh_from_db()
        event = SourcePlaybackEvent.objects.get(delivery_id="complete-checkin")
        self.assertEqual((event.status, event.episode_play_id, event.source_item_id), ("played", play.pk, item.pk))
        self.assertEqual(play.status, Status.COMPLETED)
        self.assertEqual(Episode.objects.filter(item=item, related_season=parent).count(), 1)

        ExternalReference.objects.filter(pk=reference.pk).update(review_status="ignored")
        deliver("ignored-checkin")
        self.assertEqual(SourcePlaybackEvent.objects.get(delivery_id="ignored-checkin").status, "uncertain")
        self.assertEqual(Episode.objects.filter(item=item, related_season=parent).count(), 1)

    def test_mapped_movie_webhooks_need_no_provider_ids(self):
        EmbyAccount.objects.create(
            user=self.user, server_id="emby-a", emby_user_id="profile",
            base_url="https://emby.invalid", api_key="test-only",
        )
        PlexAccount.objects.create(
            user=self.user, machine_identifier="plex-a", plex_account_id="42",
            plex_username="viewer", plex_token="test-only",
        )
        key = "mapped-film"
        common = {"Id": key, "Type": "Movie", "Name": "Film", "ProviderIds": {}}
        self.enterContext(patch("integrations.webhooks.plex.plex_api.list_resources", return_value=[]))
        backdrop_key = "tmdb_backdrop_movie_508"
        cases = (
            (
                "jellyfin",
                external_references.server_account_scope("profile", "server-one"),
                "item_id",
                {"Event": "Play"},
                {"Event": "Stop", "ServerId": "server-one", "UserId": "profile",
                 "Item": {**common, "UserData": {"Played": True}}},
            ),
            (
                "emby",
                external_references.server_account_scope("profile", "emby-a"),
                "item_id",
                {"Event": "playback.start", "PlaybackInfo": {}},
                {"Event": "playback.stop", "Server": {"Id": "emby-a"}, "User": {"Id": "profile"},
                 "Item": common, "PlaybackInfo": {"PlayedToCompletion": True}},
            ),
            (
                "plex", "plex-a::42", "plex_rating_key",
                {"event": "media.play"},
                {"event": "media.scrobble", "Server": {"uuid": "plex-a"},
                 "Account": {"id": 42, "title": "viewer"},
                 "Metadata": {"type": "movie", "title": "Film", "ratingKey": key}},
            ),
        )
        for source, media_type, format_name in (
            ("tmdb", "movie", ""),
            ("tvdb", "movie", ""),
            ("mal", "anime", "Movie"),
        ):
            item = Item.objects.create(
                source=source, media_type=media_type, format=format_name,
                media_id="508", title="Film",
            )
            rating_key = f"{key}-{source}"
            for day, (integration, scope, namespace, start, payload) in enumerate(cases, 2):
                with self.subTest(integration=integration, source=source):
                    live_playback.clear_user_playback_state(self.user.pk)
                    cache.delete(backdrop_key)
                    if integration == "plex":
                        payload["Metadata"]["ratingKey"] = rating_key
                    else:
                        payload["Item"]["Id"] = rating_key
                    external_references.save_observation(
                        self.user, integration, scope, namespace, rating_key, "movie",
                        matched_item=item,
                    )
                    delivery_id = f"mapped-{integration}-{source}"
                    started_at = datetime(2024, 1, day, 3, 4, 4, tzinfo=UTC)
                    with patch("requests.sessions.Session.request") as outbound:
                        process_webhook(
                            integration, {**payload, **start}, self.user.pk,
                            received_at=started_at.isoformat(), event_id=f"{delivery_id}-start",
                        )
                        with patch("app.live_playback.timezone.now", return_value=started_at):
                            card = live_playback.build_home_playback_card(self.user)
                        process_webhook(
                            integration, payload, self.user.pk,
                            received_at=f"2024-01-{day:02}T03:04:05+00:00", event_id=delivery_id,
                        )
                    self.assertEqual(outbound.call_count, 0)
                    event = SourcePlaybackEvent.objects.get(provider=integration, delivery_id=delivery_id)
                    self.assertEqual((event.status, event.source_item_id), ("played", item.pk))
                    permanent_id = str(identity_for_item(item).pk)
                    self.assertEqual(card["floppy_reference"], {
                        "floppy_id": permanent_id, "floppy_kind": "movie",
                    })
                    self.assertEqual(card["details_url"], f"/floppy/movie/{permanent_id}/")
                    self.assertIsNone(cache.get(backdrop_key))

    def test_identified_servers_keep_the_concrete_watch_and_separate_delivery_id(self):
        self.enterContext(
            patch(
                "app.providers.tmdb.movie",
                return_value={"title": "Film", "image": "", "max_progress": 1},
            )
        )
        EmbyAccount.objects.create(
            user=self.user,
            server_id="emby-a",
            emby_user_id="profile",
            base_url="https://emby.invalid",
            api_key="test-only",
        )
        PlexAccount.objects.create(
            user=self.user,
            machine_identifier="plex-a",
            plex_account_id="42",
            plex_username="viewer",
            plex_token="test-only",
        )
        item = {
            "Id": "remote-film",
            "Type": "Movie",
            "Name": "Film",
            "UserData": {"Played": True},
        }
        deliveries = {
            "jellyfin": {
                "Event": "Stop",
                "ServerId": "server-one",
                "UserId": "profile",
                "Item": {**item, "ProviderIds": {"Tmdb": "301"}},
            },
            "emby": {
                "Event": "playback.stop",
                "Server": {"Id": "emby-a"},
                "User": {"Id": "profile"},
                "Item": {**item, "ProviderIds": {"Tmdb": "302"}},
                "PlaybackInfo": {"PlayedToCompletion": True},
            },
            "plex": {
                "event": "media.scrobble",
                "Server": {"uuid": "plex-a"},
                "Account": {"id": 42, "title": "viewer"},
                "Metadata": {
                    "type": "movie",
                    "title": "Film",
                    "ratingKey": "remote-film",
                    "Guid": [{"id": "tmdb://303"}],
                },
            },
        }
        for provider, payload in deliveries.items():
            with self.subTest(provider=provider):

                def send(delivery_id, provider=provider, payload=payload):
                    process_webhook(
                        provider,
                        payload,
                        self.user.pk,
                        received_at="2024-01-02T03:04:05+00:00",
                        event_id=delivery_id,
                    )

                send("delivery-one")
                event = SourcePlaybackEvent.objects.get(
                    provider=provider, delivery_id="delivery-one"
                )
                self.assertEqual(
                    (event.event_id, event.status, event.user_id),
                    ("", "played", self.user.pk),
                )
                self.assertEqual(event.reference.external_identity, "remote-film")
                self.assertEqual(event.movie_play.movie.item_id, event.source_item_id)
                event.movie_play.delete()
                send("delivery-one")
                send("delivery-two")
                self.assertEqual(
                    set(
                        SourcePlaybackEvent.objects.filter(
                            provider=provider
                        ).values_list("status", flat=True)
                    ),
                    {"uncertain", "deleted"},
                )

    def test_plex_episode_receipts_do_not_override_saved_parent_policy(self):
        PlexAccount.objects.create(
            user=self.user, machine_identifier="plex-a", plex_account_id="42",
            plex_username="viewer", plex_token="test-only",
        )
        parent = Item.objects.create(source="tmdb", media_type="tv", media_id="267")
        show_ref = external_references.save_observation(
            self.user, "plex", "plex-a::42", "plex_rating_key", "parent", "tv",
        )
        external_references.save_correction(
            [show_ref.pk], user=self.user, destination=parent,
            episode_mapping={"1:2": [4, 8]},
        )
        child_ref = external_references.save_observation(
            self.user, "plex", "plex-a::42", "plex_rating_key", "child", "episode",
        )
        payload = {
            "event": "media.scrobble", "Server": {"uuid": "plex-a"},
            "Account": {"id": 42, "title": "viewer"},
            "Metadata": {
                "type": "episode", "title": "Episode", "ratingKey": "child",
                "grandparentRatingKey": "parent", "parentIndex": 1, "index": 2,
            },
        }

        def send(delivery_id, override=None):
            process_webhook(
                "plex", {**payload, **(override or {})}, self.user.pk,
                received_at="2024-01-02T03:04:05+00:00", event_id=delivery_id,
            )

        with (
            patch("integrations.webhooks.plex.plex_api.list_resources", return_value=[]),
            patch("integrations.webhooks.plex.PlexWebhookProcessor.resolve_external_ids", return_value={}),
            patch("integrations.webhooks.plex.PlexWebhookProcessor._process_tv") as process,
        ):
            process.return_value = None
            send("show-mapped")
            self.assertEqual(process.call_args.args[2:], ({"tmdb_id": "267"}, 4, 8))
            self.assertEqual(
                SourcePlaybackEvent.objects.get(delivery_id="show-mapped").reference_id,
                child_ref.pk,
            )
            process.reset_mock()
            child = Item.objects.create(
                source="tmdb", media_type="episode", media_id="267", season_number=4, episode_number=8,
            )
            external_references.save_observation(
                self.user, "plex", "plex-a::42", "plex_rating_key", "child", "episode",
                matched_item=child,
            )
            external_references.set_reference_status(show_ref.pk, user=self.user, status="ignored")
            send("show-ignored")
            process.assert_not_called()
            self.assertFalse(SourcePlaybackEvent.objects.filter(delivery_id="show-ignored").exists())

            external_references.set_reference_status(child_ref.pk, user=self.user, status="needs_review")
            send("held-child-ignored-parent")
            process.assert_not_called()
            self.assertFalse(SourcePlaybackEvent.objects.filter(delivery_id="held-child-ignored-parent").exists())

            external_references.set_reference_status(show_ref.pk, user=self.user, status="resolved")
            send("exact-held")
            send("exact-held")
            send("exact-held-start", {"event": "media.play"})
            process.assert_not_called()
            hold = SourcePlaybackEvent.objects.get(delivery_id="exact-held")
            self.assertEqual((hold.reference_id, hold.status), (child_ref.pk, "uncertain"))
            self.assertFalse(SourcePlaybackEvent.objects.filter(delivery_id="exact-held-start").exists())

    def test_plex_corrected_show_records_and_rates_a_held_episode(self):
        PlexAccount.objects.create(
            user=self.user, machine_identifier="plex-a", plex_account_id="42",
            plex_username="viewer", plex_token="test-only",
        )
        show = Item.objects.create(source="tvdb", media_type="tv", media_id="267")
        tv = TV.objects.create(item=show, user=self.user, status=Status.IN_PROGRESS, score=3)
        season = Season.objects.create(
            item=Item.objects.create(source="tvdb", media_type="season", media_id="267", season_number=4),
            related_tv=tv, user=self.user, status=Status.IN_PROGRESS,
        )
        expected = Item.objects.create(
            source="tvdb", media_type="episode", media_id="267", season_number=4, episode_number=8,
        )
        show_ref = external_references.save_observation(
            self.user, "plex", "plex-a::42", "plex_rating_key", "parent", "tv", needs_review=True,
        )
        child_ref = external_references.save_observation(
            self.user, "plex", "plex-a::42", "plex_rating_key", "child", "episode", needs_review=True,
        )
        external_references.save_correction(
            [show_ref.pk], user=self.user, destination=show, episode_mapping={"1:2": [4, 8]},
        )
        payload = {
            "Server": {"uuid": "plex-a"}, "Account": {"id": 42, "title": "viewer"},
            "Metadata": {
                "type": "episode", "title": "Episode", "ratingKey": "child", "userRating": 8,
                "grandparentRatingKey": "parent", "parentIndex": 1, "index": 2,
                "Guid": [{"id": "tmdb://999"}],
            },
        }

        def send(event):
            process_webhook(
                "plex", dict(payload, event=event), self.user.pk,
                received_at="2024-01-02T03:04:05+00:00", event_id=event,
            )

        with (
            patch("integrations.webhooks.plex.plex_api.list_resources", return_value=[]),
            patch("integrations.webhooks.plex.PlexWebhookProcessor.resolve_external_ids") as resolve,
        ):
            send("media.scrobble")
            send("media.scrobble")
            child_ref.refresh_from_db()
            self.assertEqual((child_ref.review_status, child_ref.matched_item_id), ("resolved", expected.pk))
            external_references.set_reference_status(child_ref.pk, user=self.user, status="needs_review")
            send("media.rate")
            resolve.assert_not_called()
        receipt = SourcePlaybackEvent.objects.get(reference=child_ref)
        self.assertEqual((receipt.status, receipt.source_item_id), ("played", expected.pk))
        play = Episode.objects.get(related_season=season, item=expected)
        self.assertEqual((receipt.episode_play_id, play.score), (play.pk, 8))
        tv.refresh_from_db()
        self.assertEqual(tv.score, 3)
        self.assertFalse(Item.objects.filter(source="tmdb", media_id="999").exists())

    def test_plex_corrected_movie_rating_uses_exact_target_without_provider_lookup(self):
        PlexAccount.objects.create(
            user=self.user, machine_identifier="plex-a", plex_account_id="42",
            plex_username="viewer", plex_token="test-only",
        )
        for source in ("tvdb", "manual"):
            with self.subTest(source=source):
                item = Item.objects.create(source=source, media_type="movie", media_id="101")
                corrected = Movie.objects.create(item=item, user=self.user, status=Status.PAUSED)
                ref = external_references.save_observation(
                    self.user, "plex", "plex-a::42", "plex_rating_key", source, "movie",
                )
                external_references.save_correction([ref.pk], user=self.user, destination=item)
                payload = {
                    "event": "media.rate", "Server": {"uuid": "plex-a"},
                    "Account": {"id": 42, "title": "viewer"},
                    "Metadata": {
                        "type": "movie", "title": "Film", "ratingKey": source,
                        "Guid": [{"id": "tmdb://101"}],
                    },
                }
                with patch.object(PlexWebhookProcessor, "resolve_external_ids") as resolve:
                    for value, expected in ((8, 8), (-1, None)):
                        payload["Metadata"]["userRating"] = value
                        PlexWebhookProcessor().process_payload(payload, self.user)
                        corrected.refresh_from_db()
                        self.assertEqual(corrected.score, expected)
                        self.assertEqual(corrected.status, Status.PAUSED)
                    resolve.assert_not_called()
                self.movie.refresh_from_db()
                self.assertIsNone(self.movie.score)

    def test_plex_guid_holds_block_raw_playback_and_rating_ids(self):
        PlexAccount.objects.create(
            user=self.user, machine_identifier="plex-a", plex_account_id="42",
            plex_username="viewer", plex_token="test-only",
        )
        for media_type in ("movie", "episode"):
            guid = f"plex://{media_type}/held"
            external_references.save_observation(
                self.user, "plex", "plex-a::42", "plex_guid", guid, media_type, needs_review=True,
            )
            with (
                self.subTest(media_type=media_type),
                patch.object(PlexWebhookProcessor, "resolve_external_ids") as resolve,
            ):
                for event in ("media.rate", "media.scrobble"):
                    processor = PlexWebhookProcessor()
                    processor.process_payload({
                        "event": event, "Server": {"uuid": "plex-a"},
                        "Account": {"id": 42, "title": "viewer"},
                        "Metadata": {
                            "type": media_type, "title": "Held", "guid": guid, "userRating": 8,
                            "Guid": [{"id": guid}, {"id": "tmdb://101"}],
                        },
                    }, self.user)
                    self.assertEqual(processor.outcome, "unmatched")
                resolve.assert_not_called()
        self.assertFalse(SourcePlaybackEvent.objects.exists())

    def test_jellyfin_reporting_uses_exact_tvdb_movie_without_catalog_lookup(self):
        destination = Item.objects.create(
            source="tvdb", media_type="movie", media_id="9101", title="Stored TVDB movie",
        )
        reference = external_references.save_observation(
            self.user, "jellyfin",
            external_references.server_account_scope("profile", "server-one"),
            "item_id", self.row["item_id"], "movie", matched_item=destination,
        )
        self.library.return_value = [{**self.film, "ProviderIds": {}}]
        with patch("requests.sessions.Session.request") as outbound:
            importer = JellyfinPlaybackReportingImporter(self.user, self.account)
            importer.import_activity_rows([self.row, self.row])
            outbound.assert_not_called()
        event = SourcePlaybackEvent.objects.get(reference=reference)
        self.assertEqual((event.status, event.movie_play.movie.item_id), ("played", destination.pk))

    def test_jellyfin_reporting_honors_exact_ordered_grouped_episode(self):
        from app.models import EpisodeOrder

        show = Item.objects.create(source="tmdb", media_type="tv", library_media_type="anime", media_id="450")
        order = EpisodeOrder.objects.create(
            show=show, provider="tvdb", series_id="550", key="alt", revision="alt",
        )
        tv = TV.objects.create(
            item=show, user=self.user, status=Status.PAUSED, active_episode_order=order,
        )
        coords = {
            "source": "tvdb", "media_id": order.media_id, "library_media_type": "anime",
            "season_number": 1, "episode_order": order,
        }
        season = Season.objects.create(
            item=Item.objects.create(**coords, media_type="season"),
            user=self.user, related_tv=tv, status=Status.PAUSED,
        )
        target = Item.objects.create(**coords, media_type="episode", episode_number=4)
        reference = external_references.save_observation(
            self.user, "jellyfin",
            external_references.server_account_scope("profile", "server-one"),
            "item_id", "episode-server-key", "episode", matched_item=target,
        )
        self.library.return_value = [{
            "Id": "episode-server-key", "Type": "Episode", "RunTimeTicks": 1_200_000_000,
        }]
        row = dict(self.row, item_id="episode-server-key", item_type="Episode")
        with patch("requests.sessions.Session.request") as outbound:
            importer = JellyfinPlaybackReportingImporter(self.user, self.account)
            importer.import_activity_rows([row, row])
            outbound.assert_not_called()
        event = SourcePlaybackEvent.objects.get(reference=reference)
        self.assertEqual(
            (event.status, event.episode_play.item_id, event.episode_play.related_season_id),
            ("played", target.pk, season.pk),
        )

    def test_private_playback_correction_requires_independent_manual_item_ownership(self):
        from app.models import CollectionEntry
        from app.services.floppy_identity import can_view_identity
        from lists.models import CustomList

        destination = Item.objects.create(source="manual", media_type="movie", media_id="custom")
        other = get_user_model().objects.create_user(username="list-owner")
        shared = CustomList.objects.create(owner=other, name="Private library")
        shared.items.add(destination)
        shared.viewers.add(self.user)
        self.assertTrue(can_view_identity(identity_for_item(destination), self.user))
        self.library.return_value = [self.film]
        importer = JellyfinPlaybackReportingImporter(self.user, self.account)
        importer.import_activity_rows([self.row])
        event = SourcePlaybackEvent.objects.get()
        with self.assertRaises(ExternalReference.DoesNotExist):
            external_references.set_playback_source_target(self.user, event.reference_id, destination)
        owner_copy = CollectionEntry.objects.create(user=self.user, item=destination)
        self.assertTrue(external_references.set_playback_source_target(self.user, event.reference_id, destination))
        event.refresh_from_db()
        self.assertEqual(external_references.reference_target(event.reference), destination)
        self.assertIsNone(external_references.reference_target(event.reference, source="tmdb"))
        addressed = MoviePlay.objects.filter(pk=event.movie_play_id).annotate(
            catalog=external_references.source_playback_item_id(fallback="movie__item_id")
        )
        self.assertEqual(addressed.get().catalog, destination.pk)
        owner_copy.delete()
        self.assertIsNone(external_references.reference_target(event.reference))
        self.assertIsNone(addressed.get().catalog)

    def test_jellyfin_player_and_other_links_use_exact_or_linked_records(self):
        from app.models import CollectionEntry
        from integrations.arr_library import server_link_groups
        from integrations.models import SourcePage

        episode = Item.objects.create(
            source="tmdb", media_type="episode", media_id="501", season_number=1, episode_number=2,
        )
        other_episode = Item.objects.create(
            source="tvdb", media_type="episode", media_id="503", season_number=1, episode_number=3,
        )
        admin = get_user_model().objects.create_superuser("catalog-admin")
        set_relationship(admin, episode.floppy_identity, other_episode.floppy_identity, "link", shared=True)
        SourcePage.objects.create(
            user=self.user, source="jellyfin", source_instance_id=self.account.pk,
            provider="tvdb", media_type="tv", media_id="503", path="web/#/details?id=only-a-show",
        )
        ref_scope = external_references.server_account_scope("profile", "server-one")
        external_references.save_observation(
            self.user, "jellyfin", ref_scope, "item_id", "exact-episode", "episode", matched_item=episode,
        )
        PlexAccount.objects.create(user=self.user, machine_identifier="plex-a")
        CollectionEntry.objects.create(user=self.user, item=episode, plex_rating_key="plex-ep")
        self.user.seerr_url = "https://seerr.invalid"
        groups = dict(server_link_groups(self.user, "tvdb", "episode", "503", item=other_episode))
        self.assertEqual(
            {brand: url for _, url, brand in groups["Players"]},
            {
                "plex": "https://app.plex.tv/desktop/#!/server/plex-a/details?key=%2Flibrary%2Fmetadata%2Fplex-ep",
                "jellyfin": "https://jellyfin.invalid/web/#/details?id=exact-episode&serverId=server-one",
            },
        )
        self.assertEqual(groups["Requests"][0][1], "https://seerr.invalid/tv/501")

    def test_jellyfin_state_does_not_replace_ambiguous_copies_with_provider_guess(self):
        scope = external_references.server_account_scope("profile", "server-one")
        for key in ("cut-a", "cut-b"):
            external_references.save_observation(
                self.user, "jellyfin", scope, "item_id", key, "movie", matched_item=self.movie.item,
            )
        adapter = JellyfinStateAdapter(self.account)
        with patch("integrations.jellyfin_client.JellyfinClient.find_item_by_provider_id") as lookup:
            self.assertIsNone(adapter.resolve_external_id(self.movie.item))
            lookup.assert_not_called()

    def test_mapped_unplayed_anime_movie_does_not_create_empty_rewatch(self):
        from app.models import Anime
        from integrations.webhooks.emby import EmbyWebhookProcessor

        item = Item.objects.create(source="mal", media_type="anime", media_id="321", format="Movie")
        played = Anime.objects.create(user=self.user, item=item, progress=1, status=Status.COMPLETED)
        reference = external_references.save_observation(
            self.user, "emby", "test-scope", "item_id", "movie", "movie", matched_item=item,
        )
        processor = EmbyWebhookProcessor()
        self.assertEqual(
            processor._process_stored_playback(
                reference, item,
                {"Event": "playback.stop", "PlaybackInfo": {"PlayedToCompletion": False}}, self.user,
            ),
            item,
        )
        self.assertEqual(list(Anime.objects.filter(item=item, user=self.user)), [played])

    def test_webhook_mapped_movie_prefers_cached_backdrop_over_portrait(self):
        item = self.movie.item
        item.image = "https://art.invalid/portrait"
        item.save(update_fields=["image"])
        backdrop = "https://art.invalid/backdrop"
        cache.set("tmdb_backdrop_movie_101", backdrop)
        scope = external_references.server_account_scope("profile", "server-one")
        external_references.save_observation(
            self.user, "jellyfin", scope, "item_id", "landscape-movie", "movie", matched_item=item,
        )
        payload = {
            "Event": "Play", "ServerId": "server-one", "UserId": "profile",
            "Item": {"Id": "landscape-movie", "Type": "Movie", "Name": "Film"},
        }
        with patch("requests.sessions.Session.request") as outbound:
            process_webhook("jellyfin", payload, self.user.pk)
            self.assertEqual(live_playback.peek_user_playback_state(self.user.pk)["image"], backdrop)
            outbound.assert_not_called()

    def test_exact_episode_reuses_the_tracked_season(self):
        from integrations.imports.trakt import _retained_season

        show = Item.objects.create(source="tmdb", media_type="tv", media_id="771")
        tv = TV.objects.create(item=show, user=self.user, status=Status.PAUSED)
        season_item = Item.objects.create(
            source="tmdb", media_type="season", library_media_type="tv", media_id="771", season_number=1,
        )
        season = Season.objects.create(item=season_item, user=self.user, related_tv=tv, status=Status.PAUSED)
        episode = Item.objects.create(
            source="tmdb", media_type="episode", media_id="771", season_number=1, episode_number=5,
        )
        self.assertEqual(_retained_season(self.user.pk, episode), season)
        self.assertEqual(Item.objects.filter(media_type="season", media_id="771").count(), 1)
