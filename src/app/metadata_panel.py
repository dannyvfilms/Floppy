"""Props for the Track window's Metadata tab sections.

Each section is one shared React card group (`frontend/ui/MetadataPanel.jsx`)
mounted over its server form in `media_metadata_panel.html`. The strings reuse
that template's msgids so existing translations apply to both.
"""

from django import forms
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext as _

from app.models import MediaTypes
from app.services import media_associations as association_service
from app.templatetags import app_tags
from users.templatetags import user_tags


def _with_query(url, **query):
    return f"{url}?{urlencode(query)}"


def _match(ctx):
    item = ctx.get("match_item")
    media_type = ctx.get("media_type")
    tracked = ctx.get("current_instance")
    switch_target = ctx.get("tv_provider_switch_target")
    can_fix = bool(item) and media_type in (MediaTypes.MOVIE.value, MediaTypes.TV.value)
    can_order = media_type == MediaTypes.TV.value and bool(tracked)
    if not (can_fix or can_order or switch_target):
        return None
    rows = []
    order = getattr(tracked, "active_episode_order", None) if can_order else None
    if order:
        rows.append(
            {"type": "value", "label": _("Episode order:"), "value": str(order.label)}
        )
    if can_fix:
        rows.append(
            {
                "type": "link",
                "icon": "sync",
                "label": _("Fix match"),
                "href": reverse("match_fix", args=[item.id]),
            }
        )
    if switch_target:
        rows.append(
            {
                "type": "link",
                "icon": "repeat",
                "label": _("Move tracking to TVDB")
                if switch_target == "tvdb"
                else _("Move tracking to TMDB"),
                "href": reverse("switch_tv_provider", args=[item.id]),
            }
        )
    if can_order:
        rows.append(
            {
                "type": "link",
                "icon": "arrowsUpDown",
                "label": _("Episode ordering"),
                "href": reverse("episode_ordering_settings", args=[tracked.pk]),
            }
        )
    return {
        "title": _("Match & Ordering"),
        "help": _(
            "Correct which title this entry is matched to, or change how its "
            "episodes are ordered."
        ),
        "rows": rows,
    }


def _preference_args(ctx):
    return {
        "source": ctx["identity_provider"],
        "media_type": ctx["media_type"],
        "media_id": ctx["metadata_item"].media_id,
    }


def _provider(ctx):
    options = ctx.get("metadata_provider_options")
    if not (ctx.get("can_update_metadata_provider") and options and ctx.get("metadata_item")):
        return None
    identity_label = ctx.get("identity_provider_label", "")
    display = ctx.get("display_provider")
    display_label = ctx.get("display_provider_label", "")
    status = ctx.get("metadata_provider_mapping_status")
    choices = [
        {"value": option.value, "label": str(option.label)} for option in options
    ]
    if display not in {choice["value"] for choice in choices}:
        # The current source is not offered as a switch target; still show it.
        choices.insert(0, {"value": display, "label": str(display_label)})
    rows = [
        {
            "type": "select",
            "name": "provider",
            "icon": "globe",
            "label": _("Provider"),
            "value": display,
            "options": choices,

        },
        {
            "type": "value",
            "icon": "history",
            "label": _("Tracking source"),
            "value": str(identity_label),
        },
    ]
    if status in ("missing", "mapped"):
        rows.append(
            {
                "type": "value",
                "icon": "link",
                "label": _("Mapping"),
                "value": _("Mapping needed") if status == "missing" else _("Mapped"),
            }
        )
    section = {
        "title": _("Metadata Provider"),
        "help": _(
            "Display metadata can differ from tracking. Watch history stays on "
            "%(value_1)s until you explicitly migrate a title."
        )
        % {"value_1": identity_label},
        "rows": rows,
        "submit": {
            "label": _("Save Provider"),
            "action": reverse(
                "update_metadata_provider_preference", kwargs=_preference_args(ctx)
            ),
        },
    }
    if display != ctx.get("identity_provider"):
        message = (
            _("No automatic match was found on %(value_1)s.")
            if status == "missing"
            else _("Wrong match? Search %(value_1)s to pick the correct title.")
        )
        section["search"] = {
            "label": _("Search"),
            "resultsId": "remap-search-results",
            "help": message % {"value_1": display_label},
            "placeholder": _("Search %(value_1)s...") % {"value_1": display_label},
            "url": _with_query(
                reverse("search_remap_candidates", kwargs=_preference_args(ctx)),
                provider=display,
                return_url=ctx.get("return_url", ""),
            ),
        }
    return section


