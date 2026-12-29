"""Detail page score poll: externally written ratings reach the open page."""

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from app.models import TV, Episode, Item, MediaTypes, Movie, Season, Sources, Status


class DetailScorePollTests(TestCase):
    """The poll swaps the score chip only when the stored score changed."""

    def setUp(self):
        """Log in and track a movie rated 7."""
        credentials = {"username": "poll-user", "password": "12345"}
        self.user = get_user_model().objects.create_user(**credentials)
        self.client.login(**credentials)
        self.item = Item.objects.create(
            media_id="poll-movie",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Poll Movie",
        )
        self.movie = Movie.objects.create(
            item=self.item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
            score=7,
        )
        self.url = reverse(
            "detail_score_poll", args=[MediaTypes.MOVIE.value, self.movie.id]
        )

    def test_unchanged_score_returns_empty_response(self):
        """A poll whose displayed score matches the stored one swaps nothing."""
        response = self.client.get(self.url, {"current": "7.0"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")

    def test_changed_score_returns_oob_slot_with_new_score(self):
        """A rating written through the API shows up as an OOB chip swap."""
        self.movie.score = 8
        self.movie.save()

        response = self.client.get(self.url, {"current": "7.0"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'id="detail-score-chip-slot-movie-poll-movie-{Sources.MANUAL.value}"',
        )
        self.assertContains(response, 'hx-swap-oob="outerHTML"')
        self.assertContains(response, 'data-score="8.0"')

    def test_new_rating_appears_when_page_showed_none(self):
        """Rating a previously unrated item reaches the page that shows no score."""
        self.movie.score = None
        self.movie.save()
        self.movie.score = 9
        self.movie.save()

        response = self.client.get(self.url, {"current": ""})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'hx-swap-oob="outerHTML"')
        self.assertContains(response, 'data-score="9.0"')

    def test_cleared_rating_swaps_the_empty_chip(self):
        """Clearing the rating through the API removes the displayed score."""
        self.movie.score = None
        self.movie.save()

        response = self.client.get(self.url, {"current": "7.0"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'hx-swap-oob="outerHTML"')
        self.assertContains(response, 'data-score=""')

    def test_unparseable_current_value_swaps_nothing(self):
        """A value the page cannot have produced never triggers a swap loop."""
        response = self.client.get(self.url, {"current": "not-a-number"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")

    def test_login_is_required(self):
        """Anonymous pollers are sent to the login page."""
        self.client.logout()

        response = self.client.get(self.url, {"current": "7.0"})

        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_other_users_row_is_not_found(self):
        """One user cannot poll another user's tracked row."""
        get_user_model().objects.create_user(
            username="other-poll-user", password="12345"
        )
        self.client.login(username="other-poll-user", password="12345")

        response = self.client.get(self.url, {"current": "7.0"})

        self.assertEqual(response.status_code, 404)


class DetailScoreChipsPollDivTests(TestCase):
    """The detail page chips carry the poller and the displayed score."""

    def setUp(self):
        """Track a rated movie for the chips fragment."""
        credentials = {"username": "chips-user", "password": "12345"}
        self.user = get_user_model().objects.create_user(**credentials)
        self.client.login(**credentials)
        self.item = Item.objects.create(
            media_id="chips-movie",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Chips Movie",
        )
        self.movie = Movie.objects.create(
            item=self.item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
            score=7,
        )
        # The detail view reads the row fresh from the database.
        self.movie.refresh_from_db()

    def render_chips(self, current_instance, user_medias):
        return render_to_string(
            "app/components/detail_score_chips.html",
            {
                "media": self.item,
                "media_type": MediaTypes.MOVIE.value,
                "current_instance": current_instance,
                "user": self.user,
                "user_medias": user_medias,
                "public_view": False,
                "csrf_token": "",
            },
        )

    def test_chips_render_the_score_poll_and_displayed_score(self):
        """The page polls the score endpoint and publishes the shown score."""
        html = self.render_chips(self.movie, [self.movie])

        self.assertIn('id="detail-score-poll"', html)
        self.assertIn(
            reverse("detail_score_poll", args=[MediaTypes.MOVIE.value, self.movie.id]),
            html,
        )
        self.assertIn("data-detail-score-slot", html)
        self.assertIn('data-score="7.0"', html)
        # Django only strips single-line {# #} comments; a multi-line one
        # would leak into the page as visible text.
        self.assertNotIn("{#", html)

    def test_untracked_item_renders_no_poll(self):
        """Without a tracked row there is no score to poll for."""
        html = self.render_chips(None, [])

        self.assertNotIn('id="detail-score-poll"', html)


class DetailScorePollSeasonTests(TestCase):
    """The poll also works for season pages (season rows share the show media_id)."""

    def setUp(self):
        """Log in and track a season rated 7."""
        credentials = {"username": "season-poll-user", "password": "12345"}
        self.user = get_user_model().objects.create_user(**credentials)
        self.client.login(**credentials)
        self.show_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Poll Show",
        )
        self.season_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Poll Show S1",
        )
        TV.objects.create(item=self.show_item, user=self.user, status=Status.IN_PROGRESS.value)
        self.season = Season.objects.create(
            item=self.season_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=7,
        )
        self.url = reverse(
            "detail_score_poll", args=[MediaTypes.SEASON.value, self.season.id]
        )

    def test_unchanged_season_score_returns_empty_response(self):
        response = self.client.get(self.url, {"current": "7.0"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")

    def test_changed_season_score_returns_oob_slot(self):
        """A season rating written through the API swaps the season chip."""
        self.season.score = 8
        self.season.save()

        response = self.client.get(self.url, {"current": "7.0"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'hx-swap-oob="outerHTML"')
        self.assertContains(response, 'data-score="8.0"')


class DetailScorePollDerivedRatingTests(TestCase):
    """Episode score writes move the derived rating the TV/season chip shows."""

    def setUp(self):
        """Track a show, a season and one completed episode."""
        credentials = {"username": "derived-poll-user", "password": "12345"}
        self.user = get_user_model().objects.create_user(**credentials)
        self.client.login(**credentials)
        self.show_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Derived Show",
        )
        self.season_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Derived Show S1",
        )
        TV.objects.create(item=self.show_item, user=self.user, status=Status.IN_PROGRESS.value)
        self.season = Season.objects.create(
            item=self.season_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self.episode_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            title="Derived Show S1E1",
        )
        self.url = reverse(
            "detail_score_poll", args=[MediaTypes.SEASON.value, self.season.id]
        )

    def rate_episode(self, score):
        """Write an episode rating as the API would."""
        Episode.objects.create(
            item=self.episode_item,
            related_season=self.season,
            status="Completed",
            score=score,
        )

    def derived_value(self):
        """The derived value the page would publish for the slot."""
        from app.templatetags.derived_tv_ratings import derived_tv_rating

        derived = derived_tv_rating(self.user, MediaTypes.SEASON.value, self.season_item)
        return "{}|{}|{}".format(
            derived["score"] or "", derived["rated"], derived["total"]
        )

    def test_episode_rating_swaps_the_derived_chip(self):
        """An episode score written through the API reaches the season chip."""
        self.rate_episode(8)

        response = self.client.get(self.url, {"current": "", "derived": ""})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'hx-swap-oob="outerHTML"')
        self.assertContains(response, 'data-derived="')

    def test_unchanged_derived_rating_returns_empty_response(self):
        """A poll whose derived value matches the stored one swaps nothing."""
        self.rate_episode(8)

        response = self.client.get(
            self.url, {"current": "", "derived": self.derived_value()}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")
