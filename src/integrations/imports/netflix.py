"""Import a Netflix "viewing activity" CSV.

Netflix's export is a two-column, local-language CSV (``Title,Date``) with
no media type, no provider IDs and, for episodes, the season/episode encoded
in the title text.  German rows look like
``"Weeds - Kleine Deals unter Nachbarn: Staffel 8: Es ist Zeit: Teil 2"``
or ``"…: Folge 5"``; English rows use the same structure with ``Season`` /
``Episode`` / ``Limited Series`` / ``Part`` (``"Weeds: Season 8: It's Time"``).
Every row is therefore resolved by TMDB title search the same way TV Time's
import does (see tvtime.py).

Plays are idempotent per (item, day), so re-importing the same file never
doubles a play.  Series rows that carry a season but no episode number are
matched against the TMDB season's episode titles before giving up; rows that
still cannot be resolved automatically (no TMDB hit, an unparseable date, or
genuine ambiguity between candidates) are saved as ``NetflixPendingRow`` for
the interactive review page instead of dropped.
"""

import logging
import re
from collections import Counter
from csv import DictReader
from datetime import datetime, time
from difflib import SequenceMatcher

from billiard.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext_noop

import app
from app.models import (
    TV,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.providers import services
from integrations import import_progress
from integrations.imports import media_types
from integrations.imports.helpers import MediaImportError
from integrations.imports.netflix_export import (
    _decode_csv,
    _episode_title,
    _normalize_rows,
    _split_title,
    detect_language,
    has_english_header,
    is_trailer,
    parse_dates,
)
from integrations.imports.trakt import TraktMetadataResolverMixin
from integrations.matching import normalize_title, title_matches
from integrations.models import NetflixPendingRow

logger = logging.getLogger(__name__)

# A movie whose TMDB title continues the Netflix title with a part label
# only ("Mission: Impossible - Dead Reckoning" for "... Dead Reckoning
# Part One").
_PART_CONTINUATION_RE = re.compile(
    r"^(?:part|teil)\s*(?:\d+|one|two|three|four|five|six)$",
    re.IGNORECASE,
)
# Review-page search results: enough to pick from, few enough to stay one
# TMDB round-trip.
SEARCH_RESULT_LIMIT = 8
# The named-season chain's fuzzy episode bar: the closest-named episode in
# one season must clear the threshold and beat the runner-up.  Calibration
# knobs for provider name drift ("&" vs "and", dropped articles) — tighten
# them if false records ever show up.
FUZZY_EPISODE_THRESHOLD = 0.8
FUZZY_EPISODE_MARGIN = 0.1
# Below the bar above but still worth offering as the starting point when a
# person picks the episode.
GUESS_EPISODE_THRESHOLD = 0.6

# Netflix's own country note, "The Office (U.S.)".  TMDB lists the bare title
# and carries the country separately.
_COUNTRY_NOTE_RE = re.compile(r"\(([A-Z]\.?){2,3}\)$")
_COUNTRY_CODES = {"UK": "GB", "USA": "US"}

# How many shows sharing earlier skips it takes before a new play of the show
# is skipped too: one skipped play says nothing about the rest.
SKIPPED_SHOW_PLAYS = 2
# TMDB was down while matching: try again this much later, this many times.
OUTAGE_RETRY_SECONDS = 1800
OUTAGE_RETRY_ATTEMPTS = 3

# "Episode 4", "Chapter Two", "Pilot" name an episode of almost any show, so
# they never count as evidence for one of several shows.
_GENERIC_EPISODE_RE = re.compile(
    r"^(?:(?:episode|chapter|part|folge|kapitel|teil|episodio|capitulo|capítulo|"
    r"épisode|chapitre|partie|parte|puntata|aflevering|avsnitt|odcinek|jakso)?"
    r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)?"
    r"|pilot|finale|seriesfinale|seasonfinale)$",
)


def _normalize_match(text):
    """Alphanumerics only, so case and punctuation never block a match."""
    return "".join(ch for ch in text.lower() if ch.isalnum())


def _result_id_str(result):
    """Return the provider id of one search result as a string, or None."""
    value = result.get("media_id") or result.get("id")
    return str(value) if value not in (None, "") else None


def _result_title_values(result):
    """Yield every title field a search result can carry."""
    for key in ("title", "original_title", "localized_title", "name", "original_name"):
        if result.get(key):
            yield result[key]


def candidate_payload(result, media_type):
    """Describe one search result the way the review page shows it."""
    image = result.get("image") or ""
    return {
        "id": _result_id_str(result),
        "title": next(_result_title_values(result), ""),
        "year": result.get("year"),
        "image": "" if image == settings.IMG_NONE else image,
        "mediaType": media_type,
    }


