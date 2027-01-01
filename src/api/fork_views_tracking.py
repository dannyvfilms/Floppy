# FORK: tracking endpoints that mirror web-only actions — episode watch/
# drop and tag management. Kept out of upstream-owned views.py; URL wiring
# lives in fork_urls.py.
import logging
from http import HTTPStatus as HTTP  # noqa: N814

from django.conf import settings
from django.db.models import Count
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework import views as drf_views
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from app import (
    favorites,
    fork_services_history,
    history_cache_reader,
    image_cache,
    local_covers,
    tag_presentation,
)
from app.fork_services_episode import drop_episode, resolve_or_create_season
from app.fork_services_movie import resolve_or_create_movie
from app.history_artwork import attach_list_art
from app.history_cache_utils import (
    UnsupportedHistoryMediaTypeError,
    normalize_history_media_type_tokens,
)
from app.models import (
    Episode,
    Item,
    ItemTag,
    MediaTypes,
    Movie,
    Sources,
    Status,
    Tag,
)
from app.providers import services
from app.services import metadata_resolution, watch_together
from app.services.manual_access import may_use_manual_title
from app.tag_views import (
    PEOPLE_TYPE_KEY,
    people_for_tag,
    tag_person_counts,
    tag_type_counts,
)
from app.tasks_bulk_plays import bulk_episode_plays_task
from app.templatetags.app_tags import image_url, media_url
from integrations.state.ratings import rating_edit

from . import fork_helpers
from .contract_serializers import DetailErrorSerializer, EpisodeWatchRequestSerializer
from .errors import failure_response
from .fork_views_history import (
    HISTORY_LAYOUT_PARAM,
    history_day_for_api,
    history_entry_for_api,
)
from .fork_views_metadata import ItemCoverView
from .helpers import (
    MEDIA_TYPE_MODEL_MAP,
    apply_episode_score,
    body_too_large_response,
    check_source_type,
    check_valid_type,
    get_media_status,
    get_tracked_season,
    paginate_data,
    parse_limit_offset,
    parse_max_entries_per_day,
    resolve_episode_coordinate_for_request,
    resolve_item_queryset,
    try_parse_datetime_input,
    validate_episode_score,
)
from .schema import (
    HISTORY_LIST_PARAMS,
    LIBRARY_MEDIA_TYPE_PARAM,
    MEDIA_TYPE_PARAM,
    MEDIA_TYPE_TV_ONLY_PARAM,
)
from .serializers import HistorySerializer, serialize_data

logger = logging.getLogger(__name__)


def _tv_route_error(media_type, source):
    """Validate the media_type/source pair for episode routes."""
    if media_type != MediaTypes.TV.value:
        return Response(
            {"detail": "Episodes are supported only for 'tv' media type."},
            status=HTTP.BAD_REQUEST,
        )
    if not check_source_type(media_type, source):
        return Response(
            {"detail": f"Cannot query `{source}` for `{media_type}` media type"},
            status=HTTP.BAD_REQUEST,
        )
    return None


