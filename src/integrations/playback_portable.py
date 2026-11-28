"""Export and restore owner-scoped watches and source receipts."""

import hashlib
import json
import re
from functools import cache, partial
from uuid import NAMESPACE_URL, UUID, uuid5

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils.dateparse import parse_datetime

from app import history_cache, statistics_sync
from app.models import Anime, Episode, FloppyIdentity, MediaTypes, Movie, MoviePlay
from app.services.floppy_identity import can_view_identity
from app.services.identity_watches import addressed_watch_transaction
from integrations.models import (
    PlaybackReferenceDecision,
    RestoredPlaybackObservation,
    SourcePlaybackEvent,
)

ADDRESS_FIELDS = (
    "source",
    "media_id",
    "media_type",
    "library_media_type",
    "season_number",
    "episode_number",
    "provider_episode_id",
    "order_key",
    "order_revision",
    "order_series_id",
)
EVENT_STATES = {"pending", "played", "uncertain", "deleted", "ineligible"}
REVIEW_STATES = {"corrected", "ignored", "needs_review", "resolved"}
MAX_SOURCE_ID_LENGTH = 500
ARCHIVE_PREFIX = "floppy:archive:"
MAX_ENTRY_SOURCE_LENGTH = MoviePlay._meta.get_field("entry_source").max_length
MAX_CATALOG_ROW_BYTES = 1024 * 1024


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _address(identity, *, source_receipt=False):
    if identity is None:
        return None
    fields = {name: getattr(identity, name) for name in ADDRESS_FIELDS}
    # Keep the existing field order of both portable formats.
    identifier = str(identity.pk)
    return (
        {**fields, "id": identifier} if source_receipt else {"id": identifier, **fields}
    )


def _record(reference):
    return {
        "provider": reference.integration,
        "media_type": reference.media_type,
        "scope": _digest(reference.source_account),
        "namespace": reference.external_namespace,
        "id": reference.external_identity,
        **(
            {"media_source_id": reference.metadata["media_source_id"]}
            if reference.metadata.get("media_source_id")
            else {}
        ),
    }


def source_rows(user, *, media_types=None):
    """Stream the viewer's receipts and source decisions for the requested media."""
    types = (
        {"movie", "episode"}
        if media_types is None
        else {"movie", "episode"}.intersection(media_types)
    )
    if not types:
        return
    events = SourcePlaybackEvent.objects.filter(
        user=user, reference__user=user, reference__media_type__in=types
    )
    for event in (
        events.select_related(
            "reference__corrected_item__floppy_identity", "source_item__floppy_identity"
        )
        .order_by("pk")
        .iterator()
    ):
        yield {
            "version": 1,
            "kind": "event",
            "record": _record(event.reference),
            "receipt": event.pk,
            "source": _address(
                getattr(event.source_item, "floppy_identity", None), source_receipt=True
            ),
            "target": _address(
                getattr(event.reference.corrected_item, "floppy_identity", None),
                source_receipt=True,
            ),
            "review": event.reference.review_status,
            "status": event.status,
            "at": event.occurred_at.isoformat() if event.occurred_at else None,
            "account": _digest(event.account_key),
            "server": _digest(event.server_key),
            "event": event.event_id,
            "delivery": event.delivery_id,
            "duration": event.duration_seconds,
            "play": event.original_play_id,
            "deleted": event.deleted_at.isoformat() if event.deleted_at else None,
        }
    decisions = PlaybackReferenceDecision.objects.filter(
        Exists(events.filter(reference_id=OuterRef("reference_id"))),
        reference__user=user,
    ).select_related(
        "reference__matched_item__floppy_identity", "target_item__floppy_identity"
    )
    for decision in decisions.order_by("pk").iterator():
        yield {
            "version": 1,
            "kind": "decision",
            "record": _record(decision.reference),
            "receipt": decision.pk,
            "source": _address(
                getattr(decision.reference.matched_item, "floppy_identity", None),
                source_receipt=True,
            ),
            "target": _address(
                getattr(decision.target_item, "floppy_identity", None),
                source_receipt=True,
            ),
            "review": decision.status,
            "at": decision.created_at.isoformat(),
        }
    restored = RestoredPlaybackObservation.objects.filter(
        user=user, media_type__in=types, data__kind__in=("event", "decision")
    )
    for data in restored.order_by("pk").values_list("data", flat=True).iterator():
        yield {**data, "restored": True}


