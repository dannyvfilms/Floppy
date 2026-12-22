# Floppy MCP Server

An MCP (Model Context Protocol) server that wraps the Floppy REST API
(`src/api/`) so AI agents (Claude Code, Claude Desktop, etc.) can search,
track, and manage a user's Floppy library — with the same level of
access as the web UI.

Rather than exposing every REST route 1:1, this server groups them into 25
agent-shaped tools (`search_media`, `track_media`, `manage_list`, ...) so an
agent's tool list stays legible and each call maps to a coherent user
intent.

## Setup

The Docker image bundles this package, so if you're running Floppy via
Docker there's nothing to install — see "Running (Docker)" below. For a
source/non-Docker install:

```bash
cd /path/to/Floppy
uv sync --locked
```

Configure the server with two environment variables:

- `FLOPPY_URL` — the Floppy origin plus any configured base prefix. The client
  appends `/api/v1/`. Use `https://floppy.example.com` for a root install or
  `https://floppy.example.com/floppy` for a `/floppy` prefix. Do not include
  `/api/v1`. The URL must use HTTP or HTTPS, include a host, and have no query
  or fragment. A trailing slash is optional.
- `FLOPPY_TOKEN` — the user's `API Token`, found under
  Settings → Integrations in the web UI. It grants full authenticated API
  access and also authenticates webhooks and iCal. Never put it in commits,
  logs, screenshots, or shared shell history. If it is exposed, regenerate it
  in Settings → Integrations. Sent as an `X-API-Key` header.
- `FLOPPY_MCP_ALLOWED_HOSTS` — optional comma-separated HTTP Host authorities
  accepted by Streamable HTTP host validation. Behind a reverse proxy, the
  server's DNS-rebinding protection can reject an unlisted incoming Host with
  HTTP 421. Allow the MCP endpoint's public authority here; this is distinct
  from `FLOPPY_URL`, which points to the Floppy API.
  Include a non-standard port when the proxy sends one, for example
  `mcp.example.com,mcp.example.com:8443`.
  When unset, the SDK keeps its loopback-only defaults (`127.0.0.1`,
  `localhost`, `::1` with any port). This only configures Host validation; it
  does not authenticate clients or configure TLS. Stdio users can leave it
  unset.
- `FLOPPY_MCP_ALLOWED_ORIGINS` — optional comma-separated browser Origins
  accepted by the same validation. Leave it unset for non-browser MCP clients.

The Floppy host also publishes these API references:

- `/api/docs/` — offline, read-only API index.
- `/api/openapi.yaml` — reviewed, committed 41-operation subset for supported integrations and MCP.
- `/api/schema/` — full dynamic diagnostic schema.

## Running (Docker)

The image ships `floppy_mcp` and already sets `FLOPPY_URL` internally, so
`docker exec` into the running container always runs the MCP server version
that shipped with that image — no separate install or update step, and no
drift between the app and the tool code:

```bash
claude mcp add floppy \
  --env FLOPPY_TOKEN="$FLOPPY_TOKEN" \
  -- docker exec -i -e FLOPPY_TOKEN floppy python -m floppy_mcp.server
```

(`floppy` is the container name from `docker-compose.yml` — adjust if you
renamed it.)

## Running (source install)

Stdio transport (for Claude Code / Claude Desktop):

Set both variables before starting the server. `FLOPPY_URL` is the instance
origin (or base prefix), not an `/api/v1` URL.

```bash
FLOPPY_URL=https://floppy.example.com \
FLOPPY_TOKEN='replace-with-your-api-token' \
uv run --no-sync python -m floppy_mcp.server
```

Register a root install with Claude Code as shown below. For an instance under
the `/floppy` prefix, set `FLOPPY_URL=https://floppy.example.com/floppy` instead.

```bash
claude mcp add floppy \
  --env FLOPPY_URL=https://floppy.example.com \
  --env FLOPPY_TOKEN="$FLOPPY_TOKEN" \
  -- uv run --directory /path/to/Floppy --no-sync python -m floppy_mcp.server
```

