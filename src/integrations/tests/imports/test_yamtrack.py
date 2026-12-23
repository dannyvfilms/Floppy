from csv import DictReader, DictWriter
from datetime import UTC, datetime
from gzip import compress as gzip_compress
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from billiard.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model
from django.test import TestCase, tag

from app.models import (
    TV,
    Album,
    AlbumTracker,
    Anime,
    Artist,
    ArtistTracker,
    BoardGame,
    Book,
    CollectionEntry,
    Comic,
    Episode,
    Game,
    Item,
    ItemTag,
    Manga,
    MediaTypes,
    Movie,
    Podcast,
    PodcastEpisode,
    PodcastShow,
    Season,
    Sources,
    Status,
    Tag,
)
from integrations import exports
from integrations.imports import (
    yamtrack,
)
from integrations.models import RestoredPlaybackObservation
from lists.models import CustomList, CustomListItem

mock_path = Path(__file__).resolve().parent.parent / "mock_data"
app_mock_path = (
    Path(__file__).resolve().parent.parent.parent.parent / "app" / "tests" / "mock_data"
)


class PortableCatalogCsvTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="exporting")
        self.viewer = get_user_model().objects.create_user(username="importing")
        self.fields = {
            "media_type": "movie",
            "source": "tmdb",
            "media_id": "84235",
            "title": "Original",
            "image": "https://example.org/title.jpg",
        }
        self.original = Item.objects.create(**self.fields)
        Movie.objects.create(
            user=self.owner,
            item=self.original,
            notes="Original note",
            status="Planning",
        )

    @staticmethod
    def backup(user, **kwargs):
        return "".join(exports.generate_rows(user, **kwargs))

    def test_tombstone_preserves_restored_rows_privately_without_changing_replacement(
        self,
    ):
        original_id = str(self.original.floppy_identity.pk)
        collection = CustomList.objects.create(name="Films", owner=self.owner)
        CustomListItem.objects.create(custom_list=collection, item=self.original)
        CollectionEntry.objects.create(
            user=self.owner, item=self.original, media_type="DVD"
        )
        archive = self.backup(self.owner)
        self.original.delete()
        replacement = Item.objects.create(**{**self.fields, "title": "Replacement"})
        tracker = Movie.objects.create(
            user=self.viewer, item=replacement, notes="Replacement note"
        )
        copies = CollectionEntry.objects.create(
            user=self.viewer, item=replacement, media_type="Blu-ray"
        )
        existing_list = CustomList.objects.create(name="Films", owner=self.viewer)
        membership = CustomListItem.objects.create(
            custom_list=existing_list, item=replacement
        )

        for mode in ("new", "overwrite"):
            counts, warnings = yamtrack.importer(
                BytesIO(archive.encode()), self.viewer, mode
            )
            self.assertEqual(counts, {})
            self.assertIn("private archive", warnings)
            self.assertEqual(Movie.objects.get(user=self.viewer).pk, tracker.pk)
            self.assertEqual(
                CollectionEntry.objects.get(user=self.viewer).pk, copies.pk
            )
            self.assertEqual(existing_list.customlistitem_set.get().pk, membership.pk)
            self.assertEqual(
                RestoredPlaybackObservation.objects.filter(user=self.viewer).count(), 3
            )

        archived = [
            row
            for row in DictReader(StringIO(self.backup(self.viewer)))
            if row["floppy_id"] == original_id
        ]
        self.assertEqual(
            {row["row_type"] for row in archived}, {"media", "list_item", "collection"}
        )
        self.assertNotIn(original_id, self.backup(self.owner))
        self.assertNotIn(original_id, "".join(exports.generate_list_csv(existing_list)))
        self.assertNotIn(
            original_id,
            self.backup(
                self.viewer,
                media_types=[],
                include_lists=False,
                include_collection=False,
            ),
        )

        extra_viewer = get_user_model().objects.create_user(username="list-only")
        stream = StringIO()
        writer = DictWriter(stream, fieldnames=list(archived[0]))
        writer.writeheader()
        writer.writerow(next(row for row in archived if row["row_type"] == "list_item"))
        yamtrack.importer(
            BytesIO(stream.getvalue().encode()), extra_viewer, "new", lists_only=True
        )
        self.assertIn(original_id, self.backup(extra_viewer))

    def test_overwrite_changes_only_the_resolved_item_at_a_shared_provider_address(
        self,
    ):
        sibling = Item.objects.create(
            **{**self.fields, "library_media_type": "anime", "title": "Other bucket"}
        )
        existing = Movie.objects.create(
            user=self.viewer, item=sibling, notes="Sibling note"
        )
        Movie.objects.create(user=self.viewer, item=self.original, notes="Previous")
        counts, warnings = yamtrack.importer(
            BytesIO(self.backup(self.owner).encode()), self.viewer, "overwrite"
        )
        self.assertEqual(counts.get("movie"), 1)
        self.assertEqual(warnings, "")
        self.assertEqual(
            Movie.objects.get(user=self.viewer, item=self.original).notes,
            "Original note",
        )
        existing.refresh_from_db()
        self.assertEqual(existing.notes, "Sibling note")

    def test_gzip_compressed_backup_imports_like_the_plain_one(self):
        archive = self.backup(self.owner).encode()
        counts, warnings = yamtrack.importer(
            BytesIO(gzip_compress(archive)), self.viewer, "new"
        )
        self.assertEqual(counts.get("movie"), 1)
        self.assertEqual(warnings, "")
        self.assertEqual(
            Movie.objects.get(user=self.viewer).notes,
            "Original note",
        )

    def test_typed_list_row_without_definition_keeps_ambiguous_names_private(self):
        exported = CustomList.objects.create(owner=self.owner, name="Films")
        CustomListItem.objects.create(custom_list=exported, item=self.original)
        reader = DictReader(StringIO("".join(exports.generate_list_csv(exported))))
        membership = next(row for row in reader if row["row_type"] == "list_item")
        for _ in range(2):
            CustomList.objects.create(owner=self.viewer, name=exported.name)
        stream = StringIO()
        writer = DictWriter(stream, fieldnames=reader.fieldnames)
        writer.writeheader()
        writer.writerow(membership)
        _, warnings = yamtrack.importer(
            BytesIO(stream.getvalue().encode()),
            self.viewer,
            "overwrite",
            lists_only=True,
        )
        self.assertIn("private archive", warnings)
        self.assertFalse(
            CustomListItem.objects.filter(custom_list__owner=self.viewer).exists()
        )

    def test_foreign_uuid_can_restore_to_one_native_match_or_a_new_address(self):
        original_id = str(self.original.floppy_identity.pk)
        foreign_id = str(uuid4())
        archive = self.backup(self.owner).replace(original_id, foreign_id)
        _, warnings = yamtrack.importer(BytesIO(archive.encode()), self.viewer, "new")
        self.assertEqual(warnings, "")
        self.assertEqual(Movie.objects.get(user=self.viewer).item_id, self.original.pk)

        target = get_user_model().objects.create_user(username="fresh-address")
        fresh_archive = archive.replace(self.fields["media_id"], "85136")
        _, warnings = yamtrack.importer(BytesIO(fresh_archive.encode()), target, "new")
        self.assertEqual(warnings, "")
        restored = Movie.objects.get(user=target).item
        self.assertEqual(restored.media_id, "85136")
        self.assertNotEqual(str(restored.floppy_identity.pk), foreign_id)

    def test_fresh_private_address_is_accessible_to_other_rows_in_the_same_import(self):
        item = Item.objects.create(
            **{**self.fields, "source": "manual", "media_id": "original-private"}
        )
        for note in ("First tracker", "Second tracker"):
            Movie.objects.create(user=self.owner, item=item, notes=note)
        archive = (
            self.backup(self.owner)
            .replace("original-private", "restored-private")
            .replace(str(item.floppy_identity.pk), str(uuid4()))
        )
        _, warnings = yamtrack.importer(BytesIO(archive.encode()), self.viewer, "new")
        self.assertEqual(warnings, "")
        self.assertCountEqual(
            Movie.objects.filter(
                user=self.viewer, item__media_id="restored-private"
            ).values_list("notes", flat=True),
            ["First tracker", "Second tracker"],
        )

    def test_fresh_episode_restore_keeps_native_evidence_private_across_retries(self):
        for source in ("tmdb", "tvdb"):
            with self.subTest(source=source):
                owner = get_user_model().objects.create_user(
                    username=f"source-{source}"
                )
                viewer = get_user_model().objects.create_user(
                    username=f"viewer-{source}"
                )
                rows = [
                    Item.objects.create(
                        source=source,
                        media_type=media_type,
                        media_id="87231",
                        season_number=season_number,
                        episode_number=episode_number,
                        provider_episode_id="88126" if episode_number else "",
                        title="Series",
                        image="https://example.org/series.jpg",
                    )
                    for media_type, season_number, episode_number in (
                        ("tv", None, None),
                        ("season", 1, None),
                        ("episode", 1, 2),
                    )
                ]
                show = TV.objects.create(user=owner, item=rows[0], status="Planning")
                season = Season.objects.create(
                    user=owner, related_tv=show, item=rows[1], status="Planning"
                )
                Episode.objects.create(
                    related_season=season, item=rows[2], status="Planning"
                )
                archive = self.backup(owner).replace("87231", "87352")
                for item in rows:
                    archive = archive.replace(
                        str(item.floppy_identity.pk), str(uuid4())
                    )

                for mode in ("new", "new", "overwrite"):
                    _, warnings = yamtrack.importer(
                        BytesIO(archive.encode()), viewer, mode
                    )
                    self.assertEqual(warnings, "")
                    restored = Episode.objects.get(related_season__user=viewer)
                    self.assertEqual(restored.item.media_id, "87352")
                    self.assertEqual(restored.item.provider_episode_id, "")
                    self.assertEqual(
                        RestoredPlaybackObservation.objects.filter(
                            user=viewer,
                            data__kind="catalog_native_claim",
                            data__native_id="88126",
                        ).count(),
                        1,
                    )


