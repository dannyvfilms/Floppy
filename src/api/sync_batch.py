"""Apply one item of a sync batch (#2785).

A batch item must behave exactly like the single-item request it replaces, so
each one is run through that route's own view instead of a second copy of its
rules. The receipts, claims and resume behaviour are the consumption batch's
(``api.consumption_batch``).
"""

import logging
from dataclasses import dataclass
from functools import partial
from http import HTTPStatus as HTTP  # noqa: N814
from urllib.parse import urlencode

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from app.helpers import parse_completion_datetime
from app.models import (
    Episode,
    MediaTypes,
    Sources,
    Status,
)
from app.providers import services
from app.services import metadata_resolution

from . import (
    consumption_batch,
    fork_helpers,
    fork_views,
    fork_views_metadata,
    plays,
    views,
)
from .consumption_batch import ClaimLostError, Outcome
from .fork_views_tracking import MediaEpisodeWatchView, MediaMovieWatchView

logger = logging.getLogger(__name__)

PLAYS_ADD = "plays_add"
PLAYS_REMOVE = "plays_remove"
COLLECTION = "collection"
RATINGS = "ratings"
LIST_ITEMS = "list_items"

# What the caller reads -> what the receipt stores. Failed items stay retryable
# by resubmitting; the others are final.
RESULTS = {
    "created": Outcome.CREATED,
    "updated": Outcome.CREATED,
    "removed": Outcome.CREATED,
    "already_exists": Outcome.SKIPPED,
    "skipped": Outcome.SKIPPED,
    "not_found": Outcome.FAILED,
    "failed": Outcome.FAILED,
}

MOVIE = MediaTypes.MOVIE.value
TV = MediaTypes.TV.value
SEASON = MediaTypes.SEASON.value
EPISODE = MediaTypes.EPISODE.value

COLLECTION_FIELDS = (
    "resolution",
    "hdr",
    "is_3d",
    "audio_codec",
    "audio_channels",
    "bitrate",
    "collected_at",
)


class ItemError(Exception):
    """This item could not be applied; carries its result."""

    result = "failed"

    def __init__(self, reason, *, retryable=False):
        """Store the reason and whether a resubmit may succeed."""
        super().__init__(reason)
        self.payload = {
            "result": self.result,
            "reason": reason,
            "retryable": retryable,
        }


class ItemNotFoundError(ItemError):
    """The title, play or entry the item names does not exist."""

    result = "not_found"


@dataclass
class Job:
    """Who the batch runs for, and the host its request came in on."""

    user: object
    host: str
    secure: bool


def _reason(data):
    if not isinstance(data, dict):
        return "The request was refused."
    detail = data.get("detail") or "The request was refused."
    errors = data.get("errors")
    return f"{detail} {errors}" if errors else str(detail)


def _call(job, view_class, method, kwargs, *, data=None, query=None):
    """Run one existing API view as the batch's owner; raise unless it worked."""
    query = {key: value for key, value in (query or {}).items() if value}
    path = "/api/v1/batch-item/" + (f"?{urlencode(query)}" if query else "")
    factory = APIRequestFactory()
    options = {"HTTP_HOST": job.host, "secure": job.secure}
    if data is not None:
        options["format"] = "json"
    request = getattr(factory, method)(path, data, **options)
    force_authenticate(request, user=job.user)
    view = view_class.as_view(throttle_classes=[])
    response = view(request, **{key: str(value) for key, value in kwargs.items()})
    status = response.status_code
    if status < HTTP.BAD_REQUEST:
        return response
    if status == HTTP.NOT_FOUND:
        raise ItemNotFoundError(_reason(response.data))
    retryable = status >= HTTP.INTERNAL_SERVER_ERROR or status == HTTP.TOO_MANY_REQUESTS
    raise ItemError(_reason(response.data), retryable=retryable)


def _text(spec, name):
    value = spec.get(name)
    return value.strip() if isinstance(value, str) else ""


def _bucket(media_type, library):
    """Return the library to address a tracked row by.

    A TV show's seasons and episodes are not stored under "tv", so only "anime"
    narrows them.
    """
    if media_type in (SEASON, EPISODE) and library != MediaTypes.ANIME.value:
        return ""
    return library


def _number(spec, name):
    value = spec.get(name)
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    msg = f"`{name}` must be a whole number."
    raise ItemError(msg)


