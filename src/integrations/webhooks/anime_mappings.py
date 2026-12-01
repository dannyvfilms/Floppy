import contextlib
import time

from django.conf import settings
from django.core.cache import cache

import app

CACHE_KEY = "anibridge_v3_mapping_data"
URL = (
    "https://github.com/anibridge/anibridge-mappings/releases/download/v3/"
    "mappings.min.json"
)

# Minimum "provider:id" descriptor components; a third "sNN" component adds a season.
DESCRIPTOR_MIN_PARTS = 2
DESCRIPTOR_SEASON_PART_INDEX = 3

# The mapping table is a multi-MB blob that changes at most once a day (see
# CACHE_TIMEOUT), but this is called on every media-server webhook event.
# Memoize it per-process for a short window to avoid re-transferring and
# re-deserializing it from Redis on every call.
_LOCAL_CACHE_TTL_SECONDS = 300
_local_cache: dict[str, object] = {"data": None, "fetched_at": 0.0}


def fetch_mapping_data():
    """Fetch anime mapping data with an optional local data override."""
    mapping_override = getattr(settings, "ANIBRIDGE_MAPPING_DATA_OVERRIDE", None)
    if mapping_override is not None:
        return mapping_override

    now = time.monotonic()
    if (
        _local_cache["data"] is not None
        and now - _local_cache["fetched_at"] < _LOCAL_CACHE_TTL_SECONDS
    ):
        return _local_cache["data"]

    data = cache.get(CACHE_KEY)
    if data is None:
        data = app.providers.services.api_request(
            "GITHUB",
            "GET",
            URL,
        )
        cache.set(CACHE_KEY, data)

    _local_cache["data"] = data
    _local_cache["fetched_at"] = now
    return data


def get_mal_id_from_anidb(mapping_data, anidb_id, episode_number):
    """Find a MAL ID from AniBridge's AniDB-based anime mappings."""
    descriptors = [f"anidb:{anidb_id}:R"]
    descriptors.extend(
        descriptor
        for descriptor in mapping_data
        if descriptor.startswith(f"anidb:{anidb_id}:") and descriptor not in descriptors
    )

    for descriptor in descriptors:
        mal_id, mal_episode_number = _get_mal_mapping(
            mapping_data,
            descriptor,
            episode_number,
        )
        if mal_id:
            return mal_id, mal_episode_number
    return None, None


def get_mal_id_from_tvdb(
    mapping_data,
    tvdb_id,
    season_number,
    episode_number,
):
    """Find a MAL ID from AniBridge's TVDB-based anime mappings."""
    return _get_mal_mapping(
        mapping_data,
        f"tvdb_show:{tvdb_id}:s{season_number}",
        episode_number,
    )


def get_mal_ids_for_series(mapping_data, *, tmdb_id=None, tvdb_id=None):
    """Return the MAL ids AniBridge files under a show's regular seasons.

    Specials are left out: an OVA tracked on MAL does not make the show's
    regular episodes part of the MAL library.
    """
    prefixes = tuple(
        f"{provider}_show:{series_id}:s"
        for provider, series_id in (("tmdb", tmdb_id), ("tvdb", tvdb_id))
        if series_id not in (None, "")
    )
    if not prefixes or not isinstance(mapping_data, dict):
        return set()

    mal_ids = set()
    for source_descriptor, targets in mapping_data.items():
        if not source_descriptor.startswith(prefixes):
            continue
        if source_descriptor.endswith(":s0"):
            continue
        for descriptor in targets:
            mal_id = _parse_mal_descriptor(descriptor)
            if mal_id is not None:
                mal_ids.add(str(mal_id))
    return mal_ids


