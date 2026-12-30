"""List management action views.

Covers CRUD, column preferences, the modal, item toggle and release-year fetch.

None of these views render the list detail page — they mutate state or return
small fragments. The read-heavy detail views live in views_list_detail.py and
views_smart_list.py; the browse views live in views_list_browse.py.
"""

import contextlib
import json
import logging
import os
import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required, login_required
from django.core.cache import cache
from django.db import OperationalError, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, ngettext
from django.views.decorators.http import require_GET, require_POST

from app import helpers
from app.columns import sanitize_column_prefs
from app.db_retry import is_contention_error, is_lock_error
from app.discover import tab_cache as discover_tab_cache
from app.library_query.adapters import (
    SMART_RULES_CURRENT_SEMANTICS,
    SMART_RULES_SEMANTICS_KEY,
)
from app.log_safety import exception_summary
from app.models import Item, MediaTypes, Sources, Status
from app.providers import services
from app.redis_diagnosis import queue_failure_message
from app.services import metadata_resolution
from app.services import music as music_services
from app.services.manual_access import openable_item, openable_item_or_404
from app.templatetags.app_tags import media_type_readable_plural
from integrations.upload_staging import (
    enqueue_staged_task,
    stage_uploaded_file,
    staging_failure_message,
)
from lists import metadata_refresh, smart_rules
from lists import tasks as list_tasks
from lists.editor import posted_list_form_data
from lists.forms import CustomListForm
from lists.models import (
    CustomList,
    CustomListItem,
    ListActivity,
    ListActivityType,
    list_membership_item_ids,
)
from lists.views_helpers import (
    _build_list_url_template,
    _list_item_title_fields_from_metadata,
    _maybe_backfill_episode_title,
    list_has_item_identity,
    list_metadata_language,
    new_manual_list_items,
)
from users.models import ListDetailSortChoices, MediaSortChoices

logger = logging.getLogger(__name__)


@require_POST
def update_list_table_columns(request, list_reference):
    """Persist list-table column prefs without overwriting regular media-list prefs."""
    if not request.user.is_authenticated:
        return HttpResponseBadRequest("Authentication required")

    custom_list = CustomList.objects.get_by_reference(list_reference)
    if custom_list is None or not custom_list.user_can_view(request.user):
        msg = gettext("List not found")
        raise Http404(msg)

    media_type = request.POST.get("media_type_key", "all")
    if media_type != "all" and media_type not in MediaTypes.values:
        media_type = "all"

    raw_order = request.POST.get("order", "[]")
    raw_hidden = request.POST.get("hidden", "[]")

    try:
        parsed_order = json.loads(raw_order)
    except json.JSONDecodeError:
        parsed_order = []
    try:
        parsed_hidden = json.loads(raw_hidden)
    except json.JSONDecodeError:
        parsed_hidden = []

    order = (
        [value for value in parsed_order if isinstance(value, str)]
        if isinstance(parsed_order, list)
        else []
    )
    hidden = (
        [value for value in parsed_hidden if isinstance(value, str)]
        if isinstance(parsed_hidden, list)
        else []
    )

    valid_sorts = {choice[0] for choice in ListDetailSortChoices.choices}
    current_sort = request.POST.get("sort", ListDetailSortChoices.DATE_ADDED)
    if current_sort not in valid_sorts:
        current_sort = ListDetailSortChoices.DATE_ADDED

    clean_order, clean_hidden = sanitize_column_prefs(
        media_type=media_type,
        current_sort=current_sort,
        user=request.user,
        table_type="list",
        order=order,
        hidden=hidden,
    )

    request.user.update_column_prefs(
        media_type=media_type,
        table_type="list",
        order=clean_order,
        hidden=clean_hidden,
    )

    response = HttpResponse(status=204)
    response["HX-Trigger"] = json.dumps({"refreshTableColumns": True})
    return response


def _posted(request, wants_json):
    """Return the posted settings; the React form names people by username."""
    if wants_json:
        return posted_list_form_data(request.POST)
    return request.POST, ""


def _saved_json(custom_list):
    return JsonResponse(
        {"success": True, "id": custom_list.id, "url": custom_list.get_absolute_url()}
    )