def _title(spec, allowed):
    """Return ``(media_type, route_media_type, source, media_id)`` for an item."""
    media_type = _text(spec, "media_type")
    if media_type not in allowed:
        msg = f"`media_type` must be one of: {', '.join(allowed)}."
        raise ItemError(msg)
    source = _text(spec, "source")
    media_id = spec.get("media_id")
    if isinstance(media_id, int) and not isinstance(media_id, bool):
        media_id = str(media_id)
    if not source:
        msg = "`source` is required."
        raise ItemError(msg)
    if not isinstance(media_id, str) or not media_id or "/" in media_id:
        msg = "`media_id` is required."
        raise ItemError(msg)
    route_type = TV if media_type in (SEASON, EPISODE) else media_type
    return media_type, route_type, source, media_id


def _route_kwargs(spec, media_type, route_type, source, media_id):
    kwargs = {"media_type": route_type, "source": source, "media_id": media_id}
    if media_type in (SEASON, EPISODE):
        kwargs["season_number"] = _number(spec, "season_number")
    if media_type == EPISODE:
        kwargs["episode_number"] = _number(spec, "episode_number")
    return kwargs


def _warm_metadata(media_type, source, media_id, kwargs, job):
    """Read the provider before the write transaction opens.

    The view reads it again from the cache, so the database writer is not held
    during a network call, and an unreachable provider is reported as such.
    """
    if source == Sources.MANUAL.value or media_type == MediaTypes.ANIME.value:
        return
    if media_type == MOVIE:
        args = (MOVIE, media_id, source)
    elif media_type == TV:
        args = (TV, media_id, source)
    else:
        args = ("tv_with_seasons", media_id, source, [kwargs["season_number"]])
    try:
        services.get_media_metadata(
            *args,
            language=metadata_resolution.metadata_language_default(job.user),
        )
    except services.ProviderAPIError as error:
        if error.status_code == HTTP.NOT_FOUND:
            msg = "Not found at the provider."
            raise ItemNotFoundError(msg) from error
        msg = f"Could not reach {error.provider_label}."
        raise ItemError(msg, retryable=True) from error


def _play_target(spec):
    media_type, route_type, source, media_id = _title(spec, (MOVIE, EPISODE))
    kwargs = _route_kwargs(spec, media_type, route_type, source, media_id)
    return media_type, source, media_id, kwargs


def _prepare_play_add(job, spec):
    media_type, source, media_id, kwargs = _play_target(spec)
    skip = spec.get("skip_if_watched", False)
    if not isinstance(skip, bool):
        msg = "`skip_if_watched` must be true or false."
        raise ItemError(msg)
    _warm_metadata(media_type, source, media_id, kwargs, job)

    def apply():
        library = _text(spec, "library_media_type")
        recorded = plays.title_plays(job.user, media_type, source, media_id, kwargs, library)
        external_id = _text(spec, "external_id")
        replay = external_id and any(p["external_id"] == external_id for p in recorded)
        if skip and not replay and plays.is_watched(
            job.user, media_type, source, media_id, kwargs, library
        ):
            return {"result": "skipped", "reason": "Already watched."}
        data = {
            key: spec[key]
            for key in ("end_date", "external_id", "undated", "library_media_type")
            if key in spec
        }
        view = MediaMovieWatchView if media_type == MOVIE else MediaEpisodeWatchView
        response = _call(job, view, "post", kwargs, data=data)
        return {
            "result": "created" if response.status_code == HTTP.CREATED else "already_exists",
            "consumption_id": response.data.get("consumption_id"),
            "record_type": "movie_play" if media_type == MOVIE else EPISODE,
        }

    return apply


def _remove_by_id(job, media_type, kwargs, library, consumption_id, record_type):
    query = {"library_media_type": _bucket(media_type, library)}
    if media_type == MOVIE:
        if record_type == "movie_play":
            query["record_type"] = record_type
        view = views.MediaConsumptionEntryDetailView
    else:
        view = views.MediaEpisodeConsumptionEntryDetailView
    _call(
        job,
        view,
        "delete",
        {**kwargs, "consumption_id": consumption_id},
        query=query,
    )


