# FORK: /api/v1/ratings/ — the Ratings page: coverage, the unrated and rated
# lists, titles to compare against, agreement with other people, and the write.
# The reads live in app.ratings_page so web and native share them; URL wiring is
# in fork_urls.py.
from http import HTTPStatus as HTTP  # noqa: N814

from django.core.exceptions import ObjectDoesNotExist
from django.utils.translation import gettext
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import views as drf_views
from rest_framework.response import Response

from api.helpers import validate_episode_score
from app import ratings_page
from app.models import BasicMedia, Episode, MediaTypes, Status
from app.services.episode_scores import rate_episode
from integrations.state.ratings import rating_edit
from users import rating_scales

SCOPE_PARAMETERS = [
    OpenApiParameter("media_types", str, description="Comma list of media types."),
    OpenApiParameter(
        "tv_level",
        str,
        enum=list(ratings_page.TV_LEVELS),
        description="Whether TV counts as shows, seasons or episodes.",
    ),
    OpenApiParameter(
        "range",
        str,
        enum=list(ratings_page.RANGES),
        default=ratings_page.DEFAULT_RANGE,
        description="When the title was consumed, not when it was rated.",
    ),
    OpenApiParameter("start_date", str, description="YYYY-MM-DD, instead of range."),
    OpenApiParameter("end_date", str, description="YYYY-MM-DD, instead of range."),
    OpenApiParameter("statuses", str, description="Comma list of statuses."),
]
RATEABLE = {*ratings_page.MODELS, *ratings_page.TV_LEVELS}
FINISHED = (Status.COMPLETED.value,)
MAX_SCORE = 10


def _int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value, default=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if 0 <= number <= MAX_SCORE else default


def _bad_request(detail):
    return Response({"detail": detail}, status=HTTP.BAD_REQUEST)


