"""
Smart list detail response helper.

Contains _smart_list_detail_response, which renders the smart-list detail
page and its HTMX partial responses. This function is called from
list_detail() in views_list_detail.py when custom_list.is_smart is True.

Smart lists use rule-based membership (smart_rules module) rather than
manually curated items, and have their own template (smart_list_detail.html).
"""

import json
import logging

from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.urls import reverse

from app import helpers
from app.bulk_actions import build_bulk_action_data
from app.columns import (
    resolve_column_config,
    resolve_columns,
    resolve_default_column_config,
)
from app.library_query import FilterValues
from app.library_query.alphabet import normalize_initial
from app.library_query.spec import STATUS_MATCH_ANY
from app.models import Item, MediaTypes
from app.models.item import critic_rating_media_types
from app.release_years import prefill_display_release_years
from app.table_browser import build_table_browser_props, table_json_url
from lists import smart_rules
from lists.sort_preferences import resolve_view_sort, sort_preference_state
from lists.views_helpers import (
    _adapt_list_items_for_table,
    _attach_kometa_detail_urls,
    _build_collection_platforms_by_item_id,
    _build_list_count_trigger,
    _build_list_url_template,
    _build_media_type_breakdown,
    _resolve_list_sort_direction,
    _resolve_list_table_media_type,
    paginate_list_items,
)
from users.models import ListDetailSortChoices, MediaStatusChoices

logger = logging.getLogger(__name__)