The source workspace is installed from the shared root lock, so changes under
`mcp_server/` are available without a separate package install. Run
`uv sync --locked` again when dependency metadata or `uv.lock` changes. The
Docker exec path above stays current automatically.

For streamable-HTTP transport instead of stdio, use the HTTP entry point or
the ASGI app factory (both apply `FLOPPY_MCP_ALLOWED_HOSTS`):

```bash
FLOPPY_URL=https://floppy.example.com \
FLOPPY_TOKEN='replace-with-your-api-token' \
FLOPPY_MCP_ALLOWED_HOSTS=mcp.example.com \
uv run --no-sync floppy-mcp-http
```

or run it under an ASGI server:

```bash
uv run --no-sync uvicorn floppy_mcp.server:create_app --factory --host 0.0.0.0 --port 8001
```

The MCP endpoint is served at `/mcp`. Host validation is not authentication
or TLS: do not expose a server holding a user's API token to untrusted clients
just because its Host is allowed.

For the authenticated hosted endpoint instead of a token-from-the-environment
server, run the bundled hosted app:

```bash
FLOPPY_MCP_HOSTED=true \
FLOPPY_MCP_API_URL=http://127.0.0.1:8000 \
uv run --no-sync uvicorn floppy_mcp.hosted:app --host 127.0.0.1 --port 9000
```

## Hosted HTTP endpoint

Set `FLOPPY_MCP_HTTP_ENABLED=true` on a Docker install to start the supervised
MCP process and expose one stable endpoint at the existing Floppy origin:

```
https://floppy.example.com/mcp
```

The endpoint is off by default so small hosts do not pay for an idle process.
Point an HTTP MCP client at that URL and send the connecting user's app token
as `Authorization: Bearer <token>`. Create the token under
Settings → Access & Tokens → App tokens with only the scopes that client needs
(for example `catalog:read` and `media:write`; list access can be bound to
specific lists). A read-only token cannot write, and revocation in Access &
Tokens rejects the next request immediately.

Hosted mode is **manual bearer-token authentication**, not a hosted OAuth
authorization server. It does not advertise OAuth discovery or accept OAuth
tokens issued by another service. The container sets `FLOPPY_MCP_API_URL` to
its own loopback origin, so tool calls and credential validation stay inside
the same trusted Floppy service even when `FLOPPY_URL` names the public site.
The process never falls back to `FLOPPY_TOKEN`; each request carries only the
caller's token, and Streamable HTTP sessions are stateless.

Behind the container's Nginx, set `FLOPPY_MCP_ALLOWED_HOSTS` to the public
authority the client sends (including a non-standard port if the proxy keeps
it), for example `floppy.example.com`. The bundled proxy disables buffering and
keeps the streaming route open, and an unauthenticated or disabled `/mcp`
returns a JSON 401 or 404 rather than a login redirect. Serve the proxy over
HTTPS; the container's listener is loopback-only.

## Agent Skill

The server ships one first-party skill, `floppy-history`, for carefully
reconstructing historical plays (especially games) without guessing editions,
inventing dates or duplicating an existing play. Its instructions live in
`floppy_mcp/skills/floppy-history/SKILL.md` and are served at
`skill://floppy-history/SKILL.md`.

There are two ways to get it, and neither changes the normal tool list:

- **Skills extension (SEP-2640).** A client that supports
  `io.modelcontextprotocol/skills` sees the extension in the server
  capabilities and can call `skills/list` and `skills/get`. The manifest gives
  the skill's `SKILL.md` URI with its SHA-256 digest and byte size; the file
  itself is read with ordinary `resources/read`. Clients that do not implement
  the extension ignore it and keep using the tools.
- **Manual fallback.** Any client, or a person, can read the same packaged
  `SKILL.md` from the source tree or the Docker image
  (`/floppy/mcp_server/floppy_mcp/skills/floppy-history/SKILL.md`) and install
  it as a local Agent Skill. Pair manual copies with a release tag rather than
  a moving checkout.

Discovery is progressive: the skill is not injected into the tool list or the
default conversation. A host decides when to fetch it. The skill only names
delivered tools such as `resolve_game`, `get_media_state` and `track_media`,
and tells an agent to fall back or stop when an older instance lacks them.

