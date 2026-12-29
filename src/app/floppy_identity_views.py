from http import HTTPStatus
from urllib.parse import urlsplit
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required, login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseBadRequest
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.utils.text import slugify
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from app import views
from app.models import FloppyIdentity, Item, Season
from app.models.item import SHOW_MEDIA_TYPES
from app.services import metadata_resolution
from app.services.floppy_identity import (
    PUBLIC_DETAIL_SOURCES,
    can_view_identity,
    can_view_private_item,
    identity_controls,
    identity_for_item,
    record_key,
    resolve_identity,
    set_relationship,
    source_identities,
)
from app.services.identity_watches import (
    IdentityWatchError,
    record_addressed_watch,
    watch_summary,
)
from app.services.metadata_fields import archived_metadata_fields, field_edit_url
from integrations.external_references import set_playback_source_target
from integrations.models import ExternalReference
from users.templatetags.user_tags import user_datetime_format

_SALT = "app.canonical_detail_action"
_RELATION_ACTION = {
    ("link", "title"): "link",
    ("unlink", "title"): "unlink",
    ("link", "edition"): "link_edition",
    ("unlink", "edition"): "unlink_edition",
    ("link", "version"): "same_edition",
    ("unlink", "version"): "different_edition",
    ("link", "part"): "add_part",
    ("unlink", "part"): "remove_part",
}


def _context(request):
    public = not request.user.is_authenticated or request.GET.get("public_view") == "1"
    return None if public else request.user, request.GET.get("public_list")


def _detail_url(request, identity):
    url = reverse(
        "floppy_identity_detail",
        kwargs={"kind": identity.kind, "public_id": identity.pk},
    )
    query = request.get_full_path().partition("?")[2]
    return f"{url}?{query}" if query else url


def _redirect_detail(request, identity):
    response = redirect(_detail_url(request, identity))
    add_never_cache_headers(response)
    return response


def _one_stored_record(identities):
    """Open the one stored copy when the other addresses are its merged copies.

    A show, season or episode used to be storable under two library buckets.
    Merging the pair (0268) leaves the merged copy's address detached, and both
    addresses name the same catalog record. Genuinely different records, such as
    a switched provider or an episode order, still get the picker.
    """
    live = [identity for identity in identities if identity.item_id]
    if len(live) != 1 or any(
        identity.order_key or identity.library_media_type == "anime"
        for identity in identities
    ):
        return identities
    identity, item = live[0], live[0].item
    if (
        item.source,
        str(item.media_id),
        item.season_number,
        item.episode_number,
        item.episode_order_id,
    ) != (
        identity.source,
        str(identity.media_id),
        identity.season_number,
        identity.episode_number,
        None,
    ):
        return identities
    return live


def _tracked_anime_identity(viewer, source, media_type, series, season, episode):
    """Return the address of the viewer's season or episode in a grouped anime.

    Its season and episodes may sit in the TV child buckets (#2711), which the
    anime address does not search.
    """
    if viewer is None or media_type not in {"season", "episode"}:
        return None
    tracked = (
        Season.objects.filter(
            user=viewer,
            item__source=source,
            item__media_id=series,
            item__season_number=season,
            item__episode_order__isnull=True,
            related_tv__item__library_media_type="anime",
        )
        .select_related("item")
        .order_by("pk")
        .first()
    )
    if tracked is None:
        return None
    item = tracked.item
    if media_type == "episode":
        item = (
            Item.objects.in_series(item)
            .filter(media_type="episode", season_number=season, episode_number=episode)
            .first()
        )
    return identity_for_item(item)


