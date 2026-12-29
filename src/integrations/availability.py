"""Which connected servers hold a title, and how that record is kept true.

Every provider writes the same ``CollectionSourceState`` rows, so the card badge
and the library filter read one table and a new provider is one entry in
``PROVIDERS`` plus something that reports what its library holds. A row is only trusted to say "gone" after a
complete read of the server: ``record_inventory`` is that write.

See docs/architecture/availability.md.
"""

from collections.abc import Callable
from dataclasses import dataclass

from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Value
from django.db.models.functions import Concat
from django.utils.translation import gettext

from app.models import CollectionEntry, MediaTypes
from integrations.models import (
    CollectionSourceState,
    JellyfinAccount,
    KapowarrInstance,
    MylarInstance,
    PlexAccount,
    RadarrInstance,
    SonarrInstance,
)


@dataclass(frozen=True)
class Provider:
    """One kind of server that can report that it holds a title."""

    key: str
    label: str
    connections: Callable


# Each provider's saved connections; a model with a ``user`` field.
_CONNECTIONS = {
    "plex": lambda: PlexAccount.objects.exclude(plex_token=""),
    "jellyfin": JellyfinAccount.objects.all,
    "radarr": RadarrInstance.objects.all,
    "sonarr": SonarrInstance.objects.all,
    "mylar": MylarInstance.objects.all,
    "kapowarr": KapowarrInstance.objects.all,
}

# The labels are the ones Collection already shows for a copy's source.
PROVIDERS = {
    key: Provider(key, label, _CONNECTIONS[key])
    for key, label in CollectionSourceState.SOURCE_CHOICES
}


def connected_providers(user):
    """Return the providers this user has a server connected for.

    One query for all of them: list pages ask this on every render.
    """
    found = (
        get_user_model()
        .objects.filter(pk=user.pk)
        .values(
            **{
                f"has_{key}": Exists(provider.connections().filter(user=OuterRef("pk")))
                for key, provider in PROVIDERS.items()
            },
        )
        .get()
    )
    return [provider for key, provider in PROVIDERS.items() if found[f"has_{key}"]]


# The collection filter value that means "held by this server".
FILTER_PREFIX = "on_"
COLLECTION_FILTER_VALUES = frozenset(
    {"all", "collected", "not_collected"}
    | {f"{FILTER_PREFIX}{key}" for key in PROVIDERS},
)


def filter_provider(value):
    """Return the provider key a collection filter value names, or None."""
    key = str(value).removeprefix(FILTER_PREFIX)
    return key if key != value and key in PROVIDERS else None


def filter_options(user):
    """Return ``[{value, label}]`` collection filter choices for this user."""
    if not getattr(user, "is_authenticated", False):
        return []
    return [
        {
            "value": f"{FILTER_PREFIX}{provider.key}",
            "label": gettext("On %(server)s") % {"server": provider.label},
        }
        for provider in connected_providers(user)
    ]


def _rows(queryset, *, episodes):
    """Split a queryset of rows with an ``item`` by whether it is an episode.

    The concatenation keeps SQLite on the owner's index rather than the
    catalogue's media type index.
    """
    typed = queryset.alias(_type=Concat("item__media_type", Value("")))
    if episodes:
        return typed.filter(_type=MediaTypes.EPISODE.value)
    return typed.exclude(_type=MediaTypes.EPISODE.value)


class _Holdings:
    """What one user has collected, loaded once per page of cards."""

    def __init__(self, user):
        self.user = user
        self._episodes = None
        self.sources = {}
        self.formats = {}
        states = CollectionSourceState.objects.filter(user=user)
        for item_id, source in _rows(states, episodes=False).values_list(
            "item_id",
            "source",
        ):
            self.sources.setdefault(item_id, set()).add(source)
        entries = CollectionEntry.objects.filter(user=user)
        for item_id, media_format in _rows(entries, episodes=False).values_list(
            "item_id",
            "media_type",
        ):
            self.formats.setdefault(item_id, set()).add(media_format)

    def episodes(self):
        """Return ``{show or season key: (servers, formats)}`` from episodes."""
        if self._episodes is None:
            self._episodes = {}
            fields = (
                "item__source",
                "item__media_id",
                "item__season_number",
            )
            for index, model, column in (
                (0, CollectionSourceState, "source"),
                (1, CollectionEntry, "media_type"),
            ):
                rows = _rows(model.objects.filter(user=self.user), episodes=True)
                for source, media_id, season, value in rows.values_list(
                    *fields,
                    column,
                ).distinct():
                    for key in ((source, media_id), (source, media_id, season)):
                        self._episodes.setdefault(key, (set(), set()))[index].add(value)
        return self._episodes


def collection_for(user, item, request=None):
    """Return ``(server labels, formats)`` for a collected card, else None.

    ``item`` is ``(id, media_type, source, media_id, season_number)``. A show or
    season counts as collected when any of its episodes is.
    """
    item_id, media_type, source, media_id, season_number = item
    held = getattr(request, "_holdings", None)
    if held is None or held.user.pk != user.pk:
        held = _Holdings(user)
        if request is not None:
            request._holdings = held
    servers = set(held.sources.get(item_id, ()))
    formats = set(held.formats.get(item_id, ()))
    key = None
    if media_type in (MediaTypes.TV.value, MediaTypes.ANIME.value):
        key = (source, media_id)
    elif media_type == MediaTypes.SEASON.value:
        key = (source, media_id, season_number)
    if key:
        episode_servers, episode_formats = held.episodes().get(key, ((), ()))
        servers |= set(episode_servers)
        formats |= set(episode_formats)
    if not (item_id in held.formats or servers or formats):
        return None
    return (
        [provider.label for key, provider in PROVIDERS.items() if key in servers],
        sorted(value for value in formats if value),
    )


def record_inventory(*, user, source, instance_id, found):
    """Make one server's rows match ``found``; return ``(changed, removed)``.

    ``found`` maps item id to ``(item, quality_label)`` and must come from a
    complete read of the server: every row not in it is dropped. Callers raise
    before getting here when any page or library could not be read.
    """
    # Imported here: source_sync loads the import helpers, which load app
    # signals, and lists needs this module while it is still loading.
    from integrations.source_sync import (
        prune_collection_source_states,
        sync_collection_source_state,
    )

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
