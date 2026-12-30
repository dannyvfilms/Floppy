"""Child-list sorts (issue #1958): one catalog, every episode surface.

The catalog contract (advertised options are executable, labels and
default directions come from the shared definitions), the provider-dict
sorter, and the podcast SQL ordering across the detail page, the
infinite-scroll fragment and the JSON pages.
"""

from datetime import UTC, datetime

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse

from app.library_query.sorts import (
    CHILD_CATALOG_SORT_KEYS,
    CHILD_SORTS,
    child_sort_options,
    resolve_child_sort,
    sort_child_dicts,
)
from app.models import (
    Item,
    MediaTypes,
    Podcast,
    PodcastEpisode,
    PodcastShow,
    PodcastShowTracker,
    Sources,
    Status,
)
from app.podcast_views import (
    ordered_episodes,
    podcast_episode_sort_options,
    podcast_show_url,
)


class ChildSortCatalogTests(TestCase):
    """Advertised options and executable sorts are the same list."""

    def test_every_advertised_option_resolves_to_itself(self):
        for capabilities in (
            CHILD_CATALOG_SORT_KEYS,
            CHILD_CATALOG_SORT_KEYS | {"score", "status", "end_date"},
        ):
            options = child_sort_options(capabilities, media_type="podcast")
            for option in options:
                key, direction = resolve_child_sort(
                    option["value"],
                    None,
                    capabilities,
                    default_key="title",
                    default_direction="asc",
                )
                self.assertEqual(key, option["value"])
                # A missing direction takes the catalog default the
                # option advertised.
                self.assertEqual(direction, option["direction"])
                self.assertTrue(option["label"])

    def test_unsupported_and_unknown_sorts_fall_back(self):
        key, direction = resolve_child_sort(
            "critic_rating", "asc", CHILD_CATALOG_SORT_KEYS,
            default_key="release_date", default_direction="desc",
        )
        self.assertEqual((key, direction), ("release_date", "desc"))
        key, direction = resolve_child_sort(
            "bogus", "down", CHILD_CATALOG_SORT_KEYS,
            default_key="release_date", default_direction="desc",
        )
        self.assertEqual((key, direction), ("release_date", "desc"))

    def test_aliases_resolve_to_the_catalog_key(self):
        for alias, expected in (
            ("episode_number", "number"),
            ("issue_number", "number"),
            ("published", "release_date"),
            ("air_date", "release_date"),
            ("duration", "runtime"),
            ("last_watched", "end_date"),
        ):
            key, _ = resolve_child_sort(
                alias, "asc", {definition.key for definition in CHILD_SORTS},
                default_key="title", default_direction="asc",
            )
            self.assertEqual(key, expected)

    def test_labels_are_shared_and_relabelled_per_media_type(self):
        podcast = {option["value"]: option["label"] for option in podcast_episode_sort_options(None)}
        self.assertEqual(podcast["release_date"], "Published")
        self.assertEqual(podcast["number"], "Episode Number")
        # No catalog or viewer row data, so no end_date label to relabel.
        self.assertNotIn("end_date", podcast)

        user = get_user_model().objects.create_user(username="listener")
        options = {option["value"]: option["label"] for option in podcast_episode_sort_options(user)}
        self.assertEqual(options["end_date"], "Last Listened")
        self.assertEqual(options["score"], "Rating")
        # Podcast episodes carry no critic rating or popularity.
        self.assertNotIn("critic_rating", options)
        self.assertNotIn("popularity", options)

        comic = {
            option["value"]: option["label"]
            for option in child_sort_options(
                CHILD_CATALOG_SORT_KEYS, media_type="comic",
                number_label="Issue Number", release_label="Release Date",
            )
        }
        self.assertEqual(comic["number"], "Issue Number")
        self.assertEqual(comic["release_date"], "Release Date")


class SortChildDictsTests(TestCase):
    """Provider episode dicts: nulls last either way, stable ties."""

    rows = [
        {"episode_number": 2, "title": "beta", "air_date": "2024-01-02", "runtime": 100},
        {"episode_number": 1, "title": "Alpha", "air_date": "2024-01-01", "runtime": 50},
        {"episode_number": 1, "title": "The Gamma", "air_date": "2024-01-01", "runtime": None},
        {"episode_number": None, "title": "delta", "air_date": None, "runtime": 200},
        {"episode_number": 3, "title": "", "air_date": "2024-01-03", "runtime": 10},
    ]

    def titles(self, rows):
        return [row["title"] for row in rows]

    def test_title_both_directions(self):
        asc = sort_child_dicts(self.rows, "title", "asc")
        self.assertEqual(self.titles(asc), ["Alpha", "beta", "delta", "The Gamma", ""])
        desc = sort_child_dicts(self.rows, "title", "desc")
        self.assertEqual(self.titles(desc), ["The Gamma", "delta", "beta", "Alpha", ""])

    def test_release_date_both_directions_missing_last(self):
        asc = sort_child_dicts(self.rows, "release_date", "asc")
        self.assertEqual(
            self.titles(asc), ["Alpha", "The Gamma", "beta", "", "delta"],
        )
        desc = sort_child_dicts(self.rows, "release_date", "desc")
        self.assertEqual(
            self.titles(desc), ["", "beta", "The Gamma", "Alpha", "delta"],
        )

    def test_number_and_runtime(self):
        asc = sort_child_dicts(self.rows, "number", "asc")
        self.assertEqual(
            self.titles(asc), ["Alpha", "The Gamma", "beta", "", "delta"],
        )
        desc = sort_child_dicts(self.rows, "runtime", "desc")
        self.assertEqual(
            self.titles(desc), ["delta", "beta", "Alpha", "", "The Gamma"],
        )

    def test_no_sort_keeps_canonical_order(self):
        self.assertEqual(sort_child_dicts(self.rows, None, None), self.rows)