def get_mal_id_from_series(mapping_data, provider, series_id, season, episode):
    """Resolve only unique, one-to-one episode mappings for outbound counts."""
    if provider not in {"tmdb", "tvdb"}:
        return None, None
    candidates = set()
    targets = mapping_data.get(f"{provider}_show:{series_id}:s{season}", {})
    try:
        for descriptor, ranges in targets.items():
            mal_id = _parse_mal_descriptor(descriptor)
            if mal_id is None:
                continue
            # Several MAL ids for one range can't give a single count, but
            # only for the episodes that range covers.
            several_ids = "," in descriptor
            if not ranges:
                if several_ids:
                    return None, None
                candidates.add((mal_id, episode))
            for source_range, target_range in ranges.items():
                source_start, source_end = _parse_episode_range(source_range)
                if episode < source_start or (source_end is not None and episode > source_end):
                    continue
                if several_ids or "|" in target_range:
                    return None, None
                mapped = _map_target_episode_number(target_range, episode - source_start)
                if mapped is not None:
                    candidates.add((mal_id, mapped))
    except (TypeError, ValueError, AttributeError):
        return None, None
    return candidates.pop() if len(candidates) == 1 else (None, None)


def get_tmdb_episode_mapping(
    mapping_data,
    tmdb_id,
    season_number,
    episode_number,
    *,
    tvdb_id=None,
):
    """Map an anime episode onto TMDB's season and episode numbering.

    AniBridge entries are directional, and only the TVDB season slice can name
    a TMDB target for the already resolved show, so the source identity is
    fixed to TVDB and the target to that same show. A direct link wins;
    without one the episode pivots through the MAL or AniList entry both sides
    map: TVDB splits Medabots' 52 episodes into S1 and S2, while TMDB keeps
    them in S1 and links them only through AniList. AniDB is left out: its
    season links are not reliable enough to move a watch.
    """
    if not isinstance(mapping_data, dict) or tmdb_id in (None, ""):
        return None
    if tvdb_id in (None, ""):
        return None

    try:
        source_season = int(season_number)
        source_episode = int(episode_number)
    except (TypeError, ValueError):
        return None
    # Season 0 is deliberately excluded on both sides: the graph's season-0
    # slice is populated but is never a canonical target.
    if source_season <= 0 or source_episode <= 0:
        return None

    targets = mapping_data.get(f"tvdb_show:{tvdb_id}:s{source_season}", {})
    if not isinstance(targets, dict):
        return None

    target_prefix = f"tmdb_show:{tmdb_id}:s"
    candidates = set()
    try:
        for descriptor, ranges in targets.items():
            if not descriptor.startswith(target_prefix):
                continue
            target_season = int(descriptor[len(target_prefix) :])
            target_episode = _one_to_one_target(ranges, source_episode)
            if target_season > 0 and target_episode and target_episode > 0:
                candidates.add((target_season, target_episode))

        if not candidates:
            tmdb_seasons = {
                number: mapping_data[f"{target_prefix}{number}"]
                for number in range(1, TMDB_SEASON_PROBE_LIMIT)
                if f"{target_prefix}{number}" in mapping_data
            }
            for pivot in ("mal:", "anilist:"):
                for descriptor, ranges in targets.items():
                    if not descriptor.startswith(pivot) or "," in descriptor:
                        continue
                    pivot_episode = _one_to_one_target(ranges, source_episode)
                    if pivot_episode is None:
                        continue
                    for number, tmdb_targets in tmdb_seasons.items():
                        if descriptor not in tmdb_targets:
                            continue
                        mapped = _one_to_one_source(
                            tmdb_targets[descriptor], pivot_episode
                        )
                        if mapped and mapped > 0:
                            candidates.add((number, mapped))
                if candidates:
                    break
    except (TypeError, ValueError, AttributeError):
        return None

    # Identical source ranges can sit under two target seasons, so the only
    # serialisation-independent answer is to refuse the ambiguous mapping and
    # let the caller fall back rather than trust JSON key order.
    if len(candidates) != 1:
        return None
    return candidates.pop()


def get_mal_id_from_tmdb_movie(mapping_data, tmdb_movie_id):
    """Find MAL ID from TMDB movie mapping."""
    return _get_mal_mapping(
        mapping_data,
        f"tmdb_movie:{tmdb_movie_id}",
    )


def get_mal_id_from_imdb(mapping_data, imdb_id):
    """Find MAL ID from IMDB ID mapping."""
    return _get_mal_mapping(
        mapping_data,
        f"imdb_movie:{imdb_id}",
    )


