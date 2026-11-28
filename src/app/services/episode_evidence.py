"""Validate and persist typed catalog observations independently of Item display metadata."""

import ast
import hashlib
import json
import re
from functools import partial

from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from app.services.sync_lock import (
    invalidate_item_contexts,
    promote_sqlite_writer,
    require_atomic,
    run_catalog_write,
    sync_state_models,
)

MAX_COORDINATE = 2**31 - 1
_ENDPOINTS = {
    "tmdb": {"tmdb_season_listing", "tmdb_episode_details"},
    "tvdb": {"tvdb_season_listing", "tvdb_episode_extended"},
}
_LABEL = re.compile(r"[a-zA-Z0-9_.:-]{0,64}\Z")
_NUMBER = re.compile(r"[0-9]{1,20}\Z")
_NATIVE_ID = re.compile(r"[1-9][0-9]{0,19}\Z")
_STRICT_COORDINATE = re.compile(r"0|[1-9][0-9]{0,9}\Z")
_IMDB = re.compile(r"tt[0-9]{1,20}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_MAX_BUCKET_LENGTH = 32
_MAX_LEGACY_IDS_LENGTH = 2048


def canonical_digest(value, *, cls=None):
    """Return a deterministic SHA-256 hex digest of a JSON-serializable payload."""
    kwargs = {"cls": cls} if cls is not None else {}
    data = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        **kwargs,
    )
    return hashlib.sha256(data.encode()).hexdigest()


def peer_provider(provider):
    """Return the opposing TMDB/TVDB provider."""
    return "tvdb" if provider == "tmdb" else "tmdb"


def verified_external_peer_id(source, series_id, external_ids):
    """Return a show's peer TMDB/TVDB ID when its self-reference is consistent."""
    if not isinstance(external_ids, dict) or str(
        external_ids.get(f"{source}_id", series_id)
    ) != str(series_id):
        return None
    peer_id = external_ids.get(f"{peer_provider(source)}_id")
    return str(peer_id) if peer_id else None


def imdb_id(value):
    """Return a valid IMDb tconst string, or None."""
    return value if isinstance(value, str) and _IMDB.fullmatch(value) else None


def native_id(value):
    """Return the canonical ID of a provider record, rejecting partial numbers."""
    if type(value) is int and 0 < value < 10**20:
        return str(value)
    if isinstance(value, str) and _NATIVE_ID.fullmatch(value):
        return value
    return None


def coordinate(value, *, strict=True):
    """Accept a nonnegative database-sized coordinate, including season zero."""
    if strict:
        if type(value) is int and 0 <= value <= MAX_COORDINATE:
            return value
        if isinstance(value, str) and _STRICT_COORDINATE.fullmatch(value):
            return coordinate(int(value))
        return None
    text = str(value)
    return (
        int(text) if _NUMBER.fullmatch(text) and int(text) <= MAX_COORDINATE else None
    )


def _parse_cross_ids(raw, *, strip_suffix=False, reject_invalid=True):
    """Extract validated tmdb/tvdb/imdb peer references."""
    if not isinstance(raw, dict):
        return None if reject_invalid else {}
    ids = {}
    for key, raw_value in raw.items():
        if not isinstance(key, str):
            if reject_invalid:
                return None
            continue
        provider = key.removesuffix("_id") if strip_suffix else key
        if provider not in {"tmdb", "tvdb", "imdb"}:
            if reject_invalid:
                return None
            continue
        if not raw_value and not reject_invalid:
            continue
        value = str(raw_value)
        valid = bool((_IMDB if provider == "imdb" else _NUMBER).fullmatch(value)) and (
            provider == "imdb" or not reject_invalid or bool(int(value))
        )
        if not valid:
            if reject_invalid:
                return None
            continue
        ids[provider] = value
    return ids


def tmdb_external_ids(envelope, native):
    """Read only the explicit same-entity references from an appended response."""
    if envelope is None:
        return {}, True
    if (
        not isinstance(envelope, dict)
        or envelope.get("success") is False
        or ("id" in envelope and native_id(envelope["id"]) != native)
    ):
        return {}, False
    result = {}
    for provider, key in (("tvdb", "tvdb_id"), ("imdb", "imdb_id")):
        value = envelope.get(key)
        if value is None:
            continue
        parsed = native_id(value) if provider == "tvdb" else imdb_id(value)
        if parsed is None:
            return result, False
        result[provider] = parsed
    return result, True


