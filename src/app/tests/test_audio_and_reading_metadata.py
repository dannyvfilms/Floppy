"""Podcast categories, soundtrack albums and manga keywords feed Media Story."""

from unittest.mock import patch

from defusedxml import ElementTree as ET  # noqa: N817
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from app.models import Album, PodcastShow, PodcastShowTracker
from app.services import podcast_categories
from app.statistics_trends import (
    _language_name,
    _read_album_soundtracks,
    _read_podcast_shows,
)
from integrations import podcast_rss

FEED = """<?xml version="1.0"?>
<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<title>Show</title>
<itunes:category text="Leisure"><itunes:category text="Video Games"/></itunes:category>
<itunes:category text="Technology"/>
<itunes:category text="leisure"/>
</channel></rss>"""


class FeedCategoryTests(SimpleTestCase):
    def test_top_level_and_nested_categories_are_read_once(self):
        metadata = podcast_rss._extract_show_metadata(ET.fromstring(FEED))

        self.assertEqual(metadata["genres"], ["Leisure", "Video Games", "Technology"])

    def test_a_feed_without_categories_has_no_genres_key(self):
        feed = "<rss><channel><title>Show</title></channel></rss>"

        self.assertNotIn("genres", podcast_rss._extract_show_metadata(ET.fromstring(feed)))


class CategoryBackfillTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("listener", password="x")

    def _show(self, uuid, *, tracked=True, genres=None, feed="https://example.com/f.xml"):
        show = PodcastShow.objects.create(
            podcast_uuid=uuid, title=uuid, genres=genres or [], rss_feed_url=feed
        )
        if tracked:
            PodcastShowTracker.objects.create(user=self.user, show=show)
        return show

    @patch("integrations.podcast_rss.fetch_show_metadata_from_rss")
    def test_tracked_shows_without_genres_get_them_from_their_feed(self, fetch):
        fetch.return_value = {"genres": ["Technology"]}
        empty = self._show("a")
        has = self._show("b", genres=["News"])
        untracked = self._show("c", tracked=False)

        checked = podcast_categories.backfill_show_categories()

        self.assertEqual(checked, 1)
        for show in (empty, has, untracked):
            show.refresh_from_db()
        self.assertEqual(empty.genres, ["Technology"])
        self.assertEqual(has.genres, ["News"])
        self.assertEqual(untracked.genres, [])

    @patch("integrations.podcast_rss.fetch_show_metadata_from_rss", return_value={})
    def test_a_feed_with_no_categories_is_not_fetched_again(self, fetch):
        show = self._show("a")

        podcast_categories.backfill_show_categories()
        podcast_categories.backfill_show_categories()

        self.assertEqual(fetch.call_count, 1)
        show.refresh_from_db()
        self.assertEqual(show.genres, [])
        self.assertIsNotNone(show.genres_checked_at)

    @patch("integrations.podcast_rss.fetch_show_metadata_from_rss")
    def test_a_show_without_a_feed_is_skipped(self, fetch):
        self._show("a", feed="")

        self.assertEqual(podcast_categories.backfill_show_categories(), 0)
        fetch.assert_not_called()


class StatisticsReaderTests(TestCase):
    def test_language_codes_become_names(self):
        self.assertEqual(_language_name("en-us"), "English")
        self.assertEqual(_language_name("English"), "English")
        self.assertEqual(_language_name(""), "")

    def test_podcast_shows_expose_genres_and_language(self):
        show = PodcastShow.objects.create(
            podcast_uuid="x", title="X", genres=["Technology"], language="de"
        )

        self.assertEqual(
            _read_podcast_shows([show.pk]),
            {show.pk: {"genres": ["Technology"], "language": "German"}},
        )

    def test_only_musicbrainz_soundtrack_releases_are_soundtracks(self):
        def album(title, release_type):
            return Album.objects.create(
                title=title, release_type=release_type, release_date=timezone.now().date()
            )

        soundtrack = album("OST", "Album + Soundtrack")
        plain = album("Plain", "Album")

        self.assertEqual(
            _read_album_soundtracks([soundtrack.pk, plain.pk]), {soundtrack.pk}
        )