def _rejected_json(form):
    field, errors = next(iter(form.errors.items()))
    return JsonResponse(
        {"success": False, "field": field, "error": str(errors[0])}, status=400
    )


@require_POST
def create(request):
    """Create a new custom list.

    With ``format=json`` the modal gets a machine-readable result: a rejected
    form is a 400 with the first error, not a redirect that looks like success.
    """
    wants_json = request.POST.get("format") == "json"
    data, unknown = _posted(request, wants_json)
    if unknown:
        return JsonResponse({"success": False, "error": unknown}, status=400)
    form = CustomListForm(data, user=request.user)
    if form.is_valid():
        custom_list = form.save(commit=False)
        custom_list.owner = request.user
        custom_list.save()
        form.save_m2m()
        logger.info("%s list created successfully.", custom_list)
        ListActivity.objects.create(
            custom_list=custom_list,
            user=request.user,
            activity_type=ListActivityType.LIST_CREATED,
        )
        if wants_json:
            return _saved_json(custom_list)
        if custom_list.is_smart and request.POST.get("smart_create_flow"):
            return redirect(
                f"{reverse('list_detail', args=[custom_list.public_reference])}?edit_smart_rules=1",
            )
    else:
        logger.error(form.errors.as_json())
        if wants_json:
            return _rejected_json(form)
        helpers.form_error_messages(form, request)
    return helpers.redirect_back(request)


def _build_share_view_name(media_type, normalized_rules):
    """Build a short, human-readable name for a Share View smart list."""
    parts = [media_type_readable_plural(media_type)]

    statuses = normalized_rules.get("status") or []
    if statuses:
        parts.append(", ".join(Status(value).label for value in statuses))

    sort_value = normalized_rules.get("sort")
    if sort_value:
        with contextlib.suppress(ValueError):
            parts.append(f"sorted by {MediaSortChoices(sort_value).label}")

    return "; ".join(parts)


@login_required
@require_POST
def share_view(request):
    """Create (or reuse) a public smart list snapshotting the current view."""
    media_type = request.POST.get("media_type", "")
    if media_type not in MediaTypes.values:
        return HttpResponseBadRequest("Invalid media type")

    normalized = smart_rules.normalize_rule_payload(request.POST, request.user)
    smart_media_types = [media_type]
    smart_filters = {
        key: normalized.get(key, smart_rules.SMART_FILTER_DEFAULTS[key])
        for key in smart_rules.SMART_FILTER_KEYS
    }
    # A snapshot of a media-list view evaluates the way that view does.
    smart_filters[SMART_RULES_SEMANTICS_KEY] = str(SMART_RULES_CURRENT_SEMANTICS)

    existing = CustomList.objects.filter(
        owner=request.user,
        is_smart=True,
        visibility="public",
        smart_media_types=smart_media_types,
        smart_filters=smart_filters,
    ).first()

    if existing:
        custom_list = existing
    else:
        custom_list = CustomList.objects.create(
            name=_build_share_view_name(media_type, normalized),
            owner=request.user,
            visibility="public",
            is_smart=True,
            smart_media_types=smart_media_types,
            smart_filters=smart_filters,
        )
        ListActivity.objects.create(
            custom_list=custom_list,
            user=request.user,
            activity_type=ListActivityType.LIST_CREATED,
        )
        list_tasks.sync_smart_list_task.delay(custom_list.id)

    return JsonResponse({"url": custom_list.get_absolute_url()})


@login_required
@require_POST
def smart_rules_update(request, list_id):
    """Persist smart list rules and sync list membership."""
    custom_list = get_object_or_404(CustomList, id=list_id)
    if not custom_list.user_can_edit(request.user):
        return HttpResponse(status=403)
    if not custom_list.is_smart:
        return JsonResponse({"error": "This list is not a smart list."}, status=400)

    payload = request.POST
    content_type = request.headers.get("Content-Type", "")
    if "application/json" in content_type:
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid JSON payload."}, status=400)

    normalized = smart_rules.normalize_rule_payload(payload, custom_list.owner)
    custom_list.smart_media_types = normalized["media_types"]
    custom_list.smart_excluded_media_types = []
    custom_list.smart_filters = smart_rules.saved_filters(normalized, custom_list)
    custom_list.save(
        update_fields=[
            "smart_media_types",
            "smart_excluded_media_types",
            "smart_filters",
        ],
    )
    custom_list.sync_smart_items()

    return JsonResponse(
        {
            "items_count": custom_list.items.count(),
            "rules": normalized,
        },
    )


