"""Capture field provenance from official provider responses during metadata refreshes."""

import logging
import math
import re
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.db.models import prefetch_related_objects
from django.utils import timezone

from app.services.episode_evidence import coordinate, native_id

logger = logging.getLogger(__name__)

MAX_LANGUAGE_LENGTH = 35
_capture = ContextVar("metadata_field_observations", default=None)
_fresh = ContextVar("fresh_metadata_observation", default=False)
_targeted = ContextVar("targeted_metadata_observation", default=False)


def normalize_language(value):
    """Normalize an ISO language tag; unknown language is the empty string."""
    tag = str(value or "").strip().replace("_", "-").lower()
    return (
        tag
        if len(tag) <= MAX_LANGUAGE_LENGTH
        and re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", tag)
        else ""
    )


def collecting():
    """Only explicit refresh operations may publish provider field observations."""
    if _capture.get() is None:
        return False
    from app.metadata_utils import provider_observations_writable

    return provider_observations_writable()


def needs_fresh_observation():
    """Bypass normalized payloads when a language repair needs official field evidence."""
    return _fresh.get()


@contextmanager
def capture_provider_observations(*, fresh=False, targets=None):
    """Stage fields for verified addresses or their existing provider records."""
    if _capture.get() is not None and targets is None:
        yield
        return
    collected = {}
    token = _capture.set((timezone.now(), collected))
    fresh_token = _fresh.set(fresh)
    targeted_token = _targeted.set(targets is not None)
    try:
        yield
        if collected:
            from app.services.sync_lock import run_catalog_write

            run_catalog_write(
                lambda: _publish(collected, targets=targets),
                "publish provider metadata observations",
            )
    finally:
        _targeted.reset(targeted_token)
        _fresh.reset(fresh_token)
        _capture.reset(token)


@contextmanager
def successful_provider_response():
    """Discard a failed fetch's partial evidence even when a refresh handles its error."""
    active = _capture.get()
    if active is None:
        yield
        return
    started, parent = active
    staged = {}
    token = _capture.set((started, staged))
    try:
        yield
    finally:
        _capture.reset(token)
    for key, (fields, ratings, _) in staged.items():
        existing_fields, existing_ratings, _ = parent.setdefault(key, ({}, {}, started))
        existing_fields.update(fields)
        existing_ratings.update(ratings)


def _target_item_ids(targets, addresses):
    from app.models import Item

    address_fields = (
        "source",
        "media_type",
        "library_media_type",
        "media_id",
        "season_number",
        "episode_number",
        "episode_order_id",
        "provider_episode_id",
    )
    targets = [(item, address) for item, address in targets if address in addresses]
    current = {
        pk: tuple(fields)
        for pk, *fields in Item.objects.filter(pk__in={item.pk for item, _ in targets})
        .order_by("pk")
        .select_for_update()
        .values_list("pk", *address_fields)
    }
    matched = defaultdict(list)
    for item, address in targets:
        if current.get(item.pk) == tuple(
            getattr(item, field) for field in address_fields
        ):
            matched[address].append(item.pk)
    return matched


