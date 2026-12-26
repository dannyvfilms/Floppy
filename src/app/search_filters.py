"""Filters for the movie and TV search page.

The page's text search, its "browse with no text" mode and the library row all
read one ``SearchFilters``, so a filter never applies to only part of the page.
"""

import contextvars
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from django.conf import settings
from django.db import connection
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext as _

from app import helpers
from app.filter_bar import _options, _section, adult_section
from app.media_list_filters import MEDIA_LIST_NO_STATUS
from app.models import ItemPersonCredit, MediaTypes, Sources
from app.models.manager import item_ids_with_json_array_value_ci, release_year_q
from app.providers import services, tmdb
from app.text_search import fold_text
from users.models import MediaStatusChoices

FILTERABLE_TYPES = (MediaTypes.MOVIE.value, MediaTypes.TV.value)
ADULT_MODES = ("default", "no_adult", "only")
MAX_PEOPLE = 5
MIN_NAME_LENGTH = 2
MAX_NAME_LENGTH = 100
FIRST_YEAR = 1900
PAGE_SIZE = 20
# A page is topped up from later provider pages until it holds this many matches,
# within a few pages, or further while nothing has matched yet.
MIN_MATCHES = 12
TOP_UP_PAGES = 3
MAX_SCANNED_PAGES = 10
LOOKUP_WORKERS = 10
# TMDB cannot sort a title search, so another order covers this many pages of its
# best matches. Further pages barely match the text.
SORTED_PAGES = 5

# The order of a title search: how well each title matches the text.
BEST_MATCH = "match"

# The FilterBar sort, and how TMDB names it for (movies, TV).
SORTS = {
    "popularity": ("popularity", "popularity"),
    "release_date": ("primary_release_date", "first_air_date"),
    "title": ("title", "name"),
}


@dataclass(frozen=True)
class SearchFilters:
    """What the person chose in the search page's filter bar."""

    people: tuple[str, ...] = ()
    people_mode: str = "and"
    genre: str = ""
    year: str = ""
    certification: str = ""
    adult_mode: str = "default"
    statuses: tuple[str, ...] = ()
    sort: str = "popularity"
    direction: str = "desc"

    @property
    def active(self):
        """Return whether any filter narrows the results (sorting does not)."""
        return bool(
            self.people
            or self.genre
            or self.year
            or self.certification
            or self.adult_mode != "default"
            or self.statuses
        )

    @property
    def needs_tmdb(self):
        """Return whether only TMDB can answer: its lists can be filtered and sorted."""
        return self.active or self.sort != BEST_MATCH


def find_people(name):
    """Return the TMDB people matching a name, each with its Floppy page."""
    name = name.strip()[:MAX_NAME_LENGTH]
    if len(name) < MIN_NAME_LENGTH:
        return []
    with services.interactive_request_scope():
        people = tmdb.search_people(name)
    return [
        {
            **person,
            "href": reverse(
                "person_detail",
                args=[
                    Sources.TMDB.value,
                    person["person_id"],
                    slugify(person["name"]) or person["person_id"],
                ],
            ),
        }
        for person in people
    ]


def supported(media_type, user):
    """Return whether the search page can filter this media type."""
    return media_type in FILTERABLE_TYPES and tmdb.enabled(user)


def status_choices():
    """Return the media list's statuses as ``(value, label)``."""
    return [
        (MEDIA_LIST_NO_STATUS, _("No Status")),
        *(
            (value, label)
            for value, label in MediaStatusChoices.choices
            if value != MediaStatusChoices.ALL
        ),
    ]


def parse(params):
    """Read the filters from a query string, dropping anything unknown."""
    people = dict.fromkeys(
        value for value in params.get("people", "").split(",") if value.isdecimal()
    )
    year = params.get("year", "")
    adult_mode = params.get("adult_mode", "")
    sort = params.get("sort", "")
    if sort not in SORTS:
        sort = BEST_MATCH if params.get("q", "").strip() else "popularity"
    known = {value for value, _label in status_choices()}
    statuses = dict.fromkeys(
        value for value in params.get("status", "").split(",") if value in known
    )
    return SearchFilters(
        people=tuple(people)[:MAX_PEOPLE],
        people_mode="or" if params.get("people_mode") == "or" else "and",
        genre=params.get("genre", "").strip(),
        year=year if year.isdecimal() and len(year) == len(str(FIRST_YEAR)) else "",
        certification=params.get("certification", "").strip(),
        adult_mode=(
            adult_mode if settings.TMDB_NSFW and adult_mode in ADULT_MODES else "default"
        ),
        statuses=tuple(statuses),
        sort=sort,
        direction=(
            "asc"
            if params.get("direction") == "asc" and sort != BEST_MATCH
            else "desc"
        ),
    )


