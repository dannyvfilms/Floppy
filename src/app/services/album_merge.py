"""The one album merge service: plan, eligibility, and execution.

Every path that folds a duplicate ``Album`` row into a survivor goes through
here: canonicalisation by MusicBrainz identity (``app.services.music``),
scrobble-time dedupe (``app.services.music_scrobble``), background enrichment
(``app.tasks_music``), artist merges, and the manual admin action on the
artist page. Before this module each path had its own copy of the logic and
they disagreed about trackers, track links and credits; the copies also
matched tracks by bare track number (conflating disc 1 and disc 2) and
treated a missing recording id as a match for any other missing one.

A merge is planned read-only first (``plan_album_merge``): the plan carries
the eligibility verdict, the exact source-to-survivor track mapping, and the
counts a confirmation screen shows. ``merge_albums`` re-plans inside the
transaction on locked rows and refuses to write anything when the plan is
blocked, so a preview that went stale cannot merge the wrong thing and a
failed merge leaves both albums intact.

Eligibility, in one place:

- Automatic merges need a shared MusicBrainz identity (same release group or
  same release), a caller-verified identity match, or a same-artist,
  same-title placeholder beside a known album (or another purely local row)
  whose tracks all match the survivor's - or which carries no tracks and
  no plays at all, so nothing distinguishes it. Distinct release groups
  (and distinct releases outside a shared group) are never merged
  automatically.
- Manual merges (the admin action) allow any same-artist pair except those
  with conflicting known release groups or releases: those stay blocked
  pending an identity correction rather than silently overwriting ids.

Track mapping prefers a validated recording id, then disc+track position
with corroborating title or duration, then an unambiguous normalized
title/duration match. A missing recording id never matches another missing
one. Unmatched tracks move to the survivor when their position is free;
a position held by a different recording blocks the merge instead of
deleting either copy. ``Music`` rows keep their identity and play history:
they are repointed at the survivor and at the mapped track, never merged
together or deduplicated.

The merge writes an ``AlbumMergeAlias`` row with the exact mapping, so old
links resolve after any cache flush and imports cannot immediately recreate
the merged album.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.db import transaction
from django.utils.translation import gettext

from app.models import (
    Album,
    AlbumArtist,
    AlbumMergeAlias,
    AlbumTracker,
    Music,
    MusicReleasePreference,
    Track,
)
from app.models.music import is_manual_music
from app.services.tracker_fold import fold_tracker_into

logger = logging.getLogger(__name__)

# Two durations this close together corroborate "same recording" when the
# titles or positions already agree.
DURATION_TOLERANCE_MS = 3000

MANUAL = "manual"
AUTOMATIC = "automatic"


class AlbumMergeBlockedError(Exception):
    """Signal a merge plan that is not eligible; nothing was written."""

    def __init__(self, reasons):
        """Store the reasons the plan was blocked."""
        self.reasons = list(reasons)
        super().__init__("; ".join(self.reasons) or "Album merge blocked")


def normalize_title(text) -> str:
    """Normalize a title for matching (lowercase, alnum only)."""
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def _release_id(album) -> str:
    return (getattr(album, "musicbrainz_release_id", None) or "").strip()


def _group_id(album) -> str:
    return (getattr(album, "musicbrainz_release_group_id", None) or "").strip()


def _has_identity(album) -> bool:
    return bool(_release_id(album) or _group_id(album))


def _shared_identity(source, survivor) -> bool:
    if _group_id(source) and _group_id(source) == _group_id(survivor):
        return True
    return bool(_release_id(source)) and _release_id(source) == _release_id(survivor)


def _identity_conflict(source, survivor) -> bool:
    """Return True when both rows carry known ids that say they differ."""
    if _group_id(source) and _group_id(survivor) and _group_id(source) != _group_id(survivor):
        return True
    # Different releases are editions only inside a known, shared release group.
    return bool(
        _release_id(source)
        and _release_id(survivor)
        and _release_id(source) != _release_id(survivor)
        and not (_group_id(source) and _group_id(source) == _group_id(survivor)),
    )


def _identity_conflict_values(release_id, group_id, album) -> bool:
    """``_identity_conflict`` between raw incoming ids and a stored album."""
    other_release = _release_id(album)
    other_group = _group_id(album)
    if group_id and other_group and group_id != other_group:
        return True
    return bool(
        release_id
        and other_release
        and release_id != other_release
        and not (group_id and group_id == other_group),
    )


def build_track_mapping(source_tracks, survivor_tracks) -> dict:
    """Map each source track to its survivor counterpart, if provable.

    Returns ``{"matched": [...], "moved": [...], "blocked": [...]}`` where
    matched entries name the survivor track and the evidence used, moved
    entries keep their row and change album, and blocked entries name a
    position held by a different survivor track.
    """
    survivor_tracks = list(survivor_tracks)
    # A manual track is private to its creator: it keeps its row (and holds its
    # position) but is never treated as the same track as another.
    matchable = [t for t in survivor_tracks if not is_manual_music(t)]
    source_matchable = [t for t in source_tracks if not is_manual_music(t)]
    claimed: set[int] = set()
    matched: dict[int, tuple[int, str]] = {}

    def claim(source_track, survivor_track, via):
        claimed.add(survivor_track.id)
        matched[source_track.id] = (survivor_track.id, via)

    # 1. Validated recording identity. A missing id never matches.
    by_recording: dict[str, list] = {}
    for track in matchable:
        recording_id = (track.musicbrainz_recording_id or "").strip()
        if recording_id:
            by_recording.setdefault(recording_id, []).append(track)
    for track in source_matchable:
        recording_id = (track.musicbrainz_recording_id or "").strip()
        if not recording_id:
            continue
        candidates = [t for t in by_recording.get(recording_id, []) if t.id not in claimed]
        if not candidates:
            continue
        candidates.sort(key=lambda t: t.id)
        same_position = [
            t
            for t in candidates
            if t.disc_number == track.disc_number
            and t.track_number == track.track_number
            and track.track_number is not None
        ]
        claim(track, (same_position or candidates)[0], "recording")

    # 2. Disc + track position, corroborated by recording, title or duration.
    by_position = {
        (t.disc_number, t.track_number): t
        for t in matchable
        if t.track_number is not None
    }
    for track in source_matchable:
        if track.id in matched or track.track_number is None:
            continue
        candidate = by_position.get((track.disc_number, track.track_number))
        if candidate is None or candidate.id in claimed:
            continue
        source_recording = (track.musicbrainz_recording_id or "").strip()
        candidate_recording = (candidate.musicbrainz_recording_id or "").strip()
        if source_recording and candidate_recording and source_recording != candidate_recording:
            continue
        title_match = bool(normalize_title(track.title)) and normalize_title(
            track.title,
        ) == normalize_title(candidate.title)
        duration_match = (
            track.duration_ms is not None
            and candidate.duration_ms is not None
            and abs(track.duration_ms - candidate.duration_ms) <= DURATION_TOLERANCE_MS
        )
        if title_match or duration_match:
            claim(track, candidate, "position")

    # 3. Unambiguous normalized title, with compatible duration.
    for track in source_matchable:
        if track.id in matched:
            continue
        norm = normalize_title(track.title)
        if not norm:
            continue
        source_recording = (track.musicbrainz_recording_id or "").strip()
        candidates = [
            t
            for t in matchable
            if t.id not in claimed
            and normalize_title(t.title) == norm
            and not (
                source_recording
                and (t.musicbrainz_recording_id or "").strip()
                and source_recording != (t.musicbrainz_recording_id or "").strip()
            )
        ]
        compatible = [
            t
            for t in candidates
            if track.duration_ms is None
            or t.duration_ms is None
            or abs(track.duration_ms - t.duration_ms) <= DURATION_TOLERANCE_MS
        ]
        if len(compatible) == 1:
            claim(track, compatible[0], "title")

    occupied = {
        (t.disc_number, t.track_number)
        for t in survivor_tracks
        if t.track_number is not None
    }
    matched_list = [
        {"source_track_id": sid, "survivor_track_id": tid, "via": via}
        for sid, (tid, via) in matched.items()
    ]
    moved_list = []
    blocked_list = []
    for track in source_tracks:
        if track.id in matched:
            continue
        if track.track_number is None or (track.disc_number, track.track_number) not in occupied:
            moved_list.append({"source_track_id": track.id})
        else:
            blocked_list.append(
                {
                    "source_track_id": track.id,
                    "reason": gettext(
                        "disc %(disc)s track %(track)s ('%(title)s') is held by "
                        "a different track on the survivor album"
                    ) % {
                        "disc": track.disc_number,
                        "track": track.track_number,
                        "title": track.title,
                    },
                },
            )
    return {"matched": matched_list, "moved": moved_list, "blocked": blocked_list}


def match_track_in_album(album, source_track, *, strict=False):
    """Find source_track's counterpart on album, or None.

    The recording/position/title rules of ``build_track_mapping`` for one
    track. ``strict`` drops title-only matches. A missing source track or a
    missing recording id never matches.
    """
    if source_track is None:
        return None
    tracks = list(album.tracklist.all())
    mapping = build_track_mapping([source_track], tracks)
    for entry in mapping["matched"]:
        if strict and entry["via"] == "title":
            return None
        return next((t for t in tracks if t.id == entry["survivor_track_id"]), None)
    return None


def _placeholder_track_evidence(placeholder, known, known_tracks) -> bool:
    """Whether a placeholder's tracks provably belong to the known album."""
    placeholder_tracks = list(placeholder.tracklist.all())
    if not placeholder_tracks and not Music.objects.filter(album=placeholder).exists():
        # Nothing recorded distinguishes this row from the known album: no
        # tracks and no plays. Its trackers fold losslessly, and there is
        # no identity for a later import to resurrect.
        return True
    if placeholder_tracks:
        if not known_tracks:
            return False
        mapping = build_track_mapping(placeholder_tracks, known_tracks)
        return bool(mapping["matched"]) and not mapping["moved"] and not mapping["blocked"]
    # No catalogued tracks: the placeholder's recorded listens must point at
    # recordings on the known album.
    known_recordings = {
        (t.musicbrainz_recording_id or "").strip()
        for t in known_tracks
        if (t.musicbrainz_recording_id or "").strip()
    }
    if not known_recordings:
        return False
    listened = (
        Music.objects.filter(album=placeholder, track__isnull=False)
        .values_list("track__musicbrainz_recording_id", flat=True)
        .distinct()
    )
    recording_ids = [(value or "").strip() for value in listened]
    return bool(recording_ids) and all(
        recording_id and recording_id in known_recordings for recording_id in recording_ids
    )


