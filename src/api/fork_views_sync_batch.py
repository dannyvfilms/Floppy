# FORK: batch writes and one list of every play, for clients that mirror a
# library (#2785). Writes run in the background; each item goes through the
# single-item route's own view (see api.sync_batch).
import logging
from http import HTTPStatus as HTTP  # noqa: N814

from django.conf import settings
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import views as drf_views
from rest_framework.response import Response

from app.media_list_filters import MediaListFilterError, _Params, parse_since
from app.tasks_bulk_plays import sync_batch_task

from . import consumption_batch, plays, sync_batch
from .contract_serializers import (
    DetailErrorSerializer,
    PlayListResponseSerializer,
    SyncBatchRequestSerializer,
    SyncBatchResponseSerializer,
)
from .fork_views_consumption_batch import _store_receipts, _validate
from .fork_views_lists import _get_editable_list
from .helpers import paginate_data, parse_limit_offset

logger = logging.getLogger(__name__)

DEFAULT_MAX_ITEMS = 500
FINISHED = ("created", "skipped")
PLAYS_MAX_LIMIT = 1000


def max_items():
    """Return the per-request item cap of the sync batches."""
    return getattr(settings, "SYNC_BATCH_MAX_ITEMS", DEFAULT_MAX_ITEMS)


def _report(user, operation_id):
    results = sync_batch.results(user, operation_id)
    counts = {}
    for result in results:
        counts[result["result"]] = counts.get(result["result"], 0) + 1
    return {"operation_id": operation_id, "counts": counts, "results": results}


class SyncBatchView(drf_views.APIView):
    """Queue a batch of writes (POST) or read its results (GET)."""

    kind = ""

    def _items(self, request, items):
        """Stamp what the server decides, which is part of each item's digest."""
        return [{**item, "kind": self.kind} for item in items]

    def _submit(self, request):
        data = request.data
        if isinstance(data, dict):
            data = {**data, "execute": True}
        operation_id, _execute, items, error = _validate(data, limit=max_items())
        if error:
            return Response({"detail": error}, status=HTTP.BAD_REQUEST)
        items = self._items(request, items)
        digests = {i["client_ref"]: consumption_batch.item_digest(i) for i in items}
        conflict = _store_receipts(request.user, operation_id, digests)
        if conflict is not None:
            return conflict

        consumption_batch.release_stale(request.user, operation_id)
        stored = consumption_batch.operation_results(request.user, operation_id)
        if all(row["outcome"] in FINISHED for row in stored):
            return Response(_report(request.user, operation_id), status=HTTP.OK)
        task = sync_batch_task.delay(
            user_id=request.user.id,
            operation_id=operation_id,
            items=items,
            host=request.get_host(),
            secure=request.is_secure(),
        )
        return Response(
            {"operation_id": operation_id, "task_id": task.id},
            status=HTTP.ACCEPTED,
        )

    def _status(self, request, operation_id):
        report = _report(request.user, operation_id)
        if not report["results"]:
            return Response({"detail": "Operation not found."}, status=HTTP.NOT_FOUND)
        return Response(report, status=HTTP.OK)


_SUBMIT = {
    "request": SyncBatchRequestSerializer,
    "responses": {
        200: SyncBatchResponseSerializer,
        202: SyncBatchResponseSerializer,
        400: DetailErrorSerializer,
        409: DetailErrorSerializer,
    },
}
_STATUS = {
    "responses": {200: SyncBatchResponseSerializer, 404: DetailErrorSerializer},
}


def _batch_views(name, kind, **extra):
    """Return the submit view and the result view of one kind of batch."""

    @extend_schema(operation_id=f"submit{name}", **_SUBMIT)
    def post(self, request, **kwargs):
        """Queue up to 500 items; poll the operation for each item's result."""
        return self._submit(request)

    @extend_schema(operation_id=f"get{name}", **_STATUS)
    def get(self, request, operation_id, **kwargs):
        """Return each item's result and the counts per result."""
        return self._status(request, operation_id)

    submit = type(f"{name}View", (SyncBatchView,), {"kind": kind, "post": post, **extra})
    result = type(f"{name}ResultView", (SyncBatchView,), {"kind": kind, "get": get, **extra})
    submit.__module__ = result.__module__ = __name__
    return submit, result


def _list_items(self, request, items):
    list_id = int(self.kwargs["list_id"])
    return [{**item, "kind": self.kind, "list_id": list_id} for item in items]


def _list_submit(self, request):
    custom_list, error = _get_editable_list(request, self.kwargs["list_id"])
    if error:
        return error
    if custom_list.is_smart:
        return Response(
            {"detail": "Smart lists cannot be edited directly."},
            status=HTTP.BAD_REQUEST,
        )
    return SyncBatchView._submit(self, request)


PlayBatchView, PlayBatchResultView = _batch_views("PlayBatch", sync_batch.PLAYS_ADD)
PlayRemoveBatchView, PlayRemoveBatchResultView = _batch_views(
    "PlayRemoveBatch", sync_batch.PLAYS_REMOVE
)
CollectionBatchView, CollectionBatchResultView = _batch_views(
    "CollectionBatch", sync_batch.COLLECTION
)
RatingBatchView, RatingBatchResultView = _batch_views(
    "RatingBatch", sync_batch.RATINGS
)
ListItemBatchView, ListItemBatchResultView = _batch_views(
    "ListItemBatch",
    sync_batch.LIST_ITEMS,
    _items=_list_items,
    _submit=_list_submit,
)


class PlaysView(drf_views.APIView):
    """Every movie and episode play, as one paged list."""

    @extend_schema(
        operation_id="listPlays",
        parameters=[
            OpenApiParameter(
                "updated_since",
                str,
                description=(
                    "ISO 8601 date or datetime. Returns every play of each title "
                    "changed since then, and lists those titles in `titles`."
                ),
            ),
            OpenApiParameter("limit", int),
            OpenApiParameter("offset", int),
        ],
        responses={200: PlayListResponseSerializer, 400: DetailErrorSerializer},
    )
    def get(self, request):
        """List plays in a stable order; replace each listed title's plays."""
        limit, offset, error = parse_limit_offset(request)
        if error:
            return error
        if not 0 < limit <= PLAYS_MAX_LIMIT or offset < 0:
            return Response(
                {"detail": f"`limit` is 1 to {PLAYS_MAX_LIMIT}; `offset` is 0 or more."},
                status=HTTP.BAD_REQUEST,
            )
        # Taken first, so a change made while reading is seen again next time.
        synced_at = timezone.now()
        try:
            since = parse_since(_Params(request, strict=True), "updated_since")
        except MediaListFilterError as exc:
            return Response(
                {"detail": f"Invalid {exc.parameter}: {exc}"}, status=HTTP.BAD_REQUEST
            )
        titles = plays.changed_titles(request.user, since) if since else None
        count, rows = plays.page(request.user, titles, limit, offset)
        data = paginate_data(
            request, rows, limit, offset, total=count, already_sliced=True
        )
        data["synced_at"] = synced_at
        if titles is not None:
            data["titles"] = [
                {"media_type": media_type, "source": source, "media_id": media_id}
                for media_type, source, media_id in titles
            ]
        return Response(data)
