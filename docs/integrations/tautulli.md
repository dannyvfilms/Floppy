# Tautulli

Floppy reads one Plex user's play history from the user's own Tautulli server and
keeps it up to date. It only reads: nothing is written back to Tautulli or Plex.

Code: `src/integrations/tautulli_api.py` (client),
`src/integrations/imports/tautulli.py` (importer),
`src/integrations/tautulli_views.py` (connect and webhook). Tests:
`integrations.tests.test_tautulli`, which use a fake server built from Tautulli's
[API reference](https://docs.tautulli.com/api-reference). It has not been
checked here against a live Tautulli.

## Setup

1. Settings > Providers > Tautulli > Connection: the Tautulli URL (default port
   8181, a reverse-proxy subpath is fine) and the API key from Tautulli's
   Settings > Web Interface.
2. Choose which Tautulli user is you. Nothing is imported before this, and only
   that user's history is ever read.
3. Optional: add the webhook from the Tracking tab.

Floppy's server must be able to reach Tautulli. In Docker, `localhost` is the
Floppy container, so use the service name on a shared network (for example
`http://tautulli:8181`), the host's network address or a reverse-proxy URL.
Tautulli does not need to be public.

## What becomes a play

- Movies and episodes whose `watched_status` is 1, that is, past Tautulli's own
  "watched" percentage. Live TV and music are left out.
- A resumed session shares a `reference_id` and counts once. A rewatch gets a new
  one and counts again.
- The play is dated when the session stopped (`stopped`). Tautulli records no
  separate "became watched" time.

## Unfinished sessions

A session that stopped part-way stores its resume position, using the same
minimum as a media-server stop (`write_policy.minimum_stop_position_seconds`).
Shorter skims are ignored. The position is kept whatever the title's status, and
is stored as finished when a later play already completed it.

## Status

- Films and shows the import adds are In Progress, or Paused when their latest
  activity is more than 30 days old. This includes shows with only some episodes
  watched.
- A session from the last 30 days moves a Paused title back to In Progress.
- Dropped is never changed. Other existing statuses are left alone by
  unfinished sessions.
- A title that is recent when imported is not paused later by this import;
  Floppy's own Auto-pause setting covers that.

## Matching

Plex ids come from Tautulli's `get_metadata`: TMDB first, then TVDB or IMDb.
For items since deleted from Plex, a legacy agent GUID on the history row is used.
Tautulli answers a deleted item and an unreachable Plex with the same error, so
Floppy asks `server_status`: if Plex is not connected the run fails and the next
one retries.
Last, an exact title match (films also need the year). An episode must exist on
TMDB under the library's numbering, or be named by its own TVDB or IMDb id.
Anything else is listed in the import summary and tried again on a full import.
Titles tracked from TVDB keep their entry. Anime tracked as flat MyAnimeList
entries is not mapped onto them.

## Not duplicating

- Handled sessions are remembered (`TautulliImportedPlay`, keyed by Plex server,
  `reference_id` and rating key), so reruns add nothing and a play deleted in
  Floppy stays deleted. Disconnecting forgets this.
- A play already recorded by Plex, Trakt, a webhook or by hand within the item's
  runtime (15 minutes to 3 hours) absorbs one session. Existing plays are never
  edited.
- Titles deleted from the library are not recreated.

## Keeping up to date

An hourly task re-reads the last seven days. The webhook makes it quicker: any
accepted call queues one sync about a minute later. The payload is only used to
ignore other users and servers; no title, time or progress is taken from it.

```json
{"event": "{action}", "server_id": "{server_machine_id}", "user_id": "{user_id}"}
```

The webhook URL has its own random token, separate from the API key and the
account token, and can be replaced on the Tracking tab.

## Limits

- Tautulli only has what it recorded while running, with history logging on for
  the user and library. It cannot recover older plays from Plex.
- One Tautulli connection per Floppy account.
- Playback Start, Pause and Resume are not used; the Plex webhook already drives
  Now Playing.
