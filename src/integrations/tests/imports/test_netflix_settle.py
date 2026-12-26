"""What the Netflix import settles without asking a person."""

from datetime import date
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from app.models import TV, Episode, Item, Movie
from app.providers import services
from integrations.imports import netflix, netflix_export
from integrations.models import NetflixPendingRow

OFFICE_US = "2316"
OFFICE_UK = "2996"


class FakeTmdb:
    """A small TMDB: search by any title, shows with named episodes."""

    def __init__(self):
        """Start with the two shows called The Office."""
        self.shows = {
            OFFICE_US: ("The Office", 2005, "US", {
                1: ["Pilot", "Diversity Day"],
                3: ["Gay Witch Hunt", "The Convention", "The Convict"],
            }),
            OFFICE_UK: ("The Office", 2001, "GB", {
                1: ["Downsize", "Work Experience"],
                3: ["Christmas Special"],
            }),
        }
        self.movies = {}
        self.translations = {}
        self.searches = []
        self.down = False

    def search(self, media_type, title, _page, source=None, language=None):
        if self.down:
            raise services.ProviderAPIError(source, Exception("down"))
        self.searches.append((media_type, title, language))
        wanted = netflix.normalize_title(title)
        results = []
        works = (
            {key: (name, year, [country]) for key, (name, year, country, _s) in self.shows.items()}
            if media_type == "tv"
            else {key: (*movie, []) for key, movie in self.movies.items()}
        )
        for key, (name, year, countries) in works.items():
            local = self.translations.get((key, language), name)
            if wanted in {netflix.normalize_title(name), netflix.normalize_title(local)} or (
                key in self.fuzzy.get(title, ())
            ):
                results.append({
                    "media_id": int(key), "title": local, "year": year,
                    "origin_country": countries, "image": f"{key}.jpg",
                })
        return {"results": results}

    fuzzy = {}
    streamed = ()

    def metadata(self, media_type, tmdb_id, _title="", season_number=None, language=None):
        if media_type == "movie":
            return {
                "title": self.movies[tmdb_id][0], "image": "m.jpg",
                "providers": {"US": {"flatrate": [
                    {"provider_name": "Netflix" if tmdb_id in self.streamed else "Max"},
                ]}},
            }
        name, _year, _country, seasons = self.shows[tmdb_id]
        if media_type == "tv":
            return {
                "title": name, "image": "t.jpg",
                "related": {"seasons": [
                    {"season_number": number, "episode_count": len(names)}
                    for number, names in seasons.items()
                ]},
            }
        if season_number not in seasons:
            return None
        return {
            "title": f"Season {season_number}", "image": "s.jpg",
            "max_progress": len(seasons[season_number]),
            "episodes": [
                {"episode_number": index,
                 "name": self.translations.get((tmdb_id, language, episode), episode)}
                for index, episode in enumerate(seasons[season_number], start=1)
            ],
        }


