"""Helper functions for extracting collection metadata from various sources."""

import logging
import re
import unicodedata

logger = logging.getLogger(__name__)

# A frame is put in a resolution bucket by its width or its height, so a
# scope film cropped to 1920x800 is still 1080p: (label, min width, min height).
_RESOLUTION_BUCKETS = (
    ("8K", 6400, 3600),
    ("4K", 3200, 2000),
    ("1080p", 1800, 1000),
    ("720p", 1200, 700),
)
_SD_PAL_MIN_HEIGHT = 481

# Audio labels from best to worst, used to pick a file's main track.
_AUDIO_RANKING = (
    "Dolby Atmos",
    "DTS:X",
    "Dolby TrueHD",
    "DTS-HD MA",
    "PCM",
    "FLAC",
    "ALAC",
    "DTS-HD HRA",
    "Dolby Digital Plus",
    "DTS",
    "Dolby Digital",
)
_AUDIO_BY_CODEC = {
    "truehd": "Dolby TrueHD",
    "eac3": "Dolby Digital Plus",
    "ac3": "Dolby Digital",
    "aac": "AAC",
    "flac": "FLAC",
    "alac": "ALAC",
    "mp3": "MP3",
    "mp2": "MP2",
    "opus": "Opus",
    "vorbis": "Vorbis",
}
_CHANNELS_BY_COUNT = {
    1: "Mono",
    2: "Stereo",
    3: "2.1",
    4: "4.0",
    5: "5.0",
    6: "5.1",
    7: "6.1",
    8: "7.1",
}
_CHANNEL_LAYOUT = re.compile(r"\d+\.\d+(?:\.\d+)?")
_COMMENTARY_WORDS = ("commentary", "commentaire", "kommentar", "descriptive")

# Other spellings of one value: the API, the Trakt import (dolby_truehd,
# hdr10_plus) and Radarr/Sonarr quality names all write these fields.
_AV_SYNONYMS = {
    "hdr": {"dv": "dolbyvision", "dovi": "dolbyvision"},
    "audio_codec": {
        "atmos": "dolbyatmos",
        "ddplusatmos": "dolbyatmos",
        "truehdatmos": "dolbyatmos",
        "dolbytruehdatmos": "dolbyatmos",
        "dolbydigitalplusatmos": "dolbyatmos",
        "truehd": "dolbytruehd",
        "ddplus": "dolbydigitalplus",
        "ddp": "dolbydigitalplus",
        "eac3": "dolbydigitalplus",
        "dd": "dolbydigital",
        "ac3": "dolbydigital",
        "dtshdmasteraudio": "dtshdma",
        "dtsma": "dtshdma",
        "dtshr": "dtshdhra",
        "dtshdhighresolution": "dtshdhra",
        "lpcm": "pcm",
        "wav": "pcm",
        "oggopus": "opus",
        "ogg": "vorbis",
    },
}
# A resolution is compared by its class, found in any spelling: "4K",
# "2160p", "Remux-2160p", "uhd_4k"; "hd_1080i" and "1080p" are one class.
_RESOLUTION_CLASSES = (
    ("8k", ("4320", "8k")),
    ("4k", ("2160", "4k", "uhd")),
    ("1080", ("1080",)),
    ("720", ("720",)),
    ("576", ("576",)),
    ("480", ("480", "sd", "dvd")),
)
# HDR10+ and most Dolby Vision files carry an HDR10 base layer.
_HDR10_FAMILY = {"hdr10", "hdr10plus", "dolbyvision"}
# Formats a file can be labelled by its core: an Atmos file is also TrueHD
# or Dolby Digital Plus, a DTS:X file also DTS-HD MA and DTS.
_AUDIO_CORES = {
    "dolbyatmos": {"dolbytruehd", "dolbydigitalplus"},
    "dtsx": {"dtshdma", "dts"},
    "dtshdma": {"dts"},
    "dtshdhra": {"dts"},
}