@require_POST
def edit(request):
    """Edit an existing custom list."""
    list_id = request.POST.get("list_id")
    custom_list = get_object_or_404(CustomList, id=list_id)
    wants_json = request.POST.get("format") == "json"
    if custom_list.user_can_edit(request.user):
        data, unknown = _posted(request, wants_json)
        if unknown:
            return JsonResponse({"success": False, "error": unknown}, status=400)
        form = CustomListForm(data, instance=custom_list, user=request.user)
        if form.is_valid():
            form.save()
            logger.info("%s list edited successfully.", custom_list)
            ListActivity.objects.create(
                custom_list=custom_list,
                user=request.user,
                activity_type=ListActivityType.LIST_EDITED,
            )
            if wants_json:
                return _saved_json(custom_list)
        else:
            logger.error(form.errors.as_json())
            if wants_json:
                return _rejected_json(form)
            helpers.form_error_messages(form, request)
    else:
        if custom_list.user_can_view(request.user):
            return HttpResponse(status=403)
        messages.error(
            request, gettext("You do not have permission to edit this list.")
        )
    return helpers.redirect_back(request)


@login_required
@require_POST
def refresh_metadata(request, list_id):
    """Queue a refresh of every title in the list from its provider."""
    custom_list = get_object_or_404(CustomList, id=list_id)
    if not custom_list.user_can_edit(request.user):
        raise Http404
    try:
        state, started = metadata_refresh.start(custom_list, request.user)
    except Exception as error:
        logger.warning(
            "list_metadata_refresh_queue_failed list_id=%s error=%s",
            custom_list.pk,
            exception_summary(error),
        )
        messages.error(
            request,
            queue_failure_message(
                error,
                gettext("The sync could not be queued."),
                gettext("Check that the background worker is running."),
                settings.CELERY_BROKER_URL,
            ),
        )
        return helpers.redirect_back(request)
    message = metadata_refresh.describe(state, started)
    (messages.success if started else messages.info)(request, message)
    return helpers.redirect_back(request)


@require_GET
def edit_form(request, list_id):
    """Render the edit-list modal fragment for a single list, on demand.

    The /lists page fetches it when the user opens a card's settings, so the
    page does not carry one form per list.
    """
    custom_list = get_object_or_404(CustomList, id=list_id)
    if not custom_list.user_can_edit(request.user):
        return HttpResponse(status=403)

    return render(
        request,
        "lists/components/list_form.html",
        {
            "custom_list": custom_list,
            "editor_open": True,
            "list_url_template": _build_list_url_template(request),
        },
    )


@require_POST
def delete(request):
    """Delete a custom list."""
    list_id = request.POST.get("list_id")
    custom_list = get_object_or_404(CustomList, id=list_id)
    if custom_list.user_can_delete(request.user):
        custom_list.delete()
        logger.info("%s list deleted successfully.", custom_list)
        return redirect("lists")

    messages.error(request, gettext("You do not have permission to delete this list."))
    return helpers.redirect_back(request)


@require_POST
def import_list_csv(request):
    """Import a single custom list from an uploaded CSV file."""
    csv_file = request.FILES.get("csv_file")
    if not csv_file:
        messages.error(request, gettext("Select a CSV file to import."))
        return redirect("lists")

    try:
        staged_file = str(stage_uploaded_file(csv_file))
    except OSError as error:
        logger.exception("Could not stage custom list CSV upload")
        messages.error(request, staging_failure_message(error))
        return redirect("lists")

    try:
        enqueue_staged_task(
            list_tasks.import_list_csv_task,
            request.user.id,
            staged_file,
            "new",
            staged_paths=(staged_file,),
        )
    except Exception as error:
        logger.exception("Could not queue custom list CSV import")
        messages.error(
            request,
            queue_failure_message(
                error,
                "The list import could not be queued.",
                "Try again.",
                settings.CELERY_BROKER_URL,
            ),
        )
        return redirect("lists")

    messages.info(request, gettext("List import started in the background."))
    return redirect("lists")