# /api/v1/media/tv/[source]/[media_id]/[season_number]/episodes/[episode_number]/watch/
class MediaEpisodeWatchView(drf_views.APIView):
    """Add or remove a watch (play) for an episode.

    POST mirrors the web UI's episode_save: the season is auto-created when
    missing and a new Episode play row is added. DELETE mirrors unwatching:
    the most recent play of the episode is removed. An optional
    `external_id` makes both calls idempotent/targetable for callers that
    replay the same event, matching the movie watch route.
    """

    @extend_schema(
        parameters=[MEDIA_TYPE_TV_ONLY_PARAM],
        request=EpisodeWatchRequestSerializer,
        responses={404: DetailErrorSerializer},
    )
    @rating_edit
    def post(
        self,
        request,
        media_type,
        source,
        media_id,
        season_number,
        episode_number,
    ):
        """Record a watch for the episode.

        Optional body field `score` (0-10, or null to clear) sets the
        episode's rating in the same call, mirroring
        MediaEpisodeScoreView.patch.
        """
        error = _tv_route_error(media_type, source)
        if error:
            return error

        score_provided = "score" in request.data
        score, score_error = validate_episode_score(request.data.get("score"))
        if score_error:
            return score_error

        raw_end_date = request.data.get("end_date")
        if raw_end_date in (None, ""):
            end_date = None if request.data.get("undated") is True else timezone.now()
        else:
            try:
                end_date = try_parse_datetime_input(raw_end_date)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "Invalid end_date format."},
                    status=HTTP.BAD_REQUEST,
                )

        raw_start_date = request.data.get("start_date")
        try:
            start_date = try_parse_datetime_input(raw_start_date) if raw_start_date else None
        except (TypeError, ValueError):
            return Response({"detail": "Invalid start_date format."}, status=HTTP.BAD_REQUEST)
        if start_date and end_date and start_date > end_date:
            return Response({"detail": "start_date must not be after end_date."}, status=HTTP.BAD_REQUEST)

        raw_status = request.data.get("status")
        if raw_status in (None, ""):
            episode_status = Status.COMPLETED.value
        elif isinstance(raw_status, (str, int)) and not isinstance(raw_status, bool):
            episode_status = get_media_status(raw_status, reverse=True)
        else:
            episode_status = None
        if episode_status is None:
            return Response({"detail": "Invalid status."}, status=HTTP.BAD_REQUEST)

        external_id = (request.data.get("external_id") or "").strip() or None

        library_media_type = (request.data.get("library_media_type") or "").strip()
        try:
            _, coordinate_error = resolve_episode_coordinate_for_request(
                request.user,
                media_id,
                source,
                season_number,
                episode_number,
                library_media_type=library_media_type,
                language=metadata_resolution.metadata_language_default(request.user),
            )
            if coordinate_error:
                return coordinate_error
            related_season = resolve_or_create_season(
                request.user,
                media_id,
                source,
                int(season_number),
                library_media_type=library_media_type,
            )
        except Exception:
            logger.exception(
                "Failed to resolve season for episode watch media_id=%s "
                "source=%s season_number=%s",
                media_id,
                source,
                season_number,
            )
            return Response(
                {"detail": "Could not resolve season."},
                status=HTTP.NOT_FOUND,
            )

        result = related_season.watch(
            int(episode_number),
            end_date,
            external_id=external_id,
            start_date=start_date,
            status=episode_status,
        )
        if score_provided:
            apply_episode_score(related_season, episode_number, score)
        episode = result.episode
        if score_provided:
            episode.refresh_from_db()
        status_code = HTTP.CREATED if result.created else HTTP.OK
        return Response(serialize_data(episode), status=status_code)

    @extend_schema(
        parameters=[MEDIA_TYPE_TV_ONLY_PARAM],
        responses={404: DetailErrorSerializer},
    )
    def delete(
        self,
        request,
        media_type,
        source,
        media_id,
        season_number,
        episode_number,
    ):
        """Remove the most recent watch of the episode."""
        error = _tv_route_error(media_type, source)
        if error:
            return error

        try:
            _, coordinate_error = resolve_episode_coordinate_for_request(
                request.user,
                media_id,
                source,
                season_number,
                episode_number,
                language=metadata_resolution.metadata_language_default(request.user),
            )
        except Exception:
            logger.exception(
                "Failed to validate episode watch media_id=%s source=%s "
                "season_number=%s episode_number=%s",
                media_id,
                source,
                season_number,
                episode_number,
            )
            return Response(
                {"detail": "Could not resolve episode."},
                status=HTTP.NOT_FOUND,
            )
        if coordinate_error:
            return coordinate_error

        related_season = get_tracked_season(
            request.user,
            media_id,
            source,
            int(season_number),
        )
        if related_season is None:
            return Response(
                {"detail": "Season not found or not tracked."},
                status=HTTP.NOT_FOUND,
            )

        plays = Episode.objects.filter(
            related_season=related_season,
            item__episode_number=int(episode_number),
        )
        external_id = (request.GET.get("external_id") or "").strip() or None
        if external_id:
            if not plays.filter(external_id=external_id).exists():
                return Response(
                    {"detail": "Episode has no watch with that external_id."},
                    status=HTTP.NOT_FOUND,
                )
        elif not plays.exists():
            return Response(
                {"detail": "Episode has no watches."},
                status=HTTP.NOT_FOUND,
            )

        related_season.unwatch(int(episode_number), external_id=external_id)
        return Response(status=HTTP.NO_CONTENT)


