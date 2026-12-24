from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import get_random_string

from app.models import (
    TV,
    Episode,
    Game,
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    Season,
    Sources,
    Status,
)
from users import rating_scales


class RatingsPageApiTests(TestCase):
    """Coverage, the rated and unrated lists, references, agreement, the write."""

    def setUp(self):
        """Sign in with an empty library."""
        self.user = get_user_model().objects.create_user(
            username="rater", password=get_random_string(16)
        )
        self.client.force_login(self.user)
        self.now = timezone.now()

    def _track(self, title, *, model=Movie, score=None, days=1, **fields):
        media_type = {
            Movie: MediaTypes.MOVIE.value,
            Game: MediaTypes.GAME.value,
        }[model]
        item_fields = fields.pop("item", {})
        item = Item.objects.create(
            media_id=title,
            source=item_fields.pop(
                "source",
                Sources.TMDB.value if model is Movie else Sources.IGDB.value,
            ),
            media_type=media_type,
            title=title,
            image="http://example.com/a.jpg",
            **item_fields,
        )
        row = model(
            item=item,
            user=fields.pop("user", self.user),
            status=fields.pop("status", Status.COMPLETED.value),
            score=score,
            end_date=self.now - timedelta(days=days) if days is not None else None,
            **fields,
        )
        model.objects.bulk_create([row])
        return model.objects.get(item=item, user=row.user)

    def _show(self, title="Show", watches=((1, 1), (1, 1), (1, 2))):
        """Track a show whose first episode has been watched twice."""
        base = {
            "media_id": title,
            "source": Sources.TMDB.value,
            "title": title,
            "image": "http://example.com/s.jpg",
        }
        tv = TV(
            item=Item.objects.create(media_type=MediaTypes.TV.value, **base),
            user=self.user,
            status=Status.COMPLETED.value,
        )
        TV.objects.bulk_create([tv])
        tv = TV.objects.get(item=tv.item)
        seasons = {}
        for index, (season_number, number) in enumerate(watches):
            if season_number not in seasons:
                season = Season(
                    item=Item.objects.create(
                        media_type=MediaTypes.SEASON.value,
                        season_number=season_number,
                        **base,
                    ),
                    user=self.user,
                    related_tv=tv,
                    status=Status.COMPLETED.value,
                )
                Season.objects.bulk_create([season])
                seasons[season_number] = Season.objects.get(item=season.item)
            item, _created = Item.objects.get_or_create(
                media_type=MediaTypes.EPISODE.value,
                season_number=season_number,
                episode_number=number,
                media_id=title,
                source=Sources.TMDB.value,
                defaults={"title": f"Part {number}", "image": ""},
            )
            Episode.objects.bulk_create(
                [
                    Episode(
                        item=item,
                        related_season=seasons[season_number],
                        end_date=self.now - timedelta(days=index + 1),
                    )
                ]
            )
        return tv, seasons

    def _get(self, name="api_ratings", **params):
        response = self.client.get(reverse(name), params)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _titles(self, **params):
        return [row["title"] for row in self._get(**params)["results"]]

    def _rate(self, row, **body):
        return self.client.post(
            reverse("api_ratings"),
            {"kind": row["kind"], "instance_id": row["instance_id"], **body},
            content_type="application/json",
        )

    def test_page_is_in_the_navigation(self):
        """The page opens and mounts the shared view."""
        response = self.client.get(reverse("ratings"))
        self.assertContains(response, "data-ratings-page-root")
        self.assertRedirects(
            self._signed_out().get(reverse("ratings")),
            f"{reverse('account_login')}?next={reverse('ratings')}",
            fetch_redirect_response=False,
        )

    def _signed_out(self):
        self.client.logout()
        return self.client

    def test_coverage_counts_titles_by_type(self):
        """A zero is a rating; unfinished and other people's titles do not count."""
        self._track("Zero", score=0)
        self._track("Unrated")
        self._track("Planned", status=Status.PLANNING.value)
        self._track("Game", model=Game, score=8)
        other = get_user_model().objects.create_user(
            username="other", password=get_random_string(16)
        )
        self._track("Theirs", user=other)
        coverage = self._get("api_ratings_coverage")["coverage"]
        self.assertEqual(
            (coverage["total"], coverage["rated"], coverage["percent"]), (3, 2, 66)
        )
        movies = next(r for r in coverage["types"] if r["media_type"] == "movie")
        self.assertEqual((movies["total"], movies["unrated"]), (2, 1))

    def test_dates_are_when_it_was_watched(self):
        """Rating an old film today does not move it into this month."""
        old = self._track("Old", days=700, score=7)
        self.assertGreater(timezone.now(), old.end_date)
        self.assertEqual(self._get("api_ratings_coverage")["coverage"]["total"], 0)
        every = self._get("api_ratings_coverage", range="All Time")["coverage"]
        self.assertEqual(every["total"], 1)

    def test_an_earlier_play_counts_in_its_own_range(self):
        """A film watched again since still belongs to the first viewing's range."""
        movie = self._track("Twice", days=1)
        first = self.now - timedelta(days=400)
        MoviePlay.objects.create(movie=movie, end_date=first)
        day = timezone.localtime(first).date().isoformat()
        self.assertEqual(self._titles(start_date=day, end_date=day), ["Twice"])

    def test_undated_titles_are_only_in_all_time(self):
        """A title with no date is reachable, but never inside a date range."""
        self._track("Undated", days=None)
        self.assertEqual(self._titles(), [])
        self.assertEqual(self._titles(range="All Time"), ["Undated"])

    def test_a_rewatched_episode_is_one_thing_to_rate(self):
        """One queue entry per episode, and the rating reaches every play."""
        _tv, seasons = self._show()
        rows = self._get(tv_level="episode", sort="episode", direction="asc")["results"]
        self.assertEqual(
            [row["subtitle"] for row in rows], ["S01E01 · Part 1", "S01E02 · Part 2"]
        )
        self.assertEqual(rows[0]["title"], "Show")
        self.assertEqual(self._rate(rows[0], score=8.5).status_code, 200)
        scores = Episode.objects.filter(
            related_season=seasons[1], item__episode_number=1
        ).values_list("score", flat=True)
        self.assertEqual([float(score) for score in scores], [8.5, 8.5])

    def test_tv_level_and_show_filters(self):
        """TV counts as shows, seasons or episodes, and episodes narrow to a season."""
        self._show("Other")
        tv, seasons = self._show("Mine", watches=((1, 1), (2, 1)))
        self.assertCountEqual(self._titles(), ["Other", "Mine"])
        self.assertEqual(len(self._titles(tv_level="season")), 3)
        data = self._get(tv_level="episode", show=tv.pk, season=seasons[2].pk)
        self.assertEqual([r["subtitle"][:6] for r in data["results"]], ["S02E01"])
        self.assertEqual(
            [r["label"] for r in data["filters"]["shows"]], ["Mine", "Other"]
        )
        self.assertEqual(len(data["filters"]["seasons"]), 2)

    def test_rating_moves_a_title_and_undo_restores_it(self):
        """Null puts a title back in the unrated list."""
        self._track("Film")
        row = self._get()["results"][0]
        self.assertEqual(self._rate(row, score=0).json(), {"score": 0.0})
        self.assertEqual(self._titles(), [])
        self.assertEqual(self._titles(state="rated"), ["Film"])
        self.assertEqual(self._rate(row, score=None).json(), {"score": None})
        self.assertEqual(self._titles(), ["Film"])

    def test_rating_rejects_bad_input_and_other_peoples_titles(self):
        """Out of range scores and foreign rows change nothing."""
        other = get_user_model().objects.create_user(
            username="other", password=get_random_string(16)
        )
        theirs = self._track("Theirs", user=other)
        row = {"kind": "movie", "instance_id": theirs.pk}
        self.assertEqual(self._rate(row, score=5).status_code, 404)
        mine = {"kind": "movie", "instance_id": self._track("Mine").pk}
        for body in ({"score": 11}, {"score": "x"}, {}):
            self.assertEqual(self._rate(mine, **body).status_code, 400)
        self.assertEqual(
            self._rate({"kind": "music", "instance_id": 1}, score=5).status_code, 400
        )

    def test_score_band_search_and_sort(self):
        """Rated titles filter to one band, by title, and sort by score."""
        for title, score in (
            ("Low", 3),
            ("Seven", 7),
            ("Seven Half", 7.5),
            ("Eight", 8),
        ):
            self._track(title, score=score)
        self.assertEqual(
            self._titles(state="rated", sort="score", score_min=7, score_below=8),
            ["Seven Half", "Seven"],
        )
        self.assertEqual(self._titles(state="rated", search="eig"), ["Eight"])

    def test_custom_scale_scores_criteria_and_returns_them(self):
        """Criteria work out to one score and come back for a later revision."""
        scale = rating_scales.save_scale(
            self.user,
            {
                "name": "Mine",
                "criteria": [
                    {"name": "Story", "min": 0, "max": 10, "weight": 1},
                    {"name": "Sound", "min": 0, "max": 10, "weight": 1},
                ],
            },
        )
        self.user.custom_rating_scale = scale
        self.user.save()
        self._track("Film")
        data = self._get()
        keys = [str(entry["id"]) for entry in data["scale"]["custom"]["criteria"]]
        reply = self._rate(
            data["results"][0], criteria=dict(zip(keys, (6, 9), strict=True))
        )
        self.assertEqual(reply.json(), {"score": 7.5})
        stored = self._get(state="rated")["results"][0]["criteria"]
        self.assertEqual(
            stored,
            {"values": dict(zip(keys, (6.0, 9.0), strict=True)), "manual": False},
        )

    def _references(self, row, **params):
        return self._get(
            "api_ratings_references",
            media_type=row["media_type"],
            kind=row["kind"],
            item_id=row["item_id"],
            **params,
        )["results"]

    def test_references_prefer_the_same_platform(self):
        """Similar scores only, with the same platform ahead of a closer score."""
        for title, score, platform in (
            ("Closer", 7.5, "PC"),
            ("Same Console", 7, "Wii"),
            ("Far", 3, "Wii"),
        ):
            self._track(title, model=Game, score=score, item={"platforms": [platform]})
        self._track("New", model=Game, item={"platforms": ["Wii"]})
        self._track("Movie", score=7.5)
        row = self._get(media_types="game")["results"][0]
        found = [entry["title"] for entry in self._references(row, score=7.5)]
        self.assertEqual(found, ["Same Console", "Closer"])

    def test_comparisons_stay_strictly_between_the_bounds(self):
        """Each comparison is the unseen title nearest the middle."""
        rated = [self._track(f"M{score}", score=score) for score in (2, 5, 6, 9)]
        self._track("New")
        row = self._get()["results"][0]
        first = self._references(row, compare=1, score=5, limit=1)
        self.assertEqual(first[0]["title"], "M5")
        then = self._references(row, compare=1, score=7.5, low=5, limit=5)
        self.assertEqual({entry["title"] for entry in then}, {"M6", "M9"})
        skipped = self._references(
            row, compare=1, score=5, limit=1, exclude=rated[1].item_id
        )
        self.assertEqual(skipped[0]["title"], "M6")

    def test_a_comparison_starts_from_the_middle_rating(self):
        """With no score to test yet, the first title is a typical one."""
        for title, score in (("Low", 3), ("Mid", 7), ("High", 9)):
            self._track(title, score=score)
        self._track("New")
        row = self._get()["results"][0]
        data = self._get(
            "api_ratings_references",
            media_type="movie",
            kind="movie",
            item_id=row["item_id"],
            compare=1,
            limit=1,
        )
        self.assertEqual(data["middle"], 7)
        self.assertEqual(data["results"][0]["title"], "Mid")
        for bad in ({"compare": 1, "score": 99}, {}):
            response = self.client.get(
                reverse("api_ratings_references"),
                {
                    "media_type": "movie",
                    "kind": "movie",
                    "item_id": row["item_id"],
                    **bad,
                },
            )
            self.assertEqual(response.status_code, 400)

    def test_comparisons_choose_a_similar_title_over_an_exact_score(self):
        """A like title a little off the score beats an unrelated exact match."""
        heist = {"genres": ["Crime", "Thriller"], "provider_keywords": ["heist"]}
        self._track("Unrelated", score=7, item={"genres": ["Family"]})
        self._track("Heist", score=7.5, item=heist)
        self._track("Heist But Far", score=9.5, item=heist)
        self._track("New", item=heist)
        row = self._get()["results"][0]
        found = self._references(row, compare=1, score=7, limit=3)
        self.assertEqual(
            [entry["title"] for entry in found],
            ["Heist", "Unrelated", "Heist But Far"],
        )

    def test_a_rare_thing_in_common_beats_a_common_one(self):
        """Sharing Drama with half the library does not make two films alike."""
        for number in range(6):
            self._track(f"Drama {number}", score=3, item={"genres": ["Drama"]})
        self._track("Romance", score=7, item={"genres": ["Drama", "Romance"]})
        self._track("Crime", score=7.5, item={"genres": ["Crime", "Thriller"]})
        self._track("New", item={"genres": ["Crime", "Drama"]})
        row = self._get()["results"][0]
        found = self._references(row, compare=1, score=7, limit=1)
        self.assertEqual(found[0]["title"], "Crime")

    def test_random_order_survives_rating_a_title(self):
        """Paging through a shuffled list never loses or repeats a title."""
        for number in range(12):
            self._track(f"M{number}")
        params = {"sort": "random", "seed": 7}
        before = [row["title"] for row in self._get(**params)["results"]]
        self.assertEqual(sorted(before), sorted(f"M{n}" for n in range(12)))
        Movie.objects.filter(item__title=before[0]).update(score=5)
        after = [row["title"] for row in self._get(**params)["results"]]
        self.assertEqual(after, before[1:])

    def test_agreement_compares_the_same_titles(self):
        """Differences use matched titles, and critics are never audiences."""
        self._track(
            "Loved", score=9, item={"provider_rating": 6, "provider_rating_count": 500}
        )
        self._track(
            "Hated", score=4, item={"provider_rating": 8, "provider_rating_count": 500}
        )
        self._track(
            "Few Votes",
            score=1,
            item={"provider_rating": 10, "provider_rating_count": 2},
        )
        self._track("No Average", score=5)
        self._track(
            "Game",
            model=Game,
            score=8,
            item={
                "igdb_user_rating": 7.8,
                "igdb_user_rating_count": 90,
                "opencritic_score": 91,
                "opencritic_percent_recommended": 10,
            },
        )
        data = self._get("api_ratings_agreement")
        self.assertEqual(data["rated"], 5)
        self.assertEqual(data["available"], {"audience": 3, "critics": 1})
        # 9, 4, 8 against 6, 8, 7.8, as shares of the whole scale.
        self.assertEqual(
            data["summary"],
            {
                "count": 3,
                "yours_percent": 70,
                "theirs_percent": 73,
                "difference": -3,
                "close": 1,
            },
        )
        everything, movies, games = data["charts"]
        self.assertEqual(
            [chart["key"] for chart in data["charts"]], ["all", "movie", "game"]
        )
        # The viewer's own curve has every rating; a comparison only matched titles.
        self.assertEqual(everything["spread"], [0, 1, 0, 0, 1, 1, 0, 0, 1, 1, 0])
        self.assertEqual(
            everything["audience"]["yours"], [0, 0, 0, 0, 1, 0, 0, 0, 1, 1, 0]
        )
        self.assertEqual(
            everything["audience"]["theirs"], [0, 0, 0, 0, 0, 0, 1, 0, 2, 0, 0]
        )
        self.assertEqual(games["critics"]["difference"], -11)
        self.assertEqual(movies["critics"]["count"], 0)
        self.assertEqual([row["title"] for row in data["higher"]], ["Loved"])
        self.assertEqual([row["title"] for row in data["lower"]], ["Hated"])
        self.assertEqual([row["title"] for row in data["aligned"]], ["Game"])
        critics = self._get("api_ratings_agreement", against="critics")
        self.assertEqual(critics["summary"]["difference"], -11)

    def test_agreement_can_cover_everything_finished(self):
        """The wider curve adds unrated titles, and every average stays paired."""

        def scored(rating, votes=500):
            return {"provider_rating": rating, "provider_rating_count": votes}

        self._track("Rated", score=9, item=scored(6))
        self._track("Dropped", score=2, status=Status.DROPPED.value, item=scored(5))
        self._track("Finished", item=scored(8))
        self._track("Few Votes", item=scored(10, votes=2))
        self._track("Planned", status=Status.PLANNING.value, item=scored(3))
        self._track("Old", days=700, item=scored(4))
        self._track("Game", model=Game, item={"opencritic_score": 91})
        narrow = self._get("api_ratings_agreement")
        self.assertNotIn("finished", narrow["charts"][0])
        self.assertEqual((narrow["titles"], narrow["total"]), ("rated", 2))

        wide = self._get("api_ratings_agreement", titles="finished")
        self.assertEqual((wide["rated"], wide["total"]), (2, 5))
        everything, movies, games = wide["charts"]
        audience = everything["finished"]["audience"]
        self.assertEqual((audience["count"], audience["percent"]), (3, 63))
        self.assertEqual(audience["spread"], [0, 0, 0, 0, 0, 1, 1, 0, 1, 0, 0])
        self.assertEqual(movies["finished"]["titles"], 4)
        # A type with nothing rated still has other people's curve.
        self.assertEqual((games["key"], games["count"]), ("game", 0))
        self.assertEqual(games["finished"]["critics"]["count"], 1)
        self.assertIsNone(games["finished"]["audience"]["percent"])
        for key in ("summary", "types", "higher", "lower", "aligned", "available"):
            self.assertEqual(wide[key], narrow[key])
        self.assertEqual(everything["audience"], narrow["charts"][0]["audience"])
        unknown = self._get("api_ratings_agreement", titles="nope")
        self.assertEqual(unknown["titles"], "rated")

    def test_a_page_costs_the_same_whatever_its_length(self):
        """Hydrating a longer page adds no queries."""
        for index in range(3):
            self._track(f"A{index}")
        with self.assertNumQueries(self._count_queries()):
            self._get(limit=1)

    def _count_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as captured:
            self._get(limit=3)
        return len(captured)
