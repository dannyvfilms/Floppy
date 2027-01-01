"""Settings forms on integration tabs, described as data for the shared form component.

Each form posts to the same view as the legacy markup it replaces. Secret values
(for example the Seerr API key) are never included; their fields stay blank and the
view keeps the saved value when the field is left empty.
"""

from django.middleware.csrf import get_token
from django.urls import reverse
from django.utils.translation import gettext as _

from app.log_safety import redact_secrets
from app.services.metadata_fields import RATING_PROVIDERS
from integrations.imports import media_types
from integrations.models import RatingAccount
from integrations.rating_login_flows import FLOWS
from integrations.rating_services import SERVICES
from integrations.state import rating_logins
from users.templatetags.user_tags import SOURCES_CONFIG


def _form(request, form_id, action, fields, hidden=None, submit="Save Changes"):
    return {
        "id": form_id, "action": reverse(action), "csrf": get_token(request), "next": request.get_full_path(),
        "fields": fields, "hidden": hidden or {}, "submit": _(submit),
    }


def _connection_status(user, account):
    """One status line per fact worth showing about a saved Jellyfin connection."""
    from users.templatetags.user_tags import user_datetime_format

    parts = [account.base_url]
    if account.jellyfin_username:
        parts.append(account.jellyfin_username)
    if account.last_sync_at:
        parts.append(_("Last sync: %(when)s") % {"when": user_datetime_format(account.last_sync_at, user)})
    lines = [" • ".join(parts)]
    if account.connection_broken:
        lines.append(_("Jellyfin rejected the API key. Floppy re-checks it on every scheduled run; reconnect if the key was changed or revoked."))
    if account.last_error_message:
        lines.append(_("Error: %(message)s") % {"message": account.last_error_message})
    return "\n".join(lines)


def pull_status(user, account):
    """Describe the history pull's mode, last run and last error for one connection."""
    from users.templatetags.user_tags import user_datetime_format

    if account.playback_reporting_available:
        line = _("Using Playback Reporting's API (full per-play history).")
    elif account.playback_reporting_available is False:
        line = _("Playback Reporting's API isn't reachable with this key, so Floppy is using the current-watched-state backfill instead (one event per item).")
    else:
        line = "" if account.last_pull_at else _("Not yet run.")
    if account.last_pull_at:
        line += " " + _("Last run: %(when)s") % {"when": user_datetime_format(account.last_pull_at, user)}
    if account.last_pull_error_message:
        line += "\n" + _("Error: %(message)s") % {"message": account.last_pull_error_message}
    return line.strip()


def jellyfin_connection_forms(request, tab, accounts, pull_interval_minutes):
    """Ordered ``[(key, form)]`` for each Jellyfin connection's Sync or Import tab.

    One form set per connection, every action addressed by ``account_id``, so the
    web islands and the native client render the same cards. Each model carries its
    ``tab`` so a client shows only the forms that belong to the tab it is on. A
    toggle left off is simply not posted, which the views read as off.
    """
    user = request.user
    several = len(accounts) > 1
    forms = []
    for account in accounts:
        name = account.display_name if several or account.name else ""

        def titled(heading, name=name):
            return f"{heading}: {name}" if name else heading

        base = {"account_id": account.id}
        toggles = {
            "pull_history_enabled": account.pull_history_enabled,
            "push_watched_enabled": account.push_watched_enabled,
            "push_unwatched_enabled": account.push_unwatched_enabled,
            "scheduled_push_enabled": account.scheduled_push_enabled,
            "instant_push_enabled": account.instant_push_enabled,
        }

        def carry(*names, toggles=toggles):
            return {name: "on" for name in names if toggles[name]}

        if tab == "sync":
            sync = _form(request, f"jellyfin-sync-{account.id}", "jellyfin_settings", [
                {"name": "push_watched_enabled", "type": "toggle", "onValue": "on",
                 "label": _("Push watched status to Jellyfin"), "value": account.push_watched_enabled},
                {"name": "push_unwatched_enabled", "type": "toggle", "onValue": "on",
                 "label": _("Push unwatched status to Jellyfin"), "value": account.push_unwatched_enabled},
                {"name": "scheduled_push_enabled", "type": "toggle", "onValue": "on",
                 "label": _("Sync on a schedule (hourly)"), "value": account.scheduled_push_enabled},
                {"name": "instant_push_enabled", "type": "toggle", "onValue": "on",
                 "label": _("Instant push after playback events"), "value": account.instant_push_enabled},
            ], {**base, **carry("pull_history_enabled")}, submit="Save Settings")
            sync.update(tab="sync", title=titled(_("Floppy → Jellyfin")), intro=_connection_status(user, account))
            forms.append((f"jellyfin_sync_{account.id}", sync))
            push = _form(request, f"jellyfin-push-{account.id}", "jellyfin_push_now", [], base, submit="Sync Now")
            push.update(tab="sync", title=titled(_("Push watched status now")), intro=_("Push your Floppy watched status onto this Jellyfin server now, e.g. after re-adding media or setting up a fresh Jellyfin instance."))
            forms.append((f"jellyfin_push_{account.id}", push))
        elif tab == "import":
            history = _form(request, f"jellyfin-history-{account.id}", "jellyfin_settings", [
                {"name": "pull_history_enabled", "type": "toggle", "onValue": "on",
                 "label": _("Automatically import new Jellyfin history (every %(minutes)s minutes)") % {"minutes": pull_interval_minutes},
                 "value": account.pull_history_enabled},
            ], {**base, **carry("push_watched_enabled", "push_unwatched_enabled",
                                "scheduled_push_enabled", "instant_push_enabled")}, submit="Save Settings")
            # Drawn as the Import preferences card; kept here so a native client can save it.
            history.update(tab="source", title=titled(_("Jellyfin → Floppy")), intro=pull_status(user, account))
            forms.append((f"jellyfin_history_{account.id}", history))
            # Not drawn as its own card: it is the server source of the import
            # card, kept here so a native client can submit it.
            pull = _form(request, f"jellyfin-pull-{account.id}", "jellyfin_pull_now",
                         _media_fields(user, "jellyfin_playback_reporting"), base, submit="Import history now")
            pull.update(tab="source")
            forms.append((f"jellyfin_pull_{account.id}", pull))
            library = _form(request, f"jellyfin-library-{account.id}", "jellyfin_library_import", [], base, submit="Import library now")
            library.update(tab="source")
            forms.append((f"jellyfin_library_{account.id}", library))
    return forms


