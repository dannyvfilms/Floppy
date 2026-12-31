"""The one payload a provider page is drawn from, on the web and in the app.

``provider_views.provider_detail`` builds the context for a tab; ``build`` turns it into the JSON that
``frontend/pages/ProviderDetailView.jsx`` draws. The web page embeds it and the API returns it, so a tab
cannot offer something on one platform and not on the other. No saved secret is ever included.
"""

from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext

from app import helpers as app_helpers
from app.log_safety import redact_secrets
from app.models import Item, Sources
from integrations.imports import media_types
from integrations.models import YouTubeAccount, YouTubeHistoryExport
from integrations.rating_services import SERVICES
from users.templatetags.user_tags import user_datetime_format

# Providers whose account is linked through a browser or device-code hand-off.
BROWSER_HANDOFF = frozenset({"plex", "trakt", "simkl", "mal", "anilist", "wetrakr", "tmdb", "storyteller"})
# Providers whose connection a saved account can re-probe.
TESTABLE = frozenset({"jellyfin", "radarr", "sonarr", "mylar", "kapowarr"})
# Providers that hold several servers at once.
INSTANCES = frozenset({"radarr", "sonarr", "mylar", "kapowarr"})
# Providers whose "Sync now" posts only saved-account parameters.
SYNC_NOW = frozenset({
    "audiobookshelf", "radarr", "sonarr", "mylar", "kapowarr", "stremio", "storyteller", "koreader",
    "pocketcasts", "gpodder", "xbox", "psn", "lastfm", "koito", "listenbrainz", "kavita", "komga", "bookorbit",
    "vestigo", "romm", "tubehaus",
})
# Username-driven imports and schedules: provider slug -> web import route.
IMPORT_ROUTES = {
    "trakt": "import_trakt_public",
    "mal": "import_mal",
    "kitsu": "import_kitsu",
    "steam": "import_steam",
    "anilist": "import_anilist_public",
}
# Webhook and addon URLs disclose permanent account credentials, so only a signed-in session reads them.
CREDENTIAL_GUIDES = frozenset({"plex", "jellyfin", "emby", "kodi", "seerr", "stremio", "tautulli"})
_HIDDEN_KEYS = frozenset({"csrf", "next", "pinUrl", "setupUrl", "saveUrl", "clearUrl", "personalUrl"})

# What the Sync now button brings in, by provider.
SYNC_COPY = {
    "audiobookshelf": gettext_lazy("Import the latest audiobook progress from your connected account."),
    "bookorbit": gettext_lazy("Import the latest reading data from your connected account."),
    "kavita": gettext_lazy("Import the latest reading progress from your connected account."),
    "komga": gettext_lazy("Import the latest reading progress from your connected account."),
    "koreader": gettext_lazy("Sync reading progress using your import schedule."),
    "storyteller": gettext_lazy("Sync your books from Storyteller."),
    "romm": gettext_lazy("Import the latest games and played hours from your connected server."),
    "tubehaus": gettext_lazy("Import the latest watch history from your TubeHaus server."),
    "vestigo": gettext_lazy("Import the latest games and played hours from your connected server."),
    "stremio": gettext_lazy("Sync watched movies and episodes from your Stremio library."),
    "pocketcasts": gettext_lazy("See what you listened to."),
    "gpodder": gettext_lazy("Sync your podcast history."),
    "lastfm": gettext_lazy("Import your latest Last.fm listens."),
    "koito": gettext_lazy("Import your latest Koito listens. Floppy never sends listens back."),
    "listenbrainz": gettext_lazy("Import your latest listens from listenbrainz.org. Floppy never sends listens back."),
    "xbox": gettext_lazy("Sync played games and hours played. Not every title reports hours."),
    "psn": gettext_lazy("Sync played games and hours played."),
    "radarr": gettext_lazy("Sync owned movies from Radarr."),
    "sonarr": gettext_lazy("Sync owned shows from Sonarr."),
    "mylar": gettext_lazy("Sync owned comics from Mylar."),
    "kapowarr": gettext_lazy("Sync owned comics from Kapowarr."),
}


