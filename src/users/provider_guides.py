"""Setup guides for webhook-style integrations, shared by the provider Connection tabs.

Each guide is data: ordered steps made of text, emphasis, links and copyable values.
Copyable values hold the webhook URL (which embeds the account token), so they are
never serialized; the server fallback renders them and the browser reads them from it.
"""

from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from app import helpers as app_helpers

JELLYFIN_TEMPLATE = '{\n  "ServerId": "{{ServerId}}",\n  "UserId": "{{UserId}}",\n  "MediaSourceId": "{{MediaSourceId}}",\n  "Event": "{{#if_equals NotificationType \'PlaybackStart\'}}Play{{/if_equals}}{{#if_equals NotificationType \'PlaybackStop\'}}Stop{{/if_equals}}{{#if_equals NotificationType \'PlaybackProgress\'}}{{#if IsPaused}}Pause{{else}}Play{{/if}}{{/if_equals}}{{#if_equals NotificationType \'UserDataSaved\'}}UserDataSaved{{/if_equals}}{{#if_equals NotificationType \'ItemAdded\'}}ItemAdded{{/if_equals}}{{#if_equals NotificationType \'ItemDeleted\'}}ItemDeleted{{/if_equals}}",\n  "PlaybackPositionTicks": "{{PlaybackPositionTicks}}",{{#if_equals NotificationType \'UserDataSaved\'}}\n  "SaveReason": "{{SaveReason}}",{{/if_equals}}\n  "Item": {\n    "Id": "{{ItemId}}",\n    "Type": "{{ItemType}}",\n    "Name": "{{Name}}",\n    "ProductionYear": "{{Year}}",\n    "ProviderIds": {\n      "Tmdb": "{{Provider_tmdb}}",\n      "Imdb": "{{Provider_imdb}}",\n      "Tvdb": "{{Provider_tvdb}}"\n    },\n    "UserData": {\n      "Played": {{#if_equals NotificationType \'UserDataSaved\'}}{{#if_equals Played \'True\'}}true{{else}}false{{/if_equals}}{{else}}{{#if_equals PlayedToCompletion \'True\'}}true{{else}}false{{/if_equals}}{{/if_equals}},\n      "LastPlayedDate": "{{LastPlayedDate}}"{{#if_equals NotificationType \'UserDataSaved\'}}{{#if Rating}},\n      "Rating": {{Rating}}{{/if}}{{/if_equals}}\n    }{{#if_equals ItemType \'Episode\'}},\n    "SeriesName": "{{SeriesName}}",\n    "SeriesId": "{{SeriesId}}",\n    "ParentIndexNumber": {{#if_exist SeasonNumber}}{{SeasonNumber}}{{else}}null{{/if_exist}},\n    "IndexNumber": {{#if_exist EpisodeNumber}}{{EpisodeNumber}}{{else}}null{{/if_exist}},\n    "IndexNumberEnd": {{#if_exist EpisodeNumberEnd}}{{EpisodeNumberEnd}}{{else}}null{{/if_exist}}\n    {{/if_equals}}\n  }\n}'

SEERR_TEMPLATE = """{
  "media_type": "{{media_type}}",
  "media_tmdbid": "{{media_tmdbid}}",
  "media_status": "{{media_status}}",
  "requestedBy_username": "{{requestedBy_username}}"
}"""


def _t(text):
    return ("t", _(text))


def _b(text):
    return ("b", _(text))


def _em(text):
    return ("em", _(text))


def _pre(text):
    return ("pre", text)


def _code(text):
    return ("code", text)


def _clink(text, key):
    """Return a link part whose address embeds the account token and comes from the server fallback."""
    return ("clink", _(text), key)


def _a(text, url):
    return ("a", _(text), url)


def _copy(key):
    return ("copy", key)