def _media_fields(user, source):
    """Declare the Media types field, or a native form post would drop it."""
    return [media_types.field(source, media_types.saved(user, source))]


def tautulli_forms(request, tab, account):
    """Build the user picker, import actions and webhook reset for Tautulli."""
    if account is None:
        return {}
    forms = {}
    if tab == "connection":
        options = [{"value": row["id"], "label": row["name"]} for row in account.users]
        if not account.tautulli_user_id:
            options.insert(0, {"value": "", "label": _("Choose a user")})
        picker = _form(request, "tautulli-user", "tautulli_user", [{
            "name": "tautulli_user_id", "type": "select", "label": _("User"), "required": True,
            "value": account.tautulli_user_id, "options": options,
        }], submit="Save")
        # ``tab`` tells the native client where to draw each form.
        picker.update(
            tab="connection",
            title=_("Your Tautulli user"),
            intro=_("Server: %(name)s. Nothing is imported until you choose.") % {"name": account.server_name or account.base_url},
        )
        forms["tautulli_user"] = picker
    elif tab == "import" and account.tautulli_user_id:
        # No ``tab``: the Source card submits these, so they are not drawn alone.
        forms["tautulli_sync"] = _form(request, "tautulli-sync", "import_tautulli", _media_fields(request.user, "tautulli"), submit="Sync now")
        forms["tautulli_full"] = _form(request, "tautulli-full", "import_tautulli", _media_fields(request.user, "tautulli"), {"full": "on"}, submit="Import all history")
    elif tab == "tracking":
        reset = _form(request, "tautulli-webhook-reset", "tautulli_webhook_reset", [], submit="New webhook URL")
        # No ``tab``: the webhook guide draws this as one of its actions.
        reset.update(title=_("Replace the webhook URL"))
        forms["tautulli_webhook_reset"] = reset
    return forms


def youtube_forms(request, tab, account):
    """Build the YouTube sync actions the Source card submits."""
    if account is not None and tab == "sync":
        return _on_sync_tab({"youtube_send": _youtube_send_form(request, account)})
    if account is None or tab != "import":
        return {}
    return {
        "youtube_sync": _form(request, "youtube-sync", "import_youtube_history", [], submit="Sync now"),
        "youtube_full": _form(request, "youtube-full", "import_youtube_history", [], {"full": "on"}, submit="Import all history"),
    }


# Platforms whose plays can be sent to YouTube watch history: (slug, name, account).
YOUTUBE_SEND_SOURCES = (("tubehaus", "TubeHaus", "tubehaus_account"),)


def _youtube_send_form(request, account):
    """Build the platform picker for sending plays to YouTube."""
    sources = [
        (slug, name, bool(getattr(request.user, attribute, None)))
        for slug, name, attribute in YOUTUBE_SEND_SOURCES
    ]
    # Connected platforms first; the rest stay listed, greyed out.
    sources.sort(key=lambda source: not source[2])
    options = [{
        "value": slug,
        "label": name if connected else _("%(name)s (not connected)") % {"name": name},
        "logo": SOURCES_CONFIG.get(slug, {}).get("logo", ""),
        "disabled": not connected,
    } for slug, name, connected in sources]
    chosen = ["tubehaus"] if account.send_history and sources[0][2] else []
    form = _form(request, "youtube-send", "youtube_send_history", [
        {"name": "platforms", "type": "multi_select", "label": _("Send plays to YouTube"),
         "logo": SOURCES_CONFIG.get("youtube", {}).get("logo", ""),
         "value": chosen, "options": options,
         "help": _("Only syncs plays while enabled.")},
    ], submit="Save")
    form["title"] = _("Platform sync")
    # Explanations sit under the card (C-ROW), never under the heading.
    if not getattr(request.user, "tubehaus_account", None):
        form["note"] = _("Connect TubeHaus first.")
    else:
        form["note"] = _("Unofficial. Adds to your watch history.")
    return form


def tubehaus_watch_later_forms(request, account):
    """Build the Watch Later preference and manual sync for both clients."""
    from users.templatetags.user_tags import user_datetime_format

    if account is None:
        return {}

    youtube = getattr(request.user, "youtube_account", None)
    state = getattr(account, "watch_later_sync", None)
    enabled = bool(state and state.enabled)
    ready = bool(account.is_connected and youtube and youtube.is_connected and youtube.account_key)
    settings = _form(request, "tubehaus-watch-later", "tubehaus_watch_later_settings", [{
        "name": "enabled", "type": "toggle", "label": _("Sync Watch Later from YouTube"),
        "value": enabled, "disabled": not ready and not enabled,
    }])
    settings.update(title=_("Watch Later"), groupColumn=True)
    if not account.is_connected:
        settings["note"] = _("Connect TubeHaus first.")
    elif not youtube or not youtube.is_connected:
        settings["note"] = _("Connect YouTube first.")
    elif not youtube.account_key:
        settings["note"] = _("Sync YouTube history first.")
    elif state and state.last_error_message:
        if not enabled:
            settings["note"] = _("YouTube account changed. Enable again.")
        elif state.retry_after:
            settings["note"] = _("Watch Later sync failed. Will retry.")
        else:
            settings["note"] = _("TubeHaus Watch Later is full.")
    elif enabled and state.last_sync_at:
        settings["note"] = _("Last sync: %(when)s") % {"when": user_datetime_format(state.last_sync_at, request.user)}
    else:
        settings["note"] = _("Syncs every 15 minutes when enabled.")
    forms = {"tubehaus_watch_later": settings}
    if enabled and ready:
        forms["tubehaus_watch_later_now"] = _form(
            request, "tubehaus-watch-later-now", "tubehaus_watch_later_now", [], submit="Sync Watch Later now",
        )
        forms["tubehaus_watch_later_now"]["groupColumn"] = True
    return _on_sync_tab(forms)


# Media servers whose plays can turn a MAL-tracked anime into per-episode tracking.
SCROBBLE_SERVERS = frozenset({"plex", "jellyfin", "emby", "kodi", "stremio"})
IMPORT_FREQUENCIES = (("once", "One Time Import"), ("daily", "Every Day"), ("2days", "Every 2 Days"))