def av_value_key(field, value):
    """Return one spelling of an A/V value: casefolded letters and digits.

    "Dolby Atmos" and "DD+ Atmos" give one key, "HDR10" and "HDR10+" two.
    """
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = "".join(char for char in text.replace("+", "plus") if char.isalnum())
    return _AV_SYNONYMS.get(field, {}).get(text, text)


def av_values_agree(field, stored, measured):
    """Whether a stored value could describe the file that was measured.

    Used to match a file with a copy entered elsewhere, so it is lenient
    with spellings and precision: "Remux-2160p" agrees with "4K", "7.1.4"
    with "7.1", "Dolby TrueHD" with "Dolby Atmos". A value that can't be
    read (Radarr's "BR-DISK") agrees with anything.
    """
    if field == "resolution":
        classes = {_resolution_class(stored), _resolution_class(measured)}
        return None in classes or len(classes) == 1
    if field == "audio_channels":
        beds = {_channel_bed(stored), _channel_bed(measured)}
        return None in beds or len(beds) == 1
    stored_key, measured_key = (
        av_value_key(field, stored),
        av_value_key(field, measured),
    )
    if stored_key == measured_key:
        return True
    if field == "hdr":
        return {stored_key, measured_key} <= _HDR10_FAMILY
    if field == "audio_codec":
        return stored_key in _AUDIO_CORES.get(
            measured_key, ()
        ) or measured_key in _AUDIO_CORES.get(stored_key, ())
    return False


def _resolution_class(value):
    text = av_value_key("resolution", value)
    return next(
        (name for name, marks in _RESOLUTION_CLASSES if any(m in text for m in marks)),
        None,
    )


def _channel_bed(value):
    """Return "N.M" for a channel value, without height channels; else None."""
    text = str(value or "").strip().lower()
    if text.isdigit():
        text = _CHANNELS_BY_COUNT.get(int(text), "").lower()
    text = {"mono": "1.0", "stereo": "2.0"}.get(text, text)
    match = re.match(r"(\d+)\.(\d+)", text)
    return f"{match[1]}.{match[2]}" if match else None


def collection_av_labels(
    *,
    width=None,
    height=None,
    video_range_type=None,
    color_transfer=None,
    audio_codec=None,
    audio_profile=None,
    audio_spatial_format=None,
    channel_layout=None,
    channels=None,
):
    """Return a file's A/V values as the collection edit form spells them.

    The one place a media server's raw stream values become collection
    labels, so every source stores the same words. Where the form has no
    choice (DTS-HD HRA, Opus, 576p), the readable name is used.
    """
    return {
        "resolution": _resolution_label(width, height),
        "hdr": _hdr_label(video_range_type, color_transfer),
        "audio_codec": _audio_codec_label(
            audio_codec, audio_profile, audio_spatial_format
        ),
        "audio_channels": _audio_channels_label(channel_layout, channels),
    }


def _resolution_label(width, height):
    # Never "1080i": the form has no interlaced choice, and Jellyfin reports
    # a file whose field order it can't read as interlaced.
    width, height = int(width or 0), int(height or 0)
    if not width and not height:
        return ""
    return next(
        (
            name
            for name, min_width, min_height in _RESOLUTION_BUCKETS
            if width >= min_width or height >= min_height
        ),
        "576p" if height >= _SD_PAL_MIN_HEIGHT else "480p",
    )


def _hdr_label(video_range_type, color_transfer):
    range_type = str(video_range_type or "")
    if range_type.startswith("DOVI") and range_type != "DOVIInvalid":
        return "Dolby Vision"
    label = {"HDR10Plus": "HDR10+", "HDR10": "HDR10", "HLG": "HLG"}.get(range_type)
    if label or range_type == "SDR":
        return label or ""
    # Unknown or invalid Dolby Vision metadata: the transfer still tells.
    transfer = str(color_transfer or "").lower()
    return {"smpte2084": "HDR10", "arib-std-b67": "HLG"}.get(transfer, "")


