# Floppy tracking client guide

What a third-party client (Kodi, a scrobbler, or a Nuvio client, should Nuvio
ever ship one) needs to implement two-way tracking against Floppy, without
reading Floppy's source.

The runnable half of this document is
`src/api/tests/test_nuvio_conformance.py`. Every numbered step below has a test
there; the assertions are the contract. If this page and that file disagree,
the file is right.

```bash
SECRET=test-only scripts/test.sh api.tests.test_nuvio_conformance
```

## Contract artifacts

| Artifact | Path |
|---|---|
| OpenAPI (verified subset) | `src/api/contracts/openapi.yaml` |
| AsyncAPI (webhook channels) | `src/api/contracts/asyncapi.json` |
| JSON-LD context | `src/api/contracts/context.jsonld` |
| Scope contract | `docs/architecture/api-scopes.md` |

Each operation in the OpenAPI document carries `x-required-scope`, so the scope
to request is published rather than guessed.

## 1. Connect

### Preferred: OAuth device flow

A public client should use Floppy's OAuth device flow instead of asking the
user to copy a long-lived token.

First introduce your app once per Floppy server and keep the returned
`client_id`. The name is shown to the user, who sees it marked "Unverified".
Limit: 10 requests a minute, name up to 60 characters. A registration that no
one ever signed in with is deleted after a day; if the device endpoint answers
`invalid_client`, register again.

```http
POST /oauth/register

client_name=Nuvio on Living Room TV
```

The reply is `201` with `client_id`, `client_name`, `grant_types` and
`token_endpoint_auth_method` (`none`).

Discover the endpoints and supported scopes from:

```
GET /.well-known/oauth-authorization-server
GET /oauth/scopes
```

Request a device code:

```http
POST /oauth/device/authorization

client_id=flp_oauth_...
scope=scrobble:write progress:read progress:write watchlist:read watchlist:write catalog:read sync:read
```

Omitting `scope` requests exactly this tracking preset. A client that also
manages the user's custom lists adds `lists:read` and `lists:write`; the
approval page names both before the user consents.

Show the returned `verification_uri_complete` (or `verification_uri` plus
`user_code`) to the user. Poll the token endpoint no faster than the returned
`interval`:

```http
POST /oauth/token

client_id=flp_oauth_...
grant_type=urn:ietf:params:oauth:grant-type:device_code
device_code=flp_device_...
```

Before approval, the token endpoint returns `authorization_pending`. Polling
too quickly returns `slow_down`. After approval it returns a one-hour bearer
access token and a rotating refresh token.

Refresh with:

```http
POST /oauth/token

client_id=flp_oauth_...
grant_type=refresh_token
refresh_token=flp_refresh_...
```

A successful refresh returns a new access token **and a new refresh token**.
Replace the old refresh token atomically; reusing a rotated token is treated as
possible replay and revokes that rotation family. A refresh request may retain
or narrow its scopes, but cannot broaden the user's original grant.

The user can review and revoke grants under **Settings → Connected
Applications**. A client may also call `POST /oauth/revoke` with its
`client_id` and access or refresh token.

Send the access token as:

```
Authorization: Bearer flp_xxx
```

### Manual-token fallback

For clients that do not implement the device flow, the user can still create a
token in **Settings → Integrations → App tokens**, name it after the device, and
paste it into the client. The secret is shown once.

Manual tokens may be sent as:

```
Authorization: Bearer flp_xxx
Authorization: Token flp_xxx
X-API-Key: flp_xxx
```

The default tracking preset carries exactly what a tracking client needs:

```
scrobble:write  progress:read  progress:write
watchlist:read  watchlist:write  catalog:read  sync:read
```

It cannot reach lists, music, podcasts, imports, exports, user settings, or
metadata writes. Request only the additional permissions your client actually
needs.

For reliable incremental reads, use the bootstrap workflow below. Provider
connections are separate permissions to exchange state with a remote service;
an API client does not need to create one. Existing clients using legacy feeds
can still name a connection to record acknowledgements.

