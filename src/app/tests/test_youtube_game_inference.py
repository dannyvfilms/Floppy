"""Series inference for untagged YouTube videos, and the primary-video extraction."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from app.models import (
    Item,
    ItemTag,
    MediaTypes,
    Sources,
    Video,
    VideoGameLink,
    VideoGameTag,
    VideoPlay,
)
from app.services import youtube_game, youtube_game_watch
from app.services import youtube_game_inference as inference
from app.tests.test_youtube_game import MINECRAFT, _page

CHANNEL = "Grian"


class SeriesKeyTests(SimpleTestCase):
    def test_episode_numbering_season_markers_and_case_do_not_matter(self):
        keys = {
            inference.series_key("Hermitcraft S9 E13: Building Big"),
            inference.series_key("HERMITCRAFT 9 - Episode 42 | The Shop"),
            inference.series_key("Hermitcraft Season 10 Ep. 1"),
            inference.series_key("Hermitcraft #7"),
        }
        self.assertEqual(keys, {"hermitcraft"})

    def test_a_title_without_an_episode_marker_has_no_series(self):
        self.assertIsNone(inference.series_key("I built a castle in Minecraft"))

    def test_generic_words_alone_are_not_a_series(self):
        self.assertIsNone(inference.series_key("Let's Play Part 12"))
        self.assertIsNone(inference.series_key("Gameplay Episode 3"))


class PrimaryVideoExtractionTests(SimpleTestCase):
    def test_a_game_in_the_related_videos_column_is_not_this_videos_game(self):
        data = {
            "contents": _page(),
            "secondaryResults": _page(MINECRAFT),
        }
        self.assertEqual(youtube_game.extract_games(data), [])

    def test_every_game_the_primary_panel_lists_is_kept_once(self):
        other = ("Terraria", "2011", "UCterraria")
        games = youtube_game.extract_games(_page(MINECRAFT, other, MINECRAFT))
        self.assertEqual([g["title"] for g in games], ["Minecraft", "Terraria"])


class InferenceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("viewer", password="x")
        self.game = Item.objects.create(
            media_id="121",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Minecraft",
        )

    def _episode(self, number, *, game=True, status=None, signals=None, channel=CHANNEL):
        item = Item.objects.create(
            media_id=f"vid{number:08d}",
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title=f"Hermitcraft S9 E{number}: Something {number}",
        )
        found = game if status is None else status == "found"
        VideoGameTag.objects.create(
            item=item,
            status=VideoGameTag.Status.FOUND if found else VideoGameTag.Status.NOT_FOUND,
            game_title="Minecraft" if found else "",
            game_id=MINECRAFT[2] if found else "",
            release_year="2009" if found else "",
            game_signals=signals if signals is not None else (
                [{"title": "Minecraft", "game_id": MINECRAFT[2], "year": "2009"}]
                if found
                else []
            ),
            checked_at=timezone.now(),
        )
        return Video.objects.create(user=self.user, item=item, channel=channel)

    def _run(self, target):
        return inference.infer_for_item(target.item)

    def test_untagged_episode_follows_consistently_tagged_neighbours(self):
        for n in (1, 2, 3):
            self._episode(n)
        target = self._episode(4, game=False)

        self._run(target)

        link = VideoGameLink.objects.get(video=target)
        self.assertEqual(link.game_item, self.game)
        self.assertEqual(link.source, VideoGameLink.Source.INFERRED)
        self.assertEqual(link.evidence_count, 3)

    def test_two_neighbours_are_not_enough(self):
        for n in (1, 2):
            self._episode(n)
        target = self._episode(4, game=False)

        self._run(target)

        self.assertFalse(VideoGameLink.objects.filter(video=target).exists())

    def test_replays_of_one_video_do_not_add_evidence(self):
        first = self._episode(1)
        first.item.video_game_tag.save()
        target = self._episode(4, game=False)

        self._run(target)

        self.assertFalse(VideoGameLink.objects.exists())

    def test_a_conflicting_neighbour_blocks_the_match(self):
        for n in (1, 2, 3):
            self._episode(n)
        odd = self._episode(5)
        VideoGameTag.objects.filter(item=odd.item).update(
            game_title="Terraria", game_id="UCterraria"
        )
        VideoGameTag.objects.filter(item=self._episode(6).item).update(
            game_title="Terraria", game_id="UCterraria"
        )
        target = self._episode(7, game=False)

        self._run(target)

        self.assertFalse(VideoGameLink.objects.filter(video=target).exists())

    def test_a_neighbour_with_two_listed_games_is_not_evidence(self):
        two = [
            {"title": "Minecraft", "game_id": MINECRAFT[2], "year": "2009"},
            {"title": "Terraria", "game_id": "UCterraria", "year": "2011"},
        ]
        for n in (1, 2):
            self._episode(n)
        self._episode(3, signals=two)
        target = self._episode(4, game=False)

        self._run(target)

        self.assertFalse(VideoGameLink.objects.filter(video=target).exists())

    def test_another_channel_is_not_the_series(self):
        for n in (1, 2, 3):
            self._episode(n, channel="Someone Else")
        target = self._episode(4, game=False)

        self._run(target)

        self.assertFalse(VideoGameLink.objects.filter(video=target).exists())

    def test_a_manual_link_and_an_unlink_are_never_overridden(self):
        for n in (1, 2, 3):
            self._episode(n)
        unlinked = self._episode(4, game=False)
        VideoGameLink.objects.create(video=unlinked, game_item=None)
        relinked = self._episode(5, game=False)
        other = Item.objects.create(
            media_id="9", source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value, title="Terraria",
        )
        VideoGameLink.objects.create(video=relinked, game_item=other)

        self._run(unlinked)

        self.assertIsNone(VideoGameLink.objects.get(video=unlinked).game_item)
        self.assertEqual(VideoGameLink.objects.get(video=relinked).game_item, other)

    def test_a_corrected_neighbour_is_not_evidence(self):
        for n in (1, 2, 3):
            self._episode(n)
        VideoGameLink.objects.create(
            video=Video.objects.get(item__media_id="vid00000003"), game_item=None
        )
        target = self._episode(4, game=False)

        self._run(target)

        self.assertFalse(VideoGameLink.objects.filter(video=target).exists())

    def test_inferred_links_are_never_evidence_for_more_inference(self):
        for n in (1, 2):
            self._episode(n)
        third = self._episode(3, game=False)
        VideoGameLink.objects.create(
            video=third, game_item=self.game, source=VideoGameLink.Source.INFERRED
        )
        target = self._episode(4, game=False)

        self._run(target)

        self.assertFalse(VideoGameLink.objects.filter(video=target).exists())
        self.assertFalse(VideoGameLink.objects.filter(video=third).exists())

    def test_an_untracked_game_is_not_created_and_nothing_links(self):
        self.game.delete()
        for n in (1, 2, 3):
            self._episode(n)
        target = self._episode(4, game=False)

        self._run(target)

        self.assertFalse(VideoGameLink.objects.exists())
        self.assertFalse(Item.objects.filter(media_type=MediaTypes.GAME.value).exists())

    def test_inference_does_not_touch_user_tags(self):
        for n in (1, 2, 3):
            self._episode(n)
        target = self._episode(4, game=False)

        self._run(target)

        self.assertFalse(ItemTag.objects.exists())

    def test_rerunning_is_idempotent(self):
        for n in (1, 2, 3):
            self._episode(n)
        target = self._episode(4, game=False)

        self._run(target)
        self.assertEqual(self._run(target), 0)
        self.assertEqual(VideoGameLink.objects.count(), 1)


class AssociatedFranchiseTests(InferenceTests):
    """Videos carry their game's franchise to Media Story, never its playtime."""

    def setUp(self):
        super().setUp()
        self.game.provider_franchise_ids = [{"id": "1", "name": "Minecraft"}]
        self.game.save()

    def test_explicit_tag_and_inferred_link_both_name_the_franchise(self):
        explicit = self._episode(1)
        for n in (2, 3):
            self._episode(n)
        target = self._episode(4, game=False)
        self._run(target)

        names = inference.associated_game_franchises(
            self.user.pk, [explicit.item_id, target.item_id]
        )

        self.assertEqual(names[explicit.item_id], ["Minecraft"])
        self.assertEqual(names[target.item_id], ["Minecraft"])

    def test_an_unlinked_video_has_no_game_even_when_tagged(self):
        video = self._episode(1)
        VideoGameLink.objects.create(video=video, game_item=None)

        self.assertEqual(
            inference.associated_game_franchises(self.user.pk, [video.item_id]), {}
        )

    def test_a_game_without_a_franchise_uses_its_title(self):
        self.game.provider_franchise_ids = []
        self.game.save()
        video = self._episode(1)

        self.assertEqual(
            inference.associated_game_franchises(self.user.pk, [video.item_id]),
            {video.item_id: ["Minecraft"]},
        )


