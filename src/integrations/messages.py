"""Localize stored integration notices when the viewer opens the page."""

import re

from django.utils.translation import gettext, gettext_noop, ngettext

from integrations.rating_services import SERVICES

# Workers keep English results. Only interpolate fields we recognise, leaving
# titles, library names, server paths and unexpected errors intact.
_RATING_NAMES = frozenset(service.label for service in SERVICES.values())
_RATING_ERRORS = (
    gettext_noop("%(name)s could not be reached."),
    gettext_noop("%(name)s does not have this title."),
    gettext_noop("%(name)s rejected the login. Connect it again."),
    gettext_noop("%(name)s is busy. Floppy will try again."),
    gettext_noop("%(name)s sent a reply Floppy could not read."),
    gettext_noop("%(name)s returned an incomplete list."),
)
_SERVER = r"(?P<name>BookOrbit|Kavita|Komga|RomM|Vestigo)"


def _service_error(value):
    """Recognise shared rating and self-hosted service failures."""
    name, _, detail = value.partition(" ")
    if name in _RATING_NAMES:
        for message in _RATING_ERRORS:
            if message.removeprefix("%(name)s ") == detail:
                return gettext(message) % {"name": name}
        if match := re.fullmatch(r"refused the request \((\d{3})\)\.", detail):
            return gettext("%(name)s refused the request (%(status)s).") % {
                "name": name,
                "status": match[1],
            }
    if match := re.fullmatch(r"Could not reach " + _SERVER + r": (?P<error>.+)", value):
        return gettext("Could not reach %(name)s: %(error)s") % match.groupdict()
    if match := re.fullmatch(
        r"Could not reach " + _SERVER + r" \((?P<error>\w+)\)", value
    ):
        return gettext("Could not reach %(name)s (%(error)s)") % match.groupdict()
    if match := re.fullmatch(_SERVER + r" API key is invalid or unauthorized", value):
        return (
            gettext("%(name)s API key is invalid or unauthorized") % match.groupdict()
        )
    if match := re.fullmatch(
        _SERVER + r" request failed \((?P<status>\d{3})\) for (?P<path>/.+)", value
    ):
        return (
            gettext("%(name)s request failed (%(status)s) for %(path)s")
            % match.groupdict()
        )
    if match := re.fullmatch(
        _SERVER + r" returned an unreadable response for (?P<path>/.+)", value
    ):
        return (
            gettext("%(name)s returned an unreadable response for %(path)s")
            % match.groupdict()
        )
    if match := re.fullmatch(r"Connect " + _SERVER + r" before importing", value):
        return gettext("Connect %(name)s before importing") % match.groupdict()
    if match := re.fullmatch(
        r"Could not match " + _SERVER + r" item (?P<title>.+)", value
    ):
        return gettext("Could not match %(name)s item %(title)s") % match.groupdict()
    return None


def _book_notice(value):
    """Recognise Calibre catalog rows and Komga library warnings."""
    if match := re.fullmatch(r"Row (\d+): no title, so it was skipped\.", value):
        return gettext("Row %(number)s: no title, so it was skipped.") % {
            "number": match[1]
        }
    if match := re.fullmatch(
        r"Row (?P<number>\d+) \((?P<title>.+)\): (?P<error>.+)", value
    ):
        return gettext("Row %(number)s (%(title)s): %(error)s") % match.groupdict()
    if value.endswith(". Run the import again later."):
        return gettext("%(detail)s. Run the import again later.") % {
            "detail": value.removesuffix(". Run the import again later."),
        }
    suffix = (
        ": not found on Hardcover or Open Library, so it was added as a manual book."
    )
    if value.endswith(suffix):
        return gettext(
            "%(title)s: not found on Hardcover or Open Library, so it was added as a manual book."
        ) % {"title": value.removesuffix(suffix)}
    if match := re.fullmatch(
        r"Skipped library (.+): (Books|Comics|Manga) turned off in Media types", value
    ):
        return gettext(
            "Skipped library %(name)s: %(kind)s turned off in Media types"
        ) % {"name": match[1], "kind": gettext(match[2])}
    if match := re.fullmatch(
        r"Kept your edited entry for (.+)\. Remove it and sync again to import it "
        r"under the library's new type\.",
        value,
    ):
        return gettext(
            "Kept your edited entry for %(title)s. Remove it and sync again to import "
            "it under the library's new type."
        ) % {"title": match[1]}
    if match := re.fullmatch(
        r"Could not tell chapters from volumes for (.+), so its progress was not counted",
        value,
    ):
        return gettext(
            "Could not tell chapters from volumes for %(title)s, so its progress was not counted"
        ) % {"title": match[1]}
    if match := re.fullmatch(r"Comic Vine could not identify Komga series (.+)", value):
        return gettext("Comic Vine could not identify Komga series %(title)s") % {
            "title": match[1]
        }
    return None


def translate_integration_message(value):
    """Render a saved notice or a connection error in the viewer's language."""
    if not isinstance(value, str) or not value:
        return value
    if match := re.fullmatch(r"Could not match RomM game (.+)", value):
        return gettext("Could not match RomM game %(title)s") % {"title": match[1]}
    if match := re.fullmatch(r"Could not read game (\d+) from RomM", value):
        return gettext("Could not read game %(id)s from RomM") % {"id": match[1]}
    if match := re.fullmatch(r"(\d{1,18}) history entries couldn't be read\.", value):
        return ngettext(
            "%(count)s history entry couldn't be read.",
            "%(count)s history entries couldn't be read.",
            int(match[1]),
        ) % {"count": match[1]}
    if match := re.fullmatch(r"TubeHaus sync failed: (.+)", value):
        return gettext("TubeHaus sync failed: %(error)s") % {"error": gettext(match[1])}
    return _service_error(value) or _book_notice(value) or gettext(value)