def _audio_codec_label(codec, profile, spatial_format):
    codec = str(codec or "").lower()
    if not codec:
        return ""
    profile = str(profile or "").lower()
    spatial = str(spatial_format or "").lower()
    if spatial == "dolbyatmos" or "atmos" in profile:
        return "Dolby Atmos"
    if codec in ("dts", "dca"):
        if spatial == "dtsx" or "dts:x" in profile or "dts-x" in profile:
            return "DTS:X"
        if "ma" in profile.split():
            return "DTS-HD MA"
        if "hra" in profile.split():
            return "DTS-HD HRA"
        return "DTS"
    if codec.startswith("pcm_"):
        return "PCM"
    if codec.startswith("wma"):
        return "WMA"
    return _AUDIO_BY_CODEC.get(codec, codec.upper())


def _audio_channels_label(channel_layout, channels):
    layout = str(channel_layout or "").lower().split("(")[0].strip()
    layout = {"1.0": "mono", "2.0": "stereo"}.get(layout, layout)
    if layout in ("mono", "stereo"):
        return layout.capitalize()
    if _CHANNEL_LAYOUT.fullmatch(layout):
        return layout
    try:
        count = int(channels or 0)
    except (TypeError, ValueError):
        count = 0
    return _CHANNELS_BY_COUNT.get(count, "")


def extract_collection_metadata_from_plex(plex_metadata):
    """Extract format metadata from Plex API metadata response.

    Args:
        plex_metadata: Plex metadata dict from fetch_metadata API call

    Returns:
        Dict with normalized fields: resolution, hdr, audio_codec, audio_channels, media_type
    """
    if not plex_metadata:
        return {}

    result = {
        "resolution": "",
        "hdr": "",
        "audio_codec": "",
        "audio_channels": "",
        "bitrate": None,
        "media_type": "",
    }

    # Plex returns Media as a list in the metadata
    media_list = plex_metadata.get("Media") or []
    if not media_list:
        return result

    # Use first media item (usually there's only one)
    media = media_list[0] if isinstance(media_list, list) else media_list

    # Extract video resolution
    video_resolution = media.get("videoResolution") or media.get("videoResolution")
    if video_resolution:
        # Normalize: "1080" -> "1080p", "4k" -> "4k", "sd" -> "480p"
        resolution_map = {
            "1080": "1080p",
            "720": "720p",
            "480": "480p",
            "sd": "480p",
            "4k": "4k",
            "uhd": "4k",
        }
        result["resolution"] = resolution_map.get(
            video_resolution.lower(),
            video_resolution.lower(),
        )

    # Extract video codec (may indicate HDR)
    video_codec = media.get("videoCodec") or ""
    if video_codec:
        codec_lower = video_codec.lower()
        # HEVC/H.265 often used for HDR
        # HEVC/H.265 with HDR explicitly mentioned in the codec string
        if ("hevc" in codec_lower or "h265" in codec_lower) and "hdr" in codec_lower:
            if "dolby" in codec_lower or "dv" in codec_lower:
                result["hdr"] = "Dolby Vision"
            else:
                result["hdr"] = "HDR10"
            # May need additional logic to detect HDR from other metadata

    # Extract audio codec
    audio_codec = media.get("audioCodec") or ""
    if audio_codec:
        # Normalize codec names
        codec_map = {
            "dca": "DTS",
            "dts": "DTS",
            "truehd": "TrueHD",
            "ac3": "AC3",
            "aac": "AAC",
            "eac3": "E-AC3",
            "flac": "FLAC",
            "mp3": "MP3",
            "opus": "Opus",
            "vorbis": "Vorbis",
        }
        codec_lower = audio_codec.lower()
        result["audio_codec"] = codec_map.get(codec_lower, audio_codec)

    # Extract audio channels
    audio_channels = media.get("audioChannels") or media.get("audioChannels")
    if audio_channels:
        # Normalize: "2" -> "2.0", "6" -> "5.1", "8" -> "7.1"
        channel_map = {
            "1": "1.0",
            "2": "2.0",
            "6": "5.1",
            "8": "7.1",
        }
        channels_str = str(audio_channels)
        result["audio_channels"] = channel_map.get(channels_str, channels_str)

    # Extract bitrate (in kbps)
    bitrate = media.get("bitrate")
    if bitrate:
        try:
            result["bitrate"] = int(bitrate)
        except (TypeError, ValueError):
            result["bitrate"] = None

    # Extract container (helps determine source type)
    container = media.get("container") or ""
    if container:
        # Infer media_type from container (mkv/mp4 often digital, but not always)
        # This is a heuristic - user may need to override
        container_lower = container.lower()
        if container_lower in ("mkv", "mp4", "m4v", "avi"):
            result["media_type"] = "digital"
        # Could also check library section type if available

    # Check for 3D flag (if available in Plex metadata)
    # Plex may not have explicit 3D flag, would need to check other fields

    return result


