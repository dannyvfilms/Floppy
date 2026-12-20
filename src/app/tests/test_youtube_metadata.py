"""Category and keywords read from a YouTube watch page's player response."""

from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from app.models import Item, MediaTypes, Sources, VideoGameTag
from app.services import youtube_game, youtube_metadata

CHANNEL = "UC" + "a" * 22


def _player(**overrides):
    base = {
        "videoDetails": {
            "videoId": "abc",
            "keywords": ["Crypto", "  crypto ", "Bitcoin  price", "", 5],
            "channelId": CHANNEL,
        },
        "microformat": {
            "playerMicroformatRenderer": {
                "category": "Science & Technology",
                "publishDate": "2021-03-04T10:00:00-08:00",
            }
        },
    }
    base.update(overrides)
    return base


class ExtractMetadataTests(SimpleTestCase):
    def test_reads_category_keywords_channel_and_date(self):
        found = youtube_metadata.extract_metadata(_player())

        self.assertEqual(found["category_id"], "28")
        self.assertEqual(found["category_label"], "Science & Technology")
        self.assertEqual(found["keywords"], ["Crypto", "Bitcoin price"])
        self.assertEqual(found["channel_id"], CHANNEL)
        self.assertEqual(found["published_on"], date(2021, 3, 4))

    def test_missing_or_malformed_fields_are_left_out(self):
        found = youtube_metadata.extract_metadata(
            {"videoDetails": {"channelId": "not-a-channel", "keywords": "x"}}
        )

        self.assertEqual(found, {})

    def test_unknown_category_keeps_label_without_an_id(self):
        player = _player()
        player["microformat"]["playerMicroformatRenderer"]["category"] = "Brand New"

        found = youtube_metadata.extract_metadata(player)

        self.assertEqual((found["category_label"], found["category_id"]), ("Brand New", ""))


class RefreshWritesMetadataTests(TestCase):
    def setUp(self):
        self.item = Item.objects.create(
            media_id="dQw4w9WgXcQ", source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value, title="A video",
        )

    def _refresh(self, metadata):
        with patch.object(
            youtube_game, "fetch_watch_page", return_value=({}, 300, "regular", metadata)
        ):
            youtube_game.refresh_game_tag(self.item.pk)
        self.item.refresh_from_db()

    def test_category_becomes_genre_and_keywords_are_stored(self):
        self._refresh(youtube_metadata.extract_metadata(_player()))

        tag = VideoGameTag.objects.get(item=self.item)
        self.assertEqual(self.item.genres, ["Science & Technology"])
        self.assertEqual(self.item.provider_keywords, ["Crypto", "Bitcoin price"])
        self.assertEqual((tag.category_id, tag.channel_id), ("28", CHANNEL))

    def test_a_later_page_without_metadata_erases_nothing(self):
        self._refresh(youtube_metadata.extract_metadata(_player()))

        self._refresh({})

        self.assertEqual(self.item.genres, ["Science & Technology"])
        self.assertEqual(self.item.provider_keywords, ["Crypto", "Bitcoin price"])

    def test_changed_category_replaces_only_its_own_label(self):
        self._refresh(youtube_metadata.extract_metadata(_player()))
        player = _player()
        player["microformat"]["playerMicroformatRenderer"]["category"] = "Education"
        self._refresh(youtube_metadata.extract_metadata(player))
        self.assertEqual(self.item.genres, ["Education"])

        Item.objects.filter(pk=self.item.pk).update(genres=["Documentary"])
        self._refresh(youtube_metadata.extract_metadata(_player()))
        self.assertEqual(self.item.genres, ["Documentary"])

    def test_provider_keywords_never_touch_user_tags(self):
        from app.models import ItemTag

        self._refresh(youtube_metadata.extract_metadata(_player()))

        self.assertFalse(ItemTag.objects.filter(item=self.item).exists())


class MetadataBackfillTests(TestCase):
    def test_tag_without_a_metadata_read_is_looked_up_once_more(self):
        from datetime import timedelta

        from django.utils import timezone

        item = Item.objects.create(
            media_id="oldVideo0001", source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value, title="Old",
        )
        VideoGameTag.objects.create(
            item=item, status=VideoGameTag.Status.NOT_FOUND, runtime_seconds=300,
            checked_at=timezone.now() - timedelta(days=2),
        )
        page = ({}, 300, "regular", youtube_metadata.extract_metadata(_player()))
        with patch.object(youtube_game, "fetch_watch_page", return_value=page):
            self.assertEqual(youtube_game.backfill_due_items(), 1)
            self.assertEqual(youtube_game.backfill_due_items(), 0)

        item.refresh_from_db()
        self.assertEqual(item.genres, ["Science & Technology"])
        self.assertIsNotNone(VideoGameTag.objects.get(item=item).metadata_checked_at)