def _account_import_form(request, form_id, action, hidden=None, source=None):
    """Rebuild a connected-account import for the native client's Source card."""
    user = request.user
    return _form(request, form_id, action, [
        {"name": "frequency", "type": "select", "label": _("Import Frequency"), "value": "once",
         "options": [{"value": value, "label": _(label)} for value, label in IMPORT_FREQUENCIES]},
        {"name": "time", "type": "time", "label": _("Import Time"), "value": str(user.import_time)[:5], "required": True,
         "showWhen": {"name": "frequency", "not": "once"}},
        *filter(None, [media_types.field(source, media_types.saved(user, source) if source else None)]),
    ], {"mode": user.import_mode, **(hidden or {})}, submit="Import")


def _toggles(source, rows):
    return [{"name": name, "type": "toggle", "label": label, "value": bool(getattr(source, field))}
            for name, field, label in rows]


def _on_sync_tab(forms):
    """Mark each form as belonging to the Sync tab, where web and native both show it."""
    for form in forms.values():
        form["tab"] = "sync"
    return forms


def mal_forms(request, tab, context):
    """MyAnimeList's private import, and what its Sync tab lets the user choose."""
    from users.templatetags.user_tags import user_datetime_format

    account = getattr(request.user, "mal_account", None)
    if account is None or not account.is_connected:
        return {}
    if tab == "import":
        return {"mal_private_import": _account_import_form(
            request, "mal-private-import", "import_mal", {"private": "on"}, source="mal")}
    if tab != "sync":
        return {}
    settings = _form(request, "mal-sync-settings", "mal_toggle", [
        {"name": "enabled", "type": "toggle", "label": _("Sync to MyAnimeList"),
         "value": account.sync_enabled},
        {"name": "per_item", "type": "toggle", "label": _("Send edits as I make them"),
         "help": _("Full syncs still run when this is off."), "value": account.per_item_sync_enabled},
    ], {"with_per_item": "1"}, submit="Save")
    settings["title"] = _("Sync")
    filters = _form(request, "mal-sync-filters", "mal_sync_filters_save", _toggles(account, (
        ("completed", "sync_filter_completed", _("Completed")),
        ("in_progress", "sync_filter_in_progress", _("In Progress")),
        ("planning", "sync_filter_planning", _("Planning")),
        ("paused", "sync_filter_paused", _("Paused")),
        ("dropped", "sync_filter_dropped", _("Dropped")),
        ("rated_only", "sync_filter_rated_only", _("Only rated titles")),
        ("sync_ratings", "sync_ratings_enabled", _("Send ratings")),
        ("pull_higher_progress", "pull_higher_progress_enabled", _("Take higher progress from MyAnimeList")),
        ("pull_ratings", "pull_ratings_enabled", _("Take ratings Floppy is missing")),
    )), submit="Save")
    filters["title"] = _("Full sync includes")
    schedule = context.get("mal_export_schedule")
    crontab = schedule["task"].crontab if schedule else None
    save = _form(request, "mal-sync-schedule", "mal_export_schedule_save", [
        {"name": "frequency", "type": "select", "label": _("Frequency"),
         "value": {"*/2": "2days", "0": "weekly"}.get(crontab.day_of_week, "daily") if crontab else "daily",
         "options": [{"value": "daily", "label": _("Every Day")}, {"value": "2days", "label": _("Every 2 Days")},
                     {"value": "weekly", "label": _("Weekly")}]},
        {"name": "time", "type": "time", "label": _("Time"), "required": True,
         "value": f"{int(crontab.hour):02d}:{int(crontab.minute):02d}" if crontab else "03:00"},
    ], submit="Save")
    save["title"] = _("Scheduled full sync")
    if schedule:
        last = user_datetime_format(schedule["last_run"], request.user) if schedule["last_run"] else _("Never")
        save["intro"] = _("Last run: %(last)s • Next run: %(next)s") % {
            "last": last, "next": user_datetime_format(schedule["next_run"], request.user)}
    else:
        save["intro"] = _("Nothing is scheduled yet.")
    forms = {"mal_settings": settings, "mal_filters": filters, "mal_schedule": save}
    if schedule:
        forms["mal_schedule_delete"] = _form(
            request, "mal-sync-schedule-delete", "mal_export_schedule_delete", [], submit="Remove schedule")
        forms["mal_schedule_delete"]["tone"] = "surface"
    return _on_sync_tab(forms)


def _rating_report_line(report):
    """One line under the run action; the counts are rows on the Activity tab."""
    if report.get("running"):
        return _("Working. Reload to see the result.")
    if report.get("error"):
        return _("Last run failed. See Activity.")
    if "mode" not in report:
        return _("Differences become conflicts.")
    return _("Last run is listed under Activity.")


# TMDB's addresses predate the shared ones; native clients already post to them.
_TMDB_ACTIONS = {
    "settings": "tmdb_settings", "sync": "tmdb_sync_ratings", "resolve": "tmdb_resolve_conflicts",
    "export": "tmdb_export_ratings", "display": "tmdb_display_ratings",
}


def _rating_form(request, slug, kind, action, fields, submit="Save"):
    """Build one of the forms every rating service shares."""
    form = _form(request, f"{slug}-{kind}", _TMDB_ACTIONS["settings"], fields, submit=submit)
    form["action"] = (
        reverse(_TMDB_ACTIONS[action]) if slug == "tmdb" else reverse(f"rating_{action}", args=[slug])
    )
    return form


def _rating_run_form(request, slug, sync):
    """Offer only the runs the chosen directions allow."""
    name = {"name": SERVICES[slug].label}
    pull, push = sync.get("import_enabled"), sync["enabled"]
    options = [{"value": "compare", "label": _("Compare only")}]
    if pull:
        options.append({"value": "import", "label": _("Bring in %(name)s ratings") % name})
    if push:
        options.append({"value": "export", "label": _("Send ratings %(name)s is missing") % name})
    if pull and push:
        options.append({"value": "merge", "label": _("Fill the gaps on both sides")})
    # The result sits under the field: a long intro is cut off behind "More".
    form = _rating_form(request, slug, "run", "sync", [
        {"name": "mode", "type": "select", "label": _("Action"), "value": "compare", "options": options,
         "help": _rating_report_line(sync.get("report") or {})},
    ], submit="Run")
    form["title"] = _("Existing ratings")
    return form


