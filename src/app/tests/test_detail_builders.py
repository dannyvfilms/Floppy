from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app.detail_builders import (
    _build_detail_link_entry,
    _build_imdb_rating_context,
    _build_mal_rating_context,
    _build_series_graph_data,
    build_detail_link_sections,
    build_plex_extras_url,
)
from app.models import Item, ItemProviderLink, MediaTypes, Sources
from app.providers import tmdb
from integrations.models import PlexAccount
from integrations.plex_watchlist_push import (
    remember_cached_cloud_key,
    remember_cloud_key_miss,
)


class SeriesGraphBuilderTests(TestCase):
    """Focused coverage for the episode graph layout builder."""

    def test_include_unrated_preserves_episode_slots(self):
        """Unrated episodes should keep their grid positions during polling."""
        Item.objects.create(
            media_id="show-1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Special 1",
            season_number=0,
            episode_number=1,
            trakt_rating=9.0,
            trakt_rating_count=50,
        )
        Item.objects.create(
            media_id="show-1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Episode 1",
            season_number=1,
            episode_number=1,
            trakt_rating=8.0,
            trakt_rating_count=100,
        )
        Item.objects.create(
            media_id="show-1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Episode 2",
            season_number=1,
            episode_number=2,
        )

        graph_data = _build_series_graph_data(
            Sources.TMDB.value,
            "show-1",
            use_trakt=True,
            include_unrated=True,
        )

        self.assertIsNotNone(graph_data)
        self.assertEqual([season["label"] for season in graph_data["seasons"]], ["S1"])
        self.assertEqual([row["ep"] for row in graph_data["episode_rows"]], [1, 2])
        self.assertEqual(graph_data["episode_rows"][0]["cells"][0]["score"], 8.0)
        self.assertIsNone(graph_data["episode_rows"][1]["cells"][0]["score"])

    def test_use_imdb_reads_imdb_rating_fields(self):
        Item.objects.create(
            media_id="show-2",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Episode 1",
            season_number=1,
            episode_number=1,
            imdb_rating=9.1,
            imdb_rating_count=1234,
        )

        graph_data = _build_series_graph_data(
            Sources.TMDB.value,
            "show-2",
            use_imdb=True,
        )

        self.assertIsNotNone(graph_data)
        self.assertEqual(graph_data["episode_rows"][0]["cells"][0]["score"], 9.1)
        self.assertEqual(graph_data["episode_rows"][0]["cells"][0]["votes"], 1234)


class ImdbRatingContextTests(TestCase):
    """Focused coverage for the IMDb rating chip context builder."""

    def test_returns_none_without_rating_count(self):
        item = Item.objects.create(
            media_id="movie-1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="A Movie",
        )

        self.assertIsNone(_build_imdb_rating_context(item, MediaTypes.MOVIE.value))

    def test_returns_rounded_rating_and_count(self):
        item = Item.objects.create(
            media_id="movie-2",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Another Movie",
            imdb_rating=7.88,
            imdb_rating_count=54321,
        )

        context = _build_imdb_rating_context(item, MediaTypes.MOVIE.value)

        self.assertEqual(context, {"rating": 7.8, "rating_count": 54321})

    def test_returns_rounded_rating_and_count_for_season(self):
        item = Item.objects.create(
            media_id="season-1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Season 1",
            season_number=1,
            imdb_rating=8.0,
            imdb_rating_count=100,
        )

        context = _build_imdb_rating_context(item, MediaTypes.SEASON.value)

        self.assertEqual(context, {"rating": 8.0, "rating_count": 100})

    def test_returns_none_for_unsupported_media_type(self):
        item = Item.objects.create(
            media_id="game-1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.GAME.value,
            title="A Game",
            imdb_rating=8.0,
            imdb_rating_count=100,
        )

        self.assertIsNone(_build_imdb_rating_context(item, MediaTypes.GAME.value))


