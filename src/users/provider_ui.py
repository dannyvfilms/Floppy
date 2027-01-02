"""Safe view models for the shared provider shell, Overview and owned React tabs."""

from datetime import timedelta

from celery import states
from django.db.models import Count, Q
from django.middleware.csrf import get_token
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django_celery_beat.models import PeriodicTask
from django_celery_results.models import TaskResult

from app import config
from app.icon_specs import file_icon
from app.log_safety import redact_secrets
from app.models import Item, Sources, Status
from app.providers import credentials
from app.services import metadata_resolution
from app.services.metadata_fields import CATALOG_PROVIDERS
from app.templatetags.app_tags import media_type_readable, media_type_readable_plural
from integrations.imports import media_types
from integrations.models import ImportRun, YouTubeAccount, YouTubeHistoryExport
from users import helpers, views
from users.provider_catalog import (
    FILE_AND_ACCOUNT_IMPORTS,
    FILE_ONLY_IMPORTS,
    ONE_TIME_IMPORTS,
    SEND_WATCHED,
    activity_sources,
)
from users.templatetags.user_tags import (
    SOURCES_CONFIG,
    translate_import_summary,
    user_datetime_format,
)

# Which importer each page action runs, for the Media types control.
IMPORT_ACTION_SOURCES = {
    "import_yamtrack": "yamtrack", "import_imdb": "imdb", "import_trakt_export_file": "trakt_export",
    "import_anilist_public": "anilist", "import_anilist_oauth": "anilist", "import_mal": "mal",
    "import_kitsu": "kitsu", "import_trakt_public": "trakt", "trakt_oauth": "trakt", "simkl_oauth": "simkl",
    "import_netflix": "netflix", "import_wetrakr": "wetrakr", "import_wetrakr_account": "wetrakr",
    "import_tautulli": "tautulli", "jellyfin_pull_now": "jellyfin_playback_reporting",
    "jellyfin_playback_reporting_import": "jellyfin_playback_reporting",
}

FILE_ACTIONS = frozenset({"import_netflix", "import_wetrakr"})

ACTIVITY_PAGE_SIZE = 50
MAX_ACTIVITY_PAGES = 1000


FILE_IMPORTS = {
    "yamtrack": ("import_yamtrack", "yamtrack_csv", ".csv,.csv.gz,.gz", "Media and lists, .csv or .csv.gz", "Select CSV File"),
    "yamtrack_native": ("import_yamtrack", "yamtrack_csv", ".csv,.csv.gz,.gz", "A Yamtrack CSV export, plain or .gz", "Select CSV File"),
    "hltb": ("import_hltb", "hltb_csv", ".csv", "Import games", "Select CSV File"),
    "playnite": ("import_playnite", "playnite_csv", ".csv", "Import a Playnite library backup", "Select CSV File"),
    "grouvee": ("import_grouvee", "grouvee_json", ".json,.zip", "Import games", "Select File"),
    "imdb": ("import_imdb", "imdb_csv", ".csv", "Import movies and TV shows from your ratings", "Select CSV File"),
    "netflix": ("import_netflix", "netflix_csv", ".csv", "Upload the viewing activity CSV from Netflix. Floppy asks only about plays it can't match.", "Select CSV File"),
    "goodreads": ("import_goodreads", "goodreads_csv", ".csv", "Import from Goodreads backup", "Select CSV File"),
    "youtube": ("import_youtube_takeout", "youtube_takeout", ".json,.html,.zip,.tgz,.tar.gz",
                "Export YouTube history from Google Takeout. Upload watch-history.json, watch-history.html, the zip, or the .tgz archive.", "Select File", {"fields": ("mode",)}),
    "wetrakr": ("import_wetrakr", "wetrakr_export", ".zip,.csv",
                "Upload the .zip from a WeTrakr data export, or its tracklog, ratings, notes and lists .csv files. Importing lists replaces any lists previously imported from WeTrakr.",
                "Select File", {"fields": ("mode",), "multiple": True}),
    "letterboxd": ("import_letterboxd", "letterboxd_export", ".zip,.csv",
                "Upload the .zip from a Letterboxd data export, or its diary, watched, ratings, reviews and watchlist .csv files. Watched films, diary dates, ratings, reviews, tags, watchlist and lists are imported; films are matched by title and year, and anything ambiguous is skipped with a warning. Importing lists replaces any lists previously imported from Letterboxd.",
                "Select File", {"fields": ("mode",), "multiple": True}),
    "hardcover": ("import_hardcover", "hardcover_csv", ".csv", "Import from Hardcover export (Account -> Export Data)", "Select CSV File", {
        "auto": False, "submit": "Save",
        "text_fields": (("hardcover_api_key", "Hardcover API Key", "password", "Optional: also settable in Providers > Hardcover > Connection", False),)}),
    "tvtime": ("import_tvtime", "", "", "Import from a TV Time GDPR data export (Settings -> Export My Data). Select the shows file, the movies file, or both.",
               "Select CSV File", {"auto": False, "submit": "Import", "files": (
                   ("tvtime_shows_csv", "Shows (tracking-prod-records.csv)"), ("tvtime_movies_csv", "Movies (tracking-prod-records-v2.csv)"))}),
    "listenbrainz": ("import_listenbrainz", "listenbrainz_export", ".zip,.jsonl,.json",
                     "Import your ListenBrainz history (Settings -> Export data). Upload the .zip, or a .jsonl or .json file of listens. Plays you already have are skipped.",
                     "Select File", {"fields": ("mode",)}),
    "storygraph": ("import_storygraph", "storygraph_csv", ".csv", "Import from StoryGraph export (Profile -> Manage Account -> Export StoryGraph Library)", "Select CSV File"),
}
CSV_FORMAT_DOCS = "https://github.com/dannyvfilms/Floppy/wiki/6.-Admin-and-Operations#csv-import-floppy--yamtrack-format"


def file_import(request, slug, preferences, context=None):
    """Shared single-file import presentation; the file is the only upload."""
    action, field, accept, description, label, *rest = FILE_IMPORTS[slug]
    options = rest[0] if rest else {}
    model = {
        "action": reverse(action), "csrf": get_token(request), "next": request.get_full_path(),
        "values": preferences["values"], "description": _(description), "selectLabel": _(label),
        "fileField": field, "accept": accept, "mediaTypes": [],
        "postFields": [{"name": name, "key": name} for name in options.get("fields", ("frequency", "time", "mode"))],
        "multiple": options.get("multiple", False), "autoSubmit": options.get("auto", True),
        "mediaChoice": media_types.field(IMPORT_ACTION_SOURCES.get(action)),
        "submitLabel": _(options.get("submit", "Import")),
        "textFields": [{"name": name, "label": _(label), "type": kind, "placeholder": _(hint), "required": required}
                      for name, label, kind, hint, required in options.get("text_fields", ())],
        **({"files": [{"field": name, "label": _(label), "accept": ".csv", "selectLabel": _(label_text)}
                      for (name, label), label_text in zip(options["files"], ("Select CSV File",) * len(options["files"]), strict=True)]} if "files" in options else {}),
        "note": "",
        "blockedLabel": _("This import mode is not supported by this provider."),
        "oneTime": {"label": _("One-time"), "title": _("File uploads can't be scheduled. This file imports once, now.")},
    }
    if slug in {"yamtrack", "yamtrack_native"}:
        model["docs"] = {"url": CSV_FORMAT_DOCS, "label": _("View CSV format documentation")}
    if slug == "yamtrack":
        model["template"] = {"url": reverse("import_template_csv"), "label": _("Download import template")}
    return model


def _media_choice(request, action):
    """Return the Media types control, starting from a connected account's saved choice."""
    source = IMPORT_ACTION_SOURCES.get(action)
    # A file upload is its own import, so it never starts from a saved sync choice.
    saved = media_types.saved(request.user, source) if action not in FILE_ACTIONS else None
    return media_types.field(source, saved)


def _import_source(request, preferences, *, description, submit="Import", action="", **extra):
    """One import control: a button (and any fields) posting the saved preferences."""
    return {
        "action": reverse(action) if action else "", "csrf": get_token(request), "next": request.get_full_path(),
        "values": preferences["values"], "description": description, "submitLabel": submit,
        "postFields": [{"name": name, "key": name} for name in ("frequency", "time", "mode")],
        "files": [], "textFields": [], "mediaTypes": [], "autoSubmit": False, "note": "",
        "mediaChoice": _media_choice(request, action),
        "blockedLabel": _("This import mode is not supported by this provider."),
        **extra,
    }


def _sourced_import(preferences, sources, default=None):
    """Describe a provider's ways to import as one card with a Source dropdown."""
    return {
        "sourcesLabel": _("Source"), "values": preferences["values"],
        "default": default or sources[0][0],
        "sources": [{"value": value, "label": label, "model": model} for value, label, model in sources],
    }


def _needs_connection(request, preferences, slug, description):
    """Describe a source that cannot run yet: why, and a link to Connection."""
    return _import_source(
        request, preferences, description=description, submit=_("Open Connection"),
        href=reverse("provider_detail", args=[slug]) + "?tab=connection",
        native={"type": "tab", "tab": "connection"},
    )


def _wetrakr_sources(request, preferences, context):
    account = getattr(request.user, "wetrakr_account", None)
    connected = bool(account and account.is_connected)
    if connected:
        from_account = _import_source(
            request, preferences, action="import_wetrakr_account",
            description=_("Bring in your plays, watchlist, ratings, notes and lists."),
            native={"type": "form", "key": "wetrakr_import"},
        )
    else:
        from_account = _needs_connection(request, preferences, "wetrakr", _("Connect WeTrakr to import automatically."))
    return _sourced_import(preferences, [
        ("account", _("WeTrakr account"), from_account),
        ("file", _("Export file"), file_import(request, "wetrakr", preferences, context)),
    ], default="account" if connected else "file")