def _publish(collected, *, targets=None):
    from app.models import Item, MetadataObservation

    if targets is not None:
        target_ids = _target_item_ids(targets, {key[:-1] for key in collected})

    by_series = defaultdict(lambda: defaultdict(dict))
    for (
        provider,
        kind,
        series,
        season,
        number,
        native,
        language,
    ), facts in collected.items():
        by_series[provider, kind, series][season, number, native][language] = facts
    for (provider, kind, series), addresses in sorted(by_series.items()):
        if targets is not None:
            matches = {
                pk: languages
                for address, languages in addresses.items()
                for pk in target_ids.get((provider, kind, series, *address), ())
            }
        else:
            rows = Item.objects.filter(
                source=provider,
                media_type=kind,
                media_id=series,
                episode_order__isnull=True,
            )
            seasons = {season for season, _, _ in addresses}
            rows = (
                rows.filter(season_number__in=seasons)
                if None not in seasons
                else rows.filter(season_number__isnull=True)
            )
            matches = {}
            for pk, season, number, native in (
                rows.order_by("pk")
                .select_for_update()
                .values_list("pk", "season_number", "episode_number", "provider_episode_id")
            ):
                address = (season, number, native if kind == "episode" else None)
                if address in addresses:
                    matches[pk] = addresses[address]
        if not matches:
            continue
        prior = {
            (row.item_id, row.requested_language): row
            for row in MetadataObservation.objects.filter(
                item_id__in=matches, provider=provider
            )
        }
        changed = []
        for pk, languages in matches.items():
            for language, (fields, ratings, started) in languages.items():
                row = prior.get((pk, language))
                if row is None:
                    row = MetadataObservation(
                        item_id=pk,
                        provider=provider,
                        requested_language=language,
                        observed_at=started,
                    )
                received = started.isoformat()
                unknown_rating = {"score": None, "scale": 10, "vote_count": None}
                for stored, updates in (
                    (row.fields, fields),
                    (
                        row.ratings,
                        {
                            name: value or unknown_rating
                            for name, value in ratings.items()
                        },
                    ),
                ):
                    for value in stored.values():
                        if isinstance(value, dict):
                            value.setdefault("observed_at", row.observed_at.isoformat())
                    for name, value in updates.items():
                        current = stored.get(name)
                        if (
                            not isinstance(current, dict)
                            or current["observed_at"] <= received
                        ):
                            stored[name] = {**value, "observed_at": received}
                row.observed_at = max(row.observed_at, started)
                changed.append(row)
        MetadataObservation.objects.bulk_create(
            changed,
            update_conflicts=True,
            update_fields=["fields", "ratings", "observed_at"],
            unique_fields=["item", "provider", "requested_language"],
        )


def targets_existing_item():
    """Check whether this refresh may publish only to its addressed Item."""
    return _targeted.get()


def _secondary_address(item, provider, catalogues):
    from app.log_safety import exception_summary
    from app.providers import services

    try:
        return _resolve_secondary_address(item, provider, catalogues)
    except (services.ProviderAPIError, requests.RequestException, ValueError) as error:
        logger.warning(
            "secondary_metadata_refresh_failed item_id=%s provider=%s error=%s",
            item.pk,
            provider,
            exception_summary(error),
        )
        return None


def _resolve_secondary_address(item, provider, catalogues):
    from app.models import Item
    from app.services import metadata_resolution
    from app.services.episode_matching import (
        EpisodeCatalogue,
        match_episode,
        match_season,
    )
    from app.services.floppy_identity import identity_for_item

    identity = identity_for_item(item)
    if not identity:
        return None
    if identity.kind in {"season", "episode"}:
        if {item.source, provider} != {"tmdb", "tvdb"} or item.episode_order_id:
            return None
        key = (item.source, item.media_id, item.library_media_type == "anime", provider)
        if key not in catalogues:
            catalogues[key] = None
            parent = Item.objects.in_series(item).filter(media_type="tv").first()
            series = native_id(
                metadata_resolution.resolve_provider_media_id(
                    parent,
                    provider,
                    route_media_type="tv",
                    persist_links=False,
                )
            )
            if series:
                catalogues[key] = (
                    EpisodeCatalogue(item.source, item.media_id, provider),
                    EpisodeCatalogue(provider, series, item.source),
                )
        if catalogues[key] is None:
            return None
        source, target = catalogues[key]
        series = target.series_id
        if identity.kind == "season":
            season = match_season(source, target, item.season_number)
            return (
                (provider, "season", series, season, None, None)
                if season is not None
                else None
            )
        if item.provider_episode_id and (
            pair := match_episode(
                source,
                target,
                item.season_number,
                item.episode_number,
                item.provider_episode_id,
            )
        ):
            season, episode, native = pair
            return provider, "episode", series, season, episode, native
        return None
    kind = (
        "anime" if provider == "mal" else "tv" if identity.kind == "show" else "movie"
    )
    media_id = native_id(
        metadata_resolution.resolve_provider_media_id(
            item,
            provider,
            route_media_type=kind,
            persist_links=False,
        )
    )
    return (provider, kind, media_id, None, None, None) if media_id else None