@require_GET
def lists_modal(
    request,
    source,
    media_type,
    media_id,
    season_number=None,
    episode_number=None,
):
    """Return the modal showing all custom lists and allowing to add to them."""
    tracking_media_type = metadata_resolution.get_tracking_media_type(
        media_type,
        source=source,
    )
    if tracking_media_type == MediaTypes.PODCAST.value:
        from app.services.podcast_import import resolve_show_for_media_id

        show = resolve_show_for_media_id(media_id, source=source)
        if show is not None:
            media_id = show.podcast_uuid
    if (
        tracking_media_type == MediaTypes.MUSIC.value
        and source == Sources.MUSICBRAINZ.value
    ):
        media_id = music_services.fold_album_media_id(request.user, media_id)
    lookup = {
        "media_id": media_id,
        "source": source,
        "media_type": tracking_media_type,
        "season_number": season_number,
        "episode_number": episode_number,
    }
    if metadata_resolution.is_grouped_anime_route(media_type, source=source):
        lookup["library_media_type"] = MediaTypes.ANIME.value

    try:
        item = Item.objects.get(**lookup)
        with services.interactive_request_scope():
            _maybe_backfill_episode_title(
                item,
                force=True,
                language=list_metadata_language(request.user),
            )
    except Item.MultipleObjectsReturned:
        item = Item.objects.filter(**lookup).first()
    except Item.DoesNotExist:
        # An album page's id is not a MusicBrainz recording, so the provider
        # cannot describe it; the album row we already hold can.
        album = (
            music_services.album_for_media_id(media_id, user=request.user)
            if tracking_media_type == MediaTypes.MUSIC.value
            and source == Sources.MUSICBRAINZ.value
            else None
        )
        if album:
            metadata = {
                "title": album.title,
                "image": album.image or settings.IMG_NONE,
            }
        else:
            with services.interactive_request_scope():
                metadata = services.get_media_metadata(
                    media_type,
                    media_id,
                    source,
                    [season_number],
                    episode_number,
                    language=list_metadata_language(request.user),
                )
        item = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=tracking_media_type,
            season_number=season_number,
            episode_number=episode_number,
            library_media_type=metadata.get("library_media_type") or media_type,
            image=metadata["image"],
            **_list_item_title_fields_from_metadata(tracking_media_type, metadata),
        )

    custom_lists = CustomList.objects.get_user_lists_with_item(request.user, item)
    if hasattr(custom_lists, "filter"):
        custom_lists = custom_lists.filter(
            Q(owner=request.user) | Q(collaborators=request.user),
            is_smart=False,
        )
    else:
        custom_lists = [
            custom_list
            for custom_list in custom_lists
            if not getattr(custom_list, "is_smart", False)
        ]
    custom_lists = list(custom_lists)
    on_list_count = sum(
        1 for custom_list in custom_lists if getattr(custom_list, "has_item", False)
    )

    all_lists = custom_lists
    selected_tag = (request.GET.get("tag") or "").strip()

    unique_tags = sorted(
        {
            tag.strip()
            for custom_list in custom_lists
            for tag in (custom_list.tags or [])
            if isinstance(tag, str) and tag.strip()
        },
        key=str.lower,
    )

    if selected_tag:
        selected_tag_folded = selected_tag.casefold()
        custom_lists = [
            custom_list
            for custom_list in custom_lists
            if any(
                isinstance(tag, str) and tag.strip().casefold() == selected_tag_folded
                for tag in (custom_list.tags or [])
            )
        ]

    if request.GET.get("format") == "json":
        return JsonResponse(
            {
                "itemId": item.id,
                "title": item.title or "",
                "lists": [
                    {
                        "id": custom_list.id,
                        "name": custom_list.name,
                        "hasItem": bool(getattr(custom_list, "has_item", False)),
                        "tags": [
                            tag.strip()
                            for tag in (custom_list.tags or [])
                            if isinstance(tag, str) and tag.strip()
                        ],
                    }
                    for custom_list in all_lists
                ],
                "tags": unique_tags,
                "selectedTag": selected_tag,
                "toggleUrl": reverse("list_item_toggle"),
                "createUrl": reverse("list_create"),
                "csrfToken": get_token(request),
            },
        )

    return render(
        request,
        "lists/components/fill_lists.html",
        {
            "item": item,
            "custom_lists": custom_lists,
            "list_tags": unique_tags,
            "selected_list_tag": selected_tag,
            "on_list_count": on_list_count,
        },
    )