def _smart_list_detail_response(
    request,
    custom_list,
    can_edit,
    is_public_view,
    public_view,
    media_user,
):
    """Render smart-list detail page and HTMX partial responses."""
    # A smart list's items are computed, so they have no tiers to sort by.
    valid_sorts = [
        choice[0]
        for choice in ListDetailSortChoices.choices
        if choice[0] != ListDetailSortChoices.TIER
    ]
    saved_sort = (custom_list.smart_filters or {}).get(
        "sort"
    ) or ListDetailSortChoices.DATE_ADDED
    if saved_sort not in valid_sorts:
        saved_sort = ListDetailSortChoices.DATE_ADDED
    # Rule editing resolves from the rule itself (#1761): a personal saved
    # default must never rewrite (or preview over) the rule being edited.
    # Ordinary browsing resolves explicit > personal override > rule order,
    # so the rule stays the list's own default ahead of the global one.
    smart_edit_mode_early = can_edit and str(
        request.GET.get("edit_smart_rules", "")
    ).lower() in {"1", "true", "yes"}
    sort_default_state = (
        sort_preference_state(request.user, custom_list)
        if request.user.is_authenticated and not smart_edit_mode_early
        else None
    )
    if smart_edit_mode_early:
        sort_by = request.GET.get("sort", saved_sort)
        if sort_by not in valid_sorts:
            sort_by = ListDetailSortChoices.DATE_ADDED
        saved_direction = (custom_list.smart_filters or {}).get("sort_direction") or ""
        direction = _resolve_list_sort_direction(
            sort_by,
            request.GET.get("direction", saved_direction) or None,
        )
    else:
        sort_by, direction, _sort_source = resolve_view_sort(
            request.user,
            custom_list,
            explicit_sort=request.GET.get("sort"),
            explicit_direction=request.GET.get("direction"),
            allowed=valid_sorts,
            state=sort_default_state,
        )

    if request.user.is_authenticated:
        layout = request.user.update_preference(
            "list_detail_layout",
            request.GET.get("layout"),
        )
    else:
        layout = request.GET.get("layout", "grid")
    if layout not in {"grid", "table"}:
        layout = "grid"

    page = request.GET.get("page", 1)
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 1

    recommendation_count = 0
    if can_edit and custom_list.allow_recommendations:
        recommendation_count = custom_list.recommendations.count()

    smart_edit_mode = can_edit and str(
        request.GET.get("edit_smart_rules", "")
    ).lower() in {
        "1",
        "true",
        "yes",
    }

    saved_rules = smart_rules.normalize_rule_payload(
        {
            "media_types": custom_list.smart_media_types or [],
            **(custom_list.smart_filters or {}),
        },
        custom_list.owner,
    )

    active_rules = dict(saved_rules)
    allow_request_filters = smart_edit_mode or is_public_view
    if allow_request_filters:
        request_media_types = saved_rules["media_types"]
        if request.GET.get("type_mode") == "all":
            request_media_types = []
        elif "type" in request.GET:
            request_media_types = request.GET.getlist("type")

        active_rules = smart_rules.normalize_rule_payload(
            {
                "media_types": request_media_types,
                "status": request.GET.getlist("status")
                if "status" in request.GET
                else saved_rules["status"],
                "rating": request.GET.get("rating", saved_rules["rating"]),
                "rating_min": request.GET.get("rating_min", saved_rules["rating_min"]),
                "rating_max": request.GET.get("rating_max", saved_rules["rating_max"]),
                "collection": request.GET.get("collection", saved_rules["collection"]),
                "genre": request.GET.get("genre", saved_rules["genre"]),
                "implied_genre": request.GET.get(
                    "implied_genre",
                    saved_rules["implied_genre"],
                ),
                "year": request.GET.get("year", saved_rules["year"]),
                "release": request.GET.get("release", saved_rules["release"]),
                "release_date_from": request.GET.get(
                    "release_date_from",
                    saved_rules["release_date_from"],
                ),
                "release_date_to": request.GET.get(
                    "release_date_to",
                    saved_rules["release_date_to"],
                ),
                "date_added_from": request.GET.get(
                    "date_added_from",
                    saved_rules["date_added_from"],
                ),
                "date_added_to": request.GET.get(
                    "date_added_to",
                    saved_rules["date_added_to"],
                ),
                "completed_date_from": request.GET.get(
                    "completed_date_from",
                    saved_rules["completed_date_from"],
                ),
                "completed_date_to": request.GET.get(
                    "completed_date_to",
                    saved_rules["completed_date_to"],
                ),
                **{
                    key: request.GET.get(key, saved_rules[key])
                    for field in smart_rules.RELATIVE_DATE_FIELDS
                    for key in (f"{field}_within", f"{field}_within_unit")
                },
                "source": request.GET.get("source", saved_rules["source"]),
                "language": request.GET.get("language", saved_rules["language"]),
                "country": request.GET.get("country", saved_rules["country"]),
                "platform": request.GET.get("platform", saved_rules["platform"]),
                "origin": request.GET.get("origin", saved_rules["origin"]),
                "format": request.GET.get("format", saved_rules["format"]),
                "author": request.GET.get("author", saved_rules["author"]),
                "tag": request.GET.getlist("tag")
                if "tag" in request.GET
                else saved_rules["tag"],
                "tag_exclude": request.GET.get("tag_exclude", ""),
                "tag_mode": request.GET.get("tag_mode", saved_rules["tag_mode"]),
                # Only an editor may override which manual lists are linked in:
                # this can union in the full contents of any non-smart list the
                # owner can access, so a public (non-editor) viewer must not be
                # able to pass arbitrary list ids via the query string.
                "list": request.GET.getlist("list")
                if can_edit and "list" in request.GET
                else saved_rules["list"],
                "search": request.GET.get("q", saved_rules["search"]),
                "sort": request.GET.get("sort", saved_rules["sort"]),
                "sort_direction": request.GET.get(
                    "direction", saved_rules["sort_direction"]
                ),
                # Not a request parameter: a list always evaluates under the
                # semantics it was saved with.
                "semantics_version": saved_rules["semantics_version"],
            },
            custom_list.owner,
        )

    matched_items = smart_rules.matching_items(custom_list.owner, active_rules)
    filtered_media_types = list(
        Item.objects.filter(pk__in=matched_items)
        .order_by()
        .values_list("media_type", flat=True)
        .distinct(),
    )
    current_media_type = _resolve_list_table_media_type(
        active_rules["media_types"],
        filtered_media_types,
    )
    if can_edit and request.GET.get("bulk_ids") == "1":
        # "Select all matching" wants every page's ids under the same rules.
        return JsonResponse(
            {
                "item_ids": paginate_list_items(
                    custom_list=custom_list,
                    media_user=media_user,
                    candidates=matched_items,
                    initial=request.GET.get("initial"),
                    title_user=request.user,
                    media_types=filtered_media_types,
                    filters=FilterValues(status_match=STATUS_MATCH_ANY),
                    sort_by=sort_by,
                    direction=direction,
                    page=1,
                    ids_only=True,
                ),
            },
        )
    items_page, filtered_items_count = paginate_list_items(
        custom_list=custom_list,
        media_user=media_user,
        candidates=matched_items,
        initial=request.GET.get("initial"),
        title_user=request.user,
        include_alphabet=not helpers.is_htmx_fragment(request),
        media_types=filtered_media_types,
        filters=FilterValues(status_match=STATUS_MATCH_ANY),
        sort_by=sort_by,
        direction=direction,
        page=page,
    )
    # The rules define the list, so every match is a member.
    total_items_count = filtered_items_count
    collection_platforms_by_item_id = {}

    _attach_kometa_detail_urls(items_page)
    prefill_display_release_years(items_page)

    if layout == "table":
        if not collection_platforms_by_item_id:
            collection_platforms_by_item_id = _build_collection_platforms_by_item_id(
                media_user, [item.id for item in items_page.object_list]
            )
        _adapt_list_items_for_table(items_page, collection_platforms_by_item_id)

    status_choices = [
        ("all", "All"),
        *[
            (value, label)
            for value, label in MediaStatusChoices.choices
            if value != MediaStatusChoices.ALL
        ],
    ]
    sort_choices = sorted(
        (
            choice
            for choice in ListDetailSortChoices.choices
            if choice[0] != ListDetailSortChoices.TIER
            and (
                choice[0] != ListDetailSortChoices.PLATFORM
                or current_media_type == MediaTypes.GAME.value
            )
            # Not every media type has a critic source.
            and (
                choice[0] != ListDetailSortChoices.CRITIC_RATING
                or critic_rating_media_types().intersection(filtered_media_types)
            )
        ),
        key=lambda x: x[1],
    )

    filter_data = smart_rules.build_rule_filter_data(
        owner=custom_list.owner,
        media_types=active_rules["media_types"],
        status=active_rules["status"],
        search=active_rules["search"],
        # Never hand a non-editor the owner's full catalog of manual lists
        # (names/ids of private lists), only editors get the picker's options.
        include_list_options=can_edit,
    )
    available_media_types = sorted(
        smart_rules.get_available_media_types(custom_list.owner),
        key=lambda v: MediaTypes(v).label,
    )
    available_media_type_labels = {
        media_type: MediaTypes(media_type).label for media_type in available_media_types
    }

    is_partial = helpers.is_htmx_fragment(request)
    is_pagination = is_partial and page > 1
    has_active_filters = bool(active_rules.get("media_types")) or any(
        [
            bool(active_rules.get("status")),
            bool(active_rules.get("tag")),
            bool(active_rules.get("list")),
            active_rules.get("rating") not in {"", "all"},
            active_rules.get("rating_min"),
            active_rules.get("rating_max"),
            active_rules.get("collection") not in {"", "all"},
            active_rules.get("genre"),
            active_rules.get("implied_genre"),
            active_rules.get("year"),
            active_rules.get("release") not in {"", "all"},
            active_rules.get("release_date_from"),
            active_rules.get("release_date_to"),
            active_rules.get("date_added_from"),
            active_rules.get("date_added_to"),
            active_rules.get("completed_date_from"),
            active_rules.get("completed_date_to"),
            *(
                active_rules.get(f"{field}_within")
                for field in smart_rules.RELATIVE_DATE_FIELDS
            ),
            active_rules.get("source"),
            active_rules.get("language"),
            active_rules.get("country"),
            active_rules.get("platform"),
            active_rules.get("origin"),
            active_rules.get("author"),
            active_rules.get("search"),
        ],
    )
    context = {
        "user": request.user,
        "custom_list": custom_list,
        "items": items_page,
        "alphabet_other_initial": items_page.alphabet_other_initial,
        "has_next": items_page.has_next(),
        "next_page_number": items_page.next_page_number()
        if items_page.has_next()
        else None,
        "items_count": total_items_count,
        "filtered_items_count": filtered_items_count,
        "current_sort": sort_by,
        "current_direction": direction,
        "sort_default_state": sort_default_state,
        "sort_default_url": (
            reverse("list_sort_default", args=[custom_list.public_reference])
            if request.user.is_authenticated and not smart_edit_mode
            else ""
        ),
        "chip_sort": "score" if sort_by == ListDetailSortChoices.RATING else sort_by,
        "current_status": active_rules["status"],
        "current_layout": layout,
        "sort_choices": sort_choices,
        "status_choices": status_choices,
        "public_view": public_view,
        "public_list_reference": custom_list.public_reference
        if is_public_view
        else "",
        "show_public_notes": not is_public_view or custom_list.include_notes,
        "can_edit": can_edit,
        "enable_bulk_select": can_edit,
        "bulk_action_data": (
            build_bulk_action_data(
                request.user,
                request=request,
                status_url=reverse("bulk_status_update"),
                list_url=reverse("bulk_list_add"),
                collection_url=reverse("bulk_collection_quick_add"),
                tag_url=reverse("tag_bulk_toggle"),
                select_all_url=reverse(
                    "list_detail", args=[custom_list.public_reference]
                )
                + "?bulk_ids=1",
            )
            if can_edit
            else {}
        ),
        "list_ordering_enabled": can_edit and sort_by == ListDetailSortChoices.CUSTOM,
        "is_public_view": is_public_view,
        "list_user_role": custom_list.user_role(request.user),
        "recommendation_count": recommendation_count,
        "base_template": "base_public.html" if public_view else "base.html",
        "is_partial": is_partial,
        "is_pagination": is_pagination,
        "is_smart_list": True,
        "smart_edit_mode": smart_edit_mode,
        "saved_smart_rules": saved_rules,
        "active_smart_rules": active_rules,
        "smart_filter_data": filter_data,
        "available_media_types": available_media_types,
        "available_media_type_labels": available_media_type_labels,
        "current_media_types": active_rules["media_types"],
        "has_media_type_filter": bool(active_rules["media_types"]),
        "has_active_filters": has_active_filters,
        "collaborators_count": custom_list.collaborators.count() + 1,
        "viewers_count": custom_list.viewers.count(),
        "column_config": resolve_column_config(
            current_media_type,
            sort_by,
            request.user,
            "list",
        ),
        "default_column_config": resolve_default_column_config(
            current_media_type,
            sort_by,
            "list",
        ),
        "table_type": "list",
        "table_column_update_url": reverse(
            "list_detail_columns",
            args=[custom_list.public_reference],
        ),
        "table_column_media_type": current_media_type,
        "table_refresh_url": reverse(
            "list_detail", args=[custom_list.public_reference]
        ),
        "table_refresh_target": "#items-view",
        "table_refresh_include_selector": "#smart-filter-form",
        "list_reference": custom_list.public_reference,
        "list_url_template": _build_list_url_template(request),
    }

    if layout == "table":
        context.update(
            {
                "media_list": items_page,
                "resolved_columns": resolve_columns(
                    current_media_type,
                    sort_by,
                    request.user,
                    "list",
                ),
                "table_body_id": "list-table-body",
                "table_pagination_url": reverse(
                    "list_detail", args=[custom_list.public_reference]
                ),
                "table_target_selector": "#list-table-body",
                "table_include_selector": "#smart-filter-form",
            },
        )
        next_url = (
            table_json_url(request, items_page.next_page_number())
            if items_page.has_next()
            else ""
        )
        context["table_browser_props"] = build_table_browser_props(
            rows=list(items_page.object_list),
            resolved_columns=context["resolved_columns"],
            column_config=context["column_config"],
            default_column_config=context["default_column_config"],
            user=request.user,
            table_type="list",
            media_type=current_media_type,
            current_sort=sort_by,
            current_direction=direction,
            update_url=context["table_column_update_url"],
            refresh_url=context["table_refresh_url"],
            refresh_target="#items-view",
            refresh_include="#smart-filter-form",
            csrf_token=get_token(request),
            public_view=public_view,
            public_list_reference=context["public_list_reference"],
            show_public_notes=context["show_public_notes"],
            next_url=next_url,
        )
        if request.GET.get("table_json") == "1":
            return JsonResponse(
                {
                    "rows": context["table_browser_props"]["table"]["rows"],
                    "nextUrl": next_url,
                    "resultCount": filtered_items_count,
                },
            )

    if is_partial:
        if layout == "table":
            if is_pagination:
                template_name = "app/components/table_items.html"
            else:
                template_name = "lists/components/list_table.html"
        else:
            template_name = "lists/components/media_grid.html"

        if normalize_initial(request.GET.get("initial")) and not items_page and not is_pagination:
            template_name = "app/components/alphabet_results_empty.html"
            context["alphabet_form_id"] = "smart-filter-form"
        response = render(request, template_name, context)
        response["HX-Trigger"] = json.dumps(
            _build_list_count_trigger(total_items_count),
        )
        return response

    context["media_type_breakdown"] = _build_media_type_breakdown(custom_list)
    return render(request, "lists/smart_list_detail.html", context)
