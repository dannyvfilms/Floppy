"""Translate the plain text saved by Trakt imports when the viewer opens Activity."""

import re

from django.utils.translation import gettext, gettext_noop

from integrations.imports.trakt_export_report import STAGE_LABELS

# Keep the worker's English text and stored media titles independent of the UI language.
_SECTIONS = {label.lower(): label for label in STAGE_LABELS.values()}
_SECTIONS["saving"] = gettext_noop("Saving")
_REASONS = (
    gettext_noop("already in your library"),
    gettext_noop("removed by you earlier"),
    gettext_noop("repeated in the file"),
    gettext_noop("of a media type you left out"),
    gettext_noop("listed twice in the file"),
    gettext_noop("combined with a nearby watch"),
    gettext_noop("you chose to ignore it"),
    gettext_noop("no TMDB match"),
    gettext_noop("not found on TMDB"),
    gettext_noop("ran out of time"),
    gettext_noop("unexpected error"),
    gettext_noop("media type not chosen"),
    gettext_noop("you removed it from your library"),
    gettext_noop("empty note"),
    gettext_noop("no watched episode to rate"),
    gettext_noop("already tracked as anime on MyAnimeList"),
)
_NOTICES = (
    gettext_noop("Preview only. Nothing was changed."),
    gettext_noop("- Some runtimes are not known yet, so 3 hours was assumed."),
    gettext_noop("- A finished show may also get watches filled in for episodes not in the file."),
    gettext_noop("Overwrite: no titles you track would be replaced."),
    gettext_noop("The uploaded file is not a valid Trakt export archive."),
    gettext_noop("The Trakt export archive is too large to import."),
    gettext_noop("Your watches, ratings and watchlist were saved, but your lists were not. Your earlier Trakt lists are unchanged. Import the same file again with Only new items to retry."),
)

# Match complete lines from trakt_export_preview and trakt_export_report. The
# final names field is data, even when a title is itself an English UI label.
_REPORT_LINES = (
    (r"Watch history: (\d+) in the file, (\d+) would be added\.",
     gettext_noop("Watch history: %s in the file, %s would be added.")),
    (r"Collection: (\d+) movies and shows in the file\.",
     gettext_noop("Collection: %s movies and shows in the file.")),
    (r"Lists: (\d+) would be written from the file\.",
     gettext_noop("Lists: %s would be written from the file.")),
    (r"- (\d+) repeat watch(?:es)? would be combined with a nearby one: (?P<names>.+)",
     gettext_noop("- %s repeat watches would be combined with a nearby one: %s")),
    (r"- (\d+) with no TMDB number, matched by title if possible: (?P<names>.+)",
     gettext_noop("- %s with no TMDB number, matched by title if possible: %s")),
    (r"Overwrite: (\d+) titles? would be deleted and rebuilt from the file, including (\d+) stored watch(?:es)?: (?P<names>.+)",
     gettext_noop("Overwrite: %s titles would be deleted and rebuilt from the file, including %s stored watches: %s")),
    (r"- (.+) would be deleted \((\d+) items?\)\.",
     gettext_noop("- %s would be deleted (%s items).")),
    (r"- (.+) would be replaced and lose (\d+) items?: (?P<names>.+)",
     gettext_noop("- %s would be replaced and lose %s items: %s")),
    (r"- (.+) would be replaced\.", gettext_noop("- %s would be replaced.")),
    (r"(.+): could not be read, skipped\.", gettext_noop("%s: could not be read, skipped.")),
    (r"(.+): unexpected contents, skipped\.", gettext_noop("%s: unexpected contents, skipped.")),
)


def _names(text):
    """Only translate metadata appended by the report, never look up a title."""
    text = re.sub(
        r", watched (\d{4}-\d{2}-\d{2} \d{2}:\d{2})(?=; |$)",
        lambda match: gettext(", watched %s") % match[1],
        text,
    )
    return re.sub(r"; and (\d+) more$", lambda match: gettext("; and %s more") % match[1], text)


def _section(label, text):
    if match := re.fullmatch(r"(\d+) in the file, (\d+) for titles you already track \((skipped|rebuilt)\)\.", text):
        message = (
            gettext("%s: %s in the file, %s for titles you already track (skipped).")
            if match[3] == "skipped"
            else gettext("%s: %s in the file, %s for titles you already track (rebuilt).")
        )
        return message % (gettext(label), match[1], match[2])
    if match := re.fullmatch(r"(\d+) in the file, (\d+) imported, (\d+) skipped, (\d+) unresolved(?:, (\d+) not reached)?\.", text):
        values = (gettext(label), *match.groups()[:4])
        if match[5]:
            return gettext("%s: %s in the file, %s imported, %s skipped, %s unresolved, %s not reached.") % (*values, match[5])
        return gettext("%s: %s in the file, %s imported, %s skipped, %s unresolved.") % values
    return None


def translate_trakt_line(line):
    """Leave unknown formats, foreign diagnostics and unrecognized reasons alone."""
    if not isinstance(line, str) or not line:
        return None
    if line in _NOTICES:
        return gettext(line)
    label, _, rest = line.partition(": ")
    if label in STAGE_LABELS.values() and (result := _section(label, rest)):
        return result
    if (match := re.fullmatch(r"- (\d+) (.+)", line)) and match[2] in _REASONS:
        return gettext("- %(count)s %(reason)s") % {"count": match[1], "reason": gettext(match[2])}
    match = re.fullmatch(r"- (Skipped|Unresolved), ([^(]+) \((\d+)\): (.+)", line)
    if match and match[2] in _REASONS:
        status = gettext("Skipped") if match[1] == "Skipped" else gettext("Unresolved")
        return gettext("- %s, %s (%s): %s") % (status, gettext(match[2]), match[3], _names(match[4]))
    for pattern, message in _REPORT_LINES:
        if match := re.fullmatch(pattern, line):
            translated = gettext(message)
            if translated == message:
                return line
            if "names" in match.groupdict():
                return translated % (*match.groups()[:-1], _names(match["names"]))
            return translated % match.groups()
    if line.startswith("The import stopped during "):
        stage, _, details = line.removeprefix("The import stopped during ").partition(". ")
        if stage in _SECTIONS:
            for sentence in (
                gettext_noop("An unexpected error stopped it."),
                gettext_noop("Nothing was saved from your watches, ratings or watchlist."),
                gettext_noop("Some collection entries may already be saved."),
                gettext_noop("Your watches, ratings and watchlist were saved."),
                gettext_noop("Fix the problem, then import the same file again with Only new items."),
            ):
                details = details.replace(sentence, gettext(sentence))
            return gettext("The import stopped during %s. %s") % (gettext(_SECTIONS[stage]).lower(), details)
    return None