## Reliable synchronization (`contract=2`)

Both manual API keys and OAuth access tokens use this contract. Scoped tokens
need `sync:read`. Authorization alone does not enable recording.

1. Call `POST /api/v1/sync/bootstrap/` with no request body. If it returns
   `409 sync_initializing`, canonical repair is running on the existing default
   worker queue; retry bootstrap after that work completes. This is also how a
   newly created account obtains its first repaired baseline.
2. Save the returned opaque `context`, `generation`, `cursors`, `snapshots`, and
   `feeds`. Use returned URLs rather than assembling or interpreting signed
   contexts. They are relative to the Floppy origin. Continue authenticating
   every request; context is not an authentication token.
3. Read both snapshot URLs into staging. Each response contains `results`,
   `resource`, `cursor`, `has_more`, and `after`. When `has_more` is true, pass
   the opaque `after` value on the next request with the same context and
   resource. `limit` is 1–500, default 100. Pagination follows item IDs, not
   mutable timestamps or offsets. A continuation from one resource or bootstrap
   cannot be used with another.
4. Reconcile the completed snapshots with the client's mirror, including
   removing stale mirror entries absent from the baseline. Then replay each
   returned feed URL from its corresponding bootstrap cursor. Bootstrap captures
   the cursor **before** snapshot traversal. Updates during traversal are
   recovered by replay, including updates to rows already read and new items
   outside the snapshot's item-ID ceiling.
5. Apply each feed page fully before durably saving `next_cursor`. Continue
   while `has_more` is true. Publish the reconciled mirror after catch-up.
   Repeated pages are safe when applied as absolute state assertions; a row
   appearing in both snapshot and replay is not a new play.

Bootstrap returns this shape:

```json
{
  "contract": 2,
  "context": "opaque-signed-context",
  "generation": "per-user-generation-uuid",
  "cursors": {"watched": 42, "progress": 42},
  "feeds": {
    "watched": "/api/v1/sync/changes/?contract=2&context=...&cursor=42",
    "progress": "/api/v1/sync/progress-changes/?contract=2&context=...&cursor=42"
  },
  "snapshots": {
    "watched": "/api/v1/sync/snapshot/?context=...&resource=watched",
    "progress": "/api/v1/sync/snapshot/?context=...&resource=progress"
  }
}
```

Each strict feed retains `results`, `next_cursor`, `has_more`,
`oldest_sequence`, and `newest_sequence`. It adds `high_water`,
`minimum_valid_cursor`, `recording_enabled`, `complete`, and `generation`.
`complete: true` means the event interval through `next_cursor` is complete;
it does not mean the backlog is exhausted when `has_more` is true. An exhausted
page advances to its captured high-water mark, including when empty. Keep
separate cursors for watched and progress even though the allocator is shared.
Gaps between a resource's sequence numbers are normal.

Rows include `item_id`, provider identity, episode coordinates, and absolute
watched or progress values. `item_id` is useful within this Floppy instance;
provider IDs and episode coordinates match against the client's library.
Progress `kind: "delete"` clears a resume position. An unwatched assertion
does not erase play history. All origins are returned: do not assume the
server filters out your own writes. Collection membership and podcast resume
state are not covered by these two reliable feeds.

| Response | Required client action |
|---|---|
| `409 sync_initializing` | Retry bootstrap after canonical repair completes |
| `409 sync_not_initialized` | Bootstrap and obtain context |
| `409 cursor_expired` | Discard staging/cursors and bootstrap again |
| `409 sync_reset_required` | Discard old context and bootstrap again |
| `409 cursor_invalid` | Discard invalid cursor and bootstrap again |
| `400 invalid_context` / `invalid_page` | Correct mixed, damaged, or cross-user context |
| `400 invalid_parameter` / `unsupported_contract` | Correct the request |
| Authentication or scope failure | Reauthorize or obtain `sync:read` |