def _rating_conflict_form(request, slug, sync):
    """List each disagreement with both scores."""
    service = SERVICES[slug]
    fields = []
    for row, local in sync["conflicts"]:
        item = row.item
        name = item.title
        if item.media_type == "episode":
            name = f"{name} S{item.season_number}E{item.episode_number}"
        unrated = _("not rated")
        mine, theirs = (unrated if score is None else f"{float(score):g}" for score in (local, row.remote_score))
        options = [{"value": "", "label": _("Decide later")}]
        # A service Floppy never writes to still needs a way to keep its own score.
        if sync["enabled"] or not service.sends:
            options.append({"value": "floppy", "label": _("Keep Floppy: %(score)s") % {"score": mine}})
        if sync["import_enabled"]:
            options.append({"value": "provider", "label": _("Use %(name)s: %(score)s") % {
                "name": service.label, "score": theirs}})
        fields.append({
            "name": f"conflict_{row.pk}", "type": "select", "label": name, "value": "", "options": options,
            "help": _("Floppy: %(mine)s. %(name)s: %(theirs)s.") % {
                "mine": mine, "name": service.label, "theirs": theirs},
        })
    form = _rating_form(request, slug, "conflicts", "resolve", fields, submit="Resolve")
    form["title"] = _("Conflicts")
    form["intro"] = _("%(shown)d of %(total)d shown.") % {"shown": len(fields), "total": sync["conflict_count"]}
    return form


def _rating_login_form(request, slug):
    """Ask for the next step of a rating-only sign-in."""
    account = RatingAccount.objects.filter(user=request.user, provider=slug).first()
    pending = rating_logins.read_secret(account) if account and account.pending else {}
    step = FLOWS[slug].step(request.user, pending)
    form = _form(request, f"{slug}-login", "tmdb_settings", [
        {"name": name, "type": kind, "label": label, "value": ""} for name, label, kind in step["fields"]
    ])
    form.update(
        action=reverse("rating_login", args=[slug]), title=_("Connect for ratings"),
        intro=step.get("intro", ""), submit=step.get("submit") or _("Connect"), tab="connection",
    )
    if link := step.get("link"):
        form["link"] = {"label": link[0], "url": link[1]}
    return form


def _rating_display_form(request, slug):
    """Switch a service's community score on or off; needs no account."""
    visibility = request.user.metadata_field_preferences.get("rating_visibility", {})
    display = _rating_form(request, slug, "display", "display", [
        {"name": "display", "type": "toggle", "label": _("Display ratings"), "value": visibility.get(slug, True),
         "help": _("%(name)s's score on title pages.") % {"name": SERVICES[slug].label}},
    ])
    display["title"] = _("Community ratings")
    display["tab"] = "connection"
    return display


def _rating_disconnect_form(request, slug, sync):
    """Forget a rating-only sign-in."""
    leave = _form(request, f"{slug}-disconnect", "tmdb_settings", [], submit="Disconnect")
    leave.update(
        action=reverse("rating_disconnect", args=[slug]), title=_("Rating login"),
        intro=_("Connected as %(name)s.") % {"name": sync.get("username", "")},
        tone="surface", tab="connection",
    )
    return leave


def rating_forms(request, slug, tab, context):
    """Build sign-in and score display for Connection, and rating sync for Sync."""
    service = SERVICES[slug]
    if tab not in {"connection", "sync"}:
        return {}
    sync = context.get("rating_sync") or {}
    connected = bool(sync.get("connected"))
    if tab == "connection":
        # Signing in and out lives here for every provider, never on Sync.
        forms = {}
        if service.own_login and connected:
            forms[f"{slug}_disconnect"] = _rating_disconnect_form(request, slug, sync)
        elif service.own_login:
            forms[f"{slug}_login"] = _rating_login_form(request, slug)
        if slug in RATING_PROVIDERS:
            forms[f"{slug}_display"] = _rating_display_form(request, slug)
        for form in forms.values():
            form["placement"] = "after"
        return forms
    if not connected:
        return {}
    forms = {}
    toggles = []
    name = {"name": service.label}
    if service.sends:
        toggles.append({"name": "enabled", "type": "toggle", "label": _("Send my rating edits"),
                        "value": bool(sync["enabled"]), "help": _(service.send_help)})
    toggles.append({"name": "import_enabled", "type": "toggle", "label": _("Bring in my %(name)s ratings") % name,
                    "value": bool(sync.get("import_enabled")), "help": _("Rates library titles. Checks every 6 hours.")})
    settings = _rating_form(request, slug, "sync", "settings", toggles)
    settings["title"] = _("Ratings")
    if service.note:
        settings["intro"] = _(service.note)
    # "mal_sync" is already the MyAnimeList list sync's form.
    forms["mal_ratings" if slug == "mal" else f"{slug}_sync"] = settings
    if sync["enabled"] or sync.get("import_enabled"):
        forms[f"{slug}_run"] = _rating_run_form(request, slug, sync)
    if sync.get("conflicts"):
        forms[f"{slug}_conflicts"] = _rating_conflict_form(request, slug, sync)
    if sync["enabled"]:
        export = _rating_form(request, slug, "export", "export", [], submit="Export existing ratings")
        export["title"] = _("Export")
        export["intro"] = _("Replaces %(name)s's scores with yours.") % name
        export["tone"] = "surface"
        forms[f"{slug}_export"] = export
    _on_sync_tab(forms)
    return forms


