# Plex Integration & Import Logic

This document details the logic for importing Plex watch history and handling real-time webhooks. It focuses on how media identity is resolved, how hybrid libraries are handled, and how the system ensures data consistency with other providers (TMDB).

## Core Concepts

### 1. Identity Resolution
The system prioritizes **TMDB IDs** as the canonical source of truth. All Plex entries (history or webhook) must eventually resolve to a valid TMDB ID (`tmdb_id`) to be stored.

**Resolution Priority:**
1.  **Explicit TMDB ID**: Extracted directly from Plex GUIDs (e.g., `tmdb://123`).
2.  **IMDB/TVDB Lookup**: If only IMDB (`tt123`) or TVDB (`789`) IDs are present, the system queries the TMDB `find` API to resolve the corresponding `tmdb_id`.
3.  **Title Search Fallback**:
    -   For TV history entries, Plex item metadata and then show metadata from `grandparentRatingKey`/`grandparentKey` are checked before title search.
    -   If no deterministic IDs are found (or they return 404s), the system performs a search against TMDB using the media title.
    -   **TV Shows**: Uses `grandparentTitle` (series title) or `title` only after the Plex show-level lookup. Match attempts to filter by year if available.
    -   **Movies**: Uses `title` and `year`.

**GUID extraction & conflicts:**
-   If any `tmdb://` GUID exists, we use that TMDB ID regardless of GUID order (this satisfies the "explicit TMDB ID" priority). Otherwise we prefer TVDB (if present) and then IMDB to resolve via TMDB `find`. Conflicting GUIDs of the same type are not reconciled. Very large numeric TMDB GUIDs can be treated as IMDB IDs when no IMDB is present.

**TV `tmdb_id` semantics:**
-   For TV history rows, `tmdb_id` represents the **show** TMDB ID, with season/episode numbers stored separately.
-   If Plex provides episode-level TMDB IDs or non-standard numbering (anime, specials, absolute order), resolution can fall back to title search during metadata lookup; unresolved episodes are skipped.
-   **Episode-number remap order:** when the record's season/episode numbers do not exist on the resolved TMDB show, `_validate_or_remap_episode` tries, in order: (1) the AniBridge v3 episode graph for anime split-numbering (TVDB S4E19 → TMDB S1E85), keyed by the show's TVDB id and accepted only for the already-resolved TMDB show and a target season that actually contains the episode; (2) `tmdb.find` on the episode-level TVDB/IMDB Guid; (3) cumulative spilling from a TVDB-numbered season into TMDB's later split seasons. If none matches, the entry is skipped and counted as `skipped_numbering_mismatch`.

**Title search policy:**
-   Searches use `TMDB_LANG` (default `en`) with no region override and no original-title fallback.
-   When search results include dates and Plex provides a year (`originallyAvailableAt`/`year`), the first result whose `first_air_date`/`release_date` matches that year is used. Otherwise the top result is accepted as a best guess.
-   There is no strict exact-title or uniqueness requirement; if multiple plausible hits remain, the first result wins.

**TMDB 404 handling:**
-   TV metadata lookups that 404 will attempt a title-search remap (and use the remapped TMDB ID if found). Movie metadata 404s are treated as "not found" and the entry is skipped unless a title-search resolved the ID earlier.

**TMDB rate limits & caching:**
-   `find`, `search`, and movie/TV/season metadata are cached via Django cache (default 24h). The importer also keeps in-memory caches per run.
-   Requests go through a shared Redis-backed limiter (~5 req/s). HTTP 429 honors `Retry-After` plus a small buffer and retries; other HTTP errors surface as `ProviderAPIError` and are logged or bubbled up.

### 2. Data Contract & Invariants
Plex history import uses Plex's history endpoint as the canonical event stream. The importer treats TMDB-backed IDs as stable keys for dedupe and overwrite behavior.