class ImportYamtrack(TestCase):
    """Test importing media from Yamtrack CSV."""

    def setUp(self):
        """Create user for the tests."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        with Path(mock_path / "import_yamtrack.csv").open("rb") as file:
            self.import_results = yamtrack.importer(file, self.user, "new")

    def test_import_counts(self):
        """Test basic counts of imported media."""
        self.assertEqual(Anime.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Manga.objects.filter(user=self.user).count(), 1)
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Season.objects.filter(user=self.user).count(), 1)
        self.assertEqual(
            Episode.objects.filter(related_season__user=self.user).count(),
            24,
        )

    def test_csv_cannot_overwrite_another_users_shared_metadata(self):
        """Importing private tracking data must preserve existing catalog data."""
        existing_movie = Movie.objects.get(user=self.user)
        original_item = existing_movie.item
        original_title, original_image = original_item.title, original_item.image
        other_user = get_user_model().objects.create_user(username="other")
        payload = BytesIO(
            (
                "media_id,source,media_type,title,image,season_number,episode_number,score,progress,status,start_date,end_date,notes,progressed_at\n"
                f"{original_item.media_id},tmdb,movie,Overwritten,https://attacker.example/image,,,,1,Completed,,,,\n"
            ).encode()
        )

        yamtrack.importer(payload, other_user, "overwrite")

        original_item.refresh_from_db()
        self.assertEqual(original_item.title, original_title)
        self.assertEqual(original_item.image, original_image)
        self.assertTrue(
            Movie.objects.filter(user=other_user, item=original_item).exists()
        )

    def test_historical_records(self):
        """Test historical records creation during import."""
        anime = Anime.objects.filter(user=self.user).first()
        self.assertEqual(anime.history.count(), 1)
        self.assertEqual(
            anime.history.first().history_date,
            datetime(2024, 2, 9, 10, 0, 0, tzinfo=UTC),
        )

        movie = Movie.objects.filter(user=self.user).first()
        self.assertEqual(movie.history.count(), 1)
        self.assertEqual(
            movie.history.first().history_date,
            datetime(2024, 2, 9, 15, 30, 0, tzinfo=UTC),
        )

        tv = TV.objects.filter(user=self.user).first()
        self.assertEqual(tv.history.count(), 1)
        self.assertEqual(
            tv.history.first().history_date,
            datetime(2024, 2, 9, 12, 0, 0, tzinfo=UTC),
        )

        episode = Episode.objects.filter(related_season__user=self.user).first()
        self.assertEqual(
            episode.history.first().history_date,
            datetime(2024, 2, 9, 12, 0, 0, tzinfo=UTC),
        )

    @tag("network")
    def test_missing_metadata_handling(self):
        """Test _handle_missing_metadata method directly."""
        test_rows = [
            # TV Show
            {
                "media_id": "1668",
                "source": "tmdb",
                "media_type": "tv",
                "title": "",
                "image": "",
                "season_number": "",
                "episode_number": "",
            },
            {
                "media_id": "1668",
                "source": "tmdb",
                "media_type": "season",
                "title": "",
                "image": "",
                "season_number": "2",
                "episode_number": "",
            },
            # Episode
            {
                "media_id": "1668",
                "source": "tmdb",
                "media_type": "episode",
                "title": "",
                "image": "",
                "season_number": "2",
                "episode_number": "5",
            },
        ]

        importer = yamtrack.YamtrackImporter(None, self.user, "new")

        for row in test_rows:
            # Make copies of original rows to verify they're modified
            original_row = row.copy()

            # Call the method directly
            importer._handle_missing_metadata(
                row,
                row["media_type"],
                row["season_number"],
                row["episode_number"],
            )

            self.assertNotEqual(row["title"], original_row["title"])
            self.assertNotEqual(row["image"], original_row["image"])


class ImportYamtrackNewModeHealsMissingChildren(TestCase):
    """ "new" mode must add seasons/episodes an already-tracked show lacks.

    Regression test: the existence check used to collapse to "does the
    parent show exist", so an already-tracked show blocked every
    season/episode row for it, even ones it didn't have yet.
    """

    def setUp(self):
        """Import the base CSV once so the show already exists."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        with Path(mock_path / "import_yamtrack.csv").open("rb") as file:
            yamtrack.importer(file, self.user, "new")

    def test_new_mode_adds_missing_season_and_episode_to_existing_show(self):
        """A second "new" mode import adds a season/episode the show lacks."""
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Season.objects.filter(user=self.user).count(), 1)

        header = (
            '"media_id","source","media_type","title","image","season_number",'
            '"episode_number","score","progress","status","start_date","end_date",'
            '"notes","progressed_at"\n'
        )
        rows = [
            '"1668","tmdb","tv","Friends","https://image.tmdb.org/t/p/w500/x.jpg",'
            '"","","","24","In progress","2024-02-09","2024-02-09","",'
            '"2024-02-09T12:00:00Z"',
            '"1668","tmdb","season","Friends","https://image.tmdb.org/t/p/w500/y.jpg",'
            '"2","","","1","Completed","2024-03-01","2024-03-01","",'
            '"2024-03-01T12:00:00Z"',
            '"1668","tmdb","episode","Friends","https://image.tmdb.org/t/p/w500/z.jpg",'
            '"2","1","","","","","2024-03-01","","2024-03-01T12:00:00Z"',
        ]
        csv_bytes = (header + "\n".join(rows) + "\n").encode("utf-8")

        counts, warnings = yamtrack.importer(BytesIO(csv_bytes), self.user, "new")

        self.assertEqual(warnings, "")
        # The show itself was already tracked - no duplicate TV row.
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
        # The new season was added alongside the existing one.
        self.assertEqual(Season.objects.filter(user=self.user).count(), 2)
        self.assertEqual(
            Episode.objects.filter(
                related_season__user=self.user,
                related_season__item__season_number=2,
            ).count(),
            1,
        )
        # Season 1's existing episodes are untouched.
        self.assertEqual(
            Episode.objects.filter(
                related_season__user=self.user,
                related_season__item__season_number=1,
            ).count(),
            24,
        )

    def test_new_mode_still_skips_an_already_existing_season(self):
        """Re-importing the same season/episode data does not duplicate it."""
        with Path(mock_path / "import_yamtrack.csv").open("rb") as file:
            counts, warnings = yamtrack.importer(file, self.user, "new")

        self.assertEqual(warnings, "")
        self.assertNotIn("season", counts)
        self.assertNotIn("episode", counts)
        self.assertEqual(Season.objects.filter(user=self.user).count(), 1)
        self.assertEqual(
            Episode.objects.filter(related_season__user=self.user).count(),
            24,
        )


