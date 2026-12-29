"""What differs between media types on the shared detail page.

Every type renders through ``app/media_details.html``. A type that needs its own
wording or a parent record adds it here; it does not get its own template.
"""

from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext, ngettext

from app.models import MediaTypes

# Internal ids that are never shown as facts.
HIDDEN_FACT_KEYS = frozenset({"volume_id"})


def _comic_issue_identity(media, reads):
    """Title a comic issue by its volume, with its number and date underneath."""
    details = media.get("details") or {}
    name = details.get("volume_name") or ""
    url = ""
    if name and details.get("volume_id"):
        url = reverse(
            "media_details",
            kwargs={
                "source": media["source"],
                "media_type": MediaTypes.COMIC.value,
                "media_id": details["volume_id"],
                "title": slugify(name) or "volume",
            },
        )
    number = details.get("issue_number")
    parts = [
        gettext("Issue #%(value_1)s") % {"value_1": number} if number else "",
        details.get("cover_date") or details.get("release_date") or "",
        ngettext("Read %(value_1)s time", "Read %(value_1)s times", reads)
        % {"value_1": reads}
        if reads
        else "",
    ]
    return {"title": name, "url": url, "parts": [part for part in parts if part]}


def _comic_issue_track_label(tracked):
    """Say read or unread; a single issue has no status worth naming."""
    if tracked:
        return {"label": gettext("Read"), "icon": "eye"}
    return {"label": gettext("Mark Read"), "icon": "eye-closed"}


def _episode_identity(media, _reads):
    """Title an episode by its show; the picker underneath says which one it is."""
    return {
        "title": media.get("show_title") or "",
        "url": media.get("show_url") or "",
        "parts": [],
        "template": "app/components/detail_episode_nav.html",
    }


IDENTITY = {
    MediaTypes.COMIC_ISSUE.value: _comic_issue_identity,
    MediaTypes.EPISODE.value: _episode_identity,
}
# Saved items keep none of the fields these identities are built from, so the
# page asks the provider (through its cache) even after the item has been saved.
NEEDS_PROVIDER_DETAILS = frozenset({MediaTypes.COMIC_ISSUE.value})
# Parts of the page a type draws itself: "actions" replaces the button row,
# "rating" replaces the viewer's rating chip.
PARTS = {
    MediaTypes.EPISODE.value: {
        "actions": "app/components/detail_episode_actions.html",
        "rating": "app/components/detail_episode_rating_chip.html",
    },
}
# Types with nothing for the information column, so the main column is full width.
WITHOUT_SIDEBAR = frozenset({MediaTypes.EPISODE.value})
TRACK_LABELS = {MediaTypes.COMIC_ISSUE.value: _comic_issue_track_label}


def identity(media, reads=0):
    """Return the parent title and position line for ``media``, or None."""
    if not isinstance(media, dict):
        return None
    build = IDENTITY.get(media.get("media_type"))
    return build(media, reads) if build else None


def track_label(media_type, tracked):
    """Return the main tracking button's own wording for a type, or None."""
    build = TRACK_LABELS.get(media_type)
    return build(tracked) if build else None


def part(media_type, name):
    """Return the template a type uses for one part of the page, or ""."""
    return PARTS.get(media_type, {}).get(name, "")
