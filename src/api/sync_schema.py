"""OpenAPI contracts for the opt-in synchronisation representations."""

from drf_spectacular.serializers import PolymorphicProxySerializerExtension
from drf_spectacular.utils import OpenApiParameter, PolymorphicProxySerializer
from rest_framework import serializers

from .contract_serializers import (
    CompleteMediaResponseSerializer,
    MediaTypeStatusSerializer,
    PaginationSerializer,
    TrackedMediaEnvelopeSerializer,
    TrackedMediaResponseSerializer,
)


class SyncItemResponseSerializer(serializers.Serializer):
    """Item metadata shared by compact responses."""

    media_id = serializers.CharField(allow_null=True)
    source = serializers.CharField(allow_null=True)
    media_type = serializers.CharField()
    ids = serializers.DictField()
    season_number = serializers.IntegerField(allow_null=True)
    episode_number = serializers.IntegerField(allow_null=True)
    title = serializers.CharField(allow_blank=True, allow_null=True)
    release_datetime = serializers.DateTimeField(allow_null=True)
    runtime_minutes = serializers.FloatField(allow_null=True)
    floppy_id = serializers.UUIDField(required=False)
    floppy_kind = serializers.CharField(required=False)


class SyncSeasonResponseSerializer(serializers.Serializer):
    """Season identity and tracked status."""

    id = serializers.IntegerField(allow_null=True)
    consumption_id = serializers.IntegerField(allow_null=True)
    item = SyncItemResponseSerializer(allow_null=True)
    tracked = serializers.BooleanField()
    status = serializers.IntegerField(allow_null=True)


class SyncEpisodeResponseSerializer(SyncSeasonResponseSerializer):
    """Episode identity, tracked status and progress."""

    progress = serializers.FloatField(allow_null=True)


class SyncNextEpisodeResponseSerializer(serializers.Serializer):
    """Coordinates of the next episode, without artwork or other UI metadata."""

    season_number = serializers.IntegerField()
    episode_number = serializers.IntegerField()
    air_date = serializers.CharField(allow_null=True, allow_blank=True)
    is_rewatch = serializers.BooleanField()


class SyncMediaResponseSerializer(SyncEpisodeResponseSerializer):
    """Movie or TV list row for synchronisation."""

    created_at = serializers.DateTimeField(allow_null=True)
    updated_at = serializers.DateTimeField(allow_null=True)
    progressed_at = serializers.DateTimeField(allow_null=True)
    notes = serializers.CharField(allow_blank=True, allow_null=True)
    episodes_left = serializers.IntegerField(allow_null=True)
    next_episode = SyncNextEpisodeResponseSerializer(allow_null=True)
    entry_id = serializers.IntegerField(required=False)


class SyncMediaEnvelopeSerializer(serializers.Serializer):
    """Paginated compact movie or TV list."""

    pagination = PaginationSerializer()
    results = SyncMediaResponseSerializer(many=True)


class SyncSeasonEnvelopeSerializer(serializers.Serializer):
    """Paginated compact season list."""

    pagination = PaginationSerializer()
    results = SyncSeasonResponseSerializer(many=True)
    media_type_status = MediaTypeStatusSerializer(allow_null=True)


class SyncEpisodeEnvelopeSerializer(SyncSeasonEnvelopeSerializer):
    """Paginated compact episode list."""

    results = SyncEpisodeResponseSerializer(many=True)


class FullSeasonEnvelopeSerializer(SyncSeasonEnvelopeSerializer):
    """Existing full season list."""

    results = TrackedMediaResponseSerializer(many=True)


class FullEpisodeListRowSerializer(SyncEpisodeResponseSerializer):
    """Core full episode row; additional UI fields remain allowed."""

    item = serializers.DictField(allow_null=True)
    lists = serializers.ListField(child=serializers.DictField())
    overview = serializers.CharField(allow_blank=True)
    air_date = serializers.CharField(allow_blank=True)
    runtime = serializers.IntegerField(allow_null=True)
    collected = serializers.BooleanField()
    score = serializers.FloatField(allow_null=True)
    display_score = serializers.FloatField(allow_null=True)
    can_rate = serializers.BooleanField()
    can_watch = serializers.BooleanField()
    can_collect = serializers.BooleanField()
    can_list = serializers.BooleanField()


class FullEpisodeEnvelopeSerializer(SyncEpisodeEnvelopeSerializer):
    """Existing full episode list."""

    results = FullEpisodeListRowSerializer(many=True)


class SyncSeasonDetailResponseSerializer(serializers.Serializer):
    """Provider season episode count, with the same default as full details."""

    max_progress = serializers.IntegerField()


class SyncCollectionResponseSerializer(serializers.Serializer):
    """Collection copy and timestamps."""

    id = serializers.IntegerField()
    item = SyncItemResponseSerializer()
    collected_at = serializers.DateTimeField(allow_null=True)
    updated_at = serializers.DateTimeField(allow_null=True)


class SyncCollectionEnvelopeSerializer(serializers.Serializer):
    """Paginated compact collection."""

    pagination = PaginationSerializer()
    results = SyncCollectionResponseSerializer(many=True)


class FullCollectionEnvelopeSerializer(serializers.Serializer):
    """Existing collection envelope with provider and UI fields on each row."""

    pagination = PaginationSerializer()
    results = serializers.ListField(child=serializers.DictField())
    media_type_colors = serializers.DictField()


class SyncResponseVariants(PolymorphicProxySerializer):
    """Schema-only alternatives selected by a query parameter, not a discriminator."""


class SyncResponseVariantsExtension(PolymorphicProxySerializerExtension):
    """Allow overlapping shapes, including identical empty paginated responses."""

    target_class = SyncResponseVariants
    priority = 1

    def map_serializer(self, auto_schema, direction):
        """Use anyOf rather than the proxy serializer's exclusive oneOf."""
        schema = super().map_serializer(auto_schema, direction)
        return {"anyOf": schema["oneOf"]}


def _variants(name, full, compact):
    return SyncResponseVariants(
        component_name=name,
        serializers=[full, compact],
        resource_type_field_name=None,
        many=False,
    )


MEDIA_LIST_REPRESENTATIONS = _variants(
    "MediaListRepresentations", TrackedMediaEnvelopeSerializer, SyncMediaEnvelopeSerializer,
)
SEASON_LIST_REPRESENTATIONS = _variants(
    "SeasonListRepresentations", FullSeasonEnvelopeSerializer, SyncSeasonEnvelopeSerializer,
)
EPISODE_LIST_REPRESENTATIONS = _variants(
    "EpisodeListRepresentations", FullEpisodeEnvelopeSerializer, SyncEpisodeEnvelopeSerializer,
)
SEASON_DETAIL_REPRESENTATIONS = _variants(
    "SeasonDetailRepresentations", CompleteMediaResponseSerializer, SyncSeasonDetailResponseSerializer,
)
COLLECTION_REPRESENTATIONS = _variants(
    "CollectionRepresentations", FullCollectionEnvelopeSerializer, SyncCollectionEnvelopeSerializer,
)
COLLECTION_REPRESENTATION_PARAM = OpenApiParameter(
    name="representation",
    type=str,
    location=OpenApiParameter.QUERY,
    enum=["full", "sync"],
    description=(
        "Defaults to full. Sync returns collection copy identity, basic item "
        "metadata and collection timestamps. Pagination is unchanged; UI fields are omitted."
    ),
)