def _text(value):
    return (
        isinstance(value, str)
        and len(value) <= MAX_SOURCE_ID_LENGTH
        and (not value or value.isprintable())
    )


def valid_portable_address(address, media_type):
    """Validate the full original native address and its published UUID."""
    if address is None:
        return True
    if not isinstance(address, dict) or set(address) != {"id", *ADDRESS_FIELDS}:
        return False
    supported = {"movie", "anime"} if media_type == "movie" else {media_type}
    if (
        not isinstance(address["media_type"], str)
        or address["media_type"] not in supported
        or not address["media_id"]
    ):
        return False
    for name in ("season_number", "episode_number"):
        value = address[name]
        if value is not None and (type(value) is not int or value < 0):
            return False
    try:
        UUID(str(address["id"]))
    except ValueError:
        return False
    return all(
        _text(value)
        for key, value in address.items()
        if key not in {"season_number", "episode_number"}
    )


def _timestamp(value):
    if not _text(value):
        return False
    try:
        parsed = parse_datetime(value)
    except ValueError:
        return False
    return bool(parsed and parsed.tzinfo)


def existing_portable_identity(user, address):
    """Resolve a known UUID or a unique accessible matching native address."""
    if not address:
        return None
    fields = {key: address[key] for key in ADDRESS_FIELDS}
    # An unfamiliar UUID can be from another Floppy installation. Match its
    # complete native tuple only when exactly one accessible record has it.
    exact = FloppyIdentity.objects.filter(pk=address["id"]).first()
    if exact:
        return (
            exact
            if all(getattr(exact, k) == v for k, v in fields.items())
            and can_view_identity(exact, user)
            else None
        )
    if address["media_type"] == "episode" and not address["provider_episode_id"]:
        return None
    if (
        address["order_key"]
        and address["order_revision"]
        and address["order_series_id"]
        and address["media_id"].startswith("order_")
    ):
        # order_<pk> is the exporting database's local dispatch ID; the immutable provider catalogue is portable.
        fields.pop("media_id")
        fields["item__episode_order__isnull"] = False
    records = FloppyIdentity.objects.filter(**fields, item__isnull=False)
    pair = list(records[:2])
    return pair[0] if len(pair) == 1 and can_view_identity(pair[0], user) else None