def eligibility_reasons(
    source,
    survivor,
    *,
    automatic,
    verified_identity=False,
    allow_artist_mismatch=False,
    source_tracks=None,
    survivor_tracks=None,
) -> tuple[list[str], list[str]]:
    """Return (blocked reasons, warnings) for merging source into survivor."""
    blocked: list[str] = []
    warnings: list[str] = []

    if source.id is not None and source.id == survivor.id:
        return [gettext("Source and survivor are the same album row.")], warnings

    if is_manual_music(source) or is_manual_music(survivor):
        # A manual album is private to its creator; folding it either way
        # would hand one person's rows to everyone, or delete them.
        return [gettext("Manually created albums cannot be merged.")], warnings

    shared = _shared_identity(source, survivor)
    if (
        not allow_artist_mismatch
        and source.artist_id
        and survivor.artist_id
        and source.artist_id != survivor.artist_id
        and not (automatic and (verified_identity or shared))
    ):
        blocked.append(gettext("The two albums belong to different artists."))

    if _identity_conflict(source, survivor):
        if _group_id(source) and _group_id(survivor) and _group_id(source) != _group_id(survivor):
            blocked.append(
                gettext("The albums have different MusicBrainz release groups; correct "
                "the identity of one of them before merging."),
            )
        else:
            blocked.append(
                gettext("The albums have different MusicBrainz releases outside a "
                "shared release group; correct the identity of one of them "
                "before merging."),
            )

    # Filling the survivor's empty release group from the source must not
    # collide with a third row already holding that group for this artist.
    if not _group_id(survivor) and _group_id(source) and survivor.artist_id:
        conflict = (
            Album.objects.filter(
                artist_id=survivor.artist_id,
                musicbrainz_release_group_id=_group_id(source),
            )
            .exclude(pk__in=[source.id, survivor.id])
            .exists()
        )
        if conflict:
            blocked.append(
                gettext("Another album for this artist already holds the source "
                "album's release group."),
            )

    if normalize_title(source.title) != normalize_title(survivor.title):
        warnings.append(gettext("The album titles differ."))

    if blocked:
        return blocked, warnings

    if not automatic:
        if (
            _release_id(source)
            and _release_id(survivor)
            and _release_id(source) != _release_id(survivor)
            and _group_id(source)
            and _group_id(source) == _group_id(survivor)
        ):
            warnings.append(
                gettext("The albums are different releases in one release group "
                "(editions); the survivor keeps its own release."),
            )
        return blocked, warnings

    if verified_identity or shared:
        return blocked, warnings

    source_known = _has_identity(source)
    survivor_known = _has_identity(survivor)
    if source_known and survivor_known:
        # Both known but not shared (a pure conflict was blocked above;
        # here one identity dimension is simply missing on a side).
        blocked.append(
            gettext("Automatic merge needs a shared MusicBrainz release group or "
            "release; these albums share neither."),
        )
        return blocked, warnings

    # A placeholder (no MusicBrainz identity) beside a known album, or two
    # purely local rows neither of which has an identity. The placeholder
    # is the row being folded away; in the both-unknown case that is the
    # source, and the survivor is its counterpart.
    if source_known:
        placeholder, known = survivor, source
    else:
        placeholder, known = source, survivor
    if not (
        placeholder.artist_id
        and known.artist_id
        and placeholder.artist_id == known.artist_id
    ):
        blocked.append(
            gettext("Automatic placeholder merge needs both albums on the same artist."),
        )
        return blocked, warnings
    if normalize_title(placeholder.title) != normalize_title(known.title):
        blocked.append(
            gettext("Automatic placeholder merge needs the same album title."),
        )
        return blocked, warnings
    if survivor_tracks is None:
        survivor_tracks = list(survivor.tracklist.all())
    known_tracks = survivor_tracks if known is survivor else list(known.tracklist.all())
    if not _placeholder_track_evidence(placeholder, known, known_tracks):
        blocked.append(
            gettext("The placeholder album's tracks do not all match the known "
            "album, so they are not provably the same release."),
        )
    return blocked, warnings


