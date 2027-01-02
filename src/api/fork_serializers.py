# FORK: serializers for fork-only endpoints (see fork_views.py).
from functools import cached_property

from rest_framework import serializers

from .serializers import ItemSerializer


class CollectionEntrySerializer(serializers.Serializer):
    """Serializer for owned-media collection entries."""

    @cached_property
    def _item_serializer(self):
        # One per list: building ItemSerializer's fields for every row cost
        # about a second on a 200-entry page.
        return ItemSerializer()

    def to_representation(self, instance):
        """Transform a CollectionEntry into the API payload."""
        media = getattr(instance, "media", None)
        score = getattr(media, "aggregated_score", None)
        if score is None:
            score = getattr(media, "score", None)
        return {
            "id": instance.id,
            "item": self._item_serializer.to_representation(instance.item),
            "media_type": instance.media_type,
            "resolution": instance.resolution,
            "hdr": instance.hdr,
            "is_3d": instance.is_3d,
            "audio_codec": instance.audio_codec,
            "audio_channels": instance.audio_channels,
            "bitrate": instance.bitrate,
            "purchase_price": str(instance.purchase_price)
            if instance.purchase_price is not None
            else None,
            "purchase_location": instance.purchase_location or "",
            "custom_field_values": instance.custom_field_values or {},
            # This copy's own cover; blank means it shows the item's artwork.
            "image": instance.image,
            # "Vol. 3" or "#3", set by views that decorate their entries.
            "label": getattr(instance, "copy_label", ""),
            # Set only when the list view decorated the entry (the viewer's
            # rating of the item, and the TV collection completeness).
            "score": float(score) if score is not None else None,
            "completeness": getattr(instance, "completeness", None),
            # The web grid's own card model (status, year and plays line,
            # rating), set by the list view so clients draw the same card.
            "card": getattr(instance, "card", None),
            "collected_at": instance.collected_at,
            "updated_at": instance.updated_at,
        }
