import csv
import json
import zipfile
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO, StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.mixins import disable_fetch_releases
from app.models import (
    Artist,
    ArtistTracker,
    Book,
    CollectionEntry,
    CollectionField,
    CollectionFieldGroup,
    Episode,
    Item,
    ItemTag,
    MediaTypes,
    Movie,
    MoviePlay,
    PodcastShow,
    PodcastShowTracker,
    Season,
    Sources,
    Status,
    Tag,
)
from integrations import portable_export
from lists.models import CustomList, CustomListItem


class PortableExportTests(TestCase):
    """The portable export is a documented ZIP that leaves the backup untouched."""

    @patch(
        "app.providers.services.get_media_metadata",
        return_value={"max_progress": None},
    )
    def setUp(self, _mock_get_media_metadata):
        self.credentials = {"username": "portable", "password": "12345"}
        self.user = get_user_model().objects.create_superuser(**self.credentials)
        self.client.login(**self.credentials)

        with disable_fetch_releases():
            self.movie_item = Item.objects.create(
                media_id="10494",
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title="Perfect Blue",
                image="https://image.url",
                watch_providers={"US": {"flatrate": ["secret-provider"]}},
            )
            self.movie = Movie.objects.create(
                item=self.movie_item,
                user=self.user,
                score=9,
                status=Status.COMPLETED.value,
                notes='=HYPERLINK("https://example.test")',
                start_date=datetime(2023, 6, 1, 0, 0, tzinfo=UTC),
                end_date=datetime(2023, 6, 1, 0, 0, tzinfo=UTC),
            )
            MoviePlay.objects.create(
                movie=self.movie,
                end_date=datetime(2023, 6, 1, 0, 0, tzinfo=UTC),
                entry_source="manual",
            )
            MoviePlay.objects.create(
                movie=self.movie,
                end_date=datetime(2024, 1, 2, 0, 0, tzinfo=UTC),
                entry_source="manual",
            )

            self.book_item = Item.objects.create(
                media_id="OL21733390M",
                source=Sources.OPENLIBRARY.value,
                media_type=MediaTypes.BOOK.value,
                title="Fantastic Mr. Fox",
                image="https://image.url",
            )
            self.book = Book.objects.create(
                item=self.book_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
                progress=120,
            )

            self.season_item = Item.objects.create(
                media_id="1668",
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title="Friends",
                image="https://image.url",
                season_number=1,
            )
            self.season = Season.objects.create(
                item=self.season_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )
            self.episode_item = Item.objects.create(
                media_id="1668",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title="The One with the Blackout",
                image="https://image.url",
                season_number=1,
                episode_number=1,
            )
            self.episode = Episode.objects.create(
                item=self.episode_item,
                related_season=self.season,
                end_date=datetime(2023, 6, 1, 0, 0, tzinfo=UTC),
            )

            artist = Artist.objects.create(
                name="Boards of Canada",
                musicbrainz_id="artist-mbid",
            )
            ArtistTracker.objects.create(
                user=self.user,
                artist=artist,
                status=Status.COMPLETED.value,
                score=8,
            )
            show = PodcastShow.objects.create(
                podcast_uuid="show-uuid",
                title="A Podcast",
            )
            PodcastShowTracker.objects.create(
                user=self.user,
                show=show,
                status=Status.IN_PROGRESS.value,
            )

            tag = Tag.objects.create(name="comfort", user=self.user)
            ItemTag.objects.create(item=self.movie_item, tag=tag)

            self.custom_list = CustomList.objects.create(
                name="Favorites",
                description="Top picks",
                owner=self.user,
                visibility="private",
            )
            CustomListItem.objects.create(
                custom_list=self.custom_list,
                item=self.movie_item,
                added_by=self.user,
            )
            CustomListItem.objects.create(
                custom_list=self.custom_list,
                item=self.book_item,
                added_by=self.user,
            )

            group = CollectionFieldGroup.objects.create(
                name="Extras",
                user=self.user,
            )
            self.field = CollectionField.objects.create(
                group=group,
                label="Edition",
                media_types=[MediaTypes.MOVIE.value],
            )
            self.collection = CollectionEntry.objects.create(
                user=self.user,
                item=self.movie_item,
                media_type="bluray",
                resolution="1080p",
                purchase_price=Decimal("19.99"),
                purchase_location="Local shop",
                custom_field_values={str(self.field.pk): "Collector's"},
            )

    def _download(self, url_name="export_portable"):
        response = self.client.get(reverse(url_name))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        content = b"".join(response.streaming_content)
        return zipfile.ZipFile(BytesIO(content))

    def _rows(self, archive, name):
        return list(csv.DictReader(StringIO(archive.read(name).decode("utf-8"))))

    def test_archive_has_documented_files_and_readme(self):
        archive = self._download()

        self.assertEqual(
            set(archive.namelist()),
            {
                "README.txt",
                "library.csv",
                "plays.csv",
                "lists.csv",
                "list_items.csv",
                "collection.csv",
            },
        )
        readme = archive.read("README.txt").decode("utf-8")
        self.assertIn(portable_export.FORMAT_NAME, readme)
        self.assertIn(f"Format version: {portable_export.FORMAT_VERSION}", readme)
        self.assertIn("cannot restore it", readme)

    def test_library_rows_cover_tracked_titles_and_episode_plays(self):
        rows = {
            row["record_id"]: row
            for row in self._rows(self._download(), "library.csv")
        }

        movie = rows[f"movie:{self.movie.pk}"]
        self.assertEqual(movie["title"], "Perfect Blue")
        self.assertEqual(movie["rating_0_10"], "9.0")
        self.assertEqual(movie["tags"], '["comfort"]')
        self.assertEqual(movie["source_id"], "10494")

        book = rows[f"book:{self.book.pk}"]
        self.assertEqual(book["progress"], "120")
        self.assertEqual(book["progress_unit"], "pages")

        episode = rows[f"episode:{self.episode.pk}"]
        self.assertEqual(episode["parent_record_id"], f"season:{self.season.pk}")
        self.assertEqual(episode["episode_number"], "1")
        self.assertEqual(episode["finished_at"], "2023-06-01T00:00:00+00:00")

        media_types = {row["media_type"] for row in rows.values()}
        self.assertIn("music_artist", media_types)
        self.assertIn("podcast_show", media_types)

    def test_plays_preserve_repeat_consumptions_and_join_library(self):
        plays = self._rows(self._download(), "plays.csv")
        movie_plays = [row for row in plays if row["play_type"] == "movie_play"]

        self.assertEqual(len(movie_plays), 2)
        self.assertEqual(
            {row["finished_at"] for row in movie_plays},
            {"2023-06-01T00:00:00+00:00", "2024-01-02T00:00:00+00:00"},
        )
        self.assertTrue(
            all(
                row["record_id"] == f"movie:{self.movie.pk}"
                for row in movie_plays
            ),
        )

    def test_spreadsheet_formulas_are_neutralised(self):
        rows = {
            row["record_id"]: row
            for row in self._rows(self._download(), "library.csv")
        }

        self.assertEqual(
            rows[f"movie:{self.movie.pk}"]["notes"],
            '\'=HYPERLINK("https://example.test")',
        )

    def test_lists_and_collection_join_back_to_library(self):
        archive = self._download()
        lists = self._rows(archive, "lists.csv")
        items = self._rows(archive, "list_items.csv")
        collection = self._rows(archive, "collection.csv")

        self.assertEqual([row["name"] for row in lists], ["Favorites"])
        self.assertEqual(len(items), 2)
        self.assertEqual(
            {row["record_id"] for row in items},
            {f"movie:{self.movie.pk}", f"book:{self.book.pk}"},
        )

        self.assertEqual(len(collection), 1)
        entry = collection[0]
        self.assertEqual(entry["record_id"], f"movie:{self.movie.pk}")
        self.assertEqual(entry["collection_format"], "bluray")
        self.assertEqual(entry["purchase_price"], "19.99")
        self.assertEqual(
            json.loads(entry["custom_fields"]),
            {"Extras / Edition": "Collector's"},
        )

    def test_export_excludes_refetchable_private_metadata(self):
        archive = self._download()
        content = "\n".join(
            archive.read(name).decode("utf-8")
            for name in archive.namelist()
            if name.endswith(".csv")
        )

        self.assertNotIn("secret-provider", content)
        self.assertNotIn("watch_providers", content)

    def test_api_export_portable_returns_the_same_archive(self):
        archive = self._download(url_name="api_export_portable")
        self.assertIn("README.txt", archive.namelist())

    def test_data_page_links_to_the_portable_export(self):
        response = self.client.get(reverse("data_management"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("export_portable"))
