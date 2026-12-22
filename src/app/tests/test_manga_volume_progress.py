"""Volume progress is independent of chapter progress on a manga entry."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.models import Item, Manga, MediaTypes, Sources, Status


class MangaVolumeProgressTests(TestCase):
    """A volume-only edit is activity, not a chapter change or a new reread."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="manga-volumes",
            password="12345",
        )
        self.item = Item.objects.create(
            media_id="volume-model-1",
            source=Sources.MAL.value,
            media_type=MediaTypes.MANGA.value,
            title="Berserk",
        )
        self.manga = Manga.objects.create(
            item=self.item,
            user=self.user,
            progress=10,
            progress_volumes=2,
            status=Status.IN_PROGRESS.value,
        )

    def test_volume_only_edit_moves_activity_without_touching_chapters(self):
        old_activity = timezone.now() - timedelta(days=5)
        Manga.objects.filter(pk=self.manga.pk).update(progressed_at=old_activity)
        self.manga.refresh_from_db()

        self.manga.progress_volumes = 3
        self.manga.save(update_fields=["progress_volumes"])

        self.manga.refresh_from_db()
        self.assertEqual(self.manga.progress, 10)
        self.assertEqual(self.manga.progress_volumes, 3)
        self.assertGreater(self.manga.progressed_at, old_activity)
        self.assertIsNone(self.manga.end_date)
        self.assertEqual(
            Manga.objects.filter(user=self.user, item=self.item).count(),
            1,
        )

    def test_chapter_edit_keeps_the_volume_count(self):
        self.manga.progress = 11
        self.manga.save(update_fields=["progress"])

        self.manga.refresh_from_db()
        self.assertEqual((self.manga.progress, self.manga.progress_volumes), (11, 2))

    def test_null_volumes_remain_unknown(self):
        self.manga.progress_volumes = None
        self.manga.save(update_fields=["progress_volumes"])

        self.manga.refresh_from_db()
        self.assertIsNone(self.manga.progress_volumes)
