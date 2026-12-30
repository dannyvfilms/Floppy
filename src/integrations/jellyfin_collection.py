"""Store each version of a Jellyfin item as a collection copy with media info.

A Jellyfin version (one of an item's ``MediaSources``) is one copy, linked
through a ``CollectionEntrySource`` keyed by the connection and the version
id. Jellyfin gives a file the same id in every library of its type, so a
file in two libraries is one version and one copy. Which copy a version
gets, in order:

1. the copy already linked to that version;
2. an existing copy with no Jellyfin link whose format is blank or Digital
   and whose filled values agree with the file;
3. a new Digital copy.

A copy Jellyfin owns follows the file while Jellyfin links it. It owns the
copies it created and the placeholder its own ``ItemAdded`` just made, and
deletes them with the file unless someone else has a stake in them. It also
fills a blank copy beside a Radarr or Sonarr record, which can be a sync's
placeholder or a copy a person or the Trakt import made, and gives it back
blank when the file goes. Any other reused copy only gets its blank values
filled and only loses its link. No copy ever has its price, store or custom
values written, and no existing copy its date. While Radarr or Sonarr owns the
title, the title's last copy is given back rather than deleted, so its date
outlives an upgrade.

When the library import finds a file under another title than before, its
former title is released the same way (``leave_former_titles``). Only that
import dates the copies it makes: by when Jellyfin added the movie, or the first
one for a new title by the former title's copy.
"""

import logging
from datetime import UTC

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Value
from django.db.models.functions import Replace
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from app.collection_helpers import (
    av_value_key,
    av_values_agree,
    extract_collection_metadata_from_jellyfin,
)
from app.models import CollectionEntry, CollectionEntrySource, Item, MediaTypes
from integrations.imports.helpers import retry_on_lock
from integrations.models import CollectionSourceState, SourcePage
from integrations.source_sync import (
    JELLYFIN_COPY_SOURCES,
    JELLYFIN_CREATED_COPY,
    JELLYFIN_FILLED_COPY,
    JELLYFIN_MATCHED_COPY,
    JELLYFIN_OWNED_COPIES,
    remove_collection_source_state,
)

logger = logging.getLogger(__name__)

DIGITAL = "Digital"
_AV_FIELDS = ("resolution", "hdr", "audio_codec", "audio_channels")
# Jellyfin's empty date is in year 1; a file without a time gives 1601 or 1970.
_LAST_YEAR_WITHOUT_DATE = 1970
# What Jellyfin writes, as a blank copy has it.
_BLANK_VALUES = {
    "media_type": "",
    "resolution": "",
    "hdr": "",
    "audio_codec": "",
    "audio_channels": "",
    "bitrate": None,
    "is_3d": False,
}


def normalize_jellyfin_id(value):
    """Return a Jellyfin id in one spelling: lowercase hex without dashes."""
    return str(value or "").strip().strip("{}").replace("-", "").lower()


def added_to_jellyfin(jellyfin_item):
    """Return when Jellyfin added a listed item, or None without a usable date.

    By default Jellyfin takes it from the file: its creation time on Windows,
    usually its modification time on Linux. A date in the future is not used.
    """
    try:
        added = parse_datetime(jellyfin_item.get("DateCreated") or "")
    except (TypeError, ValueError):
        return None
    if added is None:
        return None
    if timezone.is_naive(added):
        added = added.replace(tzinfo=UTC)
    if added.year <= _LAST_YEAR_WITHOUT_DATE or added > timezone.now():
        return None
    return added


def connection_key(collection_instance_id):
    """Return a connection's link prefix: its collection instance id, else 0.

    The oldest connection has no instance id (see ``source_instance_ids``),
    so its links survive reconnecting the same server.
    """
    return str(collection_instance_id or 0)


def title_lock_key(user_id, item_id):
    """Return the cache key that serialises Jellyfin copy writes for a title."""
    return f"jellyfin_collection_title:{user_id}:{item_id}"


def title_is_locked(user_id, item_id):
    """Whether a Jellyfin copy task is writing this title right now."""
    return cache.get(title_lock_key(user_id, item_id)) is not None


