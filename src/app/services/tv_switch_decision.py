"""Decide whether changing a tracked TV show's provider preserves its identity."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from time import monotonic
from typing import NamedTuple

import requests
from django.contrib.auth import get_user_model
from django.core.serializers.json import DjangoJSONEncoder
from django.db import OperationalError, transaction
from django.db.models import Q

from app import cache_utils, history_cache, metadata_utils, statistics_cache
from app.db_retry import is_contention_error
from app.models import (
    TV,
    Episode,
    EpisodeOrder,
    EpisodeOrderChange,
    FloppyIdentity,
    Item,
    ItemProviderLink,
    MediaTypes,
    Season,
    Sources,
)
from app.progress_log import progress
from app.providers import services, tmdb, tvdb
from app.services.episode_evidence import canonical_digest, provider_manifests
from app.services.episode_matching import EpisodeCatalogue, match_episode, match_season
from app.services.floppy_identity import apply_verified_links, link_vetoed
from app.services.sync_lock import (
    lock_identity_graph,
    lock_switch_inventory,
    require_atomic,
)
from app.signals import suppress_media_change_side_effects

_STALE = "The library or its provider evidence changed. Preview the switch again."
_PARENT = "The providers do not confirm that both listings identify the same TV show."
_DUPLICATE = (
    "The destination already contains tracking or saved data that would overlap."
)
_ORDER = "This switch cannot preserve the episode order and its history."
_EPISODES = (
    "The providers have not verified the identity and order of every affected episode."
)
_SEASONS = "The providers have not verified the identity of every affected season."
SEPARATED_CATALOGS = "A recorded catalog separation prevents this provider move."


class _ChildItem(NamedTuple):
    pk: int
    media_type: str
    season_number: int | None
    episode_number: int | None
    episode_order_id: int | None
    provider_episode_id: str
    source: str
    library_media_type: str
    provider_external_ids: dict | None


class _HoldSwitchError(Exception):
    """Stop switch planning with a user-facing hold reason."""

    def __init__(self, reason: str, decision: SwitchDecision | None = None):
        self.reason = reason
        self.decision = decision
        super().__init__(reason)


@dataclass(frozen=True, slots=True)
class SwitchDecision:
    """Bind the prepared observations to one pair of shows and one write scope."""

    source_item_id: int
    source: str
    source_media_id: str
    target_source: str
    target_media_id: str
    user_id: int | None
    reason: str = ""
    revision: str = ""
    season_numbers: tuple[int, ...] = ()
    evidence_seasons: tuple[int, ...] = ()
    evidence_episodes: tuple[tuple[int, int], ...] = ()
    episode_details_missing: bool = False
    target_seasons: dict[int, int] = field(default_factory=dict)
    target_season_ids: dict[int, str] = field(default_factory=dict)
    target_listing_ids: dict[int, dict[int, str]] = field(default_factory=dict)
    target_episode_coords: dict[tuple[int, int], tuple[int, int]] = field(
        default_factory=dict
    )
    target_episode_ids: dict[tuple[int, int], str] = field(default_factory=dict)
    tracking_owner_ids: tuple[int, ...] | None = None

    def _matches_series_ids(self, external_ids):
        return isinstance(external_ids, dict) and all(
            external_ids.get(f"{provider}_id") is None
            or str(external_ids[f"{provider}_id"]) == media_id
            for provider, media_id in (
                (self.source, self.source_media_id),
                (self.target_source, self.target_media_id),
            )
        )

    def validate_target_metadata(self, metadata) -> str:
        """Check the identity of the observation the writer will actually use."""
        if (
            isinstance(metadata, dict)
            and metadata.get("source") == self.target_source
            and metadata.get("media_type") == MediaTypes.TV.value
            and metadata.get("identity_media_type", MediaTypes.TV.value)
            == MediaTypes.TV.value
            and metadata.get("library_media_type", MediaTypes.TV.value)
            == MediaTypes.TV.value
            and str(metadata.get("media_id")) == self.target_media_id
            and self._matches_series_ids(metadata.get("provider_external_ids", {}))
        ):
            for number in self.season_numbers:
                season = metadata.get(f"season/{number}")
                if (
                    not isinstance(season, dict)
                    or type(season.get("season_number")) is not int
                    or season["season_number"] != number
                    or season.get("source", self.target_source) != self.target_source
                    or season.get("media_type", "season") != "season"
                    or season.get("order_key", "default") != "default"
                    or season.get("edition", "default") != "default"
                    or not isinstance(season.get("episodes"), list)
                ):
                    return _SEASONS
                native_ids = {
                    str(season[field])
                    for field in ("provider_season_id", "id")
                    if season.get(field)
                }
                if native_ids != {self.target_season_ids[number]}:
                    return _SEASONS
                rows = defaultdict(list)
                for episode in season["episodes"]:
                    if (
                        not isinstance(episode, dict)
                        or type(episode.get("episode_number")) is not int
                    ):
                        return _EPISODES
                    native_ids = {
                        str(episode[field])
                        for field in ("provider_episode_id", "id")
                        if episode.get(field)
                    }
                    if len(native_ids) != 1:
                        return _EPISODES
                    rows[episode["episode_number"]].extend(native_ids)
                expected = {
                    n: [native] for n, native in self.target_listing_ids[number].items()
                }
                if rows != expected:
                    return _EPISODES
            return ""
        return "The destination did not return the selected TV show."


def verify_tmdb_tvdb_series_pair(
    tmdb_id: str, expected_tvdb_id: str = ""
) -> str | None:
    """Confirm a TMDB/TVDB series match with both official catalogs."""
    if not tmdb_id:
        return None
    try:
        with metadata_utils.read_only_provider_counts():
            tvdb_id = tmdb.verified_tvdb_series_id(tmdb_id)
            if (
                not tvdb_id
                or (expected_tvdb_id and tvdb_id != expected_tvdb_id)
                or not tvdb.series_accepts_tmdb_id(tvdb_id, tmdb_id)
            ):
                return None
    except (services.ProviderAPIError, requests.RequestException, ValueError):
        return None
    return tvdb_id


def ensure_switch_target_item(
    source_item: Item, decision: SwitchDecision, metadata: dict
) -> Item:
    """Resolve or create the destination TV show Item for an approved switch."""
    target, _ = Item.objects.get_or_create(
        source=decision.target_source,
        media_id=decision.target_media_id,
        media_type=MediaTypes.TV.value,
        library_media_type=source_item.library_media_type,
        season_number=None,
        episode_number=None,
        defaults={
            **Item.title_fields_from_metadata(
                metadata, fallback_title=source_item.title
            ),
            "image": metadata.get("image") or source_item.image,
            "provider_external_ids": {
                f"{decision.source}_id": decision.source_media_id,
                f"{decision.target_source}_id": decision.target_media_id,
            },
        },
    )
    return target


def _owned_rows(item_ids, source_ids, destinations, owners, tracked_pairs):
    """Collect the exact owner-scoped relations the transfer executor can move."""
    from app.services.library_migration import (
        owned_item_relations,
        switch_moves_relation,
    )

    sections = []
    for model, owner_filter in owned_item_relations(owners[0]):
        (owner_field,) = owner_filter
        qs = model._base_manager.filter(
            item_id__in=item_ids,
            **{f"{owner_field}__in": owners},
        )
        if not switch_moves_relation(model):
            if model._meta.label_lower in {
                "app.progresschange",
                "app.watchstatechange",
                "lists.listactivity",
            }:
                continue
            if qs.exists():
                return (
                    sections,
                    "The library contains source-specific data that needs its original provider.",
                )
            continue
        # Only a shared unique key would force a write to replace a saved row.
        keys = [
            tuple(name for name in constraint.fields if name != "item")
            for constraint in model._meta.constraints
            if "item" in getattr(constraint, "fields", ())
        ]
        fields = {name for key in keys for name in key} | {
            field.attname for field in model._meta.concrete_fields
        }
        rows = list(
            qs.order_by("pk").values("pk", owner_field, *sorted(fields - {owner_field}))
        )
        if any(
            row["item_id"] in source_ids
            and (row[owner_field], row["item_id"]) not in tracked_pairs
            for row in rows
        ):
            return sections, "A saved record has no tracking parent for this viewer."
        if model._meta.label_lower == "app.watchstate" and any(
            row["conflicted"] for row in rows
        ):
            return (
                sections,
                "An unresolved watched-state conflict needs its original provider.",
            )
        for key in keys:
            existing = {(row["item_id"], tuple(row[f] for f in key)) for row in rows}
            if any(
                (destinations.get(item_id), identity) in existing
                for item_id, identity in existing
            ):
                return sections, _DUPLICATE
        if rows:
            sections.append((model._meta.label_lower, rows))
    return sections, ""


def _episode_details_missing(source, target, coord, target_season, native_id=None):
    native, _ = source.identity(coord, native_id)
    if not native:
        return False
    forward, conflict = source.foreign_id("episode", native, target.provider)
    if conflict or forward or target.claimants.get(("episode", source.provider, native)):
        return False
    target_coord = (target_season, coord[1])
    return coord not in source.detail_responses or (
        target.identity(target_coord)[0] is not None
        and target_coord not in target.detail_responses
    )


def _child_destinations(decision, items, trackers, seasons, episodes, other_items):
    """Verify the hierarchy the writer will retain and build its native destinations."""
    addresses = defaultdict(dict)
    item_by_pk = {row.pk: row for row in items}
    source_id = decision.source_item_id
    source_trackers = {
        row["id"]: row["user_id"] for row in trackers if row["item_id"] == source_id
    }
    source_seasons = {}
    for item in items:
        coord = (item.season_number, item.episode_number)
        if (
            item.season_number is None
            or (item.media_type == "episode") != (item.episode_number is not None)
            or item.library_media_type not in {item.media_type, "tv"}
            or coord in addresses[item.source]
        ):
            raise _HoldSwitchError(_DUPLICATE, decision)
        addresses[item.source][coord] = item.pk
    for row in seasons:
        parent = row["related_tv_id"]
        old = item_by_pk.get(row["item_id"])
        if (
            not old
            or old.media_type != "season"
            or old.source != decision.source
            or parent not in source_trackers
            or row["user_id"] != source_trackers[parent]
            or row["order_archived"]
        ):
            raise _HoldSwitchError(
                _ORDER if row["order_archived"] else _DUPLICATE, decision
            )
        source_seasons[row["id"]] = old.season_number
    for row in episodes:
        old = item_by_pk.get(row["item_id"])
        if (
            not old
            or old.media_type != "episode"
            or old.source != decision.source
            or source_seasons.get(row["related_season_id"]) != old.season_number
            or row["order_archived"]
        ):
            raise _HoldSwitchError(
                _ORDER if row["order_archived"] else _DUPLICATE, decision
            )
    source_addresses = addresses[decision.source]
    target_addresses = addresses[decision.target_source]
    if any((season, None) not in source_addresses for season, _ in source_addresses):
        raise _HoldSwitchError(_SEASONS, decision)
    if any((season, None) not in target_addresses for season, _ in target_addresses):
        raise _HoldSwitchError(_SEASONS, decision)
    if ItemProviderLink.objects.filter(item_id__in=item_by_pk).exists():
        reason = "A child has provider-specific links that need review."
        raise _HoldSwitchError(reason, decision)
    source_coords = tuple(
        sorted(coord for coord in source_addresses if coord[1] is not None)
    )
    season_numbers = tuple(sorted({coord[0] for coord in source_addresses}))
    decision = replace(
        decision, evidence_seasons=season_numbers, evidence_episodes=source_coords
    )
    if not source_addresses:
        unattached = set(target_addresses.values()) - other_items
        return replace(decision, reason=_SEASONS if unattached else ""), {}, []
    source = EpisodeCatalogue(
        decision.source, decision.source_media_id, decision.target_source
    )
    target = EpisodeCatalogue(
        decision.target_source, decision.target_media_id, decision.source
    )
    season_map, season_ids, episode_map, episode_ids, destinations = {}, {}, {}, {}, {}
    for number in season_numbers:
        dest = match_season(source, target, number)
        if dest is None:
            native, _ = source.identity((number, None))
            forward, conflict = source.foreign_id("season", native, target.provider)
            if native and not conflict and not forward and not target.claimants.get(("season", source.provider, native)):
                decision = replace(decision, episode_details_missing=any(
                    _episode_details_missing(source, target, coord, number)
                    for coord in source.members.get(number, ())
                ))
            raise _HoldSwitchError(_SEASONS, decision)
        if dest in season_ids:
            raise _HoldSwitchError(_SEASONS, decision)
        season_map[number] = dest
        season_ids[dest] = target.identity((dest, None))[0]
        destinations[source_addresses[number, None]] = target_addresses.get(
            (dest, None)
        )
    listing_ids = {}
    for dest in season_ids:
        listing_ids[dest] = {}
        for coord in target.members.get(dest, ()):
            native_id, _ = target.identity(coord)
            if not native_id:
                raise _HoldSwitchError(_EPISODES, decision)
            listing_ids[dest][coord[1]] = native_id
    for coord in source_coords:
        source_pk = source_addresses[coord]
        native_id = item_by_pk[source_pk].provider_episode_id
        pair = match_episode(source, target, *coord, native_id) if native_id else None
        if pair is None:
            dest = season_map[coord[0]]
            missing = bool(native_id) and _episode_details_missing(source, target, coord, dest, native_id)
            raise _HoldSwitchError(_EPISODES, replace(
                decision, target_seasons=season_map, season_numbers=tuple(sorted(season_ids)),
                episode_details_missing=missing,
            ))
        if pair[0] != season_map[coord[0]]:
            raise _HoldSwitchError(_EPISODES, decision)
        dest_coord = pair[:2]
        dest_pk = target_addresses.get(dest_coord)
        if dest_pk and item_by_pk[dest_pk].provider_episode_id != pair[2]:
            raise _HoldSwitchError(_EPISODES, decision)
        episode_map[coord] = dest_coord
        episode_ids[coord] = pair[2]
        destinations[source_pk] = dest_pk
    if set(target_addresses.values()) - set(destinations.values()) - other_items:
        raise _HoldSwitchError(_EPISODES, decision)
    for row in [*seasons, *episodes]:
        origin = row["provider_switch_origin_id"]
        if origin and origin not in (row["item_id"], destinations[row["item_id"]]):
            raise _HoldSwitchError(_PARENT, decision)
    return (
        replace(
            decision,
            target_seasons=season_map,
            target_season_ids=season_ids,
            target_episode_coords=episode_map,
            target_episode_ids=episode_ids,
            target_listing_ids=listing_ids,
            season_numbers=tuple(sorted(season_ids)),
        ),
        destinations,
        [source.revisions, target.revisions],
    )


def _inventory(decision):
    """Collect both physical addresses plus children reached through trackers or orders."""
    pair = Q(source=decision.source, media_id=decision.source_media_id) | Q(
        source=decision.target_source, media_id=decision.target_media_id
    )
    regular = Item.objects.filter(pair).exclude(
        library_media_type=MediaTypes.ANIME.value
    )
    shows = list(
        regular.filter(media_type=MediaTypes.TV.value)
        .order_by("pk")
        .values(
            "pk",
            "source",
            "media_id",
            "library_media_type",
            "provider_external_ids",
            "metadata_refreshed_at",
            "metadata_migration_pinned_at",
        ),
    )
    source_shows = [row for row in shows if row["source"] == decision.source]
    target_shows = [row for row in shows if row["source"] == decision.target_source]
    if (
        len(source_shows) != 1
        or source_shows[0]["pk"] != decision.source_item_id
        or len(target_shows) > 1
        or any(row["library_media_type"] != MediaTypes.TV.value for row in shows)
    ):
        return replace(decision, reason=_STALE)

    show_ids = [row["pk"] for row in shows]
    expected_ids = {
        decision.source: decision.source_media_id,
        decision.target_source: decision.target_media_id,
    }
    if any(
        not decision._matches_series_ids(show["provider_external_ids"])
        for show in shows
    ):
        return replace(decision, reason=_PARENT)
    links = list(
        ItemProviderLink.objects.filter(
            Q(item_id__in=show_ids)
            | Q(
                provider=decision.source,
                provider_media_id=decision.source_media_id,
                provider_media_type=MediaTypes.TV.value,
            )
            | Q(
                provider=decision.target_source,
                provider_media_id=decision.target_media_id,
                provider_media_type=MediaTypes.TV.value,
            ),
        )
        .order_by("pk")
        .values(
            "pk",
            "item_id",
            "provider",
            "provider_media_type",
            "provider_media_id",
            "season_number",
            "episode_offset",
            "metadata",
            "updated_at",
        ),
    )
    for link in links:
        provider = link["provider"]
        if provider in expected_ids and (
            link["provider_media_type"] != MediaTypes.TV.value
            or link["provider_media_id"] != expected_ids[provider]
            or link["item_id"] not in show_ids
            or link["season_number"] is not None
            or link["episode_offset"] not in (None, 0)
        ):
            return replace(decision, reason=_PARENT)

    orders = list(
        EpisodeOrder.objects.filter(
            Q(show_id__in=show_ids)
            | Q(provider=decision.source, series_id=decision.source_media_id)
            | Q(provider=decision.target_source, series_id=decision.target_media_id),
        )
        .order_by("pk")
        .values_list("pk", "show_id", "provider", "series_id", "key", "revision"),
    )
    order_ids = [row[0] for row in orders]
    items = [
        _ChildItem(*row)
        for row in Item.objects.filter(
            Q(pk__in=regular.values("pk"))
            | Q(episode_order_id__in=order_ids)
            | Q(media_id__in=[f"order_{pk}" for pk in order_ids]),
            media_type__in=[MediaTypes.SEASON.value, MediaTypes.EPISODE.value],
        )
        .order_by("pk")
        .values_list(
            "pk",
            "media_type",
            "season_number",
            "episode_number",
            "episode_order_id",
            "provider_episode_id",
            "source",
            "library_media_type",
            "provider_external_ids",
        )
    ]
    child_ids = [row.pk for row in items]
    source_ids = {
        decision.source_item_id,
        *(row.pk for row in items if row.source == decision.source),
    }
    tvs = TV.objects.filter(item_id__in=show_ids)
    seasons = Season.all_objects.filter(
        Q(related_tv__item_id__in=show_ids) | Q(item_id__in=child_ids)
    )
    episodes = Episode.ratings.filter(
        Q(related_season__in=seasons) | Q(item_id__in=child_ids)
    )
    journals = EpisodeOrderChange.objects.filter(
        Q(tv__in=tvs) | Q(order_id__in=order_ids)
    )
    if decision.user_id is not None:
        tvs = tvs.filter(user_id=decision.user_id)
    elif decision.tracking_owner_ids is not None:
        tvs = tvs.filter(user_id__in=decision.tracking_owner_ids)
    trackers = list(tvs.order_by("pk").values())
    owners = [
        row["user_id"] for row in trackers if row["item_id"] == decision.source_item_id
    ]
    if not owners:
        return replace(decision, reason="The source show is no longer tracked.")
    if len(set(owners)) != len(owners) or any(
        row["item_id"] != decision.source_item_id and row["user_id"] in owners
        for row in trackers
    ):
        return replace(decision, reason=_DUPLICATE)
    journals = journals.filter(Q(user_id__in=owners) | Q(tv__user_id__in=owners))
    owner_seasons = Q(user_id__in=owners) | Q(related_tv__user_id__in=owners)
    owner_episodes = Q(related_season__user_id__in=owners) | Q(
        related_season__related_tv__user_id__in=owners
    )
    other_items = set(seasons.exclude(owner_seasons).values_list("item_id", flat=True))
    other_items.update(
        episodes.exclude(owner_episodes).values_list("item_id", flat=True)
    )
    seasons = seasons.filter(owner_seasons)
    episodes = episodes.filter(owner_episodes)
    season_rows = list(seasons.order_by("pk").values())
    episode_rows = list(episodes.order_by("pk").values())
    other_items.difference_update(
        row["item_id"] for row in [*season_rows, *episode_rows]
    )
    # Keep physical destinations so a different owner cannot hide a collision.
    items = [
        row
        for row in items
        if row.pk not in other_items
        or (
            row.source == decision.target_source
            and (decision.tracking_owner_ids is None or row.episode_order_id is None)
        )
    ]
    if (
        any(row["active_episode_order_id"] for row in trackers)
        or any(row.episode_order_id for row in items)
        or journals.exists()
    ):
        return replace(decision, reason=_ORDER)
    if any(
        row["provider_switch_origin_id"] is not None
        and row["provider_switch_origin_id"] not in show_ids
        for row in trackers
    ):
        return replace(decision, reason=_PARENT)
    try:
        decision, destinations, evidence = _child_destinations(
            decision, items, trackers, season_rows, episode_rows, other_items
        )
    except _HoldSwitchError as held:
        return replace(held.decision or decision, reason=held.reason)
    if decision.reason:
        return decision
    destinations[decision.source_item_id] = (
        target_shows[0]["pk"] if target_shows else None
    )
    season_owners = {row["id"]: row["user_id"] for row in season_rows}
    tracked_pairs = {
        (row["user_id"], row["item_id"]) for row in [*trackers, *season_rows]
    }
    tracked_pairs.update(
        (season_owners[row["related_season_id"]], row["item_id"])
        for row in episode_rows
    )
    owned_rows, reason = _owned_rows(
        [*show_ids, *child_ids], source_ids, destinations, owners, tracked_pairs
    )
    if reason:
        return replace(decision, reason=reason)
    # Keep the original inventory keys for already-issued switch previews.
    revision = canonical_digest(
        [
            shows,
            links,
            orders,
            [dict(row, pk=row["id"]) for row in trackers],
            owned_rows,
            items,
            [dict(row, pk=row["id"]) for row in season_rows],
            episode_rows,
            evidence,
        ],
        cls=DjangoJSONEncoder,
    )
    return replace(decision, revision=revision)


def _switch_pair_matches(decision, before, after):
    if (
        before.source != decision.source
        or after.source != decision.target_source
        or (before.media_id, after.media_id)
        != (decision.source_media_id, decision.target_media_id)
    ):
        return False
    if (
        before.media_type != after.media_type
        or before.episode_order_id
        or after.episode_order_id
    ):
        return False
    if before.media_type == "tv":
        return (
            before.pk == decision.source_item_id
            and before.library_media_type == after.library_media_type == "tv"
        )
    supported_buckets = {"tv", before.media_type}
    if (
        before.library_media_type not in supported_buckets
        or after.library_media_type not in supported_buckets
    ):
        return False
    if before.media_type == "season":
        return after.season_number == decision.target_seasons.get(before.season_number)
    key = before.season_number, before.episode_number
    return (
        before.media_type == "episode"
        and (after.season_number, after.episode_number)
        == decision.target_episode_coords.get(key)
        and bool(after.provider_episode_id)
        and (after.provider_episode_id == decision.target_episode_ids.get(key))
    )


def _switch_owners(decision):
    if decision.user_id is not None:
        return {decision.user_id}
    return set(
        TV.objects.filter(
            Q(item_id=decision.source_item_id)
            | Q(provider_switch_origin_id=decision.source_item_id)
        ).values_list("user_id", flat=True)
    )


def switch_relationships_allowed(decision):
    """Check a proposed provider switch against catalog separations without writing."""
    if decision.reason or not decision.revision:
        return False
    lookup = Q(
        item__source=decision.source, item__media_id=decision.source_media_id
    ) | Q(item__source=decision.target_source, item__media_id=decision.target_media_id)
    rows = (
        FloppyIdentity.objects.filter(lookup, has_relationships=True)
        .exclude(item__library_media_type="anime")
        .select_related("item")
        .only(
            "id",
            "has_relationships",
            "item",
            "item__source",
            "item__media_id",
            "item__media_type",
            "item__season_number",
            "item__episode_number",
            "item__library_media_type",
            "item__episode_order_id",
            "item__provider_episode_id",
        )
    )
    source, target = [], {}
    for row in rows:
        physical = row.item
        if physical.source == decision.source:
            source.append(row)
        else:
            target[
                physical.media_type,
                physical.season_number,
                physical.episode_number,
            ] = row
    if not source or not target:
        return True
    owners = _switch_owners(decision)
    for row in source:
        item = row.item
        if item.media_type == "tv":
            coord = (None, None)
        elif item.media_type == "season":
            coord = (decision.target_seasons.get(item.season_number), None)
        else:
            coord = decision.target_episode_coords.get(
                (item.season_number, item.episode_number)
            )
        if (
            coord
            and (peer := target.get((item.media_type, *coord)))
            and link_vetoed(row, peer, owners)
        ):
            return False
    return True


def record_verified_switch(decision, pairs):
    """Record an already rechecked switch inside its inventory transaction, or veto all pairs."""
    require_atomic(
        "Verified provider switch links require the locked inventory transaction."
    )
    if (
        decision.reason
        or not decision.revision
        or {decision.source, decision.target_source} != {"tmdb", "tvdb"}
    ):
        return False
    pairs = list(pairs)
    if not any(before.pk == decision.source_item_id for before, _ in pairs) or not all(
        _switch_pair_matches(decision, before, after) for before, after in pairs
    ):
        return False
    owners = _switch_owners(decision)
    evidence = {
        "series": {
            decision.source: decision.source_media_id,
            decision.target_source: decision.target_media_id,
        },
        "revision": decision.revision,
    }
    return apply_verified_links(
        pairs,
        shared=decision.user_id is None,
        verified_owner=decision.user_id,
        owners=owners,
        evidence=evidence,
    )


def prepare_switch(
    source_item, target_source, target_media_id=None, *, user_id=None,
    tracking_owner_ids: tuple[int, ...] | None = None,
):
    """Verify the series through the official TMDB assertion, then inspect local state."""
    decision = SwitchDecision(
        source_item.pk,
        source_item.source,
        source_item.media_id,
        target_source,
        str(target_media_id or ""),
        user_id,
        tracking_owner_ids=tracking_owner_ids,
    )
    if (
        {source_item.source, target_source} != {Sources.TMDB.value, Sources.TVDB.value}
        or source_item.media_type != MediaTypes.TV.value
        or source_item.library_media_type != MediaTypes.TV.value
    ):
        return replace(decision, reason=_PARENT)

    forward = source_item.source == Sources.TMDB.value
    tmdb_id = decision.source_media_id if forward else decision.target_media_id
    expected = decision.target_media_id if forward else decision.source_media_id
    tvdb_id = verify_tmdb_tvdb_series_pair(tmdb_id, expected)
    if not tvdb_id:
        return replace(decision, reason=_PARENT)
    if forward:
        decision = replace(decision, target_media_id=tvdb_id)
    decision = _inventory(decision)
    if not decision.reason and not switch_relationships_allowed(decision):
        return replace(decision, reason=SEPARATED_CATALOGS)
    return decision


def recheck_switch(decision):
    """Compare local rows and evidence under the writer's transaction barrier."""
    if decision.reason:
        return decision.reason
    current = _inventory(
        SwitchDecision(
            decision.source_item_id,
            decision.source,
            decision.source_media_id,
            decision.target_source,
            decision.target_media_id,
            decision.user_id,
            tracking_owner_ids=decision.tracking_owner_ids,
        )
    )
    if not decision.revision or current != decision:
        return _STALE
    return ""