def _primary(guide, label, key="webhook", sentence=None):
    """Show the copy value above the steps and shorten the step that only repeated it."""
    guide["primary"] = {"label": _(label), "key": key}
    replacement = [_t(sentence or "Set the webhook URL to the one shown above.")]
    guide["steps"] = [
        replacement if isinstance(step, list) and step[-1:] == [("copy", key)] and all(part[0] == "t" for part in step[:-1]) else step
        for step in guide["steps"]
    ]
    return guide


def _guide(title, description, steps, copy, warning=None, notes=()):
    return {
        "title": title, "description": description, "steps": steps, "warning": warning, "notes": list(notes),
        "heading": _("Setup Instructions"), "stepsLabel": _("Show steps"), "copyLabel": _("Copy"), "copiedLabel": _("Copied"),
    }, copy


# Only what is needed to pick the user and server: the history sync reads the
# rest, so titles with quotes can never break the JSON.
TAUTULLI_TEMPLATE = """{
  "event": "{action}",
  "server_id": "{server_machine_id}",
  "user_id": "{user_id}"
}"""


def _tautulli_guide(request, account):
    from users.templatetags.user_tags import user_datetime_format

    url = app_helpers.build_absolute_app_url(request, reverse("tautulli_webhook", args=[account.webhook_token]))
    guide, copy = _guide(
        _("Tautulli webhook"),
        _("Optional. Floppy syncs within about a minute of playback ending instead of within the hour."), [
            [_t(gettext_noop("In Tautulli, go to")), _b(gettext_noop("Settings > Notification Agents")), _t(gettext_noop(", click")), _b(gettext_noop("Add a new notification agent")),
             _t(gettext_noop("and choose")), _b("Webhook"), _t(".")],
            [_t(gettext_noop("Set the webhook URL to:")), _copy("webhook")],
            [_t(gettext_noop("Set the webhook method to")), _b("POST"), _t(".")],
            [_t("Under"), _b("Triggers"), _t(gettext_noop(", turn on")), _b(gettext_noop("Playback Stop")), _t("and"), _b("Watched"), _t(".")],
            [_t("Under"), _b("Data"), _t(gettext_noop(", paste this into JSON Data for both triggers:")), _pre(TAUTULLI_TEMPLATE)],
            [_t(gettext_noop("Save, then use")), _b(gettext_noop("Test Notifications")), _t(gettext_noop(". This page shows when it arrives."))],
        ], {"webhook": url},
        notes=[
            _("Tautulli may skip Playback Stop once the watched percentage is passed. The setting is Notifications & Newsletters > Show Advanced > Allow Playback Stop Notifications Exceeding Watched Percent."),
        ],
    )
    _primary(guide, "Webhook URL")
    guide["collapsed"] = bool(account.webhook_received_at)
    # ``key`` names a form in provider_forms (the native client posts it);
    # ``url`` is where the web fallback posts.
    guide["actions"] = [{
        "key": "tautulli_webhook_reset", "label": _("New webhook URL"),
        "hint": _("The current URL stops working."), "url": reverse("tautulli_webhook_reset"),
    }]
    received = account.webhook_received_at
    if received:
        text = _("Last webhook received %(when)s.") % {"when": user_datetime_format(received, request.user)}
        guide["badge"] = {"label": _("Receiving"), "tone": "success", "summary": text, "tooltip": text}
    else:
        text = _("No Tautulli webhooks received yet.")
        guide["badge"] = {"label": _("Not received yet"), "tone": "neutral", "summary": text, "tooltip": text}
    return [guide], copy