class MalRatingContextTests(TestCase):
    """Focused coverage for the MyAnimeList rating chip context."""

    def test_returns_truncated_one_decimal_rating_for_anime(self):
        item = Item.objects.create(
            media_id="52991",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Frieren",
            mal_rating=8.78,
            mal_rating_count=1234,
        )

        self.assertEqual(
            _build_mal_rating_context(item, MediaTypes.ANIME.value),
            {"rating": 8.7, "rating_count": 1234},
        )

    def test_returns_none_without_rating_count_or_for_unsupported_media(self):
        unrated = Item.objects.create(
            media_id="52992",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Unrated Anime",
            mal_rating=8.0,
        )
        missing_score = Item.objects.create(
            media_id="52993",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Anime Without A Score",
            mal_rating_count=100,
        )
        manga = Item.objects.create(
            media_id="119735",
            source=Sources.MAL.value,
            media_type=MediaTypes.MANGA.value,
            title="Manga",
            mal_rating=8.0,
            mal_rating_count=100,
        )

        self.assertIsNone(
            _build_mal_rating_context(unrated, MediaTypes.ANIME.value)
        )
        self.assertIsNone(
            _build_mal_rating_context(missing_score, MediaTypes.ANIME.value)
        )
        self.assertIsNone(_build_mal_rating_context(manga, MediaTypes.MANGA.value))

    def test_supports_grouped_anime_using_the_tv_route(self):
        item = Item.objects.create(
            media_id="tv-1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Grouped Anime",
            mal_rating=8.1,
            mal_rating_count=100,
        )

        self.assertEqual(
            _build_mal_rating_context(item, MediaTypes.TV.value),
            {"rating": 8.1, "rating_count": 100},
        )


class DetailLinkSectionsMalTests(TestCase):
    def test_adds_exact_mal_link_for_flat_anime(self):
        item = Item.objects.create(
            media_id="52991",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Frieren",
        )

        sections = build_detail_link_sections(
            {
                "source_url": "https://www.themoviedb.org/tv/52991",
                "media_id": "52991",
            },
            MediaTypes.ANIME.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
            item=item,
        )

        external_entries = sections[-1]["entries"]
        self.assertEqual(
            [(entry["label"], entry["url"]) for entry in external_entries],
            [("MyAnimeList", "https://myanimelist.net/anime/52991")],
        )

    def test_mal_anime_renders_discover_chip_from_the_route_cache(self):
        remember_cached_cloud_key(
            Sources.MAL.value, MediaTypes.ANIME.value, "52991", "cloudmal"
        )
        sections = build_detail_link_sections(
            {"media_id": "52991"},
            MediaTypes.ANIME.value,
            Sources.MAL.value,
            Sources.MAL.value,
            viewer=get_user_model().objects.create_user(
                username="mal-viewer", password="pw"
            ),
        )
        external = [
            entry for section in sections for entry in section["entries"]
        ]
        self.assertEqual(
            [entry["label"] for entry in external], ["Plex"]
        )
        self.assertIn("cloudmal", external[0]["url"])

    def test_does_not_add_mal_link_for_ambiguous_grouped_anime(self):
        item = Item.objects.create(
            media_id="tv-1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Ambiguous Anime",
            provider_external_ids={"mal_id": "3"},
        )
        ItemProviderLink.objects.create(
            item=item,
            provider=Sources.MAL.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="4",
        )

        sections = build_detail_link_sections(
            {"source_url": "https://www.thetvdb.com/series/tv-1"},
            MediaTypes.ANIME.value,
            Sources.TVDB.value,
            Sources.TVDB.value,
            item=item,
        )

        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0]["title"], "Source")