**History source & pagination:**
-   Endpoint: `GET {server_uri}/status/sessions/history/all` (not "recently watched"), optionally filtered by `librarySectionID`.
-   Sorted newest-first (`sort=viewedAt:desc`) and paged with `X-Plex-Container-Start`/`X-Plex-Container-Size`. `PLEX_HISTORY_PAGE_SIZE` controls page size; `PLEX_HISTORY_MAX_ITEMS` (0 = no cap) limits how far back we fetch. There is no time windowing, so re-importing overlapping ranges is expected.

**Fields we rely on:**
-   IDs: `Guid`/`guid` entries with TMDB/IMDB/TVDB identifiers are required for deterministic resolution. For TV history, resolve IDs from the history row, fetch `GET {server_uri}/library/metadata/{ratingKey}` when needed, then inspect the Plex show at `grandparentRatingKey`/`grandparentKey` before allowing title search. Movies retain their existing title fallback when a title is available; otherwise the entry is skipped.
-   Titles: `title` or `grandparentTitle` is required for title-search fallback; Plex-only GUIDs without a title are skipped.
-   Timing: `viewedAt` or `lastViewedAt` (epoch seconds) is the authoritative `watched_at`. If missing, we fall back to import time; `viewCount`/`viewOffset` are ignored. Rows missing `viewedAt`/`lastViewedAt` are nondeterministic and can dedupe poorly across runs.
-   TV structure: `parentIndex` (season) and `index` (episode) must be numeric. Missing numbers can cause the entry to be skipped or treated as a movie in show libraries.
-   User mapping: `accountID` or username fields are used to filter per-user history when `plex_usernames` is set.

**Dedupe keys (`watched_at_minute`):**
-   Movies: `(tmdb_id, watched_at_minute)` where `watched_at_minute` is `watched_at` converted to local time and truncated to the minute (floor, not rounding).
-   Episodes: if `plex_rating_key` and `viewed_at_ts` exist, dedupe uses `("plex", plex_rating_key, viewed_at_ts)` (replacing the TMDB tuple); otherwise `("tmdb", tmdb_id, season, episode, watched_at_minute)`.
-   Because we truncate to minute, distinct plays within the same minute will dedupe for movies and for episodes when `plex_rating_key` + `viewed_at_ts` are missing. Dedupe uses local time; DST transitions can cause minute collisions (webhook dedupe uses a separate 5-second rule).

**Overwrite scope:**
-   TMDB-sourced means `Item.source == "tmdb"` (TMDB-backed metadata), regardless of which integration created the row.
-   Overwrite deletes TMDB-sourced items for the user whose `tmdb_id` appears in the current import run. There is no persisted library/server boundary, so the scope is "IDs seen in this import", not "this Plex section."
-   Filtering by `librarySectionID` only changes which IDs are seen in that run; it does not create a durable boundary for future overwrites.
-   Because overwrite is keyed by TMDB IDs, it can remove TMDB-backed items imported from other integrations (Trakt/Simkl/etc.) for the same user. Sources that do not use TMDB IDs are unaffected.

### 3. Import Semantics
The Plex History Importer (`src/integrations/imports/plex.py`) is designed to "replay" Plex history into the application's local database.

-   **Append-Only History**: History rows are treated as completed plays; partial progress is ignored. Re-importing the same window is expected and handled by dedupe (see data contract above).
-   **User Scoping**: Imports are scoped to `user.plex_usernames` (comma-separated). If the list is empty, the importer defaults to the connected account (the Plex account associated with the stored token). If multiple usernames are listed, their history can mix.
-   **Overwrite Mode**: Existing TMDB-backed entries in scope are removed before bulk creation (including TMDB-based entries from other integrations). Sources that do not use TMDB IDs are unaffected.

## Hybrid Library Handling (Movies in TV Libraries)
Plex allows "Anime" or "Documentary" libraries to contain both Movies and TV Shows, but often reports them with conflicting metadata (e.g., a Movie inside a "show" section).

