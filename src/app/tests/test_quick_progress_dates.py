"""A quick increase records the viewer's day, not the server's (#2510)."""

import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app.models import Anime, Item, Manga, MediaTypes, Sources, Status
from app.quick_dates import quick_progress_time

# 23:30 UTC on 31 January is already 1 February in Berlin (UTC+1).
PRESS = datetime.datetime(2026, 1, 31, 23, 30, 45, tzinfo=datetime.UTC)
BERLIN = "Europe/Berlin"


def utc(*parts):
    """Return an aware UTC time."""
    return datetime.datetime(*parts, tzinfo=datetime.UTC)


@override_settings(TIME_ZONE="UTC", TRACK_TIME=True)
class QuickProgressTimeTests(TestCase):
    """The time matches what each edit form would store."""

    def setUp(self):
        """Press at a moment where the two days differ."""
        self.enterContext(patch("django.utils.timezone.now", return_value=PRESS))
        self.enterContext(timezone.override("UTC"))

    def test_browser_keeps_its_wall_clock(self):
        """The browser form stores local wall clock as server time."""
        self.assertEqual(
            quick_progress_time(BERLIN, keep_instant=False),
            utc(2026, 2, 1, 0, 30),
        )

    def test_app_keeps_the_instant(self):
        """The app forms send a true instant."""
        self.assertEqual(quick_progress_time(BERLIN, keep_instant=True), PRESS)

    @override_settings(TRACK_TIME=False)
    def test_date_only_records_the_local_day(self):
        """Without time tracking both forms store the viewer's date."""
        for keep_instant in (True, False):
            self.assertEqual(
                quick_progress_time(BERLIN, keep_instant=keep_instant),
                utc(2026, 2, 1),
            )

    def test_unusable_zone_records_now(self):
        """Older clients and junk values keep working."""
        for zone in (None, "", "Mars/Olympus", "../etc", "x" * 500, 3):
            self.assertEqual(quick_progress_time(zone, keep_instant=False), PRESS)


@override_settings(TIME_ZONE="UTC", TRACK_TIME=True)
class QuickIncreaseViewTests(TestCase):
    """The web button passes the browser's zone through."""

    def setUp(self):
        """Sign in and press at a moment where the two days differ."""
        self.enterContext(patch("django.utils.timezone.now", return_value=PRESS))
        self.enterContext(
            patch(
                "app.models.providers.services.get_media_metadata",
                return_value={"max_progress": 2},
            ),
        )
        self.user = get_user_model().objects.create_user(
            username="reader", password="12345",
        )
        self.client.force_login(self.user)

    def _track(self, model, media_type, progress):
        item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=media_type,
            title="Test",
        )
        return model.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=progress,
        )

    def _press(self, media, media_type):
        self.client.post(
            reverse("progress_edit", args=[media_type, media.id]),
            {"operation": "increase"},
            headers={"x-timezone": BERLIN},
        )
        media.refresh_from_db()

    def test_finishing_records_the_local_day(self):
        """The end date is the viewer's, and an old start is not invented."""
        media = self._track(Manga, MediaTypes.MANGA.value, 1)
        self._press(media, MediaTypes.MANGA.value)
        self.assertEqual(media.status, Status.COMPLETED.value)
        self.assertEqual(media.end_date, utc(2026, 2, 1, 0, 30))
        self.assertIsNone(media.start_date)

    def test_first_press_records_the_local_start(self):
        """Anime uses the generic step and records a start too."""
        media = self._track(Anime, MediaTypes.ANIME.value, 0)
        self._press(media, MediaTypes.ANIME.value)
        self.assertEqual(media.start_date, utc(2026, 2, 1, 0, 30))
        self.assertIsNone(media.end_date)