class ImportYamtrackEpisodeHistoryDate(TestCase):
    """Test episode history dates from Yamtrack CSV exports."""

    def setUp(self):
        """Create an importing user."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",
        )

    def test_episode_history_date_falls_back_to_end_date(self):
        """A blank progressed_at uses the episode watch date."""
        csv_data = """media_id,source,media_type,title,image,season_number,episode_number,score,progress,status,start_date,end_date,notes,progressed_at
1668,tmdb,tv,Friends,https://image.url,,,,1,In progress,,,,2025-11-20T10:00:00+00:00
1668,tmdb,season,Friends,https://image.url,1,,,1,In progress,,,,2025-11-20T10:00:00+00:00
1668,tmdb,episode,Friends,https://image.url,1,1,,,,,2025-11-19T19:00:05+00:00,,
"""

        yamtrack.importer(BytesIO(csv_data.encode()), self.user, "new")

        episode = Episode.objects.get(related_season__user=self.user)
        self.assertEqual(
            episode.history.get().history_date,
            datetime(2025, 11, 19, 19, 0, 5, tzinfo=UTC),
        )

    def test_rewatched_episode_imports_both_watches(self):
        """Two watches of the same episode, differing only by date, both import.

        Regression test for #1183: the importer's duplicate-row check didn't
        consider the watch date, so a rewatch of the same episode collapsed
        into a single Episode row instead of creating a second one.
        """
        csv_data = """media_id,source,media_type,title,image,season_number,episode_number,score,progress,status,start_date,end_date,notes,progressed_at
1668,tmdb,tv,Friends,https://image.url,,,,1,In progress,,,,2025-11-20T10:00:00+00:00
1668,tmdb,season,Friends,https://image.url,1,,,1,In progress,,,,2025-11-20T10:00:00+00:00
1668,tmdb,episode,Friends,https://image.url,1,1,,,,,2024-01-01T19:00:05+00:00,,
1668,tmdb,episode,Friends,https://image.url,1,1,,,,,2025-11-19T19:00:05+00:00,,
"""

        counts, warnings = yamtrack.importer(BytesIO(csv_data.encode()), self.user, "new")

        self.assertEqual(warnings, "")
        self.assertEqual(
            Episode.objects.filter(
                related_season__user=self.user,
                item__season_number=1,
                item__episode_number=1,
            ).count(),
            2,
        )
        self.assertEqual(counts["episode"], 2)

    def test_unparseable_progressed_at_falls_back_to_import_time(self):
        """An unparseable progressed_at/end_date doesn't crash the import.

        Regression test for #1011: parse_datetime() returning None used to
        get assigned straight to _history_date, which bypassed simple_history's
        default_date fallback and raised a NOT NULL IntegrityError.
        """
        csv_data = """media_id,source,media_type,title,image,season_number,episode_number,score,progress,status,start_date,end_date,notes,progressed_at
