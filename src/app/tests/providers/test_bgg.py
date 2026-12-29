"""Board game titles in the viewer's metadata language (issue #1779)."""

from unittest.mock import patch
from xml.etree import ElementTree as ET

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from app.providers import bgg, services


def _edition(title, languages, year):
    links = "".join(f'<link type="language" value="{name}"/>' for name in languages)
    return (
        '<item type="boardgameversion">'
        f'<canonicalname value="{title}"/>'
        f'<name type="primary" value="{languages[0]} edition"/>'
        f'<yearpublished value="{year}"/>{links}</item>'
    )


def _thing(editions=()):
    versions = f"<versions>{''.join(editions)}</versions>" if editions else ""
    return ET.fromstring(
        '<items><item type="boardgame" id="13">'
        f'<name type="primary" value="Catan"/>{versions}</item></items>'
    )


CATAN = _thing(
    [
        _edition("Die Siedler von Catan", ["German"], 1995),
        _edition("Die Siedler von Catan", ["German"], 2003),
        _edition("Catan: Das Spiel", ["German"], 2025),
        _edition("Die Siedler von Catan", ["English", "French", "German"], 2011),
        _edition("Catan", ["English", "French"], 2012),
        _edition("Kolonisten", ["Dutch", "English"], 2000),
    ]
)


class BoardGameLocalizedTitleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.enterContext(patch("app.providers.credentials.get", return_value="t"))
        self.request = self.enterContext(
            patch("app.providers.services.api_request", return_value=CATAN),
        )

    def test_language_picks_the_box_title_and_keeps_the_english_one(self):
        data = bgg.boardgame("13", "de-DE")

        self.assertEqual(data["title"], "Die Siedler von Catan")
        self.assertEqual(data["localized_title"], "Die Siedler von Catan")
        self.assertEqual(data["original_title"], "Catan")
        self.assertNotIn("localized_names", data)

    def test_english_asks_for_no_editions_and_keeps_the_primary_name(self):
        data = bgg.boardgame("13", "en")

        self.assertEqual(data["title"], "Catan")
        self.assertNotIn("versions", self.request.call_args.kwargs["params"])

    def test_cached_english_payload_is_refetched_once_for_another_language(self):
        bgg.boardgame("13")
        bgg.boardgame("13", "de")
        bgg.boardgame("13", "nl")
        bgg.boardgame("13", "en")

        self.assertEqual(self.request.call_count, 2)

    def test_multilingual_boxes_only_fill_gaps(self):
        # French has no edition of its own and one shared box uses the English
        # name, so German must not leak into it.
        self.assertEqual(bgg.boardgame("13", "fr")["title"], "Catan")
        self.assertEqual(bgg.boardgame("13", "nl")["title"], "Kolonisten")
        self.assertEqual(bgg.boardgame("13", "pl")["title"], "Catan")

    def test_dispatcher_uses_the_viewers_metadata_language(self):
        user = get_user_model().objects.create_user(
            username="german",
            metadata_language="de",
        )

        data = services.get_media_metadata("boardgame", "13", "bgg", user=user)

        self.assertEqual(data["title"], "Die Siedler von Catan")
