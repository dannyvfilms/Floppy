# Provider-offline resilience

Floppy can stay useful when its server and database are reachable but the
public internet or a metadata provider is not. This contract covers that case:
the server is up, the browser or app can reach it, and provider HTTP fails,
times out or never answers. It does not cover a disconnected client or a
stopped server.

Search, Discover and adding a title Floppy has never stored still need the
provider. The rest of the tracked library is designed to render from data and
caches Floppy already owns.

## Stored metadata

A synced `Item` keeps the fields a library and a detail page need without a
provider call: title variants, synopsis, release date, runtime, genres,
provider rating and rating count, source URL, artwork URL, watch providers,
game lengths, external ids and series/author/studio data.

`Item.metadata_fetched_at` records that a full provider payload was written to
the row. A tracked detail page whose item has that timestamp renders
`app/services/metadata_fallback.py` instead of fetching (the `#931` shortcut).
The fallback also runs when a live fetch raises `ProviderAPIError`, so a
provider outage after tracking still shows the stored title, synopsis, image,
rating and stored seasons/episodes. Cast, crew and studios are not stored as
live payloads; the fallback renders them empty rather than inventing them.

Two details are deliberate:

- A detail page for an item that was never stored (or whose metadata was
  never fetched) still needs the provider. If it cannot fetch, the page reports
  the provider-unavailable error instead of rendering an empty shell.
- A user whose language differs from the stored English text keeps a
  language-keyed provider cache and upgrade path. That read is the exception
  the fallback does not skip; it still degrades to stored text on a provider
  error.

## Artwork

Artwork URLs are stored on the item. With image caching enabled, approved
provider URLs are rewritten to Floppy's image proxy, which keeps a validated
copy under `FLOPPY_DATA_DIR/image-cache`. A cached image is served from disk
without reaching the provider; a miss while the provider is offline returns
not-found, and the browser falls back to the placeholder
(`src/static/js/image-fallback.js`). Audiobookshelf and Plex keep the last good
cover beside the provider cache so their own server being offline no longer
turns every poster into a placeholder.

With image caching disabled, the browser loads the provider URL directly, so
offline artwork depends on the browser cache. Floppy still renders the page.

`LOCAL_ARCHIVE=true` makes artwork ownership-driven instead of access-driven:
tracked covers are fetched in the background and pinned against stale cleanup
and Clear Cache, so a tracked item's poster survives both an unused cache and a
provider outage. It also fills missing stored metadata for tracked Items. See
[local archive](local-archive.md) for the exact tracked scope, retention and
backup contract.

## What works from stored data

- Home, the media lists, custom lists, collection, tags, calendar, History and
  Statistics read the database and their own caches. They do not wait on a
  provider for their first useful render.
- Tracking, progress, rating, history and status writes are local database
  writes. Provider-dependent side effects such as metadata refresh, artwork
  completion or integration sends are queued or deferred.
- A tracked detail page uses the stored fallback described above.

## What still needs a provider

- Search and Discover are remote discovery, by design.
- Adding or opening an item Floppy has never synced needs the provider.
- Manual "sync metadata" is an explicit live read.
- Podcast show pages queue an RSS refresh in the background when the feed is
  stale. The stored episodes stay renderable while it runs or fails.
- The TV season list asks the provider for an accurate episode count. That is
  one bundle read per show, not one per season. A failure is cached for ten
  minutes and the row falls back to Floppy's stored released-episode count, so
  the list still renders.
- The watch-provider "More" panel reads the TMDB catalog only when the user has
  a provider region or pinned providers. Without either, the panel is hidden
  and no catalog request is made.

## Failure limits and recovery

Interactive provider reads run inside
`services.interactive_request_scope()`: the read timeout is capped at ten
seconds, retry sleeps are capped, and a timeout, connection failure or
gateway error marks that provider down for thirty seconds. Later calls in the
same render fail fast instead of each holding a web thread. This is why a
season list with an unreachable provider makes one attempt and falls back for
the rest of the shows.

The watch-provider catalog caches an empty result for five minutes after an
outage so every media-list render does not repeat the same two requests.

Background backfills are separate. They record attempts in
`MetadataBackfillState`, back off exponentially (one hour to one day), give up
after six attempts, and treat provider "this id is wrong" answers as terminal.
A provider coming back is picked up by the next due retry or reconcile pass;
nothing requires a restart. Statistics and History caches are database-backed
and are rebuilt by their normal scheduled tasks when they are stale.

## Regression coverage

- `app.tests.test_surface_benchmarks` loads every page with provider HTTP
  blocked and reports outbound attempts per surface. Home, lists, History,
  Statistics and calendar must stay at zero; library pages must not request a
  catalog the viewer cannot see.
- `app.tests.models.test_season_max_progress` covers the per-show bundle read,
  the failure fallback and the interactive timeout cap.
- `app.tests.providers.test_tmdb_watch_provider_catalog` covers the empty
  catalog fallback, its short failure cache and the interactive timeout cap.
- `app.tests.views.test_media_list` covers the provider filter being hidden,
  and no provider catalog being read, when no region is configured.