def _prepare_play_remove(job, spec):
    media_type, source, media_id, kwargs = _play_target(spec)
    library = _text(spec, "library_media_type")
    external_id = _text(spec, "external_id")
    consumption_id = record_type = None
    if spec.get("consumption_id") is not None:
        consumption_id = _number(spec, "consumption_id")
        record_type = _text(spec, "record_type")
        allowed = ("movie_play", MOVIE) if media_type == MOVIE else (EPISODE,)
        if record_type not in allowed:
            msg = f"`record_type` must be one of: {', '.join(allowed)}."
            raise ItemError(msg)

    def apply():
        target, target_type = consumption_id, record_type
        if target is None and library:
            # The watch routes do not take a library, so find the play here.
            recorded = plays.title_plays(
                job.user, media_type, source, media_id, kwargs, library
            )
            if external_id:
                recorded = [p for p in recorded if p["external_id"] == external_id]
            if not recorded:
                msg = "No such play."
                raise ItemNotFoundError(msg)
            latest = plays.latest(recorded)
            target, target_type = latest["consumption_id"], latest["record_type"]
        if target is not None:
            _remove_by_id(job, media_type, kwargs, library, target, target_type)
        else:
            view = MediaMovieWatchView if media_type == MOVIE else MediaEpisodeWatchView
            _call(job, view, "delete", kwargs, query={"external_id": external_id})
        left = plays.title_plays(job.user, media_type, source, media_id, kwargs, library)
        return {"result": "removed", "remaining_plays": len(left)}

    return apply


def _prepare_collection(job, spec):
    media_type, route_type, source, media_id = _title(spec, (MOVIE, EPISODE))
    kwargs = _route_kwargs(spec, media_type, route_type, source, media_id)
    action = _text(spec, "action") or "set"
    if action not in ("set", "remove"):
        msg = "`action` must be `set` or `remove`."
        raise ItemError(msg)
    query = {"library_media_type": _text(spec, "library_media_type")}
    if action == "set":
        _warm_metadata(media_type, source, media_id, kwargs, job)

    def apply():
        if action == "remove":
            if spec.get("all") is True:
                query["all"] = "true"
            _call(job, fork_views.MediaCollectionView, "delete", kwargs, query=query)
            return {"result": "removed"}
        data = {key: spec[key] for key in COLLECTION_FIELDS if key in spec}
        if "format" in spec:
            # `media_type` already names the title here, so the copy's is `format`.
            data["media_type"] = spec["format"]
        response = _call(
            job, fork_views.MediaCollectionView, "put", kwargs, data=data, query=query
        )
        return {
            "result": "created" if response.status_code == HTTP.CREATED else "updated",
            "id": response.data.get("id"),
        }

    return apply


def _scored_at(spec):
    if spec.get("scored_at") in (None, ""):
        return None
    try:
        return parse_completion_datetime(spec["scored_at"])
    except (TypeError, ValueError) as error:
        msg = "`scored_at` must be an ISO 8601 date or datetime."
        raise ItemError(msg) from error


def _rate_episode(job, spec, kwargs, source, media_id, score, when):
    started = timezone.now()
    _call(
        job,
        fork_views_metadata.MediaEpisodeScoreView,
        "patch",
        kwargs,
        data={"score": score},
        query={
            "library_media_type": _bucket(EPISODE, _text(spec, "library_media_type"))
        },
    )
    if when and score is not None:
        # The rows just stamped (which may sit under the show's other provider),
        # plus the addressed ones when the score itself did not change.
        Episode.ratings.filter(
            Q(scored_at__gte=started)
            | Q(
                related_season__item__source=source,
                related_season__item__media_id=media_id,
                item__season_number=kwargs["season_number"],
                item__episode_number=kwargs["episode_number"],
            ),
            related_season__user=job.user,
        ).update(scored_at=when)
    return {"result": "updated"}


def _tracked(job, spec, media_type, source, media_id, kwargs):
    return fork_helpers.viewer_media(
        job.user,
        media_id,
        media_type,
        source,
        season_number=kwargs.get("season_number"),
        library_media_type=_bucket(media_type, _text(spec, "library_media_type"))
        or None,
    )