def automatic_blocked_reasons(source, survivor, **kwargs) -> list[str]:
    """Blocked reasons for an automatic merge of the pair (empty = allowed)."""
    blocked, _warnings = eligibility_reasons(
        source,
        survivor,
        automatic=True,
        **kwargs,
    )
    return blocked


def _album_summary(album, track_count) -> dict:
    artist_name = album.artist.name if album.artist_id else None
    return {
        "id": album.id,
        "title": album.title,
        "artist_id": album.artist_id,
        "artist_name": artist_name,
        "release_type": album.release_type or "",
        "release_date": album.release_date.isoformat() if album.release_date else None,
        "year": album.release_date.year if album.release_date else None,
        "image": album.image or "",
        "musicbrainz_release_id": album.musicbrainz_release_id or "",
        "musicbrainz_release_group_id": album.musicbrainz_release_group_id or "",
        "tracks_populated": bool(album.tracks_populated),
        "track_count": track_count,
    }


def _suggest_survivor(source, survivor, source_tracks, survivor_tracks) -> int:
    def score(album, tracks) -> tuple:
        return (
            int(bool(_group_id(album))),
            int(bool(_release_id(album))),
            int(bool(album.tracks_populated)),
            len(tracks),
            int(Music.objects.filter(album=album).exists()),
            int(
                (album.release_type or "").strip().lower() not in ("", "unknown"),
            ),
            int(bool(album.release_date)),
            -album.id,
        )

    if score(survivor, survivor_tracks) >= score(source, source_tracks):
        return survivor.id
    return source.id


