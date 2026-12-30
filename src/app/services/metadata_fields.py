from datetime import date, datetime
from functools import wraps
from math import isfinite
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import URLValidator
from django.db import transaction
from django.urls import reverse
from django.utils.translation import gettext

from app import custom_metadata, helpers, local_covers
from app.models import (
    Item,
    MetadataFieldOverride,
    MetadataObservation,
)
from app.services import metadata_resolution
from app.services.floppy_identity import (
    can_view_identity,
    identity_for_item,
    member_identities,
    member_item_ids,
    owns_catalog_item,
)
from app.services.media_associations import user_tracks_item
from app.services.sync_lock import lock_identity_graph
from app.view_constants import DETAIL_CAROUSEL_FRAGMENT

FIELDS = (
    "title",
    "description",
    "poster",
    "backdrop",
    "logo",
    "episode_thumbnail",
    "release_date",
)
CATALOG_PROVIDERS = ("tmdb", "tvdb", "mal")
RATING_PROVIDERS = (
    "tmdb", "tvdb", "imdb", "mal", "trakt", "rottentomatoes", "opencritic",
    "hardcover", "mangabaka", "mangaupdates", "musicbrainz",
)
ARTWORK_FIELDS = {"poster", "backdrop", "logo", "episode_thumbnail"}
DETAIL_KEYS = {
    "title": "title",
    "description": "synopsis",
    "poster": "image",
    "backdrop": "backdrop",
    "logo": "logo",
    "episode_thumbnail": "episode_thumbnail",
    "release_date": "release_date",
}
DETAIL_DATE_KEYS = {
    "movie": "release_date",
    "show": "first_air_date",
    "season": "first_air_date",
    "episode": "air_date",
}


def metadata_preferences(viewer):
    """Read preferences with their public shape, including for anonymous reads."""
    data = getattr(viewer, "metadata_field_preferences", {})
    def known_providers(order):
        return [provider for provider in order if provider in CATALOG_PROVIDERS]

    return {
        "default_order": known_providers(data.get("default_order", ())),
        "field_orders": {
            field: order for field, stored in data.get("field_orders", {}).items()
            if field in FIELDS and (order := known_providers(stored))
        },
        "rating_visibility": {
            provider: visible for provider, visible in data.get("rating_visibility", {}).items()
            if provider in RATING_PROVIDERS
        },
    }


def _provider_order(values):
    if not isinstance(values, list) or any(
        value not in CATALOG_PROVIDERS for value in values
    ):
        message = "Choose catalog providers from the available list."
        raise ValidationError(message)
    if len(set(values)) != len(values):
        message = "Each provider may appear once in an order."
        raise ValidationError(message)
    return values


@transaction.atomic
def update_metadata_preferences(viewer, payload):
    """Merge one validated settings update under the viewer's row lock."""
    if (
        not getattr(viewer, "is_authenticated", False)
        or not viewer.is_active
        or viewer.is_demo
    ):
        raise PermissionDenied
    if not isinstance(payload, dict) or set(payload) - set(
        metadata_preferences(viewer)
    ):
        message = gettext("Unknown metadata preference.")
        raise ValidationError(message)
    user = get_user_model().objects.select_for_update().get(pk=viewer.pk)
    stored = metadata_preferences(user)
    if "default_order" in payload:
        stored["default_order"] = _provider_order(payload["default_order"])
    if "field_orders" in payload:
        orders = payload["field_orders"]
        if not isinstance(orders, dict) or set(orders) - set(FIELDS):
            message = "Choose a supported metadata field."
            raise ValidationError(message)
        for field, values in orders.items():
            if order := _provider_order(values):
                stored["field_orders"][field] = order
            else:
                stored["field_orders"].pop(field, None)
    if "rating_visibility" in payload:
        visible = payload["rating_visibility"]
        if not isinstance(visible, dict) or any(
            key not in RATING_PROVIDERS or not isinstance(value, bool)
            for key, value in visible.items()
        ):
            message = (
                "Rating visibility must be true or false for a supported provider."
            )
            raise ValidationError(message)
        stored["rating_visibility"].update(visible)
    if stored != metadata_preferences(user):
        user.metadata_field_preferences = stored
        user.save(update_fields=["metadata_field_preferences"])
    viewer.metadata_field_preferences = stored
    return stored