def _hardcover_sources(request, preferences, context):
    ready = bool(context.get("hardcover_personal_key"))
    if ready:
        from_account = _import_source(
            request, preferences, action="hardcover_sync",
            description=_("Pull your shelves, ratings and progress using your API key."),
            native={"type": "form", "key": "hardcover_sync"},
        )
    else:
        from_account = _needs_connection(request, preferences, "hardcover", _("Save a Hardcover API key to turn this on."))
    return _sourced_import(preferences, [
        ("account", _("Hardcover account"), from_account),
        ("file", _("CSV file"), file_import(request, "hardcover", preferences, context)),
    ], default="account" if ready else "file")


def _trakt_sources(request, preferences, context):
    export = _import_source(
        request, preferences, action="import_trakt_export_file", submit=_("Select Export File"),
        description=_("Upload the .zip from a Trakt data export to import your history, ratings, watchlist, collection and lists. Individual .json files and the older .csv export also work. Importing lists replaces any lists previously imported from Trakt."),
        selectLabel=_("Select Export File"), fileField="trakt_export", accept=".zip,.json,.csv",
        multiple=True, binary=True, autoSubmit=True, anyMode=True,
        postFields=[{"name": "mode", "key": "mode"}],
        selectFields=[
            {"name": "keep_plays", "label": _("Repeats"), "value": "", "options": [
                {"value": "", "label": _("Combine")},
                {"value": "1", "label": _("Keep all")},
            ]},
            {"name": "preview", "label": _("Action"), "value": "", "options": [
                {"value": "", "label": _("Import")},
                {"value": "1", "label": _("Preview")},
            ]},
        ],
        oneTime={"label": _("One-time"), "title": _("File uploads can't be scheduled. This file imports once, now.")},
    )
    del export["files"]
    if not context.get("trakt_configured"):
        export["note"] = _("Username and account imports need TRAKT_API and TRAKT_API_SECRET to be set.")
        return _sourced_import(preferences, [("file", _("Export file"), export)])
    public = _import_source(
        request, preferences, action="import_trakt_public",
        description=_("Import a public Trakt profile."),
        textFields=[{"name": "user", "label": _("Username"), "type": "text",
                     "placeholder": _("Required"), "required": True}],
        native={"type": "username"},
    )
    private = _import_source(
        request, preferences, action="trakt_oauth", submit=_("Connect with Trakt & Import"),
        description=_("Connect with Trakt and import your private profile."),
        note=_("Your Trakt app needs this Redirect URI: %(uri)s") % {"uri": context.get("trakt_redirect_uri", "")},
        native={"type": "browser"},
    )
    return _sourced_import(preferences, [
        ("public", _("Public profile"), public),
        ("private", _("Private profile"), private),
        ("file", _("Export file"), export),
    ])


def _anilist_sources(request, preferences, context):
    unsupported = _("This import mode is not supported by AniList.")
    public = _import_source(
        request, preferences, action="import_anilist_public",
        description=_("Import anime and manga from your AniList profile."),
        textFields=[{"name": "user", "label": _("Public username"), "type": "text",
                     "placeholder": _("Required"), "required": True}],
        blockedLabel=unsupported, native={"type": "username"},
    )
    if credentials.is_configured("anilist", request.user):
        private = _import_source(
            request, preferences, action="import_anilist_oauth", submit=_("Connect with AniList & Import"),
            description=_("Connect with AniList and import your private profile."),
            blockedLabel=unsupported, native={"type": "browser"},
        )
    else:
        private = _needs_connection(request, preferences, "anilist", _("Private imports require provider credentials."))
    return _sourced_import(preferences, [
        ("public", _("Public profile"), public),
        ("private", _("Private profile"), private),
    ])


def _mal_sources(request, preferences, context):
    account = getattr(request.user, "mal_account", None)
    public = _import_source(
        request, preferences, action="import_mal",
        description=_("Import anime and manga from a public list."),
        textFields=[{"name": "user", "label": _("Public username"), "type": "text",
                     "placeholder": _("Required"), "required": True}],
        native={"type": "username"},
    )
    if account and account.is_connected:
        private = _import_source(
            request, preferences, action="import_mal", hidden={"private": "on"},
            description=_("Import %(name)s's list, private entries included.") % {"name": account.mal_username}
            if account.mal_username else _("Import your list, private entries included."),
            native={"type": "form", "key": "mal_private_import"},
        )
    else:
        private = _needs_connection(
            request, preferences, "mal", _("Connect MyAnimeList to import a private list."))
    return _sourced_import(preferences, [
        ("public", _("Public list"), public),
        ("private", _("Private list"), private),
    ])


def _tautulli_sources(request, preferences, context):
    account = context.get("tautulli_account")
    if not (account and account.tautulli_user_id):
        waiting = _needs_connection(request, preferences, "tautulli", _("Connect Tautulli and choose your user to import."))
        return _sourced_import(preferences, [("new", _("New history"), waiting)])

    def source(description, submit, form_key, **extra):
        return _import_source(
            request, preferences, action="import_tautulli", description=description, submit=submit,
            postFields=[], anyMode=True, native={"type": "form", "key": form_key}, **extra,
        )

    return _sourced_import(preferences, [
        ("new", _("New history"), source(
            _("Bring in what %(user)s has watched since the last sync.") % {"user": account.tautulli_username},
            _("Sync now"), "tautulli_sync")),
        ("all", _("All history"), source(
            _("Read every session again. Nothing is duplicated, and plays you deleted stay deleted."),
            _("Import all history"), "tautulli_full", hidden={"full": "on"})),
    ])


def _youtube_sources(request, preferences, context):
    account = context.get("youtube_account")
    upload = ("file", _("Takeout file"), file_import(request, "youtube", preferences, context))
    if account is None:
        waiting = _needs_connection(request, preferences, "youtube", _("Connect YouTube to sync your history automatically."))
        return _sourced_import(preferences, [("new", _("YouTube account"), waiting), upload], default="file")

    def source(description, submit, form_key, **extra):
        return _import_source(
            request, preferences, action="import_youtube_history", description=description, submit=submit,
            postFields=[], anyMode=True, native={"type": "form", "key": form_key}, **extra,
        )

    older = _("Older history is importing in batches. It continues on its own.") if account.backfill_active else _(
        "Read everything YouTube still lists, in batches. Nothing is duplicated, and plays you deleted stay deleted.")
    return _sourced_import(preferences, [
        ("new", _("New history"), source(
            _("Bring in what you watched since the last sync."), _("Sync now"), "youtube_sync")),
        ("all", _("All history"), source(
            older, _("Import all history"), "youtube_full", hidden={"full": "on"})),
        upload,
    ], default="new")


def _mangabaka_sources(request, preferences, context):
    account = context.get("mangabaka_account")
    if account:
        source = _import_source(
            request, preferences, action="import_mangabaka",
            description=_("Import manga from a MangaBaka library."),
            blockedLabel=_("This import mode is not supported by this provider."),
            native={"type": "form", "key": "mangabaka_import"},
        )
    else:
        source = _needs_connection(request, preferences, "mangabaka", _("Connect MangaBaka to import automatically."))
    return _sourced_import(preferences, [("account", _("MangaBaka account"), source)])


def _username_sources(action, field_label, description, help_text=""):
    """Describe a provider that only needs a public account name."""
    def build(request, preferences, context):
        source = _import_source(
            request, preferences, action=action, description=_(description),
            textFields=[{"name": "user", "label": _(field_label), "type": "text", "required": True}],
            note=_(help_text) if help_text else "", native={"type": "username"},
        )
        return _sourced_import(preferences, [("public", _("Public profile"), source)])
    return build


def _simkl_sources(request, preferences, context):
    if not context.get("simkl_configured"):
        waiting = _needs_connection(request, preferences, "simkl", _("Add your SIMKL app's Client ID and Client secret to import."))
        return _sourced_import(preferences, [("account", _("SIMKL account"), waiting)])

    def source(description, **extra):
        return _import_source(
            request, preferences, action="simkl_oauth", submit=_("Connect with SIMKL & Import"),
            description=description, native={"type": "browser"}, **extra,
        )

    return _sourced_import(preferences, [
        ("account", _("SIMKL account"), source(_("Import TV shows, movies and anime."))),
        ("v1", _("Older SIMKL app"), source(
            _("For a SIMKL app created before September 18, 2026. SIMKL supports it until about April 2027."),
            hidden={"auth_version": "v1"})),
    ])


# Providers share this card; those with more than one way to import get a Source dropdown.
IMPORT_SOURCES = {
    "anilist": _anilist_sources,
    "wetrakr": _wetrakr_sources,
    "hardcover": _hardcover_sources,
    "mal": _mal_sources,
    "mangabaka": _mangabaka_sources,
    "trakt": _trakt_sources,
    "tautulli": _tautulli_sources,
    "youtube": _youtube_sources,
    "simkl": _simkl_sources,
    "kitsu": _username_sources(
        "import_kitsu", "Kitsu user ID", "Import anime and manga.", "Find it on your Kitsu profile page: kitsu.app/users/<ID>."),
    "steam": _username_sources(
        "import_steam", "Steam 64-bit ID", "Import games from your Steam library.",
        "Your ID is on your Steam account details page. Your profile must be public unless the API key belongs to it."),
}


def calibre_import(request, preferences):
    """Describe the Calibre catalog upload, which also asks about star ratings."""
    return {
        "action": reverse("import_calibre"), "csrf": get_token(request), "next": request.get_full_path(),
        "values": preferences["values"], "website": "https://calibre-ebook.com/",
        "intro": _("Import a CSV catalog from"), "sourceLabel": _("Calibre"),
        "description": _("In Calibre, choose Convert books, then Create catalog, and pick CSV. Books are added to your collection; none are marked read unless you choose to use star ratings below."),
        "mediaField": "calibre_ratings", "fileField": "calibre_csv", "accept": ".csv",
        "fieldLabel": _("Star ratings"), "selectLabel": _("Select Calibre Catalog"),
        "allowedModes": ["new", "overwrite"], "defaultMode": "new", "frequency": "once",
        "postFields": [{"name": "mode", "key": "mode"}, {"name": "time", "key": "time"}],
        "mediaTypes": [{"value": value, "label": _(label)} for value, label in (
            ("", "Do not import"), (Status.COMPLETED.value, "Rated books are read"),
            (Status.PLANNING.value, "Rated books are planned"),
        )],
    }