class NetflixResolver(TraktMetadataResolverMixin):
    """TMDB search and play recording shared by the importer and review page.

    Stands in for the Trakt-specific state the mixin would otherwise expect:
    no ``external_reference_integration``, so every lookup is a plain title
    search (the same fallback TV Time's import runs through).
    """

    def __init__(self, user, import_run_id=None):
        """Bind the resolver to a user; the mixin needs ``user`` and ``warnings``.

        ``import_run_id`` tags the rows a recorded play creates, so an undo
        can remove exactly what one import run (or its review resolutions)
        wrote.
        """
        self.user = user
        self.warnings = []
        self.import_run_id = import_run_id
        # The language Netflix wrote the export in, when it is known.
        self.export_language = None
        # Whether TMDB failed while matching the current row.
        self.outage = False

    def _search_results(self, title, media_type, language=None):
        """Return page one of the provider search for a title, memoized.

        The app-level TMDB search cache makes repeat calls within one
        import cheap; the memo keeps the parsed list at hand.  A failed
        search is remembered as None, so the row is parked as "TMDB was
        down" rather than "no such title".
        """
        if not hasattr(self, "_netflix_search_memo"):
            self._netflix_search_memo = {}
        key = (media_type, title, language)
        if key not in self._netflix_search_memo:
            extra = {"language": language} if language else {}
            try:
                self._netflix_search_memo[key] = services.search(
                    media_type,
                    title,
                    1,
                    source=Sources.TMDB.value,
                    **extra,
                ).get("results", [])
            except services.ProviderAPIError:
                self._netflix_search_memo[key] = None
        results = self._netflix_search_memo[key]
        if results is None:
            self.outage = True
            return []
        return results

    def _title_matches(self, title, media_type, watched_on=None):
        """Return the works whose title is exactly ``title``.

        TMDB answers in one language at a time, so a title it does not know
        in the configured language is looked up in the export's language and
        in English.  A country note ("(U.S.)") is read as the country it
        names, and a work released after the watch date is never a match.
        """
        matches = []
        for language in (None, *self._match_languages()[1:]):
            matches = title_matches(
                self._search_results(title, media_type, language), title,
            )
            if matches:
                break
        note = _COUNTRY_NOTE_RE.search(title)
        if not matches and note and media_type == MediaTypes.TV.value:
            bare = title[: note.start()].rstrip()
            code = re.sub(r"[^A-Z]", "", note.group(0))
            code = _COUNTRY_CODES.get(code, code)
            matches = [
                match
                for match in title_matches(
                    self._search_results(bare, media_type), bare,
                )
                if code in (match.get("origin_country") or [])
            ]
        return self._released_by(matches, watched_on)

    @staticmethod
    def _released_by(results, watched_on):
        """Drop works that did not exist yet on the day of the play."""
        if watched_on is None:
            return results
        return [
            result
            for result in results
            if not str(result.get("year") or "").isdigit()
            or int(result["year"]) <= watched_on.year
        ]

    def _tracked_show(self, matches):
        """Return the one same-title show already in the user's library.

        Someone who tracks one of two shows called "The Office" watched that
        one.  Two tracked shows, or none, decide nothing.  Films are left
        out: having seen one "Dune" does not make a new play a rewatch.
        """
        tracked = set(
            TV.objects.filter(
                user=self.user,
                item__source=Sources.TMDB.value,
                item__media_id__in=[_result_id_str(match) for match in matches],
            ).values_list("item__media_id", flat=True),
        )
        if len(tracked) != 1:
            return None
        return next(match for match in matches if _result_id_str(match) in tracked)

    def _show_seasons(self, tmdb_id):
        """Return the set of the show's season numbers, memoized."""
        if not hasattr(self, "_netflix_show_seasons"):
            self._netflix_show_seasons = {}
        if tmdb_id not in self._netflix_show_seasons:
            metadata = self._get_metadata(MediaTypes.TV.value, tmdb_id, "")
            seasons = (metadata or {}).get("related", {}).get("seasons", [])
            self._netflix_show_seasons[tmdb_id] = {
                season["season_number"]
                for season in seasons
                if season.get("season_number")
            }
        return self._netflix_show_seasons[tmdb_id]

    def _season_count(self, tmdb_id, season_number):
        """Return how many episodes TMDB lists for one season of a show."""
        if not hasattr(self, "_netflix_season_count"):
            self._netflix_season_count = {}
        key = (tmdb_id, season_number)
        if key not in self._netflix_season_count:
            metadata = self._get_metadata(MediaTypes.TV.value, tmdb_id, "")
            seasons = (metadata or {}).get("related", {}).get("seasons", [])
            entry = next(
                (
                    season
                    for season in seasons
                    if season.get("season_number") == season_number
                ),
                None,
            )
            self._netflix_season_count[key] = (
                entry.get("episode_count", 0) if entry else 0
            )
        return self._netflix_season_count[key]

    def _season_episode_names(self, tmdb_id, season_number, title="",
                              language=None):
        """Return ``{episode_number: normalized name}`` for one season.

        An empty mapping means the season is absent from the provider,
        which callers treat like a missing season.
        """
        metadata = self._get_metadata(
            MediaTypes.SEASON.value, tmdb_id, title, season_number,
            language=language,
        )
        if not metadata:
            return {}
        return {
            episode["episode_number"]: _normalize_match(
                episode.get("name") or episode.get("title") or ""
            )
            for episode in metadata.get("episodes", [])
        }

    def _match_languages(self):
        """Languages for matching names, the configured one first.

        The export's own language follows, then English, since TMDB's
        English data is the most complete.
        """
        return tuple(
            dict.fromkeys(
                language
                for language in (settings.TMDB_LANG, self.export_language, "en")
                if language
            ),
        )

    def _season_names_candidates(self, tmdb_id, season_number, target,
                                  title=""):
        """Yield one season's episode names, configured language first.

        The fallback language follows only when the configured language
        does not name the target at all: a language that names it is the
        authoritative one for that row.
        """
        names = self._season_episode_names(tmdb_id, season_number, title)
        yield names
        if not names or any(name == target for name in names.values()):
            return
        for language in self._match_languages()[1:]:
            yield self._season_episode_names(
                tmdb_id, season_number, title, language,
            )

    def _episode_name_agrees(self, tmdb_id, season_number, episode_number,
                              target):
        """Whether one episode's TMDB name matches ``target``.

        The configured language decides; the fallback language gets one
        extra chance when the configured one does not name it.
        """
        if self._season_episode_names(tmdb_id, season_number).get(
            episode_number,
        ) == target:
            return True
        return any(
            self._season_episode_names(
                tmdb_id, season_number, "", language,
            ).get(episode_number)
            == target
            for language in self._match_languages()[1:]
        )

    def _seasons_for_episode(self, tmdb_id, episode_number, target):
        """Return the seasons of a show that carry episode ``episode_number``.

        With a ``target``, the episode's TMDB name must agree as well; this
        keeps a show that reuses episode numbers across seasons from
        collapsing into a guess.
        """
        seasons = []
        for season_number in sorted(self._show_seasons(tmdb_id)):
            if self._season_count(tmdb_id, season_number) < episode_number:
                continue
            if target is not None and not self._episode_name_agrees(
                tmdb_id, season_number, episode_number, target,
            ):
                continue
            seasons.append(season_number)
        return seasons

    def _part_continuation_matches(self, title):
        """Match a movie title that TMDB only lists with a part suffix.

        Netflix drops the part label ("Mission: Impossible - Dead
        Reckoning") while TMDB keeps it ("… Part One"); a unique result
        that continues the title with nothing but a part label is the
        same work, so it may be recorded.
        """
        normalized = normalize_title(title)
        matches = []
        for result in self._search_results(title, MediaTypes.MOVIE.value):
            for candidate_title in _result_title_values(result):
                candidate = normalize_title(candidate_title)
                if (
                    candidate.startswith(normalized)
                    and _PART_CONTINUATION_RE.match(
                        candidate[len(normalized):].lstrip(),
                    )
                ):
                    matches.append(result)
                    break
        return matches

    def _episode_index(self, show_id, language):
        """Return ``{episode name: [(season, episode)]}`` for a whole show."""
        if not hasattr(self, "_netflix_episode_index"):
            self._netflix_episode_index = {}
        key = (show_id, language)
        if key not in self._netflix_episode_index:
            index = {}
            for season_number in sorted(self._show_seasons(show_id)):
                for episode_number, name in self._season_episode_names(
                    show_id, season_number, "", language,
                ).items():
                    if name:
                        index.setdefault(name, []).append(
                            (season_number, episode_number),
                        )
            self._netflix_episode_index[key] = index
        return self._netflix_episode_index[key]

    def named_episodes(self, show_id, targets, *, own_season=True):
        """Return which ``(season, name)`` pairs one show carries.

        ``own_season`` looks only where the row says the episode is, which
        costs one request per season; without it the whole show is read.
        """
        found = set()
        for season_number, target in targets:
            for language in self._match_languages():
                if own_season:
                    names = (
                        self._season_episode_names(show_id, season_number, "", language).values()
                        if season_number in self._show_seasons(show_id) else ()
                    )
                else:
                    names = self._episode_index(show_id, language)
                if target in names:
                    found.add((season_number, target))
                    break
        return found

    def streamed_on_netflix(self, matches, media_type):
        """Return the one same-title work Netflix streams, or None.

        What Netflix offers today does not prove what it offered then, so
        this only ever suggests a title; a person still confirms it.
        """
        on_netflix = []
        for match in matches[:SEARCH_RESULT_LIMIT]:
            metadata = self._get_metadata(media_type, _result_id_str(match), "") or {}
            if any(
                provider.get("provider_name", "").startswith("Netflix")
                for region in (metadata.get("providers") or {}).values()
                for provider in region.get("flatrate") or ()
            ):
                on_netflix.append(match)
        return on_netflix[0] if len(on_netflix) == 1 else None

    def _unique_episode_across(self, show_ids, target):
        """Return the one episode named ``target`` across whole shows.

        Returns ``(show_id, season_number, episode_number)`` when exactly
        one episode of any of the shows carries the exact name in the
        configured language, or the fallback; anything else is None.
        """
        found = []
        for language in self._match_languages():
            found = [
                (show_id, *coordinates)
                for show_id in show_ids
                for coordinates in self._episode_index(show_id, language).get(target, ())
            ]
            if found:
                break
        if len(found) != 1:
            return None
        return found[0]

    def _match_unlabelled_episode(self, query):
        """Match a colon-titled row that no movie search can find.

        Anthology docuseries export their parts as "Show: Part title"
        without season or episode labels.  The show is found by the title
        before the last segment; the dropped segment must name a unique
        episode across the candidates' seasons, so a movie whose name
        happens to contain a colon can only ever become a play if the
        episode name is an exact, unambiguous match.  When several shows
        share the title, that unique episode is what tells them apart.
        """
        parts = [part.strip() for part in query.split(":")]
        prefix, dropped = ": ".join(parts[:-1]), parts[-1]
        matches = self._title_matches(prefix, MediaTypes.TV.value)
        if not matches:
            return None
        found = self._unique_episode_across(
            [_result_id_str(match) for match in matches],
            _normalize_match(dropped),
        )
        if found is None:
            return None
        show_id, season_number, episode_number = found
        return show_id, MediaTypes.TV.value, season_number, episode_number

    def _match_named_season_episode(self, query):
        """Match a "Show: SeasonName: EpisodeTitle" row without markers.

        Anime and docuseries name their seasons instead of numbering them
        ("Food Wars!: Shokugeki no Soma: The Second Plate: …"), which the
        movie path can never find.  The show must be a unique exact title
        match and the season name a unique match among the show's named
        seasons; the episode then has to be an exact, or the clearly best
        fuzzy, match within that one season.  A split with a unique show
        and season keeps that season for the review page even when no
        episode qualifies.
        """
        parts = [part.strip() for part in query.split(":")]
        for split in range(len(parts) - 2, 0, -1):
            prefix = ": ".join(parts[:split])
            season_name = parts[split]
            episode_title = " ".join(parts[split + 1:])
            matches = self._title_matches(prefix, MediaTypes.TV.value)
            if len(matches) != 1:
                continue
            tmdb_id = _result_id_str(matches[0])
            metadata = self._get_metadata(MediaTypes.TV.value, tmdb_id, "")
            seasons = (metadata or {}).get("related", {}).get("seasons", [])
            target = _normalize_match(season_name)
            hits = {
                season["season_number"]
                for season in seasons
                if season.get("season_number")
                and _normalize_match(
                    season.get("season_title") or "",
                ) == target
            }
            if len(hits) != 1:
                continue
            season_number = hits.pop()
            episode_number = self._fuzzy_episode_number(
                tmdb_id, season_number, episode_title,
            )
            return tmdb_id, MediaTypes.TV.value, season_number, episode_number
        return None

    def guess_episode(self, show_id, season_number, episode_title):
        """Return the closest-named episode of a season, for a person to check.

        Never recorded on its own: it only decides which episode the review
        page has selected when it opens.
        """
        target = _normalize_match(episode_title or "")
        if not target:
            return None
        score, number = max(
            (
                (SequenceMatcher(None, target, name).ratio(), number)
                for language in self._match_languages()
                for number, name in self._season_episode_names(
                    show_id, season_number, "", language,
                ).items()
            ),
            default=(0, None),
        )
        return number if score >= GUESS_EPISODE_THRESHOLD else None

    def _best_fuzzy_episode(self, names, target):
        """Return the clearly best fuzzy episode number within one season."""
        if not names:
            return None
        scored = sorted(
            (
                (SequenceMatcher(None, target, name).ratio(), number)
                for number, name in names.items()
            ),
            reverse=True,
        )
        best_score, best_number = scored[0]
        runner_up = scored[1][0] if len(scored) > 1 else 0.0
        if (
            best_score >= FUZZY_EPISODE_THRESHOLD
            and best_score - runner_up >= FUZZY_EPISODE_MARGIN
        ):
            return best_number
        return None

    def _fuzzy_episode_number(self, tmdb_id, season_number, episode_title):
        """Match one episode title inside one season, exact or clearly best."""
        if not episode_title:
            return None
        target = _normalize_match(episode_title)
        names = None
        for names in self._season_names_candidates(
            tmdb_id, season_number, target,
        ):
            exact = {
                number for number, name in names.items() if name == target
            }
            if exact:
                return exact.pop() if len(exact) == 1 else None
        return self._best_fuzzy_episode(names, target)

    def resolve_row(self, title, query, media_type, season_number,
                    episode_number, watched_on=None):
        """Resolve one row to a TMDB work with safe, narrow shortcuts.

        Returns ``(tmdb_id, media_type, season_number, episode_number)``
        or None.  A unique exact title match is always used.  Otherwise
        five non-guessing shortcuts apply: a known season disambiguates
        same-title shows (a show without that season cannot hold the
        row), a movie title missing only its part suffix matches the
        unique result that continues it, a series row with an episode
        number but no season is matched to the single season that
        carries it, a numbered season the provider does not carry is
        replaced by the season holding the row's unique exact episode
        name, and a colon-titled row no movie search can find may be an
        unlabelled anthology episode.  When several shows still share the
        title, the one already in the user's library is used.
        """
        if (
            media_type == MediaTypes.TV.value
            and season_number is None
            and episode_number is None
        ):
            return None
        matches = self._title_matches(query, media_type, watched_on)
        if not matches and media_type == MediaTypes.MOVIE.value:
            matches = self._part_continuation_matches(query)
        if not matches and media_type == MediaTypes.MOVIE.value and ":" in query:
            unlabelled = self._match_unlabelled_episode(query)
            if unlabelled is not None:
                return unlabelled
            return self._match_named_season_episode(query)
        if not matches:
            return None
        if len(matches) > 1:
            if media_type == MediaTypes.TV.value and season_number is not None:
                narrowed = [
                    match
                    for match in matches
                    if season_number in self._show_seasons(
                        _result_id_str(match),
                    )
                ]
                matches = narrowed or matches
            elif (
                media_type == MediaTypes.TV.value
                and episode_number is not None
            ):
                pairs = []
                target = self._episode_match_target(title, query)
                for match in matches:
                    show_id = _result_id_str(match)
                    pairs.extend(
                        (show_id, found_season)
                        for found_season in self._seasons_for_episode(
                            show_id, episode_number, target,
                        )
                    )
                if len(pairs) == 1:
                    return (
                        pairs[0][0], MediaTypes.TV.value, pairs[0][1], episode_number,
                    )
            if len(matches) > 1:
                tracked = (
                    self._tracked_show(matches)
                    if media_type == MediaTypes.TV.value else None
                )
                if tracked is None:
                    return None
                matches = [tracked]
        tmdb_id = _result_id_str(matches[0])
        if (
            media_type == MediaTypes.TV.value
            and season_number is None
            and episode_number is not None
        ):
            seasons = self._seasons_for_episode(
                tmdb_id,
                episode_number,
                self._episode_match_target(title, query),
            )
            if len(seasons) != 1:
                return None
            return tmdb_id, MediaTypes.TV.value, seasons[0], episode_number
        if (
            media_type == MediaTypes.TV.value
            and season_number is not None
            and episode_number is None
            and season_number not in self._show_seasons(tmdb_id)
        ):
            # Netflix invents season numbers ("Part 2") that TMDB does not
            # carry; when the number is unknown there, the unique exact
            # episode name across the whole show fixes the real season.
            target = self._episode_match_target(title, query)
            if target is not None:
                found = self._unique_episode_across([tmdb_id], target)
                if found is not None:
                    return (
                        tmdb_id,
                        MediaTypes.TV.value,
                        found[1],
                        found[2],
                    )
        return tmdb_id, media_type, season_number, episode_number

    def _episode_match_target(self, title, query):
        """Return the normalized trailing episode title, or None."""
        episode_title = _episode_title(title, query)
        if not episode_title:
            return None
        return _normalize_match(episode_title)

    def search_results(self, title, media_type):
        """Return the provider search results for the review page's pick list."""
        results = services.search(
            media_type,
            title,
            1,
            source=Sources.TMDB.value,
        ).get("results", [])
        return results[:SEARCH_RESULT_LIMIT]

    def match_episode_number(self, tmdb_id, series_title, season_number,
                             episode_title):
        """Match an episode title to its number within one TMDB season.

        Netflix rows often carry the season and the episode title but no
        number.  A unique normalized match against the season's episode
        names is safe to record; when no exact name fits, the clearly
        best fuzzy match (same gate as the named-season fallback) is
        recorded too.  Anything ambiguous is left for review.
        The fallback language may name the episode when the configured
        one does not (an English row against TMDB_LANG=de).
        """
        if not episode_title:
            return None
        target = _normalize_match(episode_title)
        names = None
        for names in self._season_names_candidates(
            tmdb_id, season_number, target, series_title,
        ):
            matches = {
                episode_number
                for episode_number, name in names.items()
                if name == target
            }
            if matches:
                return matches.pop() if len(matches) == 1 else None
        return self._best_fuzzy_episode(names, target)

    def locate_episode(self, tmdb_id, series_title, season_number, episode_title):
        """Find a named episode of a known show, as ``(season, episode)`` or None.

        Netflix and TMDB split some shows into seasons differently, so a name
        its own season does not hold may still be unique in the whole show.
        """
        if season_number in self._show_seasons(tmdb_id):
            episode_number = self.match_episode_number(
                tmdb_id, series_title, season_number, episode_title,
            )
            if episode_number is not None:
                return season_number, episode_number
        target = _normalize_match(episode_title or "")
        if not target or _GENERIC_EPISODE_RE.match(target):
            return None
        found = self._unique_episode_across([tmdb_id], target)
        return found[1:] if found else None

    def _attempt_record(self, title, watched_at):
        """Run one row through the resolve + record pipeline.

        Returns ``(True, media_type, created)`` when a play was recorded
        (``created`` False when it already existed), or ``(False,
        (media_type, season_number, episode_number), False)`` with the
        fields to park for review.  Shared by the import and the pending
        row retry so both run the exact same matching.  A transient TMDB
        outage parks the row like an unresolvable one instead of
        crashing the whole run.
        """
        query, media_type, season_number, episode_number = _split_title(title)
        self.outage = False
        try:
            # resolve_row adds safe shortcuts on top of the unique exact
            # match (a known season filters same-title shows, a missing
            # part suffix, a single season carrying the episode, an
            # unlabelled anthology episode, a named season chain); None
            # means the row must go to the review page.
            resolved = self.resolve_row(
                title, query, media_type, season_number, episode_number,
                watched_at,
            )
            if (
                resolved is None
                or (
                    media_type == MediaTypes.TV.value
                    and resolved[2] is None
                )
            ):
                return False, (media_type, season_number, episode_number), False
            tmdb_id, media_type, season_number, episode_number = resolved

            # Many rows carry the season and the episode title but no
            # number ("Weeds: Season 8: It's Time"); the number comes
            # from matching the title within the season.
            if media_type == MediaTypes.TV.value and episode_number is None:
                located = self.locate_episode(
                    tmdb_id, query, season_number,
                    _episode_title(title, query),
                )
                if located is None:
                    return False, (media_type, season_number, episode_number), False
                season_number, episode_number = located

            _item, error, created = self.record_play(
                query, watched_at, media_type, tmdb_id,
                season_number=season_number, episode_number=episode_number,
            )
            if error:
                logger.info("Netflix row %r needs review: %s", title, error)
                return False, (media_type, season_number, episode_number), False
        except services.ProviderAPIError as error:
            self.outage = True
            logger.warning(
                "Netflix row %r: TMDB unavailable (%s); left for review",
                title,
                error,
            )
            return False, (media_type, season_number, episode_number), False
        return True, media_type, created

    def resolve_pending_row(self, row):
        """Re-run one parked row through the current matching pipeline.

        Returns True when a play was recorded and the row can be removed.
        """
        if not row.watched_at:
            self.outage = False
            return False
        watched_at = timezone.make_aware(
            datetime.combine(row.watched_at, time.min),
        )
        recorded, _fields, _created = self._attempt_record(row.title, watched_at)
        return recorded

    def record_play(self, title, watched_at, media_type, tmdb_id,
                    season_number=None, episode_number=None):
        """Record one play for a resolved title.

        Returns ``(item, None, created)`` on success or ``(None, message,
        False)`` when the provider cannot back the row.  Re-recording the
        same (item, day) is a no-op (``created`` is False), which is what
        makes re-imports idempotent.
        """
        if media_type == MediaTypes.MOVIE.value:
            return self._record_movie_play(title, watched_at, tmdb_id)
        if season_number is None or episode_number is None:
            return None, "Season and episode are required for a TV show.", False
        return self._record_episode_play(
            title, watched_at, tmdb_id, season_number, episode_number,
        )

    def _leave_out(self):
        """Note that this play's media type was not chosen for this import."""
        self.left_out = True
        return None, "", False

    def _record_movie_play(self, title, watched_at, tmdb_id):
        if not media_types.selected(MediaTypes.MOVIE.value):
            return self._leave_out()
        metadata = self._get_metadata(MediaTypes.MOVIE.value, tmdb_id, title)
        if metadata is None:
            return None, f"{title}: not found in {Sources.TMDB.label} with ID {tmdb_id}.", False
        item = self._get_or_create_item(MediaTypes.MOVIE.value, tmdb_id, metadata)
        already = Movie.objects.filter(
            user=self.user,
            item=item,
            end_date__date=watched_at.date(),
        ).exists()
        if not already:
            movie = Movie(
                item=item,
                user=self.user,
                end_date=watched_at,
                status=Status.COMPLETED.value,
                progress=1,
                import_run_id=self.import_run_id,
            )
            movie._history_date = watched_at
            movie.save()
        return item, None, not already

    def _record_episode_play(
        self, title, watched_at, tmdb_id, season_number, episode_number,
    ):
        if not media_types.selected(MediaTypes.TV.value):
            return self._leave_out()
        tv_metadata = self._get_metadata(MediaTypes.TV.value, tmdb_id, title)
        if tv_metadata is None:
            return None, f"{title}: not found in {Sources.TMDB.label} with ID {tmdb_id}.", False
        season_metadata = self._get_metadata(
            MediaTypes.SEASON.value, tmdb_id, title, season_number,
        )
        if season_metadata is None:
            return None, f"{title} S{season_number}: not found in {Sources.TMDB.label}.", False
        matched_episode = next(
            (
                ep
                for ep in season_metadata["episodes"]
                if ep["episode_number"] == episode_number
            ),
            None,
        )
        if matched_episode is None:
            return None, (
                f"{title} S{season_number}E{episode_number}: not found in "
                f"{Sources.TMDB.label} with ID {tmdb_id}."
            ), False

        tv_item = self._get_or_create_item(MediaTypes.TV.value, tmdb_id, tv_metadata)
        tv_obj = TV.objects.filter(user=self.user, item=tv_item).first()
        if tv_obj is None:
            tv_obj = TV(
                item=tv_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
                import_run_id=self.import_run_id,
            )
            tv_obj.save()

        season_item = self._get_or_create_item(
            MediaTypes.SEASON.value, tmdb_id, season_metadata, season_number,
        )
        season_obj = Season.objects.filter(user=self.user, item=season_item).first()
        if season_obj is None:
            season_obj = Season(
                item=season_item,
                user=self.user,
                related_tv=tv_obj,
                status=Status.IN_PROGRESS.value,
                import_run_id=self.import_run_id,
            )
            season_obj.save()

        episode_metadata = {
            **Item.title_fields_from_episode_metadata(
                matched_episode,
                fallback_title=tv_metadata["title"],
            ),
            "image": self._get_episode_image(episode_number, season_metadata),
        }
        episode_item = self._get_or_create_item(
            MediaTypes.EPISODE.value,
            tmdb_id,
            episode_metadata,
            season_number,
            episode_number,
        )
        already = Episode.objects.filter(
            related_season=season_obj,
            item=episode_item,
            end_date__date=watched_at.date(),
        ).exists()
        if not already:
            episode = Episode(
                item=episode_item,
                related_season=season_obj,
                end_date=watched_at,
                import_run_id=self.import_run_id,
            )
            episode._history_date = watched_at
            episode.save()
        return episode_item, None, not already