def destination_forms(request, slug, tab, context):
    """WeTrakr and SIMKL: what is sent, how soon, and a one-off library send."""
    sync = context.get(f"{slug}_sync") or {}
    account = sync.get("account")
    if tab != "sync" or not account or not account.is_connected:
        return {}
    enabled = sync["enabled"]
    fields = [{"name": "plays", "type": "toggle", "label": _("Movies and episodes I watch"), "value": enabled.get("plays")}]
    if slug == "wetrakr":
        fields += [
            {"name": "removals", "type": "toggle", "label": _("Remove plays I delete here"), "value": enabled.get("removals")},
            {"name": "statuses", "type": "toggle", "label": _("Planning, Paused and Dropped"), "value": enabled.get("statuses"),
             "help": _("WeTrakr works out Watching and Completed from your plays.")},
            {"name": "ratings", "type": "toggle", "label": _("Movie and show ratings"), "value": enabled.get("ratings")},
        ]
    else:
        fields.append({"name": "send_undated", "type": "toggle", "label": _("Plays with no date"), "value": account.send_undated,
                       "help": _("SIMKL shows these as watched a long time ago, not today.")})
    fields.append({"name": "schedule", "type": "select", "label": _("Send"), "value": getattr(sync["binding"], "delivery_schedule", "live"),
                   "options": [{"value": value, "label": str(label)} for value, label in sync["schedules"]]})
    settings = _form(request, f"{slug}-sync", f"{slug}_settings", fields, submit="Save")
    settings["title"] = _("What to send")
    settings["intro"] = _("Plays keep their dates. Imports are never sent on their own.")
    if account.last_error_message:
        settings["intro"] = redact_secrets(account.last_error_message)
    forms = {f"{slug}_sync": settings}
    if sync["any_enabled"]:
        preview = sync["preview"]
        counts = {"plays": preview.get("plays", 0), "statuses": preview.get("statuses", 0), "label": sync["label"]}
        export = _form(request, f"{slug}-export", f"{slug}_export", [], submit="Send existing library")
        export["title"] = _("Existing library")
        intro = _("%(plays)s dated plays and %(statuses)s statuses, plus your ratings.") if slug == "wetrakr" else _(
            "%(plays)s dated plays.")
        export["intro"] = intro % counts
        undated = preview.get("undated")
        if undated and slug == "simkl" and account.send_undated:
            export["intro"] += " " + _("Plays with no date sent as watched long ago: %(count)s.") % {"count": undated}
        elif undated:
            export["intro"] += " " + _("Plays with no date left out: %(count)s.") % {"count": undated}
        export["confirm"] = (_("Send %(plays)s dated plays and %(statuses)s statuses to %(label)s?") if slug == "wetrakr"
                             else _("Send %(plays)s dated plays to %(label)s?")) % counts
        export["tone"] = "surface"
        forms[f"{slug}_export"] = export
    return _on_sync_tab(forms)


def _preferred(user):
    """Return hidden values that follow the Import preferences card on the same tab."""
    return {"mode": user.import_mode, "frequency": user.import_frequency, "time": str(user.import_time)[:5]}


def _library_field(name, options, selected):
    return {"name": name, "type": "choices", "label": _("Libraries"), "value": list(selected), "emptyLabel": _("All libraries"),
            "options": [{"value": row["value"], "label": " • ".join(filter(None, [row["label"], row.get("server_name")]))} for row in options]}


def plex_import_forms(request, account):
    """Plex history, watchlist and collection import, following the Import preferences card."""
    from users.views import _decorate_plex_sections

    fields = [{"name": "plex_usernames", "type": "text", "label": _("Plex usernames"), "value": request.user.plex_usernames,
               "placeholder": _("Everyone"), "help": _("Only these people's plays are imported. Separate with commas.")}]
    options, music = [], []
    for section in _decorate_plex_sections(account.sections, account):
        machine, section_id = section.get("machine_identifier"), section.get("id")
        if not machine or not section_id:
            continue
        key = f"{machine}::{section_id}"
        title = section.get("title") or _("Library %(id)s") % {"id": section_id}
        options.append({"value": key, "label": title, "server_name": section.get("server_name") or ""})
        if section["is_music"]:
            # Several rows post under one name, so each row keeps its own key here.
            music.append({
                "name": f"library_content_kind:{key}", "postAs": "library_content_kind", "type": "select",
                "label": _("%(name)s holds") % {"name": title}, "value": f"{key}::{section['content_kind']}",
                "help": _("This looks like audiobooks.") if section["audiobook_hint"] and section["content_kind"] == "auto" else "",
                "options": [{"value": f"{key}::{kind}", "label": label} for kind, label in (
                    ("auto", _("Auto-detect")), ("music", _("Music")), ("audiobook", _("Audiobooks")))],
            })
    if options:
        fields.append({**_library_field("library", options, []), "help": _("Leave everything off to import all libraries.")})
    fields.append(media_types.field("plex"))
    form = _form(request, "plex-import", "import_plex", [*fields, *music], _preferred(request.user), submit="Import")
    form.update(tab="import", title=_("Import options"), followPreferences=True, anyMode=True,
                intro=_("Import what you watched and listened to on your Plex server.") if options else _(
                    "Floppy is reading your Plex libraries. Everything is imported until they appear here."))
    forms = {"plex_import": form}
    if account.watchlist_sync_enabled:
        stop = _form(request, "plex-watchlist-off", "plex_disable_watchlist", [], submit="Stop watchlist sync")
        stop.update(tab="import", title=_("Watchlist sync"), tone="surface",
                    intro=_("Your Plex watchlist goes to Planning every 15 minutes."))
        forms["plex_watchlist_off"] = stop
    return forms