def library_q(filters):
    """Return the item condition that applies the filters to your library."""
    query = Q()
    if filters.genre:
        query &= Q(
            pk__in=item_ids_with_json_array_value_ci("genres", filters.genre.lower()),
        )
    if filters.year:
        query &= release_year_q(int(filters.year))
    if filters.certification:
        query &= Q(provider_certification=filters.certification)
    if filters.adult_mode == "only":
        # Items do not store TMDB's adult marker, so none is known to match.
        query &= Q(pk__in=[])
    if filters.people:
        credited = [
            Q(
                pk__in=ItemPersonCredit.objects.filter(
                    person__source=Sources.TMDB.value,
                    person__source_person_id=person_id,
                ).values("item_id"),
            )
            for person_id in filters.people
        ]
        matched = credited[0]
        for condition in credited[1:]:
            if filters.people_mode == "or":
                matched |= condition
            else:
                matched &= condition
        query &= matched
    return query


def library_sort(filters):
    """Return the library query's ``(key, direction)`` for the chosen sort."""
    if filters is None or filters.sort == BEST_MATCH:
        return "title", "asc"
    if filters.sort == "popularity":
        # The library orders popularity by rank, so rank 1 first is "descending".
        return "popularity", "asc" if filters.direction == "desc" else "desc"
    return filters.sort, filters.direction


def _title_matches(entry, text):
    return any(
        text in fold_text(str(entry.get(field) or ""))
        for field in ("title", "original_title", "localized_title")
    )


def _credited_titles(media_type, query, filters, language):
    """Return the titles the chosen people worked on.

    For TV shows, where TMDB ignores its own people filter, and for title text,
    which TMDB cannot combine with one.
    """
    credits_by_person = [
        {
            str(entry["media_id"]): entry
            for entry in tmdb.person(person_id, language=language)["filmography"]
            if entry["media_type"] == media_type
        }
        for person_id in filters.people
    ]
    titles = {}
    for credited in credits_by_person:
        titles.update(credited)
    if filters.people_mode == "and":
        titles = {
            media_id: entry
            for media_id, entry in titles.items()
            if all(media_id in credited for credited in credits_by_person)
        }
    text = fold_text(query.strip())
    entries = [
        entry for entry in titles.values() if not text or _title_matches(entry, text)
    ]
    return _sorted_titles(entries, filters)


def _sorted_titles(entries, filters):
    keys = {
        # Talk shows are popular, so guest spots (as themselves, or with no role
        # given) would hide a person's own work.
        "popularity": lambda entry: (
            not str(entry.get("role") or "Self").startswith("Self"),
            entry.get("popularity") or 0,
        ),
        "release_date": lambda entry: (
            entry["release_date"].timestamp() if entry.get("release_date") else 0
        ),
        "title": lambda entry: str(entry["title"]).lower(),
    }
    # Credits have no text ranking, so their best match is the most popular.
    sort = "popularity" if filters.sort == BEST_MATCH else filters.sort
    return sorted(entries, key=keys[sort], reverse=filters.direction == "desc")


def _in_parallel(lookup, values):
    """Run one provider lookup per value at the same time, keeping their order."""

    def run(value):
        try:
            return lookup(value)
        finally:
            connection.close()

    if not values:
        return []
    # The user's own provider key and the request's priority travel in the context.
    contexts = [contextvars.copy_context() for _value in values]
    with ThreadPoolExecutor(max_workers=LOOKUP_WORKERS) as pool:
        return list(
            pool.map(lambda context, value: context.run(run, value), contexts, values),
        )


def _sorted_matches(media_type, text, filters, language):
    """Return the best matches for the text, in the chosen order."""

    def read(number):
        return tmdb.search(media_type, text, number, language, year=filters.year)

    first = read(1)
    pages = min(SORTED_PAGES, math.ceil(first["total_results"] / PAGE_SIZE))
    rest = _in_parallel(read, range(2, pages + 1))
    # TMDB can repeat a title when its ranking shifts between pages.
    titles = {
        str(entry["media_id"]): entry
        for data in (first, *rest)
        for entry in data["results"]
    }
    return _sorted_titles(titles.values(), filters)


def _certified(media_type, results, certification):
    """Keep the results with this certification; TMDB lists do not carry it."""
    found = _in_parallel(
        lambda result: tmdb.title_certification(media_type, result["media_id"]), results,
    )
    return [
        result
        for result, value in zip(results, found, strict=True)
        if value == certification
    ]


def _genre_id(media_type, name, language):
    return next(
        (
            genre_id
            for genre_id, label in tmdb.genres(media_type, language).items()
            if label.lower() == name.lower()
        ),
        None,
    )


def _browse_params(media_type, filters, genre_id):
    movie = media_type == MediaTypes.MOVIE.value
    field = SORTS[filters.sort][0 if movie else 1]
    params = {"sort_by": f"{field}.{filters.direction}"}
    if filters.people:
        params["with_people"] = ("|" if filters.people_mode == "or" else ",").join(
            filters.people,
        )
    if genre_id:
        params["with_genres"] = genre_id
    if filters.year:
        params["primary_release_year" if movie else "first_air_date_year"] = filters.year
    if filters.certification:
        params["certification_country"] = tmdb.CERTIFICATION_COUNTRY
        params["certification"] = filters.certification
    return params