def restore_source(user, payload):
    """Retain allowlisted archive provenance privately, without issuing a play."""
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return False
    kind = payload.get("kind")
    record = payload.get("record")
    if (
        kind not in ("event", "decision")
        or not isinstance(record, dict)
        or set(record) - {"media_source_id"}
        != {"provider", "media_type", "scope", "namespace", "id"}
        or not all(_text(value) and value for value in record.values())
        or not re.fullmatch(r"[a-f0-9]{64}", record["scope"])
        or (
            "media_source_id" in record
            and not re.fullmatch(
                r"(?:[A-Za-z0-9_-]{1,128}|hash:[a-f0-9]{64})", record["media_source_id"]
            )
        )
        or record["media_type"] not in {"movie", "episode"}
    ):
        return False
    fields = {
        "version",
        "kind",
        "record",
        "receipt",
        "source",
        "target",
        "review",
        "at",
    }
    if kind == "event":
        fields |= {
            "status",
            "account",
            "server",
            "event",
            "delivery",
            "duration",
            "play",
            "deleted",
        }
    if (
        not fields.issubset(payload)
        or set(payload) - fields - {"restored"}
        or type(payload["receipt"]) is not int
        or payload["receipt"] <= 0
        or not _text(payload["review"])
        or payload["review"] not in REVIEW_STATES
        or not (
            (kind == "event" and payload["at"] is None) or _timestamp(payload["at"])
        )
        or not all(
            valid_portable_address(payload[k], record["media_type"])
            for k in ("source", "target")
        )
    ):
        return False
    if kind == "event" and (
        not _text(payload["status"])
        or payload["status"] not in EVENT_STATES
        or not all(
            _text(payload[k]) for k in ("account", "server", "event", "delivery")
        )
        or not all(
            re.fullmatch(r"[a-f0-9]{64}", payload[k]) for k in ("account", "server")
        )
        or any(
            payload[k] is not None and (type(payload[k]) is not int or payload[k] < 0)
            for k in ("duration", "play")
        )
        or (payload["deleted"] is not None and not _timestamp(payload["deleted"]))
    ):
        return False
    data = {k: payload[k] for k in fields}
    identity = existing_portable_identity(user, data["source"])
    RestoredPlaybackObservation.objects.get_or_create(
        user=user,
        digest=_digest(data),
        defaults={
            "data": data,
            "media_type": record["media_type"],
            "source_identity": identity
            if identity and identity.kind == record["media_type"]
            else None,
        },
    )
    return True


def archive_uuid(value):
    """Return a normalized portable UUID or None."""
    try:
        return UUID(str(value))
    except ValueError:
        return None


def tracker_key(movie):
    """Keep multiple trackers of the same physical movie distinct across restores."""
    return str(
        movie.portable_tracker_id
        or uuid5(
            NAMESPACE_URL, f"floppy/movie/{movie.item.floppy_identity.pk}/{movie.pk}"
        )
    )


def _play_key(play, physical):
    if isinstance(play, MoviePlay):
        archived = (play.external_id or "").removeprefix(ARCHIVE_PREFIX)
        if (play.external_id or "").startswith(ARCHIVE_PREFIX) and archive_uuid(
            archived
        ):
            return archived
    elif play.portable_play_id:
        return str(play.portable_play_id)
    return str(
        uuid5(
            NAMESPACE_URL,
            f"floppy/play/{physical.pk}/{play._meta.model_name}/{play.pk}",
        )
    )


def payload_for(play):
    """Export physical, selected and originally addressed identities independently."""
    physical = (
        play.movie.item if isinstance(play, MoviePlay) else play.item
    ).floppy_identity
    return {
        "version": 1,
        "model": play._meta.model_name,
        "play_key": _play_key(play, physical),
        "original_play_id": play.pk,
        "at": play.end_date.isoformat() if play.end_date else None,
        "entry_source": play.entry_source or "",
        "physical": _address(physical),
        "addressed": _address(play.addressed_identity),
        "edition": _address(play.selected_edition),
    }


def validated_payload(payload):
    """Validate an entire archive row before selecting or changing a user's play."""
    fields = {
        "version",
        "model",
        "play_key",
        "original_play_id",
        "at",
        "entry_source",
        "physical",
        "addressed",
        "edition",
    }
    if (
        not isinstance(payload, dict)
        or set(payload) != fields
        or payload["version"] != 1
    ):
        return None
    model = payload["model"]
    if model not in ("movieplay", "episode", "anime") or not archive_uuid(
        payload["play_key"]
    ):
        return None
    if (
        type(payload["original_play_id"]) is not int
        or not 0 < payload["original_play_id"] <= 2**63 - 1
    ):
        return None
    if (
        not isinstance(payload["entry_source"], str)
        or len(payload["entry_source"]) > MAX_ENTRY_SOURCE_LENGTH
    ):
        return None
    if payload["at"] is not None:
        try:
            when = parse_datetime(payload["at"])
        except (TypeError, ValueError):
            return None
        if not when or not when.tzinfo:
            return None
    physical_type = "movie" if model == "movieplay" else model
    if not payload["physical"] or not valid_portable_address(
        payload["physical"], physical_type
    ):
        return None
    types = ("episode",) if model == "episode" else ("movie", "anime")
    for key in ("addressed", "edition"):
        if not any(valid_portable_address(payload[key], kind) for kind in types):
            return None
    return payload


