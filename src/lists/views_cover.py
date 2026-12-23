"""Views that choose a list's cover. Storage rules: ``docs/architecture/local-covers.md``."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from app import helpers, image_cache, local_covers
from app.cover_views import cover_from_request
from lists import covers
from lists.models import CustomList


def _editable_list(request, list_id):
    custom_list = get_object_or_404(CustomList, id=list_id)
    if not custom_list.user_can_edit(request.user):
        raise Http404
    return custom_list


@login_required
@require_POST
def update_list_cover(request, list_id):
    """Set the list's cover from a file, a link or one of its titles, or remove it."""
    custom_list = _editable_list(request, list_id)
    if request.POST.get("remove_cover"):
        value = ""
    else:
        try:
            value = cover_from_request(request)
        except local_covers.CoverError as error:
            messages.error(request, str(error))
            return helpers.redirect_back(request)
    covers.set_cover(custom_list, value)
    messages.success(request, gettext("Cover updated."))
    return helpers.redirect_back(request)


@login_required
@require_GET
def list_cover_candidates(request, list_id):
    """Return the picker tiles: the covers of the titles in the list."""
    found = covers.candidates(_editable_list(request, list_id))
    if request.GET.get("format") == "json":
        return JsonResponse({
            "candidates": [
                {**row, "image": image_cache.rewrite_image_url(row["image"])}
                for row in found
            ],
        })
    return render(
        request, "app/components/image_picker_tiles.html", {"candidates": found}
    )