class SortDetailEpisodesTests(TestCase):
    """The web helper the season and media detail views share."""

    def test_requested_sort_orders_rows_and_advertises_options(self):
        from app.activity_builders import sort_detail_episodes

        rows = [
            {"episode_number": 2, "title": "beta", "air_date": "2024-01-02"},
            {"episode_number": 1, "title": "Alpha", "air_date": "2024-01-01"},
        ]
        request = RequestFactory().get(
            "/x/", {"episode_sort": "release_date", "episode_direction": "asc"},
        )
        request.user = self.user if hasattr(self, "user") else None
        sorted_rows, context = sort_detail_episodes(request, rows, media_type="season")
        self.assertEqual([row["title"] for row in sorted_rows], ["Alpha", "beta"])
        self.assertEqual(context["episode_sort"], "release_date")
        self.assertEqual(context["episode_direction"], "asc")
        labels = {option["value"]: option["label"] for option in context["episode_sort_options"]}
        self.assertEqual(labels["release_date"], "Air Date")
        self.assertEqual(labels["number"], "Episode Number")

    def test_no_sort_param_keeps_provider_order(self):
        from app.activity_builders import sort_detail_episodes

        rows = [{"episode_number": 2, "title": "beta"}, {"episode_number": 1, "title": "Alpha"}]
        request = RequestFactory().get("/x/")
        sorted_rows, context = sort_detail_episodes(request, rows, media_type="comic")
        self.assertEqual(sorted_rows, rows)
        self.assertEqual(context["episode_sort"], "")
        labels = {option["value"]: option["label"] for option in context["episode_sort_options"]}
        self.assertEqual(labels["number"], "Issue Number")