@dataclass(slots=True)
class TvMigrationResult:
    """A completed move, an eligible preview, or the reason for holding it."""

    migrated: bool
    reason: str = ""
    target_media_id: str | None = None


def _refresh_shared_switch(user_ids, target_item_id):
    from events.tasks import reload_calendar

    for user_id in user_ids:
        cache_utils.clear_library_view_caches(
            user_id, media_types=(MediaTypes.EPISODE.value,)
        )
        history_cache.invalidate_history_cache(user_id, force=True)
        statistics_cache.invalidate_all_statistics_days(
            user_id, reason="tv_provider_migration"
        )
    reload_calendar.apply_async(kwargs={"item_ids": [target_item_id]}, countdown=3)


def missing_episode_manifests(decision):
    """Check for absent evidence without treating a current contradiction as missing."""
    if decision.reason not in {_SEASONS, _EPISODES} or not decision.evidence_seasons:
        return False
    if decision.episode_details_missing:
        return True
    listings = {}
    for provider, media_id in (
        (decision.source, decision.source_media_id),
        (decision.target_source, decision.target_media_id),
    ):
        listings[provider] = set(
            provider_manifests(provider, media_id)
            .filter(issuer=f"{provider}_season_listing", order_key__in=("", "default"), edition__in=("", "default"))
            .values_list("season_number", flat=True)
        )
    affected = set(decision.evidence_seasons)
    if not affected.issubset(listings[decision.source]):
        return True
    if decision.target_seasons:
        return not set(decision.target_seasons.values()).issubset(listings[decision.target_source])
    return not affected.issubset(listings[decision.target_source])


