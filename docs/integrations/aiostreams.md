# AIOStreams watch state

Floppy's Stremio add-on also answers AIOStreams'
[`watch_state`](https://aiostreams.org/reference/addon-protocol/watch-state/)
resource (version 2), so plays from AIOStreams and the Jellyfin clients behind it
reach Floppy, and AIOStreams can read history back.

## Setup

Use the same install URL as for Stremio (Settings, catalog grant). In AIOStreams,
add the add-on and select it under **Media Server → Trackers**. Each person uses
their own install URL; Floppy does not declare shared `viewers`.

## What the install's grant allows

| Grant setting | Lets AIOStreams |
|---|---|
| Playback tracking allowed | push plays and watched marks |
| Both "In Progress" catalogs | read resume points |
| Both "History" catalogs | read watched titles and Next Up |
| Both Watchlist catalogs | read the Watchlist |

Each part read is a complete replacement set in AIOStreams, so half a grant (for
example movie history without series history) is offered nothing for that part.

## What Floppy does with an event

| Event | Effect |
|---|---|
| `start` | Now Playing; the title is marked In Progress |
| `pause`, unfinished `stop` | Now Playing and the resume point only |
| `stop` with `played` | One play, with the usual duplicate window |
| `played` | One play, only if not already watched near that time |
| `unplayed` | Removes the latest play where that is unambiguous (same rule as media servers) |
| `dismissed` | Clears the resume point only |

## Limits

- IMDb (`tt`) ids only. Titles with no IMDb id in Floppy are not sent.
- Episode numbers are read as season and episode; absolute numbering is ignored.
- The protocol has no periodic progress event, so the position updates on pause
  and stop only.
- Favorites, ratings, dropped shows and bulk season marks are not accepted. The
  Watchlist is read-only: Floppy's list replaces AIOStreams' favorites.
- `unplayed` for anime tracked by MyAnimeList episode count is ignored.
- Play history shows these plays as Stremio.