1234,igdb,game,Some Game,https://image.url,,,,60,Completed,,,,not-a-date
"""

        counts, warnings = yamtrack.importer(BytesIO(csv_data.encode()), self.user, "new")

        self.assertEqual(warnings, "")
        game = Game.objects.get(user=self.user)
        self.assertIsNotNone(game.history.get().history_date)

    def test_overwrite_mode_replaces_game_sessions(self):
        """Overwrite mode wipes old game sessions instead of appending to them.

        Games have no unique(user, item) constraint - each session is its
        own Game row, the same way a rewatched episode is its own Episode
        row (#1183). Regression test for #1231: two session rows sharing
        the same media_id (distinguished only by progressed_at) both got
        queued for the overwrite-mode delete, then the second row
        incorrectly undid the first row's queued delete, thinking it was a
        later-batch repeat of an already-recreated item. The old session
        survived and the new ones just piled on top of it.
        """
        original_csv = """media_id,source,media_type,title,image,season_number,episode_number,score,progress,status,start_date,end_date,notes,progressed_at
1234,igdb,game,Some Game,https://image.url,,,,30,In progress,,,,2025-01-01T10:00:00+00:00
"""
        yamtrack.importer(BytesIO(original_csv.encode()), self.user, "new")
        self.assertEqual(Game.objects.filter(user=self.user).count(), 1)

        overwrite_csv = """media_id,source,media_type,title,image,season_number,episode_number,score,progress,status,start_date,end_date,notes,progressed_at
1234,igdb,game,Some Game,https://image.url,,,,60,In progress,,,,2025-02-01T10:00:00+00:00
1234,igdb,game,Some Game,https://image.url,,,,90,Completed,,,,2025-02-02T10:00:00+00:00
"""
        counts, warnings = yamtrack.importer(
            BytesIO(overwrite_csv.encode()),
            self.user,
            "overwrite",
        )

        self.assertEqual(warnings, "")
        self.assertEqual(counts["game"], 2)
        games = Game.objects.filter(user=self.user)
        self.assertEqual(games.count(), 2)
        self.assertEqual(set(games.values_list("progress", flat=True)), {3600, 5400})
        history_dates = {
            game.history.get().history_date for game in games
        }
        self.assertEqual(
            history_dates,
            {
                datetime(2025, 2, 1, 10, 0, tzinfo=UTC),
                datetime(2025, 2, 2, 10, 0, tzinfo=UTC),
            },
        )


class ImportYamtrackRaggedRows(TestCase):
    """A CSV row with more columns than the header is skipped, not misparsed.

    Regression test for #1106: csv.DictReader silently drops extra values
    under a None key instead of raising, which otherwise means an unescaped
    delimiter earlier in the row shifted every field after it into the
    wrong column - landing a completely unrelated value (e.g. a timestamp)
    in a field like end_date or score. A *short* row (fewer columns than
    the header) is intentionally not flagged: it's a pattern this codebase's
    own exports rely on (e.g. list-item rows omitting trailing columns; see
    ImportListCsvViewTests in lists/tests/test_csv_export_import.py) and
    csv.DictReader fills the gap safely via `restval`.
    """

    def setUp(self):
        """Create an importing user."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",
        )

    def test_row_with_extra_column_is_skipped(self):
        """A row with one more comma-separated value than the header is skipped."""
        csv_data = (
            "media_id,source,media_type,title,image,season_number,episode_number,"
            "score,status,notes,start_date,end_date,progress,created_at,progressed_at\n"
            "10086,hardcover,book,Doomsday Book,https://image.url,,,,,,Planning,,,,0,"
            "2025-12-28T15:26:52+00:00,2025-12-28T15:09:49+00:00\n"
        )

        counts, warnings = yamtrack.importer(BytesIO(csv_data.encode()), self.user, "new")

        self.assertIn("Skipping row 1", warnings)
        self.assertFalse(Book.objects.filter(user=self.user).exists())

    def test_row_with_missing_trailing_column_still_imports(self):
        """A row with fewer columns than the header (omitted trailing fields) still imports."""
        csv_data = (
            "media_id,source,media_type,title,image,season_number,episode_number,"
            "score,status,notes,start_date,end_date,progress,created_at,progressed_at\n"
            "1010490,hardcover,book,Terminal Peace,https://image.url,,,6.0,Completed,,,"
            "2023-01-09T05:00:00+00:00,336,2025-12-28T15:26:52+00:00\n"
        )

        counts, warnings = yamtrack.importer(BytesIO(csv_data.encode()), self.user, "new")

        self.assertEqual(warnings, "")
        book = Book.objects.get(user=self.user)
        self.assertEqual(book.score, 6.0)
        self.assertEqual(book.progress, 336)

    def test_well_formed_row_still_imports(self):
        """A properly-shaped row (same column count as the header) is unaffected."""
        csv_data = (
            "media_id,source,media_type,title,image,season_number,episode_number,"
            "score,status,notes,start_date,end_date,progress,created_at,progressed_at\n"
            "1010490,hardcover,book,Terminal Peace,https://image.url,,,6.0,Completed,,,"
            "2023-01-09T05:00:00+00:00,336,2025-12-28T15:26:52+00:00,"
            "2025-12-28T15:09:47+00:00\n"
        )

        counts, warnings = yamtrack.importer(BytesIO(csv_data.encode()), self.user, "new")

        self.assertEqual(warnings, "")
        book = Book.objects.get(user=self.user)
        self.assertEqual(book.score, 6.0)
        self.assertEqual(book.progress, 336)
        self.assertEqual(
            book.end_date,
            datetime(2023, 1, 9, 5, 0, 0, tzinfo=UTC),
        )

    def test_source_receipts_need_only_the_count_and_import_passes(self):
        data = BytesIO(b"row_type,source_playback_data\nsource_playback_event,{}\n")
        importer = yamtrack.YamtrackImporter(data, self.user, "new")
        with patch.object(importer, "_iter_rows", wraps=importer._iter_rows) as scans:
            _, warnings = importer.import_data()

        self.assertEqual(scans.call_count, 2)
        self.assertEqual(warnings, "Skipped a malformed playback source observation.")

    def test_manual_receipt_warnings_still_precede_source_receipt_warnings(self):
        data = BytesIO(
            b"row_type,manual_play_data,source_playback_data\n"
            b"source_playback_event,,{},unexpected\n"
            b"manual_play,{},\n"
            b"source_playback_event,,{}\n"
        )

        _, warnings = yamtrack.importer(data, self.user, "new")

        self.assertEqual(
            warnings.splitlines(),
            [
                "Skipped a malformed manual watch receipt.",
                "Skipping row 1: it has more columns than the header.",
                "Skipped a malformed playback source observation.",
            ],
        )

    def test_manual_receipt_timeout_still_defers_pending_source_receipts(self):
        data = BytesIO(
            b"row_type,manual_play_data,source_playback_data\n"
            b"source_playback_event,,{}\n"
            b"manual_play,{},\n"
        )

        with (
            patch.object(
                yamtrack.playback_portable,
                "restore_manual",
                side_effect=SoftTimeLimitExceeded,
            ),
            patch.object(yamtrack.playback_portable, "restore_source") as restore_source,
        ):
            _, warnings = yamtrack.importer(data, self.user, "new")

        restore_source.assert_not_called()
        self.assertIn("Import stopped partway", warnings)


@tag("network")
class ImportYamtrackPartials(TestCase):
    """Test importing yamtrack media with no ID."""

    def setUp(self):
        """Create user for the tests."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        with Path(mock_path / "import_yamtrack_partials.csv").open("rb") as file:
            self.import_results = yamtrack.importer(file, self.user, "new")

    def test_import_counts(self):
        """Test basic counts of imported media."""
        self.assertEqual(Book.objects.filter(user=self.user).count(), 3)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)

    def test_end_dates(self):
        """Test end dates during import."""
        book = Book.objects.filter(user=self.user).first()
        self.assertEqual(book.history.count(), 1)
        bookqs = Book.objects.filter(
            user=self.user,
            item__title="Warlock",
        ).order_by("-end_date")
        books = list(bookqs)

        self.assertEqual(len(books), 3)
        self.assertEqual(
            books[0].end_date,
            datetime(2024, 5, 9, 0, 0, 0, tzinfo=UTC),
        )
        self.assertEqual(
            books[1].end_date,
            datetime(2024, 4, 9, 0, 0, 0, tzinfo=UTC),
        )
        self.assertEqual(
            books[2].end_date,
            datetime(2024, 3, 9, 0, 0, 0, tzinfo=UTC),
        )


class ImportYamtrackLists(TestCase):
    """Test importing yamtrack lists and list items."""

    def setUp(self):
        """Create user for the tests."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        with Path(mock_path / "import_yamtrack_with_lists.csv").open("rb") as file:
            self.import_results = yamtrack.importer(file, self.user, "new")

    def test_list_created(self):
        """Ensure list rows create lists."""
        custom_list = CustomList.objects.filter(
            owner=self.user, name="Favorites"
        ).first()
        self.assertIsNotNone(custom_list)
        self.assertEqual(custom_list.description, "Top picks")
        self.assertEqual(custom_list.tags, ["tag1", "tag2"])

    def test_list_item_created(self):
        """Ensure list item rows create list items without tracking media."""
        custom_list = CustomList.objects.get(owner=self.user, name="Favorites")
        self.assertEqual(
            CustomListItem.objects.filter(custom_list=custom_list).count(), 2
        )
        titles = set(
            CustomListItem.objects.filter(custom_list=custom_list).values_list(
                "item__title", flat=True
            )
        )
        self.assertIn("Manual Book", titles)
        self.assertIn("Manual Episode S1E1", titles)

    def test_episode_list_item_created(self):
        """Episode items should be importable as list items (issue #93)."""
        custom_list = CustomList.objects.get(owner=self.user, name="Favorites")
        episode_item = CustomListItem.objects.filter(
            custom_list=custom_list,
            item__media_type="episode",
        ).first()
        self.assertIsNotNone(episode_item)
        self.assertEqual(episode_item.item.title, "Manual Episode S1E1")
        self.assertEqual(episode_item.item.season_number, 1)
        self.assertEqual(episode_item.item.episode_number, 1)

    def test_list_item_does_not_track_media(self):
        """List items should not create tracked media entries."""
        self.assertEqual(Book.objects.filter(user=self.user).count(), 0)
        self.assertEqual(
            Episode.objects.filter(related_season__user=self.user).count(), 0
        )