Ordinary application restarts preserve context and snapshot continuation when
the signing secret remains unchanged. Re-requesting a page, another client's
bootstrap, and credential revocation do not disable durable recording or reset
other clients. A retry may include newly committed events; persist only the
cursor of a page completely applied. No server-side snapshot session is needed.

The strict history window is `WATCH_STATE_CHANGE_RETENTION_DAYS`, default 30
days. A client whose required history has expired must bootstrap again; it
cannot pin history indefinitely. Native provider deliveries retain their
existing permission and delivery rules. Recording stays enabled for the user
after clients disconnect.

After restoring a database backup, administrators must run
`python src/manage.py invalidate_sync_contexts --all-users` before reopening
access. This rotates generations without altering media, credentials, provider
bindings, or recording enablement. A generation stored in a restored backup
cannot detect rollback automatically. See the deployment restore instructions.

Existing feeds without `contract=2` remain legacy interfaces. Their
`recording_enabled` metadata reports the current switch only, and
`complete: false` explicitly provides no completeness guarantee. An empty legacy
HTTP 200 is not proof that a full synchronization is current. Existing provider
connections and clients continue to work; new consumers should use bootstrap.
Umbrella must implement this client workflow separately to benefit from it.

## 2. Initial merge

Floppy merges non-conflicting state and preserves conflicting local values for
review. It never silently overwrites a user's existing library.

For legacy feeds only, start from `cursor=0`. Read `oldest_sequence` and
`newest_sequence` from any feed response to know what the server still holds.

## 3. Playback updates

| Purpose | Call |
|---|---|
| Resume position | `PUT /api/v1/playback/progress/` |
| Playback events | `POST /api/v1/scrobble/` |
| Watched state | `PUT /api/v1/media/{type}/{source}/{id}/watched-state/` |

Progress does not create history. Completion applies to the identified movie or
episode only, and a retry never becomes a rewatch.

### Choosing when playback completes

A stop can carry the client's completion threshold as the optional
`min_progress` query parameter, from 50 to 100 (inclusive):

```http
POST /api/v1/scrobble/?min_progress=95

{"action": "stop", "media_type": "movie", "ids": {"tmdb": "603"},
 "progress_percent": 92}
```

With `min_progress=95`, the stop above stays In Progress and keeps its resume
position; a stop at 95 or higher completes the title. When the parameter is
omitted, Floppy keeps its 90% default and its elapsed-seconds fallback for
clients that send a position without a duration. An explicit `completed`
flag still overrides the threshold. When a threshold is supplied but progress
cannot be calculated (for example a position with no duration), Floppy does
not guess completion from elapsed seconds. A malformed value or one outside
50–100 returns `400`. The threshold is part of the request's idempotency
fingerprint: the same `Idempotency-Key` with a different `min_progress`
returns `409` instead of replaying a different decision.

### When the user marks something watched by hand

Send the same `stop` you send for a finished title, with `"manual": true`
and no position:

```http
POST /api/v1/scrobble/

{"action": "stop", "media_type": "movie", "ids": {"imdb": "tt0133093", "tmdb": "603"},
 "title": "The Matrix", "completed": true, "manual": true,
 "client_event_id": "mark-1b6e..."}
```

| Situation | Result |
|---|---|
| Title Floppy has never seen | Created and Completed, one watch |
| Title planned or in progress | That entry becomes Completed, no second row |
| Title already watched | Nothing changes. It is agreement, not a rewatch |
| Same `client_event_id` again | The first result, no second mutation |
| `stop` without `manual` | A play. A second viewing is a rewatch |

An episode is marked the same way, with `season_number` and `episode_number`.
`manual` must be a boolean (`400` otherwise) and is ignored on `start` and
`pause`. Add `played_at` when the client knows when the user watched it;
otherwise Floppy uses the time of the request.

### When the user unmarks something

Send `action: "unwatch"` with the same media and ids a stop uses:

```http
POST /api/v1/scrobble/

{"action": "unwatch", "media_type": "movie", "ids": {"imdb": "tt0133093", "tmdb": "603"},
 "client_event_id": "unmark-1b6e..."}
```

| Situation | Result |
|---|---|
| Title has exactly one watch | That watch is retracted and its resume point is cleared |
| Movie has several watches and the request carries `played_at` | Only the watch finished at that time (within one second) is retracted |
| Movie has several watches and no `played_at` | Nothing is retracted: Floppy cannot tell which viewing you mean, so every viewing, date, note and score is kept |
| `played_at` matches no watch, or the watch holds several plays | Nothing is retracted |
| Title is already unwatched | Accepted; nothing changes |
| Same `client_event_id` again | The first result, no second mutation |

The response is `{"detail": "accepted", "retracted": true|false}`. `retracted`
is `false` when nothing was changed, including the ambiguous cases above; the
request is still accepted so a retry never fails. A client that marked a movie
watched should send the same `played_at` on its `unwatch` as on the `stop`
that recorded it, so the unmark is exact even after a rewatch. The saved
resume point is cleared only when no watched viewing remains, so unmarking one
viewing never wipes a rewatch in progress.

This is a retraction, not a history wipe. Floppy never matches a viewing by
title and never reverts one it cannot attribute, so a second viewing recorded
elsewhere is not lost. An episode is addressed with `season_number` and
`episode_number` like a stop; with no attribution it drops only the latest play.

**Do not use `PUT .../watched-state/` for this.** It records the watched
state in Floppy's sync ledger only. It adds no library entry, does not turn
a Planning entry into Completed, and does not retract a play.

### Episode resume coordinates

For episode resume writes, send the **series** IDs in `ids`. The season and
episode numbers use a provider's default order. A TMDB-only or TVDB-only series
ID selects that provider's order. With multiple catalog IDs, send
`coordinate_source` as `tmdb` or `tvdb`. A client with an IMDb series ID can
specify the order explicitly. Preserve the returned provider and coordinates
alongside `episode_ids` when saving a local match. Floppy returns the
coordinates of the viewer's existing TVDB or TMDB home. A foreign write to
a custom order or an unverified edition returns HTTP 409.

For example, to save a position supplied by TheTVDB for the Pilot of
*Breaking Bad*, send this body to `PUT /api/v1/playback/progress/`.

```json
{"media_type":"episode","ids":{"tvdb":"81189"},"coordinate_source":"tvdb","season_number":1,"episode_number":1,"position_seconds":120}
```

Floppy translates foreign numbers only after verifying both the series and a
unique episode in each provider's default order. When it cannot do that,
it returns HTTP 409 with `code: "ambiguous_episode"` and preserves the
existing position. A retry may succeed after the missing catalog evidence
arrives. The same check protects a clear, every scrobble stop (including a completed
play with a rating), and an unwatch. A stop can also identify an episode
directly with its TVDB or IMDb episode ID when the provider confirms its
parent and numbering. An older NuvioTV scrobble can identify a series by
IMDb alone. With TMDB as the sole catalog, Floppy uses its series numbering.
With TheTVDB enabled, Floppy verifies both default orders when they can be
resolved. If TMDB has no matching episode mapping and the request contains only
a TVDB identity, Floppy can instead use a unique native TVDB season and episode
observation. Conflicting identities still return HTTP 409, and the native
fallback is not used for requests that also supply TMDB or IMDb identities. An
active episode in the now-playing response and webhook uses the same separate
series and episode ID objects.

### Retry-safe completion for tracked TMDB movies and TV episodes

Use the same authenticated account and `scrobble:write` token to check
`GET /api/v1/scrobble/completions/v1/` and submit the viewing. The movie
query `?tmdb=603` retains the v1 response `{"version":1,"media_type":"movie"}`.