# /api/v1/media/movie/[source]/[media_id]/watch/
class MediaMovieWatchView(drf_views.APIView):
    """Add or remove a watch (play) for a movie.

    POST appends a dated play (mirroring episode watch); repeated calls
    leave multiple plays instead of overwriting the tracker's end_date.
    DELETE mirrors unwatching: the most recent play is removed. An optional
    `external_id` makes both calls idempotent/targetable for callers that
    replay the same event.
    """

    @extend_schema(parameters=[MEDIA_TYPE_PARAM])
    def post(self, request, media_type, source, media_id):
        """Record a watch (play) for the movie."""
        if media_type != MediaTypes.MOVIE.value:
            return Response(
                {"detail": "This endpoint is supported only for 'movie' media type."},
                status=HTTP.BAD_REQUEST,
            )
        if not check_source_type(media_type, source):
            return Response(
                {"detail": f"Cannot query `{source}` for `{media_type}` media type"},
                status=HTTP.BAD_REQUEST,
            )

        raw_end_date = request.data.get("end_date")
        if raw_end_date in (None, ""):
            end_date = timezone.now()
        else:
            try:
                end_date = try_parse_datetime_input(raw_end_date)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "Invalid end_date format."},
                    status=HTTP.BAD_REQUEST,
                )

        external_id = (request.data.get("external_id") or "").strip() or None

        try:
            movie = resolve_or_create_movie(request.user, media_id, source)
        except Exception as e:
            return failure_response(
                "Could not resolve movie.", e, status=HTTP.NOT_FOUND
            )

        play, created = movie.watch(end_date, external_id=external_id)
        status_code = HTTP.CREATED if created else HTTP.OK
        return Response(
            serialize_data(play, serializer_class=HistorySerializer),
            status=status_code,
        )

    @extend_schema(parameters=[MEDIA_TYPE_PARAM])
    def delete(self, request, media_type, source, media_id):
        """Remove a watch (play) of the movie.

        Removes the most recent play by default, or the play matching an
        `external_id` query parameter if provided.
        """
        if media_type != MediaTypes.MOVIE.value:
            return Response(
                {"detail": "This endpoint is supported only for 'movie' media type."},
                status=HTTP.BAD_REQUEST,
            )
        if not check_source_type(media_type, source):
            return Response(
                {"detail": f"Cannot query `{source}` for `{media_type}` media type"},
                status=HTTP.BAD_REQUEST,
            )

        movie = (
            Movie.objects.filter(
                item__media_id=media_id,
                item__source=source,
                item__media_type=MediaTypes.MOVIE.value,
                user=request.user,
            )
            .order_by("id")
            .first()
        )
        if movie is None:
            return Response(
                {"detail": "Movie not found or not tracked."},
                status=HTTP.NOT_FOUND,
            )

        external_id = (request.GET.get("external_id") or "").strip() or None
        play = movie.unwatch(external_id=external_id)
        if play is None:
            return Response(
                {"detail": "Movie has no watches."},
                status=HTTP.NOT_FOUND,
            )

        return Response(status=HTTP.NO_CONTENT)


# /api/v1/media/tv/[source]/[media_id]/[season_number]/episodes/[episode_number]/drop/
class MediaEpisodeDropView(drf_views.APIView):
    """Mark an episode dropped — advances progress without watch history."""

    @extend_schema(
        parameters=[MEDIA_TYPE_TV_ONLY_PARAM],
        responses={404: DetailErrorSerializer},
    )
    def post(
        self,
        request,
        media_type,
        source,
        media_id,
        season_number,
        episode_number,
    ):
        """Record a drop for the episode (mirrors web episode_drop)."""
        error = _tv_route_error(media_type, source)
        if error:
            return error

        library_media_type = (request.data.get("library_media_type") or "").strip()
        try:
            _, coordinate_error = resolve_episode_coordinate_for_request(
                request.user,
                media_id,
                source,
                season_number,
                episode_number,
                library_media_type=library_media_type,
                language=metadata_resolution.metadata_language_default(request.user),
            )
            if coordinate_error:
                return coordinate_error
            related_season = resolve_or_create_season(
                request.user,
                media_id,
                source,
                int(season_number),
                library_media_type=library_media_type,
            )
        except Exception:
            logger.exception(
                "Failed to resolve season for episode drop media_id=%s "
                "source=%s season_number=%s",
                media_id,
                source,
                season_number,
            )
            return Response(
                {"detail": "Could not resolve season."},
                status=HTTP.NOT_FOUND,
            )

        episode = drop_episode(related_season, int(episode_number))
        return Response(serialize_data(episode), status=HTTP.CREATED)


def _serialize_tag(tag, item_count=None):
    """Return a plain payload for a Tag row."""
    payload = {
        "id": tag.id,
        "name": tag.name,
        "display_name": tag.display_name,
        "image": image_cache.rewrite_image_url(tag.cover_image)
        if tag.cover_image
        else "",
        "created_at": tag.created_at,
    }
    if item_count is not None:
        payload["item_count"] = item_count
    return payload


# /api/v1/tags/
class TagsView(drf_views.APIView):
    """List or create the user's tags."""

    def get(self, request):
        """Return all tags for the user with item counts."""
        tags = Tag.objects.filter(user=request.user).annotate(
            item_count=Count("item_tags"),
        )
        # FORK: per-media-type counts, the same ones the web Tags page shows.
        counts_by_tag = tag_type_counts(request.user)
        person_counts = tag_person_counts(request.user)
        media_types = tag_presentation.media_types_by_tag(request.user)
        results = []
        for tag in tags:
            people = person_counts.get(tag.id, 0)
            payload = _serialize_tag(tag, tag.item_count + people)
            payload["person_count"] = people
            payload["media_types"] = media_types.get(tag.id, [])
            payload["type_breakdown"] = [
                {"media_type": media_type, "count": count}
                for media_type, count in counts_by_tag.get(tag.id, {}).items()
            ]
            if people:
                payload["type_breakdown"].append(
                    {"media_type": PEOPLE_TYPE_KEY, "count": people},
                )
            results.append(payload)
        # "With Sam" filters the library like a tag but is not one to edit.
        return Response(
            {"results": results, "people": watch_together.people_tags(request.user)},
            status=HTTP.OK,
        )

    def post(self, request):
        """Create a tag (names are unique per user, case-insensitive)."""
        name = " ".join((request.data.get("name") or "").split())
        if not name:
            return Response(
                {"detail": "Tag name is required."},
                status=HTTP.BAD_REQUEST,
            )
        if Tag.objects.filter(user=request.user, name__iexact=name).exists():
            return Response(
                {"detail": f'Tag "{name}" already exists.'},
                status=HTTP.CONFLICT,
            )
        tag = Tag.objects.create(user=request.user, name=name)
        return Response(_serialize_tag(tag), status=HTTP.CREATED)