class ImportYamtrackListsOnly(TestCase):
    """Test the lists_only import flag used by the per-list CSV import."""

    def setUp(self):
        """Create user for the tests."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        with Path(mock_path / "import_yamtrack_with_lists.csv").open("rb") as file:
            self.import_results = yamtrack.importer(
                file, self.user, "new", lists_only=True
            )

    def test_list_and_list_items_still_created(self):
        """List and list_item rows are processed even with lists_only=True."""
        custom_list = CustomList.objects.filter(
            owner=self.user, name="Favorites"
        ).first()
        self.assertIsNotNone(custom_list)
        self.assertEqual(
            CustomListItem.objects.filter(custom_list=custom_list).count(), 2
        )

    def test_media_row_skipped(self):
        """Media rows in the CSV are ignored when lists_only=True."""
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 0)
        self.assertFalse(Item.objects.filter(media_id="manualmovie1").exists())


class ImportYamtrackStatusNormalization(TestCase):
    """Test status normalization during Yamtrack import."""

    def setUp(self):
        """Create user for the tests."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        with Path(mock_path / "import_yamtrack_status_normalization.csv").open(
            "rb"
        ) as file:
            self.import_results = yamtrack.importer(file, self.user, "new")

    def test_status_values_are_normalized(self):
        """Ensure status values are normalized to Status choices."""
        tv = TV.objects.filter(user=self.user).first()
        season = Season.objects.filter(user=self.user).first()

        self.assertIsNotNone(tv)
        self.assertIsNotNone(season)
        self.assertEqual(tv.status, Status.COMPLETED.value)
        self.assertEqual(season.status, Status.IN_PROGRESS.value)


class ImportYamtrackStatuslessRoundTrip(TestCase):
    """A rating-only media row survives an export/import cycle without a status."""

    SCORED_AT = datetime(2021, 6, 1, 12, 0, tzinfo=UTC)

    def setUp(self):
        """Export a statusless, rated movie for a second user to import."""
        self.exporter = get_user_model().objects.create_user(
            username="statusless-exporter",
            password="12345",
        )
        self.importer_user = get_user_model().objects.create_user(
            username="statusless-importer",
            password="12345",
        )
        item, _ = Item.objects.get_or_create(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            season_number=None,
            episode_number=None,
            defaults={"title": "Perfect Blue", "image": "https://image.url"},
        )
        Movie.objects.create(
            item=item,
            user=self.exporter,
            status=None,
            score=8,
            scored_at=self.SCORED_AT,
        )
        self.csv_bytes = "".join(exports.generate_rows(self.exporter)).encode("utf-8")

    def test_statusless_media_round_trips_as_null(self):
        """An exported blank status must come back as NULL, not an empty string."""
        yamtrack.importer(BytesIO(self.csv_bytes), self.importer_user, "new")

        movie = Movie.objects.get(user=self.importer_user)
        self.assertIsNone(movie.status)
        self.assertEqual(movie.score, 8)

    def test_rating_time_round_trips(self):
        """A restored rating keeps when it was given, not the import time (#1280)."""
        yamtrack.importer(BytesIO(self.csv_bytes), self.importer_user, "new")

        movie = Movie.objects.get(user=self.importer_user)
        self.assertEqual(movie.scored_at, self.SCORED_AT)

    def test_cleared_rating_time_round_trips(self):
        """A cleared rating keeps its time, so the removal still syncs."""
        Movie.objects.filter(user=self.exporter).update(score=None)
        csv_bytes = "".join(exports.generate_rows(self.exporter)).encode("utf-8")

        yamtrack.importer(BytesIO(csv_bytes), self.importer_user, "new")

        movie = Movie.objects.get(user=self.importer_user)
        self.assertIsNone(movie.score)
        self.assertEqual(movie.scored_at, self.SCORED_AT)


class ImportYamtrackTagsRoundTrip(TestCase):
    """An item's tags survive an export/import cycle (issue #574)."""

    def setUp(self):
        """Export a tagged movie for a second user to import."""
        self.exporter = get_user_model().objects.create_user(
            username="tags-exporter",
            password="12345",
        )
        self.importer_user = get_user_model().objects.create_user(
            username="tags-importer",
            password="12345",
        )
        item, _ = Item.objects.get_or_create(
            media_id="1368337",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            season_number=None,
            episode_number=None,
            defaults={"title": "The Odyssey", "image": "https://image.url"},
        )
        Movie.objects.create(item=item, user=self.exporter, status=Status.COMPLETED.value)
        tag = Tag.objects.create(user=self.exporter, name="ABCXYZ")
        ItemTag.objects.create(tag=tag, item=item)
        self.csv_content = "".join(exports.generate_rows(self.exporter))

    def test_export_includes_tags(self):
        """The CSV's item_tags column includes the tag name."""
        self.assertIn("ABCXYZ", self.csv_content)

    def test_import_restores_tags(self):
        """Re-importing the CSV recreates the Tag/ItemTag rows for the new user."""
        yamtrack.importer(
            BytesIO(self.csv_content.encode("utf-8")),
            self.importer_user,
            "new",
        )

        movie = Movie.objects.get(user=self.importer_user)
        tag_names = list(
            ItemTag.objects.filter(item=movie.item, tag__user=self.importer_user)
            .values_list("tag__name", flat=True)
        )
        self.assertEqual(tag_names, ["ABCXYZ"])


