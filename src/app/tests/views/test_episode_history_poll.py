from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import Episode, Item, MediaTypes, Season, Sources, Status
from app.services.floppy_identity import identity_for_item, set_relationship


class EpisodeHistoryPollTests(TestCase):
    """Test the season-page poller that catches up on webhook/scrobble writes."""

    def setUp(self):
        """Create a user and log in, plus a tracked season with one episode."""
        # Row ids repeat between tests, so a remembered removal would leak.
        cache.clear()
        self.addCleanup(cache.clear)
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        self.season = Season.objects.create(
            item=Item.objects.create(
                media_id="1668",
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                season_number=1,
            ),
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self.episode_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
        )

    def test_recently_created_episode_history_is_oob_swapped(self):
        """A history row written outside episode_save (e.g. by a webhook) shows up."""
        Episode.objects.create(item=self.episode_item, related_season=self.season)

        response = self.client.get(
            reverse("episode_history_poll", args=[self.season.id]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'id="episode-history-{self.episode_item.id}"',
            html=False,
        )
        self.assertContains(
            response,
            f'id="episode-track-button-{self.episode_item.id}"',
            html=False,
        )
        self.assertContains(
            response,
            f'id="episode-track-button-{self.episode_item.id}-list"',
            html=False,
        )
        self.assertContains(response, 'hx-swap-oob="true"', html=False)
        self.assertContains(response, "season-progress-mobile-", html=False)
        self.assertContains(response, "season-progress-desktop-", html=False)

    def test_linked_row_displays_the_latest_owned_play_and_keeps_its_physical_editor(
        self,
    ):
        peer_season_item = Item.objects.create(
            media_id="88",
            source="tvdb",
            media_type="season",
            season_number=1,
        )
        peer_season = Season.objects.create(
            item=peer_season_item, user=self.user, status="In progress"
        )
        peer = Item.objects.create(
            media_id="88",
            source="tvdb",
            media_type="episode",
            season_number=1,
            episode_number=1,
        )
        now = timezone.now()
        physical = Episode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            end_date=now - timedelta(days=1),
        )
        Episode.objects.create(item=peer, related_season=peer_season, end_date=now)
        latest = Episode.objects.create(
            item=peer,
            related_season=peer_season,
            start_date=now - timedelta(hours=1),
            end_date=now,
            notes="My private note",
        )
        set_relationship(
            self.user,
            identity_for_item(self.episode_item),
            identity_for_item(peer),
            "link",
        )
        other = get_user_model().objects.create_user(username="other")
        other_season = Season.objects.create(
            item=peer_season_item, user=other, status="In progress"
        )
        Episode.objects.create(
            item=peer, related_season=other_season, end_date=now + timedelta(days=1)
        )
        response = self.client.get(
            reverse("episode_history_poll", args=[self.season.pk])
        )
        self.assertContains(response, "3\N{MULTIPLICATION SIGN} watched")
        self.assertContains(response, "Started:")
        self.assertContains(response, "You wrote a note")
        self.assertNotContains(response, "My private note")
        self.assertContains(response, f'"instance_id": "{physical.pk}"')
        self.assertNotContains(response, f'"instance_id": "{latest.pk}"')

    def test_stale_history_is_not_included(self):
        """History outside the lookback window shouldn't be re-sent every poll."""
        old_entry = Episode.objects.create(
            item=self.episode_item,
            related_season=self.season,
        )
        old_entry.created_at = timezone.now() - timedelta(minutes=5)
        old_entry.save(update_fields=["created_at"])

        response = self.client.get(
            reverse("episode_history_poll", args=[self.season.id]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(
            response,
            f'id="episode-history-{self.episode_item.id}"',
            html=False,
        )
        self.assertContains(response, "season-progress-mobile-", html=False)

    def test_other_users_season_is_not_accessible(self):
        """The poll endpoint is scoped to the requesting user's own season."""
        other_credentials = {"username": "other", "password": "12345"}
        other_user = get_user_model().objects.create_user(**other_credentials)
        other_season = Season.objects.create(
            item=Item.objects.create(
                media_id="9999",
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                season_number=1,
            ),
            user=other_user,
            status=Status.IN_PROGRESS.value,
        )

        response = self.client.get(
            reverse("episode_history_poll", args=[other_season.id]),
        )

        self.assertEqual(response.status_code, 404)

    def test_polled_status_pill_is_marked_so_an_open_dialog_is_kept(self):
        """The poll's pill refresh is flagged; the page skips it while the dialog is open."""
        response = self.client.get(
            reverse("episode_history_poll", args=[self.season.id]),
        )

        self.assertContains(response, "data-track-action-root", html=False)
        self.assertContains(response, "data-polled", html=False)

    def test_gap_widens_lookback_for_hidden_tab_catch_up(self):
        """A play older than the default lookback is caught when `gap` covers it."""
        episode = Episode.objects.create(
            item=self.episode_item,
            related_season=self.season,
        )
        Episode.objects.filter(pk=episode.pk).update(
            created_at=timezone.now() - timedelta(minutes=10),
        )
        url = reverse("episode_history_poll", args=[self.season.id])
        marker = f'id="episode-history-{self.episode_item.id}"'

        self.assertNotContains(self.client.get(url), marker)
        self.assertNotContains(self.client.get(url, {"gap": "junk"}), marker)
        self.assertContains(self.client.get(url, {"gap": "600"}), marker)

    def test_score_change_is_polled_with_rating_oob(self):
        """A rating written through the API stamps scored_at and swaps the button."""
        from app.services.episode_scores import set_episode_score

        entry = Episode.objects.create(item=self.episode_item, related_season=self.season)
        Episode.objects.filter(pk=entry.pk).update(
            created_at=timezone.now() - timedelta(minutes=5)
        )
        set_episode_score(Episode.objects.filter(pk=entry.pk), 8, self.user.id)

        response = self.client.get(
            reverse("episode_history_poll", args=[self.season.id]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'id="episode-card-rating-{self.season.id}-1-title"',
            html=False,
        )
        self.assertContains(
            response,
            f'id="episode-card-rating-{self.season.id}-1-overlay"',
            html=False,
        )

    def test_stale_score_change_is_not_included(self):
        """A score change outside the lookback window stays silent."""
        entry = Episode.objects.create(item=self.episode_item, related_season=self.season)
        old = timezone.now() - timedelta(minutes=5)
        Episode.objects.filter(pk=entry.pk).update(created_at=old, scored_at=old)

        response = self.client.get(
            reverse("episode_history_poll", args=[self.season.id]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(
            response,
            f'id="episode-card-rating-{self.season.id}-1-title"',
            html=False,
        )