**Logic Flow:**
1.  **Initial Detection**: Entries in a "show" section are initially assumed to be TV.
2.  **Episode Validation**: If the entry lacks `parentIndex` (Season) or `index` (Episode), it is flagged as a potential Movie.
3.  **Type Swap**: The system changes the context to `MediaTypes.MOVIE` and attempts resolution.
4.  **Fallback**:
    -   If the entry fails to resolve as a Movie (e.g., no TMDB match), it may fall back to `_record_episode_entry` if it had some TV-like characteristics.
    -   Conversely, if a standard Episode recording fails (e.g., missing episode number), the system attempts a "Last Ditch" `_record_movie_entry` to catch "Special" episodes that arguably map to Movies (common in Anime).

**Other Plex-specific shapes:**
-   Multi-episode files are not split; only the single `parentIndex`/`index` pair is used, so double-length specials may map to one episode or fall through to the movie fallback.
-   Extras/trailers/clips use unsupported Plex `type` values and are ignored.

## Webhook Processing
Real-time webhooks (`src/integrations/webhooks/plex.py`) share the same ID resolution logic as the importer.

-   **Scrobble vs. Play**: Only `media.scrobble` events (90% completion) count as "watched" history.
-   **User Mapping**: The webhook token selects the Yamtrack user, then the payload `Account.title` must match `user.plex_usernames`. If the username is missing or not allowed, the event is ignored.
-   **User Mapping Caveat**: Webhooks do not map Plex account IDs; if you allow multiple usernames, events can mix.
-   **Deduplication**: Episode scrobbles within 5 seconds of the last recorded play are treated as duplicates. Movies update an existing in-progress entry or create a new completed entry; there is no minute-based dedupe for webhooks.
-   **Dedupe Intent**: Webhook dedupe is tuned for bursty duplicate deliveries; import dedupe is tuned for replaying long history pages, so the rules intentionally differ.
-   **Reliability**: Webhooks are best-effort with no ordering guarantees. If a scrobble is missed, rerun the Plex history import (manual or scheduled) to reconcile gaps.
-   **Metadata**: Webhooks fetch TMDB metadata inline (cached); there is no separate refresh queue.
-   **Ratings (`media.rate`)**: Movie ratings update the movie instance; episode and show ratings update the show-level TV rating; season ratings update the matching Season rating. A `-1.0` rating clears the stored score. Show and season payloads are mapped only on the rating path — other events keep ignoring them.

### Shared webhook routing

A Plex webhook owner can share the existing tokenized webhook endpoint with other Floppy users from **Settings → Integrations**. Each share stores one or more comma-separated Plex usernames for the recipient and an owner-selected library allow-list. Shares are disabled until the recipient explicitly enables them.

The webhook URL and Plex token remain owned by the sharing user. Incoming events are matched to enabled shares when the Plex username matches any configured username, then processed into the recipient's history and playback state. Plex API lookups and collection metadata use the owner's Plex account, so recipients do not need to connect Plex separately. Share IDs, rather than Plex tokens, are passed to Celery; the worker reloads the share and rechecks that it is still enabled before processing.

## Sending watched to Plex

**Settings → Providers → Plex → Sync** marks Floppy-watched movies and episodes as watched for one Plex user (`src/integrations/plex_watched_push.py`, JSON views in `plex_push_views.py`). It is manual on purpose and does not go through the delivery engine: nothing reaches Plex without a person confirming a previewed list. The interface is the shared `frontend/providers/ProviderSendView.jsx`: another provider gets the same flow by adding a row to `users.provider_catalog.SEND_WATCHED` and serving the same four JSON routes (the app reaches them at `/api/v1/providers/<slug>/send/<step>/`).

