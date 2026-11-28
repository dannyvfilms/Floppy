"""Match native identities asserted by the current, parent-scoped provider catalogs."""

from collections import defaultdict
from itertools import batched

from django.db.models import Prefetch, Q

from app.models import EpisodeEvidence, Item
from app.services.episode_evidence import (
    peer_provider,
    provider_manifests,
    verified_external_peer_id,
)


def _only(values):
    return next(iter(values)) if len(values) == 1 else None


class EpisodeCatalogue:
    """Index one provider's standard edition and order without making network requests."""

    def __init__(self, provider, series_id, peer_provider, *, manifests=None):
        """Load official responses once and retain distinct native and foreign claims."""
        self.provider = provider
        self.series_id = str(series_id)
        self.peer_provider = peer_provider
        self.listed = defaultdict(set)
        self.addresses = defaultdict(set)
        self.ids_at = defaultdict(set)
        self.claims = defaultdict(set)
        self.claimants = defaultdict(set)
        self.members = defaultdict(set)
        self.listed_seasons = set()
        self.detail_responses = set()
        self.invalid = set()
        self.revisions = []
        if manifests is None:
            manifests = provider_manifests(provider, self.series_id).prefetch_related(
                "observations"
            )
        for manifest in manifests:
            if manifest.order_key not in {"", "default"} or manifest.edition not in {
                "",
                "default",
            }:
                continue
            self.revisions.append((manifest.pk, manifest.revision, manifest.valid))
            season = manifest.season_number
            scope, _, number = manifest.subject.partition(":")
            if scope == "episode" and number.isdecimal():
                self.detail_responses.add((season, int(number)))
            if not manifest.valid:
                self.invalid.add(
                    (
                        season,
                        int(number)
                        if scope == "episode" and number.isdecimal()
                        else None,
                    )
                )
                continue
            listing = manifest.issuer == f"{provider}_season_listing"
            if listing:
                self.listed_seasons.add(season)
            for row in manifest.observations.all():
                coord = (season, row.episode_number)
                native_id = row.native_id
                self.ids_at[coord].add(native_id)
                self.addresses[(row.entity_type, native_id)].add(coord)
                if listing:
                    self.listed[coord].add(native_id)
                    if row.entity_type == "episode":
                        self.members[season].add(coord)
                for peer, foreign_id in row.cross_ids.items():
                    self.claims[row.entity_type, native_id, peer].add(foreign_id)
                    self.claimants[row.entity_type, peer, foreign_id].add(native_id)
        self.revisions.sort()

    def identity(self, coord, native_id=None, *, require_listing=True):
        """Resolve a unique, current native record; distinguish missing from conflicting."""
        season, episode = coord
        if (season, None) in self.invalid or coord in self.invalid:
            return None, True
        values = self.ids_at.get(coord, set())
        if not values:
            return None, bool(native_id and season in self.listed_seasons)
        unique = _only(values)
        entity = "season" if episode is None else "episode"
        if (
            not unique
            or (native_id and unique != str(native_id))
            or len(self.addresses[entity, unique]) != 1
            or self.claims.get((entity, unique, self.provider), {unique}) != {unique}
        ):
            return None, True
        if season in self.listed_seasons and self.listed.get(coord) != {unique}:
            return None, True
        if require_listing and self.listed.get(coord) != {unique}:
            return None, False
        return unique, False

    def foreign_id(self, entity, native_id, peer):
        """Read only a unique, injective official reference of the same entity type."""
        values = self.claims.get((entity, native_id, peer), set())
        if not values:
            return None, False
        value = _only(values)
        if not value or self.claimants[entity, peer, value] != {native_id}:
            return None, True
        return value, False


def _match(source, target, coord, native_id=None):
    native_id, _ = source.identity(coord, native_id)
    if not native_id:
        return None
    entity = "season" if coord[1] is None else "episode"
    forward, conflict = source.foreign_id(entity, native_id, target.provider)
    reverse = target.claimants.get((entity, source.provider, native_id), set())
    if conflict or len(reverse) > 1 or (forward and reverse and reverse != {forward}):
        return None
    target_id = forward or _only(reverse)
    if not target_id:
        return None
    other_claimants = source.claimants.get((entity, target.provider, target_id), set())
    if other_claimants and other_claimants != {native_id}:
        return None
    address = _only(target.addresses.get((entity, target_id), set()))
    if not address or target.identity(address, target_id)[0] != target_id:
        return None
    back, conflict = target.foreign_id(entity, target_id, source.provider)
    if conflict or (back and back != native_id):
        return None
    return *address, target_id


