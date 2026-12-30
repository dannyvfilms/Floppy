"""Owner-scoped personal media associations (issue #1978).

The single write/read path for ``MediaAssociation`` rows: the API and the web
Metadata panel both go through here, so ownership, typed-target and duplicate
rules cannot drift between surfaces. Associations are personal tags on tracked
media; they never write shared credits or game attribution.
"""

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext

from app.models import Sources
from app.models.credits import Person
from app.models.item import Item
from app.models.media_association import TARGET_ITEM_TYPES, MediaAssociation
from app.models.video import Video


class AssociationError(ValidationError):
    """A rejected association, carrying the client-facing reason."""

    def __init__(self, message, code="invalid"):
        """Store the rejection reason and its machine-readable code."""
        super().__init__(message)
        self.code = code


def user_tracks_item(user, item):
    """Whether the viewer owns the tracking row for this item."""
    if user is None or item is None:
        return False
    try:
        model = apps.get_model("app", item.media_type)
    except LookupError:
        return False
    owner = "related_season__user" if item.media_type == "episode" else "user"
    return model.objects.filter(**{owner: user, "item": item}).exists()


def _validate_target(user, source_item, target_kind, target_item, target_person):
    if target_kind == MediaAssociation.TargetKind.ITEM:
        if target_person is not None or target_item is None:
            message = gettext("An item association needs exactly one title target.")
            raise AssociationError(message)
        if target_item.media_type not in TARGET_ITEM_TYPES:
            message = gettext("That kind of title cannot be an association target.")
            raise AssociationError(message)
        if target_item.pk == source_item.pk:
            message = gettext("Media cannot be associated with itself.")
            raise AssociationError(message)
    elif target_kind == MediaAssociation.TargetKind.PERSON:
        if target_item is not None or target_person is None:
            message = gettext("A person association needs exactly one person target.")
            raise AssociationError(message)
    else:
        message = gettext("Unknown association target type.")
        raise AssociationError(message)


def add_association(user, source_item, target_kind, target_item=None, target_person=None):
    """Link the caller's tracked ``source_item`` to one target, once."""
    if not user_tracks_item(user, source_item):
        message = gettext("Track this media before associating it.")
        raise AssociationError(message, code="not_found")
    _validate_target(user, source_item, target_kind, target_item, target_person)
    if target_item and target_item.source == Sources.MANUAL.value and not user_tracks_item(user, target_item):
        message = gettext("Target title not found.")
        raise AssociationError(message, code="not_found")
    try:
        with transaction.atomic():
            return MediaAssociation.objects.create(
                user=user,
                source_item=source_item,
                target_kind=target_kind,
                target_item=target_item,
                target_person=target_person,
            )
    except IntegrityError as exc:
        message = gettext("This media is already associated with that target.")
        raise AssociationError(message, code="duplicate") from exc


def remove_association(user, association_id):
    """Delete one of the caller's associations. Returns whether a row matched."""
    deleted, _ = MediaAssociation.objects.filter(user=user, pk=association_id).delete()
    return bool(deleted)


def associations_for_source(user, source_item):
    """List the caller's associations starting at ``source_item``, targets loaded."""
    return (
        MediaAssociation.objects.filter(user=user, source_item=source_item)
        .select_related("target_item", "target_person", "source_item")
        .order_by("created_at", "id")
    )


def associations_for_target_item(user, target_item):
    """List the caller's associations pointing at a title, sources loaded."""
    return (
        MediaAssociation.objects.filter(user=user, target_item=target_item)
        .select_related("source_item", "target_item")
        .order_by("-created_at", "-id")
    )


def associations_for_target_person(user, target_person):
    """List the caller's associations pointing at a person, sources loaded."""
    return (
        MediaAssociation.objects.filter(user=user, target_person=target_person)
        .select_related("source_item", "target_person")
        .order_by("-created_at", "-id")
    )


