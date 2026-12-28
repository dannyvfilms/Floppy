"""Lightweight representations for media synchronisation clients."""

from rest_framework import serializers

from app.models import Item

from .serializers import (
    EpisodeSerializer,
    ItemSerializer,
    StatusField,
    _episode_remaining,
)


class SyncItemSerializer(ItemSerializer):
    """Keep the provider coordinates and metadata needed by sync clients."""

    def show_own_values(self, instance, data):
        """Keep the catalog title: a sync client compares it with its own."""

    class Meta:
        """Declare the compact item fields."""

        model = Item
        fields = (
            "media_id",
            "source",
            "media_type",
            "ids",
            "season_number",
            "episode_number",
            "title",
            "release_datetime",
            "runtime_minutes",
            "floppy_id",
            "floppy_kind",
        )


_SYNC_ITEM_SERIALIZER = SyncItemSerializer()


def serialize_sync_media(entry, next_episode_by_item_id, *, separate_entries=False):
    """Project tracked or untracked media without building UI metadata."""
    item = entry.item
    media = entry.media
    result = {
        "id": item.pk,
        "item": _SYNC_ITEM_SERIALIZER.to_representation(item),
        "tracked": media is not None,
        "consumption_id": media.pk if media is not None else None,
        "status": StatusField().to_representation(media) if media is not None else None,
        "created_at": getattr(media, "created_at", None),
        "updated_at": getattr(media, "updated_at", None),
        "progressed_at": getattr(media, "progressed_at", None),
        "notes": getattr(media, "notes", None),
        "progress": getattr(media, "progress", None),
        "episodes_left": _episode_remaining(media)[0] if media is not None else None,
        "next_episode": next_episode_by_item_id.get(item.pk)
        if media is not None
        else None,
    }
    if separate_entries and media is not None:
        result["entry_id"] = media.pk
    return result


class SyncCollectionEntrySerializer(serializers.Serializer):
    """Keep copy identity, item metadata and collection timestamps."""

    def to_representation(self, instance):
        """Return the collection fields required for synchronisation."""
        return {
            "id": instance.pk,
            "item": _SYNC_ITEM_SERIALIZER.to_representation(instance.item),
            "collected_at": instance.collected_at,
            "updated_at": instance.updated_at,
        }


def serialize_sync_episodes(
    episodes, *, source, tracked_episodes, identities_by_episode=None,
):
    """Serialize episode identities and metadata without UI enrichment."""
    serializer = EpisodeSerializer(
        context={
            "source": source,
            "tracked_episodes": tracked_episodes,
            "sync_item_serializer": _SYNC_ITEM_SERIALIZER,
        },
    )
    results = [serializer.to_representation(episode) for episode in episodes]
    identities_by_episode = identities_by_episode or {}
    for row in results:
        item = row.get("item")
        if item is None:
            continue
        # Match the full endpoint: an identity is exposed only when the
        # provider episode number resolves to exactly one stored Item.
        item.pop("floppy_id", None)
        item.pop("floppy_kind", None)
        if public_id := identities_by_episode.get(item.get("episode_number")):
            item.update(floppy_id=public_id, floppy_kind="episode")
    return results


def serialize_sync_seasons(entries):
    """Project season identity and status without UI enrichment."""
    return [
        {
            "id": entry.item.pk,
            "consumption_id": entry.id,
            "item": _SYNC_ITEM_SERIALIZER.to_representation(entry.item),
            "tracked": entry.id is not None,
            "status": StatusField().to_representation(entry),
        }
        for entry in entries
    ]