def clz_import(request, preferences):
    """Describe the CLZ upload, which also asks what the export holds."""
    return {
        "action": reverse("import_clz"), "csrf": get_token(request), "next": request.get_full_path(),
        "values": preferences["values"], "website": "https://clz.com/",
        "intro": _("Import a CSV or XML export from"), "sourceLabel": _("CLZ (formerly Collectorz.com)"),
        "description": _("Columns Floppy has no built-in home for become custom collection fields."),
        "mediaField": "clz_media_type", "fileField": "clz_export", "accept": ".csv,.txt,.xml",
        "fieldLabel": _("Import as"), "selectLabel": _("Select CLZ Export"),
        "allowedModes": ["new", "overwrite"], "defaultMode": "new", "frequency": "once",
        "postFields": [{"name": "mode", "key": "mode"}, {"name": "time", "key": "time"},
                       {"name": "clz_wishlist_status", "key": "clzWishlistStatus"},
                       {"name": "clz_wishlist_tag", "key": "clzWishlistTag"}],
        "mediaTypes": [{"value": value, "label": _(label)} for value, label in (
            ("", "Detect automatically"), ("comicissue", "Comics"), ("manga", "Manga"),
            ("book", "Books"), ("movie", "Movies"), ("game", "Games"),
        )],
    }


def _jellyfin_preferences(request, preferences, account, title, interval, status):
    """Describe the automatic history pull as the shared Import preferences card.

    The only choice is how often; the pull always adds new history. Saving posts
    the connection's settings, carrying its Sync toggles so they stay as they are.
    """
    model = {
        "title": title, "editable": preferences["editable"] and bool(account), "csrf": preferences["csrf"],
        "labels": preferences["labels"], "hideTime": True, "note": status,
        "values": {"mode": "new", "frequency": "interval" if account and account.pull_history_enabled else "once"},
        "modeOptions": [{"value": "history", "label": _("History")}],
        "overrideOptions": [{"value": "new", "label": _("New Items Only")}],
        "frequencyOptions": [
            {"value": "once", "label": _("One Time Import")},
            {"value": "interval", "label": _("Every %(minutes)s minutes") % {"minutes": interval}},
        ],
    }
    if account:
        carried = ("push_watched_enabled", "push_unwatched_enabled", "scheduled_push_enabled", "instant_push_enabled")
        model["saveUrl"] = reverse("jellyfin_settings")
        model["post"] = {
            "field": "pull_history_enabled", "onValue": "interval", "formKey": f"jellyfin_history_{account.id}",
            "hidden": {"account_id": account.id, "next": request.get_full_path(),
                       **{name: "on" for name in carried if getattr(account, name)}},
        }
    return model


def jellyfin_file_imports(request, accounts, preferences, interval=15, statuses=None):
    """One import card per Jellyfin connection: from the server, or a TSV upload.

    Both are read against the connection they are sent to, so each model carries
    that connection's id as a hidden value the client posts back.
    """
    several = len(accounts) > 1
    cards = []
    if not accounts:
        return [{
            "id": "jellyfin-import-none", "cardTitle": _("Import options"), "accountId": None,
            "preferences": _jellyfin_preferences(request, preferences, None, _("Import preferences"), interval, ""),
            **_sourced_import(preferences, [("server", _("Jellyfin server"), _needs_connection(
                request, preferences, "jellyfin", _("Connect Jellyfin to import history.")))]),
        }]
    for account in accounts:
        hidden = {"account_id": account.id}
        server = _import_source(
            request, preferences, action="jellyfin_pull_now", submit=_("Import history now"),
            description=_("Pull your watch history straight from your Jellyfin server."),
            hidden=hidden, postFields=[], anyMode=True,
            native={"type": "form", "key": f"jellyfin_pull_{account.id}"},
        )
        library = _import_source(
            request, preferences, action="jellyfin_library_import", submit=_("Import library now"),
            description=_("Add the movies already on your server to your collection. Nothing is removed."),
            hidden=hidden, postFields=[], anyMode=True,
            native={"type": "form", "key": f"jellyfin_library_{account.id}"},
        )
        upload = {
            "action": reverse("jellyfin_playback_reporting_import"), "csrf": get_token(request),
            "next": request.get_full_path(), "hidden": hidden,
            "values": {}, "postFields": [], "textFields": [], "mediaTypes": [], "multiple": False,
            "description": _("Upload a Playback Reporting TSV if your key can't reach the plugin."),
            "mediaChoice": media_types.field("jellyfin_playback_reporting"),
            "fileField": "playback_reporting_file", "accept": ".tsv,.txt,text/tab-separated-values,text/plain",
            "selectLabel": _("Select TSV file"), "autoSubmit": False, "submitLabel": _("Import / reimport history"),
            "note": "", "blockedLabel": "", "anyMode": True,
        }
        name = f": {account.display_name}" if several or account.name else ""
        cards.append({
            "id": f"jellyfin-pr-import-{account.id}",
            "cardTitle": _("Import options") + name,
            "preferences": _jellyfin_preferences(
                request, preferences, account, _("Import preferences") + name, interval,
                (statuses or {}).get(account.id, "")),
            "accountId": account.id,
            **_sourced_import(preferences, [
                ("server", _("Jellyfin server"), server),
                ("library", _("Jellyfin library"), library),
                ("file", _("TSV file"), upload),
            ]),
        })
    return cards


def import_preferences(request, slug, context=None):
    """Shared import controls and saved preferences, with no provider secrets."""
    context = context or {}
    fixed = {"radarr", "sonarr", "mylar", "kapowarr", "stremio", "audiobookshelf", "kavita", "komga", "bookorbit",
             "vestigo", "romm", "storyteller", "pocketcasts", "gpodder", "lastfm", "koito", "psn", "tautulli", "tubehaus"}
    if slug == "listenbrainz" and context.get("listenbrainz_account"):
        fixed = fixed | {"listenbrainz"}
    youtube = context.get("youtube_account")
    if slug == "youtube" and youtube:
        fixed = fixed | {"youtube"}
    fixed_values = None
    if slug in fixed:
        if slug in {"kavita", "komga", "bookorbit", "vestigo", "romm"}:
            account = context.get(f"{slug}_account")
            frequency = _("Every %(minutes)s minutes") % {"minutes": account.sync_interval_minutes} if account else _("Choose when connecting")
        elif slug in {"audiobookshelf", "lastfm"}:
            frequency = _("Every %(minutes)s minutes") % {"minutes": context.get(f"{slug}_poll_interval", 15)}
        elif slug in {"koito", "pocketcasts", "listenbrainz"}:
            frequency = _("Every 15 minutes")
        elif slug == "tubehaus":
            account = context.get("tubehaus_account")
            frequency = _("Every 15 minutes") if account and account.sittings is not None else _("Every minute")
        elif slug == "tautulli":
            frequency = _("Every hour")
        elif slug == "youtube":
            frequency = _("Every 15 minutes")
        elif slug == "psn":
            frequency = _("Every 3 hours")
        else:
            frequency = _("Every 2 hours")
        mode = _("Sync reading progress") if slug in {"kavita", "komga", "bookorbit", "audiobookshelf"} else (
            _("Sync owned collection") if slug in {"radarr", "sonarr", "mylar", "kapowarr"} else
            _("Sync games and played hours") if slug in {"vestigo", "romm"} else _("Only sync new items")
        )
        explanation = _("Recent listening is checked every 15 minutes. New episodes are imported every 2 hours.") if slug == "pocketcasts" else (
            _("The interval is chosen in Connection. This integration manages its own reading progress sync.") if slug in {"kavita", "komga", "bookorbit"} else
            _("The interval is chosen in Connection. Each new RomM play session is added once.") if slug == "romm" else
            _("The interval is chosen in Connection. A game updates only when it changes in Vestigo.") if slug == "vestigo" else
            _("This integration manages its own schedule and import behavior.")
        )
        fixed_values = {"mode": mode, "frequency": frequency, "explanation": explanation}
        if slug == "youtube":
            if youtube.last_sync_at:
                fixed_values["status"] = _("Last sync: %(when)s") % {"when": user_datetime_format(youtube.last_sync_at, request.user)}
            if youtube.last_error_message:
                fixed_values["status"] = _("Error: %(message)s") % {"message": youtube.last_error_message}
        if slug == "tautulli":
            account = context.get("tautulli_account")
            if account and account.last_sync_at:
                fixed_values["status"] = _("Last sync: %(when)s") % {"when": user_datetime_format(account.last_sync_at, request.user)}
            if account and account.last_error_message:
                fixed_values["status"] = _("Error: %(message)s") % {"message": account.last_error_message}
    user = request.user
    labels = {text: _(text) for text in (
        "Import preferences", "Editable", "Read-only", "Import Mode", "History", "Watchlist", "Collection",
        "Override mode", "New Items Only", "Overwrite Existing", "Import Frequency", "One Time Import", "Every Day", "Every 2 Days",
        "Import Time", "Watchlist status", "Watchlist tag", "No tag", "Saving…", "Saved", "Could not save preferences. Try again.",
        "Retry", "One-time import", "Files are imported once when uploaded.", "Import frequency help", "Override mode help",
        "New items leaves existing entries unchanged. Overwrite replaces matching imported entries.",
        "Collection and wishlist", "Import mode help", "CLZ imports owned copies and wishlist entries. It does not import reading or viewing history.",
        "Wishlist items", "Tag for wishlist items", "Optional tag name", 'Create tag "{name}"',
    )}
    tags = list(user.tags.order_by("name").values("id", "name"))
    tag_ids = {tag["id"] for tag in tags}
    return {
        "values": {"frequency": user.import_frequency, "time": str(user.import_time)[:5], "mode": user.import_mode,
                   "watchlistStatus": user.watchlist_import_status, "watchlistTag": str(user.watchlist_import_tag_id) if user.watchlist_import_tag_id in tag_ids else "",
                   "clzWishlistStatus": user.clz_wishlist_status or Status.PLANNING.value, "clzWishlistTag": user.clz_wishlist_tag},
        "statuses": [{"value": value, "label": str(label)} for value, label in Status.choices],
        "tagNames": [tag["name"] for tag in tags],
        "tags": [{"value": "", "label": _("No tag")}] + [{"value": str(tag["id"]), "label": tag["name"]} for tag in tags],
        "fixed": fixed_values, "profile": "clz" if slug == "clz" else "", "fixedFrequency": slug in ONE_TIME_IMPORTS,
        "fixedFrequencyHelp": _("Files are imported once when uploaded; automatic imports are unavailable.") if slug in FILE_ONLY_IMPORTS else "",
        "editable": not user.is_demo, "saveUrl": reverse("save_import_settings"), "csrf": get_token(request), "labels": labels,
    }