def _secondary_providers(viewer, media_type):
    from app.providers import credentials
    from app.services.metadata_fields import CATALOG_PROVIDERS, metadata_preferences

    preferences = metadata_preferences(viewer)
    providers = set(preferences["default_order"])
    for field, order in preferences["field_orders"].items():
        if field != "episode_thumbnail" or media_type == "episode":
            providers.update(order)
    return [
        provider
        for provider in CATALOG_PROVIDERS
        if provider in providers and credentials.is_configured(provider, viewer)
    ]


def _fetch_secondary_observations(
    targets, *, provider, kind, media_id, seasons, episode=None, language
):
    from app.log_safety import exception_summary
    from app.providers import services, tvdb

    try:
        with capture_provider_observations(fresh=True, targets=targets):
            if provider == "tvdb" and kind == "movie":
                tvdb.observe_movie_fields(media_id, language)
            else:
                services.get_media_metadata(
                    kind,
                    media_id,
                    provider,
                    seasons,
                    episode,
                    language=language,
                )
    except (services.ProviderAPIError, requests.RequestException, ValueError) as error:
        logger.warning(
            "secondary_metadata_refresh_failed item_id=%s provider=%s error=%s",
            targets[0][0].pk,
            provider,
            exception_summary(error),
        )
        return False
    return True


def refresh_secondary_provider_observations(item, viewer, *, refreshed=None):
    """Fetch preferred catalogs for an already verified address on explicit refresh."""
    from app.services import metadata_resolution

    providers = _secondary_providers(viewer, item.media_type)
    if not providers:
        return
    language = metadata_resolution.metadata_language_default(viewer, item)
    for provider in providers:
        if provider == item.source or (
            refreshed is not None and (provider, language) in refreshed
        ):
            continue
        address = _secondary_address(item, provider, {})
        if not address:
            continue
        _, kind, media_id, season, episode, _ = address
        fetched = _fetch_secondary_observations(
            [(item, address)],
            provider=provider,
            kind=kind,
            media_id=media_id,
            seasons=[season] if season is not None else None,
            episode=episode,
            language=language,
        )
        if fetched and refreshed is not None:
            refreshed.add((provider, language))


def refresh_secondary_episode_observations(episodes, viewer):
    """Fetch each preferred series and language once for the verified episodes."""
    from app.models import MetadataProviderPreference
    from app.services import metadata_resolution

    providers = _secondary_providers(viewer, "episode")
    if not providers:
        return
    episodes = [
        item
        for item in episodes
        if item.provider_episode_id and not item.episode_order_id
    ]
    if not episodes:
        return
    prefetch_related_objects(episodes, "floppy_identity")
    preferences = {
        preference.item_id: preference
        for preference in MetadataProviderPreference.objects.filter(
            user=viewer, item_id__in=[item.pk for item in episodes]
        )
    }

    batches = defaultdict(list)
    catalogues = {}
    for item in episodes:
        for provider in providers:
            if provider != item.source and (
                address := _secondary_address(item, provider, catalogues)
            ):
                language = metadata_resolution.metadata_language_default(
                    viewer,
                    preference=preferences.get(item.pk),
                )
                batches[provider, address[2], language].append((item, address))
    for (provider, media_id, language), targets in batches.items():
        _fetch_secondary_observations(
            targets,
            provider=provider,
            kind="tv_with_seasons",
            media_id=media_id,
            seasons=sorted({address[3] for _, address in targets}),
            language=language,
        )


def backfill_secondary_provider_observations(item):
    """Collect the secondary fields requested by the Item's active trackers."""
    from django.apps import apps
    from django.contrib.auth import get_user_model

    from app.providers.credentials import current_user_scope

    if item.media_type not in {"movie", "tv", "season", "episode", "anime"}:
        return
    tracker = apps.get_model("app", item.media_type)
    owner_field = "related_season__user_id" if item.media_type == "episode" else "user_id"
    owners = get_user_model().objects.filter(
        pk__in=tracker.objects.filter(item=item).values(owner_field),
        is_active=True,
    ).exclude(metadata_field_preferences={})
    refreshed = set()
    for owner in owners.iterator():
        with current_user_scope(owner):
            refresh_secondary_provider_observations(item, owner, refreshed=refreshed)