-   **Who**: the account owner or a Plex Home user, on a server the account owns. A Home user's token comes from `switch_home_user` (with their PIN when protected), lives for one request and is never stored. Friends a server is shared with are out of scope.
-   **What**: watched only. Nothing is ever marked unwatched, and items already watched in Plex are skipped.
-   **Matching**: saved Plex match decisions (`ExternalReference`) first, so corrections, ignores and episode mappings hold; otherwise an exact TMDB/TVDB/IMDB id, plus the show id and season/episode numbers for episodes. Anime-bucket and custom-order episodes need an episode-level decision. Numbers-only episode matches whose titles disagree are flagged and start unticked.
-   **Send**: rebuilds the plan and writes only ticked rows it still contains, reads each item right before writing (`/:/scrobble` adds a play every call), reads it back afterwards, reads an item that this per-item read calls watched once more after the main pass (Plex was seen answering "watched" for items its listing and the next run showed unwatched) and sends it only if Plex then says unwatched, and stops on the first Plex error. It runs as the `Send watched to Plex` Celery task (`integrations/tasks/_plex_push.py`), outside the web request's timeout; on a tier with a soft time limit a send that reaches it stops, keeps what it sent, and says to check again for the rest; the view opens the session first to refuse a wrong PIN, hands the PIN over through the cache (never the task's stored arguments), and the page polls `plex_push_status` for progress and the result. The ticked rows post as one `writes` field so a large selection stays under `DATA_UPLOAD_MAX_NUMBER_FIELDS`.
-   **One at a time**: a per-user lock covers a check or send. The send view stores a token in it and passes it to the task, which runs only while the lock still holds that token and releases only its own. A send still queued when the lock lapses (`LOCK_SECONDS`) never runs, and the page reports it stopped instead of polling forever.
-   **Watch date**: Plex records the send time, not the Floppy date. The preview says so.
-   **Echo**: every send is recorded in `PlexWatchedPush` before the write. The history importer skips a history row on the same server and rating key within `PUSH_ECHO_WINDOW` of a push (`skipped_floppy_push`), in every import mode, so a push never comes back as a second play. The match ignores which Plex user played, so a real play by another imported account on the same item inside the window is skipped too; telling them apart needs the Plex account id stored on the push.

## Watchlist push (detail page)

Floppy can put a catalog title onto the connected Plex account's watchlist
(`integrations/plex_watchlist_push.py`, served by
`/api/v1/media/<type>/<source>/<id>/plex-watchlist/` and shown in the Plex
section of the detail page's Request panel, web and app). This is the write
direction of `PlexAccount`; the inbound mirror stays in
`integrations/plex_watchlist.py`.

-   **The watchlist is keyed by cloud identity.** Plex's watchlist actions
    (`PUT https://discover.provider.plex.tv/actions/addToWatchlist|removeFromWatchlist`)
    take the Discover rating key, which is the last segment of the item's
    `plex://` GUID — never a server library rating key. A title the user's
    servers do not own can still be watchlisted, which is what tools like
    watchlistarr downstream into Sonarr/Radarr rely on.
-   **Resolution order is deterministic and cheapest-first:** a
    `plex_cloud_key` cached in `Item.provider_external_ids` → the `plex_guid`
    Floppy already recorded (on the item, or in the inbound watchlist ledger
    `PlexWatchlistSyncItem`) → the copy's Plex server metadata, using the
    `CollectionEntry.plex_rating_key`/`plex_uri` the Players link already
    cached (one local request, no catalog search) → a route-level cache →
    a Discover title search (plus a `"<title> <year>"` variant, because a
    common title can push the right row past the first page) → per-candidate
    metadata (`/library/metadata/<ratingKey>`), accepted only when the
    candidate carries one of the same external ids (`imdb://`, `tmdb://`,
    `tvdb://`). Search rows themselves usually carry only a `plex://` guid,
    which is why identity is confirmed against the detail payload before any
    write. No name-only guessing: a wrong match writes to the user's real Plex
    account. The one exception is a catalog that returns no external ids at
    all, where a single exact title-and-year row is accepted.
-   **Titles on the server and titles already synced skip the catalog.** A
    library copy's server metadata carries the same `plex://` GUID, so a title
    Floppy already knows about never pays for a search; the watchlist ledger
    does the same for imported watchlist titles.
-   **A year disagreement alone does not disqualify a title.** Plex and TMDB
    often date a show by different episodes (e.g. a 2017 pilot vs a 2019
    series premiere); if the external ids agree, the title is the same title.
-   **Untracked Discover titles work too.** A detail page opened from Discover
    may have no `Item` row at all. The lookup then builds the same identity from
    cached TMDB metadata (title, release year, `provider_external_ids`) instead
    of creating a half-populated row; strict external-id matching is identical
    for tracked and untracked titles. With no row to hold the key, the resolved
    cloud key goes into a route cache keyed by source/type/id (shared across
    users, since it is title identity), so repeat page loads and panel opens do
    not re-search. A definitive no-match is cached for 6 hours; transient Plex
    errors are not cached, so one outage cannot hide the link for everyone.
-   **The cached key is self-healing.** Provider syncs may rewrite
    `provider_external_ids` wholesale; a missing key simply re-resolves, so
    the cache is an optimization, not a source of truth.
-   **Season and anime routes resolve to the show row** (Plex watchlists
    shows as a whole); only TMDB-sourced movies, shows and anime offer it,
    matching Seerr's ground rule. A MAL-sourced anime route
    resolves through Floppy's MAL->TMDB anime identity (the same mapping the
    metadata overlay uses), with a strict, unique-exact TMDB title match as
    the fallback when the pinned mapping has no entry; ambiguity refuses
    rather than guesses. The MAL row keeps the resolved cloud key, so the
    chip renders inline from then on.