def plan_album_merge(
    source,
    survivor,
    user=None,
    *,
    automatic=False,
    verified_identity=False,
    allow_artist_mismatch=False,
) -> dict:
    """Read-only merge plan: eligibility, track mapping and affected counts."""
    source_tracks = list(source.tracklist.all())
    survivor_tracks = list(survivor.tracklist.all())
    blocked, warnings = eligibility_reasons(
        source,
        survivor,
        automatic=automatic,
        verified_identity=verified_identity,
        allow_artist_mismatch=allow_artist_mismatch,
        source_tracks=source_tracks,
        survivor_tracks=survivor_tracks,
    )
    mapping = build_track_mapping(source_tracks, survivor_tracks)
    for entry in mapping["blocked"]:
        blocked.append(entry["reason"])

    source_trackers = AlbumTracker.objects.filter(album=source)
    survivor_trackers = AlbumTracker.objects.filter(album=survivor)
    source_users = set(source_trackers.values_list("user_id", flat=True))
    survivor_users = set(survivor_trackers.values_list("user_id", flat=True))
    source_prefs = MusicReleasePreference.objects.filter(album=source)
    survivor_pref_users = set(
        MusicReleasePreference.objects.filter(album=survivor).values_list(
            "user_id", flat=True,
        ),
    )
    source_pref_users = set(source_prefs.values_list("user_id", flat=True))

    viewer = {
        "source_trackers": 0,
        "survivor_trackers": 0,
        "source_music_entries": 0,
        "source_listens": 0,
    }
    if user is not None and getattr(user, "is_authenticated", False):
        from django.db.models import Sum

        viewer["source_trackers"] = int(source_trackers.filter(user=user).exists())
        viewer["survivor_trackers"] = int(survivor_trackers.filter(user=user).exists())
        viewer_music = Music.objects.filter(album=source, user=user)
        viewer["source_music_entries"] = viewer_music.count()
        viewer["source_listens"] = int(
            viewer_music.aggregate(total=Sum("progress"))["total"] or 0,
        )

    return {
        "eligible": not blocked,
        "automatic": automatic,
        "blocked_reasons": blocked,
        "warnings": warnings,
        "source": _album_summary(source, len(source_tracks)),
        "survivor": _album_summary(survivor, len(survivor_tracks)),
        "suggested_survivor_id": _suggest_survivor(
            source, survivor, source_tracks, survivor_tracks,
        ),
        "track_mapping": mapping,
        "counts": {
            "source_music_entries": Music.objects.filter(album=source).count(),
            "survivor_music_entries": Music.objects.filter(album=survivor).count(),
            "source_trackers": len(source_users),
            "survivor_trackers": len(survivor_users),
            "tracker_conflicts": len(source_users & survivor_users),
            "source_release_preferences": len(source_pref_users),
            "release_preference_conflicts": len(source_pref_users & survivor_pref_users),
            "matched_tracks": len(mapping["matched"]),
            "moved_tracks": len(mapping["moved"]),
        },
        "viewer": viewer,
    }