# /api/v1/ratings/coverage/
class RatingCoverageView(drf_views.APIView):
    """How much of what the viewer finished has a rating."""

    @extend_schema(
        operation_id="getRatingCoverage",
        parameters=SCOPE_PARAMETERS,
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        """Return totals overall and per media type, with the filter options."""
        scope = ratings_page.scope_from_params(
            request.user, request.query_params, default_statuses=FINISHED
        )
        return Response(ratings_page.build_coverage(request.user, scope))


# /api/v1/ratings/
class RatingsView(drf_views.APIView):
    """The viewer's unrated or rated titles, and the rating write."""

    @extend_schema(
        operation_id="listRatings",
        parameters=[
            *SCOPE_PARAMETERS,
            OpenApiParameter(
                "state", str, enum=list(ratings_page.STATES), default="unrated"
            ),
            OpenApiParameter(
                "sort", str, enum=list(ratings_page.SORTS), default="consumed"
            ),
            OpenApiParameter("direction", str, enum=["asc", "desc"], default="desc"),
            OpenApiParameter("score_min", float, description="Stored 0-10 score."),
            OpenApiParameter("score_below", float, description="Stored 0-10 score."),
            OpenApiParameter("search", str),
            OpenApiParameter("seed", int, description="Keeps a random order."),
            OpenApiParameter("show", int, description="Episodes of one tracked show."),
            OpenApiParameter("season", int, description="Episodes of one season."),
            OpenApiParameter("offset", int, default=0),
            OpenApiParameter("limit", int, default=ratings_page.DEFAULT_LIMIT),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        """Return one page of titles."""
        params = request.query_params
        state = "rated" if params.get("state") == "rated" else "unrated"
        sort = params.get("sort")
        scope = ratings_page.scope_from_params(
            request.user,
            params,
            default_statuses=() if state == "rated" else FINISHED,
        )
        return Response(
            ratings_page.build_ratings(
                request.user,
                scope,
                state=state,
                sort=sort if sort in ratings_page.SORTS else "consumed",
                descending=params.get("direction") != "asc",
                score_min=_float(params.get("score_min")),
                score_below=_float(params.get("score_below")),
                search=params.get("search", ""),
                seed=_int(params.get("seed"), 0),
                offset=_int(params.get("offset"), 0),
                limit=_int(params.get("limit"), ratings_page.DEFAULT_LIMIT),
            )
        )

    @extend_schema(
        operation_id="rateTitle",
        request=OpenApiTypes.OBJECT,
        responses={
            200: OpenApiTypes.OBJECT,
            400: OpenApiTypes.OBJECT,
            404: OpenApiTypes.OBJECT,
        },
    )
    @rating_edit
    def post(self, request):
        """Rate one of the viewer's tracked titles.

        Body: ``kind`` and ``instance_id`` from a list row, with ``score``
        (stored 0-10, or null to clear) or ``criteria`` for a custom scale.
        The media PATCH routes do the same for one title, but they also load
        provider metadata for their reply, which is too slow back to back.
        """
        kind = request.data.get("kind")
        if kind not in RATEABLE:
            return _bad_request(gettext("Unsupported media type."))
        if "score" not in request.data and "criteria" not in request.data:
            return _bad_request(gettext("Send a score or criteria."))
        score, error_response = validate_episode_score(request.data.get("score"))
        if error_response:
            return error_response
        body = {
            key: request.data[key]
            for key in ("criteria", "score_is_manual")
            if key in request.data
        }
        body["score"] = None if score is None else round(score, 1)
        instance_id = _int(request.data.get("instance_id"))
        try:
            media = (
                Episode.objects.select_related("item", "related_season").get(
                    pk=instance_id, related_season__user=request.user
                )
                if kind == MediaTypes.EPISODE.value
                else BasicMedia.objects.get_media(request.user, kind, instance_id)
            )
        except ObjectDoesNotExist:
            return Response(
                {"detail": gettext("Media not found or not tracked.")}, status=HTTP.NOT_FOUND
            )
        if kind == MediaTypes.EPISODE.value:
            # Episodes keep no criteria, only the score they work out to.
            _pending, error = rating_scales.criteria_from_body(request.user, body)
            if error:
                return _bad_request(error)
            # A rating belongs to the episode, so every play of it gets the score.
            rate_episode(
                media.related_season,
                media.item.episode_number,
                body["score"],
                item=media.item,
            )
            return Response(
                {"score": None if body["score"] is None else float(body["score"])}
            )
        pending, error = rating_scales.criteria_from_body(request.user, body, media)
        if error:
            return _bad_request(error)
        media.score = body["score"]
        media._pending_entry_rating = pending
        media.save()
        return Response({"score": None if media.score is None else float(media.score)})


# /api/v1/ratings/references/
class RatingReferencesView(drf_views.APIView):
    """Rated titles to weigh a new rating against."""

    @extend_schema(
        operation_id="forgetRatingReference",
        request=OpenApiTypes.OBJECT,
        responses={204: None, 400: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        """Note a title the viewer did not remember, so it is offered less."""
        item_id = _int(request.data.get("item_id"))
        if item_id is None:
            return _bad_request(gettext("Send item_id."))
        ratings_page.remember_forgotten(request.user, item_id)
        return Response(status=HTTP.NO_CONTENT)

    @extend_schema(
        operation_id="listRatingReferences",
        parameters=[
            OpenApiParameter("media_type", str, required=True),
            OpenApiParameter("kind", str, required=True),
            OpenApiParameter("item_id", int, required=True),
            OpenApiParameter(
                "score",
                float,
                description="Required, except with compare, which then starts "
                "from the viewer's middle rating.",
            ),
            OpenApiParameter(
                "compare", bool, description="Pick a title to compare against."
            ),
            OpenApiParameter("low", float, description="Only scores above this."),
            OpenApiParameter("high", float, description="Only scores below this."),
            OpenApiParameter("exclude", str, description="Comma list of item ids."),
            OpenApiParameter("limit", int, default=ratings_page.REFERENCE_LIMIT),
        ],
        responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        """Return titles near a score, the most alike first."""
        params = request.query_params
        comparing = params.get("compare") == "1"
        media_type, kind = params.get("media_type"), params.get("kind")
        item_id, score = _int(params.get("item_id")), _float(params.get("score"))
        if (
            media_type not in ratings_page.MODELS
            or kind not in RATEABLE
            or item_id is None
            or (score is None and not (comparing and not params.get("score")))
        ):
            return _bad_request(gettext("Send media_type, kind, item_id and score."))
        limit = _int(params.get("limit"), ratings_page.REFERENCE_LIMIT)
        return Response(
            ratings_page.build_references(
                request.user,
                media_type=media_type,
                kind=kind,
                item_id=item_id,
                score=score,
                comparing=comparing,
                low=_float(params.get("low")),
                high=_float(params.get("high")),
                exclude=[
                    number
                    for part in params.get("exclude", "").split(",")
                    if (number := _int(part)) is not None
                ],
                limit=max(1, min(limit, ratings_page.MAX_LIMIT)),
            )
        )


# /api/v1/ratings/agreement/
class RatingAgreementView(drf_views.APIView):
    """How the viewer's ratings compare with audiences and critics."""

    @extend_schema(
        operation_id="getRatingAgreement",
        parameters=[
            *SCOPE_PARAMETERS,
            OpenApiParameter(
                "against", str, enum=list(ratings_page.AGAINST), default="audience"
            ),
            OpenApiParameter(
                "titles",
                str,
                enum=list(ratings_page.TITLES),
                default="rated",
                description="With finished, each chart also carries the curves of "
                "everything finished. Averages stay on titles both sides rated.",
            ),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        """Compare scores for the same titles only."""
        params = request.query_params
        against, titles = params.get("against"), params.get("titles")
        return Response(
            ratings_page.build_agreement(
                request.user,
                ratings_page.scope_from_params(request.user, params),
                against=against if against in ratings_page.AGAINST else "audience",
                titles=titles if titles in ratings_page.TITLES else "rated",
            )
        )