def _language(ctx):
    options = ctx.get("metadata_language_options")
    if not (ctx.get("can_update_metadata_language") and options and ctx.get("metadata_item")):
        return None
    return {
        "title": _("Metadata Language"),
        "help": _("Override your global metadata language for this title only."),
        "rows": [
            {
                "type": "select",
                "name": "language",
                "icon": "globe",
                "label": _("Language"),
                "value": ctx.get("selected_metadata_language") or "",
                "options": [
                    {"value": code, "label": _(str(label))} for code, label in options
                ],
            }
        ],
        "submit": {
            "label": _("Save Language"),
            "action": reverse(
                "update_metadata_language_preference", kwargs=_preference_args(ctx)
            ),
        },
    }


def _library_move(ctx):
    move = ctx.get("library_move_context")
    item = ctx.get("metadata_item")
    if not (ctx.get("can_move_library_item") and item and move):
        return None
    return {
        "title": _("Move to %(value_1)s") % {"value_1": move["target_label"]},
        "help": _(
            "Search %(value_1)s for the matching show. The selected title becomes "
            "the new tracking identity while your watch history and owned relations "
            "are retained when the destination supports them."
        )
        % {"value_1": move["target_source_label"]},
        "rows": [],
        "search": {
            "label": _("Search"),
            "resultsId": "library-move-results",
            "placeholder": _("Search %(value_1)s...")
            % {"value_1": move["target_label"]},
            "url": _with_query(
                reverse("search_library_move_candidates", kwargs={"item_id": item.id}),
                return_url=ctx.get("return_url", ""),
            ),
            "onFocus": True,
        },
    }


_FIELD_ICONS = {
    "title": "edit",
    "original_title": "edit",
    "localized_title": "globe",
    "image": "image",
    "image_url": "image",
    "genres": "tag",
    "release_date": "calendar",
    "start_date": "calendar",
    "end_date": "calendar",
    "status": "circleCheck",
    "runtime": "clock",
    "studios": "building",
    "country": "mapPin",
    "languages": "globe",
}


def _form_row(field):
    widget = field.field.widget
    if isinstance(widget, forms.Textarea):
        kind = "multiline"
    elif getattr(widget, "input_type", "") in ("number", "date"):
        kind = widget.input_type
    else:
        kind = "text"
    value = field.value()
    return {
        "type": kind,
        "icon": _FIELD_ICONS.get(field.name, "page"),
        "name": field.html_name,
        "label": _(str(field.label)),
        "value": "" if value is None else str(value),
        "placeholder": str(widget.attrs.get("placeholder", "")),
        "help": str(field.help_text or ""),
        "required": field.field.required,
    }


def _custom(ctx):
    form = ctx.get("manual_metadata_form")
    if not form:
        return None
    return {
        "title": _("Custom Metadata"),
        "help": _(
            "These overrides only affect this item while Custom is selected as the "
            "display provider."
        ),
        "rows": [_form_row(field) for field in form],
        "submit": {
            "label": _("Save Metadata"),
            "action": ctx.get("manual_metadata_formaction", ""),
        },
    }


def _image(ctx):
    field = ctx.get("image_field")
    if not field or ctx.get("manual_metadata_form") or ctx.get("can_change_cover"):
        return None
    item_id = ctx.get("image_save_item_id")
    label = _(str(field.label))
    value = field.value() or ""
    section = {
        "title": label,
        "rows": [
            {
                "type": "text",
                "name": "image_url" if item_id else field.html_name,
                "icon": "image",
                "label": label,
                "value": str(value),
                "placeholder": "https://example.com/poster.jpg",
            }
        ],
    }
    if item_id:
        section["submit"] = {
            "label": _("Save Image"),
            "action": reverse("update_item_image", args=[item_id]),
        }
    else:
        section["formId"] = ctx.get("track_form_id")
        section["note"] = _(
            "Save this image from the General tab when you add or update the entry."
        )
    return section


def _season_row(season, ctx):
    number = season.get("season_number")
    count = next(
        (
            value
            for value in (
                season.get("max_progress"),
                season.get("episode_count"),
                (season.get("details") or {}).get("episodes"),
            )
            if value is not None and value != ""
        ),
        None,
    )
    detail = []
    if season.get("is_mapped_target"):
        detail.append(_("Conversion target"))
    if season.get("first_air_date"):
        detail.append(
            str(user_tags.user_date_format(season["first_air_date"], ctx["user"]))
        )
    start, end = season.get("mapped_episode_start"), season.get("mapped_episode_end")
    if season.get("is_mapped_target") and start and end:
        detail.append(
            _("%(value_1)s episodes: E%(value_2)s-E%(value_3)s")
            % {
                "value_1": ctx["identity_provider"].upper(),
                "value_2": start,
                "value_3": end,
            }
        )
    return {
        "type": "value",
        "label": _("Specials")
        if number == 0
        else _("Season %(value_1)s") % {"value_1": number},
        "value": _("? episodes")
        if count is None
        else _("%(value_1)s episodes") % {"value_1": count},
        "help": " · ".join(detail),
    }