def link_record_id(key, version_id):
    """Return the link id of one version on one connection."""
    return f"{key}:{normalize_jellyfin_id(version_id)}"


def sibling_keys(user, account):
    """Return the link prefixes of the user's other connections to this server.

    Two Jellyfin users on one server see the same files.
    """
    from integrations.webhooks.jellyfin import source_instance_ids

    if not account.server_id:
        return []
    return [
        connection_key(source_instance_ids(user, sibling)[0])
        for sibling in user.jellyfin_accounts.filter(
            server_id=account.server_id,
        ).exclude(pk=account.pk)
    ]


def apply_jellyfin_item(
    *,
    user,
    item,
    key,
    jellyfin_item,
    placeholder_id=None,
    siblings=(),
    collected_at=None,
):
    """Write every version of ``jellyfin_item`` to its copy of ``item``.

    ``placeholder_id`` is the blank copy the ``ItemAdded`` webhook created,
    which Jellyfin owns. ``siblings`` are the other connections to the same
    server (``sibling_keys``): a version one of them already copied updates that
    copy, so each file keeps one. ``collected_at`` dates the copies created here;
    without it they are dated now. Returns how many copies were created or
    changed.
    """
    item_id = normalize_jellyfin_id(jellyfin_item.get("Id"))
    sources = [s for s in jellyfin_item.get("MediaSources") or [] if s.get("Id")]
    # The item's own version first, so it is the one that takes over an
    # existing copy.
    sources.sort(key=lambda source: normalize_jellyfin_id(source["Id"]) != item_id)
    infos = [
        extract_collection_metadata_from_jellyfin(source, jellyfin_item)
        for source in sources
    ]
    changed = 0
    taken = set()
    for index, (source, info) in enumerate(zip(sources, infos, strict=True)):
        entry, owned, created = _copy_for_version(
            user=user,
            item=item,
            key=key,
            source=source,
            info=info,
            others=infos[:index] + infos[index + 1 :],
            taken=taken,
            placeholder_id=placeholder_id,
            siblings=siblings,
            collected_at=collected_at,
        )
        taken.add(entry.pk)
        changed += int(_write(entry, info, owned=owned) or created)
    return changed


def release_jellyfin_version(*, user, key, version_id):
    """Unlink the copies of a removed Jellyfin version; return their item ids.

    A copy Jellyfin created is deleted once nothing else links it and
    nobody gave it a price, a store, a custom value, a Plex key or another
    format. When it is the title's only copy and Radarr or Sonarr
    owns the title, it is given back blank instead, as a copy Jellyfin
    filled is. Any other copy only loses its link.
    """
    if not normalize_jellyfin_id(version_id):
        return set()
    record_id = link_record_id(key, version_id)

    def _release():
        item_ids = set()
        with transaction.atomic():
            links = CollectionEntrySource.objects.select_related("entry").filter(
                user=user,
                source__in=JELLYFIN_COPY_SOURCES,
                source_record_id=record_id,
            )
            for link in links:
                entry = link.entry
                item_ids.add(entry.item_id)
                link.delete()
                if link.source == JELLYFIN_FILLED_COPY:
                    _give_back(entry)
                elif (
                    link.source != JELLYFIN_CREATED_COPY
                    or entry.source_records.exists()
                ):
                    continue
                elif _sync_quality_labels(
                    entry.user_id, entry.item_id
                ) and _is_only_copy(entry):
                    # Reconcile would only make a new copy, dated now. Given
                    # back, it keeps its date and anything a person set.
                    _give_back(entry)
                elif not _holds_user_data(entry):
                    entry.delete()
        return item_ids

    return retry_on_lock(_release)


