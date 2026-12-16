"""Saved default sorts for list detail pages (#1761).

Resolution order for the sort a list opens with:

1. an explicit sort/direction in the current request (transient browsing),
2. the viewing user's saved override for this list,
3. the list's own default (a smart list's rule ordering),
4. the viewing user's global default,
5. the built-in fallback (date added, descending).

Browsing never writes these; only the explicit "Save as default" actions
do. Smart-list rule editing is separate: while editing rules the rule's
own sort is the resolution basis and no personal preference is consulted,
so a browsing preference can never rewrite a rule.
"""

from users.models import (
    DirectionChoices,
    ListDetailSortChoices,
    UserListSortPreference,
    default_list_detail_direction,
)

FALLBACK_SORT = ListDetailSortChoices.DATE_ADDED

SOURCE_EXPLICIT = "explicit"
SOURCE_OVERRIDE = "list"
SOURCE_SMART_RULE = "smart_rule"
SOURCE_GLOBAL = "global"
SOURCE_FALLBACK = "fallback"


def allowed_sorts(custom_list):
    """Return the sort values that may be saved for this list."""
    values = list(ListDetailSortChoices.values)
    if custom_list is not None and custom_list.is_smart:
        # A smart list's items are computed, so they have no tiers to sort by.
        values.remove(ListDetailSortChoices.TIER)
    return values


def clean_sort_direction(sort, direction, *, allowed=None):
    """Validate a sort/direction pair, deriving the direction when absent.

    Returns ``(sort, direction)`` or ``None`` when the sort is not allowed.
    A missing or invalid direction falls back to the sort's own direction,
    matching how the list pages have always resolved a bare ``?sort=``.
    """
    if sort not in (allowed or ListDetailSortChoices.values):
        return None
    if direction not in DirectionChoices.values:
        direction = default_list_detail_direction(sort)
    return sort, direction


def _pair(sort, direction):
    return {"sort": sort, "direction": direction}


def global_default(user):
    """Return the user's saved global default as a sort/direction pair."""
    sort = getattr(user, "list_detail_sort", "") or FALLBACK_SORT
    if sort not in ListDetailSortChoices.values:
        sort = FALLBACK_SORT
    direction = getattr(user, "list_detail_direction", "") or ""
    if direction not in DirectionChoices.values:
        direction = default_list_detail_direction(sort)
    return _pair(sort, direction)


def list_override(user, custom_list):
    """Return the user's saved override for this list, or ``None``."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if custom_list is None or custom_list.pk is None:
        return None
    preference = (
        UserListSortPreference.objects.filter(
            user=user, custom_list_id=custom_list.pk
        )
        .values("sort", "direction")
        .first()
    )
    if preference is None:
        return None
    cleaned = clean_sort_direction(
        preference["sort"],
        preference["direction"],
        allowed=allowed_sorts(custom_list),
    )
    return _pair(*cleaned) if cleaned else None


def smart_rule_sort(custom_list):
    """Return a smart list's rule ordering as a sort/direction pair."""
    if custom_list is None or not custom_list.is_smart:
        return None
    filters = custom_list.smart_filters or {}
    cleaned = clean_sort_direction(
        filters.get("sort") or FALLBACK_SORT,
        filters.get("sort_direction") or "",
        allowed=allowed_sorts(custom_list),
    )
    if cleaned is None:
        cleaned = (FALLBACK_SORT, default_list_detail_direction(FALLBACK_SORT))
    return _pair(*cleaned)


def sort_preference_state(user, custom_list):
    """Return the full saved-sort state for one user and list.

    The payload names what is saved where so the Sort menu can say whether
    the current order is inherited, overridden or the list's own, without
    the client re-deriving the resolution rules.
    """
    authenticated = user is not None and getattr(user, "is_authenticated", False)
    override = list_override(user, custom_list) if authenticated else None
    rule = smart_rule_sort(custom_list)
    global_pair = global_default(user) if authenticated else None

    if override is not None:
        effective, source = override, SOURCE_OVERRIDE
    elif rule is not None:
        effective, source = rule, SOURCE_SMART_RULE
    elif global_pair is not None:
        effective, source = global_pair, SOURCE_GLOBAL
    else:
        effective = _pair(
            FALLBACK_SORT, default_list_detail_direction(FALLBACK_SORT)
        )
        source = SOURCE_FALLBACK

    return {
        "sort": effective["sort"],
        "direction": effective["direction"],
        "source": source,
        "effective": effective,
        "global": global_pair,
        "override": override,
        "smart_rule": rule,
        "is_smart": bool(custom_list is not None and custom_list.is_smart),
    }


def resolve_view_sort(
    user,
    custom_list,
    *,
    explicit_sort=None,
    explicit_direction=None,
    allowed=None,
    state=None,
):
    """Resolve ``(sort, direction, source)`` for one list-detail view.

    ``explicit_sort``/``explicit_direction`` are the raw request values:
    a present-but-invalid sort is ignored (the saved order applies), and a
    present direction applies to whichever sort wins. Callers pass
    ``None`` for parameters the request did not carry. ``state`` may carry
    a ``sort_preference_state`` the caller already fetched for its context.
    """
    allowed = allowed if allowed is not None else allowed_sorts(custom_list)
    if state is None:
        state = sort_preference_state(user, custom_list)

    sort = explicit_sort if explicit_sort in allowed else None
    if sort is not None:
        direction = explicit_direction
        if direction not in DirectionChoices.values:
            direction = default_list_detail_direction(sort)
        return sort, direction, SOURCE_EXPLICIT

    effective = state["effective"]
    if effective["sort"] not in allowed:
        effective = _pair(
            FALLBACK_SORT, default_list_detail_direction(FALLBACK_SORT)
        )
        source = SOURCE_FALLBACK
    else:
        source = state["source"]
    direction = explicit_direction
    if direction not in DirectionChoices.values:
        direction = effective["direction"]
    return effective["sort"], direction, source


def save_global_default(user, sort, direction):
    """Persist the user's global list sort default."""
    user.list_detail_sort = sort
    user.list_detail_direction = direction
    user.save(update_fields=["list_detail_sort", "list_detail_direction"])
    return _pair(sort, direction)


def save_list_override(user, custom_list, sort, direction):
    """Persist the user's sort override for one list."""
    UserListSortPreference.objects.update_or_create(
        user=user,
        custom_list=custom_list,
        defaults={"sort": sort, "direction": direction},
    )
    return _pair(sort, direction)


def clear_list_override(user, custom_list):
    """Remove the user's sort override for one list, if any."""
    UserListSortPreference.objects.filter(
        user=user, custom_list_id=custom_list.pk
    ).delete()