def device_login(code, url, interval, expires_at=None):
    """Describe a pending device-code login so the page resumes it after a reload."""
    return {"kind": "device", "userCode": code, "verificationUrl": url, "openUrl": url, "interval": int(interval or 5),
            "expiresAt": expires_at.isoformat() if expires_at else None}


def account_connection(request, *, connected, saved, attention, fields, messages, follow_up, connect_url, disconnect_url,
                       instances=None, description="", summary=None, device=None, link_slug="", link_label=""):
    """Describe an account form without serializing saved URLs or credentials.

    ``instances`` lists connections that can coexist (one row per saved server);
    their addresses are shown as labels and no keys are serialized.
    """
    return {
        "connected": connected, "saved": saved, "attention": attention, "fields": fields, "messages": messages, "followUp": follow_up,
        "connectUrl": connect_url, "disconnectUrl": disconnect_url, "instances": instances, "description": description,
        "summary": summary, "device": device,
        # Providers that sign in with a device code share the app's link flow
        # (ProviderLinkCard) instead of a plain connect form.
        "link": {"label": link_label, **{key: reverse(f"api_provider_connect_{key}", kwargs={"slug": link_slug}) for key in ("start", "poll", "cancel")}}
            if link_slug else None,
        "csrf": get_token(request), "next": request.get_full_path(),
        "labels": {text: _(text) for text in (
            "Connection settings", "Account connection", "Connected", "Not connected", "Needs attention",
            "Connect", "Reconnect", "Disconnect", "Add Instance", "Disconnected", "Connections",
        )},
    }


def directory_page(context, request):
    """Expose only directory presentation and filter state, never account data."""
    return {
        "url": reverse("providers"), "setupUrl": reverse("onboarding_restart"),
        "pinUrl": reverse("pin_settings_provider"), "csrf": get_token(request), "canPin": not request.user.is_demo,
        "icon": file_icon("database"), "searchIcon": file_icon("magnifying-glass"),
        "filterIcon": file_icon("funnel"),
        "filters": {"q": context["query"], "capability": context["capability"], "media": context["media"]},
        "capabilities": [{"value": row["key"], "label": _(row["label"])} for row in context["capability_options"]],
        "media": [{"value": row["key"], "label": _(row["label"])} for row in context["media_options"]],
        "items": [{
            "slug": item["slug"], "title": item["label"], "description": item["card_description"],
            "logo": SOURCES_CONFIG.get(item.get("logo_slug") or item["slug"], {}).get("logo"),
            "url": reverse("provider_detail", args=[item["slug"]]) +
                ("?" + urlencode({"tab": context["capability"]}) if context["capability"] else ""),
            "attention": _(item["state"]["summary"]) if item["state"]["attention"] else "",
            "pinned": item["pinned"],
            "pinLabel": _("Pin %(name)s") % {"name": item["label"]},
            "unpinLabel": _("Unpin %(name)s") % {"name": item["label"]},
            "status": {
                "label": _(item["state"]["connection"]),
                "tone": item["state"]["connection_tone"],
            } if context["capability"] == "connection" else None,
            "openLabel": _("Open %(name)s") % {"name": item["label"]},
        } for item in context["providers"]],
        "labels": {text: _(text) for text in (
            "Run guided setup", "Capabilities", "Media types",
            "Search providers", "Search providers...", "Filter by capability", "Filter by media type",
            "No providers match these filters.", "Could not load providers. Try again.", "Retry",
            "Could not update the pinned provider. Try again.",
        )},
    }


def _schedules(user):
    """Read enabled AniList schedules without exposing their stored OAuth tokens."""
    candidates = PeriodicTask.objects.filter(
        task="Import from AniList", enabled=True, one_off=False,
        kwargs__regex=rf"[\"']user_id[\"']:\s*{user.pk}\s*[,}}]",
    ).select_related("crontab", "interval")
    return [task for task in candidates if helpers.task_kwargs_belong_to_user(task.kwargs, user.pk)]


def _latest_import(user):
    """Include old imports and newly queued tasks, rather than only recent results."""
    run = ImportRun.objects.filter(user=user, source="anilist").only(
        "id", "task_id", "status", "started_at", "finished_at", "created_count", "updated_count",
    ).order_by("-started_at", "-id").first()
    candidates = TaskResult.objects.filter(task_name="Import from AniList",
        task_kwargs__regex=rf"[\"']user_id[\"']:\s*{user.pk}\s*[,}}]",
    ).exclude(
        Q(status=states.PENDING) & Q(date_created__lt=timezone.now() - timedelta(minutes=30)),
    ).only("task_id", "task_kwargs", "status", "date_created").order_by("-date_created", "-id")
    task = next((row for row in candidates.iterator() if helpers.task_kwargs_belong_to_user(row.task_kwargs, user.pk)), None)
    if task and (not run or (task.task_id != run.task_id and task.date_created > run.started_at)):
        return {"status": _status(task.status), "date": user_datetime_format(task.date_created, user)}
    if run:
        return {"status": _status(run.status), "date": user_datetime_format(run.started_at, user)}
    return None


def _status(value):
    """Localize the existing task/run vocabulary at the server boundary."""
    return {
        "SUCCESS": _("Success"), "STARTED": _("Started"), "PENDING": _("Pending"),
        "FAILURE": _("Failed"), "REVOKED": _("Cancelled"), "running": _("Running"),
        "completed": _("Completed"), "failed": _("Failed"), "cancelled": _("Cancelled"),
    }.get(value, value)


def anilist_overview(user):
    """Use resolved credential tiers, enabled schedules and persisted import activity."""
    configured = credentials.is_configured("anilist", user)
    sources = {credentials.source_of("anilist", field.name, user) for field in credentials.REGISTRY["anilist"].fields}
    source = "none"
    if configured:
        source = "personal" if credentials.SOURCE_USER in sources else "instance"
    schedules = list(_schedules(user))
    next_runs = [info["next_run"] for task in schedules if (info := helpers.get_next_run_info(task))]
    return {
        "connection": source,
        "instanceFallback": source == "personal" and bool(sources - {credentials.SOURCE_USER}),
        "scheduleCount": len(schedules),
        "scheduleSummary": ngettext("%(count)s enabled schedule", "%(count)s enabled schedules", len(schedules)) % {"count": len(schedules)},
        "nextImport": user_datetime_format(min(next_runs), user) if next_runs else "",
        "latestImport": _latest_import(user),
    }


def _credential_line(user, slug):
    """Say whose API credentials are in use, or nothing when users cannot manage them."""
    spec = credentials.REGISTRY.get(slug)
    if not spec or spec.bundled_only:
        return ""
    sources = {credentials.source_of(slug, field.name, user) for field in spec.fields if field.required}
    if credentials.SOURCE_USER in sources:
        return _("Personal credentials active")
    return _("Bundled credentials active") if sources == {credentials.SOURCE_DEFAULT} else _("Instance credentials active")


def _connection_card(user, provider, overview, base):
    """Describe the Connection card; a linked account and API credentials are different things."""
    slug = provider["slug"]
    state = provider["state"]
    tooltip = ""
    detail = ""
    if state["account_linkable"]:
        # The card answers "is my account linked?". Credentials only support that
        # and appear as a second line, never as the headline.
        linked = state["account_saved"] and state["connection_tone"] != "warning"
        subtitle = _({
            "Needs attention": "Account needs attention",
            "Awaiting authorization": "Waiting for you to approve",
            "Webhook events received": "Receiving events",
        }.get(state["connection"], "Account linked" if state["account_saved"] else "Account not linked"))
        active = linked or state["connection"] == "Webhook events received"
        tone = "warning" if state["connection_tone"] == "warning" else "info" if active else "neutral"
        if state["credentials_available"]:
            detail = _credential_line(user, slug)
    else:
        active = state["connection_tone"] == "success"
        subtitle = _(state["connection"])
        tone = "warning" if state["connection_tone"] == "warning" else "info" if active else "neutral"
        if state["credentials_available"] and credentials.REGISTRY.get(slug):
            subtitle = _credential_line(user, slug) or subtitle
            sources = {credentials.source_of(slug, field.name, user) for field in credentials.REGISTRY[slug].fields if field.required}
            if credentials.SOURCE_USER in sources and sources - {credentials.SOURCE_USER}:
                tooltip = _("Uses instance fallback for fields without a personal value.")
        if overview is not None:
            active = overview["connection"] != "none" or state["connection"] == "Public API active"
            subtitle = _("Personal credentials active") if overview["connection"] == "personal" else (
                _("Instance credentials active") if overview["connection"] == "instance" else
                _("Public API active") if active else _("No credentials active")
            )
            if not active:
                tooltip = _("Public username imports do not require provider credentials.")
            tone = "warning" if state["connection_tone"] == "warning" else "info" if active else "neutral"
    return {"key": "connection", "title": _("Connection"), "url": f"{base}?tab=connection", "tone": tone,
            "badge": _("Active") if active else _("Inactive"), "subtitle": subtitle, "detail": detail, "tooltip": tooltip}