def online_results(media_type, query, filters, page, language=None):
    """Return one page of TMDB titles that match the text and every filter.

    ``page`` in the reply is the last provider page read, so the next request
    continues after it. ``total_results`` equals the number returned once there
    is nothing more to read.
    """
    genre_id = _genre_id(media_type, filters.genre, language) if filters.genre else None
    if filters.genre and genre_id is None:
        return {**helpers.format_search_response(page, PAGE_SIZE, 0, []), "last": True}

    text = query.strip()
    browsing = not text and (
        not filters.people or media_type == MediaTypes.MOVIE.value
    )
    # Certifications are looked up title by title, so one page of matches is enough.
    top_up_pages = 1 if filters.certification and not browsing else TOP_UP_PAGES
    if not browsing and (filters.people or filters.sort != BEST_MATCH):
        titles = (
            _credited_titles(media_type, text, filters, language)
            if filters.people
            else _sorted_matches(media_type, text, filters, language)
        )

        def read(number):
            start = (number - 1) * PAGE_SIZE
            return helpers.format_search_response(
                number, PAGE_SIZE, len(titles), titles[start : start + PAGE_SIZE],
            )
    elif browsing:
        params = _browse_params(media_type, filters, genre_id)

        def read(number):
            return tmdb.browse(media_type, params, number, language)
    else:

        def read(number):
            return tmdb.search(media_type, text, number, language, year=filters.year)

    def matches(result):
        if filters.adult_mode != "default" and (
            bool(result.get("adult")) != (filters.adult_mode == "only")
        ):
            return False
        if browsing:
            return True
        if genre_id and genre_id not in (result.get("genre_ids") or []):
            return False
        return not (
            filters.people and filters.year and str(result.get("year")) != filters.year
        )

    found = []
    last = False
    for scanned, number in enumerate(range(page, page + MAX_SCANNED_PAGES), start=1):
        data = read(number)
        kept = [result for result in data["results"] if matches(result)]
        if filters.certification and not browsing:
            kept = _certified(media_type, kept, filters.certification)
        found.extend(kept)
        page = number
        last = number * PAGE_SIZE >= data["total_results"] or not data["results"]
        if last or len(found) >= MIN_MATCHES or (found and scanned >= top_up_pages):
            break
    return {
        **helpers.format_search_response(
            page, PAGE_SIZE, len(found) if last else data["total_results"], found,
        ),
        "last": last,
    }


def filter_bar(media_type, query, filters, language=None):
    """Return the shared FilterBar's state and options for the search page."""
    people = []
    for person_id in filters.people:
        try:
            with services.interactive_request_scope():
                name = tmdb.person(person_id, language=language)["name"]
        except services.ProviderAPIError:
            name = person_id
        people.append({"value": person_id, "label": name})
    try:
        with services.interactive_request_scope():
            genres = sorted(tmdb.genres(media_type, language).values())
            certifications = tmdb.certifications(media_type)
    except services.ProviderAPIError:
        genres, certifications = [], []
    newest = timezone.localdate().year + 2
    sections = [
        {
            **_section(
                "people", _("People"), "people", people, kind="multi",
                modes=[
                    {"value": "and", "label": _("All of them")},
                    {"value": "or", "label": _("Any of them")},
                ],
                mode_key="people_mode", mode_value="and",
            ),
            # Options come from a search as the person types.
            "lookup": True,
        },
        _section("genre", _("Genre"), "genre", _options(genres)),
        _section(
            "releaseYear", _("Release year"), "year",
            _options(range(newest, FIRST_YEAR - 1, -1)),
        ),
        _section(
            "certification", _("Certification"), "certification",
            _options(certifications),
        ),
    ]
    if settings.TMDB_NSFW:
        sections.append(adult_section())
    return {
        "filters": {
            "statuses": list(filters.statuses),
            "sort": filters.sort,
            "direction": filters.direction,
            "fields": {
                "people": list(filters.people),
                "genre": filters.genre,
                "releaseYear": filters.year,
                "certification": filters.certification,
                "adultMode": filters.adult_mode,
            },
            "modes": {"people": filters.people_mode},
        },
        "options": {
            "statuses": [
                {"value": str(value), "label": str(label)}
                for value, label in status_choices()
            ],
            "sections": sections,
            # The first is the default, which the page leaves out of its address.
            "sorts": [
                # It has no direction: the best match is always first.
                *(
                    [{"value": BEST_MATCH, "label": _("Best match"), "directionless": True}]
                    if query.strip()
                    else []
                ),
                {"value": "popularity", "label": _("Popularity")},
                {"value": "release_date", "label": _("Release date")},
                {"value": "title", "label": _("Title")},
            ],
        },
        "labels": {
            "filters": _("Filters"),
            "allFilters": _("Filters"),
            "status": _("Status"),
            "allStatuses": _("Status"),
            "statuses": _("Statuses"),
            "searchPeople": _("Search people"),
            "searchingPeople": _("Searching…"),
            "noPeople": _("No one by that name"),
            "peopleFailed": _("People could not load. Try again."),
        },
    }