def plex_tracking_forms(request, context):
    """Which libraries the webhook accepts, and sharing it with other people on this server."""
    forms = {}
    options = context.get("plex_library_options") or []
    everything = [row["value"] for row in options]
    if options:
        chosen = request.user.plex_webhook_libraries or everything
        libraries = _form(request, "plex-webhook-libraries", "update_plex_webhook_libraries",
                          [_library_field("plex_webhook_libraries", options, [value for value in chosen if value in everything])], submit="Save")
        libraries.update(tab="tracking", title=_("Webhook libraries"), intro=_("Plays from other libraries are ignored."))
        forms["plex_webhook_libraries"] = libraries

    def share_fields(username="", selected=None):
        return [
            {"name": "plex_webhook_share_username", "type": "text", "label": _("Plex username"), "value": username, "required": True,
             "placeholder": _("Required"), "help": _("Whose plays go to them. Separate several with commas.")},
            {"name": "plex_webhook_share_all_libraries", "type": "toggle", "label": _("All libraries"), "value": selected is None},
            {**_library_field("plex_webhook_share_libraries", options, everything if selected is None else selected),
             "showWhen": {"name": "plex_webhook_share_all_libraries", "not": True}},
        ]

    # Webhooks work without a linked Plex account, so sharing them does too.
    for share in context.get("plex_webhook_shares") or []:
        hidden = {"plex_webhook_share_id": share.pk}
        state = _("They turned it on.") if share.recipient_enabled else _("They have not turned it on yet.")
        edit = _form(request, f"plex-share-{share.pk}", "update_plex_webhook_share",
                     share_fields(share.plex_username, share.allowed_libraries), hidden, submit="Save")
        edit.update(tab="tracking", title=_("Shared with %(name)s") % {"name": share.recipient.username}, intro=state)
        revoke = _form(request, f"plex-share-revoke-{share.pk}", "delete_plex_webhook_share", [], hidden, submit="Stop sharing")
        revoke.update(tab="tracking", tone="danger-solid", confirm=_("Stop sharing your Plex webhook with %(name)s?") % {
            "name": share.recipient.username})
        forms.update({f"plex_share_{share.pk}": edit, f"plex_share_revoke_{share.pk}": revoke})
    taken = {share.recipient_id for share in context.get("plex_webhook_shares") or []}
    people = [{"value": str(user.pk), "label": user.username} for user in context.get("plex_share_recipients") or [] if user.pk not in taken]
    if people:
        create = _form(request, "plex-share-new", "update_plex_webhook_share", [
            {"name": "plex_webhook_share_recipient", "type": "select", "label": _("Person"), "value": "", "required": True,
             "options": [{"value": "", "label": _("Choose a person")}, *people]},
            *share_fields(),
        ], submit="Share")
        create.update(tab="tracking", title=_("Share webhook"),
                      intro=_("Let someone else on this server track their plays from your Plex. They turn it on themselves."))
        forms["plex_share_new"] = create
    for share in context.get("received_plex_webhook_shares") or []:
        received = _form(request, f"plex-share-received-{share.pk}", "toggle_plex_webhook_share", [
            {"name": "enabled", "type": "toggle", "onValue": "1", "label": _("Track my plays"), "value": share.recipient_enabled},
        ], {"plex_webhook_share_id": share.pk}, submit="Save")
        received.update(tab="tracking", title=_("Shared by %(name)s") % {"name": share.owner.username},
                        intro=_("Plays by %(username)s on their Plex server.") % {"username": share.plex_username})
        forms[f"plex_share_received_{share.pk}"] = received
    return forms


# Providers whose Import tab needs more than Sync now.
ACCOUNT_IMPORT_FORMS = frozenset(
    {"mdblist", "lastfm", "koito", "listenbrainz", "psn", "kavita", "komga"}
)


def account_import_forms(request, slug, tab, context):
    """Actions an import tab needs besides Sync now: a full history read, a playtime choice, an API key."""
    user = request.user
    forms = {}
    if slug == "mdblist" and tab in {"connection", "import"}:
        account = getattr(user, "mdblist_account", None)
        connected = bool(account and account.is_connected)
        fields = [] if connected else [
            {"name": "api_key", "type": "password", "label": _("API key"), "required": True, "autoComplete": "off",
             "help": _("Find it in your MDBList preferences.")}]
        fields.append(media_types.field("mdblist"))
        form = _form(request, "mdblist-import", "import_mdblist", fields, _preferred(user), submit="Import" if connected else "Connect & Import")
        form.update(tab=tab, title=_("MDBList account"), followPreferences=True, blockedLabel=_("This import mode is not supported by this provider."),
                    intro=_("Watched history, watchlist, ratings, dropped shows and collection. Lists sync from the Lists page."))
        forms["mdblist_import"] = form
    if tab != "import":
        return forms
    if slug == "listenbrainz" and (account := context.get("listenbrainz_account")):
        auto = _form(request, "listenbrainz-auto-sync", "listenbrainz_auto_sync", [
            {"name": "auto_sync", "type": "toggle", "onValue": "1", "label": _("Check for new listens"),
             "value": account.auto_sync},
        ], submit="Save")
        auto.update(tab="import", title=_("Automatic updates"), tone="surface",
                    intro=_("Every 15 minutes. Scrobbling is unchanged."))
        forms["listenbrainz_auto_sync"] = auto
        if account.history_import_is_active:
            cancel = _form(request, "listenbrainz-history-cancel", "cancel_listenbrainz_history", [], submit="Cancel import")
            cancel.update(tab="import", title=_("Full history"), tone="surface",
                          intro=_("Listens already imported are kept."))
            forms["listenbrainz_history_cancel"] = cancel
    if slug in {"lastfm", "koito", "listenbrainz"} and context.get(f"{slug}_history_can_start"):
        history = _form(request, f"{slug}-history", f"import_{slug}_history", [], submit=str(context[f"{slug}_history_button_label"]))
        history.update(tab="import", title=_("Full history"), tone="surface",
                       intro=_("Read every listen, not only recent ones. Nothing is duplicated."))
        forms[f"{slug}_history"] = history
    if slug == "kavita" and getattr(user, "kavita_account", None):
        refresh = _form(request, "kavita-refresh", "refresh_kavita", [], submit="Refresh metadata and progress")
        refresh.update(tab="import", title=_("Full refresh"), tone="surface",
                       intro=_("Rescans your whole Kavita library and retries unmatched titles. Slower than Sync now."))
        forms["kavita_refresh"] = refresh
    if slug == "komga" and (account := getattr(user, "komga_account", None)) and account.libraries:
        kinds = [{"value": value, "label": label} for value, label in (
            ("auto", _("Automatic")), ("books", _("Books")), ("comics", _("Comics")),
            ("manga", _("Manga")), ("excluded", _("Do not import")))]
        libraries = _form(request, "komga-libraries", "komga_libraries", [
            {"name": f"library_kind:{row['id']}", "type": "select", "label": row["name"],
             "value": row["kind"], "options": kinds}
            for row in account.libraries
        ], submit="Save")
        libraries.update(tab="import", title=_("Libraries"), intro=_("Choose what each library holds."))
        forms["komga_libraries"] = libraries
    if slug == "psn" and (account := context.get("psn_account")):
        sync = _form(request, "psn-sync", "import_psn", [
            {"name": "existing_playtime", "type": "select", "label": _("Playtime"),
             "value": "import" if account.import_existing_playtime else "new_only",
             "options": [{"value": "import", "label": _("Import backlog and new plays")}, {"value": "new_only", "label": _("New plays only")}],
             "help": _("Backlog adds one entry per untracked game, from its first to last played date.")},
        ], submit="Sync now")
        sync.update(tab="import", title=_("Sync"))
        forms["psn_sync"] = sync
    return forms


