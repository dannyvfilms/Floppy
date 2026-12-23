from datetime import UTC, datetime
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import (
    TV,
    Anime,
    Episode,
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    Season,
    Sources,
    Status,
)
from integrations import external_references
from integrations.imports.jellyfin_playback_reporting import (
    JellyfinPlaybackReportingImporter,
    parse_tsv,
)
from integrations.models import JellyfinAccount, SourcePlaybackEvent


def publish_episode(season, number):
    from app.services.episode_evidence import replace_provider_observations

    replace_provider_observations(
        "tvdb",
        "42",
        season,
        issuer="tvdb_season_listing",
        subject=f"season:{season}",
        observations=[
            {"entity_type": "episode", "native_id": "701", "episode_number": number}
        ],
        order_key="default",
        edition="default",
    )


def playback_row(
    *,
    timestamp="2024-01-02 03:04:05.1234567",
    user_id="jf-user",
    item_id="jf-item",
    item_type="Movie",
    item_name="Example",
    duration="120",
):
    """Build one Playback Reporting export row."""
    return "\t".join(
        [
            timestamp,
            user_id,
            item_id,
            item_type,
            item_name,
            "DirectPlay",
            "Web",
            "Laptop",
            duration,
        ],
    )


def jellyfin_server(items, requests):
    """Answer item listings like a server, recording what was asked for."""

    def request(_client, _method, path, **kwargs):
        params = kwargs["params"]
        requests.append(params)
        if "Ids" in params:
            wanted = set(params["Ids"].split(","))
            found = [item for item in items if item["Id"] in wanted]
        else:
            found = [item for item in items if item["UserData"]["Played"]]
        response = Mock()
        response.json.return_value = {"Items": found, "TotalRecordCount": len(found)}
        return response

    return patch(
        "integrations.jellyfin_client.JellyfinClient._request",
        autospec=True,
        side_effect=request,
    )