def _visible_items(user):
    visible = ~Q(source=Sources.MANUAL.value)
    if user is not None:
        for media_type in TARGET_ITEM_TYPES:
            model = apps.get_model("app", media_type)
            visible |= Q(pk__in=model.objects.filter(user=user).values("item_id"))
    return Item.objects.filter(visible)


def find_item(source, media_id, media_type=None, user=None):
    """Return a known catalogue title by stable identity, or None."""
    rows = _visible_items(user).filter(source=source, media_id=str(media_id))
    if media_type:
        rows = rows.filter(media_type=media_type)
    return rows.first()


def find_person(source, source_person_id):
    """Return a known person by stable identity, or None."""
    return Person.objects.filter(source=source, source_person_id=str(source_person_id)).first()


def _item_payload(item):
    return {
        "source": item.source,
        "media_id": item.media_id,
        "media_type": item.media_type,
        "title": item.title,
        "image": item.image or "",
    } if item else None


def _person_payload(person):
    return {
        "source": person.source,
        "source_person_id": person.source_person_id,
        "name": person.name,
        "image": person.image or "",
    } if person else None


def association_payload(row):
    """Serialise one association with its target's stable identity and name."""
    return {
        "id": row.pk,
        "target_type": row.target_kind,
        "target_item": _item_payload(row.target_item),
        "target_person": _person_payload(row.target_person),
        "source_item": _item_payload(row.source_item),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def source_media_payload(association, video=None):
    """Serialise the source media behind an association for a target page."""
    item = association.source_item
    payload = _item_payload(item) or {}
    payload.update(
        {
            "association_id": association.pk,
            "watch_url": getattr(video, "watch_url", "") or "",
            "channel": getattr(video, "channel", "") or "",
            "href": reverse("media_details", kwargs={"source": item.source, "media_type": item.media_type,
                "media_id": item.media_id, "title": slugify(item.title)}),
        }
    )
    return payload


def personal_media_payloads(associations, user):
    """Payloads for a reverse listing, with video rows fetched in one query."""
    rows = list(associations)
    video_items = [row.source_item_id for row in rows if row.source_item.media_type == "video"]
    videos = {
        video.item_id: video
        for video in Video.objects.filter(user=user, item_id__in=video_items).only(
            "item_id", "channel", "watch_url"
        )
    }
    return [source_media_payload(row, videos.get(row.source_item_id)) for row in rows]


def candidate_items(query, limit=10, user=None):
    """Known titles matching ``query`` for the association picker."""
    query = (query or "").strip()
    if not query:
        return []
    rows = (
        _visible_items(user).filter(media_type__in=TARGET_ITEM_TYPES, title__folded__contains=query)
        .order_by("title")
        [:limit]
    )
    return [
        {
            "target_type": "item",
            "title": item.title,
            "label": item.title,
            "image": item.image or "",
            "target_item": _item_payload(item),
        }
        for item in rows
    ]


def candidate_people(query, limit=10):
    """Known people matching ``query`` for the association picker."""
    query = (query or "").strip()
    if not query:
        return []
    rows = Person.objects.filter(name__folded__contains=query).order_by("name")[:limit]
    return [
        {
            "target_type": "person",
            "title": person.name,
            "label": person.name,
            "image": person.image or "",
            "target_person": _person_payload(person),
        }
        for person in rows
    ]


def related_media_detail(user, item):
    """Return editable associations only for the viewer's tracked source."""
    if not user or getattr(user, "is_demo", False) or not user_tracks_item(user, item):
        return None
    return {"source": {"source": item.source, "media_id": item.media_id, "media_type": item.media_type},
            "rows": [association_payload(row) for row in associations_for_source(user, item)]}


def personal_media_for_item(user, item):
    """Return the viewer's links to a title, or no data for a public view."""
    if not user or not item:
        return []
    return personal_media_payloads(associations_for_target_item(user, item), user)