def _legacy_detail(request, renderer, media_type, arguments):
    source = arguments["source"]
    series = arguments["media_id"]
    bucket = arguments.get("parent_media_type") or arguments.get("media_type")
    media_type = metadata_resolution.get_tracking_media_type(media_type, source=source)
    if media_type not in {"movie", "tv", "anime", "season", "episode"}:
        return renderer(request, **arguments)
    season = arguments.get("season_number")
    episode = arguments.get("episode_number")
    buckets = (
        ["anime"]
        if bucket == "anime"
        else [media_type, "tv"]
        if media_type in {"season", "episode"}
        else [media_type, "season"]
        if media_type == "tv"
        else [media_type]
    )
    addresses = source_identities(
        source, media_type, series, season_number=season, episode_number=episode
    ).filter(library_media_type__in=buckets)
    identities = list(addresses)
    if not identities:
        if source not in PUBLIC_DETAIL_SOURCES:
            if source != "manual" or media_type != "anime":
                raise Http404
            try:
                item = Item.objects.get(
                    source=source, media_type=media_type, media_id=series
                )
            except (Item.DoesNotExist, Item.MultipleObjectsReturned) as error:
                raise Http404 from error
            viewer, public_list = _context(request)
            if item.library_media_type != "anime" or not can_view_private_item(
                item, viewer, public_list=public_list
            ):
                raise Http404
            request.floppy_unpublished_item = item
        response = renderer(request, **arguments)
        if response.status_code != HTTPStatus.OK or request.GET.get("fragment"):
            return response
        identities = list(addresses.all())
        if not identities:
            return response
    viewer, public_list = _context(request)
    tracked = bucket == "anime" and _tracked_anime_identity(
        viewer, source, media_type, series, season, episode
    )
    # A deleted record must not stand in for the copy the viewer tracks.
    if tracked and all(i.pk == tracked.pk or not i.item_id for i in identities):
        identities = [tracked]
    visible = [
        identity
        for identity in identities
        if identity and can_view_identity(identity, viewer, public_list=public_list)
    ]
    if len(visible) > 1 and bucket != "anime" and media_type in SHOW_MEDIA_TYPES:
        visible = _one_stored_record(visible)
    if len(visible) == 1:
        if request.GET.get("fragment") and visible[0].item_id:
            request.floppy_identity = visible[0]
            return renderer(request, **arguments)
        return _redirect_detail(request, visible[0])
    if not visible:
        raise Http404
    request.floppy_controls = {
        "model": {
            "record_choices": [
                {
                    "title": identity.original_title,
                    "source": identity.source,
                    "floppy_id": str(identity.pk),
                    "url": _detail_url(request, identity),
                }
                for identity in visible
            ],
        },
    }
    response = render(
        request, "app/floppy_identity_records.html", {"public_view": viewer is None}
    )
    add_never_cache_headers(response)
    return response


@login_not_required
@require_GET
def legacy_media_detail(request, **kwargs):
    """Keep provider bookmarks usable when a title changes provider or splits."""
    return _legacy_detail(request, views.media_details, kwargs["media_type"], kwargs)


@login_not_required
@require_GET
def legacy_season_detail(request, **kwargs):
    """Resolve the native season address in its original library bucket."""
    return _legacy_detail(request, views.season_details, "season", kwargs)


@login_not_required
@require_GET
def legacy_episode_detail(request, **kwargs):
    """Resolve the native episode address in its original library bucket."""
    return _legacy_detail(request, views.episode_details, "episode", kwargs)


@login_not_required
@never_cache
@require_GET
def detail(request, kind, public_id):
    """Render the exact public identity through the existing detail page."""
    try:
        identity = resolve_identity(kind, public_id)
    except FloppyIdentity.DoesNotExist as error:
        raise Http404 from error
    viewer, public_list = _context(request)
    if not can_view_identity(identity, viewer, public_list=public_list):
        raise Http404
    request.floppy_identity = identity
    if not identity.item_id or not request.GET.get("fragment"):
        model = identity_controls(identity, viewer, public_list=public_list)
        if not identity.item_id:
            model["unavailable_title"] = identity.original_title
            selection = archived_metadata_fields(identity, viewer)
            model.update(
                metadata_archived=True,
                field_selection=selection["field_selection"],
                metadata_active_fields=sorted(selection["active_fields"]),
                provider_ratings={},
            )
            if selection["active"] and viewer and not viewer.is_demo:
                model["metadata_field_url_template"] = field_edit_url(identity)
            summary = watch_summary(identity, viewer)
            if summary.get("watch_count"):
                model["watch_count"] = summary["watch_count"]
                model["watches"] = [
                    {
                        "play_type": row["play_type"],
                        "play_id": row["play_id"],
                        "date_label": user_datetime_format(row["played_at"], viewer),
                    }
                    for row in summary["watches"]
                ]
        props = {"model": model}
        if viewer and any(model["identity_actions"].values()):
            props.update(
                action=reverse("floppy_identity_action", args=[kind, public_id]),
                csrf=get_token(request),
                token=signing.dumps(
                    [viewer.pk, str(public_id), kind, model["watch_operation_id"]],
                    salt=_SALT,
                ),
            )
        elif viewer and model.get("metadata_field_url_template"):
            props["csrf"] = get_token(request)
        if item := identity.item:
            props["record"] = record_key(
                item.source,
                identity.kind,
                item.media_id,
                item.season_number,
                item.episode_number,
            )
        request.floppy_controls = props
    if not identity.item_id:
        return render(
            request, "app/floppy_identity_records.html", {"public_view": viewer is None}
        )
    item = identity.item
    args = {
        "source": item.source,
        "media_id": item.media_id,
        "title": slugify(item.title) or "item",
    }
    if kind in {"season", "episode"}:
        args["season_number"] = item.season_number
        args["parent_media_type"] = (
            "anime" if item.library_media_type == "anime" else "tv"
        )
        if kind == "episode":
            return views.episode_details(
                request, **args, episode_number=item.episode_number
            )
        return views.season_details(request, **args)
    return views.media_details(
        request,
        **args,
        media_type="anime" if item.library_media_type == "anime" else item.media_type,
    )


