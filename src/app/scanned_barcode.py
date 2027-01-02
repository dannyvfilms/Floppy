"""Carry a searched barcode into the add-to-collection form.

A search for a barcode (typed or camera-scanned) remembers the code for the
titles that search returned. The add-copy form of one of those titles prefills
its Barcode field with it, for review before saving. Nothing is saved here, and
no other title ever receives the code. The memory lives in the cache, so web and
native clients share it and it expires by itself.
"""

import re

from django.core.cache import cache
from django.db import transaction

from app.models import CollectionField, CollectionFieldGroup, CollectionFieldType

FIELD_LABEL = "Barcode"
# POST name and custom-field id used while the user has no Barcode field yet.
NEW_FIELD_ID = "barcode"
NEW_FIELD_INPUT = f"custom_field_{NEW_FIELD_ID}"
REMEMBER_SECONDS = 60 * 60
_BARCODE_RE = re.compile(r"\d{8,18}|\d{9}[\dX]")


def barcode_digits(text):
    """Return *text* without spaces and hyphens if it is a barcode, else ``""``."""
    digits = re.sub(r"[\s-]", "", str(text or "")).upper()
    return digits if _BARCODE_RE.fullmatch(digits) else ""


def _cache_key(user):
    return f"scanned_barcode:{user.pk}"


def _item_key(item):
    get = item.get if isinstance(item, dict) else lambda name: getattr(item, name, None)
    return f"{get('media_type')}|{get('source')}|{get('media_id')}"


def remember(user, query, results):
    """Note that *query*, if it is a barcode, returned these search results."""
    if not user.is_authenticated or not barcode_digits(query):
        return
    keys = {_item_key(result["item"]) for result in results}
    if not keys:
        return
    # Text as entered: leading zeros and supplements are kept.
    code = str(query).strip()
    stored = cache.get(_cache_key(user))
    if stored and stored["code"] == code:
        keys |= stored["keys"]
    cache.set(_cache_key(user), {"code": code, "keys": keys}, REMEMBER_SECONDS)


def recall(user, item):
    """Return the barcode whose search returned *item*, or ``""``."""
    stored = cache.get(_cache_key(user))
    return stored["code"] if stored and _item_key(item) in stored["keys"] else ""


def forget(user, item):
    """Drop *item* once a copy of it was saved, so it is not prefilled again."""
    stored = cache.get(_cache_key(user))
    if stored and _item_key(item) in stored["keys"]:
        stored["keys"].discard(_item_key(item))
        cache.set(_cache_key(user), stored, REMEMBER_SECONDS)


def find_field(user, media_type=None):
    """Return the user's Barcode field, preferring one shown for *media_type*."""
    fields = list(
        CollectionField.objects.filter(
            group__user=user,
            label__iexact=FIELD_LABEL,
        ).order_by("id"),
    )
    return next(
        (field for field in fields if media_type in field.media_types),
        fields[0] if fields else None,
    )


def ensure_field(user, media_type):
    """Return a Barcode field shown for *media_type*, creating or widening one."""
    with transaction.atomic():
        field = find_field(user, media_type)
        if field is None:
            group, _ = CollectionFieldGroup.objects.get_or_create(
                user=user,
                name="Identifiers",
                defaults={
                    "position": CollectionFieldGroup.objects.filter(user=user).count(),
                },
            )
            return CollectionField.objects.create(
                group=group,
                label=FIELD_LABEL,
                field_type=CollectionFieldType.TEXT,
                options=[],
                media_types=[media_type],
                position=group.fields.count(),
            )
        if media_type not in field.media_types:
            field.media_types = [*field.media_types, media_type]
            field.save(update_fields=["media_types", "updated_at"])
        return field