def artist_has_automatic_duplicates(artist) -> bool:
    """Report whether an automatic merge exists for this artist.

    Replaces the old any-repeated-title detector, which queued repairs
    forever for deliberately separate same-title releases.
    """
    if artist is None:
        return False
    albums = list(Album.objects.filter(artist=artist, source="musicbrainz"))
    groups: dict[str, list] = {}
    for album in albums:
        groups.setdefault(normalize_title(album.title), []).append(album)
    for group in groups.values():
        if len(group) <= 1:
            continue
        tracks_by_album = {
            album.id: list(album.tracklist.all()) for album in group
        }
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                for source, survivor in ((first, second), (second, first)):
                    blocked = automatic_blocked_reasons(
                        source,
                        survivor,
                        source_tracks=tracks_by_album[source.id],
                        survivor_tracks=tracks_by_album[survivor.id],
                    )
                    if not blocked:
                        # A blocked track mapping also stops the merge.
                        mapping = build_track_mapping(
                            tracks_by_album[source.id],
                            tracks_by_album[survivor.id],
                        )
                        if not mapping["blocked"]:
                            return True
    return False


def duplicate_album_groups(artist) -> list[tuple[str, list]]:
    """Raw same-title album groups for one artist, for the manual picker.

    Rendered discographies hide same-identity duplicates, so the picker
    reads stored rows directly: every group of two or more albums by this
    artist sharing a normalized title, as (title, albums) in title order.
    """
    groups: dict[str, list] = {}
    for album in Album.objects.filter(
        artist=artist, source="musicbrainz",
    ).order_by("title", "id"):
        groups.setdefault(normalize_title(album.title), []).append(album)
    return [
        (group[0].title, group) for group in groups.values() if len(group) > 1
    ]


def resolve_survivor_pk(album_pk, *, max_steps=10) -> int | None:
    """Follow the durable alias chain for a merged album pk, or None."""
    current = album_pk
    seen = set()
    for _ in range(max_steps):
        if current in seen:
            return current
        seen.add(current)
        alias = (
            AlbumMergeAlias.objects.filter(source_album_pk=current)
            .values_list("survivor_album_pk", flat=True)
            .first()
        )
        if alias is None:
            return current if current != album_pk else None
        current = alias
    return current


def merged_album_survivor(album_pk):
    """Return the existing Album a merged album pk resolves to, or None."""
    survivor_pk = resolve_survivor_pk(album_pk)
    if survivor_pk is None:
        return None
    return Album.objects.filter(pk=survivor_pk).first()


