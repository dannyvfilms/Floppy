from datetime import datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app.models import (
    CREDITS_BACKFILL_VERSION,
    TV,
    Book,
    Comic,
    CreditRoleType,
    Episode,
    Item,
    ItemPersonCredit,
    ItemStudioCredit,
    Manga,
    MediaTypes,
    MetadataBackfillField,
    MetadataBackfillState,
    Movie,
    Person,
    PersonGender,
    Season,
    Sources,
    Status,
    Studio,
)
from app.tests.card_props import card_models
from users.card_metadata import ABSORBED_PREFERENCE_FIELDS, apply_absorbed_preference
from users.models import DateFormatChoices


class PersonDetailViewTests(TestCase):
    """Test cast/crew person profile pages."""

    def setUp(self):
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)
        self.person = Person.objects.create(
            source=Sources.TMDB.value,
            source_person_id="123",
            name="Jane Star",
            gender=PersonGender.FEMALE.value,
        )
        for patcher in (
            patch("app.providers.tmdb.tv", return_value={}),
            patch("app.providers.tmdb.tv_with_seasons", return_value={}),
            patch("app.providers.tmdb.episode", return_value={}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @override_settings(TMDB_NSFW=True)
    @patch("app.providers.tmdb.person")
    def test_tmdb_filmography_filter_menu_includes_adult_mode(self, mock_person):
        mock_person.return_value = {
            "person_id": "123",
            "source": Sources.TMDB.value,
            "name": "Jane Star",
            "image": "",
            "biography": "",
            "known_for_department": "Acting",
            "gender": "unknown",
            "birth_date": None,
            "death_date": None,
            "place_of_birth": "",
            "filmography": [],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={"source": Sources.TMDB.value, "person_id": "123", "name": "jane-star"},
            ),
            {"adult_mode": "only"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="adult_mode"')
        self.assertContains(response, "Adult titles")
        self.assertContains(response, "Only Adult")
        self.assertEqual(response.context["current_adult_mode"], "only")

        from app.filter_bar import build_filter_bar_props

        props = build_filter_bar_props(
            {
                "filter_data": {"show_adult_filter": True},
                "current_adult_mode": "only",
            },
            endpoint="/person/tmdb/123/jane-star",
            target="#filmography-content",
            form_id="filter-form",
            surface="library",
            state={},
        )
        adult_section = next(section for section in props["options"]["sections"]
                             if section["key"] == "adultMode")
        self.assertEqual(
            [option["value"] for option in adult_section["options"]],
            ["default", "no_adult", "only"],
        )
        self.assertEqual(props["filters"]["fields"]["adultMode"], "only")

    @override_settings(TMDB_NSFW=False)
    @patch("app.providers.tmdb.person")
    def test_tmdb_adult_filmography_is_hidden_when_nsfw_is_disabled(self, mock_person):
        mock_person.return_value = {
            "person_id": "123",
            "source": Sources.TMDB.value,
            "name": "Jane Star",
            "filmography": [
                {
                    "media_id": "987",
                    "media_type": MediaTypes.MOVIE.value,
                    "title": "Adult-only title",
                    "adult": True,
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={"source": Sources.TMDB.value, "person_id": "123", "name": "jane-star"},
            ),
            {"adult_mode": "only"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Adult-only title")
        self.assertEqual(response.context["current_adult_mode"], "no_adult")
        self.assertFalse(response.context["filter_data"]["show_adult_filter"])

    @staticmethod
    def _credit(person, role="Lead", sort_order=0):
        return {
            "person": person,
            "role": role,
            "sort_order": sort_order,
        }

    def _mark_tmdb_credits_current(self, *items):
        for item in items:
            MetadataBackfillState.objects.update_or_create(
                item=item,
                field=MetadataBackfillField.CREDITS,
                defaults={
                    "last_success_at": timezone.now(),
                    "strategy_version": CREDITS_BACKFILL_VERSION,
                },
            )

    def _create_tmdb_tv_show(
        self, media_id, title, studio, show_credits, seasons, base_time
    ):
        tv_item = Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title=title,
            image=f"http://example.com/{media_id}.jpg",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        ItemStudioCredit.objects.create(item=tv_item, studio=studio)
        for credit in show_credits:
            ItemPersonCredit.objects.create(
                item=tv_item,
                person=credit["person"],
                role_type=CreditRoleType.CAST.value,
                role=credit.get("role", "Lead"),
                sort_order=credit.get("sort_order"),
            )
        self._mark_tmdb_credits_current(tv_item)

        for season_number, season_spec in seasons.items():
            season_item = Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title=title,
                image=f"http://example.com/{media_id}-s{season_number}.jpg",
                season_number=season_number,
            )
            season = Season.objects.create(
                item=season_item,
                user=self.user,
                related_tv=tv,
                status=Status.COMPLETED.value,
            )
            for credit in season_spec.get("season_credits", []):
                ItemPersonCredit.objects.create(
                    item=season_item,
                    person=credit["person"],
                    role_type=CreditRoleType.CAST.value,
                    role=credit.get("role", "Lead"),
                    sort_order=credit.get("sort_order"),
                )
            self._mark_tmdb_credits_current(season_item)
            for episode_spec in season_spec.get("episodes", []):
                episode_number = episode_spec["episode_number"]
                episode_item = Item.objects.create(
                    media_id=media_id,
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.EPISODE.value,
                    title=episode_spec.get("title")
                    or f"{title} Episode {season_number}-{episode_number}",
                    image=episode_spec.get("image")
                    or f"http://example.com/{media_id}-s{season_number}e{episode_number}.jpg",
                    season_number=season_number,
                    episode_number=episode_number,
                    runtime_minutes=episode_spec.get("runtime_minutes", 45),
                )
                with self.captureOnCommitCallbacks(execute=True):
                    Episode.objects.create(
                        item=episode_item,
                        related_season=season,
                        end_date=base_time
                        + timedelta(minutes=episode_spec.get("offset_minutes", 0)),
                    )
                for credit in episode_spec.get("credits", []):
                    ItemPersonCredit.objects.create(
                        item=episode_item,
                        person=credit["person"],
                        role_type=CreditRoleType.CAST.value,
                        role=credit.get("role", "Guest"),
                        sort_order=credit.get("sort_order"),
                    )
                self._mark_tmdb_credits_current(episode_item)

    @patch("app.providers.tmdb.person")
    def test_person_detail_shows_filmography_and_history_link(self, mock_person):
        apply_absorbed_preference(self.user, ABSORBED_PREFERENCE_FIELDS[0], "always")
        self.user.save(update_fields=["card_metadata"])

        item = Item.objects.create(
            media_id="501",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Tracked Movie",
            image="http://example.com/tracked.jpg",
        )
        ItemPersonCredit.objects.create(
            item=item,
            person=self.person,
            role_type=CreditRoleType.CAST.value,
            role="Lead",
        )
        studio = Studio.objects.create(
            source=Sources.TMDB.value,
            source_studio_id="1",
            name="Test Studio",
        )
        ItemStudioCredit.objects.create(item=item, studio=studio)
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=1,
            start_date=timezone.now(),
            end_date=timezone.now(),
        )

        mock_person.return_value = {
            "person_id": "123",
            "source": Sources.TMDB.value,
            "name": "Jane Star",
            "image": "http://example.com/jane.jpg",
            "biography": "Test bio.",
            "known_for_department": "Acting",
            "gender": "female",
            "birth_date": "1990-01-01",
            "death_date": None,
            "place_of_birth": "Los Angeles",
            "filmography": [
                {
                    "media_id": "501",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "title": "Tracked Movie",
                    "image": "http://example.com/tracked.jpg",
                    "year": 2024,
                    "credit_type": "cast",
                    "role": "Lead",
                    "department": "Acting",
                },
                {
                    "media_id": "777",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "title": "Other Show",
                    "image": "http://example.com/show.jpg",
                    "year": 2021,
                    "credit_type": "cast",
                    "role": "Guest",
                    "department": "Acting",
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TMDB.value,
                    "person_id": "123",
                    "name": "jane-star",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/person_detail.html")
        self.assertEqual(response.context["tracked_plays_count"], 1)
        self.assertEqual(response.context["watched_movie_count"], 1)
        self.assertEqual(response.context["watched_show_count"], 0)
        self.assertEqual(len(response.context["watched_filmography"]), 1)
        self.assertEqual(
            response.context["watched_filmography"][0]["title"],
            "Tracked Movie",
        )
        self.assertEqual(len(response.context["filmography"]), 2)
        content = response.content.decode()
        self.assertLess(content.index("Watched Content"), content.index("Filmography"))
        self.assertLess(content.index("1 movie"), content.index("1 tracked play"))
        self.assertLess(content.index("0 shows"), content.index("1 tracked play"))
        self.assertContains(response, "1 movie")
        self.assertContains(response, "0 shows")
        self.assertContains(response, "Watched")
        self.assertContains(response, "Tracked Movie")
        self.assertContains(response, "Other Show")
        self.assertContains(response, "?person_source=tmdb&amp;person_id=123")
        self.assertTrue(
            any(
                line.get("dormant")
                for model in card_models(response.content)
                for line in model["lines"]
            )
        )
        # Tracked and untracked credits both get the shared card's hover actions;
        # only the tracked one has the viewer's status chip (#1534).
        models = card_models(response.content)
        self.assertEqual(sum(1 for m in models if m["actions"]), 3)
        self.assertEqual(sum(1 for m in models if m["statusChip"]), 2)
        self.assertNotContains(response, "Tracked Titles")

    @patch("app.providers.tmdb.person")
    def test_person_detail_shows_release_age_for_posthumous_credit(self, mock_person):
        """A posthumous release shows release age and the death year."""
        mock_person.return_value = {
            "person_id": "123",
            "source": Sources.TMDB.value,
            "name": "Jane Star",
            "birth_date": "1930-01-01",
            "death_date": "2010-05-01",
            "filmography": [
                {
                    "media_id": "900",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "title": "Posthumous Release",
                    "year": 2015,
                    "release_date": timezone.make_aware(datetime(2015, 7, 1)),
                    "credit_type": "cast",
                    "role": "Lead",
                },
                {
                    "media_id": "901",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "title": "Earlier Show",
                    "year": 2008,
                    "release_date": "2008-01-01",
                    "credit_type": "cast",
                    "role": "Guest",
                },
            ],
        }
        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TMDB.value,
                    "person_id": "123",
                    "name": "jane-star",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["filmography"][0]["age_label"],
            "Died at 80",
        )
        self.assertEqual(
            response.context["filmography"][1]["age_label"],
            "Age 78",
        )
        credit_models = card_models(response.content)
        # The role and the age share one line that shows without a hover.
        drawn = [
            ([part.get("text") for part in line.get("parts", [])], line.get("dormant"))
            for model in credit_models
            for line in model["lines"]
        ]
        self.assertIn((["Guest", "Age 78"], True), drawn)
        json_response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TMDB.value,
                    "person_id": "123",
                    "name": "jane-star",
                },
            ),
            {"format": "json"},
        )
        self.assertEqual(
            json_response.json()["filmography"][0]["ageLabel"],
            "Died at 80",
        )

    @patch(
        "app.providers.tmdb.person_dates",
        return_value={"birth_date": "1965-02-01", "death_date": "1993-03-31"},
    )
    def test_cast_card_for_a_posthumous_release_shows_the_age_at_death(self, mock_person_dates):
        """A posthumous release never shows an age the person did not reach."""
        response = self.client.get(
            reverse(
                "person_credit_facts",
                kwargs={"source": Sources.TMDB.value, "person_id": "57700"},
            ),
            {"event_date": "1994-05-11"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ageLabel": "Died at 28"})
        mock_person_dates.assert_called_once_with("57700")
        person = Person.objects.get(
            source=Sources.TMDB.value,
            source_person_id="57700",
        )
        self.assertEqual(person.birth_date.isoformat(), "1965-02-01")
        self.assertEqual(person.death_date.isoformat(), "1993-03-31")
        self.assertIsNotNone(person.profile_dates_checked_at)

    @patch(
        "app.providers.tmdb.person_dates",
        return_value={"birth_date": "1965-02-01", "death_date": "1993-03-31"},
    )
    def test_cast_card_uses_filming_age_before_death(self, _mock_person_dates):
        """A credit before death shows its event age without future death info."""
        response = self.client.get(
            reverse(
                "person_credit_facts",
                kwargs={"source": Sources.TMDB.value, "person_id": "57700"},
            ),
            {"event_date": "1990-01-01"},
        )

        self.assertEqual(response.json(), {"ageLabel": "Age 24"})

    @patch("app.providers.tmdb.person_dates")
    def test_durable_empty_person_dates_result_is_not_refetched(self, mock_person_dates):
        Person.objects.create(
            source=Sources.TMDB.value,
            source_person_id="57701",
            name="Unknown Dates",
            profile_dates_checked_at=timezone.now(),
        )

        response = self.client.get(
            reverse(
                "person_credit_facts",
                kwargs={"source": Sources.TMDB.value, "person_id": "57701"},
            ),
        )

        self.assertEqual(response.json(), {"ageLabel": ""})
        mock_person_dates.assert_not_called()

    @patch("app.providers.tmdb.person")
    def test_watched_content_includes_completed_titles_without_end_date(
        self, mock_person
    ):
        """A completed title counts as watched even with no recorded end date.

        Filmography already reads the tracking row's completed status; the
        watched shelf must not use the end date as its watched criterion.
        """
        movie_item = Item.objects.create(
            media_id="601",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Undated Movie",
            image="http://example.com/undated-movie.jpg",
        )
        ItemPersonCredit.objects.create(
            item=movie_item,
            person=self.person,
            role_type=CreditRoleType.CAST.value,
            role="Lead",
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )

        show_item = Item.objects.create(
            media_id="602",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Undated Show",
            image="http://example.com/undated-show.jpg",
        )
        show = TV.objects.create(
            item=show_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        ItemPersonCredit.objects.create(
            item=show_item,
            person=self.person,
            role_type=CreditRoleType.CAST.value,
            role="Lead",
        )
        season_item = Item.objects.create(
            media_id="602",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Undated Show",
            image="http://example.com/undated-season.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=show,
            status=Status.COMPLETED.value,
        )
        episode_item = Item.objects.create(
            media_id="602",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Undated Episode",
            image="http://example.com/undated-episode.jpg",
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            status=Status.COMPLETED.value,
        )

        mock_person.return_value = {
            "person_id": "123",
            "source": Sources.TMDB.value,
            "name": "Jane Star",
            "image": "http://example.com/jane.jpg",
            "biography": "",
            "known_for_department": "Acting",
            "gender": "female",
            "birth_date": "1990-01-01",
            "death_date": None,
            "place_of_birth": "Los Angeles",
            "filmography": [
                {
                    "media_id": "601",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "title": "Undated Movie",
                    "image": "http://example.com/undated-movie.jpg",
                    "year": 2024,
                    "credit_type": "cast",
                    "role": "Lead",
                    "department": "Acting",
                },
                {
                    "media_id": "602",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "title": "Undated Show",
                    "image": "http://example.com/undated-show.jpg",
                    "year": 2024,
                    "credit_type": "cast",
                    "role": "Lead",
                    "department": "Acting",
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TMDB.value,
                    "person_id": "123",
                    "name": "jane-star",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["watched_movie_count"], 1)
        self.assertEqual(response.context["watched_show_count"], 1)
        self.assertEqual(
            {entry["title"] for entry in response.context["watched_filmography"]},
            {"Undated Movie", "Undated Show"},
        )
        self.assertTrue(
            all(entry["is_watched"] for entry in response.context["filmography"])
        )

    @patch("app.providers.tmdb.person")
    def test_person_detail_dates_respect_user_preference(self, mock_person):
        self.user.date_format = DateFormatChoices.DD_MM_YYYY
        self.user.save(update_fields=["date_format"])

        mock_person.return_value = {
            "person_id": "123",
            "source": Sources.TMDB.value,
            "name": "Jane Star",
            "image": "http://example.com/jane.jpg",
            "biography": "",
            "known_for_department": "Acting",
            "gender": "female",
            "birth_date": "1990-01-01",
            "death_date": None,
            "place_of_birth": "Los Angeles",
            "filmography": [],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TMDB.value,
                    "person_id": "123",
                    "name": "jane-star",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "01.01.1990")
        self.assertNotContains(response, "1990-01-01")

    @patch("app.providers.services.get_media_metadata", return_value={})
    @patch("app.providers.tmdb.person")
    def test_person_detail_counts_tv_runtime_from_show_cast_when_episode_has_other_people(
        self,
        mock_person,
        _mock_get_media_metadata,
    ):
        show_item = Item.objects.create(
            media_id="person-detail-main-cast",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Main Cast Show",
            image="http://example.com/show.jpg",
        )
        tv = TV.objects.create(
            item=show_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        season_item = Item.objects.create(
            media_id="person-detail-main-cast",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Main Cast Show",
            image="http://example.com/season.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.COMPLETED.value,
        )
        episode_item = Item.objects.create(
            media_id="person-detail-main-cast",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Episode One",
            image="http://example.com/e1.jpg",
            season_number=1,
            episode_number=1,
            runtime_minutes=45,
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=timezone.now(),
        )

        ItemPersonCredit.objects.create(
            item=show_item,
            person=self.person,
            role_type=CreditRoleType.CAST.value,
            role="Main Cast",
            sort_order=0,
        )
        guest_person = Person.objects.create(
            source=Sources.TMDB.value,
            source_person_id="999",
            name="Guest Star",
            gender=PersonGender.MALE.value,
        )
        ItemPersonCredit.objects.create(
            item=episode_item,
            person=guest_person,
            role_type=CreditRoleType.CAST.value,
            role="Guest",
        )
        self._mark_tmdb_credits_current(show_item, season_item, episode_item)

        mock_person.return_value = {
            "person_id": "123",
            "source": Sources.TMDB.value,
            "name": "Jane Star",
            "image": "http://example.com/jane.jpg",
            "biography": "",
            "known_for_department": "Acting",
            "gender": "female",
            "birth_date": None,
            "death_date": None,
            "place_of_birth": "",
            "filmography": [
                {
                    "media_id": "person-detail-main-cast",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "title": "Main Cast Show",
                    "image": "http://example.com/show.jpg",
                    "year": 2022,
                    "credit_type": "cast",
                    "role": "Main Cast",
                    "department": "Acting",
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TMDB.value,
                    "person_id": "123",
                    "name": "jane-star",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["tracked_plays_count"], 1)
        self.assertEqual(response.context["tracked_hours_count"], "0h 45min")

    @patch("app.providers.services.get_media_metadata", return_value={})
    @patch("app.providers.tmdb.person")
    def test_person_detail_does_not_count_high_order_tmdb_show_cast_on_every_episode(
        self,
        mock_person,
        _mock_get_media_metadata,
    ):
        show_item = Item.objects.create(
            media_id="person-detail-high-order",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Guest Star Show",
            image="http://example.com/show-guest.jpg",
        )
        tv = TV.objects.create(
            item=show_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        season_item = Item.objects.create(
            media_id="person-detail-high-order",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Guest Star Show",
            image="http://example.com/season-guest.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.COMPLETED.value,
        )
        first_episode_item = Item.objects.create(
            media_id="person-detail-high-order",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Guest Episode One",
            image="http://example.com/ge1.jpg",
            season_number=1,
            episode_number=1,
            runtime_minutes=45,
        )
        second_episode_item = Item.objects.create(
            media_id="person-detail-high-order",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Guest Episode Two",
            image="http://example.com/ge2.jpg",
            season_number=1,
            episode_number=2,
            runtime_minutes=50,
        )
        Episode.objects.create(
            item=first_episode_item,
            related_season=season,
            end_date=timezone.now(),
        )
        Episode.objects.create(
            item=second_episode_item,
            related_season=season,
            end_date=timezone.now(),
        )

        ItemPersonCredit.objects.create(
            item=show_item,
            person=self.person,
            role_type=CreditRoleType.CAST.value,
            role="Guest Star",
            sort_order=500,
        )
        ItemPersonCredit.objects.create(
            item=first_episode_item,
            person=self.person,
            role_type=CreditRoleType.CAST.value,
            role="Guest Star",
        )
        other_person = Person.objects.create(
            source=Sources.TMDB.value,
            source_person_id="998",
            name="Other Guest",
            gender=PersonGender.MALE.value,
        )
        ItemPersonCredit.objects.create(
            item=second_episode_item,
            person=other_person,
            role_type=CreditRoleType.CAST.value,
            role="Guest",
        )
        self._mark_tmdb_credits_current(
            show_item, season_item, first_episode_item, second_episode_item
        )

        mock_person.return_value = {
            "person_id": "123",
            "source": Sources.TMDB.value,
            "name": "Jane Star",
            "image": "http://example.com/jane.jpg",
            "biography": "",
            "known_for_department": "Acting",
            "gender": "female",
            "birth_date": None,
            "death_date": None,
            "place_of_birth": "",
            "filmography": [
                {
                    "media_id": "person-detail-high-order",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "title": "Guest Star Show",
                    "image": "http://example.com/show-guest.jpg",
                    "year": 2022,
                    "credit_type": "cast",
                    "role": "Guest Star",
                    "department": "Acting",
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TMDB.value,
                    "person_id": "123",
                    "name": "jane-star",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["tracked_plays_count"], 1)
        self.assertEqual(response.context["tracked_hours_count"], "0h 45min")

    @patch("app.providers.services.get_media_metadata", return_value={})
    @patch("app.providers.tmdb.person")
    def test_person_detail_uses_season_credit_without_leaking_later_show_cast(
        self,
        mock_person,
        _mock_get_media_metadata,
    ):
        base_time = timezone.now().replace(second=0, microsecond=0)
        studio = Studio.objects.create(
            source=Sources.TMDB.value,
            source_studio_id="7700",
            name="Detail Ladder Studio",
        )
        season_lead = Person.objects.create(
            source=Sources.TMDB.value,
            source_person_id="7790",
            name="Season Lead",
            gender=PersonGender.FEMALE.value,
        )
        season_two_person = Person.objects.create(
            source=Sources.TMDB.value,
            source_person_id="7791",
            name="Season Two Rival",
            gender=PersonGender.MALE.value,
        )
        episode_helper = Person.objects.create(
            source=Sources.TMDB.value,
            source_person_id="7792",
            name="Episode Helper",
            gender=PersonGender.MALE.value,
        )

        self._create_tmdb_tv_show(
            "person-detail-season-ladder",
            "Season Ladder Show",
            studio,
            show_credits=[self._credit(season_lead, "Lead")],
            seasons={
                1: {
                    "season_credits": [self._credit(season_lead, "Lead")],
                    "episodes": [
                        {
                            "episode_number": 1,
                            "offset_minutes": 0,
                            "credits": [self._credit(episode_helper, "Guest")],
                        },
                    ],
                },
                2: {
                    "season_credits": [self._credit(season_two_person, "Lead")],
                    "episodes": [
                        {
                            "episode_number": 1,
                            "offset_minutes": 1,
                            "credits": [self._credit(episode_helper, "Guest")],
                        },
                    ],
                },
            },
            base_time=base_time,
        )
        cache.clear()

        mock_person.return_value = {
            "person_id": "7790",
            "source": Sources.TMDB.value,
            "name": "Season Lead",
            "image": "http://example.com/season-lead.jpg",
            "biography": "",
            "known_for_department": "Acting",
            "gender": "female",
            "birth_date": None,
            "death_date": None,
            "place_of_birth": "",
            "filmography": [
                {
                    "media_id": "person-detail-season-ladder",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.TV.value,
                    "title": "Season Ladder Show",
                    "image": "http://example.com/season-ladder.jpg",
                    "year": 2024,
                    "credit_type": "cast",
                    "role": "Lead",
                    "department": "Acting",
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TMDB.value,
                    "person_id": "7790",
                    "name": "season-lead",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["tracked_plays_count"], 1)
        self.assertEqual(response.context["tracked_hours_count"], "0h 45min")
        self.assertEqual(response.context["watched_show_count"], 1)
        self.assertEqual(len(response.context["watched_filmography"]), 1)
        self.assertEqual(
            response.context["watched_filmography"][0]["title"], "Season Ladder Show"
        )
        self.assertEqual(
            response.context["watched_filmography"][0][
                "watched_person_runtime_display"
            ],
            "45min",
        )

    @patch("app.providers.mangabaka.author_profile")
    def test_person_detail_author_bibliography_sorts_by_year(self, mock_author_profile):
        """Providers that return relevance order must still sort by date.

        MangaBaka (like Hardcover and OpenLibrary) returns search-relevance
        order and carries only `year`, but the default sort trusted the
        provider to hand back newest-first, so it was a no-op and the
        bibliography rendered in what looked like random order.
        """
        person = Person.objects.create(
            source=Sources.MANGABAKA.value,
            source_person_id="MIURA Kentaro",
            name="MIURA Kentaro",
        )
        mock_author_profile.return_value = {
            "person_id": "MIURA Kentaro",
            "source": Sources.MANGABAKA.value,
            "name": "MIURA Kentaro",
            "known_for_department": "Author",
            "bibliography": [
                {"media_id": "3", "media_type": MediaTypes.MANGA.value,
                 "title": "Middle", "year": 1997},
                {"media_id": "1", "media_type": MediaTypes.MANGA.value,
                 "title": "Newest", "year": 2021},
                {"media_id": "2", "media_type": MediaTypes.MANGA.value,
                 "title": "Oldest", "year": 1985},
                {"media_id": "4", "media_type": MediaTypes.MANGA.value,
                 "title": "Undated", "year": None},
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.MANGABAKA.value,
                    "person_id": "MIURA Kentaro",
                    "name": "miura-kentaro",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        titles = [e["title"] for e in response.context["filmography"]]
        # Default direction is newest-first, undated entries last.
        self.assertEqual(titles, ["Newest", "Middle", "Oldest", "Undated"])

    @patch("app.providers.mangabaka.author_profile")
    def test_person_detail_author_bibliography_oldest_first_on_ascending(
        self,
        mock_author_profile,
    ):
        person = Person.objects.create(
            source=Sources.MANGABAKA.value,
            source_person_id="MIURA Kentaro",
            name="MIURA Kentaro",
        )
        mock_author_profile.return_value = {
            "person_id": "MIURA Kentaro",
            "source": Sources.MANGABAKA.value,
            "name": "MIURA Kentaro",
            "known_for_department": "Author",
            "bibliography": [
                {"media_id": "1", "media_type": MediaTypes.MANGA.value,
                 "title": "Newest", "year": 2021},
                {"media_id": "2", "media_type": MediaTypes.MANGA.value,
                 "title": "Oldest", "year": 1985},
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.MANGABAKA.value,
                    "person_id": "MIURA Kentaro",
                    "name": "miura-kentaro",
                },
            )
            + "?sort=release_date&direction=asc",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [e["title"] for e in response.context["filmography"]],
            ["Oldest", "Newest"],
        )

    @patch("app.providers.openlibrary.author_profile")
    def test_person_detail_openlibrary_author_uses_bibliography(
        self, mock_author_profile
    ):
        person = Person.objects.create(
            source=Sources.OPENLIBRARY.value,
            source_person_id="OL1A",
            name="Open Author",
        )
        item = Item.objects.create(
            media_id="OL123M",
            source=Sources.OPENLIBRARY.value,
            media_type=MediaTypes.BOOK.value,
            title="Open Book",
            image="http://example.com/book.jpg",
        )
        Book.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=100,
            start_date=timezone.now(),
            end_date=timezone.now(),
        )
        ItemPersonCredit.objects.create(
            item=item,
            person=person,
            role_type=CreditRoleType.AUTHOR.value,
            role="Author",
        )
        mock_author_profile.return_value = {
            "person_id": "OL1A",
            "source": Sources.OPENLIBRARY.value,
            "name": "Open Author",
            "image": "http://example.com/author.jpg",
            "biography": "Open bio",
            "known_for_department": "Author",
            "birth_date": None,
            "death_date": None,
            "place_of_birth": "",
            "bibliography": [
                {
                    "media_id": "OL123M",
                    "source": Sources.OPENLIBRARY.value,
                    "media_type": MediaTypes.BOOK.value,
                    "title": "Open Book",
                    "image": "http://example.com/book.jpg",
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.OPENLIBRARY.value,
                    "person_id": "OL1A",
                    "name": "open-author",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["is_author"])
        self.assertEqual(response.context["watched_book_count"], 1)
        self.assertContains(response, "Read Content")
        self.assertContains(response, "Bibliography")
        self.assertContains(response, "1 book")
        self.assertContains(response, "1 tracked read")
        self.assertContains(response, "Open Book")
        self.assertContains(response, "?person_source=openlibrary&amp;person_id=OL1A")

    @patch("app.providers.hardcover.author_profile")
    def test_person_detail_hardcover_author_uses_bibliography(
        self, mock_author_profile
    ):
        person = Person.objects.create(
            source=Sources.HARDCOVER.value,
            source_person_id="78661",
            name="George R.R. Martin",
        )
        item = Item.objects.create(
            media_id="427374",
            source=Sources.HARDCOVER.value,
            media_type=MediaTypes.BOOK.value,
            title="A Clash of Kings",
            image="http://example.com/clash.jpg",
        )
        Book.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=300,
            start_date=timezone.now(),
            end_date=timezone.now(),
        )
        ItemPersonCredit.objects.create(
            item=item,
            person=person,
            role_type=CreditRoleType.AUTHOR.value,
            role="Author",
        )
        mock_author_profile.return_value = {
            "person_id": "78661",
            "source": Sources.HARDCOVER.value,
            "name": "George R.R. Martin",
            "image": "http://example.com/grrm.jpg",
            "biography": "Hardcover bio",
            "known_for_department": "Author",
            "birth_date": "1948-09-20",
            "death_date": None,
            "place_of_birth": "Bayonne",
            "bibliography": [
                {
                    "media_id": "427374",
                    "source": Sources.HARDCOVER.value,
                    "media_type": MediaTypes.BOOK.value,
                    "title": "A Clash of Kings",
                    "image": "http://example.com/clash.jpg",
                    "year": 1998,
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.HARDCOVER.value,
                    "person_id": "78661",
                    "name": "george-r-r-martin",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["is_author"])
        self.assertEqual(response.context["watched_book_count"], 1)
        self.assertContains(response, "Read Content")
        self.assertContains(response, "Bibliography")
        self.assertContains(response, "A Clash of Kings")

    @patch("app.providers.hardcover.author_profile")
    def test_person_detail_hardcover_tracked_reads_survive_bibliography_id_mismatch(
        self,
        mock_author_profile,
    ):
        person = Person.objects.create(
            source=Sources.HARDCOVER.value,
            source_person_id="78661",
            name="George R.R. Martin",
        )
        item = Item.objects.create(
            media_id="427374",
            source=Sources.HARDCOVER.value,
            media_type=MediaTypes.BOOK.value,
            title="A Clash of Kings",
            image="http://example.com/clash.jpg",
        )
        Book.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=300,
            start_date=timezone.now(),
            end_date=timezone.now(),
        )
        ItemPersonCredit.objects.create(
            item=item,
            person=person,
            role_type=CreditRoleType.AUTHOR.value,
            role="Author",
        )
        mock_author_profile.return_value = {
            "person_id": "78661",
            "source": Sources.HARDCOVER.value,
            "name": "George R.R. Martin",
            "image": "http://example.com/grrm.jpg",
            "biography": "Hardcover bio",
            "known_for_department": "Author",
            "birth_date": "1948-09-20",
            "death_date": None,
            "place_of_birth": "Bayonne",
            "bibliography": [
                {
                    "media_id": "999999",
                    "source": Sources.HARDCOVER.value,
                    "media_type": MediaTypes.BOOK.value,
                    "title": "Mismatched Edition",
                    "image": "http://example.com/mismatch.jpg",
                    "year": 1998,
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.HARDCOVER.value,
                    "person_id": "78661",
                    "name": "george-r-r-martin",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["tracked_plays_count"], 1)
        self.assertEqual(response.context["watched_book_count"], 1)
        self.assertEqual(len(response.context["watched_filmography"]), 1)
        self.assertEqual(
            response.context["watched_filmography"][0]["title"],
            "A Clash of Kings",
        )
        self.assertContains(response, "A Clash of Kings")

    @patch("app.providers.comicvine.person_profile")
    def test_person_detail_comicvine_falls_back_to_local_credited_items(
        self, mock_person_profile
    ):
        person = Person.objects.create(
            source=Sources.COMICVINE.value,
            source_person_id="44",
            name="Comic Writer",
        )
        item = Item.objects.create(
            media_id="155969",
            source=Sources.COMICVINE.value,
            media_type=MediaTypes.COMIC.value,
            title="Ultimate Spider-Man",
            image="http://example.com/comic.jpg",
        )
        Comic.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=20,
            start_date=timezone.now(),
            end_date=timezone.now(),
        )
        ItemPersonCredit.objects.create(
            item=item,
            person=person,
            role_type=CreditRoleType.AUTHOR.value,
            role="Writer",
        )
        mock_person_profile.return_value = {
            "person_id": "44",
            "source": Sources.COMICVINE.value,
            "name": "Comic Writer",
            "image": "http://example.com/writer.jpg",
            "biography": "Writer bio",
            "known_for_department": "Writing",
            "birth_date": None,
            "death_date": None,
            "place_of_birth": "",
            "bibliography": [],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.COMICVINE.value,
                    "person_id": "44",
                    "name": "comic-writer",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["is_author"])
        self.assertEqual(len(response.context["filmography"]), 1)
        self.assertEqual(response.context["tracked_plays_count"], 1)
        self.assertEqual(response.context["watched_book_count"], 1)
        self.assertEqual(len(response.context["watched_filmography"]), 1)
        self.assertEqual(
            response.context["filmography"][0]["title"], "Ultimate Spider-Man"
        )
        self.assertEqual(
            response.context["watched_filmography"][0]["title"], "Ultimate Spider-Man"
        )
        self.assertContains(response, "Ultimate Spider-Man")

    @patch("app.providers.mangaupdates.author_profile")
    def test_person_detail_mangaupdates_tracked_reads_survive_bibliography_id_mismatch(
        self,
        mock_author_profile,
    ):
        person = Person.objects.create(
            source=Sources.MANGAUPDATES.value,
            source_person_id="991",
            name="Manga Creator",
        )
        item = Item.objects.create(
            media_id="1234",
            source=Sources.MANGAUPDATES.value,
            media_type=MediaTypes.MANGA.value,
            title="Manga Title",
            image="http://example.com/manga.jpg",
        )
        Manga.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=40,
            start_date=timezone.now(),
            end_date=timezone.now(),
        )
        ItemPersonCredit.objects.create(
            item=item,
            person=person,
            role_type=CreditRoleType.AUTHOR.value,
            role="Author",
        )
        mock_author_profile.return_value = {
            "person_id": "991",
            "source": Sources.MANGAUPDATES.value,
            "name": "Manga Creator",
            "image": "http://example.com/creator.jpg",
            "biography": "Creator bio",
            "known_for_department": "Author",
            "birth_date": None,
            "death_date": None,
            "place_of_birth": "",
            "bibliography": [
                {
                    "media_id": "9999",
                    "source": Sources.MANGAUPDATES.value,
                    "media_type": MediaTypes.MANGA.value,
                    "title": "Different Edition",
                    "image": "http://example.com/other.jpg",
                    "year": 2020,
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.MANGAUPDATES.value,
                    "person_id": "991",
                    "name": "manga-creator",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["is_author"])
        self.assertEqual(response.context["tracked_plays_count"], 1)
        self.assertEqual(response.context["watched_book_count"], 1)
        self.assertEqual(len(response.context["watched_filmography"]), 1)
        self.assertEqual(
            response.context["watched_filmography"][0]["title"], "Manga Title"
        )
        self.assertContains(response, "Manga Title")

    @patch("app.providers.tvdb.person")
    def test_person_detail_shows_tvdb_filmography(self, mock_person):
        item = Item.objects.create(
            media_id="81189",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Tracked Show",
            image="http://example.com/tracked.jpg",
        )
        person = Person.objects.create(
            source=Sources.TVDB.value,
            source_person_id="291115",
            name="Bryan Cranston",
        )
        ItemPersonCredit.objects.create(
            item=item,
            person=person,
            role_type=CreditRoleType.CAST.value,
            role="Walter White",
        )
        TV.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
        )

        mock_person.return_value = {
            "person_id": "291115",
            "source": Sources.TVDB.value,
            "name": "Bryan Cranston",
            "image": "http://example.com/bryan.jpg",
            "biography": "American actor.",
            "known_for_department": "Actor",
            "gender": "male",
            "birth_date": "1956-03-07",
            "death_date": None,
            "place_of_birth": "Hollywood, California, USA",
            "filmography": [
                {
                    "media_id": "81189",
                    "source": Sources.TVDB.value,
                    "media_type": MediaTypes.TV.value,
                    "title": "Tracked Show",
                    "image": "http://example.com/tracked.jpg",
                    "year": 2008,
                    "credit_type": "cast",
                    "role": "Walter White",
                    "department": "Acting",
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TVDB.value,
                    "person_id": "291115",
                    "name": "bryan-cranston",
                },
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/person_detail.html")
        self.assertEqual(len(response.context["filmography"]), 1)
        self.assertContains(response, "Tracked Show")
        self.assertContains(response, "?person_source=tvdb&amp;person_id=291115")

    def test_person_detail_rejects_unsupported_source(self):
        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.MAL.value,
                    "person_id": "1",
                    "name": "invalid",
                },
            ),
        )

        self.assertEqual(response.status_code, 400)

    @patch("app.providers.tmdb.person")
    def test_person_detail_json_contract_shapes_the_native_profile(self, mock_person):
        mock_person.return_value = {
            "person_id": "123",
            "source": Sources.TMDB.value,
            "name": "Jane Star",
            "image": "http://example.com/jane.jpg",
            "biography": "Test bio.",
            "known_for_department": "Acting",
            "gender": "female",
            "birth_date": "1990-01-01",
            "death_date": None,
            "place_of_birth": "Los Angeles",
            "filmography": [
                {
                    "media_id": "900",
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "title": "Untracked Movie",
                    "image": "http://example.com/untracked.jpg",
                    "year": 2024,
                    "credit_type": "cast",
                    "role": "Lead",
                    "department": "Acting",
                },
            ],
        }

        response = self.client.get(
            reverse(
                "person_detail",
                kwargs={
                    "source": Sources.TMDB.value,
                    "person_id": "123",
                    "name": "jane-star",
                },
            )
            + "?format=json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["kind"], "person")
        self.assertEqual(payload["person"]["name"], "Jane Star")
        self.assertEqual(payload["personId"], "123")
        self.assertEqual(len(payload["filmography"]), 1)
        credit = payload["filmography"][0]
        self.assertEqual(credit["title"], "Untracked Movie")
        self.assertEqual(credit["mediaTypeLabel"], "Movie")
        self.assertEqual(credit["role"], "Lead")
        self.assertFalse(credit["watched"])
        self.assertIn("/details/tmdb/movie/900/", credit["href"])