@login_required
@require_POST
def action(request, kind, public_id):
    """Apply an authorized signed HTML form to the exact addressed title."""
    try:
        viewer, signed_id, signed_kind, operation = signing.loads(
            request.POST["intent"], salt=_SALT, max_age=86400
        )
    except (KeyError, signing.BadSignature, ValueError):
        return HttpResponseBadRequest(
            _("Open the record again to confirm this action.")
        )
    if (viewer, signed_id, signed_kind) != (request.user.pk, str(public_id), kind):
        raise PermissionDenied
    try:
        identity = resolve_identity(kind, public_id)
        if not can_view_identity(identity, request.user):
            raise Http404
        command = request.POST.get("action")
        if command == "watch":
            edition = None
            if request.POST.get("edition"):
                edition = resolve_identity(kind, UUID(request.POST["edition"]))
                if not can_view_identity(edition, request.user):
                    raise Http404
            record_addressed_watch(
                request.user, identity, edition, operation_id=operation
            )
            messages.success(request, _("Watch recorded."))
        elif request.user.is_demo:
            raise PermissionDenied
        elif request.POST.get("relationship") == "source":
            if (
                command not in {"link", "unlink"}
                or request.POST.get("scope") != "personal"
                or not identity.item_id
            ):
                return HttpResponseBadRequest(_("Choose a personal source record."))
            try:
                reference_id = int(request.POST.get("source_reference_id", ""))
                set_playback_source_target(
                    request.user,
                    reference_id,
                    identity.item if command == "link" else None,
                    addressed=identity,
                )
            except (ValueError, ExternalReference.DoesNotExist) as error:
                raise Http404 from error
            messages.success(request, _("Source record updated."))
        else:
            relation = _RELATION_ACTION.get((command, request.POST.get("relationship")))
            scope = request.POST.get("scope")
            if not relation or scope not in {"personal", "shared"}:
                return HttpResponseBadRequest(_("Choose a relationship and a scope."))
            value = request.POST.get("target", "").strip()
            if "/floppy/" in value:
                value = urlsplit(value).path.rstrip("/").rsplit("/", 1)[-1]
            target = FloppyIdentity.objects.get(pk=UUID(value))
            if not can_view_identity(target, request.user):
                raise Http404
            set_relationship(
                request.user, identity, target, relation, shared=scope == "shared"
            )
            messages.success(request, _("Record links updated."))
    except FloppyIdentity.DoesNotExist as error:
        raise Http404 from error
    except IdentityWatchError as error:
        labels = {
            "edition_required": _("Choose an edition for this watch."),
            "invalid_edition": _("This edition is no longer linked to the record."),
            "missing_source": _("The original catalog record is no longer available."),
            "unsupported_watch": _("Record a watch on a movie or an episode."),
            "watch_conflict": _("The watch conflicts with an existing entry."),
        }
        messages.error(
            request, labels.get(error.code, _("The watch could not be recorded."))
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    except ValueError:
        messages.error(request, _("Enter a valid Floppy ID."))
    return _redirect_detail(request, identity)