def record_listing(
    provider,
    series_id,
    number,
    season_id,
    cross_ids,
    episodes,
    *,
    valid,
    started_at,
    order_key="default",
):
    """Replace a whole listing, retaining duplicate coordinates and native claims."""
    observations = []
    if season_id:
        observations.append(
            {
                "entity_type": "season",
                "native_id": season_id,
                "episode_number": None,
                "cross_ids": cross_ids,
            }
        )
    seen_ids, seen_numbers = set(), set()
    for native, episode_number, within_parent in episodes:
        if not native or episode_number is None:
            valid = False
            continue
        if native in seen_ids or episode_number in seen_numbers or not within_parent:
            valid = False
        seen_ids.add(native)
        seen_numbers.add(episode_number)
        observations.append(
            {
                "entity_type": "episode",
                "native_id": native,
                "episode_number": episode_number,
                "cross_ids": {},
            }
        )
    manifest = replace_provider_observations(
        provider,
        str(series_id),
        number,
        issuer=f"{provider}_season_listing",
        subject=f"season:{number}",
        observations=observations,
        order_key=order_key,
        edition="default",
        valid=bool(valid),
        started_at=started_at,
    )
    if manifest is not None and not (manifest.valid and manifest.current):
        return {}
    return (
        {provider: season_id, **cross_ids} if valid and season_id and order_key else {}
    )


def record_season_listing(
    provider,
    media_id,
    number,
    *,
    series,
    season,
    official,
    members,
    season_id,
    cross_ids=None,
    season_number_key,
    parent_id_key,
    episode_number_key,
    episode_count_key,
    count_slots,
    episode_check,
    valid_extra=True,
    order_key="default",
    started_at,
):
    """Validate structural series -> season -> episode membership and record a listing."""
    rows = season.get("episodes")
    series_text = str(media_id)
    valid = (
        bool(valid_extra)
        and native_id(series.get("id")) == series_text
        and bool(season_id)
        and len(members) == 1
        and native_id(members[0].get("id")) == season_id
        and all(
            isinstance(row, dict)
            and native_id(row.get("id"))
            and coordinate(row.get(season_number_key)) is not None
            for row in official
        )
        and sum(
            isinstance(row, dict) and native_id(row.get("id")) == season_id
            for row in official
        )
        == 1
        and all(
            parent_id_key not in slot or native_id(slot[parent_id_key]) == series_text
            for slot in (season, members[0])
        )
        and coordinate(season.get(season_number_key)) == number
        and isinstance(rows, list)
        and all(
            episode_count_key not in slot
            or coordinate(slot[episode_count_key]) == len(rows)
            for slot in count_slots
        )
    )
    observations = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            valid = False
            continue
        observations.append(
            (
                native_id(row.get("id")),
                coordinate(row.get(episode_number_key)),
                episode_check(row),
            )
        )
    return record_listing(
        provider,
        media_id,
        number,
        season_id,
        cross_ids or {},
        observations,
        valid=valid,
        started_at=started_at,
        order_key=order_key,
    )


def record_detail(
    provider,
    series_id,
    season,
    episode,
    native,
    claims,
    *,
    valid,
    started_at,
    scoped_address=True,
):
    """Check the trusted listing independently before accepting any peer claim."""
    if season is None or episode is None or not native_id(series_id):
        return {}
    expected = listed_episode_id(provider, str(series_id), season, episode)
    if not scoped_address and (not native or expected != native):
        # A lookup by native ID may suggest a location for a subsequent fetch.
        # It cannot replace an unrelated slot's independently scoped evidence.
        return {}
    valid = bool(valid and native and expected == native)
    observations = (
        [
            {
                "entity_type": "episode",
                "native_id": native,
                "episode_number": episode,
                "cross_ids": aliases,
            }
            for aliases in claims or [{}]
        ]
        if native
        else []
    )
    manifest = replace_provider_observations(
        provider,
        str(series_id),
        season,
        observations=observations,
        issuer="tmdb_episode_details"
        if provider == "tmdb"
        else "tvdb_episode_extended",
        subject=f"episode:{episode}",
        order_key="default",
        edition="default",
        valid=valid,
        started_at=started_at,
    )
    if valid and (manifest is None or (manifest.valid and manifest.current)):
        return {
            provider: native,
            **{key: value for aliases in claims for key, value in aliases.items()},
        }
    return {}