-   **The panel links to the title, not the watchlist.** "Open in Plex"
    uses Plex Web's Discover deep link
    (`#!/provider/tv.plex.provider.discover/details?key=%2Flibrary%2Fmetadata%2F<ratingKey>`),
    built from the same cloud key the toggle uses.
-   **The links menu can show two "Plex" chips, and they are different
    places.** "External links → Plex" is the public catalog page and exists for
    any title Plex can identify. "Players → Plex" plays the copy on the
    viewer's own server and exists only when that server has it. The section
    heading is what tells them apart. Because the cloud key is not in provider
    metadata, the catalog chip is resolved after paint by the `plex_extras`
    fragment (the same pattern as the Rotten Tomatoes extras) and swapped out of
    band; the fragment is skipped once the key is cached, and the page render
    only reads caches. The app has no deferred fragment, so it shows the catalog
    chip once the key has been cached (a web visit, or opening Request).
-   **The catalog chip is public.** `plex_extras` is not login-gated and the
    catalog search needs no token. Public pages (`?public_view=1` or logged out)
    render the links menu and none of the account-only controls. The watchlist
    needs a connected Plex account with a token; the API answers 404 without one.
-   **404 on userState is a normal answer** meaning "not watchlisted"; the
    panel reads state from the account on every open and re-reads it after a
    toggle so Plex, not the click, decides what the button says next.

## Troubleshooting & logging

### Common Log Messages

-   **`Skipping Plex entry without external IDs`**: The entry had no GUIDs (plex:// only) and failed title search fallback. Use "Fix Match" in Plex to assign a valid agent match.
-   **`Plex TMDB ID ... not found; trying title search`**: The ID provided by Plex (likely from an old cache) 404'd on TMDB. The system automatically attempted a title search to fix it.
-   **`Resolved ... via title search`**: Success message indicating the fallback mechanism worked.

### Debugging
If imports are skipping unexpectedly:
1.  Check `summary_counts` in the import result.
2.  Enable `DEBUG` logging for `integrations.imports.plex` and `app.providers.services`.
3.  Verify if the item on Plex has a "Match" (Agent) assigned. Unmatched items often lack the metadata needed for resolution.
