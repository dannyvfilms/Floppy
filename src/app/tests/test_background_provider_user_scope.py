"""Background work asked for by a person runs with that person's own keys (#2600)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings

from api.authentication import BearerAuthentication
from app import activity_builders, tasks, tasks_backdrops
from app.models import Item, MediaTypes, Sources
from app.providers import credentials, services
from events.calendar.other import process_other

NO_INSTANCE_IGDB = {"IGDB_ID": "", "IGDB_SECRET": ""}


@override_settings(**NO_INSTANCE_IGDB)
class BackgroundProviderUserScopeTests(TestCase):
    """A personal IGDB key has to reach the worker, where no request exists."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="g", password="x")
        credentials.set_user(
            "igdb", self.user, {"client_id": "my-id", "client_secret": "my-secret"}
        )
        # Nobody tracks this game: the reporter only opened its page.
        self.item = Item.objects.create(
            media_id="478",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="The Witcher 2",
            image="http://example.com/image.jpg",
        )

    def _configured_in_worker(self, seen):
        def fake(*args, **kwargs):
            seen.append(
                (credentials.active_user(), credentials.is_configured("igdb"))
            )
            return {}

        return fake

    def test_page_visit_queues_lengths_refresh_with_the_viewers_key(self):
        seen = []
        with (
            patch(
                "app.services.game_lengths.refresh_game_lengths",
                self._configured_in_worker(seen),
            ),
            patch.object(tasks.refresh_item_game_lengths, "delay") as delay,
            credentials.current_user_scope(self.user),
        ):
            activity_builders._queue_game_lengths_refresh(self.item)

        args, kwargs = delay.call_args
        with patch(
            "app.services.game_lengths.refresh_game_lengths",
            self._configured_in_worker(seen),
        ):
            tasks.refresh_item_game_lengths(*args, **kwargs)

        self.assertEqual(seen, [(self.user, True)])

    def test_backdrop_warm_uses_the_viewers_key(self):
        seen = []
        with patch(
            "app.backdrops.resolve_backdrop", self._configured_in_worker(seen)
        ):
            tasks_backdrops.warm_backdrops_task([{}], user_id=self.user.pk)

        self.assertEqual(seen, [(self.user, True)])

    def test_game_artwork_warm_uses_the_importers_key(self):
        seen = []
        with patch(
            "app.carousel.resolve_carousel_media", self._configured_in_worker(seen)
        ):
            tasks_backdrops.warm_game_artwork_task(["478"], user_id=self.user.pk)

        self.assertEqual(seen, [(self.user, True)])

    def test_release_date_check_uses_the_tracking_users_key(self):
        from app.models import Game

        Game.objects.create(item=self.item, user=self.user, status="Planning")
        seen = []

        def fake(*args):
            seen.append(credentials.active_user())
            raise services.ProviderAPIError(Sources.IGDB.value, None)

        with patch.object(services, "get_media_metadata", fake):
            process_other(self.item, [])

        self.assertEqual(seen, [self.user])

    def test_api_token_requests_publish_their_user(self):
        request = RequestFactory().get(
            "/", HTTP_AUTHORIZATION=f"Bearer {self.user.token}"
        )
        with credentials.current_user_scope(None):
            BearerAuthentication().authenticate(request)
            self.assertEqual(credentials.active_user(), self.user)

        self.assertIsNone(credentials.active_user())

    def test_publishing_outside_a_request_leaves_nobody_published(self):
        credentials.publish_user(self.user)

        self.assertIsNone(credentials.active_user_id())