def get_tmdb_movie_id_from_mal_id(mapping_data, mal_id):
    """Find TMDB movie ID for a MAL anime ID (reverse lookup for anime movies)."""
    mal_id_str = str(mal_id)
    for source_descriptor, targets in mapping_data.items():
        if not source_descriptor.startswith("tmdb_movie:"):
            continue
        for target_descriptor in targets:
            found_id = _parse_mal_descriptor(target_descriptor)
            if found_id is not None and str(found_id) == mal_id_str:
                return source_descriptor.split(":", 1)[1]
    return None


def get_series_episode_from_mal(mapping_data, mal_id, mal_episode, provider="tmdb"):
    """Return (series_id, season, episode) for a MAL episode, or None.

    The reverse of get_mal_id_from_series: only a single one-to-one range
    that covers the MAL episode counts, so a MAL entry split across seasons
    lands in the season that actually holds the episode.
    """
    candidates = set()
    prefix = f"{provider}_show:"
    try:
        for source_descriptor, targets in mapping_data.items():
            parts = source_descriptor.split(":")
            if (
                not source_descriptor.startswith(prefix)
                or len(parts) < DESCRIPTOR_SEASON_PART_INDEX
                or not parts[2].startswith("s")
            ):
                continue
            season = int(parts[2][1:])
            for target_descriptor, ranges in targets.items():
                if "," in target_descriptor:
                    continue
                if str(_parse_mal_descriptor(target_descriptor)) != str(mal_id):
                    continue
                if not ranges:
                    candidates.add((parts[1], season, mal_episode))
                for source_range, target_range in ranges.items():
                    if "|" in target_range or "," in target_range:
                        continue
                    target_start, target_end = _parse_episode_range(target_range)
                    if mal_episode < target_start or (
                        target_end is not None and mal_episode > target_end
                    ):
                        continue
                    source_start, source_end = _parse_episode_range(source_range)
                    episode = source_start + mal_episode - target_start
                    if source_end is None or episode <= source_end:
                        candidates.add((parts[1], season, episode))
    except (TypeError, ValueError, AttributeError):
        return None
    return candidates.pop() if len(candidates) == 1 else None


# Highest TMDB season probed when pivoting a TVDB episode onto a TMDB show.
TMDB_SEASON_PROBE_LIMIT = 100


def _one_to_one_target(ranges, episode):
    """Map an episode through ranges that send it to exactly one target episode."""
    candidates = set()
    for source_range, target_range in (ranges or {"1-": "1-"}).items():
        # A ratio sends one episode to several; a comma only joins the pieces
        # of one target sequence, so it stays one-to-one.
        if "|" in target_range:
            continue
        source_start, source_end = _parse_episode_range(source_range)
        if episode < source_start or (source_end is not None and episode > source_end):
            continue
        candidates.add(_map_target_episode_number(target_range, episode - source_start))
    return candidates.pop() if len(candidates) == 1 else None


def _one_to_one_source(ranges, target_episode):
    """Return the source episode that ranges map onto target_episode, if unique."""
    candidates = set()
    for source_range, target_range in (ranges or {"1-": "1-"}).items():
        if "|" in target_range or "," in target_range:
            continue
        target_start, target_end = _parse_episode_range(target_range)
        if target_episode < target_start or (
            target_end is not None and target_episode > target_end
        ):
            continue
        source_start, source_end = _parse_episode_range(source_range)
        episode = source_start + target_episode - target_start
        if source_end is None or episode <= source_end:
            candidates.add(episode)
    return candidates.pop() if len(candidates) == 1 else None


def find_entries_for_mal_id(mapping_data, mal_id):
    """Find TVDB/TMDB provider link dicts for a given MAL ID (reverse lookup)."""
    results = []
    for source_descriptor, targets in mapping_data.items():
        for target_descriptor, ranges in targets.items():
            parsed = _parse_mal_descriptor(target_descriptor)
            if parsed is None or str(parsed) != str(mal_id):
                continue
            link = _parse_source_descriptor_to_link(source_descriptor, ranges)
            if link:
                results.append(link)
    return results