def survivor_for_identity(artist_id, title, release_id="", group_id=""):
    """Survivor album for an identity a confirmed merge already folded away.

    Used so a later import or scrobble cannot recreate a merged album: an
    exact release/group match against a recorded source, or a same-artist
    same-title match whose incoming ids do not conflict with the survivor.
    """
    release_id = (release_id or "").strip()
    group_id = (group_id or "").strip()
    candidates = []
    if release_id or group_id:
        from django.db.models import Q

        query = Q()
        if release_id:
            query |= Q(source_release_id=release_id)
        if group_id:
            query |= Q(source_release_group_id=group_id)
        candidates = list(
            AlbumMergeAlias.objects.filter(query).order_by("-created_at"),
        )
    if not candidates and title and artist_id:
        norm = normalize_title(title)
        candidates = [
            alias
            for alias in AlbumMergeAlias.objects.filter(artist_pk=artist_id).order_by(
                "-created_at",
            )
            if normalize_title(alias.source_title) == norm and norm
        ]
    for alias in candidates:
        survivor = merged_album_survivor(alias.source_album_pk)
        if survivor is None:
            continue
        if _identity_conflict_values(release_id, group_id, survivor):
            continue
        return survivor
    return None


def _after_merge_commit(source_pk, survivor_pk, affected_user_ids):
    """Cache work that must only run once the merge has committed."""
    try:
        from app.music_page_repair import remember_merge

        remember_merge("album", source_pk, survivor_pk)
    except Exception:  # pragma: no cover - a cache outage must not fail a merge
        logger.debug("Could not remember album merge %s -> %s", source_pk, survivor_pk)
    try:
        from app.cache_utils import LIBRARY_EDIT, clear_library_view_caches

        for user_id in affected_user_ids:
            clear_library_view_caches(
                user_id,
                LIBRARY_EDIT,
                media_types=("music",),
            )
    except Exception:  # pragma: no cover - caches expire on their own
        logger.debug("Could not clear library caches after album merge")


