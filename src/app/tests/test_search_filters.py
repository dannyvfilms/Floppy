from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app import search_filters
from app.models import (
    CreditRoleType,
    Item,
    ItemPersonCredit,
    ItemTag,
    MediaTypes,
    Movie,
    Person,
    Sources,
    Status,
    Tag,
)
from app.providers import services

MOVIE = MediaTypes.MOVIE.value
TV = MediaTypes.TV.value


def title(media_id, name, **extra):
    """Return a TMDB listing result in the app's search shape."""
    return {
        "media_id": media_id,
        "source": Sources.TMDB.value,
        "media_type": MOVIE,
        "title": name,
        "original_title": name,
        "localized_title": name,
        "image": "https://example.com/poster.jpg",
        "year": 1999,
        "genre_ids": [28],
        "adult": False,
        **extra,
    }


def listing(results, total=None):
    total = len(results) if total is None else total
    return {
        "page": 1,
        "total_results": total,
        "total_pages": total // 20 + 1,
        "results": results,
    }


def filters(**params):
    query = QueryDict(mutable=True)
    query.update(params)
    return search_filters.parse(query)


def ids(page):
    return [str(result["media_id"]) for result in page["results"]]


class ParseTests(TestCase):
    def test_unknown_values_are_dropped(self):
        parsed = filters(
            people="6384,abc,6384,2975", year="19", sort="random", people_mode="maybe",
        )
        self.assertEqual(parsed.people, ("6384", "2975"))
        self.assertEqual(parsed.people_mode, "and")
        self.assertEqual(parsed.year, "")
        self.assertEqual(parsed.sort, "popularity")

    def test_sorting_alone_is_not_a_filter(self):
        self.assertFalse(filters(sort="title", direction="asc").active)
        self.assertTrue(filters(genre="Action").active)

    @override_settings(TMDB_NSFW=False)
    def test_adult_mode_is_ignored_when_adult_titles_are_off(self):
        self.assertFalse(filters(adult_mode="only").active)

    @override_settings(TMDB_NSFW=True)
    def test_adult_mode_is_read_when_adult_titles_are_on(self):
        self.assertEqual(filters(adult_mode="only").adult_mode, "only")


@patch("app.search_filters.tmdb.genres", return_value={28: "Action", 35: "Comedy"})
class OnlineResultsTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch("app.search_filters.tmdb.browse")
    def test_movies_without_text_let_tmdb_filter(self, browse, _genres):
        browse.return_value = listing([title(1, "A")])
        page = search_filters.online_results(
            MOVIE, "", filters(genre="action", year="1999", people="1,2", certification="R"), 1,
        )
        self.assertEqual(ids(page), ["1"])
        params = browse.call_args.args[1]
        self.assertEqual(params["with_genres"], 28)
        self.assertEqual(params["with_people"], "1,2")
        self.assertEqual(params["primary_release_year"], "1999")
        self.assertEqual(params["certification"], "R")
        self.assertEqual(params["sort_by"], "popularity.desc")

    @patch("app.search_filters.tmdb.search")
    def test_text_search_keeps_the_genre(self, search, _genres):
        search.return_value = listing([title(1, "A"), title(2, "B", genre_ids=[35])])
        page = search_filters.online_results(MOVIE, "a", filters(q="a", genre="Action"), 1)
        self.assertEqual(ids(page), ["1"])
        self.assertTrue(page["last"])
        self.assertEqual(page["total_results"], 1)

    @patch("app.search_filters.tmdb.search")
    def test_a_page_with_no_match_reads_on_to_the_first_match(self, search, _genres):
        misses = [title(n, "x", genre_ids=[35]) for n in range(20)]
        search.side_effect = lambda _type, _text, number, *_args, **_kwargs: listing(
            misses if number < 5 else [title(99, "hit")], total=81,
        )
        page = search_filters.online_results(MOVIE, "x", filters(q="x", genre="Action"), 1)
        self.assertEqual(ids(page), ["99"])
        self.assertEqual(page["page"], 5)

    @patch("app.search_filters.tmdb.search")
    def test_sorted_text_search_orders_the_best_matches_across_pages(self, search, _genres):
        def page_of(_type, _text, number, *_args, **_kwargs):
            start = (number - 1) * 20
            return listing(
                [title(n, f"T{n:03}", popularity=n) for n in range(start, start + 20)],
                total=1000,
            )

        search.side_effect = page_of
        chosen = filters(q="t", sort="popularity")
        first = search_filters.online_results(MOVIE, "t", chosen, 1)
        self.assertEqual(ids(first)[:2], ["99", "98"])
        self.assertEqual(search.call_count, search_filters.SORTED_PAGES)
        last = search_filters.online_results(MOVIE, "t", chosen, 5)
        self.assertEqual(ids(last)[-1], "0")
        self.assertTrue(last["last"])

    @patch("app.search_filters.tmdb.search")
    def test_unknown_genre_matches_nothing(self, search, _genres):
        page = search_filters.online_results(MOVIE, "a", filters(q="a", genre="Nope"), 1)
        self.assertEqual(page["results"], [])
        search.assert_not_called()

    @patch("app.search_filters.tmdb.title_certification")
    @patch("app.search_filters.tmdb.search")
    def test_text_search_checks_each_certification(self, search, certification, _genres):
        search.return_value = listing([title(1, "A"), title(2, "B")])
        certification.side_effect = lambda _type, media_id: "R" if media_id == 2 else "PG"
        page = search_filters.online_results(MOVIE, "a", filters(q="a", certification="R"), 1)
        self.assertEqual(ids(page), ["2"])

    @override_settings(TMDB_NSFW=True)
    @patch("app.search_filters.tmdb.search")
    def test_adult_modes(self, search, _genres):
        search.return_value = listing([title(1, "A"), title(2, "B", adult=True)])
        for mode, expected in (("default", ["1", "2"]), ("no_adult", ["1"]), ("only", ["2"])):
            page = search_filters.online_results(MOVIE, "a", filters(q="a", adult_mode=mode), 1)
            self.assertEqual(ids(page), expected, mode)

    @patch("app.search_filters.tmdb.browse")
    @patch("app.search_filters.tmdb.person")
    def test_tv_people_come_from_their_credits(self, person, browse, _genres):
        """TMDB ignores ``with_people`` for shows and would return every show."""

        def credit(media_id, popularity, role="Neo", **extra):
            return title(
                media_id, f"Show {media_id}", media_type=TV,
                popularity=popularity, role=role, **extra,
            )

        people = {
            "1": [credit(1, 5), credit(2, 9), credit(3, 99, role="Self - Guest"),
                  credit(5, 98, role=""), title(7, "Film")],
            "2": [credit(2, 9), credit(4, 1)],
        }
        person.side_effect = lambda person_id, language=None: {"filmography": people[person_id]}

        one = search_filters.online_results(TV, "", filters(people="1"), 1)
        self.assertEqual(ids(one), ["2", "1", "3", "5"])  # guest spots last
        both = search_filters.online_results(TV, "", filters(people="1,2"), 1)
        self.assertEqual(ids(both), ["2"])
        either = search_filters.online_results(
            TV, "", filters(people="1,2", people_mode="or"), 1,
        )
        self.assertEqual(set(ids(either)), {"1", "2", "3", "4", "5"})
        text = search_filters.online_results(TV, "show 4", filters(people="2"), 1)
        self.assertEqual(ids(text), ["4"])
        browse.assert_not_called()


class SearchPageFilterTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("filters", password="pw")
        self.client.force_login(self.user)
        for target, value in (
            ("genres", {28: "Action", 35: "Comedy"}),
            ("certifications", ["PG", "R"]),
            ("person", {"name": "Jane Star", "filmography": []}),
        ):
            patcher = patch(f"app.search_filters.tmdb.{target}", return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.action = self._track("1", "Alpha One", ["Action"], 1999, "R")
        self._track("2", "Alpha Two", ["Comedy"], 2005, "PG")
        jane = Person.objects.create(
            source=Sources.TMDB.value, source_person_id="6384", name="Jane Star",
        )
        ItemPersonCredit.objects.create(
            item=self.action, person=jane, role_type=CreditRoleType.CAST.value,
        )

    def _track(self, media_id, name, genres, year, certification):
        item = Item.objects.create(
            media_id=media_id, source=Sources.TMDB.value, media_type=MOVIE, title=name,
            image="https://example.com/p.jpg", genres=genres,
            release_datetime=timezone.make_aware(timezone.datetime(year, 6, 1)),
            provider_certification=certification,
        )
        Movie.objects.bulk_create(
            [Movie(item=item, user=self.user, status=Status.COMPLETED.value)],
        )
        return item

    def _get(self, **params):
        response = self.client.get(
            reverse("search_results_json"), {"media_type": MOVIE, **params},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _library(self, payload):
        return [
            item["card"]["title"]
            for row in payload["rows"]
            if row["rowId"] == "library"
            for item in row["items"]
        ]

    def test_every_filter_narrows_the_library_row(self):
        self.assertEqual(len(self._library(self._get(q="alpha"))), 2)
        for params in (
            {"genre": "Action"}, {"year": "1999"}, {"certification": "R"}, {"people": "6384"},
        ):
            with self.subTest(params):
                self.assertEqual(self._library(self._get(q="alpha", **params)), ["Alpha One"])
                self.assertEqual(self._library(self._get(q="", **params)), ["Alpha One"])

    def test_people_are_a_row_for_a_name_and_leave_when_filtering(self):
        rows = [item["rowId"] for item in self._get(q="jane")["onlineSources"]]
        self.assertEqual(rows, ["online:tmdb", "people"])
        filtered = self._get(q="jane", genre="Action")
        self.assertEqual(
            [item["rowId"] for item in filtered["onlineSources"]], ["online:tmdb"],
        )

    @patch("app.search_filters.tmdb.search_people")
    def test_people_row_links_to_the_person_page(self, search_people):
        search_people.return_value = [{
            "person_id": "6384", "name": "Jane Star", "image": None,
            "known_for_department": "Acting", "known_for": ["Alpha One"],
        }]
        row = self._get(q="jane", row="people")["row"]
        self.assertEqual(
            row["items"][0]["person"]["href"],
            reverse("person_detail", args=[Sources.TMDB.value, "6384", "jane-star"]),
        )
        # The shared person card reads each line as parts; any other shape blanks the page.
        for line in row["items"][0]["person"]["cardLines"]:
            self.assertTrue(all(part["text"] for part in line["parts"]), line)

    @patch("app.search_filters.tmdb.search_people")
    def test_people_failure_is_named_and_does_not_break_the_page(self, search_people):
        search_people.side_effect = services.ProviderAPIError(
            Sources.TMDB.value, RuntimeError("offline"),
        )
        payload = self._get(q="jane", row="people")
        self.assertIsNone(payload["row"])
        self.assertEqual(payload["unavailable"], "People")

    @patch("app.search_filters.tmdb.browse")
    def test_nothing_typed_lists_titles_without_your_whole_library(self, browse):
        browse.return_value = listing([title(5, "Popular")])
        payload = self._get(q="")
        self.assertEqual(payload["rows"], [])
        self.assertEqual(
            [item["rowId"] for item in payload["onlineSources"]], ["online:tmdb"],
        )
        row = self._get(q="", row="online:tmdb", page="1")["row"]
        self.assertEqual(row["items"][0]["card"]["title"], "Popular")

    @patch("app.search_filters.tmdb.search")
    def test_paging_past_the_last_match_ends_the_row(self, search):
        search.return_value = listing([], total=20)
        row = self._get(q="alpha", genre="Action", row="online:tmdb", page="2")["row"]
        self.assertEqual(row["items"], [])
        self.assertTrue(row["last"])

    def test_filter_bar_always_has_filters_status_and_sort(self):
        bar = self._get(q="alpha", people="6384")["filterBar"]
        people = bar["options"]["sections"][0]
        self.assertEqual(people["options"], [{"value": "6384", "label": "Jane Star"}])
        self.assertEqual(bar["filters"]["sort"], "match")
        self.assertEqual(
            [option["value"] for option in bar["options"]["sorts"]],
            ["match", "popularity", "release_date", "title"],
        )
        self.assertEqual(
            [option["value"] for option in bar["options"]["statuses"]],
            ["no_status", "Completed", "In progress", "Planning", "Paused", "Dropped"],
        )
        browsing = self._get(q="")["filterBar"]
        self.assertEqual(browsing["filters"]["sort"], "popularity")
        self.assertEqual(len(browsing["options"]["sorts"]), 3)

    def test_status_shows_only_your_library(self):
        planned = self._track("3", "Alpha Three", ["Action"], 2010, "PG")
        Movie.objects.filter(item=planned).update(status=Status.PLANNING.value)
        tag = Tag.objects.create(user=self.user, name="shelf")
        loose = Item.objects.create(
            media_id="4", source=Sources.TMDB.value, media_type=MOVIE, title="Alpha Four",
            image="https://example.com/p.jpg",
        )
        for item in (planned, self.action, loose):
            ItemTag.objects.create(tag=tag, item=item)
        for query in ("alpha", ""):
            with self.subTest(query):
                payload = self._get(q=query, status="Planning")
                self.assertEqual(self._library(payload), ["Alpha Three"])
                self.assertEqual(payload["onlineSources"], [])
                self.assertCountEqual(
                    self._library(self._get(q=query, status="Completed,Planning,nonsense")),
                    ["Alpha One", "Alpha Three", "Alpha Two"],
                )
                self.assertEqual(
                    self._library(self._get(q=query, status="no_status")), ["Alpha Four"],
                )

    def test_sort_orders_the_library(self):
        for params, expected in (
            ({}, ["Alpha One", "Alpha Two"]),
            ({"sort": "title", "direction": "desc"}, ["Alpha Two", "Alpha One"]),
            ({"sort": "release_date"}, ["Alpha Two", "Alpha One"]),
            ({"sort": "release_date", "direction": "asc"}, ["Alpha One", "Alpha Two"]),
        ):
            with self.subTest(params):
                self.assertEqual(self._library(self._get(q="alpha", **params)), expected)

    def test_other_media_types_have_no_filters(self):
        payload = self._get(q="alpha", media_type=MediaTypes.GAME.value)
        self.assertIsNone(payload["filterBar"])
