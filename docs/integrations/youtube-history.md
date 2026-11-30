# YouTube watch history sync

Floppy can read a connected account's YouTube watch history every 15 minutes, so
plays from phones, TVs, consoles and browsers arrive without a client on each
device. The history belongs to the account, so it holds whatever YouTube itself
records there.

## Read this first

- **There is no official API for this.** The YouTube Data API refuses watch
  history (`watchHistoryNotAccessible`). Floppy asks the same internal endpoint
  the website uses. YouTube can change it at any time.
- **YouTube's [Terms of Service](https://www.youtube.com/t/terms) restrict
  automated access** unless YouTube gives written permission. Using this is your
  choice and your account's risk. It is off until you connect an account.
- **The cookie is a password.** It is a signed-in Google session, not a limited
  token. Anyone who has it can act as that session. Floppy keeps only the
  cookies needed to sign requests, encrypted with a key derived from `SECRET`,
  and never shows or logs them. Someone with both the database and `SECRET` can
  read them.

If that is not acceptable, use [Takeout import or the plays
API](#other-ways-to-get-history-in) instead.

## Connect

1. Open a new private or incognito window and sign in at `https://www.youtube.com`.
2. Open the browser's developer tools, then the Network tab, and reload.
3. Select a request to `www.youtube.com` and copy the whole value of its
   `Cookie` request header.
4. In Floppy, open **Providers > YouTube > Connection**, paste it and connect.
5. Close the private window without signing out.

Closing the window matters: YouTube renews the cookies of a session that stays
open in a browser, which signs the copy out. Floppy saves the renewals YouTube
sends to it, so the session survives restarts and updates.

For a brand account or a second channel, switch to it in the private window
before copying.

**Reconnect** by repeating the steps and pasting the new value. Imported plays
and the sync's place are kept. Connecting a different account starts its own
record.

**Disconnect** deletes the saved cookies and the schedule and keeps imported
plays. To end the session itself, remove it under your Google account's list of
signed-in devices.

## What is synced

| From the history | Used as | Notes |
|---|---|---|
| Video id | Video identity, watch URL, thumbnail | |
| Title, channel name | Title, channel | Existing values are never replaced |
| Duration badge | Length | Missing for live streams |
| Day heading | Day of the play | There is no time of day |
| Resume bar (percent) | Play position | Missing means unknown, not zero or done |
| Continuation token | Paging | |

The channel id and view count are in the response but are not stored.

### Times

A play first seen under *Today* is dated at that moment. Play times are therefore
estimates, up to one sync interval late, and later on the first sync of a day.
Older days are dated at noon. A Takeout import replaces an estimate with the real
time, unless a client has also reported that play.

### Position is not time watched

YouTube reports where a video would resume, as a percentage. It does not report
how long anyone watched. Seeking, rewatching and leaving a stream running all
move it. Floppy stores it as the play's position:

- only for the video's newest day, because YouTube keeps one position per video;
- never backwards;
- never over a position a scrobbler reported;
- and marks the video completed at 80%, as for any reported position.

### Duplicates

There is one play per video and day, shared with the plays API and the Takeout
import (`youtube:<video id>:<day>`). A play you delete stays deleted while the
account stays connected.

Days follow the server's `TZ`. A client that names days in a different time zone
can produce a second play on the neighbouring day.

## Schedule, backfill and back-off

- Every 15 minutes Floppy reads from the top down to the day it last synced,
  usually one page. YouTube documents no safe rate.
- **Import all history** (Providers > YouTube > Import) reads older pages, at
  most ten per run with a pause between them, and keeps its place across runs
  and restarts. A long outage is caught up the same way.
- One sync runs per account at a time.
- A rate limit or human check waits an hour, doubling to a day. Floppy never
  answers a CAPTCHA or other challenge.
- A network or unreadable-page failure waits 15 minutes or an hour, doubling.
- A signed-out session is marked **Needs attention** and re-checked every six
  hours.

The Activity tab lists every run. No browser and no new dependency is involved.

## Limits

- Shorts shelves are left out (they carry no length or channel).
- The web history does not clearly separate YouTube Music listening, so some may
  arrive as videos.
- Nothing is recorded while YouTube's watch history is paused or deleted.
- Floppy asks for English day headings. An unrecognised heading is skipped, never
  guessed.

## Troubleshooting

| Message | What to do |
|---|---|
| "That isn't a signed-in YouTube cookie" | Copy the full `Cookie` request header, not one cookie or a response header |
| "YouTube signed this session out" | Reconnect with a new cookie from a private window |
| "YouTube is asking for cookie consent" | Accept it in the private window, then copy again |
| "limiting requests" or "wants a human check" | Wait; Floppy retries on its own. Do not shorten the interval |
| "returned a page Floppy can't read" / "couldn't read the dates" | YouTube changed its page. Check for a Floppy update and open an issue. Never attach the cookie or a raw response |
| Plays from a TV are missing | Check the TV uses the same account and channel and that watch history is on |

## Other ways to get history in

- **Google Takeout:** Providers > YouTube > Import, real timestamps, no
  credentials, manual.
- **A client on each device:** `POST /api/v1/videos/youtube/<video id>/plays/`.

## Sources considered

| Source | Why it was or was not chosen |
|---|---|
| Internal `youtubei/v1/browse` with `FEhistory`, signed with `SAPISIDHASH` | Chosen. Plain HTTPS, account-wide, has day and resume position. The approach used by [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [OpenCLI](https://github.com/jackwener/OpenCLI/pull/2386) |
| OAuth device sign-in as YouTube's TV app | Nicer to set up, but it borrows Google's own app credentials, yt-dlp dropped it and [ytmusicapi reports it restricted](https://github.com/sigma67/ytmusicapi/issues/813) |
| A managed headless browser | Large image and memory cost for the same data |
| [Data Portability API](https://developers.google.com/data-portability) | Official and timestamped, but only for the EEA, UK and Switzerland, daily at best, 30 or 180 day consent, restricted scope needing Google verification, and no progress. A possible second provider |
| YouTube Data API v3 | Cannot read watch history |