def leave_former_titles(*, user, item, keys, jellyfin_item):
    """Release a listed movie from the titles Jellyfin matched it to before.

    Fixing a wrong match in Jellyfin keeps the file's id, so its copy, claim
    and page would stay on the former title. The saved pages tell what Jellyfin
    matched last time. While ``item``'s page names the file, nothing moves: a
    copy a person moved with a match correction in Floppy stays there.

    Otherwise a former title is one whose page names the file, or one with
    another file's page that holds the copy (two files, one page). ``keys`` are
    the connections to the server. Call it before saving the new page. Returns
    when the copy Jellyfin had made there was collected, else None.
    """
    from integrations.webhooks.jellyfin import JELLYFIN_COLLECTION_SOURCE

    pages = SourcePage.objects.filter(
        user=user,
        source=JELLYFIN_COLLECTION_SOURCE,
        source_instance_id__in=[int(key) for key in keys],
        media_type=MediaTypes.MOVIE.value,
    )

    def pages_of(title):
        return pages.filter(provider=title.source, media_id=title.media_id)

    def naming_the_file(found):
        # The webhook sends the id with dashes, the listing without.
        file_id = normalize_jellyfin_id(jellyfin_item["Id"])
        return found.annotate(
            plain_path=Replace("path", Value("-"), Value("")),
        ).filter(plain_path__iendswith=f"id={file_id}")

    if naming_the_file(pages_of(item)).exists():
        return None

    links = list(
        CollectionEntrySource.objects.filter(
            user=user,
            source__in=JELLYFIN_COPY_SOURCES,
            source_record_id__in=[
                link_record_id(key, source["Id"])
                for key in keys
                for source in jellyfin_item.get("MediaSources") or []
                if source.get("Id")
            ],
        )
        .exclude(entry__item=item)
        .select_related("entry__item"),
    )
    former = {link.entry.item for link in links if pages_of(link.entry.item).exists()}
    for page in naming_the_file(pages):
        former.update(
            Item.objects.filter(
                source=page.provider,
                media_type=page.media_type,
                media_id=page.media_id,
            ),
        )

    dates = []
    for link in links:
        if link.entry.item in former:
            if link.source == JELLYFIN_CREATED_COPY:
                dates.append(link.entry.collected_at)
            key, _, version_id = link.source_record_id.partition(":")
            release_jellyfin_version(user=user, key=key, version_id=version_id)
    for title in former:
        if any(jellyfin_links_remain(user=user, item=title, key=key) for key in keys):
            continue
        pages_of(title).delete()
        for key in keys:
            remove_collection_source_state(
                user=user,
                item=title,
                source=JELLYFIN_COLLECTION_SOURCE,
                source_instance_id=int(key) or None,
            )
        logger.info("Jellyfin now matches the file of %s to %s", title, item)
    return min(dates, default=None)


def jellyfin_links_remain(*, user, item, key):
    """Return whether another version on this connection still links ``item``."""
    return _title_links(user, item, key).exists()


def release_missing_versions(*, user, item, key, client):
    """Release the linked versions of ``item`` that the server no longer has.

    Jellyfin may not announce every version of a deleted movie, so a removal
    that leaves links behind is followed by asking for each one. Returns
    how many versions were released.
    """
    prefix = f"{key}:"
    released = 0
    for record_id in list(
        _title_links(user, item, key).values_list("source_record_id", flat=True)
    ):
        version_id = record_id.removeprefix(prefix)
        if client.get_item(version_id) is None:
            release_jellyfin_version(user=user, key=key, version_id=version_id)
            released += 1
    return released


def _title_links(user, item, key):
    return CollectionEntrySource.objects.filter(
        user=user,
        source__in=JELLYFIN_COPY_SOURCES,
        source_record_id__startswith=f"{key}:",
        entry__item=item,
    )


def _copy_for_version(
    *,
    user,
    item,
    key,
    source,
    info,
    others,
    taken,
    placeholder_id,
    siblings,
    collected_at,
):
    """Return ``(entry, owned, created)`` for one version, linking a copy.

    ``others`` is what the item's other versions measured.
    """
    record_id = link_record_id(key, source["Id"])
    link = _link(user, record_id)
    for sibling in siblings:
        link = link or _link(user, link_record_id(sibling, source["Id"]))
    if link is not None:
        return link.entry, link.source in JELLYFIN_OWNED_COPIES, False
    entry = _reusable_copy(user, item, info, taken, others)
    if entry is not None:
        link_source = _reused_link_source(entry, placeholder_id)
        return (*_linked(user, record_id, entry, link_source), False)
    return _created(user, item, record_id, collected_at)