class SettleTestCase(TestCase):
    """An import against the small TMDB above."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="test", password="12345",
        )
        self.tmdb = FakeTmdb()
        for target, replacement in (
            ("integrations.imports.trakt.services.search", self.tmdb.search),
            ("integrations.imports.trakt.TraktMetadataResolverMixin._get_metadata",
             lambda _self, *args, **kwargs: self.tmdb.metadata(*args, **kwargs)),
        ):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_import(self, *lines, header="Title,Date"):
        file = BytesIO("\n".join((header, *lines)).encode())
        return netflix.importer(file, self.user, "new")

    def pending(self):
        return NetflixPendingRow.objects.filter(user=self.user, status="pending")

    def episodes(self):
        return sorted(
            Episode.objects.filter(related_season__user=self.user).values_list(
                "item__media_id", "item__season_number", "item__episode_number",
            ),
        )


class GroupEvidenceTests(SettleTestCase):
    """Several plays together say which show it was."""

    def test_episode_names_tell_two_shows_of_one_name_apart(self):
        counts, message = self.run_import(
            "The Office: Season 3: The Convict,4/12/23",
            "The Office: Season 3: Gay Witch Hunt,4/11/23",
            "The Office: Season 1: Diversity Day,4/10/23",
        )

        self.assertEqual(
            self.episodes(), [(OFFICE_US, 1, 2), (OFFICE_US, 3, 1), (OFFICE_US, 3, 3)],
        )
        self.assertEqual((counts["tv"], message), (3, None))
        self.assertFalse(self.pending().exists())

    def test_names_both_shows_carry_prove_nothing(self):
        self.tmdb.shows[OFFICE_UK][3][3] = ["The Convict"]

        self.run_import("The Office: Season 3: The Convict,4/12/23")

        self.assertEqual(self.episodes(), [])
        self.assertEqual(self.pending().get().reason, "ambiguous")

    def test_generic_names_prove_nothing(self):
        self.run_import("The Office: Season 1: Pilot,4/12/23")

        self.assertEqual(self.episodes(), [])

    def test_a_differently_named_show_needs_two_episodes(self):
        self.tmdb.fuzzy = {"The Office Archive": {OFFICE_US}}

        self.run_import("The Office Archive: Season 3: The Convict,4/12/23")
        self.assertEqual(self.episodes(), [])
        suggestion = self.pending().get().suggestion
        self.assertEqual(
            (suggestion["id"], suggestion["season"], suggestion["episode"]),
            (OFFICE_US, 3, 3),
        )

        self.run_import(
            "The Office Archive: Season 3: Gay Witch Hunt,4/13/23",
        )
        self.assertEqual(self.episodes(), [(OFFICE_US, 3, 1), (OFFICE_US, 3, 3)])

    def test_unlabelled_episodes_of_one_show(self):
        self.tmdb.shows = {"900": ("Lagoon", 2006, "JP", {
            1: ["The Chase", "Ring Ship", "Eagle Hunt"],
        })}

        self.run_import(
            "Lagoon: The Chase,4/12/23",
            "Lagoon: Ring Ship,4/12/23",
            "Lagoon: Eagle Hunt,4/12/23",
        )

        self.assertEqual(len(self.episodes()), 3)


class TitleEvidenceTests(SettleTestCase):
    """One title, narrowed by what is already known."""

    def test_a_film_released_after_the_play_is_not_the_one(self):
        self.tmdb.movies = {"1": ("Dune", 1984), "2": ("Dune", 2021)}

        self.run_import("Dune,4/12/19")
        self.run_import("Dune,4/12/23")

        movie = Movie.objects.get(user=self.user)
        self.assertEqual((movie.item.media_id, movie.end_date.year), ("1", 2019))

    def test_two_possible_films_stay_a_question(self):
        self.tmdb.movies = {"1": ("Dune", 1984), "2": ("Dune", 2021)}

        self.run_import("Dune,4/12/23")

        row = self.pending().get()
        self.assertEqual((row.reason, row.suggestion), ("ambiguous", {}))
        self.assertEqual([c["image"] for c in row.candidates], ["1.jpg", "2.jpg"])

    def test_the_film_netflix_streams_is_offered_but_not_recorded(self):
        self.tmdb.movies = {"1": ("Dune", 1984), "2": ("Dune", 2021)}
        self.tmdb.streamed = {"2"}

        self.run_import("Dune,4/12/23")

        self.assertFalse(Movie.objects.exists())
        self.assertEqual(self.pending().get().suggestion["id"], "2")

    def test_the_show_already_tracked_is_the_one(self):
        item = Item.objects.create(
            media_id=OFFICE_UK, source="tmdb", media_type="tv", title="The Office",
            image="x",
        )
        TV.objects.bulk_create([TV(user=self.user, item=item, status="Planning")])

        self.run_import("The Office: Season 1: Episode 2,4/12/23")

        self.assertEqual(self.episodes(), [(OFFICE_UK, 1, 2)])

    def test_a_country_note_picks_the_show(self):
        self.run_import("The Office (U.S.): Season 1: Pilot,4/12/23")

        self.assertEqual(self.episodes(), [(OFFICE_US, 1, 1)])

    def test_an_episode_netflix_puts_in_another_season(self):
        del self.tmdb.shows[OFFICE_UK]

        self.run_import("The Office: Season 1: The Convict,4/12/23")

        self.assertEqual(self.episodes(), [(OFFICE_US, 3, 3)])

    def test_a_translated_export(self):
        self.tmdb.shows = {"60": ("Money Heist", 2017, "ES", {
            2: ["Episode 1", "The Head of the Plan"],
        })}
        self.tmdb.translations = {
            ("60", "es"): "La casa de papel",
            ("60", "es", "The Head of the Plan"): "La cabeza del plan",
        }

        self.run_import(
            "La casa de papel: Temporada 2: La cabeza del plan,12/4/23",
            header="Título,Fecha",
        )

        self.assertEqual(self.episodes(), [("60", 2, 2)])
        self.assertEqual(Episode.objects.get().end_date.date(), date(2023, 4, 12))


class EarlierDecisionTests(SettleTestCase):
    """A review answers the same question on the next import too."""

    def decide(self, title, status, day, **extra):
        return NetflixPendingRow.objects.create(
            user=self.user, title=title, status=status, media_type="tv",
            series_key=title.split(":")[0], watched_at=date(2023, 4, day), **extra,
        )

    def test_a_show_picked_before_is_picked_again(self):
        item = Item.objects.create(
            media_id=OFFICE_US, source="tmdb", media_type="episode", title="E",
            image="x", season_number=1, episode_number=1,
        )
        self.decide("The Office: Season 1: Pilot", "resolved", 1, resolved_item=item,
                    season_number=1, episode_number=1)

        self.run_import("The Office: Season 1: Episode 2,4/12/23")

        self.assertEqual(self.episodes(), [(OFFICE_US, 1, 2)])

    def test_a_show_skipped_before_is_skipped_again(self):
        for day in (1, 2):
            self.decide(f"The Office: Season 1: Clip {day}", "dismissed", day)

        _counts, message = self.run_import("The Office: Season 1: Clip 9,4/12/23")

        self.assertFalse(self.pending().exists())
        self.assertIn("skipped the same title before", message)

    def test_one_skipped_play_does_not_skip_the_show(self):
        self.decide("The Office: Season 1: Clip 1", "dismissed", 1)

        self.run_import("The Office: Season 1: Clip 9,4/12/23")

        self.assertEqual(self.pending().count(), 1)

    def test_a_dismissed_play_is_not_reported_again(self):
        self.decide("The Office: Season 1: Clip 1", "dismissed", 1)

        _counts, message = self.run_import("The Office: Season 1: Clip 1,4/1/23")

        self.assertNotIn("review page", message or "")


class LeftOutTests(SettleTestCase):
    """Rows nobody should be asked about."""

    def test_trailers_are_not_watches(self):
        _counts, message = self.run_import(
            "The Office: Season 3 (Trailer),4/12/23",
            "Dune: Trailer 2,4/12/23",
            "The Crown_hook_primary_16x9,4/12/23",
        )

        self.assertFalse(self.pending().exists())
        self.assertEqual(message, "3 trailer(s) were skipped.")

    @patch("integrations.tasks.retry_netflix_pending.apply_async")
    def test_an_outage_is_retried_without_asking(self, mock_retry):
        self.tmdb.down = True

        _counts, message = self.run_import("Dune,4/12/23")

        self.assertEqual(self.pending().get().reason, "provider")
        self.assertIn("try them again", message)
        self.assertEqual(
            mock_retry.call_args.kwargs["kwargs"], {"user_id": self.user.id, "attempt": 1},
        )

    @patch("integrations.tasks.retry_netflix_pending.apply_async")
    def test_outage_retries_end(self, mock_retry):
        netflix.queue_outage_retry(self.user, netflix.OUTAGE_RETRY_ATTEMPTS + 1)

        mock_retry.assert_not_called()


class ExportReadingTests(SimpleTestCase):
    """Columns, dates and labels of localized exports."""

    def split(self, title):
        return netflix_export._split_title(title)

    def test_season_and_episode_labels(self):
        for title, season, episode in (
            ("Lupin: Saison 1: Épisode 3", 1, 3),
            ("Elite: Temporada 2: Episodio 4", 2, 4),
            ("Suburra: Stagione 3: Episodio 1", 3, 1),
            ("Undercover: Seizoen 1: Aflevering 2", 1, 2),
            ("Rojst: Sezon 2: Odcinek 5", 2, 5),
        ):
            with self.subTest(title=title):
                self.assertEqual(self.split(title)[1:], ("tv", season, episode))

    def test_a_collection_ends_the_show_name_without_naming_a_season(self):
        title = "Baking Show: Collection 5: Biscuits"

        self.assertEqual(self.split(title), ("Baking Show", "tv", None, None))
        self.assertEqual(netflix_export._episode_title(title, "Baking Show"), "Biscuits")

    def test_ordinary_words_stay_in_a_film_title(self):
        for title in ("Roma: Del amor", "Parte de mi vida", "Trailer Park Boys"):
            with self.subTest(title=title):
                self.assertEqual(self.split(title)[1], "movie")
                self.assertFalse(netflix_export.is_trailer(title))

    def test_dates_in_other_formats(self):
        for raw in ("12.04.23", "2023-04-12", "12-4-2023", "12/4/23"):
            with self.subTest(raw=raw):
                self.assertEqual(
                    netflix_export._parse_netflix_date(raw, "dmy").date(),
                    date(2023, 4, 12),
                )

    def test_a_gap_between_two_plays_of_one_day_is_that_day(self):
        rows = [{"Title": "A", "Date": raw} for raw in ("4/12/23", "?", "4/12/23", "?", "4/1/23")]

        dates = netflix_export.parse_dates(rows)

        self.assertEqual(dates[1].date(), date(2023, 4, 12))
        self.assertIsNone(dates[3])

    def test_unknown_headers_are_read_by_content(self):
        rows = netflix_export._normalize_rows([{"Naziv": "Dune", "Dan": "12/4/23"}])

        self.assertEqual(rows, [{"Title": "Dune", "Date": "12/4/23"}])

    def test_language(self):
        for titles, language in (
            (["Elite: Temporada 2: Episódio 1"], "pt"),
            (["Elite: Temporada 2: X"], "es"),
            (["Weeds: Season 8: X"], "en"),
            (["Dune"], None),
        ):
            with self.subTest(titles=titles):
                self.assertEqual(netflix_export.detect_language(titles), language)