def _youtube_guide(account):
    guide, copy = _guide(
        _("Get your sign-in"),
        _("Copy a successful signed-in YouTube guide request. Treat the copy like a password."), [
            [_t(gettext_noop("Open a private window and sign in to")), _b("youtube.com"), _t(gettext_noop("with the channel you want to sync."))],
            [_t(gettext_noop("In Safari, enable Settings > Advanced > Show features for web developers if needed, then choose Develop > Show Web Inspector. In Chrome, choose More Tools > Developer Tools. Open Network."))],
            [_t(gettext_noop("With Network open, navigate to")), _code("youtube.com/feed/history"), _t(gettext_noop("or reload the page."))],
            [_t(gettext_noop("Filter for")), _code("youtubei"), _t(gettext_noop("and select a successful")), _b("XHR/Fetch"),
             _t(gettext_noop("request to")), _code("youtubei/v1/guide"), _t(gettext_noop(". Check that its request headers include Cookie."))],
            [_t(gettext_noop("Right-click the request and choose")), _b(gettext_noop("Copy as cURL")),
             _t(gettext_noop(". In Chrome, open Copy first. Paste the full copy into the cURL field below and select")),
             _b(gettext_noop("Connect YouTube")), _t(".")],
            [_t(gettext_noop("Close the private window without signing out."))],
        ], {},
        notes=[
            _("If no guide request appears, reload with Network open."),
            _("The history Document can be served by a service worker without cookies. Keep the copy private and never share it."),
        ],
    )
    guide["collapsed"] = bool(account and account.is_connected)
    return [guide], copy


def setup_guide(request, slug):
    """Return (guide model, {copy key: value}) for a provider, or (None, {})."""
    absolute = lambda path: app_helpers.build_absolute_app_url(request, path)  # noqa: E731
    tokens = reverse("access_tokens") + "#app-tokens"
    if slug == "emby":
        url = absolute(reverse("emby_webhook", args=[request.user.token]))
        guide, copy = _guide(_("Emby Integration"), _("Connect Emby to automatically track your watching progress."), [
            [_t(gettext_noop("In Emby, go to")), _b(gettext_noop("Settings > Notifications")), _t(".")],
            [_t(gettext_noop("Click")), _b(gettext_noop("Add Notification")), _t(".")],
            {"parts": [_t(gettext_noop("Configure the notification with the following settings:"))], "items": [
                [_t(gettext_noop("Request content type:")), _b("multipart/form-data")],
                [_t(gettext_noop("Events:")), _b("Play"), _t("and"), _b("Stop")],
                [_t(gettext_noop("Limit user events to: your Emby user"))],
                [_b(gettext_noop("Limit library events to")), _t("and"), _b(gettext_noop("Limit devices events to")), _t(gettext_noop("are optional."))],
            ]},
            [_t(gettext_noop("Set the webhook URL to:")), _copy("webhook")],
        ], {"webhook": url})
        _primary(guide, "Webhook URL")["collapsed"] = True
        return guide, copy
    if slug == "kodi":
        url = absolute(reverse("kodi_webhook", args=[request.user.token]))
        return _guide(_("Kodi Integration"), _("Connect Kodi to automatically track your watching progress."), [
            [_t(gettext_noop("You will need TMDB and/or TVDB metadata sources enabled in Kodi so that external IDs are included in webhook payloads."))],
            [_t(gettext_noop("Download and install the")), _a(gettext_noop("HTTP Scrobbler add-on"), "https://github.com/sboddy/KodiAddon-HttpScrobbler"), _t(".")],
            [_t(gettext_noop("In Kodi, go to")), _b(gettext_noop("Settings > Services > Control")), _t(gettext_noop("and enable")), _b(gettext_noop("Allow remote control via HTTP")), _t(".")],
            [_t(gettext_noop("In the HTTP Scrobbler add-on settings, set the webhook URL to:")), _copy("webhook")],
            [_em(gettext_noop("Tip: open the Kodi web interface at")), ("code", "http://<kodi-ip>:8080"), _em(gettext_noop("to configure the add-on, which is easier than using the remote."))],
            [_t(gettext_noop("Leave the username and password fields blank."))],
            [_t(gettext_noop("If you use the add-on's")), _b(gettext_noop("Skip all events after sending stop/end")),
             _t(gettext_noop("option, turn it off. It can suppress the events Floppy needs to mark an episode watched."))],
            [_t(gettext_noop("An item is marked watched when playback reaches 80% or Kodi reports")), _em(gettext_noop("Playback finished")), _t(".")],
        ], {"webhook": url})
    if slug == "navidrome":
        url = absolute("/apis/listenbrainz/1/")
        return _guide(_("Navidrome Integration"),
                      _("Record what you play in Navidrome through its built-in ListenBrainz scrobbler. Needs music tracking turned on."), [
            [_t(gettext_noop("Set ND_LISTENBRAINZ_BASEURL in Navidrome to this address and restart it. This applies to every Navidrome user.")), _copy("webhook")],
            [_t(gettext_noop("Create an")), _a(gettext_noop("app token"), tokens), _t(gettext_noop("in Access & Tokens and copy its secret."))],
            [_t(gettext_noop("In Navidrome, go to Personal, turn on Scrobble to ListenBrainz and paste the secret."))],
        ], {"webhook": url})
    if slug == "gonic":
        # No trailing slash: Gonic appends "/1/submit-listens" to this itself.
        url = absolute("/apis/listenbrainz")
        return _guide(_("Gonic Integration"),
                      _("Record what you play in Gonic through its built-in ListenBrainz scrobbler. Needs music tracking turned on."), [
            [_t(gettext_noop("Create an")), _a(gettext_noop("app token"), tokens), _t(gettext_noop("in Access & Tokens and copy its secret."))],
            [_t(gettext_noop("Sign in to Gonic's web page as the person who listens, find")), _b("listenbrainz"), _t(gettext_noop(", and set")), _b(gettext_noop("server addr")), _t(gettext_noop("to this address.")), _copy("webhook")],
            [_t(gettext_noop("Paste the secret into")), _b(gettext_noop("api key")), _t(gettext_noop("and click update. Each Gonic user links their own account."))],
        ], {"webhook": url})
    if slug == "nuvio":
        url = absolute("/")
        return _guide(_("Nuvio Integration"),
                      _("Not supported yet. A Floppy tracker for Nuvio TV has been proposed but isn't in any Nuvio release."), [
            [_t(gettext_noop("Create an")), _a(gettext_noop("app token"), tokens),
             _t(gettext_noop("in Access & Tokens, named after the device. The default permissions already cover everything Nuvio needs."))],
            [_t(gettext_noop("Copy the token secret when it's shown. Floppy only displays it once."))],
            [_t(gettext_noop("In a Nuvio TV build with the Floppy tracker, enter this Server URL and the token secret you copied:")), _copy("webhook")],
            [_t(gettext_noop("Revoke the token in")), _a(gettext_noop("App tokens"), tokens), _t(gettext_noop("to disconnect the device. This never deletes your tracking data."))],
        ], {"webhook": url})
    return None, {}


