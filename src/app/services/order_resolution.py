"""Explicit boundaries between provider coordinates and a user's episode order."""

# Messages are user-facing resolution details and remain beside their failure
# branch for clear integration diagnostics.
# ruff: noqa: EM101, TRY003

from django.db.models import Q

from app.models import TV, EpisodeOrder, Item, MediaTypes


class OrderResolutionError(ValueError):
    """An episode cannot be identified safely in the selected tracking order."""


def order_from_media_id(media_id, source=None):
    """Resolve an internal order identity without ever sending it to a provider."""
    value = str(media_id)
    if not value.startswith("order_"):
        return None
    suffix = value.removeprefix("order_")
    if not suffix.isdecimal():
        raise OrderResolutionError("Invalid episode order identity.")
    query = EpisodeOrder.objects.select_related("show").filter(pk=int(suffix))
    if source is not None:
        query = query.filter(provider=source)
    order = query.first()
    if order is None:
        raise OrderResolutionError("Episode order is unavailable.")
    return order


def active_order(user, media_id, source):
    """Return a personal order only for a positively identified tracked show."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    order = order_from_media_id(media_id, source)
    if order is not None:
        return order if TV.objects.filter(user=user, active_episode_order=order).exists() else None
    # Two index-driven lookups instead of one OR across the user's whole
    # library: the OR defeats the item index, so SQLite scans every tracked
    # show of the user.
    by_item = TV.objects.filter(
        user=user,
        active_episode_order__isnull=False,
        item__media_id=str(media_id),
        item__source=source,
    )
    order_ids = list(
        EpisodeOrder.objects.filter(
            series_id=str(media_id), provider=source,
        ).values_list("id", flat=True),
    )
    related = ("active_episode_order", "active_episode_order__show")
    found = {t.pk: t for t in by_item.select_related(*related)[:2]}
    if order_ids:
        by_order = TV.objects.filter(user=user, active_episode_order_id__in=order_ids)
        found.update({t.pk: t for t in by_order.select_related(*related)[:2]})
    matches = list(found.values())
    if len(matches) > 1:
        raise OrderResolutionError("Multiple tracked shows match this provider identity.")
    return matches[0].active_episode_order if matches else None


def _names_series(provider, series_id):
    """Match tracked shows that a provider's series ID identifies."""
    values = [str(series_id)]
    if str(series_id).isascii() and str(series_id).isdecimal():
        values.append(int(series_id))
    query = Q(item__source=provider, item__media_id=str(series_id))
    for value in values:
        query |= Q(**{f"item__provider_external_ids__{provider}_id": value})
    return query


def tracked_order_show(user, series_ids):
    """Return the tracked show with a selected order that these IDs name, or None.

    `series_ids` maps "tmdb"/"tvdb" to a series ID.
    """
    query = Q()
    for provider, series_id in series_ids.items():
        query |= _names_series(provider, series_id)
        query |= Q(
            active_episode_order__provider=provider,
            active_episode_order__series_id=str(series_id),
        )
    if not query:
        return None
    shows = list(
        TV.objects.filter(query, user=user)
        .select_related("item", "active_episode_order", "active_episode_order__show")
        .distinct()[:3]
    )
    if not any(show.active_episode_order_id for show in shows):
        return None
    if len(shows) > 1:
        raise OrderResolutionError("Multiple tracked shows match this provider identity.")
    return shows[0]


def _order_series(show, provider, series_ids, user):
    """Return the series ID whose numbering `provider` coordinates refer to."""
    from app.providers import tmdb

    order = show.active_episode_order
    if order.provider == provider:
        return order.series_id
    if show.item.source == provider:
        return show.item.media_id
    stored = (show.item.provider_external_ids or {}).get(f"{provider}_id")
    if stored:
        return str(stored)
    if provider == "tmdb":
        return series_ids.get("tmdb")
    return tmdb.verified_tvdb_series_id(
        series_ids.get("tmdb") or order.series_id,
    )


def _listed_episode_id(user, provider, series_id, season_number, episode_number):
    """Return the ID at these coordinates in the provider's standard numbering."""
    from app.providers.episode_orders import fetch_order

    catalogue = fetch_order(
        provider, series_id, "aired" if provider == "tmdb" else "default", user=user,
    )
    matches = [
        row["provider_episode_id"] for row in catalogue["episodes"]
        if row["season_number"] == season_number
        and row["episode_number"] == episode_number
    ]
    if len(matches) != 1:
        raise OrderResolutionError("Episode is absent from the provider's numbering.")
    return matches[0]


