"""Published individual reviews built on existing notes (issue #2449)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import (
    TV,
    Episode,
    Game,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.services import reviews as review_service


class ReviewPublicationTests(TestCase):
    """Visibility, spoiler handling and durable links for tracker notes."""

    def setUp(self):
        """Create an owner and one movie note that starts out private."""
        users = get_user_model()
        self.owner = users.objects.create_user(username="reviewer", password="12345")
        self.outsider = users.objects.create_user(username="outsider", password="12345")
        item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Godfather",
            image="https://example.invalid/poster.jpg",
        )
        self.movie = Movie.objects.create(
            item=item,
            user=self.owner,
            status=Status.COMPLETED.value,
            score=9,
            end_date=timezone.now(),
            notes="A **great** film about family.\n\nSecret ending word: betrayal.",
        )

    def detail_url(self, entry=None):
        entry = entry or self.movie
        return reverse("review_detail", kwargs={"review_uuid": entry.review_uuid})

    def publish(self, visibility="public", spoilers=False):
        self.client.login(username="reviewer", password="12345")
        response = self.client.post(
            self.detail_url(),
            {
                "action": "save",
                "review_visibility": visibility,
                "review_contains_spoilers": "on" if spoilers else "",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.client.logout()
        self.movie.refresh_from_db()
        return response

    def test_existing_note_stays_private_by_default(self):
        """A note written before publishing exists is nobody else's review."""
        self.assertEqual(self.movie.review_visibility, "private")
        self.assertTrue(self.movie.review_uuid)
        self.assertEqual(self.client.get(self.detail_url()).status_code, 404)

        self.client.login(username="outsider", password="12345")
        self.assertEqual(self.client.get(self.detail_url()).status_code, 404)

    def test_owner_can_open_manage_page_for_private_note(self):
        """The owner reaches their private review to publish it."""
        self.client.login(username="reviewer", password="12345")
        response = self.client.get(self.detail_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Secret ending word: betrayal.")
        self.assertContains(response, "data-review-panel-root")

    def test_public_review_is_anonymous_and_findable_on_profile(self):
        """Publishing public puts the review on the profile and its board."""
        self.publish("public")

        response = self.client.get(self.detail_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A **great** film about family.")
        # Link previews carry the stripped excerpt, never raw Markdown.
        self.assertContains(response, "A great film about family.")

        profile = self.client.get(
            reverse("user_profile", kwargs={"username": "reviewer"})
        )
        self.assertContains(profile, "The Godfather")
        self.assertContains(profile, "Reviews")

        board = self.client.get(
            reverse("user_reviews", kwargs={"username": "reviewer"})
        )
        self.assertContains(board, "The Godfather")
        self.assertContains(board, "A great film about family.")

    def test_unlisted_review_opens_by_link_but_not_on_profile(self):
        """Unlisted means the durable link works while listings stay clean."""
        self.publish("unlisted")

        self.assertEqual(self.client.get(self.detail_url()).status_code, 200)
        board = self.client.get(
            reverse("user_reviews", kwargs={"username": "reviewer"})
        )
        self.assertNotContains(board, "The Godfather")
        profile = self.client.get(
            reverse("user_profile", kwargs={"username": "reviewer"})
        )
        self.assertNotContains(profile, "Secret ending word")

    def test_spoiler_review_hides_body_and_preview_until_revealed(self):
        """Spoiler text is absent from the page, previews and listings."""
        self.publish("public", spoilers=True)

        response = self.client.get(self.detail_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "betrayal")
        self.assertContains(response, "Contains spoilers")

        revealed = self.client.get(f"{self.detail_url()}?spoilers=1")
        self.assertContains(revealed, "betrayal")

        board = self.client.get(
            reverse("user_reviews", kwargs={"username": "reviewer"})
        )
        self.assertNotContains(board, "betrayal")
        self.assertContains(board, "Contains spoilers")

    def test_non_owner_cannot_change_publication(self):
        """Someone else's POST cannot publish, unlist or spoil a review."""
        self.client.login(username="outsider", password="12345")
        response = self.client.post(
            self.detail_url(),
            {"action": "save", "review_visibility": "public"},
        )
        self.assertEqual(response.status_code, 404)
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.review_visibility, "private")

    def test_unpublishing_and_removing_kill_the_public_link(self):
        """Private again 404s; removing rotates the link and keeps the note."""
        self.publish("public")
        self.assertEqual(self.client.get(self.detail_url()).status_code, 200)

        self.publish("private")
        self.assertEqual(self.client.get(self.detail_url()).status_code, 404)

        old_uuid = self.movie.review_uuid
        self.client.login(username="reviewer", password="12345")
        response = self.client.post(self.detail_url(), {"action": "delete"})
        self.assertEqual(response.status_code, 302)
        self.client.logout()
        self.movie.refresh_from_db()
        self.assertNotEqual(self.movie.review_uuid, old_uuid)
        self.assertEqual(self.movie.review_visibility, "private")
        # Deleting the review link never deletes the underlying note.
        self.assertIn("great", self.movie.notes)

    def test_empty_note_cannot_be_published(self):
        """Publishing requires review text; the service refuses otherwise."""
        self.movie.notes = "  "
        self.movie.save(update_fields=["notes"])
        with self.assertRaises(ValueError):
            review_service.set_review_publication(self.movie, "public", False)

    def test_show_season_and_episode_reviews_are_independent(self):
        """Hierarchy reviews share a title family but keep separate links."""
        tv_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Breaking Bad",
        )
        season_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Breaking Bad",
            season_number=1,
        )
        episode_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Pilot",
            season_number=1,
            episode_number=1,
        )
        show = TV.objects.create(
            item=tv_item,
            user=self.owner,
            status=Status.COMPLETED.value,
            notes="The show review.",
        )
        season = Season.objects.create(
            item=season_item,
            user=self.owner,
            related_tv=show,
            status=Status.COMPLETED.value,
            notes="The season review.",
        )
        episode = Episode.objects.create(
            item=episode_item,
            related_season=season,
            status=Status.COMPLETED.value,
            end_date=timezone.now(),
            notes="The episode review.",
        )
        for entry in (show, season, episode):
            review_service.set_review_publication(entry, "public", False)

        urls = {self.detail_url(entry) for entry in (show, season, episode)}
        self.assertEqual(len(urls), 3)
        for entry, text in (
            (show, "The show review."),
            (season, "The season review."),
            (episode, "The episode review."),
        ):
            response = self.client.get(self.detail_url(entry))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, text)

    def test_owner_board_lists_private_unlisted_and_public(self):
        """On their own board the owner manages every visibility at once."""
        review_service.set_review_publication(self.movie, "unlisted", False)
        self.client.login(username="reviewer", password="12345")
        board = self.client.get(
            reverse("user_reviews", kwargs={"username": "reviewer"})
        )
        self.assertContains(board, "Unlisted")
        self.assertContains(board, "The Godfather")