class NarrowLibraryReadTests(TestCase):
    """Imports read the items they need, never the whole library (#2512)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="narrow")
        self.account = JellyfinAccount.objects.create(
            user=self.user,
            base_url="https://jellyfin.example",
            api_key="encrypted",
            jellyfin_user_id="jf-user",
        )
        self.requests = []
        self.episode = {
            "Id": "episode", "Type": "Episode", "SeriesId": "series",
            "UserData": {"Played": True},
        }
        series = {"Id": "series", "Type": "Series", "UserData": {"Played": False}}
        unrelated = {"Id": "unrelated", "Type": "Movie", "UserData": {"Played": False}}
        self.enterContext(
            jellyfin_server([self.episode, series, unrelated], self.requests)
        )
        self.enterContext(
            patch(
                "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
                return_value="api-key",
            )
        )
        self.importer = JellyfinPlaybackReportingImporter(self.user, self.account)

    def assert_only_episode_and_series_read(self):
        self.assertEqual(
            [params["Ids"] for params in self.requests], ["episode", "series"]
        )

    def test_pending_events_read_their_items_and_series(self):
        self.importer.import_activity_rows([{
            "rowid": 1, "date_created": "2024-01-02 03:04:05", "user_id": "jf-user",
            "item_id": "episode", "item_type": "Episode", "play_duration": 120,
        }])

        self.assert_only_episode_and_series_read()

    def test_export_upload_reads_its_items_and_series(self):
        self.importer.import_data(
            playback_row(item_id="episode", item_type="Episode")
        )

        self.assert_only_episode_and_series_read()

    def test_backfill_asks_for_played_items_and_their_series(self):
        self.importer.import_library_backfill()

        self.assertEqual(self.requests[0]["Filters"], "IsPlayed")
        self.assertEqual(self.requests[0]["IncludeItemTypes"], "Movie,Episode")
        self.assertEqual([p["Ids"] for p in self.requests[1:]], ["series"])


class PlaybackReportingParserTests(TestCase):
    """Cover the unescaped nine-column Playback Reporting format."""

    def test_parser_handles_dotnet_fraction_and_tabs_in_title(self):
        result = parse_tsv(playback_row(item_name="A\tTabbed Title").encode())

        self.assertEqual(len(result.rows), 1)
        row = result.rows[0]
        self.assertEqual(row.item_name, "A\tTabbed Title")
        self.assertEqual(row.date_created.microsecond, 123456)
        self.assertEqual(row.play_duration, 120)

    def test_parser_rejects_invalid_durations_and_malformed_rows(self):
        result = parse_tsv(
            "\n".join(
                [
                    playback_row(duration="0"),
                    playback_row(duration="-10"),
                    "not\ta\tcomplete\trow",
                ],
            ),
        )

        self.assertEqual(result.rows, [])
        self.assertEqual(result.rejected_count, 3)
        self.assertTrue(any("PlayDuration" in warning for warning in result.warnings))
        self.assertTrue(any("9 tab-separated" in warning for warning in result.warnings))


class PlaybackReportingImporterTests(TestCase):
    """Cover Jellyfin hydration, user scoping, provider resolution, and dedupe."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="playback-user")
        self.account = JellyfinAccount.objects.create(
            user=self.user,
            base_url="https://jellyfin.example",
            api_key="encrypted",
            jellyfin_user_id="jf-user",
        )

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_filters_other_users_and_reports_missing_items(
        self,
        mock_library,
        mock_decrypt,
    ):
        mock_library.return_value = []
        payload = "\n".join(
            [
                playback_row(user_id="other-user"),
                playback_row(item_id="missing-item"),
            ],
        )

        counts, warnings = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_data(payload)

        self.assertEqual(counts[MediaTypes.MOVIE.value], 0)
        self.assertIn("another Jellyfin user", warnings)
        self.assertIn("was not found", warnings)
        mock_decrypt.assert_called_once_with("encrypted")

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_resolves_movie_by_provider_id_and_preserves_timestamp(
        self,
        mock_library,
        mock_decrypt,
    ):
        item = Item.objects.create(
            media_id="123",
            source="tmdb",
            media_type=MediaTypes.MOVIE.value,
            title="Movie",
            image="",
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=None,
            notes="",
        )
        mock_library.return_value = [
            {
                "Id": "jf-item",
                "Type": "Movie",
                "RunTimeTicks": 1_200_000_000,
                "ProviderIds": {"Tmdb": "123"},
            },
        ]
        payload = playback_row(timestamp="2024-01-02 03:04:05.1234567")

        counts, warnings = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_data(payload)

        self.assertEqual(counts[MediaTypes.MOVIE.value], 1)
        self.assertEqual(warnings, "")
        movie = Movie.objects.get(pk=item.movie_set.get(user=self.user).pk)
        play = movie.plays.get()
        self.assertEqual(play.end_date.microsecond, 123456)
        self.assertEqual(play.external_id.count("hash:"), 1)

        # Re-uploading the same export does not create a second play.
        counts, warnings = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_data(payload)
        self.assertEqual(counts[MediaTypes.MOVIE.value], 0)
        self.assertIn("already imported", warnings)
        self.assertEqual(movie.plays.count(), 1)
        mock_decrypt.assert_called()

    @patch("integrations.imports.jellyfin_playback_reporting.decrypt_or_raise", return_value="api-key")
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    @patch("app.providers.tvdb._request")
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.movie", return_value={"title": "Resolved film", "max_progress": 1})
    def test_unmapped_movies_use_typed_provider_ids(
        self, movie, find, tvdb_request, library, _decrypt,
    ):
        library.return_value = [
            {
                "Id": f"jf-{provider}", "Type": "Movie", "RunTimeTicks": 1_200_000_000,
                "ProviderIds": {provider: media_id},
            }
            for provider, media_id in (("Imdb", "tt0000111"), ("Tvdb", "222"))
        ]
        find.return_value = {"movie_results": [{"id": 333}], "tv_results": [{"id": 111}]}
        tvdb_request.return_value = {"data": {
            "id": 222,
            "remoteIds": [{"sourceName": "TheMovieDB.com", "id": "444-film"}],
        }}
        report = "\n".join(playback_row(item_id=f"jf-{provider}") for provider in ("Imdb", "Tvdb"))

        counts, warnings = JellyfinPlaybackReportingImporter(self.user, self.account).import_data(report)

        self.assertEqual(counts["movie"], 2, warnings)
        self.assertEqual({call.args[0] for call in movie.call_args_list}, {"333", "444"})
        find.assert_called_once_with("tt0000111", "imdb_id")
        self.assertIn("movies/222/extended", tvdb_request.call_args.args)
        self.assertCountEqual(
            MoviePlay.objects.filter(movie__user=self.user).values_list(
                "movie__item__source", "movie__item__media_id",
            ),
            [("tmdb", "333"), ("tmdb", "444")],
        )

    @patch("integrations.imports.jellyfin_playback_reporting.decrypt_or_raise", return_value="api-key")
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    @patch("app.providers.tvdb._request", return_value={"data": {
        "id": 222,
        "remoteIds": [{"sourceName": "TheMovieDB.com - TV", "id": "333"}],
    }})
    @patch("app.providers.tmdb.movie", return_value={"title": "Unrelated film", "max_progress": 1})
    def test_tvdb_movie_without_cross_reference_retains_the_unmatched_play(
        self, movie, _tvdb_request, library, _decrypt,
    ):
        library.return_value = [{
            "Id": "jf-item", "Type": "Movie", "RunTimeTicks": 1_200_000_000,
            "ProviderIds": {"Tvdb": "222"},
        }]

        counts, warnings = JellyfinPlaybackReportingImporter(self.user, self.account).import_data(playback_row())

        self.assertEqual(counts["movie"], 0)
        self.assertIn("no matching TMDB movie", warnings)
        movie.assert_not_called()
        self.assertEqual(SourcePlaybackEvent.objects.get(user=self.user).status, "uncertain")
        self.assertFalse(MoviePlay.objects.filter(movie__user=self.user).exists())

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_imports_a_mapped_mal_movie_without_catalog_ids(self, mock_library, _decrypt):
        self.account.server_id = "server-one"
        self.account.save(update_fields=["server_id"])
        self.user.group_scrobbled_anime = True
        self.user.save(update_fields=["group_scrobbled_anime"])
        item = Item.objects.create(
            source="mal", media_type="anime", format="Movie", media_id="1889", title="Film",
        )
        scope = external_references.server_account_scope("jf-user", "server-one")
        reference = external_references.save_observation(
            self.user, "jellyfin", scope, "item_id", "jf-item", "movie", matched_item=item,
        )
        mock_library.return_value = [{
            "Id": "jf-item", "Type": "Movie", "RunTimeTicks": 1_200_000_000, "ProviderIds": {},
        }]
        with (
            patch("requests.sessions.Session.request") as outbound,
            patch.object(Anime, "_auto_migrate_completed_flat_anime") as group_anime,
        ):
            counts, warnings = JellyfinPlaybackReportingImporter(
                self.user, self.account,
            ).import_data(playback_row())
            self.assertEqual((counts["movie"], warnings), (1, ""))
            self.assertEqual(outbound.call_count, 0)
            group_anime.assert_not_called()
        event = SourcePlaybackEvent.objects.get(reference=reference)
        self.assertEqual((event.status, event.source_item_id), ("played", item.pk))
        self.assertEqual(event.anime_play.item_id, item.pk)

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch(
        "integrations.imports.jellyfin_playback_reporting.fork_services_episode.resolve_or_create_season"
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_resolves_tvdb_only_episode_on_a_dual_provider_series(
        self,
        mock_library,
        mock_resolve_season,
        mock_decrypt,
    ):
        publish_episode(2, 7)
        tv = TV.objects.create(
            user=self.user,
            status=Status.IN_PROGRESS.value,
            item=Item.objects.create(
                media_id="42",
                source="tvdb",
                media_type="tv",
                title="Show",
            ),
        )
        season = Season.objects.create(
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
            item=Item.objects.create(
                media_id="42",
                source="tvdb",
                media_type="season",
                season_number=2,
                title="Show",
            ),
        )
        episode_item = Item.objects.create(
            media_id="42",
            source="tvdb",
            media_type="episode",
            season_number=2,
            episode_number=7,
            provider_episode_id="701",
            title="A",
        )
        self.enterContext(
            patch.object(Season, "get_episode_item", return_value=episode_item)
        )
        mock_resolve_season.return_value = season
        mock_library.return_value = [
            {
                "Id": "jf-series",
                "Type": "Series",
                "ProviderIds": {"Tmdb": "240", "Tvdb": "42"},
            },
            {
                "Id": "jf-episode",
                "Type": "Episode",
                "RunTimeTicks": 1_200_000_000,
                "SeriesId": "jf-series",
                "ProviderIds": {"Tvdb": "701"},
                "ParentIndexNumber": 2,
                "IndexNumber": 7,
            },
        ]

        counts, warnings = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_data(
            playback_row(
                item_id="jf-episode",
                item_type="Episode",
            ),
        )

        self.assertEqual(counts[MediaTypes.EPISODE.value], 1)
        self.assertEqual(warnings, "")
        mock_resolve_season.assert_called_once_with(
            self.user,
            "42",
            "tvdb",
            2,
        )

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch(
        "integrations.imports.jellyfin_playback_reporting.fork_services_episode.resolve_or_create_season"
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_skips_episode_already_recorded_by_webhook(
        self,
        mock_library,
        mock_resolve_season,
        mock_decrypt,
    ):
        """Issue #1162: the webhook logs stop time, the import logs start
        time, so a play recorded by one must still be recognized by the
        other even though their timestamps differ.
        """
        publish_episode(2, 7)
        tv_item = Item.objects.create(
            media_id="42",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Show",
        )
        tv = TV.objects.create(
            user=self.user,
            item=tv_item,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="42",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Season 2",
            season_number=2,
        )
        season = Season.objects.create(
            user=self.user,
            item=season_item,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id="42",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Episode",
            season_number=2,
            episode_number=7,
            provider_episode_id="701",
        )
        # The webhook already recorded this play at playback-stop time.
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=datetime(2024, 1, 2, 3, 34, 5, tzinfo=UTC),
        )

        mock_library.return_value = [
            {
                "Id": "jf-series",
                "Type": "Series",
                "ProviderIds": {"Tvdb": "42"},
            },
            {
                "Id": "jf-episode",
                "Type": "Episode",
                "RunTimeTicks": 1_200_000_000,
                "SeriesId": "jf-series",
                "ProviderIds": {"Tvdb": "701"},
                "ParentIndexNumber": 2,
                "IndexNumber": 7,
            },
        ]

        # The import runs later and describes the same play at
        # playback-start time, half an hour earlier.
        counts, warnings = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_data(
            playback_row(
                timestamp="2024-01-02 03:04:05.1234567",
                item_id="jf-episode",
                item_type="Episode",
            ),
        )

        self.assertEqual(counts[MediaTypes.EPISODE.value], 0)
        self.assertIn("possible overlap", warnings)
        self.assertEqual(Episode.objects.count(), 1)
        mock_resolve_season.assert_not_called()

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_skips_movie_already_recorded_by_webhook(
        self,
        mock_library,
        mock_decrypt,
    ):
        item = Item.objects.create(
            media_id="123",
            source="tmdb",
            media_type=MediaTypes.MOVIE.value,
            title="Movie",
            image="",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            score=None,
            notes="",
            end_date=datetime(2024, 1, 2, 3, 34, 5, tzinfo=UTC),
        )
        mock_library.return_value = [
            {
                "Id": "jf-item",
                "Type": "Movie",
                "RunTimeTicks": 1_200_000_000,
                "ProviderIds": {"Tmdb": "123"},
            },
        ]

        counts, warnings = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_data(playback_row(timestamp="2024-01-02 03:04:05.1234567"))

        self.assertEqual(counts[MediaTypes.MOVIE.value], 0)
        self.assertIn("possible overlap", warnings)
        self.assertEqual(MoviePlay.objects.filter(movie=movie).count(), 0)

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_completion_threshold_for_api_and_tsv(self, mock_library, mock_decrypt):
        for path in ("api", "tsv"):
            for item_type in ("Movie", "Episode"):
                for runtime, duration, accepted in (
                    (14_400_000_000, 540, False),  # 9 of 24 minutes
                    (14_400_000_000, 1151, False),
                    (14_400_000_000, 1152, True),  # exactly 80%
                    (14_400_000_000, 1440, True),
                    (14_400_000_000, 1600, True),
                    (None, 1440, False),
                    (0, 1440, False),
                    (-1, 1440, False),
                    ("invalid", 1440, False),
                ):
                    with self.subTest(
                        path=path,
                        item_type=item_type,
                        runtime=runtime,
                        duration=duration,
                    ):
                        item = {
                            "Id": "jf-item",
                            "Type": item_type,
                            "ProviderIds": {"Tmdb": "123"},
                            "SeriesId": "jf-series",
                            "ParentIndexNumber": 1,
                            "IndexNumber": 1,
                            # A previous completed watch must not turn this
                            # historical partial session into another watch.
                            "UserData": {"Played": True},
                        }
                        if runtime is not None:
                            item["RunTimeTicks"] = runtime
                        mock_library.return_value = [
                            item,
                            {
                                "Id": "jf-series",
                                "Type": "Series",
                                "ProviderIds": {"Tmdb": "456"},
                            },
                        ]
                        importer = JellyfinPlaybackReportingImporter(
                            self.user, self.account
                        )
                        SourcePlaybackEvent.objects.all().delete()
                        with (
                            patch.object(importer, "_import_movie", return_value=None) as movie,
                            patch.object(importer, "_import_episode", return_value=None) as episode,
                            patch("integrations.imports.jellyfin_playback_reporting.listed_episode_id", return_value="123"),
                        ):
                            if path == "api":
                                _, warnings, cursor = importer.import_activity_rows(
                                    [
                                        {
                                            "rowid": 17,
                                            "date_created": "2024-01-02 03:04:05",
                                            "user_id": "jf-user",
                                            "item_id": "jf-item",
                                            "item_type": item_type,
                                            "play_duration": duration,
                                        }
                                    ]
                                )
                                self.assertEqual(cursor, 17)
                            else:
                                _, warnings = importer.import_data(
                                    playback_row(
                                        item_type=item_type,
                                        duration=str(duration),
                                    )
                                )
                        self.assertEqual(
                            movie.call_count, int(accepted and item_type == "Movie")
                        )
                        self.assertEqual(
                            episode.call_count, int(accepted and item_type == "Episode")
                        )
                        self.assertEqual(importer.skipped_count, int(not accepted))
                        if accepted:
                            self.assertEqual(warnings, "")
                        else:
                            self.assertIn("runtime", warnings)

class PlaybackActivityAPIImportTests(TestCase):
    """Cover the Playback Reporting REST API import path (no manual TSV)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="pull-user")
        self.account = JellyfinAccount.objects.create(
            user=self.user,
            base_url="https://jellyfin.example",
            api_key="encrypted",
            jellyfin_user_id="jf-user",
        )

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_imports_rows_with_rowid_identity_and_tracks_max_rowid(
        self,
        mock_library,
        mock_decrypt,
    ):
        item = Item.objects.create(
            media_id="123",
            source="tmdb",
            media_type=MediaTypes.MOVIE.value,
            title="Movie",
            image="",
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=None,
            notes="",
        )
        mock_library.return_value = [
            {
                "Id": "jf-item",
                "Type": "Movie",
                "RunTimeTicks": 1_200_000_000,
                "ProviderIds": {"Tmdb": "123"},
            },
        ]

        entries = [
            {
                "rowid": 5,
                "date_created": "2024-01-02 03:04:05",
                "user_id": "jf-user",
                "item_id": "jf-item",
                "item_type": "Movie",
                "item_name": "Example",
                "playback_method": "DirectPlay",
                "client_name": "Web",
                "device_name": "Laptop",
                "play_duration": "120",
            },
            {
                "rowid": 2,
                "date_created": "2024-01-01 00:00:00",
                "user_id": "other-user",
                "item_id": "jf-item",
                "item_type": "Movie",
                "item_name": "Example",
                "playback_method": "DirectPlay",
                "client_name": "Web",
                "device_name": "Laptop",
                "play_duration": "60",
            },
        ]

        counts, warnings, max_rowid = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_activity_rows(entries)

        self.assertEqual(counts[MediaTypes.MOVIE.value], 1)
        self.assertEqual(warnings, "")
        self.assertEqual(max_rowid, 5)
        movie = item.movie_set.get(user=self.user)
        play = movie.plays.get()
        event = SourcePlaybackEvent.objects.get(event_id="5", user=self.user)
        self.assertEqual(play.external_id, f"jellyfin-playback-reporting:event:{event.pk}")
        self.assertEqual(event.movie_play_id, play.pk)

        # Re-running with the same rows does not create a second play.
        counts, warnings, _ = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_activity_rows(entries)
        self.assertEqual(counts[MediaTypes.MOVIE.value], 0)
        self.assertEqual(movie.plays.count(), 1)


class LibraryBackfillImportTests(TestCase):
    """Cover the plugin-free backfill from Jellyfin's UserData.Played state."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="backfill-user")
        self.account = JellyfinAccount.objects.create(
            user=self.user,
            base_url="https://jellyfin.example",
            api_key="encrypted",
            jellyfin_user_id="jf-user",
        )

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_library_items")
    def test_backfills_only_played_items_once(self, mock_library, mock_decrypt):
        item = Item.objects.create(
            media_id="123",
            source="tmdb",
            media_type=MediaTypes.MOVIE.value,
            title="Movie",
            image="",
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=None,
            notes="",
        )
        mock_library.return_value = [
            {
                "Id": "jf-item",
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "123"},
                "UserData": {"Played": True, "LastPlayedDate": "2024-01-02T03:04:05Z"},
            },
            {
                "Id": "jf-unwatched",
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "999"},
                "UserData": {"Played": False},
            },
        ]

        counts, warnings = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_library_backfill()

        self.assertEqual(counts[MediaTypes.MOVIE.value], 1)
        self.assertEqual(warnings, "")
        movie = item.movie_set.get(user=self.user)
        play = movie.plays.get()
        self.assertEqual(play.external_id, "jellyfin-library-backfill:jf-item")

        # Running again does not duplicate the single backfilled play.
        counts, warnings = JellyfinPlaybackReportingImporter(
            self.user,
            self.account,
        ).import_library_backfill()
        self.assertEqual(counts[MediaTypes.MOVIE.value], 0)
        self.assertEqual(movie.plays.count(), 1)


