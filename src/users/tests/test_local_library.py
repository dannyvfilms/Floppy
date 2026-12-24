from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from app.models.item import Item


class SeedLocalLibraryCommandTests(TestCase):
    """The sample library must never reach a real server."""

    def _seeded_items(self):
        return Item.objects.filter(media_id__startswith="tile-seed-")

    @override_settings(DEBUG=False)
    def test_refuses_without_debug_and_writes_nothing(self):
        with self.assertRaises(CommandError):
            call_command("seed_local_library", stdout=StringIO())

        self.assertFalse(get_user_model().objects.filter(username="sample").exists())
        self.assertFalse(self._seeded_items().exists())

    @override_settings(DEBUG=True)
    def test_running_twice_does_not_duplicate(self):
        call_command("seed_local_library", stdout=StringIO())
        first = self._seeded_items().count()
        call_command("seed_local_library", stdout=StringIO())

        self.assertGreater(first, 0)
        self.assertEqual(self._seeded_items().count(), first)

    @override_settings(DEBUG=True)
    def test_leaves_card_subtitles_at_their_defaults(self):
        call_command("seed_local_library", stdout=StringIO())

        user = get_user_model().objects.get(username="sample")
        self.assertFalse(user.card_metadata)