def _list_item_toggle_error_response(*, busy=False, as_json=False):
    """Return an empty HTMX response that only triggers an error toast.

    htmx doesn't swap the response body for 4xx/5xx status codes by
    default, so the button stays exactly as it was — accurate, since
    nothing committed — while HX-Trigger still fires the toast regardless
    of swap/status.
    """
    if busy:
        status = 503
        message = gettext("The database is busy right now, so nothing changed. Please try again.")
    else:
        status = 500
        message = (
            gettext("Couldn't update this list. Please try again. If it "
            "keeps happening, file a bug report from "
            "Settings > Advanced.")
        )
    if as_json:
        return JsonResponse({"success": False, "error": message}, status=status)
    response = HttpResponse(status=status)
    response["HX-Trigger"] = json.dumps(
        {"showToast": {"message": message, "type": "error"}},
    )
    return response


# SQLite reports a stale read snapshot as "database is locked" at once, without
# waiting out busy_timeout, so a couple of quick retries clear it. A lock that
# already waited the full timeout is a long writer, and retrying only doubles
# the wait.
LIST_TOGGLE_ATTEMPTS = 3
LIST_TOGGLE_QUICK_FAILURE_SECONDS = 1.0


def _toggle_list_membership(custom_list, item, user):
    """Add or remove ``item`` and record the activity in one transaction."""
    with transaction.atomic():
        CustomListItem.objects.lock_custom_lists([custom_list.id])
        memberships = list(CustomListItem.objects.filter(
            custom_list=custom_list,
            item_id__in=list_membership_item_ids(item, user),
        ).select_related("item").order_by("-list_item_id"))
        if memberships:
            for membership in memberships:
                membership.delete()
                ListActivity.objects.create(
                    custom_list=custom_list, user=user,
                    activity_type=ListActivityType.ITEM_REMOVED, item=membership.item,
                )
            return False
        if list_has_item_identity(custom_list, item, viewer=user):
            return True
        CustomListItem.objects.create(custom_list=custom_list, item=item, added_by=user)
        ListActivity.objects.create(
            custom_list=custom_list,
            user=user,
            activity_type=ListActivityType.ITEM_ADDED,
            item=item,
        )
    return True