def _tmdb_episode_as_tvdb(series_id, season_number, episode_number):
    """Translate a TMDB coordinate to the TVDB episode ID TMDB assigns to it."""
    from app.providers import tmdb
    from app.services.episode_matching import EpisodeCatalogue

    claim = tmdb.verified_episode_tvdb_id(series_id, season_number, episode_number)
    if not claim:
        raise OrderResolutionError("TMDB has no TVDB reference for this episode.")
    tmdb_episode, tvdb_episode = claim
    known, conflict = EpisodeCatalogue("tmdb", series_id, "tvdb").foreign_id(
        "episode", tmdb_episode, "tvdb",
    )
    if conflict or (known and known != tvdb_episode):
        raise OrderResolutionError("Stored evidence disagrees about this episode.")
    return tvdb_episode


def _tvdb_episode_as_tmdb(episode_id, series_id):
    """Translate a TVDB episode ID to the TMDB episode that claims it."""
    from app.providers import tmdb

    matches = [
        row for row in tmdb.find(episode_id, "tvdb_id").get("tv_episode_results") or []
        if str(row.get("show_id")) == str(series_id)
    ]
    if len(matches) != 1:
        raise OrderResolutionError("TMDB has no episode for this TVDB reference.")
    return str(matches[0]["id"])


def client_order_episode(
    user, show, *, coordinate_source, series_ids, season_number, episode_number,
):
    """Return the selected order's catalogue row for a client's season and episode.

    The numbers are read in `coordinate_source`'s standard numbering and followed
    to the order by episode identity, never by position. Without a stated source,
    every supplied provider's numbering has to point at the same episode.
    """
    order = show.active_episode_order
    tmdb_id = series_ids.get("tmdb")
    known_tmdb = {
        str(value) for value in (
            show.item.media_id if show.item.source == "tmdb" else None,
            order.series_id if order.provider == "tmdb" else None,
            (show.item.provider_external_ids or {}).get("tmdb_id"),
        ) if value
    }
    if tmdb_id and known_tmdb and str(tmdb_id) not in known_tmdb:
        raise OrderResolutionError("Series IDs name different shows.")

    providers = [coordinate_source] if coordinate_source else list(series_ids)
    identities = set()
    for provider in providers:
        series_id = _order_series(show, provider, series_ids, user)
        if not series_id:
            raise OrderResolutionError("The series has no verified ID for this provider.")
        if provider == order.provider:
            identity = _listed_episode_id(
                user, provider, series_id, season_number, episode_number,
            )
        elif provider == "tmdb":
            identity = _tmdb_episode_as_tvdb(series_id, season_number, episode_number)
        else:
            listed = _listed_episode_id(
                user, provider, series_id, season_number, episode_number,
            )
            identity = _tvdb_episode_as_tmdb(listed, order.series_id)
        identities.add(identity)
    rows = [
        row for row in order.catalogue["episodes"]
        if identities == {row["provider_episode_id"]}
    ]
    if len(rows) != 1:
        raise OrderResolutionError("Episode is absent from the selected order.")
    return rows[0]


def resolve_incoming_episode(
    user, media_id, source, season_number, episode_number, *,
    provider_episode_id=None, source_order=None,
):
    """Translate a proven provider episode identity; never guess an offset."""
    order = active_order(user, media_id, source)
    if order is None:
        return None
    if str(media_id) == order.media_id:
        items = list(Item.objects.filter(
            episode_order=order, media_type=MediaTypes.EPISODE.value,
            season_number=season_number, episode_number=episode_number,
        ))
        if len(items) == 1:
            return items
        raise OrderResolutionError("Episode is absent from the selected order.")
    if not provider_episode_id:
        from app.providers.episode_orders import fetch_order

        catalogue = fetch_order(
            source, str(media_id),
            source_order or ("aired" if source == "tmdb" else "default"),
            user=user,
        )
        matches = [
            row for row in catalogue["episodes"]
            if row["season_number"] == season_number
            and row["episode_number"] == episode_number
        ]
        if len(matches) != 1:
            raise OrderResolutionError("Source episode needs an explicit mapping.")
        provider_episode_id = matches[0]["provider_episode_id"]
    if source == order.provider:
        items = list(Item.objects.filter(
            episode_order=order, media_type=MediaTypes.EPISODE.value,
            provider_episode_id=str(provider_episode_id),
        ))
        if len(items) == 1:
            return items
    raise OrderResolutionError("Episode needs an approved mapping to the selected order.")