def _observation(raw, *, reported=False):
    if not isinstance(raw, dict):
        return None
    entity = raw.get("entity_type", "episode")
    number = coordinate(raw.get("episode_number"), strict=False)
    if (
        entity not in ("season", "episode")
        or (entity == "season" and raw.get("episode_number") is not None)
        or (entity == "episode" and number is None)
    ):
        return None
    native = str(raw.get("native_id") or "")
    if not ((reported and not native) or (_NUMBER.fullmatch(native) and int(native))):
        return None
    ids = _parse_cross_ids(raw.get("cross_ids") or {})
    if ids is None:
        return None
    return {
        "entity_type": entity,
        "episode_number": number,
        "native_id": native,
        "cross_ids": ids,
    }


def provider_manifests(provider=None, series_id=None):
    """Return current official responses, including explicit invalidation and absence."""
    from app.models import EpisodeEvidenceManifest

    rows = EpisodeEvidenceManifest.objects.filter(
        kind="provider", owner__isnull=True, current=True
    )
    if provider is not None:
        rows = rows.filter(provider=provider)
    if series_id is not None:
        rows = rows.filter(series_id=str(series_id))
    return rows


def provider_observations(provider=None, series_id=None):
    """Return valid official rows for matching; callers must check uniqueness."""
    from app.models import EpisodeEvidence

    return EpisodeEvidence.objects.filter(
        manifest__in=provider_manifests(provider, series_id).filter(valid=True),
    ).select_related("manifest")


def listed_episode_id(
    provider,
    series_id,
    season_number,
    episode_number,
    *,
    order_key="default",
    edition="default",
):
    """Read one unambiguous native membership from an official season listing."""
    if not order_key or not edition:
        return None
    rows = provider_observations(provider, series_id).filter(
        manifest__issuer=f"{provider}_season_listing",
        manifest__order_key=order_key,
        manifest__edition=edition,
        entity_type="episode",
    )
    local = list(
        rows.filter(
            manifest__season_number=season_number,
            episode_number=episode_number,
        ).values_list("native_id", flat=True)[:2]
    )
    if (
        len(local) != 1
        or rows.filter(native_id=local[0])
        .exclude(
            manifest__season_number=season_number,
            episode_number=episode_number,
        )
        .exists()
    ):
        return None
    return local[0]


def _scope_lock(key):
    # The first response has no row to lock. Serialize only this endpoint and
    # subject on PostgreSQL; SQLite already reserves its writer in BEGIN IMMEDIATE.
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            number = int.from_bytes(bytes.fromhex(key[:16]), signed=True)
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [number])
    else:
        promote_sqlite_writer("app_episodeevidencemanifest")


def lock_episode_series(pairs):
    """Fence evidence changes, including a new subject, until the caller commits."""
    require_atomic("Episode evidence must be locked inside a transaction.")
    keys = sorted(
        {
            canonical_digest(["episode catalog", provider, str(series)])
            for provider, series in pairs
        }
    )
    for key in keys:
        _scope_lock(key)
        if connection.vendor == "sqlite":
            break


def _publish(scope, **receipt):
    return run_catalog_write(
        lambda: _store_revision(scope, **receipt), "episode catalog observation"
    )


def _projection_series(provider, series_id):
    """Include physical series that read the other catalog to verify an episode."""
    from app.models import Item

    peer = peer_provider(provider)
    shows = Item.objects.filter(media_type="tv", library_media_type="tv")
    foreign_key = f"provider_external_ids__{provider}_id"
    peer_series = shows.filter(
        Q(**{foreign_key: series_id}) | Q(**{foreign_key: int(series_id)}),
        source=peer,
    ).values_list("media_id", flat=True)
    scopes = {(provider, series_id), *((peer, series) for series in peer_series)}
    links = (
        shows.filter(source=provider, media_id=series_id)
        .values_list("provider_external_ids", flat=True)
        .first()
    )
    if isinstance(links, dict) and links.get(f"{peer}_id"):
        scopes.add((peer, str(links[f"{peer}_id"])))
    return scopes