def can_edit_fields(identity, viewer):
    """Protect a viewer's edits with the exact catalog record's existing grant."""
    return bool(
        identity
        and not getattr(viewer, "is_demo", False)
        and owns_catalog_item(viewer, identity.item_id)
        and can_view_identity(identity, viewer)
    )


def _validate_override(identity, viewer, field):
    if not can_edit_fields(identity, viewer):
        raise PermissionDenied
    if field not in FIELDS:
        message = gettext("Unknown metadata field.")
        raise ValidationError(message)


def write_metadata_override(identity, viewer, field, value):
    """Write a private value. An empty string deliberately hides the value."""
    _validate_override(identity, viewer, field)
    if field == "episode_thumbnail" and identity.kind != "episode":
        message = "Episode thumbnails are only available for episodes."
        raise ValidationError(message)
    return _store_override(viewer, field, value, identity=identity)


def write_item_override(item, viewer, field, value):
    """Write a private value for a type without a permanent address."""
    _validate_item_override(item, viewer, field)
    return _store_override(viewer, field, value, item=item)


def clear_item_override(item, viewer, field):
    """Remove the viewer's private value from a type without a permanent address."""
    _validate_item_override(item, viewer, field)
    MetadataFieldOverride.objects.filter(user=viewer, item=item, field=field).delete()
    custom_metadata.forget_own_display_values(viewer)


def _validate_item_override(item, viewer, field):
    if getattr(viewer, "is_demo", False) or not (
        owns_catalog_item(viewer, item.pk) or user_tracks_item(viewer, item)
    ):
        raise PermissionDenied
    if field not in FIELDS:
        message = gettext("Unknown metadata field.")
        raise ValidationError(message)


def _store_override(viewer, field, value, **address):
    if not isinstance(value, str) or len(value) > (
        50000 if field == "description" else 2000
    ):
        message = "Enter a valid text value for this field."
        raise ValidationError(message)
    value = value.strip()
    if value and field == "release_date":
        try:
            value = date.fromisoformat(value).isoformat()
        except ValueError as error:
            message = "Enter a date in YYYY-MM-DD format."
            raise ValidationError(message) from error
    elif (
        value
        and field in ARTWORK_FIELDS
        and not local_covers.is_local(value)
    ):
        URLValidator(schemes=("https", "http"))(value)
        parsed = urlsplit(value)
        if parsed.username is not None or parsed.password is not None:
            message = "Artwork URLs cannot contain credentials."
            raise ValidationError(message)
    MetadataFieldOverride.objects.update_or_create(
        user=viewer, field=field, **address, defaults={"value": value}
    )
    custom_metadata.forget_own_display_values(viewer)
    return value


@transaction.atomic
def clear_metadata_override(identity, viewer, field):
    """Remove the viewer's overrides supplying this identity's selected field."""
    if identity.item_id:
        _validate_override(identity, viewer, field)
    elif not (
        getattr(viewer, "is_authenticated", False)
        and viewer.is_active
        and not viewer.is_demo
        and can_view_identity(identity, viewer)
    ):
        raise PermissionDenied
    custom_metadata.forget_own_display_values(viewer)
    overrides = MetadataFieldOverride.objects.filter(user=viewer, field=field)
    if identity.item_id and (identity.has_relationships or identity.shared_group_id):
        lock_identity_graph()
        members = member_identities(identity, viewer).filter(item_id__isnull=False)
        overrides.filter(identity__in=members).delete()
        return
    removed, _ = overrides.filter(identity=identity).delete()
    if not identity.item_id and not removed:
        raise PermissionDenied