def clean(value):
    """Make a view model JSON-safe and drop browser-only keys (CSRF, web URLs)."""
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items() if key not in _HIDDEN_KEYS}
    if isinstance(value, (list, tuple)):
        return [clean(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(clean(item) for item in value)
    return value


def _flag(value):
    return value() if callable(value) else value


def import_tasks(user, slug):
    """Return the provider's schedules and recent import results."""
    from users.provider_catalog import activity_sources

    return user.get_import_tasks(sources=activity_sources(slug), refresh_results=False)


def schedule_rows(data):
    """List recurring imports with the task name that removes them."""
    return [
        {
            "task_name": entry["task"].name,
            "source": entry.get("source"),
            "username": entry.get("username"),
            "last_run": entry.get("last_run"),
            "next_run": entry.get("next_run"),
            "frequency": entry.get("schedule"),
            "mode": entry.get("mode"),
        }
        for entry in data.get("schedules", [])
        if entry.get("task")
    ]


def activity_rows(data):
    """List the latest import results in their short form."""
    return [
        {
            "source": entry.get("source"),
            "status": entry.get("status"),
            "date": entry.get("date"),
            "summary": redact_secrets(str(entry.get("summary") or "")),
        }
        for entry in data.get("results", [])[:20]
    ]


def connection_block(slug, context, item, request):
    """Describe how a client connects this provider, without any saved secret."""
    connection = context.get("account_connection")
    if slug in BROWSER_HANDOFF:
        mode = "browser"
    elif (connection and connection.get("fields")) or (
        {"koreader", "seerr_settings"} & set(context.get("provider_forms") or {})
    ):
        mode = "form"
    elif connection and connection.get("connectUrl"):
        mode = "browser"
    elif connection:
        mode = "none"
    else:
        mode = "browser" if item.get("connection") and not item.get("credential") else "none"
    return {
        "mode": mode,
        "browserUrl": _tab_url(request, slug, "connection"),
        "account": clean(connection) if connection else None,
        "canLink": slug in BROWSER_HANDOFF,
        "canTest": slug in TESTABLE,
        "canSync": slug in SYNC_NOW,
        "canSchedule": slug in IMPORT_ROUTES,
    }


def _tab_url(request, slug, tab):
    return app_helpers.build_absolute_app_url(request, reverse("provider_detail", args=[slug]) + f"?tab={tab}")


def import_card(request, slug, context):
    """Return the Import card, giving browser-only sources the web page to open from the app."""
    card = context.get("file_import")
    if not card or "sources" not in card:
        return card
    for source in card["sources"]:
        if source["model"].get("native", {}).get("type") == "browser":
            source["model"]["browserUrl"] = _tab_url(request, slug, "import")
    return card


def import_review(user):
    """Link to the Netflix plays the importer could not match, saying how many wait."""
    from integrations.models import NetflixPendingRow

    count = NetflixPendingRow.objects.filter(user=user, status=NetflixPendingRow.Status.PENDING.value).count()
    label = ngettext(
        "Review %(counter)s play that needs a title", "Review %(counter)s plays that need a title", count,
    ) % {"counter": count} if count else _("Netflix review")
    return {"label": label, "url": reverse("netflix_pending")}


def account_import(request, slug, context):
    """Describe a saved account's import: what it brings in, when it last ran and what failed."""
    if slug not in SYNC_NOW:
        return None
    when = lambda value: user_datetime_format(value, request.user)  # noqa: E731
    model = {"description": str(SYNC_COPY[slug]), "syncLabel": _("Sync now"), "facts": [], "error": "", "instances": [], "connect": None,
             "mediaChoice": media_types.field(slug, media_types.saved(request.user, slug))}
    if slug in INSTANCES:
        rows = context.get(f"{slug}_instances") or []
        model["instances"] = [{
            "id": row.pk, "name": row.display_name, "url": row.base_url, "connected": bool(_flag(row.is_connected)),
            "error": redact_secrets(row.last_error_message or ""),
        } for row in rows]
    else:
        account = context.get(f"{slug}_account")
        if account:
            name = getattr(account, "gamertag", "") or getattr(account, "online_id", "") or getattr(account, "lastfm_username", "")
            if slug == "listenbrainz":
                name = account.username
            if name:
                model["facts"].append({"label": _("Account"), "value": name})
            if getattr(account, "last_sync_at", None):
                model["facts"].append({"label": _("Last sync"), "value": when(account.last_sync_at)})
            model["error"] = redact_secrets(getattr(account, "last_error_message", "") or "")
        if slug in {"lastfm", "koito", "listenbrainz"} and account:
            status = str(context.get(f"{slug}_history_status_label") or "")
            total = context.get(f"{slug}_history_total_pages")
            if total and context.get(f"{slug}_history_current_page"):
                status += " " + _("(page %(page)s of %(total)s)") % {"page": context[f"{slug}_history_current_page"], "total": total}
            model["facts"].append({"label": _("Full history"), "value": status})
            if account.history_import_completed_at:
                model["facts"].append({"label": _("Finished"), "value": when(account.history_import_completed_at)})
            if account.history_import_status == "failed" and account.history_import_last_error_message:
                model["error"] = redact_secrets(account.history_import_last_error_message)
        if slug == "psn":
            # Its form below starts the sync, because it also asks about playtime.
            model["syncLabel"] = ""
            sessions = request.user.game_logging_style == "sessions"
            model["facts"].append({"label": _("Game logging"), "value": _("Sessions") if sessions else _("Repeats"),
                                   "help": _("Each sync adds one entry for the hours played since the last one. Change how History shows it in Preferences.")})
        if slug == "xbox" and request.user.import_frequency != "once":
            model["syncLabel"] = _("Schedule sync")
        if slug == "xbox":
            # The button follows the schedule chosen above it, before it is saved.
            model["scheduleLabels"] = {"once": _("Sync now"), "recurring": _("Schedule sync")}
    # A saved account that lost its connection still shows its error and can be tried again.
    if not context["provider"]["state"]["account_saved"]:
        model["connect"] = {"text": _("Connect this provider before starting an import."), "label": _("Open Connection")}
    return model


def _delivery_rows(status):
    """Return counts and the latest results of what Floppy sent to a service."""
    counts = status.get("counts") or {}
    rows = [{"label": label, "value": str(counts.get(key) or 0), "tone": "warning" if key == "failed" and counts.get(key) else ""}
            for key, label in (("pending", _("Waiting")), ("in_flight", _("Sending")), ("delivered", _("Sent")),
                               ("failed", _("Failed")), ("skipped", _("Skipped")))]
    recent = [{
        "label": str(delivery.item),
        "detail": " • ".join(filter(None, [str(delivery.get_operation_display() or ""), redact_secrets(delivery.last_error_message or "")])),
        "value": str(delivery.get_status_display()),
    } for delivery in status.get("recent") or []]
    return rows, recent


def _rating_run_rows(report, name):
    """Return the last incoming-rating run as one short fact per row."""
    if report.get("error"):
        return [{"label": _("Result"), "value": _("Failed"), "tone": "warning",
                 "detail": _("Reconnect, or try again later.")}]
    if "imported" not in report:
        return []
    compared = report.get("mode") == "compare"
    labels = (
        ("imported", _("To bring in") if compared else _("Brought in")),
        ("cleared", _("To clear") if compared else _("Cleared")),
        ("exported", _("To send") if compared else _("Queued to send")),
        ("conflicts", _("Conflicts")),
        ("unmatched", _("Not in your library")),
        ("skipped", _("No %(name)s match") % {"name": name}),
    )
    return [{"label": label, "value": str(report.get(key, 0))} for key, label in labels]


def _match_row(reference, *, saved):
    item = (reference.corrected_item or reference.matched_item) if saved else reference.matched_item
    row = {
        "label": str(reference.metadata.get("title") or reference.external_identity),
        "detail": str(reference.get_review_status_display()) if saved else "",
        "action": {"url": reverse("match_reference_status", args=[reference.pk, "remove" if saved else "ignored"]),
                   "label": _("Remove") if saved else _("Ignore")},
    }
    if item:
        row["link"] = {"url": reverse("match_fix", args=[item.pk]), "label": _("Edit") if saved else _("Fix match")}
    return row


def _youtube_send_groups(user, when):
    """List what was sent to YouTube watch history, and what became of it."""
    account = YouTubeAccount.objects.filter(user=user).first()
    if account is None:
        return []
    exports = list(account.exports.order_by("-updated_at"))
    if not account.send_history and not exports:
        return []
    status = YouTubeHistoryExport.Status
    failed = (status.UNCONFIRMED, status.FAILED)
    rows = []
    if account.send_history and account.send_since:
        rows.append({"label": _("Sending since"), "value": when(account.send_since),
                     "detail": _("Only viewing after this time is sent.")})
    for label, states, tone in (
            (_("Waiting"), (status.WAITING, status.PENDING), ""),
            (_("Checking"), (status.SENT,), ""),
            (_("In history"), (status.RECORDED, status.ALREADY_THERE), ""),
            (_("Not confirmed"), failed, "warning")):
        total = sum(row.status in states for row in exports)
        rows.append({"label": label, "value": str(total), "tone": tone if total else ""})
    groups = [{"title": _("Sent from Floppy"), "rows": rows}]
    recent = exports[:10]
    if recent:
        titles = dict(Item.objects.filter(
            source=Sources.YOUTUBE.value, media_id__in=[row.video_id for row in recent],
        ).values_list("media_id", "title"))
        labels = {
            status.WAITING: _("Watching"), status.PENDING: _("Waiting"),
            status.SENT: _("Checking"), status.RECORDED: _("In history"),
            status.ALREADY_THERE: _("Already there"),
            status.UNCONFIRMED: _("Not confirmed"), status.FAILED: _("Failed"),
        }
        groups.append({"title": _("Recent results"), "rows": [{
            "label": titles.get(row.video_id) or row.video_id,
            "detail": " • ".join(filter(None, [
                when(row.updated_at),
                redact_secrets(row.detail) if row.status in failed else ""])),
            "value": labels[row.status],
            "tone": "warning" if row.status in failed else "",
        } for row in recent]})
    return groups


def status_groups(request, slug, tab, context):
    """List the read-only facts an Activity tab leads with, as titled groups of rows."""
    if tab != "activity":
        return []
    user = request.user
    when = lambda value: user_datetime_format(value, user)  # noqa: E731
    groups = []
    if slug == "plex":
        if context.get("plex_webhook_needs_update"):
            row = {"label": _("Webhook URL needs updating"), "tone": "warning", "detail": _(
                "You changed your API token on %(when)s. Copy the new webhook URL from Connection into Plex.") % {
                    "when": when(user.plex_webhook_token_rotated_at)}}
        elif user.plex_webhook_last_error:
            row = {"label": _("Last webhook error"), "tone": "danger", "detail": " • ".join(filter(None, [
                redact_secrets(user.plex_webhook_last_error),
                when(user.plex_webhook_last_error_at) if user.plex_webhook_last_error_at else ""]))}
        elif user.plex_webhook_last_received_at:
            row = {"label": _("Last webhook received"), "value": when(user.plex_webhook_last_received_at)}
        else:
            row = {"label": _("No webhooks received yet"), "tone": "warning", "detail": _(
                "Check that webhooks are on in Plex and that the URL matches the one on Connection.")}
        groups.append({"title": _("Webhook"), "rows": [row]})
    if slug == "youtube":
        groups += _youtube_send_groups(user, when)
    status = context.get("rating_sync" if slug in SERVICES else f"{slug}_sync")
    # Services Floppy only reads from have nothing under "Sent from Floppy".
    sends = slug not in SERVICES or SERVICES[slug].sends
    if status and sends and (status.get("account") or status.get("connected")):
        rows, recent = _delivery_rows(status)
        flushed = getattr(status.get("binding"), "last_flushed_at", None)
        if flushed:
            rows.append({"label": _("Last sent"), "value": when(flushed)})
        groups.append({"title": _("Sent from Floppy"), "rows": rows})
        if recent:
            groups.append({"title": _("Recent results"), "rows": recent})
    if slug in SERVICES and status and (
        rows := _rating_run_rows(status.get("report") or {}, SERVICES[slug].label)
    ):
        title = _("Last comparison") if status["report"].get("mode") == "compare" else _("Last rating run")
        groups.append({"title": title, "rows": rows})
    review = context.get("match_review_references") or []
    if review:
        groups.append({"title": _("Needs a match"), "note": _("These titles were not safe to match automatically."),
                       "rows": [_match_row(row, saved=False) for row in review]})
    saved = context.get("match_saved_references") or []
    if saved:
        groups.append({"title": _("Saved matches"), "note": _("Applied to future imports."),
                       "rows": [_match_row(row, saved=True) for row in saved]})
    return groups


# A trailing placeholder is one to three words (C-ROW).
_PLACEHOLDER_LENGTH = 22


def _short_hints(value):
    """Keep each text field's placeholder short; a longer hint becomes the row's help text.

    A URL example stays whole, because its shape is the hint.
    """
    if isinstance(value, list):
        return [_short_hints(item) for item in value]
    if not isinstance(value, dict):
        return value
    value = {key: _short_hints(item) for key, item in value.items()}
    hint = value.get("placeholder")
    if not hint or "name" not in value or "label" not in value or "options" in value or (value.get("type") == "url" and "://" in hint):
        return value
    if hint == value["label"]:
        value["placeholder"] = str(_("Required") if value.get("required", True) else _("Optional"))
    elif len(hint) > _PLACEHOLDER_LENGTH:
        value["placeholder"] = "" if value.get("stored") or value.get("value") else str(_("Not set"))
        value["help"] = value.get("help") or hint
    return value


def stremio_catalogs(readiness):
    """Say how much of each addon catalog Stremio can show."""
    return [{
        "label": str(row["list_name"]), "value": _("%(ready)s of %(total)s") % {"ready": row["publishable"], "total": row["total"]},
        "detail": ngettext(
            "%(count)s title has no IMDb ID yet. Floppy looks it up in the background.",
            "%(count)s titles have no IMDb ID yet. Floppy looks them up in the background.",
            row["unresolved"]) % {"count": row["unresolved"]} if row["unresolved"] else "",
    } for row in readiness]


def build(request, slug, item, context, *, session, embedded=False):
    """Return the payload for one provider tab.

    ``session`` is false for a token client, which must not read guides that carry a credential.
    ``embedded`` is the web page: its guide values are read from the page, never from this JSON.
    """
    page = context["provider_page"]
    tab = page["tab"]
    copy_values = context.get("guide_copy") or {}
    withheld = bool(copy_values) and slug in CREDENTIAL_GUIDES and not session
    forms = context.get("provider_forms") or {}
    # The page reads its activity from /imports/activity/; these short lists stay for API clients.
    data = {} if embedded else import_tasks(request.user, slug)
    web = {"web": {"csrf": page["csrf"], "next": page["next"], "preferencesUrl": reverse("save_import_settings")}} if embedded else {}
    return {
        **web,
        "slug": slug,
        "page": clean(page),
        "state": clean(context["provider"]["state"]),
        "pinned": slug in (request.user.pinned_settings_providers or []),
        "capabilities": clean(context.get("capability_rows") or []),
        "connection": _short_hints(connection_block(slug, context, item, request)),
        "credentials": _short_hints(clean(context.get("credentials_model") or page.get("credentials"))),
        "guides": [] if withheld else clean(context.get("setup_guides") or []),
        "guideCopy": {} if withheld or embedded else clean(copy_values),
        "guidesSessionRequired": withheld,
        "forms": _short_hints(clean(forms)),
        "trackerSync": clean(context.get("tracker_sync")),
        "importPreferences": clean(context.get("import_preferences")),
        "fileImport": _short_hints(clean(import_card(request, slug, context))),
        "fileImports": clean(context.get("jellyfin_file_imports") or []),
        "checkOnOpen": bool(slug == "plex" and tab == "import" and context.get("plex_account") and not request.user.is_demo),
        "importReview": import_review(request.user) if slug == "netflix" and tab == "import" else None,
        "accountImport": clean(account_import(request, slug, context)) if tab == "import" else None,
        "statusGroups": clean(status_groups(request, slug, tab, context)),
        **({} if embedded else {"schedules": clean(schedule_rows(data)), "activity": clean(activity_rows(data))}),
        "readOnly": bool(request.user.is_demo),
    }