def _observe(
    provider,
    kind,
    series,
    language,
    fields,
    ratings,
    *,
    season=None,
    episode=None,
    native=None,
):
    if not fields and not ratings:
        return
    start, collected = _capture.get()
    key = (
        provider,
        kind,
        str(series),
        season,
        episode,
        native,
        normalize_language(language),
    )
    accumulated, scores, _ = collected.setdefault(key, ({}, {}, start))
    accumulated.update(fields)
    scores.update(ratings)


def _field(value, language=None):
    value = value.strip() if isinstance(value, str) else ""
    return {"value": value or None, "language": normalize_language(language) or None}


def _date(value):
    try:
        return date.fromisoformat(value).isoformat() if isinstance(value, str) else None
    except ValueError:
        return None


def _rating(provider, score, votes, scale=10):
    if isinstance(score, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", score):
        score = float(score)
    if isinstance(votes, str) and re.fullmatch(r"[0-9]{1,18}", votes):
        votes = int(votes)
    if (
        type(score) not in (int, float)
        or not math.isfinite(score)
        or not 0 <= score <= scale
    ):
        return {}
    return {
        provider: {
            "score": score,
            "scale": scale,
            "vote_count": votes if type(votes) is int and votes >= 0 else None,
        }
    }


def stored_provider_ratings(item):
    """Read exact, public aggregate scores already persisted on this physical record."""
    ids = item.provider_external_ids or {}
    result = {}
    root = item.media_type in {"tv", "anime", "movie"}
    imdb_id = item.imdb_rating_tconst
    if (
        imdb_id
        and re.fullmatch(r"tt[0-9]+", imdb_id)
        and (
            (
                root
                and imdb_id
                == (item.media_id if item.source == "imdb" else ids.get("imdb_id"))
            )
            or (item.media_type == "episode" and item.imdb_rating_match == "provider")
        )
    ):
        result.update(_rating("imdb", item.imdb_rating, item.imdb_rating_count))
    if (
        root
        and item.trakt_popularity_fetched_at
        and native_id(ids.get("trakt_id"))
        and str(ids.get(f"{item.source}_id", "")) == item.media_id
        and ids.get("trakt_lookup") != "none"
    ):
        result.update(_rating("trakt", item.trakt_rating, item.trakt_rating_count))
    if item.media_type == "anime" and item.source == "mal" and native_id(item.media_id):
        result.update(_rating("mal", item.mal_rating, item.mal_rating_count))
    return result


def _tmdb_image(path, size):
    return (
        f"https://image.tmdb.org/t/p/{size}{path}"
        if isinstance(path, str) and re.fullmatch(r"/[\w.-]+", path)
        else None
    )


def _tmdb_text_language(row, key, value):
    if not value:
        return None
    data = row.get("translations")
    rows = data.get("translations") if isinstance(data, dict) else None
    languages = {
        normalize_language(tr.get("iso_639_1"))
        for tr in (rows if isinstance(rows, list) else [])
        if isinstance(tr, dict)
        and isinstance(tr.get("data"), dict)
        and tr["data"].get(key) == value
    }
    if key in {"name", "title"} and row.get(f"original_{key}") == value:
        languages.add(normalize_language(row.get("original_language")))
    languages.discard("")
    return next(iter(languages)) if len(languages) == 1 else None


def tmdb_record(kind, media_id, row, language=None, *, season=None, episode=None):
    """Use only an exactly identified raw TMDB response, without normalized fallbacks."""
    if not collecting() or not isinstance(row, dict) or row.get("success") is False:
        return
    native = native_id(row.get("id"))
    if not native or (kind in {"movie", "tv"} and str(media_id) != native):
        return
    if season is not None and coordinate(row.get("season_number")) != season:
        return
    if episode is not None and coordinate(row.get("episode_number")) != episode:
        return
    if "show_id" in row and native_id(row["show_id"]) != str(media_id):
        return
    fields = {}
    for key, field in (
        ("title" if kind == "movie" else "name", "title"),
        ("overview", "description"),
    ):
        if key in row and (row[key] is None or isinstance(row[key], str)):
            fields[field] = _field(row[key], _tmdb_text_language(row, key, row[key]))
    images = row["images"] if isinstance(row.get("images"), dict) else {}
    for key, field, size, inventory in (
        ("poster_path", "poster", "w500", "posters"),
        ("backdrop_path", "backdrop", "original", "backdrops"),
        ("still_path", "episode_thumbnail", "w780", "stills"),
    ):
        if key not in row or (field == "episode_thumbnail") != (kind == "episode"):
            continue
        path = row[key]
        url = _tmdb_image(path, size)
        if path not in (None, "") and not url:
            continue
        rows = images.get(inventory)
        matches = {
            normalize_language(r.get("iso_639_1"))
            for r in (rows if isinstance(rows, list) else [])
            if isinstance(r, dict) and path and r.get("file_path") == path
        }
        lang = next(iter(matches)) if len(matches) == 1 else None
        fields[field] = _field(url, lang)
    if isinstance(images.get("logos"), list):
        logos = [
            logo
            for logo in images["logos"]
            if isinstance(logo, dict) and _tmdb_image(logo.get("file_path"), "original")
        ]
        preferred = normalize_language(language or settings.TMDB_LANG).split("-")[0]
        logos.sort(
            key=lambda logo: (
                logo.get("iso_639_1") != preferred,
                logo.get("iso_639_1") is not None,
            )
        )
        logo = logos[0] if logos else {}
        fields["logo"] = _field(
            _tmdb_image(logo.get("file_path"), "original"), logo.get("iso_639_1")
        )
    key = {"tv": "first_air_date", "movie": "release_date"}.get(kind, "air_date")
    if key in row and (row[key] in (None, "") or _date(row[key])):
        fields["release_date"] = _field(_date(row[key]))
    ratings = _rating("tmdb", row.get("vote_average"), row.get("vote_count"))
    if "vote_average" in row and row["vote_average"] is None:
        ratings["tmdb"] = None
    _observe(
        "tmdb",
        kind,
        media_id,
        language or settings.TMDB_LANG,
        fields,
        ratings,
        season=season,
        episode=episode,
        native=native if episode is not None else None,
    )


def _public_image(value):
    if not isinstance(value, str) or value == settings.IMG_NONE:
        return None
    try:
        parsed = urlsplit(value)
        valid = (
            value
            if parsed.scheme == "https"
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            else None
        )
    except ValueError:
        return None
    return valid


def tvdb_record(
    kind, series, row, language=None, *, season=None, episode=None, artwork_types=None
):
    """Keep the TVDB row's own title, art and ratings, including the actual tagged language."""
    from app.providers import tvdb

    if not collecting() or not isinstance(row, dict):
        return
    native = native_id(row.get("id"))
    if not native or (kind in {"movie", "tv"} and str(series) != native):
        return
    if "seriesId" in row and native_id(row["seriesId"]) != str(series):
        return
    if kind == "episode" and coordinate(row.get("number")) != episode:
        return
    lang_by_tvdb = {value: key for key, value in tvdb.ISO_639_1_TO_TVDB.items()}
    translations = row.get("translations")
    translations = translations if isinstance(translations, dict) else {}
    fields = {}
    for key, field, base_keys in (
        ("name", "title", ("name", "seriesName", "episodeName", "title")),
        ("overview", "description", ("overview", "overviewText")),
    ):
        translated = tvdb._find_translation(row, key, language=language)
        if not translated and not any(k in row for k in base_keys):
            continue
        base_value = next((row[k] for k in base_keys if row.get(k)), None)
        value = translated or tvdb._normalize_text_value(base_value)
        if base_value and not value:
            continue
        languages = set()
        if translated:
            for code, entries in translations.items():
                if (
                    isinstance(entries, dict)
                    and str(entries.get(key) or "").strip() == translated
                ):
                    languages.add(
                        (tvdb._translation_language(entries) or code)
                        if code != row.get("_untagged_translation")
                        else ""
                    )
                if code == key and isinstance(entries, list):
                    for entry in entries:
                        if (
                            isinstance(entry, dict)
                            and tvdb._translation_entry_value(entry, key) == translated
                        ):
                            languages.add(tvdb._translation_language(entry))
        else:
            languages.add(
                tvdb._translation_language(base_value)
                or tvdb._translation_language(row)
            )
        languages.discard("")
        actual = next(iter(languages)) if len(languages) == 1 else None
        fields[field] = _field(value, lang_by_tvdb.get(actual, actual))
    direct_art = "episode_thumbnail" if kind == "episode" else "poster"
    if "image" in row and (
        row["image"] in (None, "", settings.IMG_NONE) or _public_image(row["image"])
    ):
        fields[direct_art] = _field(_public_image(row["image"]))
    arts = row.get("artworks")
    if isinstance(arts, list) and artwork_types is not None:
        for label, field in (
            ("poster", "poster"),
            ("background", "backdrop"),
            ("clearlogo", "logo"),
        ):
            if kind == "episode":
                continue
            matches = [
                art
                for art in arts
                if isinstance(art, dict)
                and artwork_types.get(str(art.get("type"))) == label
                and _public_image(art.get("image"))
            ]
            requested = tvdb._preferred_language_code(language)
            matches.sort(
                key=lambda art: (
                    art.get("language") != requested,
                    bool(art.get("language")),
                )
            )
            selected = matches[0] if matches else {}
            if field != "poster" or not fields.get("poster", {}).get("value"):
                fields[field] = _field(
                    _public_image(selected.get("image")),
                    lang_by_tvdb.get(
                        selected.get("language"), selected.get("language")
                    ),
                )
            elif selected.get("image") == fields["poster"]["value"]:
                fields["poster"] = _field(
                    fields["poster"]["value"],
                    lang_by_tvdb.get(
                        selected.get("language"), selected.get("language")
                    ),
                )
    date_key = "aired" if kind == "episode" else "firstAired"
    if date_key in row and (row[date_key] in (None, "") or _date(row[date_key])):
        fields["release_date"] = _field(_date(row[date_key]))
    ratings = {}
    # TVDB's extended record "score" measures popularity, not a viewer rating.
    for score_key, count_key in (
        ("siteRating", "siteRatingCount"),
        ("averageRating", "scoreCount"),
    ):
        if score_key in row and row[score_key] is not None:
            ratings = _rating("tvdb", row[score_key], row.get(count_key))
            break
    if not ratings and "siteRating" in row and row["siteRating"] is None:
        ratings["tvdb"] = None
    _observe(
        "tvdb",
        kind,
        series,
        language or settings.TMDB_LANG,
        fields,
        ratings,
        season=season,
        episode=episode,
        native=native if episode is not None else None,
    )


def mal_record(kind, media_id, row):
    """MAL labels its alternative English title; other returned prose has no language tag."""
    from app.providers import mal

    if (
        not collecting()
        or not isinstance(row, dict)
        or native_id(row.get("id")) != str(media_id)
    ):
        return
    fields = {}
    if "title" in row:
        value = mal.get_title_fields(row).get("title")
        english = (row.get("alternative_titles") or {}).get("en")
        english_titles = english if isinstance(english, list) else [english]
        fields["title"] = _field(
            value, "en" if value and value in english_titles else None
        )
    if "synopsis" in row:
        fields["description"] = _field(row.get("synopsis"))
    if "main_picture" in row:
        fields["poster"] = _field(
            _public_image((row.get("main_picture") or {}).get("large"))
        )
    if "start_date" in row:
        fields["release_date"] = _field(_date(row.get("start_date")))
    ratings = _rating("mal", row.get("mean"), row.get("num_scoring_users"))
    if "mean" in row and row["mean"] is None:
        ratings["mal"] = None
    _observe("mal", kind, media_id, "", fields, ratings)