# /api/v1/tags/[tag_id]/
class TagDetailView(drf_views.APIView):
    """Rename or delete a tag."""

    def _get_tag(self, request, tag_id):
        return Tag.objects.filter(id=tag_id, user=request.user).first()

    def patch(self, request, tag_id):
        """Rename the tag, or set the display name shown in its place."""
        tag = self._get_tag(request, tag_id)
        if tag is None:
            return Response({"detail": "Tag not found."}, status=HTTP.NOT_FOUND)
        if "name" in request.data or "display_name" not in request.data:
            name = " ".join((request.data.get("name") or "").split())
            if not name:
                return Response(
                    {"detail": "Tag name is required."},
                    status=HTTP.BAD_REQUEST,
                )
            if (
                Tag.objects.filter(user=request.user, name__iexact=name)
                .exclude(id=tag.id)
                .exists()
            ):
                return Response(
                    {"detail": f'Tag "{name}" already exists.'},
                    status=HTTP.CONFLICT,
                )
            tag.name = name
        if "display_name" in request.data:
            display_name = " ".join(str(request.data["display_name"] or "").split())
            max_length = Tag._meta.get_field("display_name").max_length
            if len(display_name) > max_length:
                return Response(
                    {"detail": f"Keep the display name under {max_length} characters."},
                    status=HTTP.BAD_REQUEST,
                )
            tag.display_name = "" if display_name == tag.name else display_name
        tag.save()
        return Response(_serialize_tag(tag), status=HTTP.OK)

    def delete(self, request, tag_id):
        """Delete the tag and its item associations."""
        tag = self._get_tag(request, tag_id)
        if tag is None:
            return Response({"detail": "Tag not found."}, status=HTTP.NOT_FOUND)
        tag.delete()
        return Response(status=HTTP.NO_CONTENT)


# /api/v1/tags/[tag_id]/cover/
class TagCoverView(drf_views.APIView):
    """A tag's artwork: its titles' covers (GET), set one (POST), remove it (DELETE).

    POST takes the same bodies as an item's cover (``ItemCoverView``).
    """

    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def _get_tag(self, request, tag_id):
        return Tag.objects.filter(id=tag_id, user=request.user).first()

    @extend_schema(operation_id="listTagCoverCandidates", responses={200: OpenApiTypes.OBJECT})
    def get(self, request, tag_id):
        """Return the current cover and the covers of the tagged titles."""
        tag = self._get_tag(request, tag_id)
        if tag is None:
            return Response({"detail": "Tag not found."}, status=HTTP.NOT_FOUND)
        current = tag.cover_image
        return Response({
            "current": image_cache.rewrite_image_url(current) if current else "",
            "custom": bool(current),
            "candidates": [
                {**row, "image": image_cache.rewrite_image_url(row["image"])}
                for row in tag_presentation.cover_candidates(tag)
            ],
        })

    @extend_schema(
        operation_id="setTagCover",
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request, tag_id):
        """Store an uploaded file or a linked image as the tag's artwork."""
        too_large = body_too_large_response(
            request, local_covers.MAX_COVER_BYTES, "That image is larger than 10 MB.",
        )
        if too_large is not None:
            return too_large
        tag = self._get_tag(request, tag_id)
        if tag is None:
            return Response({"detail": "Tag not found."}, status=HTTP.NOT_FOUND)
        try:
            value = ItemCoverView.stored_cover(request, local_covers)
        except local_covers.CoverError as cover_error:
            return Response({"detail": cover_error.message}, status=HTTP.BAD_REQUEST)
        tag_presentation.set_cover(tag, value)
        return Response({"id": tag.id, "image": value}, status=HTTP.OK)

    @extend_schema(operation_id="removeTagCover", responses={204: None})
    def delete(self, request, tag_id):
        """Remove the tag's artwork."""
        tag = self._get_tag(request, tag_id)
        if tag is None:
            return Response({"detail": "Tag not found."}, status=HTTP.NOT_FOUND)
        tag_presentation.set_cover(tag, "")
        return Response(status=HTTP.NO_CONTENT)


# /api/v1/tags/[tag_id]/people/
class TagPeopleView(drf_views.APIView):
    """The people the caller has put one tag on."""

    @extend_schema(operation_id="getTagPeople", responses={200: dict, 404: dict})
    def get(self, request, tag_id):
        """Return the tag and its people as name, picture and department."""
        tag = Tag.objects.filter(id=tag_id, user=request.user).first()
        if tag is None:
            return Response({"detail": "Tag not found."}, status=HTTP.NOT_FOUND)
        return Response(
            {
                "tag": _serialize_tag(tag),
                "results": [
                    {
                        "id": person.id,
                        "source": person.source,
                        "personId": person.source_person_id,
                        "name": person.name,
                        "imageUrl": image_url(person.image or settings.IMG_NONE),
                        "department": person.known_for_department,
                    }
                    for person in people_for_tag(request.user, tag)
                ],
            },
            status=HTTP.OK,
        )