def _link(user, record_id):
    return (
        CollectionEntrySource.objects.select_related("entry")
        .filter(
            user=user,
            source__in=JELLYFIN_COPY_SOURCES,
            source_record_id=record_id,
        )
        .first()
    )


def _reused_link_source(entry, placeholder_id):
    """Return how a reused copy is linked: created, filled or matched.

    The blank copy its own ``ItemAdded`` made is Jellyfin's. A blank copy
    beside another source's record (Radarr, Sonarr) is filled: it can be
    that sync's placeholder or a copy a person or the Trakt import made, so
    Jellyfin gives it back blank instead of deleting it. Only when its
    resolution is empty or that sync's quality name, so nothing is lost.
    Any other copy is matched.
    """
    if _holds_media_info(entry):
        return JELLYFIN_MATCHED_COPY
    if entry.pk == placeholder_id:
        return JELLYFIN_CREATED_COPY
    quality_labels = _sync_quality_labels(entry.user_id, entry.item_id)
    if quality_labels and entry.resolution in {"", *quality_labels}:
        return JELLYFIN_FILLED_COPY
    return JELLYFIN_MATCHED_COPY


def _holds_media_info(entry):
    """Whether a copy has a format, A/V values or a Plex link besides its resolution.

    A sync (Radarr, Sonarr) writes only the resolution, as its quality name.
    A price, store or custom value doesn't count: a person can price a
    sync's copy that Jellyfin still fills and gives back blank.
    """
    return any(
        [
            entry.media_type,
            entry.hdr,
            entry.audio_codec,
            entry.audio_channels,
            entry.bitrate is not None,
            entry.is_3d,
            entry.plex_rating_key,
            entry.plex_uri,
            entry.plex_rating_key_updated_at,
        ],
    )


def _sync_quality_labels(user_id, item_id):
    """Return the quality labels of the other syncs (Radarr, Sonarr) owning a title."""
    from integrations.webhooks.jellyfin import JELLYFIN_COLLECTION_SOURCE

    return list(
        CollectionSourceState.objects.filter(user_id=user_id, item_id=item_id)
        .exclude(source=JELLYFIN_COLLECTION_SOURCE)
        .values_list("quality_label", flat=True),
    )


def _reusable_copy(user, item, info, taken, others=()):
    """Return an existing copy this version may be matched to, or None.

    A blank copy's resolution that is only a sync's quality name (Radarr's
    ``Bluray-1080p`` before an upgrade to 4K) is not a value to keep: the
    copy is filled and takes the file's. Unless another version of the item
    is the file that name describes, which then takes the copy.
    """
    copies = (
        CollectionEntry.objects.filter(user=user, item=item)
        .exclude(pk__in=taken)
        .exclude(source_records__source__in=JELLYFIN_COPY_SOURCES)
        .order_by("-updated_at", "-collected_at", "-id")
    )
    quality_labels = None
    for copy in copies:
        if not _is_digital(copy):
            continue
        synced = False
        if copy.resolution and not _holds_media_info(copy):
            if quality_labels is None:
                quality_labels = _sync_quality_labels(user.pk, item.pk)
            synced = copy.resolution in quality_labels and not any(
                av_values_agree("resolution", copy.resolution, other["resolution"])
                for other in others
                if other["resolution"]
            )
        if not _disagrees(copy, info, ignore_resolution=synced):
            return copy
    return None


def _linked(user, record_id, entry, link_source):
    """Link ``entry`` to a version; return ``(entry, owned)`` of the winner."""

    def _create():
        with transaction.atomic():
            CollectionEntrySource.objects.create(
                user=user,
                source=link_source,
                source_record_id=record_id,
                entry=entry,
            )

    try:
        retry_on_lock(_create)
    except IntegrityError:
        # A simultaneous run linked this version first; use its copy.
        link = _link(user, record_id)
        if link is None:
            raise
        return link.entry, link.source in JELLYFIN_OWNED_COPIES
    return entry, link_source in JELLYFIN_OWNED_COPIES