def _parse_source_descriptor_to_link(descriptor, ranges):
    """Parse a source descriptor and ranges into a provider link dict."""
    parts = descriptor.split(":")
    if len(parts) < DESCRIPTOR_MIN_PARTS:
        return None

    provider = parts[0]
    series_id = parts[1]

    episode_offset = 0
    if ranges:
        first_source_str = next(iter(ranges))
        first_target_str = ranges[first_source_str]
        source_start, _ = _parse_episode_range(first_source_str)
        clean_target = first_target_str.split("|")[0].split(",")[0]
        target_start, _ = _parse_episode_range(clean_target)
        episode_offset = source_start - target_start

    season = None
    if len(parts) >= DESCRIPTOR_SEASON_PART_INDEX and parts[2].startswith("s"):
        with contextlib.suppress(ValueError):
            season = int(parts[2][1:])

    if provider == "tvdb_show":
        return {
            "tvdb_id": series_id,
            "season_number": season,
            "episode_offset": episode_offset,
        }
    if provider == "tmdb_show":
        return {
            "tmdb_id": series_id,
            "season_number": season,
            "episode_offset": episode_offset,
        }

    return None


def _get_mal_mapping(mapping_data, source_descriptor, episode_number=None):
    """Return a MAL ID and optional episode number for an AniBridge descriptor."""
    targets = mapping_data.get(source_descriptor, {})
    for target_descriptor, ranges in targets.items():
        mal_id = _parse_mal_descriptor(target_descriptor)
        if mal_id is None:
            continue

        if episode_number is None:
            return mal_id

        mapped_episode_number = _map_episode_number(ranges, episode_number)
        if mapped_episode_number is not None:
            return mal_id, mapped_episode_number

    if episode_number is None:
        return None
    return None, None


def _parse_mal_descriptor(descriptor):
    """Parse MAL ID from an AniBridge target descriptor."""
    if not isinstance(descriptor, str):
        return None

    parts = descriptor.split(":", 2)
    if len(parts) < DESCRIPTOR_MIN_PARTS:
        return None

    provider, media_id = parts[:2]
    if provider != "mal":
        return None
    return _parse_mal_id(media_id)


def _map_episode_number(ranges, episode_number):
    """Map a source episode number through AniBridge episode ranges."""
    if not ranges:
        return episode_number

    for source_range, target_range in ranges.items():
        source_start, source_end = _parse_episode_range(source_range)
        if episode_number < source_start:
            continue
        if source_end is not None and episode_number > source_end:
            continue

        source_offset = episode_number - source_start
        return _map_target_episode_number(target_range, source_offset)

    return None


def _map_target_episode_number(target_range, source_offset):
    """Return the target episode at a zero-based source range offset."""
    target_ranges, _, ratio_text = target_range.partition("|")
    target_start, _ = _parse_episode_range(target_ranges.split(",")[0])

    if ratio_text:
        ratio = int(ratio_text)
        if ratio > 0:
            return target_start + ((source_offset + 1) * ratio) - 1
        return target_start + ((source_offset + 1) // abs(ratio))

    remaining_offset = source_offset
    for target_range_part in target_ranges.split(","):
        target_start, target_end = _parse_episode_range(target_range_part)
        if target_end is None:
            return target_start + remaining_offset

        target_length = target_end - target_start + 1
        if remaining_offset < target_length:
            return target_start + remaining_offset
        remaining_offset -= target_length

    return None


def _parse_episode_range(episode_range):
    """Parse an AniBridge episode range into start and optional end numbers."""
    if "-" not in episode_range:
        episode_number = int(episode_range)
        return episode_number, episode_number

    start, end = episode_range.split("-", 1)
    return int(start), int(end) if end else None


def _parse_mal_id(mal_id):
    """Parse MAL ID from potentially comma-separated string."""
    if isinstance(mal_id, str) and "," in mal_id:
        mal_id = mal_id.split(",")[0].strip()
    if isinstance(mal_id, str) and mal_id.isdigit():
        return int(mal_id)
    return mal_id