def merge_albums(
    source,
    survivor,
    *,
    actor=None,
    automatic=False,
    verified_identity=False,
    allow_artist_mismatch=False,
    origin="",
):
    """Merge ``source`` into ``survivor`` transactionally; return the survivor.

    Raises ``AlbumMergeBlockedError`` without writing anything when the freshly
    re-planned merge is blocked. Metadata the survivor lacks is filled from
    the source; everything else about the survivor stands. Per-user
    trackers fold losslessly, release preferences move (the survivor's wins
    a conflict), credits carry over, every ``Music`` row is repointed, and
    the source row is deleted last.
    """
    if source.id == survivor.id:
        return survivor

    affected_user_ids: set[int] = set()
    with transaction.atomic():
        # Lock both rows so a concurrent import cannot change identities
        # between the plan and the writes. SQLite serialises writers and
        # treats select_for_update as a no-op; the re-plan below is what
        # protects the merge there.
        locked = {
            album.pk: album
            for album in Album.objects.select_for_update().filter(
                pk__in=[source.id, survivor.id],
            )
        }
        if source.id not in locked or survivor.id not in locked:
            raise AlbumMergeBlockedError([gettext("One of the albums no longer exists.")])
        src = locked[source.id]
        tgt = locked[survivor.id]

        plan = plan_album_merge(
            src,
            tgt,
            automatic=automatic,
            verified_identity=verified_identity,
            allow_artist_mismatch=allow_artist_mismatch,
        )
        if not plan["eligible"]:
            raise AlbumMergeBlockedError(plan["blocked_reasons"])

        mapping = plan["track_mapping"]
        matched_map = {
            entry["source_track_id"]: entry["survivor_track_id"]
            for entry in mapping["matched"]
        }
        moved_ids = {entry["source_track_id"] for entry in mapping["moved"]}

        # Metadata: fill only what the survivor is missing.
        updates = set()
        if (
            (not tgt.image or tgt.image == settings.IMG_NONE)
            and src.image
            and src.image != settings.IMG_NONE
        ):
            tgt.image = src.image
            updates.add("image")
        if not _release_id(tgt) and _release_id(src):
            tgt.musicbrainz_release_id = src.musicbrainz_release_id
            updates.add("musicbrainz_release_id")
        if not _group_id(tgt) and _group_id(src):
            # The (artist, release group) pair is unique, and the source row owns it until it is deleted
            # below: release it first so the survivor can take it within this transaction.
            Album.objects.filter(pk=src.pk).update(musicbrainz_release_group_id=None)
            tgt.musicbrainz_release_group_id = src.musicbrainz_release_group_id
            updates.add("musicbrainz_release_group_id")
        if not tgt.release_date and src.release_date:
            tgt.release_date = src.release_date
            updates.add("release_date")
        if not tgt.release_type and src.release_type:
            tgt.release_type = src.release_type
            updates.add("release_type")
        if not tgt.genres and src.genres:
            tgt.genres = src.genres
            updates.add("genres")
        if not tgt.implied_genres and src.implied_genres:
            tgt.implied_genres = src.implied_genres
            updates.add("implied_genres")
        if updates:
            tgt.save(update_fields=list(updates))

        # Artist credits carry over.
        for credit in src.artist_credits.select_related("artist"):
            obj, created = AlbumArtist.objects.get_or_create(
                album=tgt,
                artist=credit.artist,
                defaults={
                    "position": credit.position,
                    "join_phrase": credit.join_phrase,
                },
            )
            if not created and credit.join_phrase and not obj.join_phrase:
                obj.join_phrase = credit.join_phrase
                obj.save(update_fields=["join_phrase"])

        # Per-user release preferences: move what the survivor has not got.
        for preference in list(src.music_release_preferences.all()):
            affected_user_ids.add(preference.user_id)
            if MusicReleasePreference.objects.filter(
                user_id=preference.user_id, album=tgt,
            ).exists():
                preference.delete()
            else:
                preference.album = tgt
                preference.save(update_fields=["album"])

        # Per-user trackers: fold on conflict, move otherwise.
        for tracker in AlbumTracker.objects.filter(album=src):
            affected_user_ids.add(tracker.user_id)
            existing = AlbumTracker.objects.filter(
                user=tracker.user, album=tgt,
            ).first()
            if existing:
                fold_tracker_into(tracker, existing)
                tracker.delete()
            else:
                tracker.album = tgt
                tracker.save(update_fields=["album"])

        # Plays keep their row and history; only the pointers move. A music
        # row follows its source track to the matched survivor track, or
        # stays on the track itself when that track moves across.
        for music in Music.objects.filter(album=src).select_related("track"):
            affected_user_ids.add(music.user_id)
            new_track_id = None
            if music.track_id:
                if music.track_id in matched_map:
                    new_track_id = matched_map[music.track_id]
                elif music.track_id in moved_ids or (music.track_id and music.track and music.track.album_id == tgt.id):
                    new_track_id = music.track_id
            Music.objects.filter(pk=music.pk).update(album=tgt, track_id=new_track_id)

        # Matched source tracks have been repointed away from; drop them.
        # Moved tracks change album (their positions are free by the plan).
        if matched_map:
            Track.objects.filter(pk__in=list(matched_map)).delete()
        for track in Track.objects.filter(pk__in=list(moved_ids)):
            track.album = tgt
            track.save(update_fields=["album"])

        if updates:
            try:
                from app.services.music import _sync_album_music_item_genres

                _sync_album_music_item_genres(tgt)
            except Exception:  # pragma: no cover - genre sync must not fail a merge
                logger.debug(
                    "Genre sync after album merge %s -> %s failed",
                    src.id,
                    tgt.id,
                    exc_info=True,
                )

        track_map = {str(sid): tid for sid, tid in matched_map.items()}
        track_map.update({str(tid): tid for tid in moved_ids})
        AlbumMergeAlias.objects.update_or_create(
            source_album_pk=src.id,
            defaults={
                "survivor_album_pk": tgt.id,
                "source_title": src.title,
                "source_release_id": _release_id(src),
                "source_release_group_id": _group_id(src),
                "artist_pk": tgt.artist_id,
                "track_map": track_map,
                "origin": origin or (AUTOMATIC if automatic else MANUAL),
                "created_by_id": getattr(actor, "pk", None) or None,
            },
        )

        source_pk, survivor_pk = src.id, tgt.id
        src.delete()

        def _commit(source_pk=source_pk, survivor_pk=survivor_pk):
            _after_merge_commit(
                source_pk,
                survivor_pk,
                set(affected_user_ids),
            )

        transaction.on_commit(_commit)

    logger.info(
        "Merged album %s into %s (%s matched, %s moved tracks)",
        source_pk,
        survivor_pk,
        len(matched_map),
        len(moved_ids),
    )
    return tgt