def overview_cards(user, provider, overview=None):
    """Describe supported tabs once; every provider uses the same card renderer."""
    slug = provider["slug"]
    base = reverse("provider_detail", args=[slug])
    cards = []
    if provider.get("connection"):
        cards.append(_connection_card(user, provider, overview, base))
    latest = None
    if provider.get("import"):
        if overview is not None:
            count, summary, next_run, latest = (overview[key] for key in ("scheduleCount", "scheduleSummary", "nextImport", "latestImport"))
        else:
            sources = activity_sources(slug)
            activity = user.get_import_tasks(sources=sources, result_limit=1, refresh_results=False)
            schedules = [row for row in activity["schedules"] if not row["task"].one_off]
            count = len(schedules)
            summary = ngettext("%(count)s enabled schedule", "%(count)s enabled schedules", count) % {"count": count}
            next_runs = [row["next_run"] for row in schedules if row["next_run"]]
            next_run = user_datetime_format(min(next_runs), user) if next_runs else ""
            run = ImportRun.objects.filter(user=user, source__in=sources).only("status", "started_at").order_by("-started_at", "-pk").first()
            task = activity["results"][0] if activity["results"] else None
            if task and (not run or (task["date"] and task["date"] > run.started_at)):
                latest = {"status": _status(task["status"]), "date": user_datetime_format(task["date"], user)}
            elif run:
                latest = {"status": _status(run.status), "date": user_datetime_format(run.started_at, user)}
            if not count and provider["state"]["capabilities"].get("import") == "Scheduled import enabled":
                count, summary = 1, _("Scheduled import enabled")
        # A file import runs once, but some of these providers can also sync.
        one_time = slug in ONE_TIME_IMPORTS and slug not in FILE_AND_ACCOUNT_IMPORTS
        file_only = slug in FILE_ONLY_IMPORTS and slug not in FILE_AND_ACCOUNT_IMPORTS
        cards.append({"key": "import", "title": _("Automatic import"), "url": f"{base}?tab=import",
                      "tone": "info" if count and not one_time else "neutral",
                      "badge": _("File only") if file_only else _("One-time") if one_time else _("Active") if count else _("Inactive"),
                      "subtitle": _("Not available for file uploads") if file_only else
                          _("Not available for this provider") if one_time else summary if count else _("No automatic imports configured"),
                      "detail": _("Next import") + ": " + next_run if next_run and not one_time else "", "tooltip": ""})
    if provider.get("activity") and provider.get("import"):
        cards.append({"key": "activity", "title": _("Last active import"), "url": f"{base}?tab=activity", "tone": "neutral", "badge": "",
                      "subtitle": latest["status"] if latest else _("No imports yet"), "detail": latest["date"] if latest else "", "tooltip": ""})
    for tab in provider["tabs"]:
        if tab in {"overview", "connection", "import"} or (tab == "activity" and provider.get("import")):
            continue
        if tab == "metadata":
            status = metadata_status(user, provider)
            cards.append({"key": tab, "title": _("Metadata"), "url": f"{base}?tab=metadata",
                          "tone": "info" if status["active"] else "neutral", "badge": _("Active") if status["active"] else _("Inactive"),
                          "subtitle": status["summary"], "detail": "", "tooltip": ""})
        else:
            cards.append({"key": tab, "title": _(tab.title()), "url": f"{base}?tab={tab}", "tone": "neutral", "badge": "",
                          "subtitle": _(provider["state"]["capabilities"].get(tab, "Available")), "detail": "", "tooltip": ""})
    tab_order = {tab: index for index, tab in enumerate(provider["tabs"])}
    cards.sort(key=lambda card: tab_order[card["key"]])
    return cards


def metadata_status(user, provider):
    """Distinguish selected primary sources from supplemental and unused sources."""
    enabled = metadata_resolution.provider_is_enabled(provider["slug"], user)
    if "metadata" in (provider.get("public_access") or {}).get("capabilities", ()):
        enabled = True
    elif provider["slug"] == "screenscraper":
        from app.game_artwork.screenscraper import developer_credentials

        enabled = bool(developer_credentials())
    if provider.get("metadata_role") == "imported":
        return {"active": True, "state": "imported", "summary": _("Metadata for imported items")}
    primary = any(provider["slug"] in {str(source.value) for source in config.get_sources(media) or []}
                  and metadata_resolution.metadata_default_source(user, media) == provider["slug"]
                  for media in provider["media_types"])
    if not enabled:
        return {"active": False, "state": "unconfigured", "summary": _("Instance artwork access is not configured") if provider["slug"] == "screenscraper" else _("Provider credentials required")}
    if primary:
        return {"active": True, "state": "active", "summary": _("Primary metadata source active")}
    if provider.get("metadata_role") == "supplemental":
        return {"active": True, "state": "active", "summary": _("Supplemental metadata active")}
    return {"active": False, "state": "not_selected", "summary": _("Another provider is selected")}


def metadata_contributions(provider, status, sources=()):
    """Describe the outputs Floppy actually consumes, not a provider's full API."""
    outputs = {
        "audiobookshelf": {"details", "covers"},
        "igdb": {"search", "details", "covers", "backgrounds", "gallery", "scores", "trailers"},
        "steamgriddb": {"logos", "backgrounds", "gallery"},
        "thegamesdb": {"logos", "backgrounds", "gallery"},
        "screenscraper": {"logos", "backgrounds", "gallery"},
        "steam": {"logos", "backgrounds"},
        "libretro": {"logos", "backgrounds"},
        "opencritic": {"scores"},
        "backloggd": {"ratings"},
        "trakt": {"ratings", "popularity"},
        "lastfm": {"biographies"},
    }.get(provider["slug"], {"search", "details", "covers"} if provider.get("metadata_role") == "primary" else {"additional"})
    labels = {
        "search": _("Search results"), "details": _("Title details"), "covers": _("Cover images"),
        "logos": _("Title logos"), "backgrounds": _("Background images"),
        "gallery": _("Extra gallery images"), "scores": _("Critic scores"),
        "trailers": _("Trailers"), "additional": _("Additional metadata"),
        "ratings": _("Community ratings"), "popularity": _("Popularity scores"), "biographies": _("Artist biographies"),
    }
    notes = {}
    if provider["slug"] == "steam":
        notes = {key: _("For games linked to Steam") for key in outputs}
    elif provider["slug"] == "screenscraper":
        notes = {key: _("For retro games") for key in outputs}
    elif provider["slug"] == "libretro":
        notes = {"logos": _("For retro games, when a logo is available"), "backgrounds": _("Title screens or screenshots for retro games")}
    shown = outputs | ({"search", "details", "covers", "logos", "backgrounds"} if "game" in provider["media_types"] else set())
    if provider.get("metadata_role") == "imported":
        shown.add("search")
    selected = list(dict.fromkeys(source["currentLabel"] for source in sources if source["currentLabel"]))
    supplied_by = _("From %(providers)s") % {"providers": ", ".join(selected)} if selected else ""
    return [{
        "key": key, "label": label, "note": notes.get(key, ""),
        "status": supplied_by if supplied_by and ((status["state"] == "not_selected" and key in outputs) or
                    (status["state"] == "imported" and key == "search")) else
            _("Not provided") if key not in outputs else _("Active") if status["active"] else
            _("Not selected") if status["state"] == "not_selected" else _("Needs setup"),
        "tone": "neutral" if key not in outputs or status["state"] == "not_selected" else "success" if status["active"] else "warning",
    } for key, label in labels.items() if key in shown]


def metadata_page(user, provider, context):
    """Inline source/default controls; never serialize credentials or proxy values."""
    entries = []
    for entry in context["provider_summary"]:
        media = entry["media_type"]
        existing = entry["existing_count"]
        entries.append({
            "key": media, "title": str(media_type_readable_plural(media)), "current": entry["current_provider"],
            "currentLabel": str(entry["current_label"]), "editable": entry["configurable"] and not user.is_demo,
            "action": reverse("set_media_type_provider", args=[media]) if entry["configurable"] else "",
            "choices": [{"value": row["value"], "label": str(row["label"]), "configured": row["configured"],
                         "connectionUrl": context["metadata_source_connections"].get(row["value"], ""),
                         "imported": provider.get("metadata_role") == "imported" and row["value"] == provider["slug"]} for row in entry["choices"]],
            "animeMode": user.anime_library_mode if media == "anime" else None,
            "animeModes": [{"value": value, "label": str(label)} for value, label in context["anime_library_mode_choices"]],
            "existingCount": existing,
            "moveAction": reverse("convert_tv_library" if media == "tv" else "convert_anime_library") if existing and media in {"tv", "anime"} else "",
        })
    status = metadata_status(user, provider)
    return {
        "status": status, "sources": entries, "contributions": metadata_contributions(provider, status, entries),
        "fieldPreferencesUrl": reverse("api_metadata_preferences") if provider["slug"] in CATALOG_PROVIDERS and not user.is_demo else "",
        "editable": any(entry["editable"] for entry in entries),
        "supplemental": provider.get("metadata_role") == "supplemental",
        "imported": provider.get("metadata_role") == "imported",
        "proxy": {"configured": context["tmdb_proxy_configured"], "action": reverse("update_tmdb_proxy")} if provider["slug"] == "tmdb" and user.is_superuser else None,
    }