## Tools

| Tool | Purpose |
|---|---|
| `search_media` | Provider search for new media to track; omit `source` to use the user's preferred provider, paginate with `limit`/`offset` |
| `resolve_game` | Title + optional platform/year to an exact `source`/`media_id`, or explicit candidates |
| `search_tracked_media` | Search the user's own library by title |
| `get_discover` | Personalized Discover recommendation rows |
| `get_home` | Home-page rows (continue watching, etc.) |
| `get_media` | Detail for one tracked item / season / episode |
| `get_media_state` | `resolved` / `tracked` / `consumptions` for one item; untracked is a 200, `MEDIA_NOT_FOUND` / `PROVIDER_UNAVAILABLE` are typed errors |
| `list_tracked_media` | List the library, filtered by type/status |
| `track_media` | Start or update tracking (status/score/progress/dates) |
| `manage_consumption_batch` | Plan, execute or read a batch of historical consumptions |
| `untrack_media` | Remove a tracked item (or season/episode) |
| `update_progress` | Increase/decrease progress by one unit |
| `manage_rewatch` | Read a show/season rewatch run, or start/stop/cancel it by `run_key` |
| `log_episode_play` | Record a TV episode watch |
| `log_song_play` | Record a music listen |
| `log_podcast_play` | Record a podcast episode play |
| `list_custom_lists` | List the user's custom lists |
| `manage_list` | Create/rename/delete lists; add/remove tracked items |
| `manage_tags` | Create/rename/delete tags; tag/untag items |
| `get_history` | Day-grouped consumption timeline |
| `get_statistics` | Full statistics dashboard for a date range, optionally one `media_type` |
| `run_import` | Queue a one-off library import (mal/anilist/kitsu/steam) |
| `get_task_status` | Poll a background task (import, bulk play, sync, ...) |
| `manage_settings` | Read/update user preferences |

### Notes on tool contracts

- `manage_settings` accepts `{"action": "get"}` to read preferences. To update
  them, pass a `fields` object, for example
  `{"action": "update", "fields": {"rating_scale": "0-10"}}`.
  Preference names belong inside `fields`, not alongside `action`.

- `track_media` reads the title before writing. When completing an already
  tracked title, it targets the returned `Planning`/`In progress` consumption
  with the exact history PATCH route, so automatic completion does not leave a
  stale planning row. Set `new_play=true` to append a separate play; an
  untracked title is created with POST. The underlying generic POST remains an
  append operation and defaults an omitted status to `Planning`.

- **`track_media` results are auditable.** Every success keeps the API body and
  adds `operation`: `outcome` (`created`, `appended`, `updated`, `skipped`),
  `identity`, `consumption_id`, `applied` (status, progress, `progress_unit`,
  dates as returned) and `verify` (the per-item history path to read it back).
  `mode` is `auto` (default), `new_play` (same as `new_play=true`) or `update`
  (never creates). Dates are ISO 8601, validated before any request, and stored
  as given, so historical game plays stay historical. For games `progress` is
  minutes for that one consumption, not the game total.
  Failures add `error_kind` (`invalid_input`, `not_found`, `conflict`, `busy`,
  `unreachable`, `backend_error`, `unknown_write_outcome`) and `write_state`
  (`not_applied` or `uncertain`) beside the original `detail`. A timeout, 499,
  502 or 504 on a write is `uncertain`: it may have committed, and the tool never
  retries by itself. To retry a historical play safely, resend it with
  `skip_if_duplicate=true` and `start_date`/`end_date`; it skips the POST when
  the item's consumptions already include one with the same dates, progress and
  status. That is a read-then-write check, not a server lock, so two concurrent
  identical requests can still both write.
  For retry protection that does not depend on re-reading history, pass
  `idempotency_key` with `mode: "new_play"`: it is sent as the
  `Idempotency-Key` header on the create, and repeating the same key and
  arguments (for 24 hours) replays the first success (`outcome: "skipped"`,
  `reason` "replayed") instead of appending another play. The same key with
  different arguments is refused (`IDEMPOTENCY_KEY_REUSED`). A key is
  append-only, so `auto`/`update` with a key is refused before writing; use
  one key per intended play, such as `"zelda-botw-2019-03-07"`.

  The replay receipt is kept in the server cache, separately from the database
  write. It protects an ordinary retry, but a cache flush/restart, or a crash
  after the write commits but before the receipt is stored, can still allow a
  duplicate. Treat it as strong retry protection, not an absolute guarantee:
  after an uncertain outcome, read the item's history before retrying.

  Logging a historical game play, safe to retry after a timeout:

  ```json
  {"media_type": "game", "source": "igdb", "media_id": "7346",
   "status": "Completed", "progress": 1800,
   "start_date": "2019-03-01", "end_date": "2019-03-07",
   "mode": "new_play", "idempotency_key": "botw-2019-03-07"}
  ```

  `progress` is the 1800 minutes of this session, not the game total. If the
  call times out (`unknown_write_outcome`), send the identical call again.