def _created(user, item, record_id, collected_at):
    """Create a Digital copy linked to a version; return ``(entry, True, True)``."""

    def _create():
        with transaction.atomic():
            entry = CollectionEntry.objects.create(
                user=user,
                item=item,
                media_type=DIGITAL,
            )
            if collected_at:
                # collected_at is auto_now_add, so it must be set post-create.
                CollectionEntry.objects.filter(pk=entry.pk).update(
                    collected_at=collected_at,
                )
            CollectionEntrySource.objects.create(
                user=user,
                source=JELLYFIN_CREATED_COPY,
                source_record_id=record_id,
                entry=entry,
            )
        return entry

    try:
        return retry_on_lock(_create), True, True
    except IntegrityError:
        link = _link(user, record_id)
        if link is None:
            raise
        return link.entry, link.source in JELLYFIN_OWNED_COPIES, False


def _write(entry, info, *, owned):
    """Write a version's measured values to its copy; return whether it changed.

    A copy Jellyfin owns (created or filled) follows the file, including a
    value it measured as none (an SDR file clears HDR). A value Jellyfin
    hasn't measured yet is never written. A matched copy only gets blanks
    filled. A copy someone relabelled to a disc format is left alone.
    """
    if not _is_digital(entry):
        return False
    updates = {}
    if not entry.media_type:
        updates["media_type"] = DIGITAL
    for field in _AV_FIELDS:
        value, stored = info[field], getattr(entry, field)
        if value is not None and value != stored and (owned or not stored):
            updates[field] = value
    # Jellyfin reports a typical rate for a track whose file states none, so
    # only a copy Jellyfin owns takes its bitrate; a matched copy never gets
    # a guess. An unknown bitrate never clears one.
    bitrate = info["bitrate"]
    if owned and bitrate is not None and bitrate != entry.bitrate:
        updates["bitrate"] = bitrate
    if info["is_3d"] != entry.is_3d and (owned or info["is_3d"]):
        updates["is_3d"] = info["is_3d"]
    if not updates:
        return False
    for field, value in updates.items():
        setattr(entry, field, value)
    retry_on_lock(lambda: entry.save(update_fields=[*updates, "updated_at"]))
    logger.debug("Stored Jellyfin media info on copy %s: %s", entry.pk, sorted(updates))
    return True


def _give_back(entry):
    """Return a copy to blank, so the sync that owns it takes it back.

    Only what Jellyfin writes is cleared: the date, price, store and custom
    values stay, and the sync writes its quality name again when it next
    reconciles. A copy someone relabelled to a disc format is left alone.
    """
    if not _is_digital(entry):
        return
    updates = {
        field: blank
        for field, blank in _BLANK_VALUES.items()
        if getattr(entry, field) != blank
    }
    if not updates:
        return
    for field, value in updates.items():
        setattr(entry, field, value)
    entry.save(update_fields=[*updates, "updated_at"])
    logger.debug("Gave copy %s back blank", entry.pk)


def _is_only_copy(entry):
    """Whether the title has no other copy than ``entry``."""
    return not (
        CollectionEntry.objects.filter(user_id=entry.user_id, item_id=entry.item_id)
        .exclude(pk=entry.pk)
        .exists()
    )


def _is_digital(entry):
    """Whether a copy's format is blank or Digital, compared as the API PUT does."""
    return av_value_key("media_type", entry.media_type) in ("", "digital")


def _disagrees(entry, info, *, ignore_resolution=False):
    """Whether a filled value of the copy contradicts what Jellyfin measured."""
    for field in _AV_FIELDS:
        if ignore_resolution and field == "resolution":
            continue
        stored, measured = getattr(entry, field), info[field]
        if stored and measured and not av_values_agree(field, stored, measured):
            return True
    return entry.is_3d and not info["is_3d"]


def _holds_user_data(entry):
    """Whether deleting the copy would lose something a person entered.

    Not its date: a copy goes with its file. A restore sets every date
    back, so a changed date can't tell a person's edit apart anyway.
    """
    custom_values = (entry.custom_field_values or {}).values()
    return bool(
        entry.purchase_price is not None
        or entry.purchase_location
        # The edit form stores an unticked checkbox as False.
        or any(
            value is not False and value not in (None, "") for value in custom_values
        )
        or entry.plex_rating_key
        or not _is_digital(entry),
    )
