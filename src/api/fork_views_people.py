# FORK: person and studio profile endpoints for the native app. They run the
# web profile views (`app.people_views`) and return their JSON contract, so the
# filter, sort and credit logic has one owner.
import json
import logging
from http import HTTPStatus as HTTP  # noqa: N814

from django.http import HttpResponseBadRequest
from django.urls import reverse
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework import views as drf_views
from rest_framework.response import Response

from app import cache_utils, credit_ages, favorites, people_views, search_filters
from app.models import Person, PersonTag, Tag
from app.providers import services
from lists import director_lists
from lists.models import CustomList, CustomListPerson

from .contract_serializers import DetailErrorSerializer

logger = logging.getLogger(__name__)

PERSON_FILTER_PARAMS = (
    "department",
    "year",
    "genre",
    "implied_genre",
    "source",
    "rating",
    "collection",
    "adult_mode",
    "sort",
    "direction",
)


def _profile_response(request, view, *args):
    """Run a web profile view as JSON and relay its contract."""
    http_request = getattr(request, "_request", request)
    http_request.user = request.user
    query = http_request.GET.copy()
    query["format"] = "json"
    http_request.GET = query
    try:
        response = view(http_request, *args, "profile")
    except services.ProviderNotConfiguredError as exc:
        logger.warning("Profile provider failed: %s", exc)
        # Say which provider needs credentials so a client can link to its settings.
        return Response(
            {
                "detail": str(exc),
                "errors": {
                    "provider": exc.provider,
                    "provider_label": exc.provider_label,
                    "settings_path": reverse("provider_detail", kwargs={"slug": exc.provider}),
                },
            },
            status=HTTP.BAD_GATEWAY,
        )
    except services.ProviderAPIError as exc:
        logger.warning("Profile provider failed: %s", exc)
        return Response(
            {"detail": f"{exc.provider_label} is currently unavailable."},
            status=HTTP.BAD_GATEWAY,
        )
    if isinstance(response, HttpResponseBadRequest):
        return Response({"detail": response.content.decode()}, status=HTTP.BAD_REQUEST)
    if response.status_code != HTTP.OK:
        return Response({"detail": "Profile not available."}, status=response.status_code)
    return Response(json.loads(response.content), status=HTTP.OK)


# /api/v1/people/[source]/[person_id]/
class PersonView(drf_views.APIView):
    """A person or author profile with the filmography toolbar state."""

    @extend_schema(
        operation_id="getPerson",
        parameters=[
            OpenApiParameter(name=name, type=str, location=OpenApiParameter.QUERY)
            for name in PERSON_FILTER_PARAMS
        ],
        responses={200: dict, 400: DetailErrorSerializer, 502: DetailErrorSerializer},
    )
    def get(self, request, source, person_id):
        """Return hero, counts, watched and filmography credits, and filters."""
        return _profile_response(request, people_views.person_detail, source, person_id)


# /api/v1/people/[source]/[person_id]/credit-age/
class PersonCreditAgeView(drf_views.APIView):
    """How old a person was at the title a cast or crew card belongs to."""

    @extend_schema(
        operation_id="getPersonCreditAge",
        parameters=[
            OpenApiParameter(
                name="event_date", type=str, location=OpenApiParameter.QUERY
            ),
        ],
        responses={200: dict},
    )
    def get(self, request, source, person_id):
        """Return the card's age label, or an empty one when dates are unknown."""
        label = credit_ages.cast_age_label(source, person_id, request.user, request.query_params)
        return Response({"ageLabel": label})


# /api/v1/people/search/
class PersonSearchView(drf_views.APIView):
    """Find TMDB people by name, for the search page's People filter."""

    @extend_schema(
        operation_id="searchPeople",
        parameters=[
            OpenApiParameter(
                name="query",
                type=str,
                location=OpenApiParameter.QUERY,
                description="Person name to search (minimum two characters).",
            ),
        ],
        responses={200: dict, 502: DetailErrorSerializer},
    )
    def get(self, request):
        """Return bounded, normalized TMDB person matches."""
        query = str(request.query_params.get("query") or "").strip()
        try:
            people = search_filters.find_people(query)
        except services.ProviderAPIError as exc:
            logger.warning("People search provider failed: %s", exc)
            return Response(
                {"detail": "TMDB is currently unavailable."},
                status=HTTP.BAD_GATEWAY,
            )
        return Response({"query": query, "people": people}, status=HTTP.OK)


