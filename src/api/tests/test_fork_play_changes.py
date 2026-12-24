"""A play's own edits move its entry's updated_at and library activity (#2518)."""

from datetime import timedelta
from http import HTTPStatus as HTTP  # noqa: N814

from django.utils import timezone

from app.models import (
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    Sources,
    Status,
    Video,
    VideoPlay,
)

from .base import FloppyApiTestCase


class MoviePlayChangeTests(FloppyApiTestCase):
    """Incremental sync sees movie play changes."""

    def setUp(self):
        super().setUp()
        self.movie = Movie.objects.filter(user=self.user1).first()
        self.older = timezone.now().replace(microsecond=0) - timedelta(days=30)
        self.play = MoviePlay.objects.create(movie=self.movie, end_date=self.older)
        Movie.objects.filter(pk=self.movie.pk).update(end_date=self.older)
        self._age()

    def _age(self):
        Movie.objects.filter(user=self.user1).update(
            updated_at=timezone.now() - timedelta(days=10),
        )

    def _activity(self):
        return self.call_api(
            "get", "api_library_activity", headers=self.auth_headers,
        ).json()["last_activity"]

    def _updated_at(self):
        self.movie.refresh_from_db()
        return self.movie.updated_at

    def _patch(self, when):
        item = self.movie.item
        return self.call_api(
            "patch",
            "api_media_consumption_entry_detail",
            args=("movie", item.source, item.media_id, self.play.pk),
            params={"record_type": "movie_play"},
            payload={"end_date": when.isoformat()},
            headers=self.auth_headers,
        )

    def test_api_date_edit_moves_stamp_activity_and_watched_date(self):
        """The reported PATCH moves updated_at, activity and the movie's date."""
        before_stamp, before_activity = self._updated_at(), self._activity()
        when = self.older - timedelta(days=5)

        self.assertEqual(self._patch(when).status_code, HTTP.OK)

        self.assertGreater(self._updated_at(), before_stamp)
        self.assertGreater(self._activity(), before_activity)
        self.assertEqual(self.movie.end_date, when)

    def test_editing_an_older_play_keeps_the_latest_date(self):
        """The movie's watched date stays the newest play's."""
        latest = self.older + timedelta(days=2)
        MoviePlay.objects.create(movie=self.movie, end_date=latest)
        self._age()
        before = self._updated_at()

        self.assertEqual(self._patch(self.older - timedelta(days=1)).status_code, HTTP.OK)

        self.assertGreater(self._updated_at(), before)
        self.assertEqual(self.movie.end_date, latest)

    def test_direct_play_save_and_delete_move_the_stamp(self):
        """Writers that only touch the play row (merges, cleanups) count too."""
        before = self._updated_at()
        self.play.end_date = self.older - timedelta(days=1)
        self.play.save(update_fields=["end_date"])
        self.assertGreater(self._updated_at(), before)

        self._age()
        before = self._updated_at()
        MoviePlay.objects.filter(pk=self.play.pk).delete()
        self.assertGreater(self._updated_at(), before)


class VideoPlayChangeTests(FloppyApiTestCase):
    """The same holds for video plays."""

    def test_play_date_correction_moves_the_stamp(self):
        """A play-only correction (as an import makes) moves the video."""
        item = Item.objects.create(
            media_id="v1",
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title="A video",
            image="http://example.com/v.jpg",
        )
        video = Video.objects.create(
            item=item, user=self.user1, status=Status.COMPLETED.value,
        )
        play = VideoPlay.objects.create(
            video=video, external_id="youtube:v1:1", end_date=timezone.now(),
        )
        past = timezone.now() - timedelta(days=10)
        Video.objects.filter(pk=video.pk).update(updated_at=past)

        play.end_date = timezone.now() - timedelta(days=2)
        play.save(update_fields=["end_date"])

        video.refresh_from_db()
        self.assertGreater(video.updated_at, past)