class NetflixImporter(NetflixResolver):
    """Class to handle importing a Netflix viewing-history CSV."""

    def __init__(self, file, user, mode):
        """Initialize with the uploaded CSV, user, and import mode.

        ``mode`` is accepted for the shared task signature; plays are
        idempotent, so nothing is ever deleted or overwritten.
        """
        # The task wrapper (imports/_media_imports.py) tracks the active
        # ImportRun in a context var; stamping rows with it is what makes
        # "undo this import" able to find exactly this run's writes.
        super().__init__(user, import_run_id=import_progress.get_current_import_run_id())
        self.file = file
        self.mode = mode
        self.counts = {MediaTypes.MOVIE.value: 0, MediaTypes.TV.value: 0}
        self.parked_ids = set()
        self.outage_count = 0
        self.skipped_count = 0
        self.skipped_trailers = 0
        self.skipped_before = 0
        self.skipped_existing = 0

        logger.info(
            "Initialized Netflix importer for user %s",
            user.username,
        )

    def import_data(self):
        """Import every resolvable row, parking the rest for review."""
        rows = _normalize_rows(list(DictReader(raw := _decode_csv(self.file))))
        dates = parse_dates(rows, month_first=has_english_header(raw))
        self.export_language = detect_language(row.get("Title") or "" for row in rows)
        self._load_decisions()
        total = len(rows)
        try:
            for i, (row, watched_at) in enumerate(zip(rows, dates, strict=True), start=1):
                import_progress.report(i, total, "Netflix")
                self._process_row(row, watched_at)
            self._settle_groups()
        except SoftTimeLimitExceeded:
            logger.warning(
                "Netflix import for %s hit the time limit",
                self.user.username,
            )
            self.warnings.append(
                gettext_noop("Import stopped partway through because it was taking too "
                "long. Run the import again to pick up the remaining entries."),
            )

        counts = dict(self.counts)
        if self.skipped_existing:
            counts["skipped_existing"] = self.skipped_existing
        return counts, "\n".join(dict.fromkeys(self._messages())) or None

    def _messages(self):
        """Say what the import left out, and why."""
        messages = list(self.warnings)
        pending = NetflixPendingRow.objects.filter(
            id__in=self.parked_ids, status=NetflixPendingRow.Status.PENDING.value,
        ).count() if self.parked_ids else 0
        if pending:
            messages.append(
                f"{pending} play(s) could not be matched automatically; "
                "resolve them on the Netflix review page.",
            )
        if self.outage_count:
            messages.append(
                f"TMDB was unavailable for {self.outage_count} play(s). "
                "Floppy will try them again on its own.",
            )
        if self.skipped_trailers:
            messages.append(f"{self.skipped_trailers} trailer(s) were skipped.")
        if self.skipped_before:
            messages.append(
                f"{self.skipped_before} play(s) were left out because you "
                "skipped the same title before.",
            )
        if self.skipped_count:
            messages.append(
                f"{self.skipped_count} row(s) with an empty title were skipped.",
            )
        return messages

    def _process_row(self, row, watched_at):
        title = (row.get("Title") or "").strip()
        if not title:
            self.skipped_count += 1
            return
        if is_trailer(title):
            self.skipped_trailers += 1
            return
        raw_date = (row.get("Date") or "").strip()

        # A broken date cannot be recorded; park it for the review page.
        if watched_at is None:
            _query, media_type, season_number, episode_number = _split_title(
                title,
            )
            if not media_types.selected(media_type):
                return
            self._add_pending(title, watched_at, raw_date, media_type,
                              season_number, episode_number)
            return

        self.left_out = False
        recorded, fields, created = self._attempt_record(title, watched_at)
        if self.left_out:
            return
        if not recorded:
            media_type, season_number, episode_number = fields
            outage = self.outage
            if not outage:
                recorded, created = self._repeat_decision(title, watched_at)
                if self.left_out or (not recorded and not media_types.selected(media_type)):
                    return
                if recorded is None:
                    self.skipped_before += 1
                    return
            if not recorded:
                self._add_pending(title, watched_at, raw_date, media_type,
                                  season_number, episode_number, outage=outage)
                return
            fields = recorded
        if created:
            self.counts[fields] += 1
        else:
            self.skipped_existing += 1

    def _load_decisions(self):
        """Load what this person decided on the review page before."""
        self._decided_titles = {}
        self._decided_shows = {}
        self._skipped_titles = set()
        skipped_shows = Counter()
        kept_shows = set()
        reviewed = (
            NetflixPendingRow.objects.filter(user=self.user)
            .select_related("resolved_item")
            .order_by("resolved_at", "id")
        )
        for row in reviewed:
            show = row.series_key.casefold()
            if row.status == NetflixPendingRow.Status.DISMISSED.value:
                self._skipped_titles.add(row.title)
                if row.media_type == MediaTypes.TV.value and show:
                    skipped_shows[show] += 1
                continue
            kept_shows.add(show)
            item = row.resolved_item
            if item is None or item.source != Sources.TMDB.value:
                continue
            self._skipped_titles.discard(row.title)
            self._decided_titles[row.title] = (
                item.media_id, row.media_type, row.season_number, row.episode_number,
            )
            if row.media_type == MediaTypes.TV.value and show:
                self._decided_shows.setdefault(show, set()).add(item.media_id)
        self._skipped_shows = {
            show
            for show, plays in skipped_shows.items()
            if plays >= SKIPPED_SHOW_PLAYS and show not in kept_shows
        }

    def _repeat_decision(self, title, watched_at):
        """Reuse an earlier review of the same title or show.

        Returns ``(media_type, created)`` when the play was recorded,
        ``(None, False)`` when the title was skipped before, and
        ``(False, False)`` when nothing earlier applies.
        """
        query, media_type, season_number, episode_number = _split_title(title)
        show = query.casefold()
        decision = self._decided_titles.get(title)
        if decision is None and title in self._skipped_titles:
            return None, False
        try:
            if decision is None and media_type == MediaTypes.TV.value:
                if show in self._skipped_shows:
                    return None, False
                shows = self._decided_shows.get(show, set())
                if len(shows) == 1:
                    show_id = next(iter(shows))
                    located = (season_number, episode_number)
                    if episode_number is None:
                        located = self.locate_episode(
                            show_id, query, season_number,
                            _episode_title(title, query),
                        )
                    if located and None not in located:
                        decision = (show_id, media_type, *located)
            if decision is None:
                return False, False
            tmdb_id, media_type, season_number, episode_number = decision
            _item, error, created = self.record_play(
                query, watched_at, media_type, tmdb_id,
                season_number=season_number, episode_number=episode_number,
            )
        except services.ProviderAPIError:
            self.outage = True
            return False, False
        if error:
            return False, False
        return media_type, created

    def _settle_groups(self):
        """Look at what is left show by show, now that every row is known."""
        # Settling builds on the review page's own rules, which import this
        # module for the matching.
        from integrations import netflix_settle

        if not self.parked_ids:
            return
        for media_type, created in netflix_settle.settle(
            self.user, self, row_ids=self.parked_ids,
        ):
            if created:
                self.counts[media_type] += 1
            else:
                self.skipped_existing += 1

    def _add_pending(self, title, watched_at, raw_date, media_type,
                     season_number, episode_number, *, outage=False):
        """Park one unresolved row; get_or_create keeps re-imports quiet."""
        query = _split_title(title)[0]
        reason, candidates = self._park_details(title, query, media_type,
                                                episode_number, watched_at)
        if outage:
            reason = NetflixPendingRow.Reason.PROVIDER
        watched_on = watched_at.date() if watched_at else None
        existing = NetflixPendingRow.objects.filter(
            user=self.user, title=title, watched_at=watched_on,
        )
        # A play reviewed before stays decided, whatever the outcome was.
        row = existing.first()
        if row is None:
            row = NetflixPendingRow.objects.create(
                user=self.user,
                title=title,
                watched_at=watched_on,
                raw_date=raw_date[:32],
                media_type=media_type,
                season_number=season_number,
                episode_number=episode_number,
                import_run_id=self.import_run_id,
                series_key=query[:300],
                reason=reason,
                candidates=candidates,
            )
        if row.status == NetflixPendingRow.Status.PENDING.value:
            self.parked_ids.add(row.id)
            self.outage_count += outage

    def _park_details(self, title, query, media_type, episode_number, watched_at):
        """Say why a row was parked and which works the search offered.

        The review page groups and explains rows with this.  The search is the
        one matching already ran, so it is normally served from the memo.
        """
        candidates = [
            candidate_payload(result, media_type)
            for result in self._released_by(
                self._search_results(query, media_type), watched_at,
            )[:SEARCH_RESULT_LIMIT]
            if _result_id_str(result)
        ]
        if watched_at is None:
            return NetflixPendingRow.Reason.DATE, candidates
        matches = self._title_matches(query, media_type, watched_at)
        if not matches:
            return NetflixPendingRow.Reason.NO_MATCH, candidates
        if len(matches) > 1:
            return NetflixPendingRow.Reason.AMBIGUOUS, candidates
        if media_type == MediaTypes.TV.value:
            if episode_number is None and not _episode_title(title, query):
                return NetflixPendingRow.Reason.NO_EPISODE, candidates
            return NetflixPendingRow.Reason.EPISODE_NOT_FOUND, candidates
        return NetflixPendingRow.Reason.UNKNOWN, candidates


def queue_outage_retry(user, attempt=1):
    """Match plays again later when TMDB was down, so nobody has to ask."""
    from integrations import tasks

    if attempt > OUTAGE_RETRY_ATTEMPTS:
        return
    tasks.retry_netflix_pending.apply_async(
        kwargs={"user_id": user.id, "attempt": attempt},
        countdown=OUTAGE_RETRY_SECONDS,
    )


def importer(file, user, mode):
    """Import a Netflix viewing-history CSV. ``mode`` does not matter: plays are idempotent."""
    # Every row is resolved through TMDB, so an unconfigured provider would
    # otherwise fail mid-file with an unexpected error.
    if not app.providers.tmdb.enabled(user):
        msg = gettext_noop(
            "TMDB is not configured. Add a TMDB API key in Settings → "
            "Metadata providers before importing your Netflix history."
        )
        raise MediaImportError(msg)
    netflix_importer = NetflixImporter(file, user, mode)
    result = netflix_importer.import_data()
    if netflix_importer.outage_count:
        queue_outage_retry(user)
    return result