- **`manage_consumption_batch`** plans by default and writes only with
  `action="execute"` plus an `operation_id`; `action="status"` reads durable
  per-item receipts. Resolve each title with `resolve_game` first. Resubmit the
  same `operation_id` and `client_ref` set to finish unfinished items; a changed
  payload or item set is refused. A server without the batch route returns
  `error_kind: "unsupported"`.

  Backfill two historical games after resolving their ids:

  ```json
  {"tool": "manage_consumption_batch", "action": "plan", "items": [
    {"client_ref": "zelda", "media_type": "game", "source": "igdb",
     "media_id": "7346", "status": "Completed", "progress": 1800,
     "start_date": "2019-03-01", "end_date": "2019-03-07"},
    {"client_ref": "mario", "media_type": "game", "source": "igdb",
     "media_id": "1051", "status": "Completed", "progress": 600,
     "start_date": "2010-03-01", "end_date": "2010-03-20"}
  ]}
  ```

  Inspect the per-item results, then send the same `items` with
  `"action": "execute"` and an `"operation_id"`.

- **`status`** on `track_media` accepts the display names Floppy uses in
  the UI (`"Planning"`, `"In progress"`, `"Paused"`, `"Completed"`,
  `"Dropped"`); the tool translates them to the API's numeric wire format
  internally.
- **`manage_list`**'s `add_item`/`remove_item` actions operate on already
  *tracked* media (`media_type`/`source`/`media_id`), not on raw list-row
  ids — track the item first with `track_media` if it isn't tracked yet.
- Tools return structured errors instead of raising. API errors include
  `{"error": true, "status_code": ..., "detail": ...}`. Invalid configuration
  and network failures return `{"error": true, "detail": ...}`.
- **Known upstream quirk**: `GET` on a `source=manual` media item that
  doesn't exist returns HTTP 500 instead of 404 (the generic media-detail
  view can't distinguish "not found" from other metadata-provider errors
  for sources with no provider). `track_media` already handles this
  gracefully by falling through to create-or-report-validation-errors, but
  other tools calling `get_media` on a manual id that may not exist should
  check `result.get("error")`.

## Testing

```bash
cd /path/to/Floppy
uv sync --locked --package floppy-mcp --extra dev
uv run --package floppy-mcp --extra dev --no-sync pytest mcp_server/tests/ -q
```

Tests mock the REST API with `respx` and assert each tool sends the
expected HTTP method/path/params/body — no live Floppy instance needed
for the unit suite. They were also verified end-to-end against a running
`manage.py runserver` + Celery worker instance covering tracking, list
membership, tags, history, statistics, settings, and async task dispatch.

## Design notes

- One shared `httpx.AsyncClient` per process (`client.py`), created lazily
  on first request so `FLOPPY_URL`/`FLOPPY_TOKEN` can be set after
  import (useful in tests). The server lifespan closes it once when the
  server stops, so a fresh process (or test) starts a new connection.
- `_call()` in `server.py` is the single place that turns REST errors into
  a structured payload — no tool duplicates that error handling.
- Not a 1:1 route mirror by design — see the plan rationale: a couple dozen
  agent-shaped tools beat ~150 raw endpoint wrappers for an agent's context
  budget and decision quality.
