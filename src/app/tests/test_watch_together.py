"""Logging an entry with someone else, and what lands in their library."""

from datetime import timedelta
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.library_query.filters import TypeContext, _tag_q
from app.models import (
    TV,
    Episode,
    Game,
    Item,
    MediaTypes,
    Movie,
    Season,
    SharedWatch,
    Sources,
    Status,
    TrustedWatcher,
    Video,
)
from app.services import watch_together


class WatchTogetherTests(TestCase):
    """Alex logs, Sam receives."""

    def setUp(self):
        """Create two people, a movie and a finished entry of it."""
        users = get_user_model().objects
        self.alex = users.create_user(username="alex", password="x")
        self.sam = users.create_user(username="sam", password="x")
        self.item = Item.objects.create(
            media_id="10", source=Sources.MANUAL.value, media_type=MediaTypes.MOVIE.value,
            title="Heat", image="none.jpg",
        )
        self.end = timezone.now() - timedelta(hours=1)
        self.entry = Movie.objects.create(
            user=self.alex, item=self.item, status=Status.COMPLETED.value, score=4,
            notes="private thoughts", end_date=self.end, start_date=self.end - timedelta(hours=2),
        )
        self.client.force_login(self.sam)

    def share(self, entry=None, people=None):
        """Share as Alex and return Sam's invitation."""
        watch_together.share_entry(
            self.alex, entry or self.entry, {self.sam.pk} if people is None else people
        )
        return SharedWatch.objects.filter(sender=self.alex, recipient=self.sam).first()

    def answer(self, share, **body):
        """Answer as Sam, through the API."""
        return self.client.post(
            reverse("api_watch_invitation", args=[share.pk]), body, content_type="application/json"
        )

    def test_nothing_is_added_before_the_answer(self):
        """An invitation waits; it does not touch the library."""
        self.share()
        self.assertFalse(Movie.objects.filter(user=self.sam).exists())
        payload = self.client.get(reverse("api_watch_together")).json()
        self.assertEqual([row["from"] for row in payload["results"]], ["alex"])

    def test_accept_copies_dates_but_never_score_or_notes(self):
        """The copy says what happened, not what Alex thought of it."""
        self.assertEqual(self.answer(self.share(), accept=True).status_code, 204)
        copy = Movie.objects.get(user=self.sam)
        self.assertEqual((copy.status, copy.end_date), (Status.COMPLETED.value, self.end))
        self.assertIsNone(copy.score)
        self.assertFalse(copy.notes)

    def test_decline_adds_nothing(self):
        """A no leaves the library alone and clears the prompt."""
        self.answer(self.share(), accept=False)
        self.assertFalse(Movie.objects.filter(user=self.sam).exists())
        self.assertEqual(self.client.get(reverse("api_watch_together")).json()["results"], [])

    def test_always_accepts_the_next_one_without_asking(self):
        """After "always", the next watch is copied on its own."""
        self.answer(self.share(), accept=True, always=True)
        other = Item.objects.create(
            media_id="11", source=Sources.MANUAL.value, media_type=MediaTypes.MOVIE.value,
            title="Ronin", image="none.jpg",
        )
        entry = Movie.objects.create(user=self.alex, item=other, status=Status.COMPLETED.value)
        with self.captureOnCommitCallbacks(execute=True):
            self.share(entry)
        self.assertTrue(Movie.objects.filter(user=self.sam, item=other).exists())
        self.client.delete(reverse("api_watch_trusted", args=[self.alex.pk]))
        self.assertFalse(TrustedWatcher.objects.exists())

    def test_both_logging_the_same_evening_is_one_play(self):
        """Sam already logged it an hour later, so nothing is added."""
        Movie.objects.create(
            user=self.sam, item=self.item, status=Status.COMPLETED.value,
            end_date=self.end + timedelta(hours=1),
        )
        self.answer(self.share(), accept=True)
        self.assertEqual(Movie.objects.filter(user=self.sam).count(), 1)

    def test_planned_entry_is_finished_not_duplicated(self):
        """A planned title becomes the finished one."""
        Movie.objects.create(user=self.sam, item=self.item, status=Status.PLANNING.value, notes="mine")
        self.answer(self.share(), accept=True)
        entry = Movie.objects.get(user=self.sam)
        self.assertEqual((entry.status, entry.notes), (Status.COMPLETED.value, "mine"))

    def test_in_progress_never_reopens_a_finished_entry(self):
        """Alex starting a game says nothing about Sam's finished one."""
        item = Item.objects.create(
            media_id="12", source=Sources.MANUAL.value, media_type=MediaTypes.GAME.value,
            title="Portal", image="none.jpg",
        )
        Game.objects.create(user=self.sam, item=item, status=Status.COMPLETED.value)
        with patch("app.models.media.providers.services.get_media_metadata", return_value={"max_progress": None}):
            entry = Game.objects.create(user=self.alex, item=item, status=Status.IN_PROGRESS.value)
            self.answer(self.share(entry), accept=True)
        self.assertEqual(Game.objects.get(user=self.sam).status, Status.COMPLETED.value)

    def test_removing_someone_keeps_their_copy(self):
        """Once accepted, the copy belongs to Sam."""
        self.answer(self.share(), accept=True)
        self.share(people=set())
        self.assertFalse(SharedWatch.objects.exists())
        self.assertTrue(Movie.objects.filter(user=self.sam).exists())

    def test_only_the_recipient_can_answer(self):
        """Another account cannot accept on Sam's behalf."""
        share = self.share()
        self.client.force_login(self.alex)
        self.assertEqual(self.answer(share, accept=True).status_code, 404)

    def test_an_invitation_is_a_media_card(self):
        """Home shows the title's card with who watched it and when, and no other actions."""
        self.share()
        self.client.force_login(self.sam)
        card = self.client.get(reverse("api_watch_together")).json()["results"][0]["card"]
        self.assertEqual(card["title"], "Heat")
        self.assertTrue(card["href"])
        # One subtitle line (C-MEDIA-CARD).
        self.assertEqual(len(card["lines"]), 1)
        text = card["lines"][0]["parts"][0]["text"]
        self.assertTrue(text.startswith("alex, "))
        self.assertIn(str(timezone.localtime(self.end).day), text)
        self.assertIsNone(card["actions"])
        self.assertFalse(card["ratingEditable"])

    def test_the_card_names_the_year_only_when_it_is_not_this_one(self):
        """The subtitle stays short, and an entry without a date still says who."""
        share = self.share()
        self.client.force_login(self.sam)
        now = timezone.localtime()
        old = now.replace(year=now.year - 2, month=3, day=5)
        for date, expected in (
            (now.replace(month=1, day=1), "alex, Jan\N{NO-BREAK SPACE}1"),
            (old, str(old.year)),
            (None, "alex"),
        ):
            with self.subTest(expected=expected):
                SharedWatch.objects.filter(pk=share.pk).update(start_date=date, end_date=date)
                card = self.client.get(reverse("api_watch_together")).json()["results"][0]["card"]
                self.assertIn(expected, card["lines"][0]["parts"][0]["text"])

    def test_finished_titles_of_other_types_can_be_accepted(self):
        """A finished book, game, manga, comic or board game is copied like a movie is."""
        kinds = ("book", "game", "manga", "comic", "boardgame", "anime")
        for number, kind in enumerate(kinds, start=500):
            with self.subTest(kind=kind):
                item = Item.objects.create(
                    media_id=str(number), source=Sources.MANUAL.value, media_type=kind, title=kind, image="none.jpg"
                )
                share = SharedWatch.objects.create(
                    sender=self.alex, recipient=self.sam, item=item, entry_type=kind, entry_id=number,
                    status=Status.COMPLETED.value, end_date=self.end,
                )
                with patch(
                    "app.providers.services.get_media_metadata", return_value={"max_progress": 1, "details": {}}
                ):
                    self.assertEqual(self.answer(share, accept=True).status_code, 204)
                copy = apps.get_model("app", kind).objects.get(user=self.sam, item=item)
                self.assertEqual((copy.status, copy.end_date), (Status.COMPLETED.value, self.end))

    def test_a_video_the_recipient_already_finished_gains_a_play(self):
        """A video keeps one entry per person, so another watch of it is a play."""
        item = Item.objects.create(
            media_id="v1", source=Sources.MANUAL.value, media_type="video", title="Clip", image="none.jpg"
        )
        video = Video.objects.create(
            user=self.sam, item=item, status=Status.COMPLETED.value, end_date=self.end - timedelta(days=9)
        )
        share = SharedWatch.objects.create(
            sender=self.alex, recipient=self.sam, item=item, entry_type="video", entry_id=1,
            status=Status.COMPLETED.value, end_date=self.end,
        )
        self.assertEqual(self.answer(share, accept=True).status_code, 204)
        video.refresh_from_db()
        self.assertEqual((video.status, video.end_date), (Status.COMPLETED.value, self.end))
        self.assertTrue(video.plays.filter(end_date=self.end).exists())

    def test_each_viewing_of_a_movie_has_its_own_people(self):
        """Sharing or unsharing one play never touches another play's invitations."""
        robin = get_user_model().objects.create_user(username="robin", password="x")
        self.share()
        later, _ = self.entry.watch(self.end + timedelta(days=3))
        first = self.entry.plays.get(end_date=self.end)
        selected = lambda entry: [  # noqa: E731
            row["name"] for row in watch_together.form_people(self.alex, "movie", entry)["selected"]
        ]
        self.assertEqual((selected(first), selected(later), selected(self.entry)), (["sam"], [], []))
        watch_together.share_entry(self.alex, later, {self.sam.pk, robin.pk})
        self.assertEqual(SharedWatch.objects.filter(sender=self.alex, recipient=self.sam).count(), 2)
        watch_together.share_entry(self.alex, later, set())
        self.assertEqual((selected(first), selected(later)), (["sam"], []))

    def test_always_accepts_everything_already_waiting(self):
        """More can be waiting than the Home row lists; all of it is accepted."""
        shares = []
        for number in range(23):
            item = Item.objects.create(
                media_id=f"w{number}", source=Sources.MANUAL.value, media_type=MediaTypes.MOVIE.value,
                title=f"Film {number}", image="none.jpg",
            )
            shares.append(SharedWatch.objects.create(
                sender=self.alex, recipient=self.sam, item=item, entry_type="movie", entry_id=900 + number,
                status=Status.COMPLETED.value, end_date=self.end,
            ))
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.answer(shares[-1], accept=True, always=True).status_code, 204)
        self.assertFalse(watch_together.pending(self.sam).exists())
        self.assertEqual(Movie.objects.filter(user=self.sam).count(), 23)

    def test_entries_of_other_people_cannot_be_shared(self):
        """Sam cannot invite people to Alex's entry."""
        response = self.client.put(
            reverse("api_watch_entry", args=["movie", self.entry.pk]),
            {"people": [self.alex.pk]}, content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)

    def test_people_search_lists_recent_first_and_hides_demo_accounts(self):
        """The With row offers real people, the last ones used first."""
        users = get_user_model().objects
        users.create_user(username="aaron", password="x")
        users.create_user(username="demo-ish", password="x", is_demo=True)
        self.share()
        self.client.force_login(self.alex)
        rows = self.client.get(reverse("api_watch_people")).json()["results"]
        self.assertEqual([row["name"] for row in rows], ["sam", "aaron"])
        rows = self.client.get(reverse("api_watch_people"), {"search": "AAR"}).json()["results"]
        self.assertEqual([row["name"] for row in rows], ["aaron"])

    def test_with_filter_finds_the_title_for_both(self):
        """The With filter works as a tag: at once for the sender, after a yes for the recipient."""
        def found(user, tag):
            ctx = TypeContext(user=user, media_type="movie", sources=(), today=timezone.localdate())
            return list(Item.objects.filter(_tag_q(ctx, tag)).values_list("title", flat=True))

        share = self.share()
        self.assertEqual(found(self.alex, "with sam"), ["Heat"])
        self.assertEqual(found(self.sam, "With alex"), [])
        self.answer(share, accept=True)
        self.assertEqual(found(self.sam, "With alex"), ["Heat"])
        self.assertEqual(watch_together.people_tags(self.sam), ["With alex"])

    def test_episode_is_copied_with_its_show(self):
        """An episode play lands on Sam's own season, and the show is filterable."""
        def item(kind, **extra):
            return Item.objects.create(
                media_id="20", source=Sources.TMDB.value, media_type=kind, title="Lost",
                image="none.jpg", **extra,
            )

        show = item(MediaTypes.TV.value)
        season_item = item(MediaTypes.SEASON.value, season_number=1)
        episode_item = item(MediaTypes.EPISODE.value, season_number=1, episode_number=2)

        def season_for(user):
            tv = TV(user=user, item=show, status=Status.IN_PROGRESS.value)
            TV.objects.bulk_create([tv])
            tv = TV.objects.get(user=user)
            Season.objects.bulk_create([
                Season(user=user, item=season_item, related_tv=tv, status=Status.IN_PROGRESS.value)
            ])
            return Season.objects.get(user=user)

        mine, theirs = season_for(self.alex), season_for(self.sam)
        Episode.objects.bulk_create([Episode(related_season=mine, item=episode_item, end_date=self.end)])
        share = self.share(Episode.objects.get(related_season=mine))
        self.assertEqual(share.library_item, show)
        metadata = {"max_progress": 10, "episodes": [], "season/1": {"episodes": []}, "details": {}}
        with (
            patch("app.fork_services_episode.resolve_or_create_season", return_value=theirs),
            patch("app.providers.services.get_media_metadata", return_value=metadata),
        ):
            self.assertEqual(self.answer(share, accept=True).status_code, 204)
        self.assertEqual(Episode.objects.get(related_season=theirs).end_date, self.end)