class DetailLinkSectionsRottenTomatoesTests(TestCase):
    """The Rotten Tomatoes chip rides the lazily-warmed match cache only."""

    def setUp(self):
        cache.clear()

    def test_adds_rt_link_from_cached_match(self):
        cache.set(
            "rt_match_movie_dune_2021",
            {"title": "Dune", "url": "https://www.rottentomatoes.com/m/dune_2021", "exact": True},
        )

        sections = build_detail_link_sections(
            {
                "media_type": MediaTypes.MOVIE.value,
                "title": "Dune",
                "details": {"release_date": "2021-10-22"},
            },
            MediaTypes.MOVIE.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
        )

        external_entries = sections[-1]["entries"]
        self.assertIn(
            ("Rotten Tomatoes", "https://www.rottentomatoes.com/m/dune_2021"),
            [(entry["label"], entry["url"]) for entry in external_entries],
        )
        self.assertEqual(
            sections[-1]["entries"][-1]["fallback_text"],
            "RT",
        )

    def test_no_rt_link_without_cached_match(self):
        sections = build_detail_link_sections(
            {
                "media_type": MediaTypes.MOVIE.value,
                "title": "Dune",
                "details": {"release_date": "2021-10-22"},
            },
            MediaTypes.MOVIE.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
        )

        labels = [
            entry["label"] for section in sections for entry in section["entries"]
        ]
        self.assertNotIn("Rotten Tomatoes", labels)

    def test_season_rt_link_appends_season_to_show_url(self):
        cache.set(
            "rt_match_tvSeries_dune prophecy_2024",
            {"title": "Dune: Prophecy", "url": "https://www.rottentomatoes.com/tv/dune_prophecy", "exact": True},
        )

        sections = build_detail_link_sections(
            {
                "media_type": MediaTypes.SEASON.value,
                "title": "Dune: Prophecy",
                "season_number": 2,
                "details": {"first_air_date": "2024-11-17"},
            },
            MediaTypes.SEASON.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
        )

        external_entries = sections[-1]["entries"]
        self.assertIn(
            ("Rotten Tomatoes", "https://www.rottentomatoes.com/tv/dune_prophecy/s02"),
            [(entry["label"], entry["url"]) for entry in external_entries],
        )


class DetailExternalLinkBrandTests(TestCase):
    def test_imdb_parent_guide_reuses_imdb_logo(self):
        imdb = _build_detail_link_entry(
            "IMDb",
            "https://www.imdb.com/title/tt0137523/",
            "IMDb",
        )
        guide = _build_detail_link_entry(
            "IMDb Parent's Guide",
            "https://www.imdb.com/title/tt0137523/parentalguide/",
            "IMDb Parent's Guide",
        )

        self.assertEqual(guide["logo_src"], imdb["logo_src"])
        self.assertEqual(guide["logo_src"], "/static/img/imdb-logo.png")

    def test_game_with_stored_imdb_id_gets_parent_guide_link(self):
        item = Item.objects.create(
            media_id="igdb-parent-guide",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="A Game with an IMDb ID",
            provider_external_ids={"imdb_id": "tt0137523"},
        )

        sections = build_detail_link_sections(
            {},
            MediaTypes.GAME.value,
            Sources.IGDB.value,
            Sources.IGDB.value,
            item=item,
        )
        self.assertEqual(sections[-1]["title"], "Guides")
        entries = sections[-1]["entries"]
        guide = next(entry for entry in entries if entry["label"] == "IMDb Parent's Guide")

        self.assertEqual(
            guide["url"],
            "https://www.imdb.com/title/tt0137523/parentalguide/",
        )
        self.assertEqual(guide["logo_src"], "/static/img/imdb-logo.png")

    def test_cached_steam_app_id_rebuilds_game_links_with_identifiable_badges(self):
        sections = build_detail_link_sections(
            {
                "external_ids": {"steam_app_id": "1116480"},
                "external_links": {"HowLongToBeat": "https://howlongtobeat.com/"},
            },
            MediaTypes.GAME.value,
            Sources.IGDB.value,
            Sources.IGDB.value,
        )
        self.assertEqual(
            [s["title"] for s in sections], ["External links", "PC gaming"]
        )
        entries = sections[-1]["entries"]
        by_label = {entry["label"]: entry for entry in entries}

        self.assertEqual(
            {
                name: by_label[name]["url"]
                for name in ("Steam", "SteamDB", "ProtonDB", "PCGamingWiki")
            },
            {
                "Steam": "https://store.steampowered.com/app/1116480/",
                "SteamDB": "https://steamdb.info/app/1116480/",
                "ProtonDB": "https://www.protondb.com/app/1116480",
                "PCGamingWiki": (
                    "https://www.pcgamingwiki.com/api/appid.php?appid=1116480"
                ),
            },
        )
        self.assertEqual(by_label["Steam"]["logo_src"], "/static/img/steam-logo.ico")
        self.assertEqual(by_label["SteamDB"]["logo_src"], "/static/img/steamdb-logo.svg")
        self.assertEqual(by_label["ProtonDB"]["logo_src"], "/static/img/protondb-logo.png")
        self.assertEqual(
            by_label["PCGamingWiki"]["logo_src"],
            "/static/img/pcgamingwiki-logo.svg",
        )

    def test_item_steam_app_id_backfills_links_without_replacing_existing_ones(self):
        item = Item.objects.create(
            media_id="igdb-stored-steam-id",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="A Game with a stored Steam ID",
            provider_external_ids={"steam_app_id": "1116480"},
        )

        sections = build_detail_link_sections(
            {
                "external_links": {
                    "Steam": "https://store.steampowered.com/app/620/",
                },
            },
            MediaTypes.GAME.value,
            Sources.IGDB.value,
            Sources.IGDB.value,
            item=item,
        )
        entries = sections[-1]["entries"]
        by_label = {entry["label"]: entry for entry in entries}

        self.assertEqual(
            [entry["label"] for entry in entries].count("Steam"),
            1,
        )
        self.assertEqual(
            by_label["Steam"]["url"],
            "https://store.steampowered.com/app/620/",
        )
        self.assertEqual(
            by_label["SteamDB"]["url"],
            "https://steamdb.info/app/1116480/",
        )