def extract_collection_metadata_from_jellyfin(media_source, item=None):
    """Return one Jellyfin version's A/V values for its collection copy.

    ``media_source`` is one entry of an item's ``MediaSources`` and ``item``
    the item it came with. A value is None when Jellyfin has not read the
    file's streams yet, and "" when it read them and found none (an SDR
    file has no HDR). 3D comes from the file name, so it is always known.
    The bitrate is the main audio track's, in kbps as the field's help text
    says. Jellyfin reports a typical rate when the file states none, so it
    can be an estimate; it is None only when Jellyfin gives no rate.
    """
    is_3d = bool(
        media_source.get("Video3DFormat") or (item or {}).get("Video3DFormat"),
    )
    streams = media_source.get("MediaStreams") or []
    if not streams:
        return {
            "resolution": None,
            "hdr": None,
            "audio_codec": None,
            "audio_channels": None,
            "bitrate": None,
            "is_3d": is_3d,
        }
    video = next((s for s in streams if s.get("Type") == "Video"), {})
    audio = _main_audio_stream(streams) or {}
    labels = collection_av_labels(
        width=video.get("Width"),
        height=video.get("Height"),
        video_range_type=video.get("VideoRangeType"),
        color_transfer=video.get("ColorTransfer"),
        audio_codec=audio.get("Codec"),
        audio_profile=audio.get("Profile"),
        audio_spatial_format=audio.get("AudioSpatialFormat"),
        channel_layout=audio.get("ChannelLayout"),
        channels=audio.get("Channels"),
    )
    return {**labels, "bitrate": _kbps(audio.get("BitRate")), "is_3d": is_3d}


def _kbps(bits_per_second):
    try:
        return round(int(bits_per_second or 0) / 1000) or None
    except (TypeError, ValueError):
        return None


def _main_audio_stream(streams):
    """Return the track a viewer hears: the default one, or a better twin.

    Commentary and description tracks are skipped unless nothing else is
    left. The default track (else the first) is replaced only by a track in
    the same language with at least as many channels and a better codec, so
    a lossless track the player does not pick by default still counts.
    """
    tracks = [s for s in streams if s.get("Type") == "Audio"]
    main = [s for s in tracks if not _is_commentary(s)] or tracks
    if not main:
        return None
    best = next((s for s in main if s.get("IsDefault")), main[0])
    for stream in main:
        if (
            _audio_language(stream) == _audio_language(best)
            and _channel_count(stream) >= _channel_count(best)
            and _audio_rank(stream) > _audio_rank(best)
        ):
            best = stream
    return best


def _is_commentary(stream):
    title = str(stream.get("Title") or "").lower()
    return str(stream.get("Language") or "").lower() == "zxx" or any(
        word in title for word in _COMMENTARY_WORDS
    )