def watched_state_forms(request, slug, tab, context):
    """Describe each media server connection: which way watched state may travel, and a pause."""
    from users.templatetags.user_tags import user_datetime_format

    forms = {}
    if tab not in {"sync", "activity"}:
        return forms
    says = {True: _("watched"), False: _("unwatched")}
    for conflict in context.get("sync_conflicts") or []:
        # Both sides changed while apart; only this item waits, the rest keeps syncing.
        decide = _form(request, f"sync-conflict-{conflict.pk}", "sync_resolve_conflict", [
            {"name": "watched", "type": "select", "label": _("Keep as"),
             "value": "true" if conflict.local_snapshot.get("watched") else "false",
             "options": [{"value": "true", "label": _("Watched")}, {"value": "false", "label": _("Unwatched")}]},
        ], {"conflict_id": conflict.pk}, submit="Apply")
        decide.update(tab=tab, title=_("Needs your decision: %(item)s") % {"item": conflict.item}, intro=_(
            "%(server)s says %(remote)s, Floppy says %(local)s.") % {
                "server": conflict.binding.get_client_kind_display(),
                "remote": says[bool(conflict.remote_snapshot.get("watched"))],
                "local": says[bool(conflict.local_snapshot.get("watched"))]})
        forms[f"sync_conflict_{conflict.pk}"] = decide
    if tab != "sync" or slug not in {"jellyfin", "emby", "kodi"}:
        return forms
    for row in context.get("sync_bindings") or []:
        base = {"binding_id": row["id"]}
        status = _("Paused") if row["kill_switch"] else _("Active") if row["is_operational"] else row["binding"].get_status_display()
        facts = [str(status), _("Last checked %(when)s") % {"when": user_datetime_format(row["last_reconciled_at"], request.user)}
                 if row["last_reconciled_at"] else _("Not checked yet")]
        facts += [text % {"count": row[key]} for key, text in (
            ("pending_deliveries", _("%(count)s pending")), ("failed_deliveries", _("%(count)s failed")),
            ("open_conflicts", _("%(count)s to decide"))) if row[key]]
        lines = [" • ".join(facts)]
        if row["last_error_message"]:
            lines.append(redact_secrets(row["last_error_message"]))
        # Approved but impossible is not the same as off, so it is named rather than hidden.
        usable = [str(item["label"]) for item in row["capability_rows"] if item["approved"] and not item["unavailable"]]
        blocked = [str(item["label"]) for item in row["capability_rows"] if item["unavailable"]]
        details = [text % {"names": ", ".join(names)} for names, text in (
            (usable, _("On: %(names)s.")), (blocked, _("Unavailable: %(names)s."))) if names]
        direction = _form(request, f"sync-direction-{row['id']}", "sync_direction_settings", [
            {"name": "direction", "type": "select", "label": _("Direction"), "value": row["direction"], "help": " ".join(details),
             "options": [{"value": value, "label": str(label)} for value, label in row["direction_choices"]]},
        ], base, submit="Save")
        direction.update(title=_("Watched-state sync: %(name)s") % {"name": row["label"]}, intro="\n".join(lines))
        pause = _form(request, f"sync-pause-{row['id']}", "sync_kill_switch", [],
                      {**base, "kill_switch": "off" if row["kill_switch"] else "on"}, submit="Resume" if row["kill_switch"] else "Pause")
        pause["tone"] = "surface"
        forms.update({f"sync_direction_{row['id']}": direction, f"sync_pause_{row['id']}": pause})
    return _on_sync_tab(forms)