def _affected_episode_ids(scope, scopes, incoming):
    """Find physical IDs whose membership, alias or competing claim can change."""
    provider = scope["provider"]
    peer = peer_provider(provider)
    current = provider_observations(provider, scope["series_id"]).filter(
        entity_type="episode",
        manifest__order_key="default",
        manifest__edition="default",
    )
    address = current.filter(manifest__season_number=scope["season_number"])
    if scope["subject"].startswith("episode:"):
        address = address.filter(episode_number=int(scope["subject"].split(":")[1]))
    seeds = [
        (row["native_id"], row["cross_ids"])
        for row in incoming
        if row["entity_type"] == "episode"
    ]
    seeds.extend(address.values_list("native_id", "cross_ids"))
    natives = {native for native, _claims in seeds}
    if not natives:
        return Q(pk__in=[])
    seeds.extend(
        current.filter(native_id__in=natives).values_list("native_id", "cross_ids")
    )
    rivals = Q(native_id__in=natives)
    for issuer in (provider, peer, "imdb"):
        aliases = {claims[issuer] for _, claims in seeds if issuer in claims}
        if aliases:
            rivals |= Q(**{f"cross_ids__{issuer}__in": aliases})
    seeds.extend(current.filter(rivals).values_list("native_id", "cross_ids"))
    natives.update(native for native, _ in seeds)
    affected = Q(
        source=provider, media_id=scope["series_id"], provider_episode_id__in=natives
    )
    peer_series = [series for source, series in scopes if source == peer]
    if peer_series:
        forward = {claims[peer] for _, claims in seeds if peer in claims}
        reverse = (
            provider_observations(peer)
            .filter(
                entity_type="episode",
                manifest__series_id__in=peer_series,
                manifest__order_key="default",
                manifest__edition="default",
                **{f"cross_ids__{provider}__in": natives},
            )
            .values("native_id")
        )
        affected |= Q(source=peer, media_id__in=peer_series) & (
            Q(provider_episode_id__in=forward) | Q(provider_episode_id__in=reverse)
        )
    return affected