def _audio_language(stream):
    language = str(stream.get("Language") or "").lower()
    return "" if language in ("und", "unk") else language


def _channel_count(stream):
    try:
        return int(stream.get("Channels") or 0)
    except (TypeError, ValueError):
        return 0


def _audio_rank(stream):
    label = _audio_codec_label(
        stream.get("Codec"),
        stream.get("Profile"),
        stream.get("AudioSpatialFormat"),
    )
    if label not in _AUDIO_RANKING:
        return 0
    return len(_AUDIO_RANKING) - _AUDIO_RANKING.index(label)


def extract_book_format_from_provider(provider_metadata, source):
    """Extract book format from provider metadata (Hardcover or OpenLibrary).

    Args:
        provider_metadata: Provider metadata dict
        source: Source name (e.g., "hardcover", "openlibrary")

    Returns:
        Normalized format string or None if not available
    """
    if not provider_metadata:
        return None

    details = provider_metadata.get("details", {})
    if not details:
        return None

    format_value = None
    if source == "hardcover":
        format_value = details.get("format")
    elif source == "openlibrary":
        format_value = details.get("physical_format")

    if not format_value:
        return None

    # Normalize format values
    format_map = {
        "hardcover": "hardcover",
        "paperback": "paperback",
        "ebook": "ebook",
        "e-book": "ebook",
        "audiobook": "audiobook",
        "audio book": "audiobook",
        "kindle": "ebook",
        "epub": "ebook",
    }

    format_lower = format_value.lower()
    return format_map.get(format_lower, format_lower)


def extract_game_platform_from_igdb(igdb_metadata, import_source=None):
    """Extract platform/store information from IGDB metadata for game collection entries.

    Args:
        igdb_metadata: IGDB metadata dict
        import_source: Optional import source (e.g., "steam")

    Returns:
        Dict with media_type (store/platform) and optionally platform info
    """
    if not igdb_metadata:
        return {}

    result = {
        "media_type": "",
    }

    # For Steam imports, set media_type to indicate Steam store
    if import_source == "steam":
        result["media_type"] = "steam"

    # Extract platforms from IGDB metadata
    details = igdb_metadata.get("details", {})
    platforms = details.get("platforms") or []
    # IGDB returns platform names like ["PC", "PlayStation 5", "Xbox Series X|S"].
    # For now we only note that platforms are available; a future change could
    # let the user pick which one they own. Steam imports are typically PC.
    if platforms and (import_source == "steam" and "PC" in platforms):
        pass  # media_type already set to "steam"

    return result


def known_game_platform_options(user=None):
    """Return every game platform Floppy already knows, alphabetically.

    The union, in priority order for the canonical spelling, of the default
    game platform choices, the platforms stored on locally known game items,
    and the platforms this user has already saved on their own game copies.
    Other users' choices and non-game resolutions are never included.
    Values are trimmed and deduplicated case-insensitively.
    """
    from app.config import COLLECTION_FIELD_CONFIG
    from app.models import CollectionEntry, Item, MediaTypes

    seen = {}

    def add(value):
        text = str(value or "").strip()
        if text:
            seen.setdefault(text.casefold(), text)

    for value in COLLECTION_FIELD_CONFIG["games"]["choices"]["resolution"]:
        add(value)
    game_items = Item.objects.filter(media_type=MediaTypes.GAME.value)
    for platforms in game_items.values_list("platforms", flat=True).iterator():
        if isinstance(platforms, list):
            for platform in platforms:
                add(platform)
        else:
            add(platforms)
    if user is not None and getattr(user, "is_authenticated", False):
        saved = CollectionEntry.objects.filter(
            user=user, item__media_type=MediaTypes.GAME.value
        ).exclude(resolution="")
        for value in saved.values_list("resolution", flat=True).distinct():
            add(value)
    return sorted(seen.values(), key=str.casefold)
