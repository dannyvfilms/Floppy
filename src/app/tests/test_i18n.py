"""Language selection and presentation must not change stored media identities."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.template import engines
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from app.filter_bar import DEFAULT_RELATIVE_UNITS
from app.forms import MovieForm
from app.middleware import UserLanguageMiddleware
from app.models import MediaTypes, Status
from app.templatetags.app_tags import (
    long_unit,
    media_status_readable,
    media_type_readable,
    media_type_readable_plural,
    month_abbreviation,
    progress_unit_label,
    translate_activity_text,
)


class GermanPresentationTests(SimpleTestCase):
    """Exercise real catalogs and template compilation rather than copied strings."""

    def test_module_level_filter_units_follow_the_active_language(self):
        with translation.override("de"):
            german = str(DEFAULT_RELATIVE_UNITS[0][1])
        with translation.override("en"):
            self.assertEqual(str(DEFAULT_RELATIVE_UNITS[0][1]), "Days")
        self.assertNotEqual(german, "Days")

    def test_labels_are_localized_without_changing_status_values(self):
        with translation.override("de"):
            self.assertEqual(media_type_readable(MediaTypes.MOVIE), "Film")
            self.assertEqual(media_type_readable_plural(MediaTypes.BOOK), "Bücher")
            self.assertEqual(media_status_readable(Status.PLANNING), "Geplant")
            choices = dict(MovieForm().fields["status"].choices)
            self.assertEqual(choices["Planning"], "Geplant")
            self.assertEqual(Status.PLANNING.value, "Planning")
            self.assertEqual(MediaTypes.MOVIE.label, "Movie")

    def test_reworded_messages_render_from_compiled_german_catalog(self):
        """Punctuation-only source edits retain their existing translations."""
        template = engines["django"].from_string(
            '{% load i18n %}'
            '{% translate "Welcome to Floppy: create your first account" %}'
            '|{% translate "Provider search results (shared instance-wide)" %}',
        )
        with translation.override("de"):
            html = template.render()
        self.assertIn("Willkommen bei Floppy: erstelle dein erstes Konto", html)
        self.assertIn("Suchergebnisse der Datenanbieter", html)
        self.assertNotIn("Provider search results", html)

    def test_progress_units_have_german_plurals_and_stable_raw_values(self):
        with translation.override("de"):
            for media_type, singular, plural, raw in (
                (MediaTypes.SEASON, "Folge", "Folgen", "Episode"),
                (MediaTypes.BOOK, "Seite", "Seiten", "Page"),
                (MediaTypes.MANGA, "Kapitel", "Kapitel", "Chapter"),
                (MediaTypes.MUSIC, "Wiedergabe", "Wiedergaben", "Play"),
            ):
                with self.subTest(media_type=media_type):
                    self.assertEqual(progress_unit_label(media_type, 1), singular)
                    self.assertEqual(progress_unit_label(media_type, 2), plural)
                    self.assertEqual(long_unit(media_type), raw)

    def test_all_application_templates_compile(self):
        engine = engines["django"].engine
        for path in (settings.BASE_DIR / "templates").rglob("*.html"):
            with self.subTest(template=str(path)):
                engine.from_string(path.read_text())

    def test_language_does_not_leak_to_next_request(self):
        factory = RequestFactory()
        middleware = UserLanguageMiddleware(
            lambda request: HttpResponse(translation.gettext("Home"))
        )
        german_request = factory.get("/", HTTP_ACCEPT_LANGUAGE="en")
        german_request.user = SimpleNamespace(is_authenticated=True, ui_language="de")
        self.assertEqual(middleware(german_request).content, b"Startseite")
        english_request = factory.get("/", HTTP_ACCEPT_LANGUAGE="en")
        english_request.user = SimpleNamespace(is_authenticated=False)
        self.assertEqual(middleware(english_request).content, b"Home")


class GermanPreferencesTests(TestCase):
    """Check language changes across settings, HTML, and JavaScript requests."""

    def test_saved_language_controls_html_and_javascript(self):
        user = get_user_model().objects.create_user(username="language-test")
        self.client.force_login(user)
        response = self.client.post(reverse("preferences"), {"ui_language": "de"})
        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.ui_language, "de")
        response = self.client.get(reverse("preferences"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(response, '<html lang="de"')
        self.assertContains(response, "Einstellungen")
        self.assertContains(response, reverse("javascript-catalog"))
        catalog = self.client.get(reverse("javascript-catalog"))
        self.assertContains(catalog, "Heute")
        self.assertIn("no-store", catalog.headers["Cache-Control"])

    def test_anonymous_catalog_uses_browser_language(self):
        response = self.client.get(
            reverse("javascript-catalog"), HTTP_ACCEPT_LANGUAGE="de-DE,de;q=0.9"
        )
        self.assertContains(response, "Heute")
        english = self.client.get(
            reverse("javascript-catalog"), HTTP_ACCEPT_LANGUAGE="en"
        )
        self.assertNotContains(english, "Heute")


class FilterMenuCatalogTests(TestCase):
    """The shared filter menu's JavaScript labels are in the JS catalogs."""

    def test_every_filter_state_label_is_translated(self):
        source = (
            Path(settings.BASE_DIR) / "static" / "js" / "libraryFilterState.js"
        ).read_text()
        messages = set(re.findall(r"gettext\('([^']*)'\)", source))
        self.assertIn("All Types", messages)
        for language in ("de", "fr"):
            response = self.client.get(
                reverse("javascript-catalog"), HTTP_ACCEPT_LANGUAGE=language
            )
            catalog = json.loads(
                re.search(r"const newcatalog = (\{.*?\});", response.text, re.DOTALL)[1],
            )
            with self.subTest(language=language):
                self.assertEqual(messages - catalog.keys(), set())


