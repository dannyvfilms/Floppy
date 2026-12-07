from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from app import history_cache
from app.models import TV, Anime, Episode, EpisodeOrder, Item, Movie, MoviePlay, Season
from app.services.floppy_identity import identity_for_item
from integrations import exports, playback_portable
from integrations.imports import yamtrack
from integrations.models import RestoredPlaybackObservation, SourcePlaybackEvent


class PortableManualPlayTests(TestCase):
    def setUp(self):
        self.user, self.viewer = [
            get_user_model().objects.create_user(username=name)
            for name in ("original", "restored")
        ]
        self.item = Item.objects.create(
            source="tmdb",
            media_type="movie",
            media_id="28",
            title="A",
            image="https://example.org/a.jpg",
        )
        self.edition = Item.objects.create(
            source="tmdb",
            media_type="movie",
            media_id="32",
            title="B",
            image="https://example.org/b.jpg",
        )
        self.tracker = Movie.objects.create(
            user=self.user, item=self.item, notes="first tracker"
        )
        self.at = datetime(2024, 1, 2, 3, 4, tzinfo=UTC)
        self.play = MoviePlay.objects.create(
            movie=self.tracker,
            end_date=self.at,
            addressed_identity=identity_for_item(self.item),
            selected_edition=identity_for_item(self.edition),
        )
        MoviePlay.objects.create(
            movie=self.tracker,
            end_date=self.at,
            external_id="issuer-private-id",
            entry_source="Jellyfin",
        )
        other = Movie.objects.create(
            user=self.user, item=self.item, notes="second tracker"
        )
        MoviePlay.objects.create(movie=other, end_date=None)

    def archive(self, user):
        return "".join(
            exports.generate_rows(
                user,
                media_types=["movie"],
                include_collection=False,
                include_lists=False,
            )
        ).encode()

    def test_export_restore_preserves_trackers_and_same_time_events_across_retries(
        self,
    ):
        archive = self.archive(self.user)
        self.assertNotIn(b"issuer-private-id", archive)
        for user in (self.user, self.viewer, self.viewer):
            _, warnings = yamtrack.importer(BytesIO(archive), user, "new")
            self.assertEqual(warnings, "")
            self.assertEqual(Movie.objects.filter(user=user).count(), 2)
            self.assertEqual(MoviePlay.objects.filter(movie__user=user).count(), 3)
        plays = MoviePlay.objects.filter(
            movie__user=self.viewer, movie__notes="first tracker"
        )
        anchored = plays.get(addressed_identity__isnull=False)
        self.assertEqual(anchored.selected_edition_id, self.edition.floppy_identity.pk)
        self.assertEqual(anchored.end_date, self.at)
        self.assertEqual(plays.count(), 2)
        self.assertTrue(
            plays.get(addressed_identity=None).external_id.startswith("floppy:archive:")
        )
        self.assertFalse(SourcePlaybackEvent.objects.filter(user=self.viewer).exists())
        self.assertFalse(
            RestoredPlaybackObservation.objects.filter(user=self.viewer).exists()
        )
        rebuilt = self.archive(self.viewer)
        _, warnings = yamtrack.importer(BytesIO(rebuilt), self.viewer, "overwrite")
        self.assertEqual(warnings, "")
        self.assertEqual(MoviePlay.objects.filter(movie__user=self.viewer).count(), 3)
        self.assertEqual(MoviePlay.objects.filter(movie__user=self.user).count(), 3)

    def test_missing_artwork_on_known_physical_item_never_blocks_offline_import(self):
        Item.objects.filter(pk=self.item.pk).update(image="")
        archive = self.archive(self.user)
        with patch("app.providers.services.get_media_metadata") as lookup:
            for _ in range(2):
                _, warnings = yamtrack.importer(BytesIO(archive), self.viewer, "new")
                self.assertEqual(warnings, "")
            lookup.assert_not_called()
        self.assertEqual(MoviePlay.objects.filter(movie__user=self.viewer).count(), 3)

    def test_restored_address_rebuilds_only_its_cached_day_once_after_commit(self):
        when = self.at + timedelta(days=1)
        original = MoviePlay.objects.create(movie=self.tracker, end_date=when)
        _, warnings = yamtrack.importer(
            BytesIO(self.archive(self.user)), self.viewer, "new"
        )
        self.assertFalse(warnings)
        restored = MoviePlay.objects.get(movie__user=self.viewer, end_date=when)
        day = history_cache.history_day_key(when)
        key = history_cache._day_cache_key(self.viewer.pk, "repeats", day)
        other_day = history_cache._day_cache_key(
            self.viewer.pk, "repeats", history_cache.history_day_key(self.at)
        )
        other_owner = history_cache._day_cache_key(self.user.pk, "repeats", day)
        self.addCleanup(cache.delete_many, [key, other_day, other_owner])
        cache.set_many({other_day: "unchanged", other_owner: "unchanged"})
        before = history_cache._build_and_cache_history_day(self.viewer, day, "repeats")
        self.assertEqual([entry["title"] for entry in before["entries"]], ["A"])

        original.addressed_identity = self.edition.floppy_identity
        original.selected_edition = self.item.floppy_identity
        original.save(update_fields=["addressed_identity", "selected_edition"])
        archive = self.archive(self.user)
        with self.captureOnCommitCallbacks(execute=True):
            _, warnings = yamtrack.importer(BytesIO(archive), self.viewer, "new")
            self.assertFalse(warnings)
            self.assertEqual(
                [entry["title"] for entry in cache.get(key)["entries"]], ["A"]
            )
        self.assertEqual(
            cache.get_many([other_day, other_owner]),
            {other_day: "unchanged", other_owner: "unchanged"},
        )
        after = cache.get(key) or history_cache._build_and_cache_history_day(
            self.viewer, day, "repeats"
        )
        self.assertEqual([entry["title"] for entry in after["entries"]], ["B"])
        self.assertEqual(after["entries"][0]["instance_id"], restored.pk)
        restored.refresh_from_db()
        self.assertEqual(restored.selected_edition_id, self.item.floppy_identity.pk)

        with (
            patch.object(
                history_cache,
                "invalidate_history_days",
                wraps=history_cache.invalidate_history_days,
            ) as invalidate,
            self.captureOnCommitCallbacks(execute=True),
            CaptureQueriesContext(connection) as queries,
        ):
            _, warnings = yamtrack.importer(BytesIO(archive), self.viewer, "new")
            self.assertFalse(warnings)
        self.assertIsNotNone(cache.get(key))
        invalidate.assert_not_called()
        self.assertFalse(
            any(
                query["sql"].startswith(
                    (
                        'UPDATE "app_movieplay"',
                        'DELETE FROM "integrations_restoredplaybackobservation"',
                    )
                )
                for query in queries
            )
        )
        self.assertEqual(MoviePlay.objects.filter(movie__user=self.viewer).count(), 4)

    def test_addressing_archived_anime_film_removes_old_dated_flat_episode_cards(self):
        item = Item.objects.create(
            source="mal",
            media_type="anime",
            media_id="35",
            title="Film",
            format="Movie",
        )
        end = self.at + timedelta(days=2)
        record = Anime(
            user=self.viewer,
            item=item,
            status="In progress",
            progress=1,
            start_date=self.at,
            portable_play_id=uuid4(),
        )
        with (
            patch(
                "app.providers.services.get_media_metadata",
                return_value={"max_progress": 3},
            ),
            patch("app.models.Item.fetch_releases"),
        ):
            record._history_date = self.at
            record.save()
            record.progress = 2
            record.end_date = end
            record._history_date = end
            record.save()
        day_keys = [history_cache.history_day_key(when) for when in (self.at, end)]
        keys = [
            history_cache._day_cache_key(self.viewer.pk, "repeats", day)
            for day in day_keys
        ]
        self.addCleanup(cache.delete_many, keys)
        for day, label in zip(day_keys, ["E01", "E02"], strict=True):
            before = history_cache._build_and_cache_history_day(
                self.viewer, day, "repeats"
            )
            self.assertEqual(
                [entry["episode_label"] for entry in before["entries"]], [label]
            )
        payload = playback_portable.payload_for(record)
        payload["addressed"] = payload["edition"] = payload["physical"]
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(
                playback_portable.restore_manual(self.viewer, None, payload)
            )
            self.assertEqual(set(cache.get_many(keys)), set(keys))
        before_day = cache.get(keys[0]) or history_cache.build_history_day(
            self.viewer, day_keys[0]
        )
        self.assertFalse((before_day or {}).get("entries"))
        final_day = cache.get(keys[1]) or history_cache.build_history_day(
            self.viewer, day_keys[1]
        )
        self.assertEqual(
            [entry["record_type"] for entry in final_day["entries"]],
            ["anime_movie_play"],
        )

    def test_unresolved_or_conflicting_address_remains_private_without_claiming_history(
        self,
    ):
        yamtrack.importer(BytesIO(self.archive(self.user)), self.viewer, "new")
        data = playback_portable.payload_for(self.play)
        data["edition"] = {**data["edition"], "id": str(uuid4()), "media_id": "foreign"}
        key = playback_portable.tracker_key(self.tracker)
        for _ in range(2):
            self.assertTrue(playback_portable.restore_manual(self.viewer, key, data))
        self.assertEqual(MoviePlay.objects.filter(movie__user=self.viewer).count(), 3)
        self.assertEqual(
            list(
                playback_portable.archived_manual_rows(
                    self.viewer, media_types=["movie"]
                )
            ),
            [(key, data)],
        )
        self.assertFalse(
            list(
                playback_portable.archived_manual_rows(self.user, media_types=["movie"])
            )
        )
        self.assertFalse(SourcePlaybackEvent.objects.exists())

    def test_inline_episode_and_anime_watches_with_the_same_date_remain_distinct(self):
        anime = Item.objects.create(
            source="mal",
            media_type="anime",
            media_id="91",
            title="Film",
            format="Movie",
            image="https://example.org/f.jpg",
        )
        show, season, episode = [
            Item.objects.create(
                source="tmdb",
                media_type=kind,
                media_id="92",
                title="Series",
                image="https://example.org/s.jpg",
                season_number=number,
                episode_number=eno,
                provider_episode_id="927" if eno else "",
            )
            for kind, number, eno in (
                ("tv", None, None),
                ("season", 1, None),
                ("episode", 1, 2),
            )
        ]
        series = TV.objects.create(item=show, user=self.user, status="In progress")
        parent = Season.objects.create(
            item=season, related_tv=series, user=self.user, status="In progress"
        )
        for model, item, owner in (
            (Anime, anime, {"user": self.user}),
            (Episode, episode, {"related_season": parent}),
        ):
            identity = item.floppy_identity
            model.objects.bulk_create(
                [
                    model(
                        item=item,
                        end_date=self.at,
                        status="Completed",
                        addressed_identity=identity,
                        selected_edition=identity,
                        watch_operation_id=uuid4(),
                        **owner,
                    )
                    for _ in range(2)
                ]
            )
        archive = "".join(
            exports.generate_rows(
                self.user,
                media_types=["anime", "tv", "season", "episode"],
                include_lists=False,
                include_collection=False,
            )
        ).encode()
        for owner in (self.user, self.viewer, self.viewer):
            _, warnings = yamtrack.importer(BytesIO(archive), owner, "new")
            self.assertEqual(warnings, "")
            self.assertEqual(
                Anime.objects.filter(
                    user=owner, addressed_identity=anime.floppy_identity
                ).count(),
                2,
            )
            self.assertEqual(
                Episode.objects.filter(
                    related_season__user=owner,
                    addressed_identity=episode.floppy_identity,
                ).count(),
                2,
            )
        self.assertFalse(
            Anime.objects.filter(
                user=self.viewer, watch_operation_id__isnull=False
            ).exists()
        )
        self.assertFalse(
            Episode.objects.filter(
                related_season__user=self.viewer, watch_operation_id__isnull=False
            ).exists()
        )

    def test_private_source_without_artwork_requires_existing_owner_access(self):
        item = Item.objects.create(
            source="manual",
            media_type="movie",
            media_id="local-secret",
            title="Private title",
            image="",
        )
        tracker = Movie.objects.create(user=self.user, item=item)
        MoviePlay.objects.create(
            movie=tracker,
            end_date=self.at,
            addressed_identity=item.floppy_identity,
            selected_edition=item.floppy_identity,
        )
        archive = self.archive(self.user)
        _, warnings = yamtrack.importer(BytesIO(archive), self.viewer, "new")
        self.assertIn("Skipped a private source", warnings)
        self.assertFalse(Movie.objects.filter(user=self.viewer, item=item).exists())
        self.assertEqual(MoviePlay.objects.filter(movie=tracker).count(), 1)
        _, warnings = yamtrack.importer(BytesIO(archive), self.user, "new")
        self.assertFalse(warnings)
        self.assertEqual(Movie.objects.filter(user=self.user, item=item).count(), 1)

    def test_season_zero_ordered_play_cannot_fall_through_to_default_coordinates(self):
        show = Item.objects.create(
            source="tmdb",
            media_type="tv",
            media_id="229",
            title="Specials",
            image="https://example.org/s.jpg",
        )
        order = EpisodeOrder.objects.create(
            show=show,
            provider="tmdb",
            series_id="229",
            key="edit",
            label="Broadcast edit",
            revision="v1",
            catalogue={},
        )
        for selected in (None, order):
            ident = selected.media_id if selected else show.media_id
            season = Item.objects.create(
                source="tmdb",
                media_type="season",
                media_id=ident,
                episode_order=selected,
                season_number=0,
                title="Specials",
                image=show.image,
            )
            ep = Item.objects.create(
                source="tmdb",
                media_type="episode",
                media_id=ident,
                episode_order=selected,
                season_number=0,
                episode_number=1,
                title="Ordered" if selected else "Default",
                provider_episode_id="298" if selected else "299",
                image=show.image,
            )
            if selected:
                ordered_season, ordered_episode = season, ep
            else:
                default_season, default_episode = season, ep
        for owner, selection, season_item in (
            (self.user, order, ordered_season),
            (self.viewer, None, default_season),
        ):
            tv = TV.objects.create(
                user=owner,
                item=show,
                active_episode_order=selection,
                status="In progress",
            )
            parent = Season.objects.create(
                user=owner, related_tv=tv, item=season_item, status="In progress"
            )
            if owner == self.user:
                Episode.objects.bulk_create(
                    [
                        Episode(
                            related_season=parent,
                            item=ordered_episode,
                            end_date=self.at,
                            addressed_identity=ordered_episode.floppy_identity,
                            selected_edition=ordered_episode.floppy_identity,
                        )
                    ]
                )
        archive = "".join(
            exports.generate_rows(
                self.user,
                media_types=["episode"],
                include_lists=False,
                include_collection=False,
            )
        ).encode()
        yamtrack.importer(BytesIO(archive), self.viewer, "new")
        self.assertFalse(
            Episode.objects.filter(related_season__user=self.viewer).exists()
        )
        self.assertTrue(
            RestoredPlaybackObservation.objects.filter(
                user=self.viewer, data__kind="manual_play"
            ).exists()
        )
        tv = TV.objects.get(user=self.viewer, item=show)
        TV.objects.filter(pk=tv.pk).update(active_episode_order=order)
        Season.objects.create(
            user=self.viewer, related_tv=tv, item=ordered_season, status="In progress"
        )
        for _ in range(2):
            yamtrack.importer(BytesIO(archive), self.viewer, "new")
        self.assertEqual(
            Episode.objects.filter(
                related_season__user=self.viewer,
                item=ordered_episode,
                related_season__item=ordered_season,
            ).count(),
            1,
        )
        self.assertFalse(
            Episode.objects.filter(
                related_season__user=self.viewer, item=default_episode
            ).exists()
        )
        self.assertFalse(
            RestoredPlaybackObservation.objects.filter(user=self.viewer).exists()
        )