# /api/v1/studios/[source]/[studio_id]/
class StudioView(drf_views.APIView):
    """A studio profile with its credited titles."""

    @extend_schema(
        operation_id="getStudio",
        responses={200: dict, 404: DetailErrorSerializer},
    )
    def get(self, request, source, studio_id):
        """Return hero, counts and credited titles for a studio."""
        return _profile_response(request, people_views.studio_detail, source, studio_id)


def _saved_person(source, person_id):
    """Return the stored person row for a profile, or None."""
    return Person.objects.filter(source=source, source_person_id=str(person_id)).first()


# /api/v1/people/[source]/[person_id]/lists/
class PersonListsView(drf_views.APIView):
    """The lists a person is saved on, for the viewer."""

    @extend_schema(operation_id="getPersonLists", responses={200: dict, 404: DetailErrorSerializer})
    def get(self, request, source, person_id):
        """Return the viewer's lists that hold this person."""
        person = _saved_person(source, person_id)
        if person is None:
            return Response({"detail": "Person not found."}, status=HTTP.NOT_FOUND)
        list_ids = CustomListPerson.objects.filter(
            person=person,
            custom_list__in=CustomList.objects.get_user_lists(request.user),
        ).values_list("custom_list_id", flat=True)
        return Response({"results": [{"list_id": list_id} for list_id in list_ids]})


# /api/v1/people/tmdb/[person_id]/director-list/
class PersonDirectorListView(drf_views.APIView):
    """Follow a director with a list of their films that updates daily."""

    @extend_schema(
        operation_id="followDirector",
        request=None,
        responses={200: dict, 404: DetailErrorSerializer, 502: DetailErrorSerializer},
    )
    def post(self, request, person_id):
        """Create or reuse the viewer's list for this TMDB director."""
        try:
            with services.interactive_request_scope():
                custom_list = director_lists.follow(request.user, person_id)
        except services.ProviderAPIError as exc:
            logger.warning("Director list provider failed: %s", exc)
            return Response(
                {"detail": f"{exc.provider_label} is currently unavailable."},
                status=HTTP.BAD_GATEWAY,
            )
        if custom_list is None:
            return Response(
                {"detail": "No directed films found."}, status=HTTP.NOT_FOUND
            )
        return Response(
            {"listId": custom_list.id, "url": custom_list.get_absolute_url()}
        )


# /api/v1/people/[source]/[person_id]/lists/[list_id]/
class PersonListDetailView(drf_views.APIView):
    """Save a person on a list, or take them off it."""

    def _resolve(self, request, source, person_id, list_id):
        person = _saved_person(source, person_id)
        if person is None:
            return None, None, Response({"detail": "Person not found."}, status=HTTP.NOT_FOUND)
        custom_list = CustomList.objects.filter(id=list_id).first()
        if custom_list is None or not custom_list.user_can_view(request.user):
            return None, None, Response({"detail": "List not found."}, status=HTTP.NOT_FOUND)
        if not custom_list.user_can_edit(request.user) or custom_list.is_smart:
            return None, None, Response({"detail": HTTP.FORBIDDEN.phrase}, status=HTTP.FORBIDDEN)
        return person, custom_list, None

    @extend_schema(request=None, responses={204: None, 403: DetailErrorSerializer, 404: DetailErrorSerializer})
    def put(self, request, source, person_id, list_id):
        """Add the person to the list; saving twice is harmless."""
        person, custom_list, error = self._resolve(request, source, person_id, list_id)
        if error:
            return error
        CustomListPerson.objects.get_or_create(
            custom_list=custom_list,
            person=person,
            defaults={"added_by": request.user},
        )
        return Response(status=HTTP.NO_CONTENT)

    @extend_schema(responses={204: None, 403: DetailErrorSerializer, 404: DetailErrorSerializer})
    def delete(self, request, source, person_id, list_id):
        """Remove the person from the list."""
        person, custom_list, error = self._resolve(request, source, person_id, list_id)
        if error:
            return error
        CustomListPerson.objects.filter(custom_list=custom_list, person=person).delete()
        return Response(status=HTTP.NO_CONTENT)