# /api/v1/items/[item_id]/favorite/
class ItemFavoriteView(drf_views.APIView):
    """Read or set the caller's favorite state for an item.

    Favorites are membership of a reserved user tag, so this exposes the same
    state the web heart and the tag editor write.
    """

    _response = inline_serializer(
        name="FavoriteState",
        fields={"favorited": serializers.BooleanField()},
    )

    def _get_item(self, request, item_id):
        return Item.objects.filter(id=item_id).first()

    @extend_schema(operation_id="getItemFavorite", responses={200: _response})
    def get(self, request, item_id):
        """Return whether the item is one of the caller's favorites."""
        item = self._get_item(request, item_id)
        if item is None:
            return Response({"detail": "Item not found."}, status=HTTP.NOT_FOUND)
        return Response(
            {"favorited": favorites.is_favorite(request.user, item)},
            status=HTTP.OK,
        )

    @extend_schema(
        operation_id="setItemFavorite",
        request=inline_serializer(
            name="FavoriteWrite",
            fields={"favorited": serializers.BooleanField()},
        ),
        responses={200: _response},
    )
    def post(self, request, item_id):
        """Set the item's favorite state and return the stored value."""
        item = self._get_item(request, item_id)
        if item is None:
            return Response({"detail": "Item not found."}, status=HTTP.NOT_FOUND)
        favorited = request.data.get("favorited")
        if not isinstance(favorited, bool):
            return Response(
                {"detail": "'favorited' must be true or false."},
                status=HTTP.BAD_REQUEST,
            )
        stored = favorites.set_favorite(request.user, item, favorited)
        return Response({"favorited": stored}, status=HTTP.OK)


# /api/v1/media/[media_type]/[source]/[media_id]/tags/
class MediaTagsView(drf_views.APIView):
    """Read or replace the caller's tags on a media item."""

    @staticmethod
    def _requested_bucket(request) -> str | None:
        """Library bucket from the query string (GET) or the body (PUT)."""
        value = request.query_params.get("library_media_type")
        if not value and isinstance(getattr(request, "data", None), dict):
            value = request.data.get("library_media_type")
        return str(value) if value else None

    def _get_item(self, request, media_type, source, media_id):
        library_media_type = self._requested_bucket(request)
        item = resolve_item_queryset(
            media_id,
            source,
            media_type,
            library_media_type=library_media_type,
        ).first()
        if (
            item is None
            and media_type == MediaTypes.ANIME.value
            and source in {Sources.TMDB.value, Sources.TVDB.value}
        ):
            # TMDB/TVDB anime lives in the TV model under the anime bucket;
            # media_type="anime" matches only flat MAL-style rows.
            item = resolve_item_queryset(
                media_id,
                source,
                MediaTypes.TV.value,
                library_media_type=library_media_type or MediaTypes.ANIME.value,
            ).first()
        return item

    @extend_schema(parameters=[MEDIA_TYPE_PARAM, LIBRARY_MEDIA_TYPE_PARAM])
    def get(self, request, media_type, source, media_id):
        """Return the user's tags applied to this item."""
        if not check_valid_type(media_type):
            return Response(
                {"detail": "Unsupported media type."},
                status=HTTP.BAD_REQUEST,
            )
        item = self._get_item(request, media_type, source, media_id)
        if item is None:
            return Response({"detail": "Item not found."}, status=HTTP.NOT_FOUND)
        tags = Tag.objects.filter(user=request.user, item_tags__item=item)
        return Response(
            {"results": [_serialize_tag(tag) for tag in tags]},
            status=HTTP.OK,
        )

    @extend_schema(parameters=[MEDIA_TYPE_PARAM, LIBRARY_MEDIA_TYPE_PARAM])
    def put(self, request, media_type, source, media_id):
        """Replace the user's tags on this item with the given tag ids."""
        if not check_valid_type(media_type):
            return Response(
                {"detail": "Unsupported media type."},
                status=HTTP.BAD_REQUEST,
            )
        item = self._get_item(request, media_type, source, media_id)
        if item is None:
            return Response({"detail": "Item not found."}, status=HTTP.NOT_FOUND)

        tag_ids = request.data.get("tag_ids")
        if not isinstance(tag_ids, list):
            return Response(
                {"detail": "'tag_ids' must be a list of tag ids."},
                status=HTTP.BAD_REQUEST,
            )

        tags = list(Tag.objects.filter(user=request.user, id__in=tag_ids))
        if len(tags) != len(set(tag_ids)):
            return Response(
                {"detail": "One or more tags not found."},
                status=HTTP.NOT_FOUND,
            )

        ItemTag.objects.filter(item=item, tag__user=request.user).exclude(
            tag__in=tags,
        ).delete()
        for tag in tags:
            ItemTag.objects.get_or_create(tag=tag, item=item)

        applied = Tag.objects.filter(user=request.user, item_tags__item=item)
        return Response(
            {"results": [_serialize_tag(tag) for tag in applied]},
            status=HTTP.OK,
        )