For television, send the series TMDB ID and both coordinates. For example,
`?media_type=episode&tmdb=701&season_number=1&episode_number=2` must return
HTTP 200 with this exact identity:

```json
{"version":1,"media_type":"episode","tmdb":"701","season_number":1,"episode_number":2}
```

The episode must already have a local canonical item in the authenticated
user's tracked season. An older movie-only server can answer a query for a
series with a movie response when their numeric TMDB IDs coincide. Use the
episode endpoint only after the returned type, series, season and episode all
match. SQLite and unknown or alternate episode orders cannot advertise this
capability.

Generate one UUID per viewing and keep its original playback instant with an
explicit UTC offset. Send a different UUID for a genuine rewatch, even when it
follows immediately. Preserve the original account, UUID and complete payload
across retries.

```http
POST /api/v1/scrobble/completions/v1/
Idempotency-Key: <viewing UUID>
Content-Type: application/json

{"media_type":"episode","tmdb":"701","season_number":1,"episode_number":2,
 "played_at":"2026-01-01T20:30:00Z","position_seconds":2400,"duration_seconds":2400}
```

An HTTP 200 acknowledgement contains the UUID, positive play ID, and the
committed instant in UTC. Episode acknowledgements also echo the full episode
identity. Validate the acknowledgement. Within receipt retention, resubmitting
the exact event replays that acknowledgement. Changing the payload under the
same UUID returns HTTP 409. The play and its receipt commit together in
PostgreSQL. A renewed token for the same user can replay that user's receipt.
If a response is lost after a guarded submission, keep retrying within the
receipt horizon using the same guarded event. An account change or an
unverified response requires reconciliation. A subsequent legacy scrobble
could otherwise record the same viewing a second time.

## 4. Offline retries

Send `client_event_id` (or the `Idempotency-Key` header) on every mutation.

| Situation | Result |
|---|---|
| Same id, same payload | The prior result, no second mutation |
| Same id, different payload | `409` with `idempotency_conflict` |
| New id | A new operation |

Receipts are scoped to your connection, so a per-install counter starting at
`1` on a second device is not a collision.

Retention is `INTEGRATION_RECEIPT_RETENTION_DAYS` (default 14). A retry after
that window is treated as a new operation, so back off within it.

**One known deviation:** a replayed response is the same result, but its
`updated_at` is re-encoded to millisecond precision where the original had
microseconds. Compare semantic fields, not bytes.

## 5. Legacy incremental pulls

| Feed | Path |
|---|---|
| Watched state | `GET /api/v1/sync/changes/` |
| Resume progress | `GET /api/v1/sync/progress-changes/` |

Both take `cursor` and `limit`, and both return `results`, `next_cursor`,
`has_more`, `oldest_sequence` and `newest_sequence`. The cursor is exclusive
and is a server sequence, not a timestamp.

Always pass `connection=<origin_key>`. Asking for changes after N is your proof
that you applied everything through N: it records your checkpoint, and it is
what allows Floppy to compact the log. **A client that never names itself pins
the change log open forever.**

Apply a page fully before pulling the next one. Never advance your own cursor
past a page you failed to apply.

Deletes arrive as entries with `kind: "delete"`. Absence from a page is never a
delete.

### Reading Floppy state into a client

A client that shows Floppy's resume positions and watched flags (for example a
"Continue Watching" row) needs three things from each feed row.

| Field | Why a client needs it |
|---|---|
| `media_type`, `media_id`, `source` | Which title. For an episode, `media_id` is the **show's** id |
| `season_number`, `episode_number` | Which episode. `null` for a movie. Without these, two episodes of one show are indistinguishable |
| `ids` | Provider ids (`tmdb`, `imdb`, `tvdb`) to match against the client's own catalogue. An episode carries its show's ids |
| `episode_ids` | Episode rows carry a separate object with verified episode IDs as strings, keyed by provider (`tmdb`, `tvdb`, `imdb`). Missing and conflicting IDs are omitted. |
| `position_seconds`, `duration_seconds`, `completed` | Progress feed only. Absolute seconds, so a client does not have to guess from a percentage |
| `watched`, `play_count`, `watched_at` | Watched-state feed only |
| `origin_key` | Progress feed only. Skip rows whose `origin_key` is your own connection's: they are your echo |