@tag("network")
class ImportSampleTemplate(TestCase):
    """Test that the downloadable sample template imports cleanly, unmodified."""

    def setUp(self):
        """Create a user and import the generated sample template."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        content = exports.generate_sample_template()
        file = BytesIO(content.encode("utf-8"))
        self.import_results, self.warnings = yamtrack.importer(file, self.user, "new")

    def test_no_warnings(self):
        """The sample template should import without any warnings."""
        self.assertEqual(self.warnings, "")

    def test_media_created_for_each_type(self):
        """Five real items of every trackable media type should be created."""
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 5)
        self.assertEqual(TV.objects.filter(user=self.user).count(), 5)
        self.assertEqual(Season.objects.filter(user=self.user).count(), 5)
        self.assertEqual(Anime.objects.filter(user=self.user).count(), 5)
        self.assertEqual(Manga.objects.filter(user=self.user).count(), 5)
        self.assertEqual(Game.objects.filter(user=self.user).count(), 5)
        self.assertEqual(Book.objects.filter(user=self.user).count(), 5)
        self.assertEqual(Comic.objects.filter(user=self.user).count(), 5)
        self.assertEqual(BoardGame.objects.filter(user=self.user).count(), 5)
        self.assertEqual(Podcast.objects.filter(user=self.user).count(), 5)

    def test_real_titles_used(self):
        """Imported items should carry real, recognizable titles, not placeholders."""
        movie_titles = set(
            Movie.objects.filter(user=self.user).values_list("item__title", flat=True)
        )
        self.assertIn("Pulp Fiction", movie_titles)
        tv_titles = set(
            TV.objects.filter(user=self.user).values_list("item__title", flat=True)
        )
        self.assertIn("Friends", tv_titles)
        self.assertFalse(any("Sample" in title for title in movie_titles | tv_titles))

    def test_music_artists_and_albums_created_from_musicbrainz(self):
        """Music rows should fetch and create real Artist/Album records on demand."""
        self.assertEqual(Artist.objects.filter(musicbrainz_id__isnull=False).count(), 5)
        self.assertEqual(ArtistTracker.objects.filter(user=self.user).count(), 5)
        self.assertEqual(AlbumTracker.objects.filter(user=self.user).count(), 5)
        self.assertTrue(Artist.objects.filter(name="Radiohead").exists())
        self.assertTrue(Album.objects.filter(title="OK Computer").exists())

    def test_per_type_lists_created(self):
        """A regular list should be created for each media type, with its 5 items."""
        for media_type, list_name in (
            ("movie", "Sample Movies"),
            ("tv", "Sample TV Shows"),
            ("season", "Sample TV Seasons"),
            ("anime", "Sample Anime"),
            ("manga", "Sample Manga"),
            ("game", "Sample Games"),
            ("book", "Sample Books"),
            ("comic", "Sample Comics"),
            ("boardgame", "Sample Board Games"),
            ("podcast", "Sample Podcasts"),
        ):
            custom_list = CustomList.objects.get(owner=self.user, name=list_name)
            self.assertFalse(custom_list.is_smart)
            list_items = CustomListItem.objects.filter(custom_list=custom_list)
            self.assertEqual(list_items.count(), 5)
            self.assertTrue(
                list_items.filter(item__media_type=media_type).exists(),
            )

    def test_no_music_list_since_trackers_are_not_item_backed(self):
        """Music can't join a CustomList since Artist/Album aren't Item-backed."""
        self.assertFalse(
            CustomList.objects.filter(owner=self.user, name__icontains="Music").exists()
        )

    def test_smart_list_created_and_synced(self):
        """The cross-type smart list should be created and auto-populated."""
        custom_list = CustomList.objects.get(
            owner=self.user,
            name="Top-Rated Completed (All Types)",
        )
        self.assertTrue(custom_list.is_smart)
        self.assertEqual(
            custom_list.smart_filters, {"status": "Completed", "rating_min": "8"}
        )

        list_item_media_types = set(
            CustomListItem.objects.filter(custom_list=custom_list).values_list(
                "item__media_type",
                flat=True,
            ),
        )
        # Exactly one top-rated Completed item per list-eligible media type should match.
        expected_media_types = {
            "movie",
            "tv",
            "season",
            "anime",
            "manga",
            "game",
            "book",
            "comic",
            "boardgame",
            "podcast",
        }
        self.assertEqual(list_item_media_types, expected_media_types)
        self.assertEqual(
            CustomListItem.objects.filter(custom_list=custom_list).count(),
            len(expected_media_types),
        )

    def test_sample_collection_entry_created(self):
        """The sample template's collection row should create a collection entry."""
        entries = CollectionEntry.objects.filter(user=self.user)
        self.assertEqual(entries.count(), 1)
        entry = entries.first()
        self.assertEqual(entry.item.title, "Pulp Fiction")
        self.assertEqual(entry.media_type, "4K Blu-ray")


class ImportYamtrackCollectionRoundTrip(TestCase):
    """Test that collection entries round-trip through export and import."""

    def setUp(self):
        """Create an exporting user with collection entries and build the CSV."""
        self.exporter = get_user_model().objects.create_user(
            username="exporter",
            password="12345",
        )
        self.importer_user = get_user_model().objects.create_user(
            username="importer",
            password="12345",
        )

        movie_item, _ = Item.objects.get_or_create(
            media_id="10494",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            season_number=None,
            episode_number=None,
            defaults={"title": "Perfect Blue", "image": "https://image.url"},
        )
        episode_item, _ = Item.objects.get_or_create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            defaults={"title": "Friends", "image": "https://image.url"},
        )

        CollectionEntry.objects.create(
            user=self.exporter,
            item=movie_item,
            media_type="4K Blu-ray",
            resolution="4K",
            hdr="Dolby Vision",
            audio_codec="Dolby Atmos",
            audio_channels="7.1",
            bitrate=8000,
        )
        CollectionEntry.objects.create(
            user=self.exporter,
            item=movie_item,
            media_type="DVD",
        )
        episode_entry = CollectionEntry.objects.create(
            user=self.exporter,
            item=episode_item,
        )
        self.episode_collected_at = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
        CollectionEntry.objects.filter(id=episode_entry.id).update(
            collected_at=self.episode_collected_at,
        )

        self.csv_bytes = "".join(exports.generate_rows(self.exporter)).encode("utf-8")

    def _import(self, mode):
        return yamtrack.importer(BytesIO(self.csv_bytes), self.importer_user, mode)

    def test_round_trip_new_mode(self):
        """Collection entries import with all metadata and timestamps intact."""
        counts, warnings = self._import("new")
        self.assertEqual(warnings, "")
        self.assertEqual(counts.get("collection"), 3)

        entries = CollectionEntry.objects.filter(user=self.importer_user)
        self.assertEqual(entries.count(), 3)

        full_copy = entries.get(media_type="4K Blu-ray")
        self.assertEqual(full_copy.item.media_id, "10494")
        self.assertEqual(full_copy.resolution, "4K")
        self.assertEqual(full_copy.hdr, "Dolby Vision")
        self.assertEqual(full_copy.audio_codec, "Dolby Atmos")
        self.assertEqual(full_copy.audio_channels, "7.1")
        self.assertEqual(full_copy.bitrate, 8000)
        self.assertFalse(full_copy.is_3d)

        episode_entry = entries.get(item__media_type=MediaTypes.EPISODE.value)
        self.assertEqual(episode_entry.item.season_number, 1)
        self.assertEqual(episode_entry.item.episode_number, 1)
        self.assertEqual(episode_entry.collected_at, self.episode_collected_at)

    def test_reimport_new_mode_skips_identical(self):
        """Re-importing the same file does not duplicate collection entries."""
        self._import("new")
        counts, _ = self._import("new")
        self.assertNotIn("collection", counts)
        self.assertEqual(
            CollectionEntry.objects.filter(user=self.importer_user).count(),
            3,
        )

    def test_overwrite_mode_replaces_existing_entries(self):
        """Overwrite mode replaces divergent entries with the CSV copies."""
        movie_item = Item.objects.get(
            media_id="10494",
            media_type=MediaTypes.MOVIE.value,
        )
        CollectionEntry.objects.create(
            user=self.importer_user,
            item=movie_item,
            media_type="VHS",
        )

        counts, _ = self._import("overwrite")
        self.assertEqual(counts.get("collection"), 3)

        movie_entries = CollectionEntry.objects.filter(
            user=self.importer_user,
            item=movie_item,
        )
        self.assertEqual(
            sorted(movie_entries.values_list("media_type", flat=True)),
            ["4K Blu-ray", "DVD"],
        )


