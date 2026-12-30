# Webhook write rules

When a media-server webhook may create or change tracking rows (Movie, TV,
Season, Episode). The code is `src/integrations/webhooks/write_policy.py`;
this page explains it. If the two disagree, the module wins.

## The rule

Play, resume and pause only update the Now Playing card. What writes:

| Event | Writes? |
|---|---|
| `media.play`, `media.resume`, `media.pause` | Never |
| `media.stop` | If played, if the position is unknown, or at the minimum stop position |
| `media.scrobble` (Plex scrobble, Kodi end) | Always |
| `mark` (a manual watched/unwatched toggle) | Always, behind the user's opt-in |

A stop with an unknown position still writes. A stop is a real end signal,
and dropping it would lose In Progress tracking for a server that does not
report its position. Only a *known* short stop is a skim.

The minimum stop position is a hybrid of time and progress:
`min(3 minutes, max(60 seconds, 5% of runtime))`. A ten-minute video counts
after a minute, a 30-minute episode after 90 seconds, and a two-hour film
after three minutes. When the runtime is unknown, the 60-second floor applies.
This keeps a briefly sampled title out of In Progress without excluding a real
start on a long film. Playback position is the available signal; it is not
treated as genuine watch duration, so seeking deep into a title can clear the
threshold.

A row created by a stop or scrobble takes its **start date** from Now Playing
(`live_playback.get_session_start`), the time the title was first seen
playing, so a one-sitting watch keeps both dates (#1482). With no cached
session (restart, expiry, or a scrobble that arrives cold) a new In Progress
row starts at the stop time and a Completed one has no start date.

The Plex watched-mark poll reads library items, not events. One left with a
resume point is handed to the Plex processor as a `media.stop`, so everything
above applies to it. The poll differs in three ways: it leaves Now Playing
alone, it skips an item that is playing now, and it skips a stop whose resume
point is already saved.

## Why

- **Bunny Ears TV** (`82e424f2`): pseudo-live-TV apps in activity-only mode
  send play and never stop. Writing on play left items stuck In Progress
  forever. Plex was fixed first.
- **#1250**: Jellyfin still wrote on every Play, including the "still
  playing" tick every few seconds, so each tick was another chance to
  write to a mis-resolved show (#1246). Emby and Kodi did the same on
  playback start. All three now follow the one rule.

## One row per integration

`WEBHOOK_WRITE_POLICIES` maps each processor's `SOURCE_LABEL` to a policy
and a reason:

| Source | Policy | Why |
|---|---|---|
| plex | `STOP_ONLY` | Sends stop and scrobble |
| jellyfin | `STOP_ONLY` | Sends stop; manual marks map to `mark` |
| emby | `STOP_ONLY` | Sends `playback.stop` |
| kodi | `STOP_ONLY` | Sends stop and end |
| stremio | `START_ONLY` | The addon's `subtitles` beacon is a start ping; completion comes from the delayed verifier. AIOStreams `watch_state` events share the row: only `start`, a played `stop` and marks write |
| scrobble | `FINAL_ONLY` | The scrobble API only accepts stop/completion events |
| check-in | `FINAL_ONLY` | Floppy's own Check-in button; every call is a deliberate user action |

`START_ONLY` and `FINAL_ONLY` are the exceptions. They live in the table so
there is one place to look, not a special case inside an integration.

Stremio's addon has a second, separate inbound path: the `player` and
`library` resources it requests, handled by `integrations/stremio_tracker.py`
rather than by `StremioWebhookProcessor`. They carry real positions and
watched flags and merge into the same session the verifier reads. They are not
webhook-processor events, so they get no row here; the tracker's own policy is
`stremio_tracker.apply_observation`, which appends a history play only when an
observation carrying watched evidence completes a session.

## Episode identifiers reported by media servers

A saved episode play can include a private record of the provider IDs reported
by its media server. A report belongs to the Floppy viewer, server and external
profile. Catalog matching requires separate evidence from the metadata
providers.

- Emby uses the episode's `Item.ProviderIds`. The webhook's server ID
  (`Server.Id` or `Item.ServerId`) and `User.Id` must match a registered
  Emby connection. If both server fields are present, they must agree. A
  token-only Emby setup can record playback but lacks this connection.
- Plex uses the episode's explicit `tmdb://`, `tvdb://` and `imdb://` GUIDs.
  The server UUID must belong to the connected source account and `Account.id`
  must match the viewer's connected Plex profile. For a shared webhook, the
  source account belongs to the sender and the playing profile belongs to the
  opted-in recipient. Legacy GUIDs that identify the series, conflicting GUIDs
  from one provider and deliveries with only a username cannot establish an
  episode report.

## Source records and playback deliveries

Jellyfin Playback Reporting assigns a row ID to each viewing. Floppy saves
each eligible row with its viewer, remote profile, server and server-local
media ID in the same transaction that advances the connection's cursor.
A missing catalog entry leaves the row pending. A subsequent pull, a new
relevant catalog observation or a correction by the viewer can resolve it.
Two row IDs can represent two rewatches at the same time. Removing a bound
play keeps a deletion record so that delivery of its row ID cannot restore it.

Emby, Jellyfin and Plex playback webhooks can identify a connected server,
playing profile and media record. Floppy's delivery ID identifies a retry of
the **same HTTP receipt**. Two separate requests can describe the same
watch. When the upstream supplies no reliable play ID, Floppy keeps the
uncertainty. A TSV row and a library's last-played state also lack a stable
play ID. A viewer's correction changes the destination of the selected
server record. Other servers, viewers and manually logged plays keep their
own addresses. A Jellyfin or Emby webhook that reports a separate playback
media source ID can distinguish versions of the same server record. Plex
editions have separate library records, so attribution requires the local
rating key. A shared provider GUID cannot distinguish those records. See the
[Jellyfin webhook fields](https://github.com/jellyfin/jellyfin-plugin-webhook/blob/master/README.md),
[Emby playback fields](https://dev.emby.media/reference/RestAPI/PlaystateService/postSessionsPlayingProgress.html)
and [Plex multiple editions](https://support.plex.tv/articles/multiple-editions/).

Playback Reporting imports require a corroborated native episode
ID or an exact correction from the viewer before attaching episode playback.
A missing or malformed plugin row ID stays a separate uncertain observation.
A standalone movie played through a media server can also bind a completed
flat anime entry when MyAnimeList identifies it as a movie. A grouped or
untyped mapping cannot establish which episodes of a show were watched.
If the viewer already tracks the title as a movie, the play stays with
that Movie entry instead of opening a second Anime record (#2284).

Trakt history IDs distinguish individual plays within the connected profile.
If Trakt supplies its unknown-date marker, Floppy preserves the original
event ID and leaves the viewing date empty.

The viewer's CSV can carry source receipts, deletion records and private
corrections. The archive masks server and profile identifiers. Restoring it
retains the recorded provenance under the importing viewer and attaches it
to an existing catalog address only when the complete native address agrees.
Restored observations cannot claim a live delivery, recreate a play, suppress
a new event or authorize a shared catalog change.

## Multi-episode files

Jellyfin and Emby report one file such as S03E11E12 by its first episode, with
the last one in `IndexNumberEnd`. A play, mark or unmark of that file applies to
every episode in the range (`_merged_episode_offsets`, at most ten, stopping at
the end of the season). Later episodes are addressed by number: the webhook's
provider ids name only the first. In a custom episode order each later
episode is mapped from its air-order position, and the whole file is written in
one transaction so a failed delivery retries in full. Ratings, live playback and imports still use
the first episode. Jellyfin users need the current webhook template, which sends
the field as null for ordinary files; an episode event without it shows the
outdated-template warning. Plex and Kodi are not covered by this rule.

## Manual marks and echoes

A manual mark for something Floppy already has as watched adds no play
(`BaseWebhookProcessor._is_manual_mark`). Floppy's own watched-state push
comes back from Jellyfin as a checkmark toggle stamped with the push time,
which the play-time dedupe cannot tell from a new play. See
`docs/architecture/watched-state-sync.md` ("Convergent").

The scrobble API has the same rule behind an explicit flag. A client whose user
tapped Mark Watched sends the usual `stop` with `completed: true` and
`manual: true`; `GenericScrobbleProcessor._is_manual_mark` reads the flag. A
`stop` without it is a play, so a real second viewing still records a rewatch.

## Adding or changing an integration

1. Give the processor a `SOURCE_LABEL` and add its row to
   `WEBHOOK_WRITE_POLICIES`, with a reason.
2. Map its events to the `media.*` vocabulary above and call
   `self._should_record(event, played=..., position_seconds=...)` before
   `_process_media`.
3. Add it to `ProcessorWiringTests` in
   `src/integrations/tests/test_webhook_write_policy.py`.

You'll notice if you forget. `test_every_processor_has_a_policy_row` fails
for any `BaseWebhookProcessor` subclass without a row, and a missing row
raises `LookupError` at runtime. Both messages point here.

## Users on an old Jellyfin template

The Jellyfin webhook template gained `SaveReason` and the real `Played` flag
in #1250. While `UserDataSaved` events arrive without `SaveReason`, the
Integrations page shows "Webhook template needs updating" on the official
Jellyfin card (a 30-day cache flag, `JELLYFIN_TEMPLATE_OUTDATED_KEY`). When
the template changes again, key the notice to the new field the same way.

A template change needs no notice when the receiver still reads what the old
template sends. The season and episode numbers of a deleted episode are such a
case. Jellyfin 12 reports the episodes of a deleted season or show after the
season is gone, and the older template then printed nothing for the season
number, which is not valid JSON. The template now sends null (`if_exist`), and
`jellyfin_webhook` reads an empty number in an old `ItemDeleted` episode body
as null. Any other invalid body still gets 400.