def _plex_webhook_badge(user, context):
    """Summarise the webhook's health as a badge, with the detail in a tooltip."""
    from users.templatetags.user_tags import user_datetime_format

    def when(value):
        return user_datetime_format(value, user)

    if context.get("plex_webhook_needs_update"):
        return {"label": _("Needs update"), "tone": "warning", "summary": _("Webhook URL needs updating."),
                "tooltip": _("You regenerated your API token on %(when)s. Plex webhooks using the old token will be rejected with a 401. Update the Plex webhook URL to the one shown here.") % {"when": when(user.plex_webhook_token_rotated_at)}}
    if user.plex_webhook_last_error:
        detail = user.plex_webhook_last_error
        if user.plex_webhook_last_error_at:
            detail = f"{detail} ({when(user.plex_webhook_last_error_at)})"
        return {"label": _("Webhook error"), "tone": "warning", "summary": _("Last webhook error."), "tooltip": detail}
    if user.plex_webhook_last_received_at:
        return {"label": _("Receiving"), "tone": "success", "summary": _("Last webhook received %(when)s.") % {"when": when(user.plex_webhook_last_received_at)},
                "tooltip": _("Last webhook received %(when)s.") % {"when": when(user.plex_webhook_last_received_at)}}
    return {"label": _("Not received yet"), "tone": "neutral", "summary": _("No Plex webhooks received yet."),
            "tooltip": _("If you expect automatic logging, confirm webhooks are enabled in Plex and that the URL includes your current API token.")}