def build(request, slug, tab, context):
    """Return {form key: model} for the integration forms a provider tab shows."""
    user = request.user
    forms = watched_state_forms(request, slug, tab, context)
    if slug == "mal":
        forms.update(mal_forms(request, tab, context))
    if slug in SERVICES:
        forms.update(rating_forms(request, slug, tab, context))
    if slug in {"wetrakr", "simkl"}:
        forms.update(destination_forms(request, slug, tab, context))
    if slug == "tautulli":
        forms.update(tautulli_forms(request, tab, context.get("tautulli_account")))
    if slug == "youtube":
        forms.update(youtube_forms(request, tab, context.get("youtube_account")))
    if slug == "tubehaus" and tab == "sync":
        forms.update(tubehaus_watch_later_forms(request, getattr(user, "tubehaus_account", None)))
    if slug == "jellyfin":
        forms.update(jellyfin_connection_forms(
            request, tab, context.get("jellyfin_accounts") or [], context.get("jellyfin_pull_interval_minutes", 15)))
    forms.update(account_import_forms(request, slug, tab, context))
    if slug == "plex" and tab == "import" and context.get("plex_account") and context["plex_account"].plex_token:
        forms.update(plex_import_forms(request, context["plex_account"]))
    if slug == "plex" and tab == "tracking":
        forms.update(plex_tracking_forms(request, context))
    if slug in SCROBBLE_SERVERS:
        scrobbles = _form(
            request, "group-scrobbled-anime", "update_group_scrobbled_anime", [{
                "name": "enabled", "type": "toggle",
                "label": _("Track scrobbled anime per episode"), "value": bool(user.group_scrobbled_anime),
                "help": _("Turns an anime tracked as one MyAnimeList entry into episodes when a play arrives. MAL sync keeps working."),
            }], submit="Save")
        scrobbles["title"] = _("Media Server Scrobbles")
        forms["group_scrobbled_anime"] = scrobbles
    if slug == "plex":
        forms["plex_usernames"] = _form(request, "plex-usernames", "update_plex_usernames", [{
            "name": "plex_usernames", "type": "text", "label": _("Plex Usernames"), "value": user.plex_usernames,
            "help": _("Only these people's plays are tracked. Separate with commas."),
            "placeholder": _("Everyone"),
        }])
        forms["plex_usernames"]["title"] = _("Plex Webhook Filter")
        if context.get("plex_connected"):
            account = getattr(user, "plex_account", None)
            forms["plex_mark_watched"] = _form(request, "plex-mark-watched", "update_plex_mark_watched", [{
                "name": "plex_mark_watched_enabled", "type": "toggle", "label": _("Sync items marked watched"),
                "help": _("Mark media as watched when it is manually marked watched in Plex."),
                "value": bool(account and account.mark_watched_sync_enabled),
            }])
            forms["plex_mark_watched"]["title"] = _("Plex Watched Changes")
    elif slug == "hardcover" and context.get("hardcover_personal_key"):
        forms["hardcover_sync"] = _form(request, "hardcover-sync", "hardcover_sync", [
            {"name": "frequency", "type": "select", "label": _("Import Frequency"), "value": "once",
             "options": [{"value": "once", "label": _("One Time Import")}, {"value": "daily", "label": _("Every Day")},
                         {"value": "2days", "label": _("Every 2 Days")}]},
            {"name": "time", "type": "time", "label": _("Import Time"), "value": str(user.import_time)[:5], "required": True,
             "showWhen": {"name": "frequency", "not": "once"}},
        ], {"mode": user.import_mode}, submit="Sync now")
        forms["hardcover_sync"]["followPreferences"] = True
        forms["hardcover_sync"]["blockedLabel"] = _("This import mode is not supported by this provider.")
    elif slug == "wetrakr" and tab == "import" and context.get("wetrakr_import_ready"):
        forms["wetrakr_import"] = _account_import_form(
            request, "wetrakr-import", "import_wetrakr_account", source="wetrakr",
        )
    elif slug == "mangabaka" and tab == "import" and context.get("mangabaka_account"):
        # Rebuilt from this form when the native client submits the account source.
        forms["mangabaka_import"] = _account_import_form(request, "mangabaka-import", "import_mangabaka")
    elif slug == "koreader":
        account = context.get("koreader_account")
        connected = bool(account and (account.is_connected() if callable(account.is_connected) else account.is_connected))
        prefs = {"frequency": user.import_frequency, "time": str(user.import_time)[:5], "mode": user.import_mode}
        flags = (("verify_ssl", _("Verify TLS certificate"), True), ("create_missing", _("Add matched books that are not already in my library"), False),
                 ("skip_finished_books", _("Skip books already marked completed (fewer server requests)"), True))
        fields = [
            {"name": "server_url", "type": "url", "label": _("Server URL"), "required": True,
             "placeholder": "https://kosync.example.com:7200", "value": account.server_url if connected else ""},
            {"name": "username", "type": "text", "label": _("Username"), "required": True, "autoComplete": "username",
             "value": account.username if connected else ""},
            {"name": "password", "type": "password", "label": _("Password"), "required": not connected, "autoComplete": "current-password",
             "placeholder": _("Saved") if connected else _("Required")},
            *[{"name": name, "type": "toggle", "label": label, "value": getattr(account, name) if connected else default} for name, label, default in flags],
            {"name": "finished_threshold_percent", "type": "number", "label": _("Mark completed at (%)"), "required": True,
             "attrs": {"min": 1, "max": 100, "step": 1},
             "value": round(account.finished_threshold * 100) if connected else 100,
             "help": _("Synced progress at or above this percentage is marked completed.")},
        ]
        forms["koreader"] = _form(request, "koreader", "koreader_settings" if connected else "koreader_connect", fields,
                                  None if connected else prefs, submit="Save settings" if connected else "Connect & Import")
    elif slug == "jellyfin":
        forms["jellyfin_events"] = _form(request, "jellyfin-events", "update_jellyfin_webhook_events", [
            {"name": "jellyfin_mark_played_enabled", "type": "toggle", "label": _("Process MarkPlayed events"),
             "help": _("Mark media as watched when it is manually marked played in Jellyfin."), "value": bool(user.jellyfin_mark_played_enabled)},
            {"name": "jellyfin_mark_unplayed_enabled", "type": "toggle", "tone": "warning", "label": _("Process MarkUnplayed events"),
             "help": _("Remove watched progress when it is manually marked unplayed in Jellyfin. This event can delete media from Floppy."),
             "value": bool(user.jellyfin_mark_unplayed_enabled)},
        ])
        forms["jellyfin_events"]["title"] = _("Jellyfin Webhook Events")
    elif slug == "seerr":
        automation = [
            {"name": "jellyseerr_enabled", "type": "select", "label": _("Add requested media"),
             "help": _("Requests made in Seerr join your library."),
             "value": "enabled" if user.jellyseerr_enabled else "disabled",
             "options": [{"value": "enabled", "label": _("On")}, {"value": "disabled", "label": _("Off")}]},
            {"name": "jellyseerr_default_added_status", "type": "select", "label": _("Added as"),
             "value": user.jellyseerr_default_added_status or "Planning",
             "options": [{"value": "Planning", "label": _("Planning")}, {"value": "In progress", "label": _("In progress")}]},
            {"name": "jellyseerr_allowed_usernames", "type": "text", "label": _("Seerr usernames"),
             "help": _("Separate with commas. Blank allows every requester."),
             "placeholder": _("Everyone"), "value": user.jellyseerr_allowed_usernames},
            {"name": "jellyseerr_trigger_statuses", "type": "text", "label": _("Request statuses"),
             "help": _("Separate with commas: PENDING, PROCESSING, PARTIALLY_AVAILABLE or AVAILABLE. Blank allows all of them."),
             "placeholder": _("All"), "value": user.jellyseerr_trigger_statuses},
        ]
        connection = [
            {"name": "seerr_url", "type": "url", "label": _("Seerr URL"), "placeholder": "http://192.168.1.10:5055", "value": user.seerr_url,
             "help": _("Connect Seerr to request movies and shows from their Floppy page.")},
            {"name": "seerr_api_key", "type": "password", "label": _("Seerr API key"),
             "placeholder": _("Saved") if user.seerr_api_key else _("Required"), "help": _("In Seerr, open Settings > General.")},
            {"name": "seerr_username", "type": "text", "label": _("Seerr username"), "value": user.seerr_username,
             "help": _("The username or email you use in Seerr. Requests follow that account's limits and approvals."), "placeholder": _("Required")},
        ]
        carry_automation = {"jellyseerr_enabled": "1" if user.jellyseerr_enabled else "0",
                            "jellyseerr_trigger_statuses": user.jellyseerr_trigger_statuses,
                            "jellyseerr_allowed_usernames": user.jellyseerr_allowed_usernames,
                            "jellyseerr_default_added_status": user.jellyseerr_default_added_status}
        carry_connection = {"seerr_url": user.seerr_url, "seerr_username": user.seerr_username}
        if tab == "tracking":
            forms["seerr_settings"] = _form(request, "seerr-automation", "update_jellyseerr_settings", automation, carry_connection)
        elif tab == "connection":
            forms["seerr_settings"] = _form(request, "seerr-connection", "update_jellyseerr_settings", connection, carry_automation)
        if "seerr_settings" in forms:
            forms["seerr_settings"]["title"] = _("Seerr Settings")
    return forms