class ImportYamtrackDoesNotReclassify(TestCase):
    """A Yamtrack CSV import is a restore, not a routing decision.

    The export carries the bucket each row was in, so re-deciding it here would
    silently change a library the user is trying to put back exactly as it was.
    """

    def setUp(self):
        """Create a user whose Anime Provider would otherwise imply grouping."""
        self.user = get_user_model().objects.create_user(
            username="yamtrack-restore",
            password="12345",
        )
        self.user.anime_metadata_source_default = Sources.TMDB.value
        self.user.save()

    def test_csv_bucket_wins_and_the_classifier_never_runs(self):
        """An explicit exported bucket is restored verbatim."""
        csv_content = (
            '"media_id","source","media_type","library_media_type","title",'
            '"image","season_number","episode_number","score","progress",'
            '"status","start_date","end_date","notes","progressed_at"\n'
            '"1396","tmdb","tv","tv","Anime Show","","","","8","1",'
            '"In progress","","","",""\n'
        )

        with patch(
            "app.services.grouped_anime.classify_tv_metadata",
        ) as mock_classify:
            yamtrack.importer(
                BytesIO(csv_content.encode()),
                self.user,
                "new",
            )

        mock_classify.assert_not_called()
        self.assertFalse(
            Item.objects.filter(
                library_media_type=MediaTypes.ANIME.value,
            ).exists(),
        )


class ImportYamtrackPodcastReferences(TestCase):
    """A CSV-imported podcast row links to an already-added show (issue #1048)."""

    def setUp(self):
        """Create a user and an already-synced podcast show/episode."""
        self.user = get_user_model().objects.create_user(
            username="podcast-csv-import",
            password="12345",
        )
        self.show = PodcastShow.objects.create(
            podcast_uuid="itunes:12345",
            source=Sources.POCKETCASTS.value,
            title="Test Podcast",
        )
        self.episode = PodcastEpisode.objects.create(
            show=self.show,
            episode_uuid="episode-uuid-1",
            title="Episode One",
        )

    def _csv_row(self, media_id, source):
        return (
            '"media_id","source","media_type","library_media_type","title",'
            '"image","season_number","episode_number","score","progress",'
            '"status","start_date","end_date","notes","progressed_at"\n'
            f'"{media_id}","{source}","podcast","","Episode One",'
            '"https://image.url","","","","30","Completed","","","",""\n'
        )

    def test_matching_episode_is_linked(self):
        """A row whose Item identity matches an existing PodcastEpisode links it."""
        csv_content = self._csv_row(self.episode.episode_uuid, self.show.source)

        yamtrack.importer(BytesIO(csv_content.encode()), self.user, "new")

        podcast = Podcast.objects.get(user=self.user)
        self.assertEqual(podcast.show, self.show)
        self.assertEqual(podcast.episode, self.episode)
        self.assertEqual(podcast.status, Status.COMPLETED.value)

    def test_unmatched_episode_imports_unlinked(self):
        """A row with no locally-known show still imports without error."""
        csv_content = self._csv_row("unknown-episode-uuid", Sources.POCKETCASTS.value)

        yamtrack.importer(BytesIO(csv_content.encode()), self.user, "new")

        podcast = Podcast.objects.get(user=self.user)
        self.assertIsNone(podcast.show)
        self.assertIsNone(podcast.episode)
        self.assertEqual(podcast.status, Status.COMPLETED.value)