class ReviewSaveFragmentTests(TestCase):
    """Saving notes refreshes the panel (and its review link) in place."""

    def setUp(self):
        """Create a tracked game with no note yet."""
        users = get_user_model()
        self.user = users.objects.create_user(username="gamer", password="12345")
        item = Item.objects.create(
            media_id="407999",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Grand Theft Auto VI",
        )
        self.game = Game.objects.create(
            item=item, user=self.user, status=Status.IN_PROGRESS.value, progress=60
        )

    def save_note(self, **extra):
        """Save the game's note the way the tracking form posts it."""
        self.client.login(username="gamer", password="12345")
        response = self.client.post(
            reverse("media_save"),
            {
                "instance_id": self.game.id,
                "media_id": "407999",
                "source": Sources.IGDB.value,
                "media_type": MediaTypes.GAME.value,
                "status": Status.IN_PROGRESS.value,
                "progress": "60min",
                "notes": "Worth every hour.",
                **extra,
            },
            headers={"hx-request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        self.game.refresh_from_db()
        return response.content.decode()

    def test_game_note_save_returns_refreshed_notes_section(self):
        """A game save carries the notes fragment; private notes offer no link.

        Regression: the fragment builder whitelisted movie/TV/season/anime,
        so a game's new note only appeared after a full reload.
        """
        body = self.save_note()

        self.assertIn("detail-notes-section", body)
        self.assertIn("Worth every hour.", body)
        self.assertNotIn("View review", body)

    def test_sharing_is_saved_with_the_note(self):
        """The tracking form publishes, unlists and unpublishes in one save."""
        body = self.save_note(
            review_visibility="public", review_contains_spoilers="true"
        )

        self.assertEqual(self.game.review_visibility, "public")
        self.assertTrue(self.game.review_contains_spoilers)
        self.assertIn("View review", body)

        self.save_note(review_visibility="private", review_contains_spoilers="false")

        self.assertEqual(self.game.review_visibility, "private")
        self.assertFalse(self.game.review_contains_spoilers)

    def test_clearing_a_shared_note_makes_it_private(self):
        """An emptied note cannot stay published."""
        self.save_note(review_visibility="public")
        self.save_note(notes="", review_visibility="public")

        self.assertEqual(self.game.review_visibility, "private")

    def test_save_without_sharing_fields_keeps_the_choice(self):
        """Older clients that send only the note leave publication alone."""
        self.save_note(review_visibility="unlisted")
        self.save_note()

        self.assertEqual(self.game.review_visibility, "unlisted")

    def test_review_page_saves_in_place(self):
        """The page's controls get the new link back as JSON."""
        self.save_note()
        url = reverse("review_detail", args=[self.game.review_uuid])

        response = self.client.post(
            url,
            {"action": "save", "review_visibility": "unlisted"},
            headers={"accept": "application/json"},
        )

        self.assertEqual(response.json(), {"url": url})

    def test_oldest_sort_handles_an_undated_review(self):
        """Regression: mixing dates and titles as sort keys raised TypeError."""
        rows = [
            {"date": None, "title": "B", "score": None},
            {"date": timezone.now(), "title": "A", "score": None},
        ]

        result = review_service.apply_reviews_query(rows, sort="oldest")

        self.assertEqual([row["title"] for row in result], ["A", "B"])


class ReviewApiValidationTests(TestCase):
    """The tracker update API accepts review fields and rejects bogus ones."""

    def test_validate_body_accepts_review_fields(self):
        """Visibility and the spoiler flag pass the media update filter."""
        from api.helpers import validate_body

        body, error = validate_body(
            {"review_visibility": "unlisted", "review_contains_spoilers": True},
            MediaTypes.MOVIE.value,
        )
        self.assertIsNone(error)
        self.assertEqual(body["review_visibility"], "unlisted")

    def test_validate_body_rejects_unknown_visibility(self):
        """An unrecognized visibility is an error, never stored."""
        from api.helpers import validate_body

        _body, error = validate_body(
            {"review_visibility": "everywhere"}, MediaTypes.MOVIE.value
        )
        self.assertEqual(error, "Invalid review_visibility.")


class ReviewExcerptTests(TestCase):
    """Plain-text excerpts for previews never carry Markdown or HTML."""

    def test_excerpt_strips_markdown_and_html(self):
        """Links keep their text; markup, images and tags disappear."""
        text = review_service.excerpt_text(
            "# Title\n\nA [link](https://example.invalid) and ![img](x.png) "
            "with <script>alert(1)</script> **bold**."
        )
        self.assertNotIn("#", text)
        self.assertNotIn("**", text)
        self.assertNotIn("<script>", text)
        self.assertIn("link", text)
        self.assertIn("bold", text)