def _field_value(value, origin, *, provider=None, language=None, source=None):
    result = {
        "value": value,
        "origin": origin,
        "provider": provider,
        "language": language,
    }
    if source and (identity := identity_for_item(source)):
        result.update(source_kind=identity.kind, source_id=str(identity.pk))
    return result


def _usable(value, field):
    if not isinstance(value, str) or not value.strip():
        return False
    return field not in ARTWORK_FIELDS or value not in (
        settings.IMG_NONE,
        "placeholder",
    )


def _legacy_field(item, field, *, custom=False):
    if field == "episode_thumbnail" and item.media_type != "episode":
        return None
    if field == "release_date":
        time = (
            helpers.extract_release_datetime(item.manual_metadata) if custom else None
        )
        time = time or item.release_datetime
        return time.date().isoformat() if isinstance(time, datetime) else time
    if field in ("backdrop", "logo"):
        return None
    attribute = "image" if field == "episode_thumbnail" else DETAIL_KEYS[field]
    if custom:
        if attribute == "image":
            attribute = custom_metadata.IMAGE_FIELD_NAME
        return custom_metadata.provider_value_for_item(item, attribute, fallback=None)
    return getattr(item, attribute, None)


def _stored_sources(item, identity, viewer):
    members = [item]
    if identity and identity.has_relationships:
        members += list(
            Item.objects.filter(pk__in=member_item_ids(identity, viewer))
            .exclude(pk=item.pk)
            .filter(source__in=CATALOG_PROVIDERS)
            .select_related("floppy_identity")
            .defer("watch_providers")
            .order_by("pk")
        )
    if item.media_type != "episode":
        return members, []
    coordinates = {(member.source, member.media_id) for member in members}
    shows = (
        Item.objects.filter(
            media_type="tv",
            source__in={source for source, _ in coordinates},
            media_id__in={native_id for _, native_id in coordinates},
        )
        .select_related("floppy_identity")
        .defer("watch_providers")
    )
    anime = item.library_media_type == "anime"
    shows = [
        show
        for show in shows
        if (show.source, show.media_id) in coordinates
        and (show.library_media_type == "anime") == anime
    ]
    return members, shows


def _provider_value(observations, field, *, inherit):
    seen_items = set()
    for row, source, ancestor in observations:
        if (ancestor and not inherit) or row.item_id in seen_items:
            continue
        entry = row.fields.get(field)
        if isinstance(entry, dict):
            seen_items.add(row.item_id)
        if isinstance(entry, dict) and _usable(entry.get("value"), field):
            return _field_value(
                entry["value"],
                "provider",
                provider=row.provider,
                language=entry.get("language"),
                source=source,
            )
    return None


def _rating(value):
    if not isinstance(value, dict):
        return None
    score, scale, votes = (value.get(key) for key in ("score", "scale", "vote_count"))
    if not all(
        isinstance(number, (float, int)) and not isinstance(number, bool)
        for number in (score, scale)
    ):
        return None
    valid = isfinite(score) and isfinite(scale) and 0 <= score <= scale and scale > 0
    if not valid or (votes is not None and (type(votes) is not int or votes < 0)):
        return None
    return {"score": score, "scale": scale, "vote_count": votes}


