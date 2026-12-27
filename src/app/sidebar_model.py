"""What the sidebar shows, as plain data for the shared React sidebar.

The Django sidebar template and this module read the same helpers
(``get_sidebar_media_types``, ``get_history_saved_views``) so the links, their
order and the active page agree. Icons travel as parsed shapes, never as markup.
"""

from django.middleware.csrf import get_token
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import pgettext

from app.icon_specs import ICON_DIR, file_icon, icon_spec, type_icon  # noqa: F401
from app.templatetags import app_tags

PIN_KEYS = ["calendar", "collection", "custom", "history", "lists", "progress", "ratings", "statistics", "tags"]
SETTINGS_URLS = [
    "account",
    "notifications",
    "sidebar",
    "ui_preferences",
    "preferences",
    "home_screen",
    "integrations",
    "import_data",
    "export_data",
    "mal_export",
]


def _link(label, href, icon, *, active, pin_key=None):
    return {
        "type": "link",
        "label": str(label),
        "href": href,
        "icon": icon,
        "active": bool(active),
        "pinKey": pin_key,
    }


def _group(key, label, href, icon, views, *, active, request, pin_key=None):
    full_path = request.get_full_path()
    claimed = False
    view_models = []
    for view in views:
        # Only the first of several identical views is the current one.
        current = not claimed and view.matches_full_path(full_path)
        claimed = claimed or current
        view_models.append(
            {
                "id": view.id,
                "name": view.name,
                "href": view.get_absolute_url(),
                "current": current,
                "deleteUrl": reverse("saved_view_delete", args=[view.id]),
            }
        )
    return {
        "type": "group",
        "key": key,
        "label": str(label),
        "href": href,
        "icon": icon,
        "active": bool(active),
        "pinKey": pin_key,
        "views": view_models,
    }


def sidebar_model(request, user, media_type):
    """Return the sidebar's links, groups, labels and the current user's ids."""
    path = request.path
    home = reverse("home")
    primary = [_link(_("Home"), home, file_icon("house"), active=path == home)]
    if user.show_discover:
        discover = reverse("discover")
        primary.append(
            _link(_("Discover"), discover, file_icon("four-square"), active=path == discover),
        )
    for item in app_tags.get_sidebar_media_types({"request": request}, user):
        kind = item["media_type"]
        # Explicitly unfiltered: the parent resets restrictive filters (and
        # the persisted status fallback) while ordinary presentation
        # preferences still apply (#2294).
        href = f"{reverse('medialist', kwargs={'media_type': kind})}?status=All"
        active = media_type == kind
        icon = type_icon(kind)
        if item["saved_views"]:
            primary.append(
                _group(kind, item["display_name"], href, icon, item["saved_views"], active=active, request=request),
            )
        else:
            primary.append(_link(item["display_name"], href, icon, active=active))

    def secondary_link(key, label, name, icon):
        href = reverse(name)
        return _link(label, href, icon, active=path == href, pin_key=key)

    history_url = reverse("history")
    history_views = app_tags.get_history_saved_views({"request": request}, user)
    history = (
        _group("history", _("History"), history_url, type_icon("history"), history_views,
               active=path == history_url, request=request, pin_key="history")
        if history_views
        else _link(_("History"), history_url, type_icon("history"), active=path == history_url, pin_key="history")
    )
    lists_url = reverse("lists")
    secondary = [
        secondary_link("calendar", _("Calendar"), "calendar", file_icon("calendar")),
        secondary_link("collection", _("Collection"), "collection_list", file_icon("cube")),
        secondary_link("custom", pgettext("navigation", "Custom"), "create_entry", file_icon("circle-plus")),
        history,
        {
            **_link(_("Lists"), lists_url, file_icon("folder-plus"), active=path == lists_url, pin_key="lists"),
            "type": "lists",
        },
        secondary_link("progress", _("Progress"), "progress", file_icon("clock")),
        secondary_link("ratings", _("Ratings"), "ratings", file_icon("star")),
        secondary_link("statistics", _("Statistics"), "statistics", file_icon("bars-pyramid")),
        secondary_link("tags", _("Tags"), "tag_index", file_icon("tag")),
    ]
    settings_active = any(path == reverse(name) for name in SETTINGS_URLS)
    mono = user.is_authenticated and user.logo_style == "monochrome"
    return {
        "userId": str(user.pk),
        "pinsUrl": reverse("sidebar_pins"),
        "logo": {
            "src": static("img/floppy-logo-white.png" if mono else "img/floppy-logo.png"),
            "srcSet": None if mono else f'{static("img/floppy-logo.png")} 1x, {static("img/floppy-logo@2x.png")} 2x',
            "mono": bool(mono),
        },
        "primary": primary,
        "secondary": secondary,
        "pinKeys": PIN_KEYS,
        "bottom": {
            "appearance": _link(_("Appearance"), reverse("appearance"), file_icon("moon"), active=path == reverse("appearance")),
            "settings": _link(_("Settings"), reverse("account"), file_icon("settings"), active=settings_active),
            "logoutAction": reverse("account_logout"),
            "logoutIcon": file_icon("logout"),
        },
        "icons": {
            "chevron": file_icon("chevron-down"),
            "ellipsis": file_icon("ellipsis"),
            "drag": file_icon("drag-handle"),
            "reorder": file_icon("arrows-up-down"),
            "trash": file_icon("trashcan"),
            "check": file_icon("checkmark"),
        },
        "csrfToken": get_token(request),
        "currentUrl": request.get_full_path(),
        # Only pages with saved views need the reorder endpoint.
        "reorderUrl": reverse("saved_view_reorder")
        if any(item["type"] == "group" for item in [*primary, *secondary])
        else None,
        "labels": {
            "explore": _("Explore"),
            "logout": _("Logout"),
            "pinnedLists": _("Pinned lists"),
            "navOptions": _("Navigation options"),
            "pin": _("Pin to sidebar"),
            "unpin": _("Unpin from sidebar"),
            "listOptions": _("List options"),
            "reorder": _("Reorder"),
            "delete": _("Delete"),
            "cancel": _("Cancel"),
            "deleteCopy": _("Your library and history will stay unchanged."),
            "deleteError": _("Could not delete this view. Try again."),
            "done": _("Done"),
            "savedViews": _("Saved %(name)s views"),
            "viewOptions": _("Options for %(name)s"),
            "resize": _("Resize sidebar"),
            "confirmDelete": _("Delete the saved view “%(name)s”?"),
        },
    }