_HISTORY_INT_FILTERS = (
    "album",
    "artist",
    "tv",
    "season",
    "season_number",
    "podcast_show",
)
_HISTORY_STR_FILTERS = (
    "genre",
    "implied_genre",
    "genre_any",
    "media_id",
    "source",
    "person_source",
    "person_id",
)


def _entry_url(entry):
    """Return the detail URL for a flattened history entry, or None."""
    item = entry.get("item")
    if not item:
        return None
    try:
        return media_url(item, prefer_permanent=False) or None
    except Exception:
        return None


# /api/v1/history/
class HistoryView(drf_views.APIView):
    """Day-by-day consumption timeline (mirrors the web history page).

    Supports the web page's filters (media_type, genre, media_id/source,
    album/artist/tv/season/podcast_show, person) plus start_date/end_date,
    and paginates over days with limit/offset.
    """

    @extend_schema(
        parameters=[*HISTORY_LIST_PARAMS, HISTORY_LAYOUT_PARAM],
        operation_id="listHistory",
    )
    def get(self, request):
        """Return the user's history grouped by day, newest first.

        Concrete movie plays have negative instance IDs for History writes.
        """
        limit, offset, err = parse_limit_offset(request)
        if err:
            return err
        max_entries_per_day, err = parse_max_entries_per_day(request)
        if err:
            return err

        filters = {}
        for param in _HISTORY_INT_FILTERS:
            value = request.GET.get(param)
            if value:
                try:
                    filters[param] = int(value)
                except (TypeError, ValueError):
                    return Response(
                        {"detail": f"Invalid {param} parameter"},
                        status=HTTP.BAD_REQUEST,
                    )
        for param in _HISTORY_STR_FILTERS:
            value = request.GET.get(param)
            if value:
                filters[param] = value

        raw_media_types = request.GET.getlist("types")
        raw_media_types.extend(request.GET.getlist("media_type"))
        if raw_media_types:
            try:
                normalized_media_types = normalize_history_media_type_tokens(
                    raw_media_types,
                )
            except UnsupportedHistoryMediaTypeError as exc:
                return Response(
                    {"detail": exc.message},
                    status=HTTP.BAD_REQUEST,
                )
            filters["media_type"] = ",".join(sorted(normalized_media_types))

        logging_style = request.GET.get("logging_style")
        if logging_style not in (None, "", "sessions", "repeats"):
            return Response(
                {"detail": "logging_style must be 'sessions' or 'repeats'"},
                status=HTTP.BAD_REQUEST,
            )

        date_filters = {}
        for param in ("start_date", "end_date"):
            value = request.GET.get(param)
            if value:
                date_filters[param] = value

        if request.GET.get("flat") in ("1", "true"):
            history_days = history_cache_reader.get_history_days(
                request.user,
                filters=filters or None,
                date_filters=date_filters or None,
                logging_style_override=logging_style or None,
                cap_entries_per_day=False,
            )
            flat_entries = [
                {**history_entry_for_api(entry), "url": _entry_url(entry)}
                for day in history_days
                for entry in day.get("entries", [])
            ]
            paginated = paginate_data(request, flat_entries, limit, offset)
            return Response(paginated, status=HTTP.OK)

        # A date range only ever drops whole days from the index, so it can be
        # served from the cached day window like a bare type filter. Every
        # other filter reaches inside a day and still needs the builder.
        indexable_request = set(filters).issubset({"media_type"})
        if indexable_request:
            history_days, total_days = history_cache_reader.get_cached_history_window(
                request.user,
                limit=limit,
                offset=offset,
                filters=filters or None,
                logging_style_override=logging_style or None,
                max_entries_per_day=max_entries_per_day,
                group_music=request.GET.get("layout") == "grid",
                date_filters=date_filters or None,
            )
        else:
            history_days = history_cache_reader.get_history_days(
                request.user,
                filters=filters or None,
                date_filters=date_filters or None,
                logging_style_override=logging_style or None,
                max_entries_per_day=max_entries_per_day,
                group_music=request.GET.get("layout") == "grid",
            )
            total_days = None
        if indexable_request:
            paginated = paginate_data(
                request,
                [],
                limit,
                offset,
                total=total_days,
            )
            paginated["results"] = history_days
        else:
            paginated = paginate_data(request, history_days, limit, offset)
        paginated["results"] = [
            history_day_for_api(day) for day in paginated["results"]
        ]
        if request.GET.get("artwork") == "list":
            attach_list_art(paginated["results"])
        return Response(paginated, status=HTTP.OK)