def select_metadata_fields(
    item, viewer, *, preference=metadata_resolution.PREFERENCE_NOT_LOADED,
):
    """Choose values from saved observations and the owning viewer's explicit edits."""
    preferences = metadata_preferences(viewer)
    result = {
        "active": False,
        "stored_only": bool(preferences["rating_visibility"]),
        "field_selection": {},
        "provider_ratings": {},
        "rating_visibility": preferences["rating_visibility"],
        "active_fields": (),
    }
    identity = identity_for_item(item)
    if not identity:
        return result
    owner = (
        viewer
        if getattr(viewer, "is_authenticated", False) and viewer.is_active
        else None
    )
    overrides = {}
    if owner:
        rows = MetadataFieldOverride.objects.filter(user=owner)
        if identity.has_relationships or identity.shared_group_id:
            peers = (
                member_identities(identity, owner)
                .filter(item_id__isnull=False)
                .exclude(pk=identity.pk)
            )
            inherited = rows.filter(identity__in=peers).order_by(
                "identity__original_item_id",
                "identity_id",
            )
            for field, value in inherited.values_list("field", "value"):
                overrides.setdefault(field, value)
        overrides.update(rows.filter(identity=identity).values_list("field", "value"))
    active_fields = set(
        FIELDS if preferences["default_order"] else preferences["field_orders"]
    )
    active_fields.update(overrides)
    result["active"] = bool(active_fields)
    result["stored_only"] = result["stored_only"] or result["active"]
    result["active_fields"] = active_fields
    members, shows = _stored_sources(item, identity, owner)
    sources = {source.pk: source for source in (*members, *shows)}
    ancestor_ids = {show.pk for show in shows}
    from app.services.metadata_observations import (
        normalize_language,
        stored_provider_ratings,
    )

    if owner is None:
        preference = None
    elif preference is metadata_resolution.PREFERENCE_NOT_LOADED:
        preference = metadata_resolution.metadata_provider_preference(owner, item)
    requested = normalize_language(
        metadata_resolution.metadata_language_default(owner, item, preference=preference)
    )
    observations = sorted(
        MetadataObservation.objects.filter(item_id__in=sources).order_by(
            "-observed_at", "pk"
        ),
        key=lambda row: (
            row.item_id in ancestor_ids,
            row.requested_language != requested,
            row.item_id != item.pk,
        ),
    )
    by_provider = {
        provider: [
            (row, sources[row.item_id], row.item_id in ancestor_ids)
            for row in observations
            if row.provider == provider
        ]
        for provider in CATALOG_PROVIDERS
    }
    visible = result["rating_visibility"]
    ratings = result["provider_ratings"]
    latest_ratings = {}
    for row in observations:
        if row.item_id in ancestor_ids:
            continue
        for provider, value in row.ratings.items():
            if provider not in RATING_PROVIDERS or not visible.get(provider, True):
                continue
            if not isinstance(value, dict):
                continue
            observed_at = value.get("observed_at") or row.observed_at.isoformat()
            if (
                provider not in latest_ratings
                or observed_at > latest_ratings[provider][0]
            ):
                latest_ratings[provider] = (observed_at, value)
    for provider, (_, value) in latest_ratings.items():
        if rating := _rating(value):
            ratings[provider] = rating
    for member in members:
        for provider, value in stored_provider_ratings(member).items():
            if provider not in latest_ratings and visible.get(provider, True):
                ratings.setdefault(provider, value)

    old_provider = (
        preference.provider if preference and (observations or item.manual_metadata) else None
    )
    default = preferences["default_order"] or list(
        dict.fromkeys((old_provider or item.source, item.source, *CATALOG_PROVIDERS))
    )
    custom = item.source == "manual" or old_provider == "manual"
    for field in FIELDS:
        order = preferences["field_orders"].get(field, default)
        if any(
            field in row.fields and (not ancestor or field == "backdrop")
            for provider in order
            for row, _, ancestor in by_provider.get(provider, ())
        ):
            active_fields.add(field)
        if field in overrides:
            selected = _field_value(overrides[field], "manual")
        elif field == "poster" and local_covers.is_local(item.image):
            selected = _field_value(item.image, "shared", source=item)
            active_fields.add(field)
        elif custom and _usable(
            value := _legacy_field(item, field, custom=True), field
        ):
            selected = _field_value(value, "shared", source=item)
            active_fields.add(field)
        else:
            selected = None
            for provider in order:
                observed = by_provider.get(provider, ())
                selected = _provider_value(observed, field, inherit=field == "backdrop")
                if selected:
                    break
            if (
                not selected
                and item.source in order
                and not any(
                    row.item_id == item.pk and field in row.fields
                    for row, _, _ in by_provider.get(item.source, ())
                )
                and _usable(value := _legacy_field(item, field), field)
            ):
                selected = _field_value(value, "unknown")
        result["field_selection"][field] = selected or _field_value(None, "unavailable")
    result["active"] = bool(active_fields)
    result["stored_only"] = result["stored_only"] or result["active"] or custom
    return result