def setup_guides(request, slug, context):
    """Return ([guide models], {copy key: value}); a provider can show several guides."""
    if slug == "simkl":
        redirect_uri = app_helpers.build_absolute_app_url(request, reverse("import_simkl_private"))
        guide, copy = _guide(_("SIMKL app"), _("Importing from SIMKL needs your own SIMKL app."), [
            [_t(gettext_noop("Create a Server app at")), _a(gettext_noop("SIMKL Developer"), "https://simkl.com/settings/developer/"), _t(gettext_noop("and choose")), _b(gettext_noop("Server apps & services")), _t(".")],
            [_t(gettext_noop("Set its Redirect URI to the value above. It must match exactly."))],
            [_t(gettext_noop("Enter the app's Client ID and Client secret on Connection."))],
        ], {"redirect": redirect_uri}, notes=[
            _("On localhost the port is ignored, so you can leave it out."),
            _("If SIMKL says the redirect_uri must match, compare the scheme, host, port, path and trailing slash."),
        ])
        guide["primary"] = {"label": _("Redirect URI"), "key": "redirect"}
        guide["collapsed"] = True
        return [guide], copy
    if slug == "youtube":
        return _youtube_guide(context.get("youtube_account"))
    if slug == "tautulli":
        account = context.get("tautulli_account")
        return _tautulli_guide(request, account) if account else ([], {})
    if slug == "jellyfin":
        url = app_helpers.build_absolute_app_url(request, reverse("jellyfin_webhook", args=[request.user.token]))
        warning = {"title": _("Webhook template needs updating"),
                   "text": _("Floppy is receiving updates from an older Jellyfin webhook template. Re-copy the template below into the Webhook plugin so the watched checkmark you set in Jellyfin, the Jellyfin link on shows and every episode of a multi-episode file can sync.")} \
            if context.get("jellyfin_template_outdated") else None
        official, _copy_values = _guide(
            _("Jellyfin Integration (Official Repo)"),
            _("Use this if your server can reach the official Jellyfin plugin repository."), [
                [_t(gettext_noop("You will need to have TMDB and TVDB as metadata providers in Jellyfin."))],
                [_t(gettext_noop("Install the Webhook plugin from the Jellyfin Stable repo via your server's Plugin Catalog."))],
                [_t(gettext_noop("Restart your server, then open the Webhook plugin and click")), _b(gettext_noop("Add Generic Destination")), _t(".")],
                {"parts": [_t(gettext_noop("Configure the webhook with the following settings:"))], "items": [
                    [_t(gettext_noop("Name:")), _b("Floppy")],
                    [_t(gettext_noop("Notification Type:")), _b(gettext_noop("Playback Start")), _b(gettext_noop("Playback Stop")), _b(gettext_noop("Playback Progress")), _b(gettext_noop("User Data Saved")),
                     _b(gettext_noop("Item Added")), _t(gettext_noop(", and")), _b(gettext_noop("Item Deleted"))],
                    [_t(gettext_noop("User Filter: your Jellyfin user"))],
                ]},
                [_t(gettext_noop("Set the webhook URL to:")), _copy("webhook")],
                [_t(gettext_noop("Under the")), _b(gettext_noop("Template")), _t(gettext_noop("section, paste the following JSON:")), _pre(JELLYFIN_TEMPLATE)],
                [_b(gettext_noop("KefinTweaks watchlist users:")),
                 _t(gettext_noop("KefinTweaks stores watchlist membership as a rating of 1, which Floppy cannot tell apart from a real 1-star rating. "
                    "Remove the")), _code("{{#if Rating}}"),
                 _t(gettext_noop("block (the comma and the")), _code('"Rating": {{Rating}}'),
                 _t(gettext_noop("line it guards) from the template above. Otherwise every item you add to a KefinTweaks watchlist is saved with a 1-star rating."))],
            ], {"webhook": url}, warning=warning)
        unofficial, _copy_values = _guide(
            _("Jellyfin Integration (Unofficial Repo)"),
            _("Use this if your server cannot reach the official Jellyfin plugin repository."), [
                [_t(gettext_noop("You will need to have TMDB and TVDB as metadata providers in Jellyfin."))],
                [_t(gettext_noop("In Jellyfin, go to")), _b(gettext_noop("Dashboard > Plugins > Repositories")), _t(gettext_noop("and add the community repository:")),
                 _a(gettext_noop("Plugin repository manifest"), "https://raw.githubusercontent.com/shemanaev/jellyfin-plugin-repo/master/manifest.json")],
                [_t(gettext_noop("From the Plugin Catalog, install the")), _a(gettext_noop("Unofficial Webhooks plugin"), "https://github.com/shemanaev/jellyfin-plugin-webhooks"), _t(".")],
                {"parts": [_t(gettext_noop("Restart your server, then open the Unofficial Webhooks plugin and configure it:"))], "items": [
                    [_t(gettext_noop("Payload format:")), _b("Default")],
                    [_t(gettext_noop("Events:")), _b("Play"), _b("Stop"), _b(gettext_noop("MarkPlayed")), _b(gettext_noop("MarkUnplayed")), _b(gettext_noop("ItemAdded")), _t(gettext_noop(", and")), _b(gettext_noop("ItemRemoved"))],
                    [_t(gettext_noop("User Filter: your Jellyfin user"))],
                ]},
                [_t(gettext_noop("Set the webhook URL to:")), _copy("webhook")],
            ], {"webhook": url})
        _primary(official, "Webhook URL")
        _primary(unofficial, "Webhook URL")
        official["collapsed"] = True
        if warning:
            official["badge"] = {"label": _("Needs update"), "tone": "warning", "summary": _("Webhook template needs updating."),
                                 "tooltip": warning["text"]}
        merged = {**official, "title": _("Jellyfin webhook"), "steps": [], "methodLabel": _("Plugin repository"),
                  "description": _("Jellyfin sends what you watch to this URL. Choose the setup that matches your plugin repository."),
                  "methods": [{"title": _("Official plugin repository"), "description": official["description"], "steps": official["steps"]},
                              {"title": _("Unofficial plugin repository"), "description": unofficial["description"], "steps": unofficial["steps"]}]}
        return [merged], {"webhook": url}
    if slug == "seerr":
        url = app_helpers.build_absolute_app_url(request, reverse("jellyseerr_webhook", args=[request.user.token]))
        copy = {"webhook": url}
        guides = [_guide(
            _("Seerr Integration"), _("Use a Seerr webhook to automatically add requested/approved media into Floppy."), [
                [_t(gettext_noop("In Seerr, go to")), _b(gettext_noop("Settings > Notifications > Webhook")), _t(".")],
                [_t(gettext_noop("Create a webhook with method")), _b("POST"), _t(gettext_noop("and content type")), _b("application/json"), _t(".")],
                [_t(gettext_noop("Set the webhook URL to:")), _copy("webhook")],
                [_t(gettext_noop("Paste this")), _b(gettext_noop("JSON Payload")), _t(gettext_noop("template into Seerr:")), _pre(SEERR_TEMPLATE),
                 _t(gettext_noop("Important: Seerr's default payload will not work with Floppy. You must use the template above. If you see logs like")),
                 _code("unsupported media_type='{media_type}'"), _t(gettext_noop(", Seerr is sending the literal template (it was pasted/escaped incorrectly)."))],
                [_t(gettext_noop("Select the notification types you want (commonly request/approval events)."))],
            ], copy)[0]]
        _primary(guides[0], "Webhook URL")
        guides[0]["collapsed"] = True
        if context.get("seerr_global_webhook_enabled"):
            copy["global"] = app_helpers.build_absolute_app_url(request, reverse("seerr_global_webhook"))
            guides.append(_guide(
                _("Global Webhook (multi-user households)"),
                _("Seerr only supports one webhook per instance. If multiple Floppy users share the same Seerr/Overseerr instance, point Seerr at this single global URL instead of a per-user one."), [
                    [_t(gettext_noop("In Seerr, go to")), _b(gettext_noop("Settings > Notifications > Webhook")), _t(".")],
                    [_t(gettext_noop("Create a webhook with method")), _b("POST"), _t(gettext_noop("and content type")), _b("application/json"), _t(".")],
                    [_t(gettext_noop("Set the webhook URL to:")), _copy("global")],
                    [_t(gettext_noop("Paste this")), _b(gettext_noop("JSON Payload")), _t(gettext_noop("template into Seerr, replacing")), _code("REPLACE_WITH_SHARED_SECRET"),
                     _t(gettext_noop("with the value your administrator configured in")), _code("SEERR_GLOBAL_WEBHOOK_SECRET"), _t(":"),
                     _pre(SEERR_TEMPLATE.replace('"{{requestedBy_username}}"', '"{{requestedBy_username}}",\n  "secret": "REPLACE_WITH_SHARED_SECRET"'))],  # pragma: allowlist secret
                ], copy)[0])
            _primary(guides[1], "Global webhook URL", "global")
            guides[1]["collapsed"] = True
        return guides, copy
    if slug == "plex":
        user = request.user
        url = app_helpers.build_absolute_app_url(request, reverse("plex_webhook", args=[user.token]))
        guide, _copy_values = _guide(
            _("Plex webhook"), _("Plex sends what you watch to this URL. Webhooks need a Plex Pass subscription."), [
                [_t(gettext_noop("In Plex, go to")), _b(gettext_noop("Settings > Server > Network")), _t(gettext_noop("and enable Webhooks."))],
                [_t(gettext_noop("Go to")), _a(gettext_noop("Settings > Webhooks"), "https://app.plex.tv/desktop/#!/settings/webhooks"), _t(gettext_noop("and click")), _b(gettext_noop("Add Webhook")),
                 _t(gettext_noop(", then enter the URL above."))],
            ], {"webhook": url})
        guide["primary"] = {"label": _("Webhook URL"), "key": "webhook"}
        guide["collapsed"] = True
        guide["badge"] = _plex_webhook_badge(user, context)
        return [guide], {"webhook": url}
    if slug == "stremio":
        grants = context.get("catalog_grants")
        credential = grants[0].token if grants else request.user.token
        addon = app_helpers.build_absolute_app_url(request, reverse("stremio_addon_manifest", args=[credential]))
        configure = reverse("stremio_addon_configure", args=[request.user.token])
        guide, _copy_values = _guide(
            _("Stremio Integration"),
            _("Marks titles in progress as they start in Stremio."), [
                [_t(gettext_noop("Optional:")), _clink(gettext_noop("choose which catalogs"), "configure"),
                 _t(gettext_noop("the addon publishes, then use the URL it gives you in place of the one above."))],
                [_t(gettext_noop("In Stremio, open")), _b(gettext_noop("Addons")), _t(gettext_noop(", paste the URL into the search box at the top, and click")), _b(gettext_noop("Install")), _t(".")],
                [_t(gettext_noop("Floppy must be reachable from your Stremio device over")), _b("HTTPS"), _t(gettext_noop("(plain HTTP only works for localhost)."))],
                [_t(gettext_noop("Playback start marks the item in progress; the recurring library import marks items watched."))],
            ], {"webhook": addon})
        guide["primary"] = {"label": _("Addon URL"), "key": "webhook"}
        guide["collapsed"] = True
        return [guide], {"webhook": addon, "configure": configure}
    guide, copy = setup_guide(request, slug)
    if guide and slug in {"emby", "kodi"}:
        _primary(guide, "Webhook URL")
    return ([guide] if guide else []), copy
