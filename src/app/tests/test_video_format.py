"""Canonical video format classification and its library filter."""

from importlib import import_module
from unittest.mock import patch

from django.apps import apps
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from app.models import Item, MediaTypes, Sources, Video, VideoGameTag
from app.services import video_format, youtube_game
from app.services.video_format import (
    ARCHIVE,
    LIVE,
    REGULAR,
    SHORT,
    effective_format,
    merge,
    normalize,
)


class MergeTests(TestCase):
    """Positive evidence is never lost to a later weaker observation."""

    def test_short_stays_short_through_a_plain_watch_url(self):
        self.assertEqual(merge(SHORT, REGULAR), SHORT)
        self.assertEqual(merge(SHORT, ""), SHORT)

    def test_shorts_evidence_classifies_an_unclassified_video(self):
        self.assertEqual(merge("", SHORT), SHORT)
        self.assertEqual(merge(REGULAR, SHORT), SHORT)

    def test_live_becomes_archive_but_not_the_reverse(self):
        self.assertEqual(merge(LIVE, ARCHIVE), ARCHIVE)
        self.assertEqual(merge(ARCHIVE, LIVE), ARCHIVE)

    def test_empty_evidence_never_erases(self):
        self.assertEqual(merge(LIVE, ""), LIVE)
        self.assertEqual(merge(REGULAR, "unknown"), REGULAR)

    def test_unclassified_stays_unclassified(self):
        self.assertEqual(merge("", ""), "")
        self.assertEqual(merge("unknown", "unknown"), "")

    def test_normalize_rejects_unrecognized_values(self):
        self.assertEqual(normalize(" Short "), SHORT)
        self.assertEqual(normalize("music"), "")
        self.assertEqual(normalize(None), "")


class EffectiveFormatTests(TestCase):
    """Duration cohorts read the canonical class, with legacy fallbacks."""

    def setUp(self):
        self.item = Item.objects.create(
            media_id="vidAAAAAAAA",
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title="A video",
        )

    def test_canonical_wins_over_everything(self):
        self.item.video_format = SHORT
        self.assertEqual(
            effective_format(self.item, "https://youtube.com/watch?v=x", "regular"),
            SHORT,
        )

    def test_legacy_shorts_url_and_tag_still_count(self):
        self.assertEqual(
            effective_format(self.item, "https://youtube.com/shorts/x", ""),
            SHORT,
        )
        self.assertEqual(effective_format(self.item, "", LIVE), LIVE)

    def test_unclassified_is_unknown_not_regular(self):
        self.assertEqual(effective_format(self.item, "", ""), "unknown")
        self.assertEqual(effective_format(self.item, "", "unknown"), "unknown")


class RecordTests(TestCase):
    def setUp(self):
        self.item = Item.objects.create(
            media_id="vidAAAAAAAA",
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title="A video",
        )

    def _stored(self):
        return Item.objects.values_list(
            "video_format", "video_format_source",
        ).get(pk=self.item.pk)

    def test_records_class_and_provenance_once(self):
        self.assertTrue(video_format.record(self.item, SHORT, "shorts_url"))
        self.assertEqual(self._stored(), (SHORT, "shorts_url"))
        self.assertFalse(video_format.record(self.item, REGULAR, "player_response"))
        self.assertEqual(self._stored(), (SHORT, "shorts_url"))

    def test_live_transitions_to_archive(self):
        video_format.record(self.item, LIVE, "player_response")
        video_format.record(self.item, ARCHIVE, "player_response")
        self.assertEqual(self._stored(), (ARCHIVE, "player_response"))
        video_format.record(self.item, LIVE, "player_response")
        self.assertEqual(self._stored(), (ARCHIVE, "player_response"))

    def test_empty_evidence_records_nothing(self):
        self.assertFalse(video_format.record(self.item, "", "player_response"))
        self.assertFalse(video_format.record(self.item, "unknown", "player_response"))
        self.assertEqual(self._stored(), ("", ""))


