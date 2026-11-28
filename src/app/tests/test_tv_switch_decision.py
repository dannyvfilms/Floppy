"""Regression cases for the verified provider-switch decision and its write scope."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import (
    TV,
    Episode,
    EpisodeOrder,
    Item,
    ItemProviderLink,
    MetadataProviderPreference,
    PlaybackProgress,
    Season,
    Status,
)
from app.services.tv_switch_decision import prepare_switch, recheck_switch


class TvSwitchDecisionTests(TestCase):
    """Use real rows for all evidence and ownership except the external assertion."""

    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user("switch-decision-owner")
        cls.other = get_user_model().objects.create_user("switch-decision-other")
        cls.source = Item.objects.create(
            source="tmdb", media_type="tv", media_id="101", title="A"
        )
        cls.target = Item.objects.create(
            source="tvdb", media_type="tv", media_id="202", title="A"
        )
        TV.objects.create(user=cls.owner, item=cls.source, status=Status.PLANNING.value)

    def setUp(self):
        self.enterContext(
            patch("app.providers.tvdb.series_accepts_tmdb_id", return_value=True)
        )
        self.verified = self.enterContext(
            patch(
                "app.providers.tmdb.verified_tvdb_series_id",
                return_value="202",
            )
        )

    def prepare(self):
        """Use the same forward preparation as an owner-initiated transfer."""
        return prepare_switch(self.source, "tvdb", user_id=self.owner.pk)

    def test_typed_target_rejects_conflicting_series_and_media_types(self):
        decision = self.prepare()
        self.assertEqual(decision.reason, "")
        metadata = {"source": "tvdb", "media_id": "202", "media_type": "tv"}
        self.assertEqual(decision.validate_target_metadata(metadata), "")
        for changed in [
            {"source": "tmdb"},
            {"media_id": 101},
            {"media_type": "movie"},
            {"identity_media_type": "season"},
            {"library_media_type": "anime"},
            {"provider_external_ids": {"tmdb_id": "999"}},
        ]:
            with self.subTest(changed=changed):
                self.assertTrue(decision.validate_target_metadata(metadata | changed))

    def test_changed_evidence_revision_rejects_prepared_write_without_network(self):
        link = ItemProviderLink.objects.create(
            item=self.source,
            provider="tvdb",
            provider_media_type="tv",
            provider_media_id="202",
        )
        before = self.prepare()
        self.assertEqual(before.reason, "")
        self.assertEqual(recheck_switch(before), "")
        link.metadata = {"revision": "new"}
        link.save(update_fields=["metadata"])
        self.assertTrue(recheck_switch(before))
        self.verified.assert_called_once_with("101")
        self.assertEqual(self.prepare().reason, "")
        ItemProviderLink.objects.filter(pk=link.pk).update(provider_media_id="999")
        self.assertTrue(self.prepare().reason)

    def test_changed_pair_cannot_move_a_tracker_away_from_its_first_origin(self):
        origin = Item.objects.create(
            source="tvdb", media_type="tv", media_id="303", title="B"
        )
        before = self.prepare()
        TV.objects.filter(item=self.source, user=self.owner).update(
            provider_switch_origin=origin
        )
        self.assertTrue(recheck_switch(before))
        self.assertTrue(self.prepare().reason)

    def test_same_pair_can_switch_a_tracker_back_to_its_first_origin(self):
        TV.objects.filter(item=self.source, user=self.owner).update(
            provider_switch_origin=self.target
        )
        self.assertEqual(self.prepare().reason, "")

    def test_order_address_without_order_fk_cannot_escape_the_inventory(self):
        order = EpisodeOrder.objects.create(
            show=self.source,
            provider="tvdb",
            series_id="202",
            key="dvd",
            revision="v1",
        )
        before = self.prepare()
        self.assertEqual(before.reason, "")
        Item.objects.create(
            source="tvdb",
            media_type="episode",
            media_id=order.media_id,
            season_number=1,
            episode_number=1,
            title="A",
        )
        self.assertTrue(recheck_switch(before))
        self.assertTrue(self.prepare().reason)

    def test_destination_preferences_stay_owned_by_their_original_viewers(self):
        MetadataProviderPreference.objects.create(
            user=self.owner, item=self.source, language="en"
        )
        MetadataProviderPreference.objects.create(
            user=self.other, item=self.target, language="fr"
        )
        before = self.prepare()
        self.assertEqual(before.reason, "")
        MetadataProviderPreference.objects.create(
            user=self.owner, item=self.target, language="de"
        )
        self.assertTrue(recheck_switch(before))
        self.assertTrue(self.prepare().reason)

    def test_a_season_attached_to_the_moving_tracker_cannot_escape_by_its_owner(self):
        item = Item.objects.create(
            source="tmdb",
            media_id="101",
            media_type="season",
            season_number=1,
            title="S1",
        )
        Season.all_objects.bulk_create(
            [
                Season(
                    related_tv=TV.objects.get(user=self.owner, item=self.source),
                    user=self.other,
                    item=item,
                    status=Status.PLANNING.value,
                )
            ]
        )
        self.assertTrue(self.prepare().reason)

    def test_resume_only_owner_is_present_even_when_another_viewer_tracks_the_child(
        self,
    ):
        other_tv = TV.objects.create(
            user=self.other, item=self.source, status=Status.PLANNING.value
        )
        season_item = Item.objects.create(
            source="tmdb",
            media_type="season",
            media_id="101",
            season_number=1,
            title="S1",
        )
        season = Season.objects.create(
            user=self.other,
            related_tv=other_tv,
            item=season_item,
            status=Status.PLANNING.value,
        )
        episode_item = Item.objects.create(
            source="tmdb",
            media_type="episode",
            media_id="101",
            season_number=1,
            episode_number=1,
            title="A",
        )
        Episode.ratings.bulk_create([Episode(related_season=season, item=episode_item)])
        self.assertEqual(self.prepare().reason, "")
        PlaybackProgress.objects.create(
            user=self.owner, item=episode_item, position_seconds=150
        )
        self.assertTrue(self.prepare().reason)