def _sync_episode_items(scope, scopes, incoming):
    """Find bound standard episodes present in snapshots or retained feed rows."""
    from app.models import Item

    parents = Q(pk__in=[])
    for provider, series_id in scopes:
        parents |= Q(source=provider, media_id=series_id)
    items = Item.objects.filter(
        parents,
        media_type="episode",
        library_media_type__in=("tv", "episode"),
        episode_order__isnull=True,
    ).exclude(provider_episode_id="")
    if not items.exists():
        return []
    items = items.filter(_affected_episode_ids(scope, scopes, incoming))
    if connection.vendor == "postgresql":
        # A concurrent first state insertion must commit before we enumerate owners
        # or after publication. Its deferred foreign key takes KEY SHARE on the Item.
        list(
            items.select_for_update(nowait=True)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
    owned = Q(pk__in=[])
    for model in sync_state_models():
        owned |= Q(Exists(model.objects.filter(item_id=OuterRef("pk"))))
    return list(
        items.filter(owned)
        .only(
            "source",
            "media_id",
            "library_media_type",
            "season_number",
            "episode_number",
            "episode_order_id",
            "provider_episode_id",
        )
        .order_by("pk")
    )


def _store_revision(
    scope, *, order_key, edition, rows, valid, started_at, source_revision=""
):
    from app.models import EpisodeEvidence, EpisodeEvidenceManifest

    key = canonical_digest(
        [scope, order_key, edition] if scope["kind"] == "server" else scope
    )
    if scope["kind"] == "provider":
        scopes = _projection_series(scope["provider"], scope["series_id"])
        lock_episode_series(scopes)
        if connection.vendor == "postgresql":
            # A show can acquire its first peer while we wait. Show alias edits
            # hold both endpoints, so the source lock now stabilizes membership.
            current_scopes = _projection_series(scope["provider"], scope["series_id"])
            lock_episode_series(current_scopes - scopes)
            scopes = current_scopes
    else:
        _scope_lock(key)
    history = EpisodeEvidenceManifest.objects.filter(scope_key=key)
    current = history.filter(current=True).first()
    row_digests = {canonical_digest(row): row for row in rows}
    revision = canonical_digest(
        [order_key, edition, valid, sorted(row_digests), source_revision]
    )
    seen = history.filter(revision=revision).first()

    def store_version(version, verified, active, contents):
        manifest = EpisodeEvidenceManifest.objects.create(
            **scope,
            scope_key=key,
            revision=version,
            order_key=order_key,
            edition=edition,
            valid=verified,
            current=active,
            started_at=started_at,
        )
        EpisodeEvidence.objects.bulk_create(
            [
                EpisodeEvidence(manifest=manifest, digest=digest, **observation)
                for digest, observation in contents.items()
            ]
        )
        return manifest

    # An older overlapping response may add history but cannot displace a
    # more recent fetch. Replaying the same active document advances its fence.
    activate = current is None or started_at >= current.started_at
    if seen is not None and (seen.current or not activate):
        if seen.current and started_at > seen.started_at:
            history.filter(pk=seen.pk).update(started_at=started_at)
            seen.started_at = started_at
        return seen
    if (
        current is not None
        and current.started_at == started_at
        and scope["kind"] == "provider"
    ):
        # Two distinct receipts with the same start time have no freshness ordering.
        if seen is None:
            store_version(revision, valid, False, row_digests)
        revision = canonical_digest(
            ["simultaneous", sorted([current.revision, revision])]
        )
        seen = history.filter(revision=revision).first()
        valid = False
        row_digests = {}
    elif seen is not None and scope["kind"] == "provider":
        # Without a monotonically versioned provider document we cannot tell a
        # rollback from a stale cache returning an already superseded response.
        revision = canonical_digest(["retired", seen.revision])
        seen = history.filter(revision=revision).first()
        valid = False
        row_digests = {}
    items = []
    if activate and scope["kind"] == "provider":
        from app.services.episode_matching import verified_episode_ids

        items = _sync_episode_items(scope, scopes, row_digests.values())
        before = verified_episode_ids(items)
    if activate and current is not None:
        history.filter(pk=current.pk).update(current=False)
    if seen is not None:
        history.filter(pk=seen.pk).update(current=activate, started_at=started_at)
        seen.current = activate
        seen.started_at = started_at
        result = seen
    else:
        result = store_version(revision, valid, activate, row_digests)
    if items:
        after = verified_episode_ids(items)
        changed = [pk for pk, ids in before.items() if ids != after[pk]]
        if changed:
            invalidate_item_contexts(changed, signed_only=True)
    if activate and valid and scope["kind"] == "provider":
        from integrations.external_references import schedule_playback_retries

        transaction.on_commit(
            partial(
                schedule_playback_retries,
                provider=scope["provider"],
                series_id=scope["series_id"],
            ),
            robust=True,
        )
    return result


def replace_provider_observations(
    provider,
    series_id,
    season_number,
    *,
    issuer,
    subject,
    observations,
    order_key,
    edition,
    valid=True,
    started_at=None,
    revision="",
):
    """Record one complete successful source response; network failures leave it intact."""
    from app.metadata_utils import provider_observations_writable

    if not provider_observations_writable():
        return None
    if issuer not in _ENDPOINTS.get(provider, set()) or not _NUMBER.fullmatch(
        str(series_id)
    ):
        return None
    season = coordinate(season_number, strict=False)
    label, _, number_text = str(subject).partition(":")
    number = coordinate(number_text, strict=False)
    is_listing = issuer.endswith("_season_listing")
    if (
        season is None
        or number is None
        or (label, is_listing) not in {("season", True), ("episode", False)}
        or (is_listing and number != season)
    ):
        return None
    order_key = (
        order_key if isinstance(order_key, str) and _LABEL.fullmatch(order_key) else ""
    )
    edition = edition if isinstance(edition, str) and _LABEL.fullmatch(edition) else ""
    valid = bool(valid and order_key and edition)
    rows = []
    for raw in observations:
        row = _observation(raw)
        if row is None:
            valid = False
            continue
        if not is_listing and (
            row["entity_type"] != "episode" or row["episode_number"] != number
        ):
            valid = False
        rows.append(row)
    if len({canonical_digest(row) for row in rows}) != len(rows):
        valid = False
    scope = {
        "provider": provider,
        "series_id": str(series_id),
        "season_number": season,
        "issuer": issuer,
        "subject": f"{label}:{number}",
        "kind": "provider",
        "reported_kind": "provider",
        "owner_id": None,
        "account_key": "",
        "server_key": "",
    }
    return _publish(
        scope,
        order_key=order_key,
        edition=edition,
        rows=rows,
        valid=valid,
        started_at=started_at or timezone.now(),
        source_revision=revision,
    )


def record_server_observation(user, item, *, server, account_id, issuer, reported_ids):
    """Keep a viewer's server report separate from issuer-attested episode IDs."""
    if (
        item.media_type != "episode"
        or item.season_number is None
        or item.episode_number is None
    ):
        return None
    if issuer not in {"jellyfin", "emby", "plex"} or not isinstance(reported_ids, dict):
        return None
    claims = _parse_cross_ids(reported_ids, strip_suffix=True, reject_invalid=False)
    if not claims:
        return None
    row = _observation(
        {"episode_number": item.episode_number, "cross_ids": claims}, reported=True
    )
    if row is None:
        return None
    order = item.episode_order
    scope = {
        "provider": order.provider if order else item.source,
        "series_id": order.series_id if order else item.media_id,
        "season_number": item.season_number,
        "library_bucket": item.library_media_type or item.media_type,
        "issuer": issuer,
        "subject": f"episode:{item.episode_number}",
        "kind": "server",
        "reported_kind": "server",
        "owner_id": user.pk,
        "account_key": canonical_digest(str(account_id)) if account_id else "",
        "server_key": canonical_digest(str(server)) if server else "",
    }
    return _publish(
        scope,
        # Personal orders can reuse a label and coordinates across revisions.
        # Their portable identity uses the catalog key and its content revision.
        order_key=canonical_digest([order.key, order.revision]) if order else "",
        edition="",
        rows=[row],
        valid=False,
        started_at=timezone.now(),
    )


def portable_observations(user, *, include_collection=True, include_lists=True):
    """Stream evidence for the owner's shows plus reports private to this owner."""
    from app.models import TV, CollectionEntry, EpisodeEvidenceManifest

    owned = TV.objects.filter(user=user).filter(
        Q(item__source=OuterRef("provider"), item__media_id=OuterRef("series_id"))
        | Q(
            provider_switch_origin__source=OuterRef("provider"),
            provider_switch_origin__media_id=OuterRef("series_id"),
        ),
    )
    visible = Q(owner=user) | (Q(kind="provider") & Q(Exists(owned)))
    address = {
        "item__source": OuterRef("provider"),
        "item__media_id": OuterRef("series_id"),
        "item__media_type__in": ("tv", "season", "episode"),
    }
    if include_collection:
        visible |= Q(kind="provider") & Q(
            Exists(CollectionEntry.objects.filter(user=user, **address))
        )
    if include_lists:
        from lists.models import CustomListItem

        visible |= Q(kind="provider") & Q(
            Exists(CustomListItem.objects.filter(custom_list__owner=user, **address))
        )
    header_fields = (
        "provider",
        "series_id",
        "season_number",
        "subject",
        "issuer",
        "order_key",
        "edition",
        "server_key",
        "account_key",
        "revision",
        "valid",
        "reported_kind",
        "library_bucket",
    )
    claim_fields = ("entity_type", "episode_number", "native_id", "cross_ids")
    # A season can contain thousands of episodes. Stream individual claims,
    # including the empty side of the join for a withdrawn or invalid response.
    rows = (
        EpisodeEvidenceManifest.objects.filter(visible)
        .order_by("pk", "observations__pk")
        .values(
            *header_fields,
            "started_at",
            "kind",
            "current",
            "reported_current",
            *(f"observations__{key}" for key in claim_fields),
        )
    )
    for row in rows.iterator(chunk_size=500):
        header = {key: row[key] for key in header_fields}
        header["started_at"] = row["started_at"].isoformat()
        header["current"] = (
            row["reported_current"] if row["kind"] == "restored" else row["current"]
        )
        header["observation"] = (
            {key: row[f"observations__{key}"] for key in claim_fields}
            if row["observations__entity_type"]
            else None
        )
        yield header


@transaction.atomic
def restore_portable_observation(user, payload):
    """Preserve the supplied provenance as private, unverified input."""
    from app.models import EpisodeEvidence, EpisodeEvidenceManifest, Sources

    if not isinstance(payload, dict):
        return False
    provider = payload.get("provider")
    kind = payload.get("reported_kind")
    issuer = payload.get("issuer")
    if (
        not isinstance(provider, str)
        or provider not in Sources.values
        or kind not in ("provider", "server", "legacy")
    ):
        return False
    if not isinstance(issuer, str) or issuer not in (
        _ENDPOINTS.get(provider, set())
        if kind == "provider"
        else {"jellyfin", "emby", "plex", "legacy"}
    ):
        return False
    series = str(payload.get("series_id", ""))
    season = coordinate(payload.get("season_number"), strict=False)
    subject = str(payload.get("subject", ""))
    label, _, position = subject.partition(":")
    revision = str(payload.get("revision", ""))
    series_ok = (
        _NUMBER.fullmatch(series)
        if kind == "provider"
        else re.fullmatch(r"[\w.:-]{1,500}", series, re.ASCII)
    )
    if (
        not series_ok
        or season is None
        or coordinate(position, strict=False) is None
        or label not in {"episode", "season"}
        or not _HASH.fullmatch(revision)
    ):
        return False
    raw = payload.get("observation")
    row = _observation(raw, reported=kind != "provider") if raw is not None else None
    if raw is not None and row is None:
        return False
    for key in ("account_key", "server_key"):
        if not isinstance(payload.get(key, ""), str) or (
            payload.get(key) and not _HASH.fullmatch(payload[key])
        ):
            return False
    for key in ("order_key", "edition"):
        if not isinstance(payload.get(key, ""), str) or not _LABEL.fullmatch(
            payload.get(key, "")
        ):
            return False
    bucket = payload.get("library_bucket", "")
    if (
        not isinstance(bucket, str)
        or len(bucket) > _MAX_BUCKET_LENGTH
        or not _LABEL.fullmatch(bucket)
    ):
        return False
    try:
        started = parse_datetime(str(payload.get("started_at", "")))
    except (ValueError, OverflowError):
        return False
    if started is None or timezone.is_naive(started):
        return False
    scope = {
        "provider": provider,
        "series_id": series,
        "season_number": season,
        "subject": subject,
        "issuer": issuer,
        "kind": "restored",
        "reported_kind": kind,
        "owner_id": user.pk,
        "library_bucket": bucket,
        "server_key": payload.get("server_key", ""),
        "account_key": payload.get("account_key", ""),
    }
    manifest, _ = EpisodeEvidenceManifest.objects.get_or_create(
        scope_key=canonical_digest(
            [scope, payload.get("order_key", ""), payload.get("edition", "")]
        ),
        revision=revision,
        defaults={
            **scope,
            "order_key": payload.get("order_key", ""),
            "edition": payload.get("edition", ""),
            "started_at": started,
            "valid": payload.get("valid") is True,
            "reported_current": payload.get("current") is True,
        },
    )
    if row is not None:
        EpisodeEvidence.objects.get_or_create(
            manifest=manifest, digest=canonical_digest(row), defaults=row
        )
    return True


def restore_legacy_episode(user, raw):
    """Older CSVs serialized flat IDs without an issuer or entity-level guarantee."""
    source = raw.get("source")
    season = coordinate(raw.get("season_number"), strict=False)
    episode = coordinate(raw.get("episode_number"), strict=False)
    if source not in _ENDPOINTS or season is None or episode is None:
        return
    native = str(raw.get("provider_episode_id") or "")
    native = native if _NUMBER.fullmatch(native) and int(native) else ""
    claims = {}
    value = raw.get("provider_external_ids") or ""
    # Earlier exports used Python's repr of a flat dict instead of JSON.
    if (
        isinstance(value, str)
        and len(value) <= _MAX_LEGACY_IDS_LENGTH
        and value.strip().startswith("{")
    ):
        try:
            mapping = ast.literal_eval(value)
        except (SyntaxError, ValueError, TypeError, RecursionError):
            mapping = {}
        if isinstance(mapping, dict):
            claims = _parse_cross_ids(
                {
                    k: v
                    for k, v in mapping.items()
                    if isinstance(k, str) and k.endswith("_id")
                },
                strip_suffix=True,
                reject_invalid=False,
            )
    if not native and not claims:
        return
    row = {
        "entity_type": "episode",
        "episode_number": episode,
        "native_id": native,
        "cross_ids": claims,
    }
    restore_portable_observation(
        user,
        {
            "provider": source,
            "series_id": raw["media_id"],
            "season_number": season,
            "subject": f"episode:{episode}",
            "reported_kind": "legacy",
            "issuer": "legacy",
            "library_bucket": raw.get("library_media_type") or "episode",
            "revision": canonical_digest(row),
            "started_at": timezone.now().isoformat(),
            "observation": row,
        },
    )