class RefreshGameTagFormatTests(TestCase):
    """Player-response evidence lands on the shared item, game or not."""

    def setUp(self):
        self.item = Item.objects.create(
            media_id="HQp_b8VHtgI",
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title="A video",
        )

    def _refresh(self, fmt, games=()):
        with patch(
            "app.services.youtube_game.fetch_watch_page",
            return_value=({"contents": []}, 600, fmt),
        ):
            return youtube_game.refresh_game_tag(self.item.pk)

    def test_non_game_video_is_classified(self):
        self._refresh(REGULAR)
        self.item.refresh_from_db()
        self.assertEqual(self.item.video_format, REGULAR)
        self.assertEqual(self.item.video_format_source, "player_response")

    def test_livestream_becomes_archive_on_recheck(self):
        self._refresh(LIVE)
        self._refresh(ARCHIVE)
        self.item.refresh_from_db()
        self.assertEqual(self.item.video_format, ARCHIVE)

    def test_incomplete_answer_does_not_erase(self):
        self._refresh(LIVE)
        self._refresh("")
        self.item.refresh_from_db()
        self.assertEqual(self.item.video_format, LIVE)

    def test_short_evidence_survives_a_regular_player_answer(self):
        video_format.record(self.item, SHORT, "shorts_url")
        self._refresh(REGULAR)
        self.item.refresh_from_db()
        self.assertEqual(self.item.video_format, SHORT)

    def test_player_response_for_another_video_says_nothing(self):
        html = (
            'var ytInitialPlayerResponse = {"videoDetails":'
            '{"videoId":"dQw4w9WgXcQ","isLive":true}};'
        )
        player = youtube_game._player_response(html, self.item.media_id)
        self.assertEqual(youtube_game._content_format(player), "")


class BackfillMigrationTests(TestCase):
    """Stored positive evidence migrates; ambiguous rows stay unclassified."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        self.user = get_user_model().objects.create_user(username="u", password="x")

    def _video_item(self, media_id, watch_url, tag_format=""):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title=media_id,
        )
        Video.objects.create(item=item, user=self.user, watch_url=watch_url)
        if tag_format:
            VideoGameTag.objects.create(
                item=item,
                status=VideoGameTag.Status.NOT_FOUND,
                content_format=tag_format,
                checked_at=timezone.now(),
            )
        return item

    def test_backfill_prefers_shorts_urls_then_player_classes(self):
        shorty = self._video_item(
            "vidAAAAAAAA", "https://www.youtube.com/shorts/vidAAAAAAAA",
        )
        conflicted = self._video_item(
            "vidBBBBBBBB", "https://www.youtube.com/shorts/vidBBBBBBBB",
            tag_format=REGULAR,
        )
        streamed = self._video_item(
            "vidCCCCCCCC", "https://www.youtube.com/watch?v=vidCCCCCCCC",
            tag_format=LIVE,
        )
        # A tag saved as resolved-but-unclassified mixes nothing in.
        plain = self._video_item(
            "vidDDDDDDDD", "https://www.youtube.com/watch?v=vidDDDDDDDD",
            tag_format="unknown",
        )

        migration = import_module("app.migrations.0244_item_video_format")
        migration.backfill_video_formats(
            apps, connection.schema_editor(atomic=False),
        )

        for item, fmt, source in (
            (shorty, SHORT, "shorts_url"),
            (conflicted, SHORT, "shorts_url"),
            (streamed, LIVE, "player_response"),
            (plain, "", ""),
        ):
            item.refresh_from_db()
            self.assertEqual(
                (item.video_format, item.video_format_source), (fmt, source),
                item.media_id,
            )


class FilterBarSectionTests(TestCase):
    """The web library's shared FilterBar gains the Format section."""

    def test_video_format_section_carries_options_and_state(self):
        from app.filter_bar import build_filter_bar_props

        context = {
            "media_type": "video",
            "filter_data": {
                "show_video_formats": True,
                "video_formats": [
                    {"value": "short", "label": "Short-form"},
                    {"value": "unknown", "label": "Unknown"},
                ],
                "sources": [],
                "genres": [],
            },
            "media_list_filter_state": {"video_format": "short"},
        }
        props = build_filter_bar_props(
            context, endpoint="/medialist/video", target="#items",
            form_id="filter-form", surface="library",
        )
        section = next(
            s for s in props["options"]["sections"] if s["key"] == "video_format"
        )
        self.assertEqual(section["label"], "Format")
        self.assertEqual(
            [o["value"] for o in section["options"]], ["short", "unknown"],
        )
        self.assertEqual(props["filters"]["fields"]["video_format"], "short")