def _collect_tvdb_source_evidence(decision):
    source_id, target_id = decision.source_media_id, decision.target_media_id
    seasons = decision.evidence_seasons
    source = tvdb.tv_with_seasons(source_id, seasons, refresh_evidence=True)
    target_seasons = tmdb.tv(target_id).get("related", {}).get("seasons", ())
    numbers = sorted({row["season_number"] for row in target_seasons} | set(seasons))
    target = tmdb.tv_with_seasons(target_id, numbers, refresh_evidence=True)
    episode_locations = defaultdict(set)
    season_locations = defaultdict(set)
    for number in numbers:
        listing = target.get(f"season/{number}") or {}
        tvdb_season_id = (listing.get("season_ids") or {}).get("tvdb")
        if tvdb_season_id:
            season_locations[str(tvdb_season_id)].add(number)
        for row in listing.get("episodes", ()):
            native = row.get("provider_episode_id")
            if native and row.get("episode_number") is not None:
                episode_locations[str(native)].add((number, row["episode_number"]))

    track_coords = set(decision.evidence_episodes)
    season_fallbacks = {}
    for number in seasons:
        listing = source.get(f"season/{number}") or {}
        tvdb_season_id = (listing.get("season_ids") or {}).get("tvdb")
        if not tvdb_season_id:
            return None
        peers = season_locations[str(tvdb_season_id)]
        if len(peers) == 1:
            season_fallbacks[number] = next(iter(peers))
        elif not peers:
            track_coords.update(
                (number, row["episode_number"])
                for row in listing.get("episodes", ())
                if row.get("episode_number") is not None
            )
    for season, episode in sorted(track_coords):
        detail = tvdb.episode(source_id, season, episode, refresh_evidence=True)
        ids = detail.get("episode_ids") or {}
        if not ids.get("tvdb"):
            return None
        if native := ids.get("tmdb"):
            candidates = episode_locations[str(native)]
            if not candidates:
                continue
        else:
            match = tmdb.find(ids["tvdb"], "tvdb_id")
            candidates = {
                (row["season_number"], row["episode_number"])
                for row in match.get("tv_episode_results", ())
                if str(row.get("show_id")) == target_id
                and row.get("season_number") is not None
                and row.get("episode_number") is not None
            }
        if len(candidates) > 1:
            return None
        coords = next(iter(candidates), (season_fallbacks.get(season, season), episode))
        try:
            tmdb.episode(target_id, *coords, refresh_evidence=True)
        except services.ProviderAPIError as error:
            if candidates or error.status_code != requests.codes.not_found:
                raise
    return target