def _youtube_send_outstanding(user):
    """Say whether a send is still on its way, so the Activity tab keeps polling."""
    return YouTubeHistoryExport.objects.filter(
        account__user=user, account__send_history=True,
        status__in=(YouTubeHistoryExport.Status.PENDING, YouTubeHistoryExport.Status.SENT),
    ).exists()


def _youtube_send_result(user):
    """Return the one history row for sending to YouTube watch history, or None.

    The send runs every few minutes, so it is one row holding the latest videos
    rather than a row per run.
    """
    account = YouTubeAccount.objects.filter(user=user).first()
    if account is None:
        return None
    recent = list(account.exports.order_by("-updated_at")[:10])
    if not account.send_history and not recent:
        return None
    status = YouTubeHistoryExport.Status
    failed = (status.UNCONFIRMED, status.FAILED)
    totals = dict(account.exports.values_list("status").annotate(Count("pk")).order_by())
    counts = [(sum(totals.get(state, 0) for state in group), label) for group, label in (
        ((status.RECORDED, status.ALREADY_THERE), _("in history")),
        ((status.SENT,), _("checking")),
        ((status.WAITING, status.PENDING), _("waiting")),
        (failed, _("not confirmed")))]
    summary = " · ".join(f"{total} {label}" for total, label in counts if total)
    titles = dict(Item.objects.filter(
        source=Sources.YOUTUBE.value, media_id__in=[row.video_id for row in recent],
    ).values_list("media_id", "title"))
    labels = {
        status.WAITING: _("Watching"), status.PENDING: _("Waiting"),
        status.SENT: _("Checking"), status.RECORDED: _("In history"),
        status.ALREADY_THERE: _("Already there"),
        status.UNCONFIRMED: _("Not confirmed"), status.FAILED: _("Failed"),
    }
    latest = recent[0].updated_at if recent else account.send_since
    return {
        "source": "youtube", "sourceLabel": "YouTube",
        "sourceLogo": SOURCES_CONFIG.get("youtube", {}).get("logo", ""),
        "id": "youtube-send", "title": _("Send plays to YouTube"),
        "status": "", "statusLabel": _("On") if account.send_history else _("Off"),
        "date": user_datetime_format(latest, user) if latest else "",
        "summary": summary or _("Nothing sent yet"), "errors": "",
        "items": [{
            "key": f"{row.video_id}:{row.day}",
            "label": titles.get(row.video_id) or row.video_id,
            "value": labels[row.status],
        } for row in recent],
    }


def import_activity(user, page=1, *, sources=None, activity=None):
    """Serialize existing activity controls with owned rows and bounded history pages.

    ``sources`` limits the page to one provider's import history; None shows every provider.
    """
    all_sources = sources is None
    if activity is None:
        activity = user.get_import_tasks(sources=sources, result_limit=ACTIVITY_PAGE_SIZE + 1,
                                        result_offset=(page - 1) * ACTIVITY_PAGE_SIZE)
    runs_query = ImportRun.objects.filter(user=user)
    if sources is not None:
        runs_query = runs_query.filter(source__in=sources)
    runs = list(runs_query.defer(
        "prepared_state", "terminal_error",
    ).order_by("-started_at", "-id")[:10])
    active = any(row["status"] in {states.PENDING, states.STARTED} for row in activity["results"]) or runs_query.filter(status="running").exists()
    if all_sources and not active:
        # A queued import can sit past the last row of this page.
        waiting = TaskResult.objects.filter(
            Q(task_name__startswith="Import ") | Q(task_name="integrations.tasks.import_goodreads"),
            status__in=[states.PENDING, states.STARTED],
            task_kwargs__regex=rf"[\"']user_id[\"']:\s*{user.pk}\s*[,}}]",
        ).exclude(Q(status=states.PENDING) & Q(date_created__lt=timezone.now() - timedelta(minutes=30)))
        active = any(helpers.task_kwargs_belong_to_user(kwargs, user.pk)
                     for kwargs in waiting.values_list("task_kwargs", flat=True).iterator())
    send = _youtube_send_result(user) if page == 1 and sources and "youtube" in sources else None
    if send and not active:
        active = _youtube_send_outstanding(user)
    return {
        "page": page,
        "hasMore": len(activity["results"]) > ACTIVITY_PAGE_SIZE and page < MAX_ACTIVITY_PAGES,
        "active": active,
        "schedules": [{
            "source": row["source"], "sourceLabel": SOURCES_CONFIG.get(row["source"], {}).get("name", row["source"]),
            "sourceLogo": SOURCES_CONFIG.get(row["source"], {}).get("logo", ""),
            "id": row["task"].pk, "name": row["task"].name, "schedule": _(row["schedule"]),
            "username": row["username"], "mode": _(row["mode"]),
            "lastRun": user_datetime_format(row["last_run"], user),
            "nextRun": user_datetime_format(row["next_run"], user),
            "action": reverse("delete_import_schedule"),
            "editable": row.get("editable", False),
            "edit": ({
                "action": reverse("edit_import_schedule"),
                "frequency": row.get("edit_frequency") or "",
                "time": row.get("edit_time") or "",
            } if row.get("editable") else None),
        } for row in activity["schedules"]],
        "scheduleFrequencies": activity.get("schedule_frequencies", []),
        "results": ([send] if send else []) + [{
            "source": row["source"], "sourceLabel": SOURCES_CONFIG.get(row["source"], {}).get("name", row["source"]),
            "sourceLogo": SOURCES_CONFIG.get(row["source"], {}).get("logo", ""),
            # An automatic Last.fm sync is listed without a task of its own.
            "id": row.get("task_id") or f"{row['source']}-{row['date']:%s}", "status": row["status"], "statusLabel": _status(row["status"]),
            "date": user_datetime_format(row["date"], user),
            "summary": redact_secrets(str(translate_import_summary(row["summary"]) or "")),
            "errors": redact_secrets(str(row["errors"] or "")),
            "current": row.get("progress_current"), "total": row.get("progress_total"),
            "progressLabel": row.get("progress_label"), "percent": row.get("progress_percent"),
            "cancelAction": reverse("cancel_pending_import", args=[row["task_id"]]) if row["status"] == states.PENDING and row.get("task_id") else "",
        } for row in activity["results"][:ACTIVITY_PAGE_SIZE]],
        "runs": [{
            "source": run.source, "sourceLabel": SOURCES_CONFIG.get(run.source, {}).get("name", run.source),
            "sourceLogo": SOURCES_CONFIG.get(run.source, {}).get("logo", ""),
            "id": run.pk, "status": run.status, "statusLabel": _status(run.status),
            "date": user_datetime_format(run.started_at, user), "created": run.created_count,
            "updated": run.updated_count, "skipped": run.skipped_count, "failed": run.failed_count,
            "remaining": run.remaining_estimate,
            "action": reverse("cancel_import_run" if run.status == "running" else "rollback_import_run", args=[run.pk]),
        } for run in runs],
        "cleanup": [{
            "source": row["source"], "sourceLabel": SOURCES_CONFIG.get(row["source"], {}).get("name", row["source"]),
            "sourceLogo": SOURCES_CONFIG.get(row["source"], {}).get("logo", ""),
            "confirm": (_("Permanently delete all %(media)s items imported from this source?") % {"media": row["media_type"]}
                + (" " + _("Artists and albums left with no tracks are removed from your library too.") if row["media_type"] == "music" else "")
                + " " + _("This cannot be undone.")),
            "mediaType": row["media_type"], "mediaLabel": str(media_type_readable(row["media_type"])), "count": row["count"],
            "action": reverse("bulk_delete_by_import_source", args=[row["media_type"], row["source"]]),
        } for row in views._import_source_media_summary(user, sources=sources)],
    }


CREDENTIAL_LABELS = (
    "Provider credentials", "Get a key from {name}", "Get a key", "Instance credentials", "Public API", "Editable", "Read-only",
    "Read-only: explain instance credential access", "Shared by everyone. Blank keeps the fallback.", "(optional)",
    "Environment", "Bundled default", "Stored", "Not set", "Leave a field blank to keep the current fallback.", "Save",
    "Remove stored credentials", "Personal credentials", "Only for you. Avoids shared rate limits.", "Your",
    "Save personal key", "Make this the default provider for", "Close", "Instance credential access",
)
CREDENTIAL_ACCESS_LABELS = (
    "Only superusers can change instance-wide credentials. Values set in the environment are read-only here and take precedence over stored credentials.",
    "You are not a superuser", "Instance-wide keys can only be changed by a superuser. You can still add your own personal key.",
    "Ask an administrator, or promote your own account", "This instance has no superuser yet",
    "Run this on the host running the container:", "Run this where Floppy is installed:",
    "Then sign out and back in. Add --list to see accounts first.",
)


