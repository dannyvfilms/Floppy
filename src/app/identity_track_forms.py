from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

from django import forms
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import Resolver404, get_script_prefix, resolve, reverse
from django.utils.translation import gettext as _

from app.models import FloppyIdentity, MoviePlay, Status
from app.services import reviews as review_service
from app.services import watch_together
from app.services.floppy_identity import (
    can_view_identity,
    edition_identities,
    member_item_ids,
    resolve_identity,
    source_identities,
)
from app.services.identity_watches import IdentityWatchError, record_addressed_watch
from users import rating_scales

_SALT = "app.addressed_track_form"


def track_identity(
    request, return_url, source, media_type, media_id, season=None, episode=None
):
    """Recognize a canonical entry dialog while leaving other return routes alone."""
    if media_type not in {"movie", "anime", "episode"} or not return_url:
        return None
    try:
        path = urlsplit(unquote(return_url))
    except ValueError:
        return None
    route = path.path.removeprefix(get_script_prefix().rstrip("/"))
    if path.scheme or path.netloc or not route.startswith("/floppy/"):
        return None
    try:
        match = resolve(route)
    except Resolver404:
        return None
    if match.url_name != "floppy_identity_detail" or match.kwargs["kind"] not in {
        "movie",
        "episode",
    }:
        return None
    try:
        identity = resolve_identity(**match.kwargs)
    except FloppyIdentity.DoesNotExist as error:
        raise Http404 from error
    if not can_view_identity(identity, request.user):
        raise PermissionDenied
    if (
        identity.source != source
        or identity.media_type != media_type
        or str(identity.media_id) != str(media_id)
        or str(identity.season_number or 0) != str(season or 0)
        or str(identity.episode_number or 0) != str(episode or 0)
    ):
        members = member_item_ids(identity, request.user)
        if (
            not source_identities(
                source,
                media_type,
                media_id,
                season_number=season if media_type == "episode" else None,
                episode_number=episode,
            )
            .filter(item_id__in=members)
            .exists()
        ):
            return None
    return identity


def add_watch_fields(form, identity, viewer):
    """Use the existing shared and no-JavaScript form field renderers."""
    form.fields["floppy_watch_intent"] = forms.CharField(
        widget=forms.HiddenInput,
        initial=signing.dumps([viewer.pk, str(identity.pk), str(uuid4())], salt=_SALT),
    )
    editions = [
        choice
        for choice in edition_identities(identity, viewer)
        if can_view_identity(choice, viewer)
    ]
    if len(editions) > 1:
        form.fields["floppy_edition"] = forms.ChoiceField(
            label=_("Edition for a new watch"),
            required=False,
            choices=[
                ("", _("Choose an edition")),
                *(
                    (str(choice.pk), f"{choice.original_title} ({choice.source})")
                    for choice in editions
                ),
            ],
        )


def save_addressed_form(request, form, identity):
    """Commit a new completed entry and its original address in one transaction."""
    data = form.cleaned_data
    if (
        not identity or data.get("status") != Status.COMPLETED.value
        or (identity.kind == "movie" and data.get("end_date") is None)
    ):
        return None
    try:
        viewer, anchor, operation = signing.loads(
            request.POST.get("floppy_watch_intent", ""), salt=_SALT, max_age=86400
        )
    except (ValueError, signing.BadSignature):
        return HttpResponseBadRequest(_("Open the entry form again to add a watch."))
    if (viewer, anchor) != (request.user.pk, str(identity.pk)):
        raise PermissionDenied
    entry = {
        key: data[key]
        for key in ("start_date", "score", "notes", "entry_source", "progress")
        if key in data and data[key] is not None
    }
    try:
        edition_id = request.POST.get("floppy_edition")
        edition = (
            resolve_identity(identity.kind, UUID(edition_id)) if edition_id else None
        )
        with transaction.atomic():
            play, created = record_addressed_watch(
                request.user,
                identity,
                edition,
                played_at=data.get("end_date"),
                undated=data.get("end_date") is None,
                operation_id=operation,
                entry=entry,
            )
            target = play.movie if isinstance(play, MoviePlay) else play
            watch_together.share_entry(
                request.user, play, watch_together.parse_people(request.POST.get("watched_with"))
            )
            if created and review_service.assign_submitted(target, request.POST):
                target.save(
                    update_fields=["review_visibility", "review_contains_spoilers"]
                )
            result = getattr(form, "_criteria_result", None)
            if created and result:
                rating_scales.save_entry_rating(
                    request.user,
                    target,
                    result["values"],
                    result["computed"],
                    manual=result["manual"],
                )
    except (ValueError, FloppyIdentity.DoesNotExist) as error:
        message = (
            _("Choose an available edition to record this watch.")
            if (
                not isinstance(error, IdentityWatchError)
                or error.code in {"edition_required", "invalid_edition"}
            )
            else _("This watch could not be recorded. Open the entry form again.")
        )
        return HttpResponse(message, status=409)
    destination = reverse("floppy_identity_detail", args=[identity.kind, identity.pk])
    if request.headers.get("HX-Request"):
        return HttpResponse(status=204, headers={"HX-Redirect": destination})
    return redirect(destination)
