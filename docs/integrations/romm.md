# RomM sync

Brings played games and playtime from a self-hosted
[RomM](https://romm.app) server into the Games library. Read-only: nothing is
written to RomM.

## Connect

In RomM, create a client API token (Administration, Client API Tokens) with the
`me.read`, `roms.read`, `roms.user.read` and `devices.read` scopes. In Floppy,
open Settings, Integrations, RomM and enter the server address and token, and
choose how often to sync. A server on a private network has to be allowed the
same way as other self-hosted servers (see `docs/architecture/outbound-fetch.md`).

## What is imported

- **Each play session** RomM recorded becomes one dated game entry, with its
  start, end and minutes. Launches under half a minute are ignored.
- **Games marked as played with no session** (played before RomM recorded
  sessions) are tracked once, with no time, unless the game is already tracked.
- A game played in the last two weeks is In progress, otherwise Paused. Older
  play does not undo a Completed, Paused or Dropped status set in Floppy.

RomM's own play statuses, ratings and notes are not imported.

## Matching

RomM's IGDB id is used when it has one. Otherwise the title is searched on
IGDB, and a game IGDB does not know becomes a manual entry.

## Duplicates

Imported sessions are remembered by their start time, so a sync adds each one
once and a play deleted in Floppy does not come back, including after
reconnecting. Undoing a RomM import removes its entries and they are not
imported again.

Every sync reads the full session list, because a handheld that was offline
uploads old sessions late.