def provider_credentials(request, context):
    """Serialize one provider's credential form; stored values stay server-side."""
    provider = context["metadata_provider"]
    slug = provider["slug"]
    user = request.user

    def fields(rows, personal=False):
        return [{
            "name": field["name"], "label": _(field["label"]), "secret": field["secret"], "required": field["required"],
            "placeholder": _(field["placeholder"]) if field["placeholder"] else "",
            "disabled": False if personal else field["locked"] or not context["can_edit_instance"],
            "environment": field["locked"], "setting": field["setting"],
            "stored": field["has_personal_value"] if personal else field["has_instance_value"],
            "usingDefault": field["using_default"], "fallback": field["has_fallback_value"],
            # The last characters tell the person who may change a key which one is saved.
            "maskedPreview": (field["personal_preview"] if personal else field["preview"])
                if personal or context["can_edit_instance"] else "",
        } for field in rows]

    editable = context["can_edit_instance"] and not provider["locked"]
    can_clear = context["can_edit_instance"] and provider["has_instance_value"]
    model = {
        "slug": slug, "label": provider["label"], "csrf": get_token(request), "next": request.get_full_path(),
        "editable": editable, "canClear": can_clear,
        "getKeyUrl": provider["docs_url"], "setupHint": _(provider["setup_hint"]) if provider["setup_hint"] else "",
        "publicAccess": bool(context.get("public_access")),
        "fields": fields(provider["fields"]),
        "personalFields": fields(provider["personal_fields"], personal=True) if provider["user_scope"] else None,
        "saveUrl": reverse("save_provider_credential", args=[slug]),
        "clearUrl": reverse("clear_provider_credential", args=[slug]),
        "personalUrl": reverse("save_personal_credential", args=[slug]),
        "defaults": [{"mediaType": media, "action": reverse("set_media_type_provider", args=[media]),
                      "label": _("Set as default for %(type)s") % {"type": media_type_readable_plural(media)}}
                     for media in provider["settable_media_types"]],
        "superuser": user.is_superuser, "promoteCommand": context.get("promote_command", ""),
        "hasSuperuser": context.get("instance_has_superuser", True),
        "inContainer": context.get("in_container", False),
        "labels": {text: _(text) for text in CREDENTIAL_LABELS if text != "Remove stored credentials" or can_clear},
    }
    model["labels"].update({text: _(text) for text in CREDENTIAL_ACCESS_LABELS if not editable})
    if not editable and user.is_superuser:
        model["labels"].pop("You are not a superuser", None)
    return model


def _has_plex(user):
    account = getattr(user, "plex_account", None)
    return bool(account and account.plex_token)


def playlist_tags():
    """Describe the Plex playlist preview on the Import tab (web and native)."""
    return {
        "urls": {
            step: reverse(f"plex_playlist_tags_{step}")
            for step in ("targets", "playlists", "preview")
        },
        "labels": {
            "title": _("Tag from Plex playlists"),
            "footer": _("Preview only. Nothing is tagged yet."),
            "start": _("Choose playlists"),
            "server": _("Server"),
            "load": _("Load playlists"),
            "noServers": _("No Plex music library was found."),
            "noPlaylists": _("This server has no audio playlists."),
            "playlists": _("Playlists"),
            "songs": _("Songs: {count}"),
            "preview": _("Preview matches"),
            "checking": _("Reading Plex. This can take a minute."),
            "matched": _("Matched"),
            "unmatched": _("Not in your music"),
            "unclear": _("Unclear, left out"),
            "showMore": _("Show more"),
            "failed": _("Something went wrong. Try again."),
        },
    }


def send_watched(provider):
    """Describe the review-then-send flow; the same model for every provider."""
    prefix = SEND_WATCHED[provider["slug"]]
    name = provider["label"]
    values = {"name": name}
    return {
        "name": name,
        "urls": {
            step: reverse(f"{prefix}_{step}")
            for step in ("targets", "preview", "send", "status")
        },
        "labels": {
            "title": _("Send watched to %(name)s") % values,
            "footer": _(
                "Marks what you watched in Floppy as watched in %(name)s. "
                "Nothing is ever marked unwatched.",
            ) % values,
            "loading": _("Contacting %(name)s") % values,
            "user": _("User"),
            "server": _("Server"),
            "pin": _("PIN"),
            "pinHelp": _("Needed for a Home user who has one."),
            "you": _("you"),
            "review": _("Review changes"),
            "checking": _("Reading %(name)s. A large library can take a minute.") % values,
            "noTargets": _("No users or servers owned by this account were found."),
            "toMark": _("To mark watched"),
            "already": _("Already watched"),
            "ignored": _("Ignored by you"),
            "items": _("Items"),
            "selectAll": _("Select all"),
            "selectNone": _("Select none"),
            "showMore": _("Show more"),
            "floppyTitle": _("In Floppy"),
            "watchDate": _("%(name)s records today as the watch date.") % values,
            "unread": _("Could not read"),
            "leftAlone": _("Left alone"),
            "nothing": _("%(name)s already agrees with Floppy.") % values,
            "send": _("Mark {count} as watched"),
            "confirmTitle": _("Mark as watched?"),
            "confirm": _(
                "Mark {count} items as watched in %(name)s for {user}. "
                "Floppy cannot undo this.",
            ) % values,
            "confirmAction": _("Mark watched"),
            "cancel": _("Cancel"),
            "back": _("Change user or server"),
            "sending": _("Sending {current} of {total}"),
            "leaveHelp": _("You can leave this page. The send carries on."),
            "marked": _("Marked watched"),
            "notSent": _("Not sent"),
            "stale": _("Changed since the check"),
            "again": _("Check again"),
            "retry": _("Try again"),
            "failed": _("Something went wrong. Try again."),
        },
    }


def mal_sync(request, context, *, report_only=False):
    """Describe the MyAnimeList Sync tab for the shared tracker view (web and native)."""
    account = context.get("mal_account")
    connected = bool(account and account.is_connected)
    return {
        "csrf": get_token(request), "next": request.get_full_path(), "reportOnly": report_only,
        "connected": connected, "canSync": bool(connected and account.sync_enabled),
        "error": redact_secrets(account.last_error_message or "") if account and account.connection_broken else "",
        "report": context.get("mal_sync_initial"),
        "manual": context.get("mal_manual_mappings") or [], "ignored": context.get("mal_ignored_mappings") or [],
        # Session routes; the native client reaches the same steps through its API.
        "urls": {
            "status": reverse("mal_full_sync_status"), "preview": reverse("mal_full_sync_preview"),
            "sync": reverse("mal_full_sync"), "retry": reverse("mal_full_sync_retry_failed"),
            "ignore": reverse("mal_mapping_ignore"), "save": reverse("mal_episode_mapping_save"),
            "revert": reverse("mal_episode_mapping_revert"), "search": reverse("mal_mapping_search"),
            "episodes": reverse("mal_mapping_episodes"),
            "connection": reverse("provider_detail", args=["mal"]) + "?tab=connection",
        },
        "labels": {
            "title": _("Last sync"), "never": _("No full sync yet."), "status": _("Status"),
            "sent": _("Sent"), "failed": _("Failed"), "preparing": _("Preparing sync"),
            "progress": _("{current} of {total}"), "retry": _("Retry failed"),
            "review": _("Review and sync"), "reviewHelp": _("Nothing is sent until you confirm."),
            "off": _("Turn sync on to run a full sync."),
            "connect": _("Connect MyAnimeList to use sync."), "openConnection": _("Open Connection"),
            "issues": _("Needs a match"), "noIssues": _("No mapping issues."),
            "season": _("Season {season}"), "wholeSeason": _("Match whole season"),
            "episode": _("Episode {episode}"), "ignore": _("Ignore"),
            "manual": _("Your matches"), "noManual": _("No saved matches."), "revert": _("Undo match"),
            "manualDetail": _("Season {season}, episode {episodes} to MAL {malId}, episode {malEpisodes}"),
            "ignored": _("Ignored anime"), "noIgnored": _("No ignored anime."), "restore": _("Restore"),
            "checking": _("Checking your MyAnimeList list"), "back": _("Back"), "retryCheck": _("Try again"),
            "pull": _("Pull into Floppy"), "push": _("Send to MyAnimeList"),
            "selectAll": _("Select all"), "selectNone": _("Select none"), "showMore": _("Show more"),
            "notOnList": _("Not on your MyAnimeList list yet"),
            "pullInstead": _("Pull from MyAnimeList instead"), "notSet": _("Not set"),
            "openTitle": _("Open {title}"), "nothing": _("Everything is up to date."),
            "confirm": _("Sync {count} titles"), "confirmOne": _("Sync 1 title"),
            "matchTitle": _("Match to MyAnimeList"), "searchLabel": _("Anime title"), "search": _("Search"),
            "noResults": _("No matching titles."),
            "matchSeason": _("{title}, season {season}"),
            "matchEpisode": _("{title}, season {season}, episode {episode}"),
            "firstEpisode": _("First MAL episode"), "malEpisode": _("MAL episode"),
            "sequential": _("Later episodes follow in order."),
            "noEpisodes": _("MyAnimeList lists no episode count for this title."),
            "save": _("Save match"), "slow": _("This is taking too long. Check the background worker."),
            "queued": _("Sync queued."), "failedRequest": _("Something went wrong. Try again."),
        },
    }


def provider_page(request, provider, tab, credential_context=None):
    """Build safe browser props. Saved credential values/previews are never serialized."""
    user = request.user
    base = reverse("provider_detail", args=[provider["slug"]])
    page = {
        "provider": {"label": provider["label"], "description": provider["description"],
                     "logo": SOURCES_CONFIG.get(provider.get("logo_slug") or provider["slug"], {}).get("logo"), "media": provider["media_labels"]},
        "tab": tab,
        "tabs": [{"key": key, "label": _(key.title()), "url": f"{base}?tab={key}"} for key in provider["tabs"]],
        "urls": {key: f"{base}?tab={key}" for key in provider["tabs"]},
        "csrf": get_token(request), "next": request.get_full_path(),
        "labels": _labels(),
    }
    if tab == "sync" and provider["slug"] in SEND_WATCHED:
        page["send"] = send_watched(provider)
    if tab == "import" and provider["slug"] == "plex" and _has_plex(user):
        page["playlistTags"] = playlist_tags()
    if request.GET.get("onboarding"):
        page["onboardingUrl"] = reverse("onboarding_service_setup" if request.GET.get("setup_flow") == "import" else "onboarding_integration_setup")
    if tab == "overview":
        overview = anilist_overview(user) if provider["slug"] == "anilist" else None
        if overview is not None:
            page["overview"] = overview
        page["overviewCards"] = overview_cards(user, provider, overview)
    elif tab == "metadata":
        page["metadata"] = metadata_page(user, provider, credential_context)
        page["labels"].update({text: _(text) for text in (
            "Metadata settings", "Metadata sources", "Provider settings", "Library sources", "Editable", "Read-only", "Active", "Ready", "Not configured",
            "Provider for new titles", "Anime Library", "Save", "Configured", "Not configured", "TMDB Proxy", "Proxy URL",
            "Supplemental metadata", "Library metadata",
            "Each library uses one primary source. Supplemental providers keep their separate roles.",
            "Used for new titles. Existing entries keep their provider until you move them.",
            "This library uses its supported source directly; the default cannot be changed.",
            "Default for new titles", "Imported items", "Available", "Default", "Configure", "Close",
            "Choose where new titles come from. Existing titles keep their original provider.",
            "The default cannot be changed. Imported titles keep their original source.",
            "This provider supplies metadata for its imported items; library defaults apply to new searches.",
            "This provider adds metadata alongside the primary source; it does not replace it.",
            "No additional settings", "Inactive",
            "Existing entries on another provider or format", "Moving preserves history when supported; entries that cannot be moved safely are left unchanged.",
            "Converting rebuilds entries. Moving to MyAnimeList drops per-episode history; unsafe conversions are left unchanged.",
            "Move existing shows", "Convert existing anime", "Route TMDB requests through an HTTP or SOCKS5 proxy. Leave blank and save to remove it.",
        )})
    return page