class StartStampedDuplicateTests(TestCase):
    """An import stamped at playback-start still matches a play stamped at stop."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="start-stamped")
        self.account = JellyfinAccount.objects.create(
            user=self.user,
            base_url="https://jellyfin.example",
            api_key="encrypted",
            jellyfin_user_id="jf-user",
        )
        publish_episode(5, 1)
        show = Item.objects.create(
            media_id="42", source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value, title="Show",
        )
        tv = TV.objects.create(user=self.user, item=show, status=Status.IN_PROGRESS.value)
        season = Season.objects.create(
            user=self.user, related_tv=tv, status=Status.IN_PROGRESS.value,
            item=Item.objects.create(
                media_id="42", source=Sources.TVDB.value,
                media_type=MediaTypes.SEASON.value, title="Show", season_number=5,
            ),
        )
        # A 43-minute episode: the duplicate window is one runtime long.
        episode = Item.objects.create(
            media_id="42", source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value, title="Show",
            season_number=5, episode_number=1, runtime_minutes=43, provider_episode_id="701",
        )
        # Logged when playback stopped, 44 minutes after it started.
        Episode.objects.create(
            item=episode, related_season=season,
            end_date=datetime(2026, 9, 17, 19, 11, tzinfo=UTC),
        )
        self.library = [
            {"Id": "jf-series", "Type": "Series", "ProviderIds": {"Tvdb": "42"}},
            {
                "Id": "jf-episode", "Type": "Episode", "RunTimeTicks": 43 * 60 * 10_000_000,
                "SeriesId": "jf-series", "ParentIndexNumber": 5, "IndexNumber": 1,
                "ProviderIds": {"Tvdb": "701"},
                "UserData": {"Played": True, "LastPlayedDate": "2026-09-17T18:27:00Z"},
            },
        ]

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_session_longer_than_the_window_is_still_a_duplicate(self, mock_library, _decrypt):
        mock_library.return_value = self.library
        counts, warnings = JellyfinPlaybackReportingImporter(self.user, self.account).import_data(
            playback_row(
                timestamp="2026-09-17 18:27:00.0000000",
                item_id="jf-episode", item_type="Episode", duration=str(43 * 60),
            ),
        )
        self.assertEqual(counts[MediaTypes.EPISODE.value], 0)
        self.assertIn("possible overlap", warnings)
        self.assertEqual(Episode.objects.count(), 1)

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_library_items")
    def test_library_backfill_measures_last_played_by_runtime(self, mock_library, _decrypt):
        mock_library.return_value = self.library
        counts, warnings = JellyfinPlaybackReportingImporter(
            self.user, self.account,
        ).import_library_backfill()
        self.assertEqual(counts[MediaTypes.EPISODE.value], 0)
        self.assertIn("possible overlap", warnings)
        self.assertEqual(Episode.objects.count(), 1)

    @patch(
        "integrations.imports.jellyfin_playback_reporting.decrypt_or_raise",
        return_value="api-key",
    )
    @patch(
        "integrations.imports.jellyfin_playback_reporting.fork_services_episode.resolve_or_create_season",
    )
    @patch("integrations.jellyfin_client.JellyfinClient.iter_items_by_id")
    def test_a_later_separate_session_is_still_imported(self, mock_library, mock_season, _decrypt):
        mock_library.return_value = self.library
        mock_season.return_value = Season.objects.get(user=self.user)
        self.enterContext(patch.object(Season, "get_episode_item", return_value=Episode.objects.get().item))
        counts, _warnings = JellyfinPlaybackReportingImporter(self.user, self.account).import_data(
            playback_row(
                timestamp="2026-09-17 21:00:00.0000000",
                item_id="jf-episode", item_type="Episode", duration=str(43 * 60),
            ),
        )
        self.assertEqual(counts[MediaTypes.EPISODE.value], 1)
        mock_season.assert_called_once()