# /api/v1/history/[media_type]/[history_id]/
class HistoryRecordView(drf_views.APIView):
    """Delete a consumption-history record (mirrors the web history delete)."""

    @extend_schema(parameters=[MEDIA_TYPE_PARAM])
    def delete(self, request, media_type, history_id):
        """Delete the record; play-per-instance types delete the play itself."""
        if media_type not in MEDIA_TYPE_MODEL_MAP:
            return Response(
                {"detail": "Unsupported media type."},
                status=HTTP.BAD_REQUEST,
            )
        try:
            fork_services_history.delete_history_record_core(
                request.user,
                media_type,
                history_id,
            )
        except fork_services_history.HistoryRecordNotFoundError:
            return Response(
                {"detail": "History record not found."},
                status=HTTP.NOT_FOUND,
            )
        except fork_services_history.HistoryDeletionError as e:
            return Response(
                {"detail": e.message},
                status=HTTP.INTERNAL_SERVER_ERROR,
            )
        return Response(status=HTTP.NO_CONTENT)


# /api/v1/media/[media_type]/[source]/[media_id]/episodes/bulk/
class MediaEpisodeBulkView(drf_views.APIView):
    """Dispatch a bulk episode play range as a background task.

    Mirrors the web episode_bulk_save: the range spans seasons, and the
    task distributes plays across the start/end dates. Returns 202 with a
    task_id that can be polled at /api/v1/tasks/{task_id}.
    """

    @extend_schema(parameters=[MEDIA_TYPE_TV_ONLY_PARAM])
    def post(self, request, media_type, source, media_id):
        """Queue the bulk play range for the media."""
        if media_type != MediaTypes.TV.value:
            return Response(
                {"detail": "Episodes are supported only for 'tv' media type."},
                status=HTTP.BAD_REQUEST,
            )

        start_date = (str(request.data.get("start_date") or "")).strip()
        end_date = (str(request.data.get("end_date") or "")).strip()
        if not start_date or not end_date:
            return Response(
                {"detail": "start_date and end_date are required."},
                status=HTTP.BAD_REQUEST,
            )

        try:
            first_season_number = int(request.data["first_season_number"])
            first_episode_number = int(request.data["first_episode_number"])
            last_season_number = int(request.data["last_season_number"])
            last_episode_number = int(request.data["last_episode_number"])
        except (KeyError, TypeError, ValueError):
            return Response(
                {"detail": "Invalid episode range."},
                status=HTTP.BAD_REQUEST,
            )

        write_mode = request.data.get("write_mode", "add")
        distribution_mode = request.data.get("distribution_mode", "even")
        if write_mode not in ("add", "replace"):
            return Response(
                {"detail": "write_mode must be 'add' or 'replace'."},
                status=HTTP.BAD_REQUEST,
            )
        if distribution_mode not in ("even", "air_date"):
            return Response(
                {"detail": "distribution_mode must be 'even' or 'air_date'."},
                status=HTTP.BAD_REQUEST,
            )

        task = bulk_episode_plays_task.apply_async(
            kwargs={
                "user_id": request.user.id,
                "media_type": media_type,
                "source": source,
                "media_id": media_id,
                "first_season_number": first_season_number,
                "first_episode_number": first_episode_number,
                "last_season_number": last_season_number,
                "last_episode_number": last_episode_number,
                "write_mode": write_mode,
                "distribution_mode": distribution_mode,
                "start_date_str": start_date,
                "end_date_str": end_date,
                "identity_media_type": request.data.get("identity_media_type"),
                "library_media_type": request.data.get("library_media_type"),
            },
            priority=settings.CELERY_TASK_PRIORITY_INTERACTIVE,
        )
        logger.info(
            "bulk_episode_plays_task_dispatched task_id=%s user_id=%d media_id=%s",
            task.id,
            request.user.id,
            media_id,
        )
        return Response({"task_id": task.id}, status=HTTP.ACCEPTED)


def _state_error(detail, code, status, **extra):
    return Response({"detail": detail, "code": code, **extra}, status=status)