class FrenchPresentationTests(SimpleTestCase):
    """French catalogs localize labels and use its own plural rule."""

    def test_labels_are_localized_without_changing_status_values(self):
        with translation.override("fr"):
            self.assertEqual(media_type_readable(MediaTypes.MOVIE), "Film")
            self.assertEqual(media_status_readable(Status.PLANNING), "Prévu")
            choices = dict(MovieForm().fields["status"].choices)
            self.assertEqual(choices["Planning"], "Prévu")
            self.assertEqual(Status.PLANNING.value, "Planning")

    def test_progress_units_treat_zero_as_singular(self):
        # French uses plural=(n > 1), unlike German and English.
        with translation.override("fr"):
            self.assertEqual(progress_unit_label(MediaTypes.SEASON, 0), "Épisode")
            self.assertEqual(progress_unit_label(MediaTypes.SEASON, 1), "Épisode")
            self.assertEqual(progress_unit_label(MediaTypes.SEASON, 2), "Épisodes")


class FrenchPreferencesTests(TestCase):
    """Check a saved French preference across HTML and JavaScript requests."""

    def test_saved_language_controls_html_and_javascript(self):
        user = get_user_model().objects.create_user(username="french-language-test")
        self.client.force_login(user)
        response = self.client.post(reverse("preferences"), {"ui_language": "fr"})
        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.ui_language, "fr")
        response = self.client.get(reverse("preferences"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(response, '<html lang="fr"')
        self.assertContains(response, "Paramètres")
        catalog = self.client.get(reverse("javascript-catalog"))
        self.assertContains(catalog, "Aujourd'hui")


class SpanishPresentationTests(SimpleTestCase):
    """Common Spanish screens use compiled catalogs without changing stored values."""

    def test_common_screen_labels_are_translated(self):
        with translation.override("es"):
            for message in (
                "Completed Items", "Average Rating", "Most Active Day",
                "Your History", "Watched once", "No results found",
                "Save appearance", "Refresh statistics",
            ):
                with self.subTest(message=message):
                    self.assertNotEqual(translation.gettext(message), message)
            self.assertEqual(Status.COMPLETED.value, "Completed")
            self.assertEqual(media_status_readable(Status.COMPLETED), "Completado")

    def test_cached_recap_label_translates_at_render_time(self):
        """The Statistics hero's cards are built per request, from labels cached in English."""
        from app.statistics_views import _statistics_highlights_model

        highlights = {
            "today_card": {"label": "TODAY IN HISTORY", "entry": {"title": "Alien"}},
        }
        with translation.override("es"):
            cards = _statistics_highlights_model(highlights, None)
        self.assertEqual(cards[0]["label"], "HOY EN LA HISTORIA")
        self.assertEqual(highlights["today_card"]["label"], "TODAY IN HISTORY")

    def test_cached_activity_labels_translate_without_rebuilding_statistics(self):
        with translation.override("es"):
            self.assertEqual(month_abbreviation("Jan"), "Ene")
            self.assertEqual(month_abbreviation("Aug"), "Ago")
            self.assertEqual(month_abbreviation(""), "")
            self.assertEqual(translate_activity_text("Up 9.8%"), "Sube un 9.8%")
            self.assertEqual(translate_activity_text("Down 2%"), "Baja un 2%")


class EpisodeFeedPluralTests(SimpleTestCase):
    """Countdowns use the selected language's real catalog."""

    def test_day_plurals(self):
        for language, singular, plural in (
            ("de", "Tag", "Tage"),
            ("es", "día", "días"),
            ("fr", "jour", "jours"),
            ("it", "giorno", "giorni"),
        ):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(translation.ngettext("day", "days", 1), singular)
                self.assertEqual(translation.ngettext("day", "days", 2), plural)


class ItalianPlaceholderTests(SimpleTestCase):
    """Compiled Italian messages keep the interpolation values supplied by Django."""

    def test_repaired_messages_accept_runtime_values(self):
        with translation.override("it"):
            for message, values, expected in (
                ("%(format)s series status", {"format": "TV"}, ("TV",)),
                ("%(value_1)s%% done", {"value_1": 75}, ("75%",)),
                (
                    "%(value_1)s %(value_2)s already fully watched from that date. "
                    "Left as is.",
                    {"value_1": "S1", "value_2": "E2"},
                    ("S1", "E2"),
                ),
            ):
                with self.subTest(message=message):
                    localized = translation.gettext(message)
                    self.assertNotEqual(localized, message)
                    rendered = localized % values
                    for value in expected:
                        self.assertIn(value, rendered)


class RussianPresentationTests(SimpleTestCase):
    """Cover both the Russian plural rule and labels that depend on context."""

    def test_season_picker_uses_russian_labels_and_keeps_query_keys(self):
        from app.anime_seasons import anime_seasons_page_model, normalize_query

        query = normalize_query({"season": "spring", "year": "2024"})
        with translation.override("ru"):
            model = anime_seasons_page_model(query, [], 0, None)
        self.assertEqual(model["season"]["label"], "Весна 2024")
        self.assertEqual(model["filters"]["fields"]["releaseSeason"], "spring")
        self.assertEqual(model["labels"]["title"], "Аниме по сезонам")
        with translation.override("en"):
            english = anime_seasons_page_model(query, [], 0, None)
        self.assertEqual(english["season"]["label"], "Spring 2024")

    def test_episode_navigation_translates_labels_and_counts_but_keeps_titles(self):
        context = {
            "source": "tmdb", "media_id": "42", "show_title": "The Show",
            "season_number": 2, "season_title": "Season 2", "season_url": "/s2/",
            "episode_number": 3, "picker_number": 3, "episode_title": "The Garden",
        }
        template = "app/components/detail_episode_nav.html"
        watch = SimpleNamespace(status=Status.COMPLETED.value)
        with translation.override("ru"):
            for count, text in ((1, "Один просмотр"), (2, "2 просмотра"), (11, "11 просмотров"), (21, "21 просмотр")):
                with self.subTest(count=count):
                    context["episode"] = {"history": [watch] * count}
                    html = render_to_string(template, context)
                    self.assertIn("Сезон 2", html)
                    self.assertIn("The Garden • Серия 3", html)
                    self.assertIn(text, html)
            context["season_title"] = "The Return"
            self.assertIn("The Return", render_to_string(template, context))
        with translation.override("en"):
            html = render_to_string(template, context)
            self.assertIn("The Garden • Episode 3", html)
            self.assertIn("Watched 21 times", html)

    def test_stored_import_warnings_keep_provider_titles(self):
        from users.templatetags.user_tags import (
            translate_import_notice,
            translate_import_summary,
        )

        warning = "Could not match RomM game Journey"
        with translation.override("ru"):
            localized = translate_import_notice(warning)
            self.assertIn("Journey", localized)
            self.assertIn("RomM", localized)
            self.assertNotIn("Could not match", localized)
            self.assertEqual(translate_import_summary(warning), localized)
            self.assertEqual(translate_import_notice("Unknown message"), "Unknown message")
        with translation.override("en"):
            self.assertEqual(translate_import_notice(warning), warning)

    def test_jellyfin_library_activity_keeps_counts_and_unknown_messages(self):
        from users.templatetags.user_tags import source_name, translate_import_summary

        result = (
            "Checked 21 movies: 2 new in your collection, 3 updated. "
            "4 had no TMDB, IMDb or TVDB match and were left out. "
            "1 could not be looked up; run the import again."
        )
        with translation.override("ru"):
            self.assertEqual(source_name("jellyfin_library"), "Медиатека Jellyfin")
            summary = translate_import_summary(result)
            self.assertIn("Проверен 21 фильм.", summary)
            self.assertIn("Добавлено в коллекцию — 2, обновлено — 3.", summary)
            self.assertIn("Пропущено 4 фильма", summary)
            self.assertIn("Ошибок при поиске фильмов — 1.", summary)
            self.assertIn("Проверено 12 фильмов", translate_import_summary("Checked 12 movies so far; continuing."))
            self.assertEqual(translate_import_summary("Checked custom data."), "Checked custom data.")
        with translation.override("en"):
            self.assertEqual(translate_import_summary(result), result)

    def test_listenbrainz_activity_localizes_stored_counts(self):
        from users.templatetags.user_tags import translate_import_summary

        with translation.override("ru"):
            for count, label in (
                (1, "новое прослушивание"),
                (2, "новых прослушивания"),
                (5, "новых прослушиваний"),
                (11, "новых прослушиваний"),
                (21, "новое прослушивание"),
            ):
                summary = f"Processed {count} new ListenBrainz listen(s)."
                self.assertEqual(
                    translate_import_summary(summary),
                    f"Обработано {count} {label} из ListenBrainz.",
                )

    def test_season_labels_follow_the_ui_language_and_keep_named_seasons(self):
        from app.templatetags.app_tags import season_card_title

        media = {
            "title": "Example",
            "source": "tvdb",
            "media_id": "259640",
            "season_header_title": "Season 3",
            "season_number": 3,
        }
        options = [
            {**media, "season_number": 0, "season_title": "Specials"},
            {**media, "season_number": 2, "season_title": "Season 2"},
            {**media, "season_number": 3, "season_title": "Alicization"},
        ]
        context = {
            "media": media,
            "season_number": 3,
            "tv": {"related": {"seasons": options}},
            "MediaTypes": MediaTypes,
            "parent_media_type": MediaTypes.TV.value,
        }
        picker = "app/components/detail_season_picker.html"
        with translation.override("ru"):
            markup = render_to_string(picker, context)
            self.assertIn('data-label="Сезон 3"', markup)
            self.assertIn("<span>Сезон 3</span>", markup)
            self.assertIn('data-title="Спецвыпуски"', markup)
            self.assertIn('data-title="Сезон 2"', markup)
            self.assertIn('data-title="Alicization"', markup)
            self.assertIn('data-number="3"', markup)
            self.assertEqual(season_card_title(media), "Example Сезон 3")
            self.assertEqual(season_card_title(options[2]), "Example: Alicization")
        with translation.override("en"):
            self.assertIn('data-label="Season 3"', render_to_string(picker, context))
            self.assertEqual(season_card_title(media), "Example Season 3")

    def test_video_duration_preserves_seconds_in_each_language(self):
        from app.history_processor import _watch_duration

        with translation.override("ru"):
            self.assertEqual(_watch_duration(3723), "1 ч 2 мин 3 с")  # noqa: RUF001 — Cyrillic abbreviation for seconds
            self.assertEqual(_watch_duration(0), "0 с")  # noqa: RUF001 — Cyrillic abbreviation for seconds
        with translation.override("en"):
            self.assertEqual(_watch_duration(3723), "1h 2m 3s")

    def test_manual_music_fields_use_the_current_language_at_render_time(self):
        from app.custom_metadata import FIELD_SPECS, _build_field

        spec = FIELD_SPECS["artist_name"]
        with translation.override("ru"):
            field = _build_field(spec)
            self.assertEqual(field.label, "Исполнитель")
            self.assertEqual(field.widget.attrs["placeholder"], "Введите имя исполнителя")
        with translation.override("en"):
            self.assertEqual(_build_field(spec).label, "Artist")

    def test_token_lifetime_translates_labels_and_keeps_form_values(self):
        from users.templatetags.ui_tags import settings_field

        with translation.override("ru"):
            markup = settings_field("expires_in_days", "Срок действия", value="30")
        for value, label in (("", "Никогда"), ("30", "30 дней"), ("90", "90 дней"), ("365", "1 год")):
            with self.subTest(value=value):
                self.assertIn(f'value="{value}"', markup)
                self.assertIn(label, markup)
        self.assertRegex(markup, r'value="30"[^>]* checked')
        self.assertEqual(markup.count('name="expires_in_days"'), 4)

    def test_one_time_value_is_escaped_and_rendered_once(self):
        from users.templatetags.ui_tags import credential_input

        markup = credential_input("copy-me", "Код", 'example"<tag>')
        self.assertEqual(markup.count("example"), 1)
        self.assertIn("example&quot;&lt;tag&gt;", markup)
        self.assertIn("readonly", markup)
        self.assertNotIn("<tag>", markup)

    def test_related_heading_keeps_english_title_case_and_russian_wording(self):
        from django.template import Context

        from users.templatetags.ui_tags import detail_related

        item = {"media_id": "102", "title": "Test Expansion", "media_type": "game", "source": "igdb"}
        related = {"standalone_expansions": [{"item": item}]}
        context = Context({"media": {"media_type": "game", "related": related}})
        for language, heading in (("en", "Standalone Expansions"), ("ru", "Самостоятельные дополнения")):
            with self.subTest(language=language), translation.override(language):
                markup = detail_related(context)
                self.assertIn(f">{heading}</h2>", markup)
                self.assertIn(">Test Expansion</p>", markup)

    def test_statistics_filter_keeps_translated_columns_and_counts_aligned(self):
        from app.statistics_insights import build_insights
        from app.statistics_scope import scope_statistics_data

        snapshot = {
            "status_distribution": {
                "kinds": ["tv", "movie"],
                "labels": ["TV Show", "Movie"],
                "datasets": [{"label": "Completed", "data": [5, 2]}],
            },
            "score_distribution": {
                "datasets": [
                    {"kind": "tv", "label": "TV Show", "data": [5]},
                    {"kind": "movie", "label": "Movie", "data": [2]},
                ],
            },
            "media_count": {"tv": 5, "movie": 2},
        }
        user = SimpleNamespace(rating_scale_max=10, duration_format="hours_minutes")
        with translation.override("ru"):
            filtered = scope_statistics_data(snapshot, "movie")
            insights = build_insights(filtered, user)
        self.assertEqual(filtered["status_distribution"]["kinds"], ["movie"])
        self.assertEqual(filtered["status_distribution"]["labels"], ["Фильм"])
        self.assertEqual(set(insights["types"]), {"movie"})
        self.assertEqual(insights["types"]["movie"]["completed"], 2)
        self.assertEqual(insights["types"]["movie"]["distribution"], [2])
        self.assertEqual(snapshot["status_distribution"]["kinds"], ["tv", "movie"])
        self.assertEqual(snapshot["score_distribution"]["datasets"][1]["label"], "Movie")

    def test_completion_legend_translates_cached_statuses_without_changing_keys(self):
        from app.statistics_insights import build_insights

        snapshot = {
            "status_distribution": {
                "kinds": ["movie"],
                "datasets": [
                    {"label": "In progress", "data": [2]},
                    {"label": "No status", "data": [1]},
                ],
            },
        }
        user = SimpleNamespace(rating_scale_max=10, duration_format="hours_minutes")
        cases = (
            ("ru", ["В процессе", "Без статуса"]),  # noqa: RUF001 — expected Cyrillic text
            ("en", ["In progress", "No status"]),
        )
        for language, labels in cases:
            with self.subTest(language=language), translation.override(language):
                model = build_insights(snapshot, user)
                self.assertEqual([row["displayLabel"] for row in model["statuses"]], labels)
                self.assertEqual(model["types"]["movie"]["statuses"], {"In progress": 2, "No status": 1})

    def test_statistics_use_media_specific_play_counts(self):
        from app.stats_utils import format_statistics_plays

        with translation.override("ru"):
            self.assertEqual(format_statistics_plays(1, "movie"), "1 просмотр")
            self.assertEqual(format_statistics_plays(2, "boardgame"), "2 партии")
            self.assertEqual(format_statistics_plays(5, "music"), "5 прослушиваний")
            self.assertEqual(format_statistics_plays(21, "podcast"), "21 прослушивание")

    def test_trakt_report_preserves_titles_and_changes_language_at_display_time(self):
        from integrations.imports.trakt_export_report import ImportReport
        from users.templatetags.user_tags import translate_import_summary

        report = ImportReport()
        report.stage = "history"
        report.add_records(2)
        report.begin({"movie": {"title": "Action"}, "watched_at": "2026-04-03T19:00:00Z"})
        report.note("skipped", "already in your library")
        original = report.render()
        with translation.override("ru"):
            summary = translate_import_summary(original)
            self.assertIn("История просмотров", summary)
            self.assertIn("не обработано — 1", summary)
            self.assertIn("уже есть в библиотеке", summary)
            self.assertIn("Action, просмотр 2026-04-03 19:00", summary)
        with translation.override("en"):
            self.assertEqual(translate_import_summary(original), original)

    def test_progress_units_and_import_counts(self):
        from users.templatetags.user_tags import translate_import_summary

        cases = (
            (1, "серия", "фильм"),
            (2, "серии", "фильма"),
            (5, "серий", "фильмов"),
            (11, "серий", "фильмов"),
            (12, "серий", "фильмов"),
            (21, "серия", "фильм"),
            (22, "серии", "фильма"),
            (111, "серий", "фильмов"),
        )
        with translation.override("ru"):
            for count, episodes, movies in cases:
                with self.subTest(count=count):
                    self.assertEqual(progress_unit_label(MediaTypes.SEASON, count), episodes)
                    name = "Movie" if count == 1 else "Movies"
                    self.assertEqual(
                        translate_import_summary(f"Imported {count} {name}."),
                        f"Импортировано {count} {movies}.",
                    )

    def test_context_and_media_labels(self):
        with translation.override("ru"):
            self.assertEqual(media_type_readable_plural(MediaTypes.TV), "Сериалы")
            self.assertEqual(media_type_readable_plural(MediaTypes.SEASON), "Сезоны")
            self.assertEqual(media_status_readable(Status.PLANNING), "В планах")  # noqa: RUF001 — expected Cyrillic text
            self.assertEqual(translation.gettext("Track Episode"), "Отметить серию")
            self.assertEqual(translation.pgettext("podcast", "Track Episode"), "Отметить выпуск")
            self.assertEqual(translation.pgettext("confirmation instruction", "Type"), "Введите")
            self.assertEqual(translation.gettext("Type"), "Тип")
        self.assertEqual(Status.PLANNING.value, "Planning")


class RussianPreferencesTests(TestCase):
    """A saved language must control both server-rendered and interactive labels."""

    def test_access_translates_scope_descriptions_only(self):
        from api.scopes import SCOPE_DESCRIPTIONS

        user = get_user_model().objects.create_user(username="access-ru", ui_language="ru")
        self.client.force_login(user)
        response = self.client.get(reverse("api_settings_user_integration_tokens"))
        self.assertEqual(response.status_code, 200)
        scopes = {row["value"]: row["description"] for row in response.json()["scope_choices"]}
        self.assertEqual(set(scopes), set(SCOPE_DESCRIPTIONS))
        self.assertEqual(scopes["music:read"], "Просматривать сведения об исполнителях, альбомах и треках.")  # noqa: RUF001 — expected Cyrillic text
        self.assertEqual(SCOPE_DESCRIPTIONS["music:read"], "Read artists, albums, and tracks.")

    def test_russian_file_import_keeps_the_csv_field_and_translates_its_label(self):
        user = get_user_model().objects.create_user(username="ru-import", ui_language="ru")
        self.client.force_login(user)
        response = self.client.get(reverse("provider_detail", args=["netflix"]), {"tab": "import"})
        self.assertEqual(response.status_code, 200)
        detail = response.context["provider_detail"]
        tabs = {tab["key"]: tab["label"] for tab in detail["page"]["tabs"]}
        self.assertEqual(tabs["import"], "Импорт")
        upload = detail["fileImport"]
        self.assertEqual(upload["selectLabel"], "Выбрать CSV-файл")
        self.assertEqual(upload["fileField"], "netflix_csv")

    def test_jellyfin_library_import_keeps_the_selected_connection(self):
        from integrations.imports.helpers import encrypt
        from integrations.models import JellyfinAccount

        user = get_user_model().objects.create_user(username="ru-library", ui_language="ru")
        self.client.force_login(user)
        account = JellyfinAccount.objects.create(
            user=user, base_url="https://example.invalid", api_key=encrypt("test-key"),
            jellyfin_user_id="sample", server_id="server",
        )
        response = self.client.get(reverse("provider_detail", args=["jellyfin"]), {"tab": "import"})
        card = response.context["provider_detail"]["fileImports"][0]
        self.assertEqual(card["cardTitle"], "Способ импорта")
        library = next(row for row in card["sources"] if row["value"] == "library")
        self.assertEqual(library["label"], "Медиатека Jellyfin")
        self.assertEqual(library["model"]["submitLabel"], "Импортировать медиатеку")
        self.assertEqual(library["model"]["hidden"]["account_id"], account.pk)
        self.assertEqual(library["model"]["action"], reverse("jellyfin_library_import"))

    def test_listenbrainz_connection_and_stored_errors_follow_the_current_language(self):
        from integrations.models import ListenBrainzAccount

        user = get_user_model().objects.create_user(username="ru-listener", ui_language="ru", music_enabled=True)
        self.client.force_login(user)
        url = reverse("provider_detail", args=["listenbrainz"])
        response = self.client.get(url, {"tab": "connection"})
        account = response.context["provider_detail"]["connection"]["account"]
        self.assertEqual(account["submitLabel"], "Подключить ListenBrainz")
        fields = {field["name"]: field for field in account["fields"]}
        self.assertEqual(fields["username"]["label"], "Имя пользователя ListenBrainz")
        self.assertEqual(fields["token"]["placeholder"], "Токен")
        self.assertEqual(fields["token"]["type"], "password")

        error = "ListenBrainz answered with HTTP 503."
        saved = ListenBrainzAccount.objects.create(
            user=user, username="SampleListener", history_import_status="failed",
            history_import_last_error_message=error,
        )
        response = self.client.get(url, {"tab": "import"})
        payload = response.context["provider_detail"]["accountImport"]
        self.assertEqual(payload["cardTitle"], "Импорт из аккаунта")
        self.assertEqual(response.context["provider_detail"]["fileImport"]["cardTitle"], "Импорт из файла")
        self.assertEqual(payload["error"], "ListenBrainz вернул код HTTP 503.")
        self.assertIn({"label": "Аккаунт", "value": "SampleListener"}, payload["facts"])
        self.assertIn({"label": "Вся история", "value": "Ошибка"}, payload["facts"])
        user.ui_language = "en"
        user.save(update_fields=["ui_language"])
        response = self.client.get(url, {"tab": "import"})
        self.assertEqual(response.context["provider_detail"]["accountImport"]["error"], error)
        saved.refresh_from_db()
        self.assertEqual(saved.history_import_last_error_message, error)

    def test_card_collection_badge_labels_do_not_enable_a_server_sync(self):
        user = get_user_model().objects.create_user(username="ru-cards", ui_language="ru")
        self.client.force_login(user)
        response = self.client.get(reverse("cards_type", kwargs={"media_type": "tv"}))
        props = response.context["cards_props"]
        self.assertEqual(props["labels"]["cornerBadge"], "Значок в левом верхнем углу")
        self.assertEqual(props["labels"]["cornerCollection"], "Коллекция")
        self.assertFalse(props["collectionBadge"])

    def test_trakt_preview_translates_the_choice_and_preserves_submit_values(self):
        user = get_user_model().objects.create_user(username="ru-trakt", ui_language="ru")
        self.client.force_login(user)
        response = self.client.get(reverse("provider_detail", args=["trakt"]), {"tab": "import"})
        sources = response.context["provider_detail"]["fileImport"]["sources"]
        model = next(row["model"] for row in sources if row["value"] == "file")
        fields = {field["name"]: field for field in model["selectFields"]}
        self.assertEqual(fields["preview"]["label"], "Действие")
        for field in ("preview", "keep_plays"):
            self.assertEqual([row["value"] for row in fields[field]["options"]], ["", "1"])
        self.assertEqual(fields["preview"]["options"][1]["label"], "Предпросмотр")

    def test_saved_russian_overrides_an_english_browser(self):
        user = get_user_model().objects.create_user(username="russian-test")
        self.client.force_login(user)
        response = self.client.post(reverse("preferences"), {"ui_language": "ru"})
        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.ui_language, "ru")
        response = self.client.get(reverse("preferences"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(response, '<html lang="ru"')
        self.assertContains(response, "Настройки")
        catalog = self.client.get(reverse("javascript-catalog"), HTTP_ACCEPT_LANGUAGE="en")
        messages = json.loads(
            re.search(r"const newcatalog = (\{.*?\});", catalog.text, re.DOTALL)[1],
        )
        self.assertEqual(messages["Today"], "Сегодня")
        self.assertEqual(messages["All Types"], "Все типы")  # noqa: RUF001 — expected Cyrillic text
        self.assertEqual(messages["board game\x04%(count)s play"][1], "%(count)s партии")
        self.assertEqual(messages["listening\x04%(count)s play"][2], "%(count)s прослушиваний")