def _grouped(ctx):
    preview = ctx.get("grouped_preview")
    item = ctx.get("metadata_item")
    if not (ctx.get("can_migrate_grouped_anime") and preview and item):
        return None
    identity = ctx["identity_provider"].upper()
    display = (ctx.get("display_provider") or "").upper()
    summary = [
        f"{_('%(value_1)s organizes this anime as') % {'value_1': display}} "
        f"{app_tags.display_title(preview, ctx['user'])}"
        f"{_(', with seasons grouped under one main show.')}"
    ]
    target = ctx.get("grouped_preview_target")
    if target:
        sentence = (
            f"{_('This %(value_1)s entry would convert to') % {'value_1': identity}} "
            f"{target.get('season_title') or 'Unknown season'}"
        )
        if target.get("episode_start") and target.get("episode_end"):
            sentence += _(", episodes %(value_1)s-%(value_2)s") % {
                "value_1": target["episode_start"],
                "value_2": target["episode_end"],
            }
        elif target.get("episode_start"):
            sentence += " " + _("starting at episode %(value_1)s") % {
                "value_1": target["episode_start"]
            }
        summary.append(f"{sentence}.")
    summary.append(
        _(
            "Nothing changes until you click Convert to Grouped Series. Your existing "
            "%(value_1)s entry stays in place until then."
        )
        % {"value_1": identity}
    )
    seasons = (preview.get("related") or {}).get("seasons") or []
    return {
        "title": _("Convert to Grouped Series"),
        "help": _(
            "See how this %(value_1)s entry will map into a single show with seasons "
            "before you convert it."
        )
        % {"value_1": identity},
        "paragraphs": summary,
        "rows": [_season_row(season, ctx) for season in seasons],
        "submit": {
            "label": _("Convert to Grouped Series"),
            "action": reverse("migrate_grouped_anime", kwargs=_preference_args(ctx)),
            "values": {"provider": ctx.get("display_provider")},
        },
    }


_TYPE_LABELS = {value: str(label) for value, label in MediaTypes.choices}


def _associations(ctx):
    user = ctx.get("user")
    item = ctx.get("metadata_item")
    if not (user and item and association_service.user_tracks_item(user, item)):
        return None
    rows = []
    for association in association_service.associations_for_source(user, item):
        if association.target_item is not None:
            label = association.target_item.title
            kind = _(_TYPE_LABELS.get(association.target_item.media_type, association.target_item.media_type))
        else:
            label = association.target_person.name
            kind = _("Person")
        rows.append(
            {
                "type": "association",
                "id": association.pk,
                "label": label,
                "value": kind,
                "removeLabel": _("Remove"),
                "removeAction": reverse("association_remove", args=[association.pk]),
                "returnUrl": ctx.get("return_url", ""),
            }
        )
    return {
        "title": _("Related Media"),
        "help": _(
            "Link this media to titles or people it relates to, such as an "
            "interview with an actor about a show. Only you can see these links."
        ),
        "rows": rows,
        "search": {
            "label": _("Add association"),
            "resultsId": "association-results",
            "placeholder": _("Search titles and people..."),
            "url": _with_query(
                reverse("association_candidates", args=[item.id]),
                return_url=ctx.get("return_url", ""),
            ),
        },
    }


_SECTIONS = {
    "associations": _associations,
    "match": _match,
    "provider": _provider,
    "language": _language,
    "move": _library_move,
    "custom": _custom,
    "image": _image,
    "grouped": _grouped,
}


def sections(ctx, csrf):
    """Return one island payload per section this record's Metadata tab shows."""
    payloads = {}
    for name, build in _SECTIONS.items():
        section = build(ctx)
        if section is None:
            continue
        submit = section.get("submit")
        if submit:
            values = submit.setdefault("values", {})
            values["return_url"] = ctx.get("return_url", "")
        payloads[name] = {
            "propsId": f"metadata-{name}-{ctx.get('track_form_id', '')}",
            "csrf": csrf,
            "model": section,
        }
    return payloads