Rules for applying them:

- A progress row with `completed: true` is not a resume position. Show the item
  as watched (or advance to the next episode), never as resumable.
- A progress row with `kind: "delete"` clears the resume position. It does not
  mean the item is unwatched.
- Progress and watched state are separate feeds. Applying a position never
  creates a play, and a watched flag never invents a position.
- On a first connection, read `newest_sequence` from the feed (`0` if it is null), then page the
  snapshot at `GET /api/v1/playback/progress/` (`?completed=false` for resume
  candidates), then pull the feed from the sequence you read first. Rows may
  repeat across the two reads; applying the same row twice is harmless.

## 6. Resets and expired cursors

When a catalog correction changes a saved episode's public IDs, a signed
snapshot or change request using its previous context returns HTTP 409 with
`sync_reset_required`. Bootstrap again and replace the saved snapshot to
remove withdrawn IDs. Other viewers can continue using their existing
contexts when their own episode IDs are unchanged.

The legacy feeds report playback and watch activity. A catalog correction
alone does not advance those cursors. Clients using a legacy feed can refresh
their saved IDs from the current snapshot.

If your cursor falls below what the server retains, you get:

```json
{
  "code": "cursor_expired",
  "detail": "This cursor is older than the retained change log...",
  "oldest_sequence": 4211,
  "newest_sequence": 9020
}
```

with status `409`. Read the current snapshot and resume from there. Floppy
returns this rather than serving the remaining tail, which would look like a
successful catch-up while silently dropping everything in between.

Change-log retention is `WATCH_STATE_CHANGE_RETENTION_DAYS` (default 30).
Native provider checkpoints can retain required watched events physically;
they do not extend the reliable API's advertised retention window.

## 7. Reconciliation and diagnostics

`GET /api/v1/sync/connections/` reports, per connection:

`status`, `directions`, `capabilities`, `unavailable_capabilities`,
`last_reconciled_at`, `last_error_message`, `pending_deliveries`,
`failed_deliveries`, `open_conflicts`, `unresolved_references`, and
`checkpoints` (with `last_sequence` and `behind_by`).

Surface `failed_deliveries` and `behind_by` in your UI. A connection that shows
"connected" while sitting thousands of changes behind is the failure users
actually hit, and no status field shows it.

Conflicts: `GET /api/v1/sync/conflicts/` and
`POST /api/v1/sync/conflicts/{id}/resolve/`. Destructive reconciliation always
requires an explicit user action.

## 8. Disconnect

The user revokes the token in Settings. Revocation and expiry take effect on the
next request.

**Disconnecting never deletes tracking data.** Do not offer "disconnect and
erase" as one action.

## NuvioTV's Floppy tracker

