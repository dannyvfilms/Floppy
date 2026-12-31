"""What the browser's list windows need: the settings form and a title's preview.

React draws both with the components the apps use (``ListForm``, ``ListItemPreview``);
this module only describes the data and the translated labels.
"""

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.middleware.csrf import get_token
from django.urls import reverse
from django.utils.translation import gettext as _

from app.templatetags.app_tags import image_url, media_type_readable
from lists.forms import CollaboratorsWidget, CustomListForm
from lists.models import CustomList
from users.templatetags.user_tags import user_date_format

# Names offered as chips; anyone else is added by typing the username.
SUGGESTED_PEOPLE = 20


def _member(user, role):
    return {
        "id": user.username.lower(),
        "name": user.username,
        "handle": f"@{user.username}",
        "role": role,
    }


def _form_labels():
    return {
        "createTitle": _("Create New List"),
        "editTitle": _("Edit List"),
        "close": _("Close"),
        "cancel": _("Cancel"),
        "name": _("Name"),
        "description": _("Description"),
        "visibility": _("Visibility"),
        "public": _("Public"),
        "unlisted": _("Unlisted"),
        "private": _("Private"),
        "publicHelp": _("Listed on your profile. Anyone with the link can view it."),
        "unlistedHelp": _(
            "Only people with the link can view it. It is not listed on your profile."
        ),
        "privateHelp": _("Only you and the people you share it with can view it."),
        "publicSlug": _("Custom URL"),
        "publicSlugHelp": _("Optional custom slug used for public list links."),
        "currentUrl": _("Current URL:"),
        "saveForUrl": _("Save the list to generate its URL."),
        "includeNotes": _("Include Notes"),
        "includeNotesHelp": _("Show the owner's notes on shared list pages"),
        "smart": _("Smart List"),
        "smartHelp": _("Automatically updates based on media types and filters"),
        "tags": _("List Tags"),
        "tagsHelp": _("Separate tags with commas."),
        "collaborators": _("Collaborators"),
        "collaboratorsHelp": _("People you share with can edit the list."),
        "viewers": _("Shared with (view only)"),
        "viewersHelp": _(
            "People you share with here can open and browse the list, but cannot change it."
        ),
        "allowRecommendations": _("Allow recommendations"),
        "allowRecommendationsHelp": _("Let anyone recommend items for this public list."),
        "publicOnly": _("Public lists only"),
        "owner": _("Owner"),
        "collaborator": _("Collaborator"),
        "viewer": _("Viewer"),
        "role": _("Role"),
        "remove": _("Remove"),
        "tagSuggestions": _("Suggested tags"),
        "addCollaborator": _("Add collaborator"),
        "addViewer": _("Add viewer"),
        "usernamePlaceholder": _("Username"),
        "addByUsername": _("Add"),
        "nameRequired": _("Enter a list name."),
        "saveError": _("The list could not be saved."),
        "deleteError": _("The list could not be deleted."),
        "saving": _("Saving…"),
        "deleting": _("Deleting…"),
        "discardTitle": _("Discard changes?"),
        "discardMessage": _("Your changes have not been saved."),
        "discardConfirm": _("Discard Changes"),
        "keepEditing": _("Keep Editing"),
        "deleteConfirm": _("Delete this list? This cannot be undone."),
        "deleteYes": _("Delete list"),
        "submitCreate": _("Create List"),
        "submitEdit": _("Save"),
        "delete": _("Delete"),
    }


def cover_labels():
    """Return the cover editor's wording, shared by lists and tags."""
    return {
        "title": _("Cover"),
        "save": _("Save"),
        "cancel": _("Cancel"),
        "close": _("Close"),
        "remove": _("Use the first title"),
        "updated": _("Cover updated."),
        "saving": _("Saving…"),
        "saveError": _("The cover could not be saved."),
        "choose": _("Choose an image"),
        "drag": _("drag and drop"),
        "urlToggle": _("Enter a URL"),
        "urlPlaceholder": _("Link to an image, or to a book or comic page"),
        "urlLabel": _("Image or page link"),
        "accepted": _("JPEG, PNG or WebP, up to 10 MB"),
        "current": _("Current"),
        "new": _("New"),
        "candidatesLoading": _("Looking for other covers…"),
        "candidatesError": _("Other covers could not load."),
        "candidatesEmpty": _("No other covers found."),
        "retry": _("Try again"),
    }