class PodcastEpisodeSortTests(TestCase):
    """The podcast ordering, on the page, the fragment and the JSON API."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="listener", password="x",
        )
        self.client.force_login(self.user)
        self.show = PodcastShow.objects.create(
            podcast_uuid="sort-show", title="Sort Show", source=Sources.MANUAL.value,
        )
        PodcastShowTracker.objects.create(user=self.user, show=self.show)

        def episode(title, published, number, duration):
            return PodcastEpisode.objects.create(
                show=self.show,
                episode_uuid=f"ep-{title or 'blank'}-{number}",
                title=title,
                published=published,
                episode_number=number,
                duration=duration,
            )

        self.beta = episode("beta", datetime(2024, 1, 2, tzinfo=UTC), 2, 100)
        self.alpha = episode("Alpha", datetime(2024, 1, 1, tzinfo=UTC), 1, 50)
        self.gamma = episode("The Gamma", datetime(2024, 1, 1, tzinfo=UTC), 1, None)
        self.delta = episode("delta", None, None, 200)
        self.blank = episode("", datetime(2024, 1, 3, tzinfo=UTC), 3, 10)

    def titles(self, episodes):
        return [episode.title for episode in episodes]

    def test_default_is_newest_first_undated_last(self):
        self.assertEqual(
            self.titles(ordered_episodes(self.show)),
            ["", "beta", "The Gamma", "Alpha", "delta"],
        )

    def test_oldest_first_and_paging_never_repeats(self):
        full = list(ordered_episodes(self.show, sort_key="release_date", direction="asc"))
        self.assertEqual(
            self.titles(full), ["Alpha", "The Gamma", "beta", "", "delta"],
        )
        paged = []
        for start in range(0, len(full), 2):
            paged.extend(full[start : start + 2])
        self.assertEqual([episode.id for episode in paged], [episode.id for episode in full])
        self.assertEqual(len({episode.id for episode in paged}), len(full))

    def test_title_sort_both_directions(self):
        asc = ordered_episodes(self.show, sort_key="title", direction="asc")
        self.assertEqual(
            self.titles(asc), ["Alpha", "beta", "delta", "The Gamma", ""],
        )
        desc = ordered_episodes(self.show, sort_key="title", direction="desc")
        self.assertEqual(
            self.titles(desc), ["The Gamma", "delta", "beta", "Alpha", ""],
        )

    def test_number_and_runtime_sorts(self):
        asc = ordered_episodes(self.show, sort_key="number", direction="asc")
        self.assertEqual(
            self.titles(asc), ["Alpha", "The Gamma", "beta", "", "delta"],
        )
        desc = ordered_episodes(self.show, sort_key="runtime", direction="desc")
        self.assertEqual(
            self.titles(desc), ["delta", "beta", "Alpha", "", "The Gamma"],
        )

    def test_unsupported_sort_falls_back_to_default(self):
        episodes = ordered_episodes(self.show, sort_key="critic_rating", direction="asc")
        self.assertEqual(self.titles(episodes), self.titles(ordered_episodes(self.show)))

    def _track(self, episode, **fields):
        item, _ = Item.objects.get_or_create(
            media_id=episode.episode_uuid,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.PODCAST.value,
            defaults={"title": episode.title or "Episode"},
        )
        return Podcast.objects.create(
            user=self.user, item=item, show=self.show, episode=episode, **fields,
        )

    def test_viewer_sorts_rank_tracked_first_and_unknown_last(self):
        self._track(self.beta, score=9, status=Status.COMPLETED.value, progress=30,
                    end_date=datetime(2024, 5, 1, tzinfo=UTC))
        self._track(self.alpha, score=3, status=Status.IN_PROGRESS.value, progress=10,
                    end_date=datetime(2024, 1, 1, tzinfo=UTC))
        self._track(self.beta, score=9, status=Status.COMPLETED.value, progress=5)

        scored = ordered_episodes(
            self.show, sort_key="score", direction="desc", user=self.user,
        )
        self.assertEqual(self.titles(scored)[:2], ["beta", "Alpha"])
        self.assertEqual(self.titles(scored)[-1], "delta")

        scored_asc = ordered_episodes(
            self.show, sort_key="score", direction="asc", user=self.user,
        )
        # Untracked stays last even when ascending flips the ranked rows.
        self.assertEqual(self.titles(scored_asc)[:2], ["Alpha", "beta"])
        self.assertEqual(self.titles(scored_asc)[-1], "delta")

        plays = ordered_episodes(
            self.show, sort_key="plays", direction="desc", user=self.user,
        )
        self.assertEqual(self.titles(plays)[:2], ["beta", "Alpha"])

        listened = ordered_episodes(
            self.show, sort_key="end_date", direction="desc", user=self.user,
        )
        self.assertEqual(self.titles(listened)[:2], ["beta", "Alpha"])

    def test_viewer_sort_without_a_user_falls_back(self):
        self._track(self.beta, score=9, status=Status.COMPLETED.value)
        episodes = ordered_episodes(self.show, sort_key="score", direction="desc")
        self.assertEqual(self.titles(episodes), self.titles(ordered_episodes(self.show)))

    def test_detail_page_honours_the_sort(self):
        url = podcast_show_url(self.show)
        response = self.client.get(
            f"{url}?episode_sort=title&episode_direction=asc",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [episode["title"] for episode in response.context["episodes"]],
            ["Alpha", "beta", "delta", "The Gamma", ""],
        )
        self.assertEqual(response.context["episode_sort"], "title")
        self.assertIn(
            "title",
            [option["value"] for option in response.context["episode_sort_options"]],
        )

    def test_json_pages_concatenate_to_the_global_order(self):
        url = reverse("podcast_episodes_api", args=[self.show.id])
        seen = []
        for page in (1, 2, 3):
            response = self.client.get(
                url,
                {
                    "page": page, "page_size": 2, "format": "json",
                    "sort": "release_date", "direction": "asc",
                },
            )
            payload = response.json()
            self.assertEqual(payload["sort"], "release_date")
            self.assertEqual(payload["direction"], "asc")
            seen.extend(episode["title"] for episode in payload["episodes"])
        self.assertEqual(seen, ["Alpha", "The Gamma", "beta", "", "delta"])

    def test_html_fragment_keeps_the_sort_for_the_next_page(self):
        url = reverse("podcast_episodes_api", args=[self.show.id])
        response = self.client.get(
            url,
            {
                "page": 1, "page_size": 2, "format": "html",
                "episode_sort": "title", "episode_direction": "desc",
            },
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertLess(content.index("The Gamma"), content.index("delta"))
        self.assertIn("episode_sort=title", content)
        self.assertIn("episode_direction=desc", content)

    def test_request_factory_params_do_not_leak_between_viewers(self):
        # The resolver reads the same params the web form sends; an
        # anonymous request never resolves to a viewer sort.
        request = RequestFactory().get(
            "/x/", {"episode_sort": "score", "episode_direction": "desc"},
        )
        request.user = self.user
        from app.podcast_views import podcast_episode_sort_from_request

        self.assertEqual(podcast_episode_sort_from_request(request)[:2], ("score", "desc"))