def find_tracker(user, key, item):
    """Recognize a previous restore or the proved original local tracker."""
    queryset = Movie.objects.filter(user=user, item=item)
    restored = queryset.filter(portable_tracker_id=key).first()
    if restored:
        return restored
    original = queryset.filter(portable_tracker_id=None).select_related(
        "item__floppy_identity"
    )
    return next(
        (movie for movie in original.iterator() if tracker_key(movie) == str(key)), None
    )


def _entry_rows(user, model):
    if model == "episode":
        return Episode.objects.filter(related_season__user=user)
    return Anime.all_objects.filter(user=user)


def original_entry(user, payload, item):
    """Find only the exact original or previously restored owner-scoped watch."""
    rows = _entry_rows(user, payload["model"]).filter(item=item)
    restored = rows.filter(portable_play_id=payload["play_key"]).first()
    if restored:
        return restored
    original = rows.filter(pk=payload["original_play_id"]).first()
    if (
        original
        and str(item.floppy_identity.pk) == payload["physical"]["id"]
        and _play_key(original, item.floppy_identity) == payload["play_key"]
    ):
        return original
    return None


def _receipt(user, tracker, payload, *, resolved):
    data = {"kind": "manual_play", "tracker": str(tracker or ""), "payload": payload}
    digest = _digest(data)
    entries = RestoredPlaybackObservation.objects.filter(user=user, digest=digest)
    if resolved:
        if entries.exists():
            entries.delete()
    else:
        entries.get_or_create(
            user=user,
            digest=digest,
            defaults={"media_type": payload["physical"]["media_type"], "data": data},
        )


def archived_manual_rows(user, *, media_types):
    """Stream private unresolved provenance, including its original complete tuples."""
    rows = RestoredPlaybackObservation.objects.filter(
        user=user, data__kind="manual_play", media_type__in=media_types
    )
    for data in rows.order_by("pk").values_list("data", flat=True).iterator():
        yield data["tracker"], data["payload"]


@cache
def _catalog_row_fields():
    from integrations.exports import backup_field_groups

    return {
        "row_type",
        *(field for group in backup_field_groups().values() for field in group),
    }


def retain_catalog_row(user, row):
    """Save a bounded CSV row for this viewer without resolving any address."""
    values = {
        key: value
        for key, value in row.items()
        if key in _catalog_row_fields() and isinstance(value, str) and value
    }
    media_type = values.get("media_type", "").strip().lower()
    if media_type not in MediaTypes.values:
        return False
    values["media_type"] = media_type
    values["row_type"] = (values.get("row_type") or "media").strip().lower()
    if values["row_type"] == "list_item":
        values.pop("list_uid", None)
    data = {"kind": "catalog_row", "row": values}
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    if len(encoded) > MAX_CATALOG_ROW_BYTES:
        return False
    RestoredPlaybackObservation.objects.get_or_create(
        user=user,
        digest=hashlib.sha256(encoded).hexdigest(),
        defaults={"media_type": media_type, "data": data},
    )
    return True


def archived_catalog_rows(user):
    """Stream unresolved rows only for the viewer who imported them."""
    rows = RestoredPlaybackObservation.objects.filter(
        user=user, data__kind="catalog_row"
    )
    for data in rows.order_by("pk").values_list("data", flat=True).iterator():
        yield data["row"]


def matches_catalog_native_claim(
    user, identity, foreign_id, native_id, *, remember=False
):
    """Reuse a viewer's own restored native claim without publishing it."""
    data = {
        "kind": "catalog_native_claim",
        "floppy_id": str(foreign_id),
        "native_id": native_id,
        "local_id": str(identity.pk),
    }
    key = {"user": user, "digest": _digest(data)}
    if remember:
        RestoredPlaybackObservation.objects.get_or_create(
            **key,
            defaults={
                "data": data,
                "media_type": "episode",
                "source_identity": identity,
            },
        )
        return True
    return RestoredPlaybackObservation.objects.filter(**key).exists()