# /api/v1/media/[media_type]/[source]/[media_id]/state/
# /api/v1/media/tv/[source]/[media_id]/[season_number]/state/
# /api/v1/media/tv/[source]/[media_id]/[season_number]/[episode_number]/state/
class MediaStateView(drf_views.APIView):
    """One read that separates unresolved, untracked and tracked media (#1612).

    ``history/`` answers 404 for both an unknown id and an untracked item, so a
    client cannot tell them apart. This route answers 200 for every valid
    media item and reserves 404/503 for a catalog that does not know the id or
    cannot be reached. Season and episode routes use the parent show's
    identifiers, like the rest of the media API.
    """

    @extend_schema(
        parameters=[MEDIA_TYPE_PARAM],
        operation_id="retrieveMediaState",
        responses={
            400: DetailErrorSerializer,
            404: DetailErrorSerializer,
            503: DetailErrorSerializer,
        },
    )
    def get(
        self,
        request,
        media_type,
        source,
        media_id,
        season_number=None,
        episode_number=None,
    ):
        """Return resolved/tracked flags and every consumption of one item."""
        if not check_valid_type(media_type):
            return Response(
                {"detail": "Unsupported media type."},
                status=HTTP.BAD_REQUEST,
            )
        if season_number is not None and media_type != MediaTypes.TV.value:
            return Response(
                {"detail": "Seasons and episodes are supported only for 'tv'."},
                status=HTTP.BAD_REQUEST,
            )
        if not check_source_type(media_type, source):
            return Response(
                {"detail": f"Cannot query `{source}` for `{media_type}` media type"},
                status=HTTP.BAD_REQUEST,
            )

        if episode_number is not None:
            tracked_type = MediaTypes.EPISODE.value
        elif season_number is not None:
            tracked_type = MediaTypes.SEASON.value
        else:
            tracked_type = media_type
        user_medias = fork_helpers.viewer_media(
            request.user,
            media_id,
            tracked_type,
            source,
            season_number=season_number,
            episode_number=episode_number,
            library_media_type=request.query_params.get("library_media_type"),
        )
        first = user_medias.first()
        tracked = first is not None

        if tracked:
            title = first.item.title
        elif source == Sources.MANUAL.value:
            # Manual items have no catalog (metadata lookup 500s for them), so
            # the stored row answers, and only for a viewer who may add to it.
            item = resolve_item_queryset(
                media_id,
                source,
                tracked_type,
                season_number=season_number,
                episode_number=episode_number,
                library_media_type=request.query_params.get("library_media_type"),
            ).first()
            if item is None or not may_use_manual_title(
                request.user, tracked_type, media_id,
            ):
                return _state_error(
                    "Media not found.", "MEDIA_NOT_FOUND", HTTP.NOT_FOUND,
                )
            title = item.title
        else:
            try:
                metadata = self._lookup(
                    request,
                    media_type,
                    source,
                    media_id,
                    season_number,
                    episode_number,
                )
            except services.ProviderAPIError as error:
                if error.status_code == HTTP.NOT_FOUND:
                    return _state_error(
                        "Media not found.",
                        "MEDIA_NOT_FOUND",
                        HTTP.NOT_FOUND,
                    )
                return _state_error(
                    "Provider unavailable.",
                    "PROVIDER_UNAVAILABLE",
                    HTTP.SERVICE_UNAVAILABLE,
                    retryable=True,
                )
            if metadata is None:
                return _state_error(
                    "Media not found.",
                    "MEDIA_NOT_FOUND",
                    HTTP.NOT_FOUND,
                )
            title = metadata.get("title")

        rows = []
        if tracked:
            plays = fork_helpers.movie_plays_for_history(user_medias, media_type)
            rows = plays if plays is not None else list(user_medias)

        media = {
            "media_type": media_type,
            "source": source,
            "media_id": str(media_id),
            "title": title,
        }
        if season_number is not None:
            media["season_number"] = int(season_number)
        if episode_number is not None:
            media["episode_number"] = int(episode_number)
        return Response(
            {
                "media": media,
                "resolved": True,
                "tracked": tracked,
                "consumptions": serialize_data(
                    rows,
                    serializer_class=HistorySerializer,
                    many=True,
                ),
            },
            status=HTTP.OK,
        )

    @staticmethod
    def _lookup(request, media_type, source, media_id, season_number, episode_number):
        """Return catalog metadata for the item, or None for a missing episode."""
        language = metadata_resolution.metadata_language_default(request.user)
        if season_number is None:
            return services.get_media_metadata(
                media_type,
                media_id,
                source,
                language=language,
                user=request.user,
            )
        season = services.get_media_metadata(
            "season",
            media_id,
            source,
            [season_number],
            language=language,
        )
        if episode_number is None:
            return season
        for episode in season.get("episodes") or []:
            if str(episode.get("episode_number")) == str(episode_number):
                return {"title": episode.get("title") or episode.get("name")}
        return None


_STATE_ERRORS = {
    400: DetailErrorSerializer,
    404: DetailErrorSerializer,
    503: DetailErrorSerializer,
}


class MediaSeasonStateView(MediaStateView):
    """Season variant of MediaStateView."""

    @extend_schema(
        parameters=[MEDIA_TYPE_TV_ONLY_PARAM],
        operation_id="retrieveMediaSeasonState",
        responses=_STATE_ERRORS,
    )
    def get(self, request, media_type, source, media_id, season_number):
        """Return resolved/tracked flags and consumptions of one season."""
        return super().get(request, media_type, source, media_id, season_number)


class MediaEpisodeStateView(MediaStateView):
    """Episode variant of MediaStateView."""

    @extend_schema(
        parameters=[MEDIA_TYPE_TV_ONLY_PARAM],
        operation_id="retrieveMediaEpisodeState",
        responses=_STATE_ERRORS,
    )
    def get(
        self,
        request,
        media_type,
        source,
        media_id,
        season_number,
        episode_number,
    ):
        """Return resolved/tracked flags and consumptions of one episode."""
        return super().get(
            request,
            media_type,
            source,
            media_id,
            season_number,
            episode_number,
        )