def _labels():
    """Mark presentation text for translation before it reaches shared components."""
    return {
        "Open Connection": _("Open Connection"),
        "No titles to show yet.": _("No titles to show yet."),
        "Server": _("Server"),
        "Last sync": _("Last sync"),
        "Choose": _("Choose"),
        "Default": _("Default"),
        "Test connection": _("Test connection"),
        "Check the saved server": _("Check the saved server"),
        "Test": _("Test"),
        "The check failed. Try again.": _("The check failed. Try again."),
        "Connect your account to set up tracking.": _("Connect your account to set up tracking."),
        "Sign in with your username and password to manage this.": _("Sign in with your username and password to manage this."),
        "Catalog status": _("Catalog status"),
        "Counting titles…": _("Counting titles…"),
        "Could not count the titles.": _("Could not count the titles."),
        "This import mode is not supported by this provider.": _("This import mode is not supported by this provider."),
        "Saved.": _("Saved."),
        "Could not save these settings.": _("Could not save these settings."),
        "Import queued. Progress appears under Activity.": _("Import queued. Progress appears under Activity."),
        "Uploading": _("Uploading"),
        "View activity": _("View activity"),
        "Could not start the import.": _("Could not start the import."),
        "This account is view-only, so provider settings cannot be changed.": _("This account is view-only, so provider settings cannot be changed."),
        "Jellyfin Webhook Events": _("Jellyfin Webhook Events"),
        "Plex Webhook Filter": _("Plex Webhook Filter"),
        "Plex Watched Changes": _("Plex Watched Changes"),
        "KOReader": _("KOReader"),
        "Seerr Settings": _("Seerr Settings"),
        "Media Server Scrobbles": _("Media Server Scrobbles"),
        "Recurring imports from this schedule will stop.": _("Recurring imports from this schedule will stop."),
        "Edit schedule": _("Edit schedule"),
        "Edit import frequency": _("Edit import frequency"),
        "Frequency": _("Frequency"),
        "Save schedule": _("Save schedule"),
        "Custom schedule": _("Custom schedule"),
        "Actions": _("Actions"),
        "The request failed. Try again.": _("The request failed. Try again."),
        "Are you sure?": _("Are you sure?"),
        "Cancel": _("Cancel"),
        "Permanently delete all items of this media type imported from this source? This cannot be undone.": _("Permanently delete all items of this media type imported from this source? This cannot be undone."),
        "Import details": _("Import details"),
        "Not connected": _("Not connected"),
        "Connected": _("Connected"),
        "Connection": _("Connection"),
        "Automatic import": _("Automatic import"),
        "Last active import": _("Last active import"),
        "Active": _("Active"),
        "Inactive": _("Inactive"),
        "Personal credentials active": _("Personal credentials active"),
        "Instance credentials active": _("Instance credentials active"),
        "No credentials active": _("No credentials active"),
        "Uses instance fallback for fields without a personal value.": _("Uses instance fallback for fields without a personal value."),
        "Public username imports do not require provider credentials.": _("Public username imports do not require provider credentials."),
        "No automatic imports configured": _("No automatic imports configured"),
        "Next import": _("Next import"),
        "No imports yet": _("No imports yet"),
        "Provider credentials": _("Provider credentials"),
        "Get a key from AniList": _("Get a key from AniList"),
        "Instance credentials": _("Instance credentials"),
        "Personal credentials": _("Personal credentials"),
        "Editable": _("Editable"),
        "Read-only": _("Read-only"),
        "Public API": _("Public API"),
        "Read-only: explain instance credential access": _("Read-only: explain instance credential access"),
        "Instance credential access": _("Instance credential access"),
        "Close": _("Close"),
        "Shared by everyone. Blank keeps the fallback.": _("Shared by everyone. Blank keeps the fallback."),
        "Environment": _("Environment"),
        "Stored": _("Stored"),
        "Not set": _("Not set"),
        "Save": _("Save"),
        "Remove stored credentials": _("Remove stored credentials"),
        "Your": _("Your"),
        "Save personal key": _("Save personal key"),
        "Only for you. Avoids shared rate limits.": _("Only for you. Avoids shared rate limits."),
        "Leave a field blank to keep the current fallback.": _("Leave a field blank to keep the current fallback."),
        "Saved: enter a new value to replace": _("Saved: enter a new value to replace"),
        "Only superusers can change instance-wide credentials. Values set in the environment are read-only here and take precedence over stored credentials.": _("Only superusers can change instance-wide credentials. Values set in the environment are read-only here and take precedence over stored credentials."),
        "You are not a superuser": _("You are not a superuser"),
        "Ask an administrator, or promote your own account": _("Ask an administrator, or promote your own account"),
        "This instance has no superuser yet": _("This instance has no superuser yet"),
        "Instance-wide keys can only be changed by a superuser. You can still add your own personal key.": _("Instance-wide keys can only be changed by a superuser. You can still add your own personal key."),
        "Run this on the host running the container:": _("Run this on the host running the container:"),
        "Run this where Floppy is installed:": _("Run this where Floppy is installed:"),
        "Then sign out and back in. Add --list to see accounts first.": _("Then sign out and back in. Add --list to see accounts first."),
        "Import settings": _("Import settings"),
        "Import preferences": _("Import preferences"),
        "Import options": _("Import options"),
        "Import Frequency": _("Import Frequency"),
        "Import Time": _("Import Time"),
        "Import Mode": _("Import Mode"),
        "One Time Import": _("One Time Import"),
        "Every Day": _("Every Day"),
        "Every 2 Days": _("Every 2 Days"),
        "Only Sync New Items": _("Only Sync New Items"),
        "Sync New Items and Overwrite Existing": _("Sync New Items and Overwrite Existing"),
        "Import Watchlist Data Only": _("Import Watchlist Data Only"),
        "Update Collection Metadata Only": _("Update Collection Metadata Only"),
        "Saving…": _("Saving…"),
        "Saved": _("Saved"),
        "Could not save preferences. Try again.": _("Could not save preferences. Try again."),
        "Retry": _("Retry"),
        "Import anime and manga from your AniList profile.": _("Import anime and manga from your AniList profile."),
        "Import private profile (requires authentication)": _("Import private profile (requires authentication)"),
        "Source": _("Source"),
        "Public profile": _("Public profile"),
        "Private profile": _("Private profile"),
        "Public username": _("Public username"),
        "Public AniList username": _("Public AniList username"),
        "Import": _("Import"),
        "Connect with AniList & Import": _("Connect with AniList & Import"),
        "Private imports require provider credentials.": _("Private imports require provider credentials."),
        "Configure Connection": _("Configure Connection"),
        "This import mode is not supported by AniList.": _("This import mode is not supported by AniList."),
        "Continue Guided Setup": _("Continue Guided Setup"),
        "Active Periodic Imports": _("Active Periodic Imports"),
        "Import History": _("Import History"),
        "Recent Import Runs": _("Recent Import Runs"),
        "Counts and undo options for supported imports.": _("Counts and undo options for supported imports."),
        "Imported Media by Source": _("Imported Media by Source"),
        "Loading import activity…": _("Loading import activity…"),
        "Could not load import activity.": _("Could not load import activity."),
        "No periodic imports configured": _("No periodic imports configured"),
        "Showing import activity from the last 7 days.": _("Showing import activity from the last 7 days."),
        "No imports in the last 7 days": _("No imports in the last 7 days"),
        "Username": _("Username"),
        "Mode": _("Mode"),
        "Last Import": _("Last Import"),
        "Next Import": _("Next Import"),
        "Remove schedule": _("Remove schedule"),
        "Show details": _("Show details"),
        "Hide details": _("Hide details"),
        "Show traceback": _("Show traceback"),
        "Hide traceback": _("Hide traceback"),
        "Copy": _("Copy"),
        "Copied!": _("Copied!"),
        "Cancel import": _("Cancel import"),
        "Cancel this import?": _("Cancel this import?"),
        "Undo this import": _("Undo this import"),
        "Remove the items this import created? This cannot be undone.": _("Remove the items this import created? This cannot be undone."),
        "Created": _("Created"),
        "Updated": _("Updated"),
        "Skipped": _("Skipped"),
        "Failed": _("Failed"),
        "Remaining": _("Remaining"),
        "Delete all": _("Delete all"),
        "Previous": _("Previous"),
        "Next": _("Next"),
        "Permanently delete all items of this media type imported from AniList? This cannot be undone.": _("Permanently delete all items of this media type imported from AniList? This cannot be undone."),
        "Permanently delete everything of a media type imported from this source.": _("Permanently delete everything of a media type imported from this source."),
        "Could not copy details.": _("Could not copy details."),
        "Media types": _("Media types"),
        "Provider sections": _("Provider sections"),
    }
