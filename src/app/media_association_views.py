"""Web Metadata-panel views for personal media associations (issue #1978).

Server-rendered fallback for the shared ``MetadataSection`` island: candidate
search returns a fragment whose rows post to ``association_add``, and each
existing association posts to ``association_remove``. All rules live in
``app.services.media_associations``.
"""

from django.contrib import messages
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from app import helpers
from app.models import Item, MediaAssociation
from app.services import media_associations as service


def _redirect(request, return_url):
    target = helpers.normalize_navigation_url(return_url)
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}
    ):
        return HttpResponseRedirect(target)
    return helpers.redirect_back(request)


def _source_item(request, item_id):
    item = get_object_or_404(Item, id=item_id)
    if not service.user_tracks_item(request.user, item):
        raise Http404
    return item


def _candidates(request, query, target_type):
    if target_type == "item":
        return service.candidate_items(query)
    if target_type == "person":
        return service.candidate_people(query)
    return service.candidate_items(query) + service.candidate_people(query)


@require_GET
def association_candidates(request, item_id):
    """Search known titles and people for the association picker."""
    item = _source_item(request, item_id)
    query = request.GET.get("q", "")
    target_type = request.GET.get("target_type", "")
    candidates = _candidates(request, query, target_type) if query.strip() else []
    return render(
        request,
        "app/components/association_candidates.html",
        {
            "source_item": item,
            "candidates": candidates,
            "return_url": request.GET.get("return_url", ""),
            "query": query,
        },
    )


@require_POST
def association_add(request, item_id):
    """Associate the tracked source item with one selected target."""
    item = _source_item(request, item_id)
    return_url = request.POST.get("return_url", "")
    target_type = request.POST.get("target_type", "")
    target_item = target_person = None
    if target_type == MediaAssociation.TargetKind.ITEM:
        target_item = service.find_item(
            request.POST.get("target_source", ""),
            request.POST.get("target_media_id", ""),
            request.POST.get("target_media_type") or None,
        )
        if target_item is None:
            messages.error(request, gettext("That title could not be found."))
            return _redirect(request, return_url)
    elif target_type == MediaAssociation.TargetKind.PERSON:
        target_person = service.find_person(
            request.POST.get("target_source", ""), request.POST.get("target_media_id", "")
        )
        if target_person is None:
            messages.error(request, gettext("That person could not be found."))
            return _redirect(request, return_url)
    try:
        service.add_association(
            request.user, item, target_type, target_item=target_item, target_person=target_person
        )
    except service.AssociationError as exc:
        messages.error(request, str(exc.messages[0]))
    else:
        messages.success(request, gettext("Association added."))
    return _redirect(request, return_url)


@require_POST
def association_remove(request, association_id):
    """Remove one of the signed-in viewer's associations."""
    return_url = request.POST.get("return_url", "")
    if service.remove_association(request.user, association_id):
        messages.success(request, gettext("Association removed."))
    else:
        messages.error(request, gettext("Association not found."))
    return _redirect(request, return_url)