class DetailLinkSectionsTraktTests(TestCase):
    def test_adds_trakt_link_from_stored_ids(self):
        item = Item.objects.create(
            media_id="52991",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Frieren",
            provider_external_ids={
                "trakt_slug": "frieren-beyond-journey-s-end",
                "trakt_id": "210970",
            },
        )

        sections = build_detail_link_sections(
            {},
            MediaTypes.TV.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
            item=item,
        )

        external_entries = sections[-1]["entries"]
        self.assertIn(
            ("Trakt", "https://trakt.tv/shows/frieren-beyond-journey-s-end"),
            [(entry["label"], entry["url"]) for entry in external_entries],
        )

    def test_adds_season_trakt_link_through_show_slug(self):
        item = Item.objects.create(
            media_id="81723",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="The Gilded Age Season 1",
            season_number=1,
            provider_external_ids={"trakt_slug": "the-gilded-age"},
        )

        sections = build_detail_link_sections(
            {},
            MediaTypes.SEASON.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
            item=item,
        )

        external_entries = sections[-1]["entries"]
        self.assertIn(
            ("Trakt", "https://trakt.tv/shows/the-gilded-age/seasons/1"),
            [(entry["label"], entry["url"]) for entry in external_entries],
        )

    def test_no_trakt_link_without_stored_ids(self):
        item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Godfather",
        )

        sections = build_detail_link_sections(
            {},
            MediaTypes.MOVIE.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
            item=item,
        )

        labels = [
            entry["label"]
            for section in sections
            for entry in section["entries"]
        ]
        self.assertNotIn("Trakt", labels)