_PERSON_TAG_STATE = inline_serializer(
    name="PersonTagState",
    fields={
        "favorited": serializers.BooleanField(),
        "tags": serializers.ListField(child=serializers.DictField()),
    },
)


# /api/v1/people/[source]/[person_id]/favorite/
class PersonFavoriteView(drf_views.APIView):
    """Read or set the caller's favorite state for a person.

    A person favorite is membership of the same reserved tag that media
    favorites use, so the heart and the tag editor always agree.
    """

    @extend_schema(operation_id="getPersonFavorite", responses={200: _PERSON_TAG_STATE, 404: DetailErrorSerializer})
    def get(self, request, source, person_id):
        """Return the viewer's tags on this person and whether it is a favorite."""
        person = _saved_person(source, person_id)
        if person is None:
            return Response({"detail": "Person not found."}, status=HTTP.NOT_FOUND)
        return Response(favorites.person_tag_state(request.user, person))

    @extend_schema(
        operation_id="setPersonFavorite",
        request=inline_serializer(
            name="PersonFavoriteWrite",
            fields={"favorited": serializers.BooleanField()},
        ),
        responses={200: _PERSON_TAG_STATE, 400: DetailErrorSerializer, 404: DetailErrorSerializer},
    )
    def post(self, request, source, person_id):
        """Set the favorite state (not a toggle, so a retry is harmless)."""
        person = _saved_person(source, person_id)
        if person is None:
            return Response({"detail": "Person not found."}, status=HTTP.NOT_FOUND)
        favorited = request.data.get("favorited")
        if not isinstance(favorited, bool):
            return Response(
                {"detail": "'favorited' must be true or false."},
                status=HTTP.BAD_REQUEST,
            )
        favorites.set_favorite(request.user, person, favorited)
        return Response(favorites.person_tag_state(request.user, person))


# /api/v1/people/[source]/[person_id]/tags/
class PersonTagsView(drf_views.APIView):
    """The viewer's tags, marked with the ones on this person."""

    @extend_schema(operation_id="getPersonTags", responses={200: _PERSON_TAG_STATE, 404: DetailErrorSerializer})
    def get(self, request, source, person_id):
        """Return every tag the viewer owns and whether each is on the person."""
        person = _saved_person(source, person_id)
        if person is None:
            return Response({"detail": "Person not found."}, status=HTTP.NOT_FOUND)
        return Response(favorites.person_tag_state(request.user, person))


# /api/v1/people/[source]/[person_id]/tags/[tag_id]/
class PersonTagDetailView(drf_views.APIView):
    """Put a tag on a person, or take it off."""

    def _resolve(self, request, source, person_id, tag_id):
        person = _saved_person(source, person_id)
        if person is None:
            return None, None, Response({"detail": "Person not found."}, status=HTTP.NOT_FOUND)
        # Another account's tag id is indistinguishable from a missing one.
        tag = Tag.objects.filter(id=tag_id, user=request.user).first()
        if tag is None:
            return None, None, Response({"detail": "Tag not found."}, status=HTTP.NOT_FOUND)
        return person, tag, None

    @extend_schema(request=None, responses={200: _PERSON_TAG_STATE, 404: DetailErrorSerializer})
    def put(self, request, source, person_id, tag_id):
        """Add the tag to the person; adding twice is harmless."""
        person, tag, error = self._resolve(request, source, person_id, tag_id)
        if error:
            return error
        PersonTag.objects.get_or_create(tag=tag, person=person)
        cache_utils.clear_library_view_caches(request.user.id, cache_utils.TAGS)
        return Response(favorites.person_tag_state(request.user, person))

    @extend_schema(responses={200: _PERSON_TAG_STATE, 404: DetailErrorSerializer})
    def delete(self, request, source, person_id, tag_id):
        """Take the tag off the person."""
        person, tag, error = self._resolve(request, source, person_id, tag_id)
        if error:
            return error
        PersonTag.objects.filter(tag=tag, person=person).delete()
        cache_utils.clear_library_view_caches(request.user.id, cache_utils.TAGS)
        return Response(favorites.person_tag_state(request.user, person))