def _collect_episode_evidence(decision):
    """Refresh official observations outside the switch transaction."""
    if decision.source == Sources.TVDB.value:
        return _collect_tvdb_source_evidence(decision)
    source_id, target_id = decision.source_media_id, decision.target_media_id
    seasons = decision.evidence_seasons
    source = tmdb.tv_with_seasons(source_id, seasons, refresh_evidence=True)
    loaded_seasons = set(seasons) | set(decision.season_numbers)
    target = tvdb.tv_with_seasons(
        target_id, sorted(loaded_seasons), refresh_evidence=True
    )
    affected = set(decision.evidence_episodes)
    locations = {}
    for number in seasons:
        source_listing = source.get(f"season/{number}") or {}
        season_ids = source_listing.get("season_ids") or {}
        if not season_ids.get("tmdb"):
            return None
        if not season_ids.get("tvdb"):
            # Without a provider's season cross-reference, verification needs
            # the complete episode membership of both seasons.
            affected.update(
                (number, row["episode_number"])
                for row in source_listing.get("episodes", ())
                if row.get("episode_number") is not None
            )
    for number in loaded_seasons:
        for row in (target.get(f"season/{number}") or {}).get("episodes", ()):
            native_id = row.get("provider_episode_id")
            if native_id and row.get("episode_number") is not None:
                locations.setdefault(str(native_id), []).append(
                    (number, row["episode_number"])
                )

    next_progress = monotonic() + 30
    for count, (season, episode) in enumerate(sorted(affected)):
        if monotonic() >= next_progress:
            progress(
                "tv_switch_episode_check processed=%d total=%d", count, len(affected)
            )
            next_progress = monotonic() + 30
        detail = tmdb.episode(source_id, season, episode, refresh_evidence=True)
        ids = detail.get("episode_ids") or {}
        if not ids.get("tmdb"):
            return None
        target_native = ids.get("tvdb")
        target_coords = (season, episode)
        if target_native:
            candidates = locations.get(str(target_native), [])
            if len(candidates) > 1:
                return None
            if candidates:
                target_coords = candidates[0]
            else:
                address = tvdb.episode_by_id(target_native, refresh_evidence=True) or {}
                if str(address.get("series_id")) != target_id:
                    return None
                target_coords = (
                    address.get("season_number"),
                    address.get("episode_number"),
                )
                if None in target_coords:
                    return None
                if target_coords[0] not in loaded_seasons:
                    more = tvdb.tv_with_seasons(
                        target_id, [target_coords[0]], refresh_evidence=True
                    )
                    loaded_seasons.add(target_coords[0])
                    key = f"season/{target_coords[0]}"
                    target[key] = more.get(key)
        # This coordinate selects a candidate response. The common decision
        # checks the native IDs, issuer, parent and order before moving a row.
        target_detail = tvdb.episode(target_id, *target_coords, refresh_evidence=True)
        if not (target_detail.get("episode_ids") or {}).get("tvdb"):
            return None
    return target