def list_editor_props(request, custom_list=None, *, url_template="", tags=None):
    """Describe the settings window: a new list, or ``custom_list``."""
    user = request.user
    if tags is None:
        tags = {
            tag
            for values in CustomList.objects.filter(
                Q(owner=user) | Q(collaborators=user) | Q(viewers=user)
            ).values_list("tags", flat=True)
            for tag in (values or [])
        }
    people = CollaboratorsWidget().get_queryset().exclude(pk=user.pk)
    props = {
        "csrfToken": get_token(request),
        "labels": _form_labels(),
        "coverLabels": cover_labels(),
        "tagSuggestions": sorted(CustomListForm._normalize_tags(tags), key=str.lower),
        "saveUrl": reverse("list_create"),
        "listsUrl": reverse("lists"),
        "list": {"urlPrefix": url_template.replace("__LIST_REFERENCE__", "")},
    }
    if custom_list is not None:
        people = people.exclude(pk=custom_list.owner_id)
        props |= {
            "saveUrl": reverse("list_edit"),
            "canDelete": custom_list.user_can_delete(user),
            "detailUrl": custom_list.get_absolute_url(),
            "list": {
                **props["list"],
                "id": custom_list.id,
                "name": custom_list.name,
                "description": custom_list.description,
                "visibility": custom_list.visibility,
                "publicSlug": custom_list.public_slug or "",
                "includeNotes": custom_list.include_notes,
                "allowRecommendations": custom_list.allow_recommendations,
                "isSmart": custom_list.is_smart,
                "tags": custom_list.tags or [],
                "members": [
                    *(_member(u, "collaborator") for u in custom_list.collaborators.all()),
                    *(_member(u, "viewer") for u in custom_list.viewers.all()),
                ],
            },
        }
    props["collaboratorSuggestions"] = [
        {"id": name.lower(), "name": name}
        for name in people.order_by("username").values_list("username", flat=True)[
            :SUGGESTED_PEOPLE
        ]
    ]
    return props


def posted_list_form_data(post):
    """Return the posted form with people named by username turned into ids.

    The error, if any, names the first person who does not exist.
    """
    data = post.copy()
    for field in ("collaborators", "viewers"):
        names = post.getlist(field)
        found = {
            user.username: user.pk
            for user in get_user_model().objects.filter(username__in=names)
        }
        missing = [name for name in names if name not in found]
        if missing:
            return data, _("No user named “%(name)s”.") % {"name": missing[0]}
        data.setlist(field, [found[name] for name in names])
    return data, ""


def _released(media, details, user):
    date = (
        details.get("first_air_date")
        or details.get("release_date")
        or media.get("first_air_date")
        or media.get("release_date")
    )
    if not date:
        return str(media.get("year") or "")
    return str(user_date_format(date, user) if user.is_authenticated else date)


def item_preview_props(request, media, context, *, recommend=False):
    """Describe the title a visitor picked in a list's search."""
    details = media.get("details") or {}
    media_type = context["media_type"]
    return {
        "mode": "recommend" if recommend else "add",
        "title": _("%(value_1)s Details") % {"value_1": media_type_readable(media_type)},
        "askName": recommend and not request.user.is_authenticated,
        "alreadyInList": context["already_in_list"],
        "alreadyRecommended": bool(context.get("already_recommended")),
        "media": {
            "title": media.get("title") or "",
            "mediaTypeLabel": str(media_type_readable(media_type)),
            "year": _released(media, details, request.user),
            "score": str(media["score"]) if media.get("score") is not None else None,
            "scoreCount": media.get("score_count"),
            "genres": [str(genre) for genre in media.get("genres") or []],
            "synopsis": media.get("synopsis") or "",
            "image": {"src": image_url(media.get("image"))},
            "details": {
                key: details.get(key)
                for key in (
                    "status", "format", "episodes", "seasons", "runtime",
                    "chapters", "volumes", "pages", "studios",
                )
                if details.get(key)
            },
        },
        "labels": {
            "add": _("Add to this list"),
            "confirmRecommend": _("Recommend"),
            "alreadyInList": _("Already in this list"),
            "alreadyRecommended": _("Already recommended"),
            "synopsis": _("Synopsis"),
            "details": _("Details"),
            "genres": _("Genres"),
            "status": _("Status"),
            "format": _("Format"),
            "episodes": _("Episodes"),
            "seasons": _("Seasons"),
            "runtime": _("Runtime"),
            "chapters": _("Chapters"),
            "volumes": _("Volumes"),
            "pages": _("Pages"),
            "studios": _("Studio"),
            "noSynopsis": _("No synopsis is available."),
            "cancel": _("Cancel"),
            "close": _("Close"),
            "name": _("Your name (optional)"),
            "note": _("Note (optional)"),
            "notePlaceholder": _("Why do you recommend this?"),
            "anonymous": _("Leave blank to recommend anonymously"),
        },
    }