def _prepare_rating(job, spec):
    media_type, route_type, source, media_id = _title(spec, (MOVIE, TV, SEASON, EPISODE))
    kwargs = _route_kwargs(spec, media_type, route_type, source, media_id)
    if "score" not in spec:
        msg = "`score` is required (a number, or null to clear)."
        raise ItemError(msg)
    score = spec["score"]
    when = _scored_at(spec)
    library = _text(spec, "library_media_type")
    if score is not None:
        _warm_metadata(media_type, source, media_id, kwargs, job)

    def apply():
        if media_type == EPISODE:
            return _rate_episode(job, spec, kwargs, source, media_id, score, when)
        result = "updated"
        rows = _tracked(job, spec, media_type, source, media_id, kwargs)
        if not rows:
            if score is None:
                msg = "Not tracked, so there is no rating to clear."
                raise ItemNotFoundError(msg)
            # Rating an untracked title starts tracking it as Planning.
            if media_type == SEASON:
                from app.fork_services_episode import resolve_or_create_season

                resolve_or_create_season(
                    job.user,
                    media_id,
                    source,
                    kwargs["season_number"],
                    library,
                    status=Status.PLANNING.value,
                )
            else:
                data = {"source": source, "media_id": media_id, "score": score}
                if library:
                    data["library_media_type"] = library
                _call(
                    job,
                    views.MediaTypeListView,
                    "post",
                    {"media_type": media_type},
                    data=data,
                )
            result = "created"
        if result == "updated" or media_type == SEASON:
            view = (
                views.MediaSeasonDetailView
                if media_type == SEASON
                else views.MediaDetailView
            )
            _call(
                job,
                view,
                "patch",
                kwargs,
                data={"score": score},
                query={"library_media_type": _bucket(media_type, library)},
            )
        if when and score is not None:
            rows = _tracked(job, spec, media_type, source, media_id, kwargs)
            row = rows[0]
            # A save, not an update(), so Statistics and the pages hear of it.
            row.scored_at = when
            row.save(update_fields=["scored_at"])
        return {"result": result}

    return apply


def _prepare_list_item(job, spec):
    media_type, route_type, source, media_id = _title(spec, MediaTypes.values)
    kwargs = _route_kwargs(spec, media_type, route_type, source, media_id)
    kwargs["list_id"] = spec["list_id"]
    action = _text(spec, "action") or "add"
    if action not in ("add", "remove"):
        msg = "`action` must be `add` or `remove`."
        raise ItemError(msg)
    library = _text(spec, "library_media_type")
    view = {
        SEASON: views.MediaSeasonListDetailView,
        EPISODE: views.MediaEpisodeListDetailView,
    }.get(media_type, views.MediaListDetailView)
    if action == "add" and media_type in (MOVIE, TV, SEASON, EPISODE):
        _warm_metadata(media_type, source, media_id, kwargs, job)

    def apply():
        if action == "remove":
            _call(job, view, "delete", kwargs, query={"library_media_type": library})
            return {"result": "removed"}
        data = {"library_media_type": library} if library else {}
        try:
            _call(job, view, "put", kwargs, data=data)
        except ItemError as error:
            if error.payload["reason"] == "Media already in the list.":
                return {"result": "already_exists"}
            raise
        return {"result": "created"}

    return apply


PREPARERS = {
    PLAYS_ADD: _prepare_play_add,
    PLAYS_REMOVE: _prepare_play_remove,
    COLLECTION: _prepare_collection,
    RATINGS: _prepare_rating,
    LIST_ITEMS: _prepare_list_item,
}


def _store(row, claim_token, payload):
    consumption_id = payload.pop("consumption_id", None)
    return consumption_batch._finish(
        row.pk,
        claim_token,
        RESULTS[payload["result"]],
        consumption_id,
        payload,
    )


def apply_item(job, user, row, spec, claim_token):
    """Write one item and its receipt in one transaction."""
    try:
        apply = PREPARERS[spec["kind"]](job, spec)
        with transaction.atomic():
            if not consumption_batch._still_owns(row.pk, claim_token):
                raise ClaimLostError
            if not _store(row, claim_token, apply()):
                raise ClaimLostError
    except ItemError as error:
        # Raised inside the block, so anything the route half wrote is undone.
        _store(row, claim_token, dict(error.payload))


def run(user, operation_id, specs, *, host, secure):
    """Process every unfinished item of a sync batch operation."""
    job = Job(user=user, host=host, secure=secure)
    return consumption_batch.run_batch(
        user, operation_id, specs, apply=partial(apply_item, job)
    )


def results(user, operation_id):
    """Return the per-item results of a sync batch operation."""
    rows = []
    for stored in consumption_batch.operation_results(user, operation_id):
        detail = stored.get("detail") or {}
        result = detail.get("result")
        row = {"client_ref": stored["client_ref"]}
        if result is None:
            if detail.get("reason") == "error":
                row.update(
                    result="failed", reason=detail.get("detail"), retryable=True
                )
            else:
                row["result"] = stored["outcome"]
        else:
            row.update(detail)
        if "consumption_id" in stored:
            row["consumption_id"] = stored["consumption_id"]
        rows.append(row)
    return rows