def migrate_tv_item_to_tvdb(
    item: Item,
    *,
    dry_run: bool = False,
    existing_only: bool = False,
    require_auto_move: bool = False,
) -> TvMigrationResult:
    """Apply a verified shared switch to the eligible owners' tracking."""
    from app.services.library_migration import (
        LibraryMigrationError,
        transfer_tv_tracking,
    )

    if item.source != Sources.TMDB.value or item.media_type != MediaTypes.TV.value:
        return TvMigrationResult(False, "not a TMDB TV item")
    if item.library_media_type == MediaTypes.ANIME.value:
        return TvMigrationResult(False, "grouped anime item, skipped")
    if not tvdb.enabled():
        return TvMigrationResult(False, "TVDB not configured")
    eligible_owners = None
    owner_ids = None
    if require_auto_move:
        eligible_owners = (
            get_user_model()
            .objects.filter(
                tv__item=item,
                tv_metadata_source_default=Sources.TVDB.value,
                tv_auto_move_to_default_provider=True,
            )
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        owner_ids = tuple(eligible_owners)
        if not owner_ids:
            return TvMigrationResult(
                False, "No viewer still requests an automatic move to TVDB."
            )
    decision = prepare_switch(
        item, Sources.TVDB.value, tracking_owner_ids=owner_ids,
    )
    target_id = decision.target_media_id
    metadata = None
    if require_auto_move and decision.evidence_seasons:
        try:
            metadata = _collect_episode_evidence(decision)
        except (services.ProviderAPIError, requests.RequestException, ValueError):
            return TvMigrationResult(
                False,
                "The episode providers could not be reached; nothing was changed.",
                target_id,
            )
        if metadata is None:
            return TvMigrationResult(
                False,
                "The providers could not verify every affected episode.",
                target_id,
            )
        decision = prepare_switch(
            item, Sources.TVDB.value, target_id, tracking_owner_ids=owner_ids,
        )
    if decision.reason:
        return TvMigrationResult(False, decision.reason, target_id)
    address = {
        "source": Sources.TVDB.value,
        "media_id": target_id,
        "media_type": MediaTypes.TV.value,
        "library_media_type": item.library_media_type,
        "season_number": None,
        "episode_number": None,
    }
    if existing_only and not Item.objects.filter(**address).exists():
        return TvMigrationResult(False, "No duplicate TVDB show exists.", target_id)
    try:
        if metadata is None:
            with metadata_utils.read_only_provider_counts():
                metadata = tvdb.tv_with_seasons(target_id, decision.season_numbers)
        else:
            missing = [
                number
                for number in decision.season_numbers
                if f"season/{number}" not in metadata
            ]
            if missing:
                metadata.update(
                    tvdb.tv_with_seasons(target_id, missing, refresh_evidence=True)
                )
    except (services.ProviderAPIError, requests.RequestException, ValueError):
        return TvMigrationResult(
            False,
            f"{Sources.TVDB.label} could not be reached; nothing was changed.",
            target_id,
        )
    if reason := decision.validate_target_metadata(metadata):
        return TvMigrationResult(False, reason, target_id)
    target_seasons = {
        number: metadata.get(f"season/{number}") for number in decision.season_numbers
    }
    if any(not season for season in target_seasons.values()):
        return TvMigrationResult(
            False,
            "A tracked season has no verified destination; nothing was changed.",
            target_id,
        )
    if dry_run:
        return TvMigrationResult(False, target_media_id=target_id)

    try:
        with transaction.atomic(), suppress_media_change_side_effects():
            lock_identity_graph()
            lock_switch_inventory()
            trackers = (
                TV.objects.filter(item=item).select_related("user").order_by("pk")
            )
            if eligible_owners is not None:
                current_owners = tuple(
                    eligible_owners.select_for_update(of=("self",), nowait=True)
                )
                if not current_owners:
                    return TvMigrationResult(
                        False,
                        "No viewer still requests an automatic move to TVDB.",
                        target_id,
                    )
                if current_owners != owner_ids:
                    return TvMigrationResult(False, _STALE, target_id)
                trackers = trackers.filter(user_id__in=owner_ids)
            if reason := recheck_switch(decision):
                return TvMigrationResult(False, reason, target_id)
            if existing_only:
                target = Item.objects.filter(**address).first()
                if target is None:
                    return TvMigrationResult(
                        False, "No duplicate TVDB show exists.", target_id
                    )
            else:
                target = ensure_switch_target_item(item, decision, metadata)
            trackers = list(trackers)
            for tracker in trackers:
                transfer_tv_tracking(
                    tracker.user,
                    item,
                    target,
                    target_seasons=target_seasons,
                    decision=decision,
                )
            user_ids = tuple(tracker.user_id for tracker in trackers)
            transaction.on_commit(
                lambda: _refresh_shared_switch(user_ids, target.pk), robust=True
            )
    except LibraryMigrationError as error:
        return TvMigrationResult(False, str(error), target_id)
    except OperationalError as error:
        if not is_contention_error(error):
            raise
        return TvMigrationResult(
            False, "Another write is in progress. Retry the move.", target_id
        )
    return TvMigrationResult(True, target_media_id=target_id)
