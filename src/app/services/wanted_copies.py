"""Wanted volumes and per-copy covers, shared by the API and the CLZ importer.

See ``WantedCopy``: a wanted volume is never a ``CollectionEntry``, so nothing
that counts owned media can pick it up.
"""

from django.db import transaction

from app import local_covers
from app.models import CollectionEntry, CollectionField, WantedCopy

# The custom fields that carry a copy's number, by name, and how to show them.
COPY_NUMBER_LABELS = {
    "volume": "Vol. %s",
    "issue nr": "#%s",
    "issue": "#%s",
    "issue number": "#%s",
}
# Fields that tell two copies of one number apart.
EDITION_LABELS = ("edition", "variant", "variant description")


def copy_labels(user, copies):
    """Return ``{copy id: "Vol. 3"}`` for copies whose values carry a number.

    *copies* must all be one model: entry and wanted ids overlap.
    """
    numbering = {}
    for field in CollectionField.objects.filter(group__user=user):
        pattern = COPY_NUMBER_LABELS.get(field.label.strip().casefold())
        if pattern:
            numbering[str(field.id)] = pattern
    labels = {}
    for copy in copies:
        for field_id, pattern in numbering.items():
            value = (copy.custom_field_values or {}).get(field_id)
            if value in (None, ""):
                continue
            number = f"{value:g}" if isinstance(value, float) else str(value)
            labels[copy.id] = pattern % number
            break
    return labels


def pending(user, **filters):
    """Return the user's wanted copies that have not been acquired."""
    return WantedCopy.objects.filter(
        user=user, acquired_entry__isnull=True, **filters
    ).select_related("item")


def serialize_wanted(user, copies):
    """Return wanted copies as the plain rows both clients draw."""
    copies = list(copies)
    numbers = copy_labels(user, copies)
    edition_ids = [
        str(pk)
        for pk, label in CollectionField.objects.filter(group__user=user)
        .values_list("id", "label")
        if label.strip().casefold() in EDITION_LABELS
    ]
    rows = []
    for copy in copies:
        values = copy.custom_field_values or {}
        details = [str(values[key]) for key in edition_ids if values.get(key)]
        rows.append(
            {
                "id": copy.id,
                "item_id": copy.item_id,
                "label": numbers.get(copy.id, ""),
                "details": " · ".join(filter(None, [copy.media_type, *details])),
                # What to draw: the volume's jacket, else the series artwork.
                # Named "image" so the API resolves it like other artwork.
                "image": copy.image or copy.item.image,
            },
        )
    rows.sort(key=lambda row: (_number_key(row["label"]), row["id"]))
    return rows


def _number_key(label):
    """Sort "Vol. 2" before "Vol. 10", unnumbered last."""
    number = label.rpartition(" ")[2].lstrip("#")
    try:
        return (0, float(number), label)
    except ValueError:
        return (1, 0.0, label)


def acquire(user, wanted_id):
    """Move a wanted copy into the collection, or return None if it is not there.

    Only the copy is created: no tracking, progress or list membership changes.
    """
    with transaction.atomic():
        wanted = (
            WantedCopy.objects.select_for_update()
            .filter(id=wanted_id, user=user, acquired_entry__isnull=True)
            .first()
        )
        if wanted is None:
            return None
        entry = CollectionEntry.objects.create(
            user=user,
            item=wanted.item,
            media_type=wanted.media_type,
            image=wanted.image,
            custom_field_values=wanted.custom_field_values,
        )
        wanted.acquired_entry = entry
        wanted.save(update_fields=["acquired_entry"])
    return entry


def set_copy_cover(copy, value):
    """Give an owned or wanted copy its own cover; blank restores the item's."""
    previous = copy.image
    if previous == value:
        return
    copy.image = value
    copy.save(update_fields=["image"])
    local_covers.discard_if_unused(previous)