@require_POST
def list_item_toggle(request):
    """Add or remove an item from a custom list."""
    item_id = request.POST["item_id"]
    custom_list_id = request.POST["custom_list_id"]
    as_json = request.POST.get("format") == "json"

    item = openable_item_or_404(request.user, item_id)
    discover_tab_cache.mark_active_from_request(
        request,
        fallback_media_type=item.media_type,
    )
    custom_list = get_object_or_404(CustomList, id=custom_list_id)
    if not custom_list.user_can_view(request.user):
        msg = gettext("List not found")
        raise Http404(msg)
    if not custom_list.user_can_edit(request.user):
        if as_json:
            return JsonResponse(
                {"success": False, "error": gettext("This list is read-only.")},
                status=403,
            )
        return HttpResponse(status=403)

    if custom_list.is_smart:
        if as_json:
            return JsonResponse(
                {"success": False, "error": gettext("Smart lists cannot be edited directly.")},
                status=403,
            )
        return HttpResponse(status=403)

    started = time.monotonic()
    attempt = 0
    try:
        while True:
            attempt += 1
            attempt_started = time.monotonic()
            try:
                has_item = _toggle_list_membership(custom_list, item, request.user)
                break
            except OperationalError as error:
                quick = (
                    time.monotonic() - attempt_started
                    < LIST_TOGGLE_QUICK_FAILURE_SECONDS
                )
                if not (is_lock_error(error) and quick) or (
                    attempt >= LIST_TOGGLE_ATTEMPTS
                ):
                    raise
                time.sleep(0.1 * attempt)
        logger.info(
            "%s %s %s.",
            item,
            "added to" if has_item else "removed from",
            custom_list,
        )
    except Exception as error:
        # Keep the last committed button state and surface every failed toggle.
        # The structured context contains database IDs only. SQLite cannot say
        # which connection held a lock, so a contention failure records how long
        # this request waited and how many attempts it made instead.
        contention = is_contention_error(error)
        logger.exception(
            "Failed to toggle list membership (item_id=%s, custom_list_id=%s, "
            "user_id=%s, contention=%s, attempts=%s, elapsed_ms=%s, pid=%s)",
            item.id,
            custom_list.id,
            request.user.id,
            contention,
            attempt,
            int((time.monotonic() - started) * 1000),
            os.getpid(),
        )
        return _list_item_toggle_error_response(busy=contention, as_json=as_json)

    if as_json:
        return JsonResponse({"success": True, "hasItem": has_item})
    return render(
        request,
        "lists/components/list_item_button.html",
        {"custom_list": custom_list, "item": item, "has_item": has_item},
    )


@login_required
@require_POST
def bulk_list_remove(request):
    """Take several items off one editable manual list."""
    from app.bulk_actions import posted_item_ids

    item_ids = posted_item_ids(request)
    if not item_ids:
        return JsonResponse(
            {"success": False, "error": gettext("At least one item is required.")},
            status=400,
        )

    custom_list = get_object_or_404(
        CustomList,
        id=request.POST.get("custom_list_id"),
    )
    if not custom_list.user_can_view(request.user):
        msg = gettext("List not found")
        raise Http404(msg)
    if not custom_list.user_can_edit(request.user):
        return JsonResponse(
            {"success": False, "error": gettext("This list is read-only.")},
            status=403,
        )
    if custom_list.is_smart:
        return JsonResponse(
            {"success": False, "error": gettext("Smart lists cannot be edited directly.")},
            status=403,
        )

    removed = 0
    with transaction.atomic():
        CustomListItem.objects.lock_custom_lists([custom_list.id])
        member_ids = set()
        for item in Item.objects.filter(
            pk__in=item_ids,
            customlistitem__custom_list=custom_list,
        ):
            # One card can stand for linked provider copies of a title.
            member_ids.update(list_membership_item_ids(item, request.user))
        memberships = CustomListItem.objects.filter(
            custom_list=custom_list,
            item_id__in=member_ids,
        ).select_related("item").order_by("-list_item_id")
        for membership in list(memberships):
            membership.delete()
            ListActivity.objects.create(
                custom_list=custom_list,
                user=request.user,
                activity_type=ListActivityType.ITEM_REMOVED,
                item=membership.item,
            )
            removed += 1

    return JsonResponse(
        {
            "success": True,
            "removed": removed,
            "message": ngettext(
                "Removed %(count)s item from %(name)s.",
                "Removed %(count)s items from %(name)s.",
                removed,
            ) % {"count": removed, "name": custom_list.name},
        },
    )


