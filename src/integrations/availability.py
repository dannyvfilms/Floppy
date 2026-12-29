"""Which connected servers hold a title, and how that record is kept true.

Every provider writes the same ``CollectionSourceState`` rows, so a card badge
reads one table and a new provider is one entry in ``PROVIDERS`` plus something
that reports what its library holds. A row is only trusted to say "gone" after a
complete read of the server: ``record_inventory`` is that write.

See docs/architecture/availability.md.
"""

from collections.abc import Callable
from dataclasses import dataclass

from app.models import MediaTypes
from integrations.models import CollectionSourceState, PlexAccount
from integrations.source_sync import (
    prune_collection_source_states,
    sync_collection_source_state,
)


@dataclass(frozen=True)
class Provider:
    """One kind of server that can report that it holds a title."""

    key: str
    label: str
    connected: Callable


def _related(name):
    return lambda user: getattr(user, name).exists()


def _plex_connected(user):
    return PlexAccount.objects.filter(user=user).exclude(plex_token="").exists()


_CONNECTED = {
    "plex": _plex_connected,
    "jellyfin": _related("jellyfin_accounts"),
    "radarr": _related("radarr_instances"),
    "sonarr": _related("sonarr_instances"),
    "mylar": _related("mylar_instances"),
    "kapowarr": _related("kapowarr_instances"),
}

# The labels are the ones Collection already shows for a copy's source.
PROVIDERS = {
    key: Provider(key, label, _CONNECTED[key])
    for key, label in CollectionSourceState.SOURCE_CHOICES
}


def connected_providers(user):
    """Return the providers this user has a server connected for."""
    return [provider for provider in PROVIDERS.values() if provider.connected(user)]


def selected_providers(user):
    """Return the provider keys this user asked to see on cards."""
    chosen = getattr(user, "availability_providers", None) or []
    return [key for key in PROVIDERS if key in chosen]


def clean_selection(values):
    """Return the known provider keys among ``values``, in registry order."""
    chosen = {str(value) for value in values or []}
    return [key for key in PROVIDERS if key in chosen]


def provider_choices(user):
    """Return ``[{key, label}]`` for the servers this user can choose from."""
    return [{"key": p.key, "label": p.label} for p in connected_providers(user)]


def set_selection(user, values):
    """Set the providers shown on cards; return True when a listing is now due.

    The caller saves ``availability_providers``. Plex and Jellyfin are read on
    demand, so choosing one should not wait for the next scheduled run.
    """
    before = set(selected_providers(user))
    user.availability_providers = clean_selection(values)
    return bool({"plex", "jellyfin"} & (set(user.availability_providers) - before))


def _availability_map(user, sources):
    """Return ``{item_id: [label]}`` for every title the chosen servers hold.

    Episode rows are left out: no card asks about them and a large library has
    far more of them than of anything else. A show has its own row.
    """
    rows = (
        CollectionSourceState.objects.filter(user=user, source__in=sources)
        .exclude(item__media_type=MediaTypes.EPISODE.value)
        .values_list("item_id", "source")
    )
    found = {}
    for item_id, source in rows.iterator():
        found.setdefault(item_id, set()).add(source)
    return {
        item_id: [PROVIDERS[key].label for key in sources if key in held]
        for item_id, held in found.items()
    }


def labels_for_item(user, item_id, request=None):
    """Return the chosen servers that hold ``item_id``, read once per request."""
    chosen = selected_providers(user)
    if not chosen or not item_id:
        return []
    cached = getattr(request, "_availability", None)
    if cached is None or cached[0] != user.pk:
        # A disconnected server's last rows must not keep badging cards.
        sources = [key for key in chosen if PROVIDERS[key].connected(user)]
        cached = (user.pk, _availability_map(user, sources) if sources else {})
        if request is not None:
            request._availability = cached
    return cached[1].get(item_id, [])


def record_inventory(*, user, source, instance_id, found):
    """Make one server's rows match ``found``; return ``(changed, removed)``.

    ``found`` maps item id to ``(item, quality_label)`` and must come from a
    complete read of the server: every row not in it is dropped. Callers raise
    before getting here when any page or library could not be read.
    """
    changed = 0
    for item, quality_label in found.values():
        _entry, was_changed = sync_collection_source_state(
            user=user,
            item=item,
            source=source,
            source_instance_id=instance_id,
            quality_label=quality_label,
        )
        changed += bool(was_changed)
    removed = prune_collection_source_states(
        user=user,
        source=source,
        source_instance_id=instance_id,
        keep_item_ids=list(found),
    )
    return changed, removed