def archived_metadata_fields(identity, viewer):
    """Preserve the original label and the viewer's exact archived overrides."""
    overrides = (
        dict(
            MetadataFieldOverride.objects.filter(
                user=viewer, identity=identity
            ).values_list("field", "value")
        )
        if getattr(viewer, "is_authenticated", False) and viewer.is_active
        else {}
    )
    selected = {field: _field_value(None, "unavailable") for field in FIELDS}
    selected["title"] = _field_value(identity.original_title, "unknown")
    selected.update(
        {field: _field_value(value, "manual") for field, value in overrides.items()}
    )
    return {
        "active": bool(overrides),
        "stored_only": True,
        "active_fields": set(overrides),
        "field_selection": selected,
        "provider_ratings": {},
        "rating_visibility": {},
    }


def field_edit_url(identity):
    """Build the shared browser and REST adapter's typed edit endpoint."""
    field_url = reverse(
        "api_floppy_metadata_field", args=[identity.kind, identity.pk, "title"]
    )
    return field_url.removesuffix("title/") + "{field}/"


def selection_controls(selection, identity, *, can_edit):
    """Build the shared web and API selection controls for an authorized context."""
    controls = {
        "field_selection": selection["field_selection"],
        "provider_ratings": selection["provider_ratings"],
        "metadata_active_fields": sorted(selection["active_fields"]),
        "rating_visibility": selection["rating_visibility"],
    }
    if can_edit:
        controls["metadata_field_url_template"] = field_edit_url(identity)
    return controls


def visible_rating(selection, provider, rating):
    """Apply a viewer's provider visibility to an already formatted rating."""
    if selection and not selection["rating_visibility"].get(provider, True):
        return None
    return rating


def observed_rating_chips(selection, *, exclude=()):
    """Return visible saved ratings for the shared detail score rows."""
    labels = {"tmdb": "TMDB", "tvdb": "TheTVDB", "imdb": "IMDb", "mal": "MyAnimeList", "trakt": "Trakt"}
    ratings = (selection or {}).get("provider_ratings", {})
    return [
        {
            "key": provider, "provider": provider, "label": labels[provider],
            "rating": rating["score"], "count": rating["vote_count"], "scale": rating["scale"],
        }
        for provider in labels
        if provider not in exclude and (rating := ratings.get(provider))
    ]


def apply_metadata_fields(metadata, selection, *, detail_kind=None):
    """Apply the same selected fields to web and API display payloads."""
    merged = dict(metadata)
    if selection["active"]:
        for field in selection["active_fields"]:
            key = DETAIL_KEYS[field]
            value = selection["field_selection"][field]["value"]
            merged[key] = value if value is not None else ""
        if "title" in selection["active_fields"]:
            merged["localized_title"] = merged["title"]
            merged["selected_title"] = merged["title"]
        if "release_date" in selection["active_fields"]:
            original_details = merged.get("details")
            details = (
                dict(original_details) if isinstance(original_details, dict) else {}
            )
            release_date = merged["release_date"] or None
            date_keys = details.keys() & {"release_date", "first_air_date", "air_date"}
            if detail_kind:
                if "start_date" in details:
                    date_keys.add("start_date")
                if not date_keys and release_date:
                    date_keys.add(DETAIL_DATE_KEYS[detail_kind])
            for key in date_keys:
                details[key] = release_date
            merged["details"] = details
    for provider, visible in selection["rating_visibility"].items():
        if not visible:
            merged.pop(f"{provider}_rating", None)
            if provider == merged.get("display_source", merged.get("source")):
                merged.pop("score", None)
                merged.pop("score_count", None)
    return merged