@require_POST
def bulk_list_add(request):
    """Add several items to one editable manual list."""
    from app.bulk_actions import posted_item_ids

    item_ids = posted_item_ids(request)
    if not item_ids:
        return JsonResponse(
            {"success": False, "error": gettext("At least one item is required.")},
            status=400,
        )

    custom_list = get_object_or_404(
        CustomList,
        id=request.POST.get("custom_list_id"),
    )
    if not custom_list.user_can_view(request.user):
        msg = gettext("List not found")
        raise Http404(msg)
    if not custom_list.user_can_edit(request.user):
        return JsonResponse(
            {"success": False, "error": gettext("This list is read-only.")},
            status=403,
        )
    if custom_list.is_smart:
        return JsonResponse(
            {"success": False, "error": gettext("Smart lists cannot be edited directly.")},
            status=403,
        )

    items_by_id = Item.objects.select_related("floppy_identity").in_bulk(item_ids)
    skipped = len(item_ids) - len(items_by_id)
    added_items = []
    with transaction.atomic():
        CustomListItem.objects.lock_custom_lists([custom_list.id])
        added_items = new_manual_list_items(custom_list, items_by_id.values(), request.user)
        CustomListItem.objects.bulk_create(
            [
                CustomListItem(
                    custom_list=custom_list,
                    item=item,
                    added_by=request.user,
                )
                for item in added_items
            ],
        )
        ListActivity.objects.bulk_create(
            [
                ListActivity(
                    custom_list=custom_list,
                    user=request.user,
                    activity_type=ListActivityType.ITEM_ADDED,
                    item=item,
                )
                for item in added_items
            ],
        )

    already_present = len(items_by_id) - len(added_items)
    return JsonResponse(
        {
            "success": True,
            "added": len(added_items),
            "already_present": already_present,
            "skipped": skipped,
            "message": (
                ngettext(
                    "Added %(count)s item to %(name)s.",
                    "Added %(count)s items to %(name)s.",
                    len(added_items),
                ) % {"count": len(added_items), "name": custom_list.name}
                + (
                    gettext(" %(count)s already present.") % {"count": already_present}
                    if already_present else ""
                )
                + (gettext(" %(count)s skipped.") % {"count": skipped} if skipped else "")
            ),
        },
    )


# An item the provider has no release date for is asked about on every page
# that shows it, one provider call each. Remember the miss for a day; a
# provider error is remembered briefly so an outage is not retried per view.
RELEASE_YEAR_MISS_SECONDS = 60 * 60 * 24
RELEASE_YEAR_ERROR_SECONDS = 60 * 10


@require_GET
@login_not_required
def fetch_release_year(request):
    """Fetch release year for a single item asynchronously."""
    item_id = request.GET.get("item_id")
    if not item_id:
        return JsonResponse({"error": "item_id required"}, status=400)

    item = openable_item(request.user, item_id)
    if item is None:
        return JsonResponse({"error": "Item not found"}, status=404)

    if item.release_datetime:
        return JsonResponse({"year": item.release_datetime.year})

    if item.media_type == MediaTypes.SEASON.value and item.season_number:
        episode_release = (
            Item.objects.filter(
                media_id=item.media_id,
                source=item.source,
                media_type=MediaTypes.EPISODE.value,
                season_number=item.season_number,
                release_datetime__isnull=False,
            )
            .order_by("release_datetime")
            .values_list("release_datetime", flat=True)
            .first()
        )
        if episode_release:
            item.release_datetime = episode_release
            item.save(update_fields=["release_datetime"])
            return JsonResponse({"year": episode_release.year})

    miss_key = f"release_year_miss_{item.id}"
    if cache.get(miss_key):
        return JsonResponse({"year": None})

    try:
        season_numbers = None
        episode_number = None
        if item.media_type == MediaTypes.SEASON.value and item.season_number:
            season_numbers = [item.season_number]
        elif (
            item.media_type == MediaTypes.EPISODE.value
            and item.season_number is not None
            and item.episode_number is not None
        ):
            season_numbers = [item.season_number]
            episode_number = item.episode_number

        with services.interactive_request_scope():
            metadata = services.get_media_metadata(
                item.media_type,
                item.media_id,
                item.source,
                season_numbers=season_numbers,
                episode_number=episode_number,
            )
        if metadata:
            release_datetime = helpers.extract_release_datetime(metadata)
            if release_datetime:
                item.release_datetime = release_datetime
                item.save(update_fields=["release_datetime"])
                return JsonResponse({"year": release_datetime.year})
    except Exception as exc:
        logger.warning(
            "Failed to fetch release year for item %s: %s",
            item_id,
            exc,
        )
        cache.set(miss_key, True, RELEASE_YEAR_ERROR_SECONDS)
        return JsonResponse({"year": None})

    cache.set(miss_key, True, RELEASE_YEAR_MISS_SECONDS)
    return JsonResponse({"year": None})