**Status: not released.** Nuvio does not officially support Floppy. This is an
unmerged proposal ([NuvioMedia/NuvioTV#3811](https://github.com/NuvioMedia/NuvioTV/pull/3811))
awaiting maintainer approval ([#2935](https://github.com/NuvioMedia/NuvioTV/issues/2935))
and device testing. Nuvio Mobile has no Floppy client.

The proposed NuvioTV tracker (Settings, Trackers, Floppy) signs in with the
OAuth device flow (the user enters the server address, then confirms a code or
QR on another device) and falls back to pasting an app token. It scrobbles
playback to `POST /api/v1/scrobble/`, sends manual watched and unwatched marks
through the same endpoint, reads saved titles for Sources, Library Source, and
mirrors watched and resume state through the reliable-sync feeds for Sources,
Watch Progress. It checks a connection with `GET /api/v1/sync/connections/`.

NuvioTV only knows how far through a title it is, as a percentage, never in
seconds. So every event carries `progress_percent` (0 to 100). A stop also
carries `min_progress` in the query string for the completion threshold chosen
by the app's watched-threshold setting, with the player's credits marker taking
priority when one is known, plus an explicit `completed` flag computed from the
same threshold for older Floppy servers. Floppy multiplies the percentage by
the title's length (the event's `duration_seconds` if sent, else the runtime it
holds) to get the position, so a seek shows on the Now Playing card at the next
event and a stop leaves a resume point. If it does not know the length, the card
shows the percentage itself. `position_seconds`, when a client has it, always
wins over `progress_percent`.

| NuvioTV event | Sent to Floppy | Result in Floppy |
|---|---|---|
| Playback starts | `start`, `progress_percent` | Now Playing card at that position |
| Playback pauses at 1% or more | `pause`, `progress_percent` | Now Playing card, plus resume point stored and In Progress, never Completed |
| Stop at or above the threshold | `stop?min_progress=N`, `progress_percent`, `completed: true` | Completed, one play, resume point stored |
| Stop from 1% to below the threshold | `stop?min_progress=N`, `progress_percent`, `completed: false` | In Progress, never Completed, resume point stored |
| Stop under 1% | `pause` | Nothing durable (a skim); the Now Playing card expires with the pause timeout |

A `pause` is persisted because a player can exit while paused and never send a
`stop`. It writes exactly what an unfinished stop writes (`completed` is forced
to false, so a pause at 95% is still In Progress), and only when it carries a
position: `progress_percent` of at least 1, or `position_seconds` past the same
skim floor a stop uses. A missing, zero or skim-length offset stays live-card
only. Repeated pauses update one resume point and add no history. A pause never
overwrites the progress of a title whose last stop completed it. A later `stop`
still completes the title as before.

It identifies a title by `imdb`, `tmdb` or `tvdb` as strings, plus `anidb` for
anime. An event with none of them, an episode with no season and episode number,
or an episode numbered by TVDB order is not sent, because Floppy never matches by
title.

The tracker also sends manual **Mark Watched** as the manual stop described in
step 3 and reverses it with the `unwatch` action in the same step. The exact
bodies are in `src/api/tests/test_nuviotv_manual_mark.py` and
`src/api/tests/test_nuviotv_unwatch.py`.

What it does not do: send seconds (it has none), read history or lists back, or send ratings. The Nuvio and Floppy sides of those
are separate changes.

The exact bodies it sends are the fixtures in
`src/api/tests/test_nuviotv_scrobble_contract.py`:

```bash
SECRET=test-only scripts/test.sh api.tests.test_nuviotv_scrobble_contract
```

## Library source (reading saved titles)

NuvioTV lists a provider under Sources, Library Source only if its client can
read the user's saved titles. The server side of that already exists: Floppy's
saved titles are the entries with status Planning, and a client reads them with
the credential it was given.

```
GET /api/v1/media/?status=planning&limit=50&offset=0
GET /api/v1/media/movie/?status=planning
GET /api/v1/media/tv/?status=planning
```

The default tracking token carries `watchlist:read`, so no extra scope is
needed. Each row's `item` has `source`, `media_id` and `media_type`; `item.ids`
adds `imdb` and `tvdb` when Floppy has resolved them. For `source: "tmdb"`,
`media_id` is the TMDB id. Follow `pagination.next` until it is `null`.

What a client should do with what it gets:

- Place only titles whose `source` it can map (`tmdb` for movies and TV).
  Anything else (games, books, music, MAL anime) is a title it cannot place;
  skip it and say so rather than guessing by title.
- Treat it as a full read. There is no change feed for saved titles (the
  `sync/changes` feed carries watched state only), so re-read the list rather
  than expecting deltas.
- Do not merge it with Floppy custom lists or Discover rows. They are separate
  endpoints and separate capabilities.

The read is pinned by `api.tests.test_nuvio_library_source`:

```bash
SECRET=test-only scripts/test.sh api.tests.test_nuvio_library_source
```

The proposed NuvioTV client reads this list for Sources, Library Source. It is
read-only: the server documents no write for saved titles, so the client does
not offer Floppy as a place to add a title.

## Errors

| Status | Meaning | What to do |
|---|---|---|
| `400` | Malformed request | Fix the request; do not retry unchanged |
| `403` | Credential missing, invalid, revoked, expired, **or** lacking the scope | See below |
| `404` | Unknown or unresolvable item | Record as unresolved; do not retry |
| `409` | `idempotency_conflict` or `cursor_expired` | See steps 4 and 6 |

**Known limitation.** Floppy returns `403` for both "your credential is dead"
and "your credential lacks this scope", so status alone cannot tell them apart.
DRF downgrades authentication failures to `403` unless the authenticator sends a
challenge, and Floppy's authentication matrix asserts `403` across every
protected endpoint, so changing it is an API break that has not been made.

Until it is: on a `403`, re-check the credential against a low-scope endpoint
such as `GET /api/v1/sync/connections/`. If that also returns `403`, the
credential is dead and the user should reconnect. If it succeeds, the original
call needed a scope the token does not carry.

## What add-ons cannot do

| Feature | Add-on is enough | Needs native client work |
|---|---|---|
| Browsing Floppy lists and Discover rows | Yes | No |
| Catalog metadata | Yes | No |
| Saved-item sync | No | Yes (read: see Library source) |
| Watched state sync | No | Yes |
| Resume progress sync | No | Yes |
| Reconciliation | No | Yes |

The Stremio-compatible add-on covers the first two through a revocable install
credential. Everything else needs a client that speaks this API.

One direction is the exception. The add-on also declares Stremio's `player` and
`library` resources, so a Stremio client **reports playback into Floppy** —
positions, durations, and watched flags — with no client work at all. The table
above describes the other direction, Floppy's state reaching a client, and that
is still native-client work. A Stremio client therefore writes history and
resume positions without speaking this API, but cannot read them back.

## Compatibility matrices

`server ready` means Floppy's own conformance suite passes. It is not a claim
about any client. A client row becomes `verified` only after that build passed
the suite end to end.

### Nuvio TV — https://github.com/NuvioMedia/NuvioTV

| Floppy revision | Client revision | Result | Date |
|---|---|---|---|
| `efbb545` | dannyvfilms/NuvioTV `13f4bb3` (unmerged fork branch, proposed upstream as NuvioTV#3811) | Scrobble only at this revision; the later tracker adds sign-in, library and progress sources. Client code ran against a live Floppy (connection check, start, early stop, finished stop) and the JVM unit tests pass. Not `verified`: the Android build was not compiled and nothing ran on a device. | 2026-10-01 |

### Nuvio Mobile — https://github.com/NuvioMedia/NuvioMobile

Kotlin Multiplatform. Target the KMP implementation; the former React Native
architecture is not the integration surface. Confirm the architecture at the
revision you test before writing platform guidance.

| Floppy revision | Client revision | Result | Date |
|---|---|---|---|
| — | — | Not yet tested | — |

Both matrices use the same fixtures. A divergent fixture set between the two
targets is a defect in this kit, not a platform difference.

### Permanent titles and relationship corrections

Stored video rows in watched and progress snapshots and change feeds include `floppy_kind`, `floppy_id` and `group_id`. Keep the original Floppy ID as the bookmark. Use the effective group ID for the current viewer's grouping. Existing provider IDs and episode coordinates retain their previous meanings.

A changed relationship invalidates that viewer's signed context. On `sync_reset_required`, bootstrap again and read both snapshots. A legacy client receives current watched and resume rows as ordered upserts with `origin_key` set to `floppy:identity`. Preserve the play count, watch date and resume position in these updates. The correction itself adds no viewing activity. Catalog-only episode ID revisions use the context-reset contract described above.