class ImportYamtrackSourceValidation(TestCase):
    """Test that invalid source values are rejected during Yamtrack import."""

    def setUp(self):
        """Create user for the tests."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.importer = yamtrack.YamtrackImporter(None, self.user, "new")

    def _media_row(self, source):
        """Return a minimal media row with a given source."""
        return {
            "media_id": "123",
            "source": source,
            "media_type": "movie",
            "title": "Some Movie",
            "image": "https://example.com/poster.jpg",
            "season_number": "",
            "episode_number": "",
            "progress": "",
            "status": "Completed",
        }

    def test_normalize_source_lowercases_and_strips(self):
        """Source normalization mirrors the previous inline behavior."""
        row = self._media_row("  TMDB  ")
        self.assertEqual(self.importer._normalize_source(row), "tmdb")

    def test_is_valid_source_accepts_enum_value(self):
        """A valid enum source is accepted."""
        row = self._media_row("tmdb")
        self.assertTrue(self.importer.is_valid_source(row))

    def test_is_valid_source_accepts_tvdb(self):
        """TVDB is a valid enum source and must not be rejected."""
        row = self._media_row("tvdb")
        self.assertTrue(self.importer.is_valid_source(row))

    def test_is_valid_source_rejects_garbage(self):
        """A non-enum source is rejected and records a warning."""
        row = self._media_row("not_a_real_source")
        self.assertFalse(self.importer.is_valid_source(row))
        self.assertTrue(
            any("not_a_real_source" in w for w in self.importer.warnings),
        )

    def test_is_valid_source_allows_empty(self):
        """An empty source is valid (resolved by title/ISBN) with no warning."""
        row = self._media_row("")
        self.assertTrue(self.importer.is_valid_source(row))
        self.assertEqual(self.importer.warnings, [])

    def test_invalid_source_media_row_skipped(self):
        """A media row with an invalid source is skipped and creates no item."""
        row = self._media_row("garbage")
        self.importer._process_row(row)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 0)
        self.assertTrue(any("garbage" in w for w in self.importer.warnings))

    def test_invalid_source_list_item_row_skipped(self):
        """A list_item row with an invalid source is skipped."""
        custom_list = CustomList.objects.create(name="Rejected", owner=self.user)
        self.importer.list_map["rejected"] = custom_list
        row = {
            "row_type": "list_item",
            "list_name": "Rejected",
            "media_id": "123",
            "source": "garbage",
            "media_type": "movie",
            "title": "Some Movie",
            "image": "https://example.com/poster.jpg",
            "season_number": "",
            "episode_number": "",
        }
        self.importer._process_row(row)
        self.assertEqual(
            CustomListItem.objects.filter(custom_list=custom_list).count(),
            0,
        )
        self.assertTrue(any("garbage" in w for w in self.importer.warnings))

    def test_invalid_source_collection_row_skipped(self):
        """A collection row with an invalid source is skipped, not aborting."""
        row = self._media_row("garbage")
        row["row_type"] = "collection"
        self.importer._process_row(row)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 0)
        self.assertEqual(CollectionEntry.objects.filter(user=self.user).count(), 0)
        self.assertTrue(any("garbage" in w for w in self.importer.warnings))

    def test_invalid_source_list_item_leaves_no_list(self):
        """A rejected list item does not provision its fallback list."""
        row = {
            "row_type": "list_item",
            "list_name": "Orphan",
            "media_id": "123",
            "source": "garbage",
            "media_type": "movie",
            "title": "Some Movie",
            "image": "https://example.com/poster.jpg",
            "season_number": "",
            "episode_number": "",
        }
        self.importer._process_row(row)
        self.assertFalse(
            CustomList.objects.filter(owner=self.user, name="Orphan").exists(),
        )
        self.assertTrue(any("garbage" in w for w in self.importer.warnings))


class ImportYamtrackMediaIdValidation(TestCase):
    """Non-numeric provider ids are healed by title instead of persisted (#1201).

    A homemade import tool emitted UUIDs as TMDB media_ids. Those can never
    resolve, so every metadata/genre/runtime backfill 404s and the imported
    movies end up with no genres, breaking the genre filter.
    """

    def setUp(self):
        """Create user for the tests."""
        self.user = get_user_model().objects.create_user(
            username="media-id-validation",
            password="12345",
        )

    def _movie_csv(self, media_id, title="Some Movie"):
        header = (
            '"media_id","source","media_type","title","image","season_number",'
            '"episode_number","score","progress","status","start_date","end_date",'
            '"notes","progressed_at"\n'
        )
        row = (
            f'"{media_id}","tmdb","movie","{title}",'
            '"https://image.tmdb.org/t/p/w500/x.jpg","","","","1","Completed",'
            '"","2024-02-09","","2024-02-09T15:30:00Z"'
        )
        return (header + row + "\n").encode("utf-8")

    def _search_result(self, media_id="603", title="Some Movie"):
        return {
            "page": 1,
            "total_results": 1,
            "total_pages": 1,
            "results": [
                {
                    "title": title,
                    "source": "tmdb",
                    "media_id": media_id,
                    "image": "https://image.tmdb.org/t/p/w500/resolved.jpg",
                },
            ],
        }

    def test_non_numeric_tmdb_id_is_resolved_by_title(self):
        """A UUID TMDB id is discarded and the row is matched by title."""
        bad_id = "07b6ec19-40fb-5259-bb89-914b38eee381"
        with patch(
            "app.providers.services.search",
            return_value=self._search_result(),
        ) as mock_search:
            yamtrack.importer(
                BytesIO(self._movie_csv(bad_id)),
                self.user,
                "new",
            )

        mock_search.assert_called_once()
        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.item.media_id, "603")
        self.assertFalse(Item.objects.filter(media_id=bad_id).exists())

    def test_unresolvable_title_is_skipped_with_a_warning(self):
        """When no provider match exists the row is skipped, not persisted."""
        with patch(
            "app.providers.services.search",
            return_value={
                "page": 1,
                "total_results": 0,
                "total_pages": 1,
                "results": [],
            },
        ):
            counts, warnings = yamtrack.importer(
                BytesIO(self._movie_csv("07b6ec19-40fb-5259-bb89-914b38eee381")),
                self.user,
                "new",
            )

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 0)
        self.assertIn("Could not resolve", warnings)

    def test_numeric_tmdb_id_is_left_alone(self):
        """A valid numeric TMDB id is not sent through title search."""
        with patch("app.providers.services.search") as mock_search:
            yamtrack.importer(
                BytesIO(self._movie_csv("603")),
                self.user,
                "new",
            )

        mock_search.assert_not_called()
        movie = Movie.objects.get(user=self.user)
        self.assertEqual(movie.item.media_id, "603")


class BackupTrackingDatesTests(TestCase):
    """A restored backup keeps when each title was added and last played."""

    ADDED = datetime(2019, 3, 4, 12, 0, tzinfo=UTC)
    PLAYED = datetime(2020, 5, 6, 20, 0, tzinfo=UTC)

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="dates")

    def restore(self, mode="new", **values):
        row = {
            "media_id": "949", "source": "tmdb", "media_type": "movie",
            "title": "Heat", "image": "https://example.org/heat.jpg",
            "season_number": "", "episode_number": "", "score": "",
            "status": "Completed", "notes": "", "start_date": "",
            "end_date": "", "progress": "1", **values,
        }
        data = StringIO()
        writer = DictWriter(data, row)
        writer.writeheader()
        writer.writerow(row)
        yamtrack.importer(BytesIO(data.getvalue().encode()), self.user, mode)
        return Movie.objects.filter(user=self.user).order_by("-pk").first()

    def test_restores_date_added_and_last_played(self):
        later = datetime(2021, 1, 2, 3, 0, tzinfo=UTC)
        for mode in ("new", "overwrite"):
            with self.subTest(mode=mode):
                movie = self.restore(
                    mode,
                    created_at=self.ADDED.isoformat(),
                    progressed_at=later.isoformat(),
                    end_date=self.PLAYED.isoformat(),
                )
                self.assertEqual(
                    (movie.created_at, movie.progressed_at), (self.ADDED, later),
                )

    def test_last_played_falls_back_to_the_watch_date(self):
        movie = self.restore(end_date=self.PLAYED.isoformat())

        self.assertEqual(movie.progressed_at, self.PLAYED)

    def test_missing_or_impossible_date_added_keeps_the_import_time(self):
        for value in ("", "2019-13-45T00:00:00+00:00", "yesterday"):
            with self.subTest(value=value):
                movie = self.restore("overwrite", created_at=value)

                self.assertGreater(movie.created_at, self.PLAYED)

    def test_existing_show_keeps_its_date_added(self):
        item = Item.objects.create(
            media_id="1396", source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value, title="Breaking Bad",
            image="https://example.org/bb.jpg",
        )
        TV.objects.bulk_create(
            [TV(item=item, user=self.user, status=Status.IN_PROGRESS.value)],
        )
        before = TV.objects.get(user=self.user).created_at

        self.restore(
            media_id="1396", media_type="tv", title="Breaking Bad",
            created_at=self.ADDED.isoformat(),
        )

        self.assertEqual(TV.objects.get(user=self.user).created_at, before)

    def test_restores_followed_artist_and_album_date_added(self):
        artist = Artist.objects.create(name="Artist", musicbrainz_id="artist-1")
        Album.objects.create(
            title="Album", artist=artist, musicbrainz_release_group_id="album-1",
        )
        for media_id, media_type, model in (
            ("artist-1", "music_artist", ArtistTracker),
            ("album-1", "music_album", AlbumTracker),
        ):
            with self.subTest(media_type=media_type):
                self.restore(
                    media_id=media_id, source="musicbrainz", media_type=media_type,
                    created_at=self.ADDED.isoformat(),
                )

                self.assertEqual(model.objects.get(user=self.user).created_at, self.ADDED)