def match_episode(source, target, season_number, episode_number, native_id=None):
    """Return the peer season, episode, and native ID only for a verified pair."""
    return _match(source, target, (season_number, episode_number), native_id)


def match_season(source, target, season_number):
    """Confirm a native season cross-reference or a complete bijection of its members."""
    source_id, _ = source.identity((season_number, None))
    if not source_id:
        return None
    if direct := _match(source, target, (season_number, None), source_id):
        return direct[0]
    if source.claims.get(
        ("season", source_id, target.provider)
    ) or target.claimants.get(("season", source.provider, source_id)):
        return None
    members = source.members.get(season_number)
    if not members:
        return None
    translated = set()
    for coord in members:
        destination = match_episode(source, target, *coord)
        if destination is None:
            return None
        translated.add(destination[:2])
    target_season = _only({season for season, _ in translated})
    if (
        target_season is None
        or target.members.get(target_season) != translated
        or len(members) != len(translated)
    ):
        return None
    target_id, _ = target.identity((target_season, None))
    if not target_id or target.claims.get(("season", target_id, source.provider)):
        return None
    return target_season


def _catalogues(addresses, *, peers=("imdb", "tvdb", "tmdb"), reported_ids=None):
    """Read requested rows and competing claims; leave unrelated episode bodies in SQL."""
    seasons = defaultdict(set)
    natives = defaultdict(set)
    for provider, series, season, episode, native in addresses:
        seasons[provider, series, season].add(episode)
        natives[provider].add(native)
    scopes = Q(pk__in=[])
    coordinates = Q(pk__in=[])
    for (provider, series, season), episodes in seasons.items():
        scopes |= Q(
            provider=provider,
            series_id=series,
            season_number=season,
            subject__in=[f"season:{season}", *(f"episode:{n}" for n in episodes)],
        )
        coordinates |= Q(
            manifest__provider=provider,
            manifest__series_id=series,
            manifest__season_number=season,
            episode_number__in=episodes,
        )
    selected = Q(pk__in=[])
    for provider, ids in natives.items():
        selected |= Q(manifest__provider=provider, native_id__in=ids)
    keys = {(provider, series) for provider, series, *_ in addresses}
    series_by_provider = defaultdict(set)
    for provider, series in keys:
        series_by_provider[provider].add(series)
    parents = Q(pk__in=[])
    for provider, series_ids in series_by_provider.items():
        parents |= Q(provider=provider, series_id__in=series_ids)
    current = provider_manifests().filter(parents)
    active = EpisodeEvidence.objects.filter(manifest__in=current, entity_type="episode")
    direct = active.filter(selected | coordinates)
    relevant = selected | coordinates | Q(native_id__in=direct.values("native_id"))
    for peer in peers:
        field = f"cross_ids__{peer}"
        relevant |= Q(
            **{f"{field}__in": direct.filter(cross_ids__has_key=peer).values(field)}
        )
        if reported_ids and reported_ids.get(peer):
            relevant |= Q(**{field: str(reported_ids[peer])})
    rows = active.filter(relevant)
    manifests = current.filter(scopes | Q(pk__in=rows.values("manifest_id")))
    groups = defaultdict(list)
    for manifest in manifests.prefetch_related(Prefetch("observations", queryset=rows)):
        groups[manifest.provider, manifest.series_id].append(manifest)
    return {
        (provider, series_id): EpisodeCatalogue(
            provider,
            series_id,
            peer_provider(provider),
            manifests=groups[provider, series_id],
        )
        for provider, series_id in keys
    }


def _item_addresses(items, *, include_blank=False):
    return {
        item.pk: (
            item.source,
            item.media_id,
            item.season_number,
            item.episode_number,
            item.provider_episode_id,
        )
        for item in items
        if item.source in {"tmdb", "tvdb"}
        and item.library_media_type in {"tv", "episode"}
        and item.season_number is not None
        and item.episode_number is not None
        and not item.episode_order_id
        and (include_blank or item.provider_episode_id)
    }


def catalogue_for_episode(
    provider,
    series_id,
    season_number,
    episode_number,
    native_id=None,
    *,
    reported_ids=None,
):
    """Read one coordinate and any official rows that could contradict its reported aliases."""
    series_id = str(series_id)
    catalogues = _catalogues(
        [(provider, series_id, season_number, episode_number, native_id)],
        reported_ids=reported_ids,
    )
    return catalogues[provider, series_id]


