"""Explicit "Save as default" writes for list sort preferences (#1761).

Ordinary browsing of a list never reaches this view: a sort picked in the
Sort menu changes only the current view. These endpoints are the one place
a user says "remember this order" — for this list, for every list, or not
anymore (clear the override and inherit again).
"""

import json

from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST

from lists.models import CustomList
from lists.sort_preferences import (
    allowed_sorts,
    clean_sort_direction,
    clear_list_override,
    save_global_default,
    save_list_override,
    sort_preference_state,
)


def _request_data(request):
    if request.content_type and "application/json" in request.content_type:
        try:
            data = json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None
    return request.POST


def apply_sort_default(user, custom_list, data):
    """Validate and apply one save/clear request; return ``(state, error)``."""
    scope = str(data.get("scope") or "").strip()
    if scope == "clear":
        clear_list_override(user, custom_list)
        return sort_preference_state(user, custom_list), None
    if scope not in {"list", "global"}:
        return None, "Choose whether to save this sort for this list or for all lists."
    cleaned = clean_sort_direction(
        str(data.get("sort") or ""),
        str(data.get("direction") or ""),
        allowed=allowed_sorts(custom_list),
    )
    if cleaned is None:
        return None, "That sort is not available for this list."
    sort, direction = cleaned
    if scope == "list":
        save_list_override(user, custom_list, sort, direction)
    else:
        save_global_default(user, sort, direction)
    return sort_preference_state(user, custom_list), None


@require_POST
def list_sort_default(request, list_id):
    """Save or clear the requesting user's default sort for one list."""
    if not request.user.is_authenticated:
        return HttpResponseBadRequest("Authentication required")

    custom_list = get_object_or_404(
        CustomList.objects.select_related("owner").prefetch_related("collaborators", "viewers"),
        id=list_id,
    )
    if not custom_list.user_can_view(request.user):
        msg = "List not found"
        raise Http404(msg)

    data = _request_data(request)
    if data is None:
        return JsonResponse({"detail": "Invalid request body."}, status=400)
    state, error = apply_sort_default(request.user, custom_list, data)
    if error:
        return JsonResponse({"detail": error}, status=400)
    return JsonResponse(state)