def display_field_sources(metadata, selection):
    """Report the actual displayed values for the fields still using legacy rendering."""
    from app.image_cache import rewrite_image_url

    result = dict(selection["field_selection"])
    for field in result.keys() - selection["active_fields"]:
        value = metadata.get(DETAIL_KEYS[field])
        if field == "release_date" and isinstance(value, (date, datetime)):
            value = value.isoformat()[:10]
        if value != result[field]["value"]:
            result[field] = (
                _field_value(value, "unknown")
                if _usable(value, field)
                else _field_value(None, "unavailable")
            )
    for field in result.keys() & ARTWORK_FIELDS:
        if value := result[field]["value"]:
            result[field] = {**result[field], "image_url": rewrite_image_url(value)}
    return result


def apply_detail_selection(request, metadata, selection):
    """Apply the display fields and report the values the browser will render."""
    if not selection:
        return metadata
    merged = apply_metadata_fields(
        metadata, selection, detail_kind=request.floppy_identity.kind
    )
    controls = getattr(request, "floppy_controls", {}).get("model")
    if controls is not None:
        controls["field_selection"] = display_field_sources(merged, selection)
    return merged


def apply_carousel_fields(carousel, selection):
    """Apply the selected backdrop and logo to the existing gallery."""
    fields = selection["active_fields"]
    if not fields.intersection({"backdrop", "logo"}):
        return carousel
    from app.image_cache import rewrite_image_url

    gallery = dict(carousel or {})
    hero = dict(gallery.get("hero") or {})
    overview = dict(gallery.get("overview") or {})
    if "backdrop" in fields:
        hero["url"] = rewrite_image_url(
            selection["field_selection"]["backdrop"]["value"] or ""
        )
    if "logo" in fields:
        hero["logo_url"] = rewrite_image_url(
            selection["field_selection"]["logo"]["value"] or ""
        )
    if hero.get("url"):
        overview = {**hero, "thumb_url": hero["url"]} if hero.get("logo_url") else None
        if not overview and not gallery.get("photos") and not gallery.get("video"):
            gallery["photos"] = [{"url": hero["url"], "thumb_url": hero["url"]}]
    else:
        overview = None
        if not hero.get("logo_url"):
            hero = None
    if not (hero or overview or gallery.get("video") or gallery.get("photos")):
        return None
    return {**gallery, "overview": overview, "hero": hero}


def stored_detail_metadata(view):
    """Select stored detail metadata once for a permanent address."""

    @wraps(view)
    def render(request, *args, **kwargs):
        from app.providers.services import cached_provider_reads

        identity = getattr(request, "floppy_identity", None)
        if not identity or not identity.item_id:
            return view(request, *args, **kwargs)
        viewer = request.user if request.GET.get("public_view") != "1" else None
        owner = viewer if getattr(viewer, "is_active", False) else None
        preference = metadata_resolution.metadata_provider_preference(owner, identity.item)
        selection = select_metadata_fields(identity.item, viewer, preference=preference)
        if owner is not None and identity.kind in {"movie", "show"}:
            request.detail_metadata_preference = preference
        allow_live_gallery = request.GET.get("fragment") == DETAIL_CAROUSEL_FRAGMENT
        selection["stored_only"] |= not allow_live_gallery
        request.metadata_field_selection = selection
        controls = getattr(request, "floppy_controls", {}).get("model")
        if controls is not None:
            controls.update(selection_controls(
                selection, identity, can_edit=can_edit_fields(identity, viewer),
            ))
        with cached_provider_reads(enabled=selection["stored_only"]):
            return view(request, *args, **kwargs)

    return render