class VideoPlaybackReaderTests(TestCase):
    def test_plays_are_classified_by_how_their_time_was_recorded(self):
        from app.statistics_trends import _read_video_playback

        user = get_user_model().objects.create_user("v", password="x")
        item = Item.objects.create(
            media_id="abcdefghijk", source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value, title="T",
        )
        video = Video.objects.create(user=user, item=item)
        now = timezone.now()
        for number, fields in enumerate(
            (
                {"observed_seconds": 600},
                {"progress": 300},
                {"progress": 0, "duration_evidence": ["runtime"]},
            )
        ):
            VideoPlay.objects.create(
                video=video, external_id=f"youtube:x:{number}", end_date=now,
                **{"progress": 0, **fields},
            )

        self.assertEqual(
            _read_video_playback(user.pk, [item.pk]),
            {item.pk: {"observed": 1, "reported": 1, "estimated": 1}},
        )


class SeriesDiscoveryTests(InferenceTests):
    """Opening a game looks up series episodes whose title never names it (#2186)."""

    def _unchecked(self, title, number, *, channel=CHANNEL, user=None):
        item = Item.objects.create(
            media_id=f"new{number:08d}",
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title=title,
        )
        return Video.objects.create(
            user=user or self.user, item=item, channel=channel
        )

    def _candidates(self):
        return youtube_game_watch.game_backfill_candidates(self.user.pk, self.game)

    def test_unchecked_episodes_of_a_tagged_series_are_candidates(self):
        self._episode(1)
        target = self._unchecked("Hermitcraft 10: Episode 1", 1)

        self.assertEqual(self._candidates(), [target.item_id])
        # Found for checking only: one tagged episode assigns nothing.
        self.assertFalse(VideoGameLink.objects.exists())

    def test_unrelated_uploads_are_not_candidates(self):
        self._episode(1)
        self._unchecked("I tried a new keyboard", 1)
        self._unchecked("Cities Skylines Episode 4", 2)
        self._unchecked("Hermitcraft Episode 4", 3, channel="Someone Else")
        stranger = get_user_model().objects.create_user("other", password="x")
        self._unchecked("Hermitcraft Episode 5", 4, user=stranger)

        self.assertEqual(self._candidates(), [])

    def test_a_series_the_viewer_unlinked_is_not_a_lead(self):
        seed = self._episode(1)
        VideoGameLink.objects.create(video=seed, game_item=None)
        self._unchecked("Hermitcraft Episode 4", 1)

        self.assertEqual(self._candidates(), [])

    def test_opening_the_game_checks_the_series_and_links_it(self):
        from app.tasks_youtube_game import backfill_youtube_game_detail

        for n in (1, 2, 3):
            self._episode(n)
        target = self._unchecked("Hermitcraft 10: Episode 1", 1)
        key = youtube_game_watch._game_backfill_key(self.user.pk, self.game.pk)
        cache.set(key, "token")

        with (
            patch.object(
                youtube_game, "fetch_watch_page", return_value=({}, 600)
            ) as fetch,
            patch.object(backfill_youtube_game_detail, "apply_async") as again,
        ):
            backfill_youtube_game_detail(self.user.pk, self.game.pk, "token")

        self.assertEqual([c.args[0] for c in fetch.call_args_list], ["new00000001"])
        self.assertEqual(
            VideoGameLink.objects.get(video=target).source,
            VideoGameLink.Source.INFERRED,
        )
        # Something new was learned, so candidates are worked out once more.
        again.assert_called_once()

    def test_a_large_channel_is_matched_on_the_whole_series(self):
        uploads = Item.objects.bulk_create(
            Item(
                media_id=f"up{n:09d}", source=Sources.YOUTUBE.value,
                media_type=MediaTypes.VIDEO.value, title=f"Upload {n}",
            )
            for n in range(505)
        )
        Video.objects.bulk_create(
            Video(user=self.user, item=item, channel=CHANNEL) for item in uploads
        )
        for n in (1, 2, 3):
            self._episode(n)
        target = self._episode(4, game=False)

        self._run(target)

        self.assertTrue(VideoGameLink.objects.filter(video=target).exists())