class OtherBookFormatsTests(TestCase):
    """Cross-format links between a user's ebook and audiobook of one work."""

    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth import get_user_model

        cls.user = get_user_model().objects.create_user(username="reader", password="x")
        cls.other_user = get_user_model().objects.create_user(
            username="other", password="x",
        )

    def _book(self, media_id, source, fmt, user=None, **fields):
        from app.models import Book

        item = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.BOOK.value,
            title=fields.pop("title", "Dune"),
            authors=fields.pop("authors", ["Frank Herbert"]),
            format=fmt,
            **fields,
        )
        Book.objects.create(user=user or self.user, item=item, status="Planning")
        return item

    def test_links_ebook_and_audiobook_of_same_work(self):
        from app.detail_builders import build_book_formats

        ebook = self._book("OL1", Sources.OPENLIBRARY.value, "ebook")
        audio = self._book("abs1", Sources.AUDIOBOOKSHELF.value, "audiobook")

        chips = build_book_formats(self.user, ebook)

        self.assertEqual([c["label"] for c in chips], ["eBook", "Audiobook"])
        self.assertIsNone(chips[0]["href"])
        self.assertIn("abs1", chips[1]["href"])
        self.assertEqual(
            [c["label"] for c in build_book_formats(self.user, audio)],
            ["eBook", "Audiobook"],
        )

    def test_plain_book_and_audiobook_list_book_first(self):
        from app.detail_builders import build_book_formats

        audio = self._book("abs5", Sources.AUDIOBOOKSHELF.value, "audiobook")
        self._book("OL5", Sources.OPENLIBRARY.value, "")

        self.assertEqual(
            [c["label"] for c in build_book_formats(self.user, audio)],
            ["Book", "Audiobook"],
        )

    def test_several_audiobooks_are_labelled_by_narrator(self):
        from app.detail_builders import build_book_formats

        ebook = self._book("OL6", Sources.OPENLIBRARY.value, "")
        self._book(
            "abs6", Sources.AUDIOBOOKSHELF.value, "audiobook", narrators=["Ray Porter"],
        )
        self._book(
            "abs7", Sources.AUDIOBOOKSHELF.value, "audiobook", narrators=["Andy Weir"],
        )

        self.assertEqual(
            [c["label"] for c in build_book_formats(self.user, ebook)],
            ["Book", "Audiobook (Ray Porter)", "Audiobook (Andy Weir)"],
        )

    def test_matches_on_isbn_despite_title_difference(self):
        from app.detail_builders import build_book_formats

        ebook = self._book(
            "OL2", Sources.OPENLIBRARY.value, "ebook", isbn=["978-0-441-17271-9"],
        )
        self._book(
            "abs2",
            Sources.AUDIOBOOKSHELF.value,
            "audiobook",
            title="Dune (Unabridged)",
            authors=[],
            isbn=["9780441172719"],
        )

        self.assertEqual(len(build_book_formats(self.user, ebook)), 2)

    def test_same_title_different_author_is_not_linked(self):
        from app.detail_builders import build_book_formats

        ebook = self._book("OL3", Sources.OPENLIBRARY.value, "ebook")
        self._book(
            "abs3", Sources.AUDIOBOOKSHELF.value, "audiobook", authors=["Someone Else"],
        )

        self.assertEqual(build_book_formats(self.user, ebook), [])

    def test_ignores_other_users_books_and_never_merges_items(self):
        from app.detail_builders import build_book_formats

        ebook = self._book("OL4", Sources.OPENLIBRARY.value, "ebook")
        self._book(
            "abs4", Sources.AUDIOBOOKSHELF.value, "audiobook", user=self.other_user,
        )

        self.assertEqual(build_book_formats(self.user, ebook), [])
        self.assertEqual(Item.objects.filter(title="Dune").count(), 2)


class DetailLinkSectionsPlexDiscoverTests(TestCase):
    """The catalog chip, distinct from the server copy under Players."""

    def setUp(self):
        cache.clear()
        self.viewer = get_user_model().objects.create_user(
            username="plex-viewer", password="pw"
        )

    def _labels(self, media_id="603", media_type=MediaTypes.MOVIE.value):
        sections = build_detail_link_sections(
            {"media_id": media_id},
            media_type,
            Sources.TMDB.value,
            Sources.TMDB.value,
            viewer=self.viewer,
        )
        return {
            entry["label"]: entry["url"]
            for section in sections
            for entry in section["entries"]
        }

    def test_adds_discover_link_from_the_route_cache(self):
        remember_cached_cloud_key(
            Sources.TMDB.value, MediaTypes.MOVIE.value, "603", "cloud123"
        )
        self.assertEqual(
            self._labels()["Plex"],
            "https://app.plex.tv/desktop/#!/provider/tv.plex.provider.discover"
            "/details?key=%2Flibrary%2Fmetadata%2Fcloud123",
        )

    def test_no_discover_link_without_a_cached_key(self):
        self.assertNotIn("Plex", self._labels())

    def test_discover_link_renders_for_a_logged_out_view(self):
        """The catalog chip is a public link, like the Rotten Tomatoes chip."""
        remember_cached_cloud_key(
            Sources.TMDB.value, MediaTypes.MOVIE.value, "603", "cloud123"
        )
        sections = build_detail_link_sections(
            {"media_id": "603"},
            MediaTypes.MOVIE.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
            viewer=None,
        )
        labels = {
            entry["label"]
            for section in sections
            for entry in section["entries"]
        }
        self.assertIn("Plex", labels)

    def test_a_remembered_miss_renders_nothing(self):
        remember_cloud_key_miss(Sources.TMDB.value, MediaTypes.MOVIE.value, "603")
        self.assertNotIn("Plex", self._labels())

    def test_deferred_links_create_an_empty_external_links_section(self):
        """A pending slot needs the section even with no chips yet."""
        sections = build_detail_link_sections(
            {"media_id": "603"},
            MediaTypes.TV.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
            viewer=self.viewer,
            deferred_links=True,
        )
        external = [s for s in sections if s["title"] == "External links"]
        self.assertEqual(len(external), 1)
        self.assertEqual(external[0]["entries"], [])

    def test_no_external_links_section_without_deferred_links(self):
        sections = build_detail_link_sections(
            {"media_id": "603"},
            MediaTypes.TV.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
            viewer=self.viewer,
        )
        self.assertEqual(
            [s for s in sections if s["title"] == "External links"], []
        )

    def test_discover_brand_is_distinct_from_the_server_copy(self):
        """The catalog chip must not be hidden by the Players -> Plex link."""
        discover = _build_detail_link_entry(
            "Plex", "https://app.plex.tv/x", "plexdiscover"
        )
        server = _build_detail_link_entry("Plex", "https://app.plex.tv/y", "plex")
        self.assertEqual(discover["brand"], "plexdiscover")
        self.assertEqual(server["brand"], "plex")
        self.assertEqual(discover["chip_classes"], server["chip_classes"])
        self.assertEqual(discover["logo_src"], server["logo_src"])


class PlexExtrasUrlTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="plex-url-user", password="pw"
        )

    def test_builds_for_a_tmdb_title_with_a_connected_account(self):
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.assertEqual(
            build_plex_extras_url(
                self.user, Sources.TMDB.value, MediaTypes.MOVIE.value, 603
            ),
            reverse("plex_extras", kwargs={"media_type": "movie", "media_id": 603})
            + "?source=tmdb",
        )

    def test_builds_for_mal_anime_with_a_connected_account(self):
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.assertEqual(
            build_plex_extras_url(
                self.user, Sources.MAL.value, MediaTypes.ANIME.value, 52991
            ),
            reverse(
                "plex_extras", kwargs={"media_type": "anime", "media_id": 52991}
            )
            + "?source=mal",
        )

    def test_builds_without_a_plex_account(self):
        """The chip is a public link, so it builds for account-less visitors."""
        self.assertEqual(
            build_plex_extras_url(
                self.user, Sources.TMDB.value, MediaTypes.MOVIE.value, 603
            ),
            reverse("plex_extras", kwargs={"media_type": "movie", "media_id": 603})
            + "?source=tmdb",
        )

    def test_builds_for_anonymous_and_public_views(self):
        """Anonymous views render the chip inline like any other page."""
        self.assertEqual(
            build_plex_extras_url(
                None, Sources.TMDB.value, MediaTypes.MOVIE.value, 603
            ),
            reverse("plex_extras", kwargs={"media_type": "movie", "media_id": 603})
            + "?source=tmdb",
        )

    def test_skips_secondary_fragments(self):
        self.assertIsNone(
            build_plex_extras_url(
                self.user,
                Sources.TMDB.value,
                MediaTypes.MOVIE.value,
                603,
                secondary=True,
            )
        )

    def test_skips_unsupported_sources_and_media_types(self):
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.assertIsNone(
            build_plex_extras_url(
                self.user, Sources.MAL.value, MediaTypes.MOVIE.value, 52991
            )
        )
        self.assertIsNone(
            build_plex_extras_url(
                self.user, Sources.TVDB.value, MediaTypes.ANIME.value, 52991
            )
        )
        self.assertIsNone(
            build_plex_extras_url(
                self.user, Sources.TMDB.value, MediaTypes.GAME.value, 603
            )
        )


class DetailLinkSectionsLetterboxdTests(TestCase):
    def test_provider_and_builder_spell_the_link_alike_so_it_appears_once(self):
        sections = build_detail_link_sections(
            {
                "media_id": "27205",
                "external_links": tmdb.get_external_links({}, tmdb_id="27205"),
            },
            MediaTypes.MOVIE.value,
            Sources.TMDB.value,
            Sources.TMDB.value,
        )
        labels = [entry["label"] for s in sections for entry in s["entries"]]
        self.assertEqual(labels.count("Letterboxd"), 1)