def confirmed_selections(user, payload):
    """Resolve both manual anchors together before writing a play projection."""
    kind = "episode" if payload["model"] == "episode" else "movie"
    selections = {}
    for key, field in (
        ("addressed", "addressed_identity_id"),
        ("edition", "selected_edition_id"),
    ):
        if payload[key]:
            identity = existing_portable_identity(user, payload[key])
            if identity is None or identity.kind != kind:
                return None
            selections[field] = identity.pk
    return selections


def _refresh_watch_days(user_id, play, updates):
    """Refresh the dated cards whose title or watch representation just changed."""
    dates = [play.end_date or getattr(play, "start_date", None)]
    if (
        isinstance(play, Anime)
        and "addressed_identity_id" in updates
        and not hasattr(play, "source_event")
    ):
        from app.history_entry_builders import flat_anime_episode_watches

        dates.extend(
            watched_at
            for _, watched_at in flat_anime_episode_watches([play]).get(play.pk, ())
        )
    days = {day for date in dates if (day := history_cache.history_day_key(date))}
    if days:
        reason = "archived_watch_address"
        transaction.on_commit(
            partial(statistics_sync.mark_days, user_id, days, reason=reason)
        )
        transaction.on_commit(
            partial(
                history_cache.invalidate_history_days,
                user_id,
                days,
                reason=reason,
                force=True,
            )
        )


def restore_manual(user, tracker_id, payload):
    """Restore owner history without creating globally trusted UUIDs or server events."""
    payload = validated_payload(payload)
    tracker = archive_uuid(tracker_id)
    if not payload or (payload["model"] == "movieplay") != bool(tracker):
        return False
    with addressed_watch_transaction(user):
        physical = existing_portable_identity(user, payload["physical"])
        selections = confirmed_selections(user, payload)
        usable = selections is not None
        if physical is None or not physical.item_id:
            _receipt(user, tracker, payload, resolved=False)
            return True
        item = physical.item
        play = None
        if tracker:
            movie = find_tracker(user, tracker, item)
            if movie:
                original = MoviePlay.objects.filter(
                    movie=movie, pk=payload["original_play_id"]
                ).first()
                if (
                    original
                    and str(physical.pk) == payload["physical"]["id"]
                    and _play_key(original, physical) == payload["play_key"]
                ):
                    play = original
                else:
                    play, _ = MoviePlay.objects.get_or_create(
                        movie=movie,
                        external_id=f"{ARCHIVE_PREFIX}{payload['play_key']}",
                        defaults={
                            "end_date": parse_datetime(payload["at"])
                            if payload["at"]
                            else None,
                            "entry_source": payload["entry_source"],
                            **(selections or {}),
                        },
                    )
        else:
            play = original_entry(user, payload, item)
        if play is not None and usable:
            updates = {}
            for field, expected in selections.items():
                actual = getattr(play, field)
                if actual and actual != expected:
                    usable = False
                    break
                if actual is None:
                    imported = (
                        (play.external_id or "").startswith(ARCHIVE_PREFIX)
                        if tracker
                        else bool(play.portable_play_id)
                    )
                    if not imported:
                        usable = False
                        break
                    updates[field] = expected
            if usable and updates:
                from app.services.sync_lock import publish_relationship_change

                type(play)._base_manager.filter(pk=play.pk).update(**updates)
                _refresh_watch_days(user.pk, play, updates)
                related = FloppyIdentity.objects.filter(
                    pk__in=updates.values(), item__isnull=False
                ).values_list("item_id", flat=True)
                publish_relationship_change(user.pk, {item.pk, *related})
        _receipt(user, tracker, payload, resolved=play is not None and usable)
    return True