def _episode_imdb_ids(items):
    addresses = _item_addresses(items, include_blank=True)
    catalogues = _catalogues(addresses.values(), peers=("imdb",))
    result = {}
    for item in items:
        catalogue = catalogues.get((item.source, item.media_id))
        native, conflict = (None, False)
        if item.pk in addresses:
            native, conflict = catalogue.identity(
                (item.season_number, item.episode_number),
                item.provider_episode_id,
                require_listing=False,
            )
        result[item.pk] = (
            catalogue.foreign_id("episode", native, "imdb")
            if native and item.provider_episode_id
            else (None, conflict)
        )
    return result


def episode_imdb_ids(items):
    """Return (official IMDb ID, conflict) in bounded batches of the nightly inventory."""
    return {
        pk: value
        for batch in batched(items, 128)
        for pk, value in _episode_imdb_ids(batch).items()
    }


def _verified_episode_ids(items):
    by_item = _item_addresses(items)
    addresses = by_item.values()
    keys = {(provider, series) for provider, series, *_ in addresses}
    series_ids = defaultdict(set)
    for source, series in keys:
        series_ids[source].add(series)
    query = Q(pk__in=[])
    for source, ids in series_ids.items():
        query |= Q(source=source, media_id__in=ids)
    peers = {}
    for source, series, external in Item.objects.filter(
        query, media_type="tv", library_media_type="tv"
    ).values_list("source", "media_id", "provider_external_ids"):
        if peer_id := verified_external_peer_id(source, series, external):
            peers[source, series] = (peer_provider(source), peer_id)
    catalogues = _catalogues(addresses)
    candidates = defaultdict(lambda: (set(), set()))
    for provider, series, _season, _episode, native in addresses:
        peer = peers.get((provider, series))
        if peer:
            forward, conflict = catalogues[provider, series].foreign_id(
                "episode", native, peer[0]
            )
            if not conflict:
                if forward:
                    candidates[peer][0].add(forward)
                candidates[peer][1].add(native)
    target_query = Q(pk__in=[])
    for (provider, series), (forward, reverse) in candidates.items():
        other = "tmdb" if provider == "tvdb" else "tvdb"
        target_query |= Q(manifest__provider=provider, manifest__series_id=series) & (
            Q(native_id__in=forward) | Q(**{f"cross_ids__{other}__in": reverse})
        )
    destinations = EpisodeEvidence.objects.filter(
        target_query,
        manifest__in=provider_manifests().filter(valid=True),
        entity_type="episode",
    ).values_list(
        "manifest__provider",
        "manifest__series_id",
        "manifest__season_number",
        "episode_number",
        "native_id",
    )
    target_addresses = set(destinations)
    targets = _catalogues(target_addresses)
    # A reverse-only match can still conflict with a different source episode
    # claiming that destination. Read these claims together once its IDs are known.
    target_natives = defaultdict(set)
    for provider, series, _season, _episode, native in target_addresses:
        target_natives[provider, series].add(native)
    competing = Q(pk__in=[])
    for (provider, series), peer in peers.items():
        if natives := target_natives.get(peer):
            competing |= Q(
                manifest__provider=provider,
                manifest__series_id=series,
                **{f"cross_ids__{peer[0]}__in": natives},
            )
    claims = EpisodeEvidence.objects.filter(
        competing,
        entity_type="episode",
        manifest__in=provider_manifests().filter(
            valid=True, order_key="default", edition="default"
        ),
    ).values_list("manifest__provider", "manifest__series_id", "native_id", "cross_ids")
    for provider, series, native, cross_ids in claims:
        catalogue = catalogues[provider, series]
        peer = peers[provider, series][0]
        catalogue.claimants["episode", peer, cross_ids[peer]].add(
            native
        )
    result = {}
    for item in items:
        ids = result[item.pk] = {}
        key = (item.source, item.media_id)
        source = catalogues.get(key)
        if item.pk not in by_item:
            continue
        coord = (item.season_number, item.episode_number)
        native_id, _ = source.identity(
            coord, item.provider_episode_id, require_listing=False
        )
        if not native_id:
            continue
        ids[item.source] = native_id
        imdb, _ = source.foreign_id("episode", native_id, "imdb")
        if imdb:
            ids["imdb"] = imdb
        target = targets.get(peers.get(key))
        if target and (pair := match_episode(source, target, *coord, native_id)):
            ids[target.provider] = pair[2]
    return result


def verified_episode_ids(items):
    """Return typed official episode IDs for an entire playback or sync page."""
    return {
        pk: ids
        for batch in batched(items, 128)
        for pk, ids in _verified_episode_ids(batch).items()
    }
