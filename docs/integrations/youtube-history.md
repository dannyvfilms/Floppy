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

1. Open a private window and sign in to `https://www.youtube.com` with the
   channel you want to sync.
2. Open **Network** in the browser’s developer tools. In Safari, first enable
   **Settings > Advanced > Show features for web developers** if needed, then
   choose **Develop > Show Web Inspector**. In Chrome, choose
   **More Tools > Developer Tools**.
3. With Network open, navigate to `https://www.youtube.com/feed/history` or
   reload it. Filter for `youtubei` and select **XHR/Fetch** (called
   **Fetch/XHR** in Chrome).
4. Select a successful `youtubei/v1/guide` request, typically a POST. Check
   its request headers locally for a `Cookie` header. If no guide request
   appears, reload with Network open. The history **Document** may be served by
   a service worker without cookies, so use the guide request.
5. Right-click the guide request and choose **Copy as cURL** in Safari. In
   Chrome, choose **Copy > Copy as cURL** (choose the bash version if offered).
   Paste the full copy into the cURL field under **Providers > YouTube >
   Connection**, then select **Connect YouTube**.
6. Close the private window without signing out.

**Treat the copy like a password.** Keep it private and never attach it to an
issue. The `Cookie` value on its own also works. A link carries no sign-in.

Closing the window matters: YouTube renews the cookies of a session that stays
open in a browser, which signs the copy out. Floppy saves the renewals YouTube
sends to it, so the session survives restarts and updates.

For a brand account or a second channel, switch to it in the private window
before copying.

**Reconnect** by repeating the steps and pasting the new copy. Imported plays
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

The history gives a day, never a time, so play times are estimates:

- Plays newly observed since the last sync can guide rough display placement. They
  are placed back to back, newest first, using their lengths, and never before
  that sync. Delayed reports and videos spanning syncs can fall outside this
  observation window.
- A watch first seen just after midnight keeps a time late on the day before.
- The first sync, a backfill and older days have no such window: today's plays
  are dated when seen and older days at noon.

A Takeout import replaces an estimate with the real time, unless a client has
also reported that play.
- A video of unknown length, such as a Short, is given a minute of room. That
  is spacing only, not time watched.
- Guessed times are then moved off other screens: movies, episodes, and video
  plays with known times. Videos that would overlap go into the free time before
  them, keeping their order, even before the previous sync, since YouTube can
  list a watch late. Breaks under ten minutes are not filled. Podcasts are
  avoided too while there is room; music is ignored.
- Date-only entries (midnight or noon), episodes marked watched in bulk, and
  games do not block anything. A play that cannot fit keeps its guessed time.
- Every sync repeats this for today and yesterday, so a movie that arrives after
  its videos still counts. For older days, preview and then apply:

  ```bash
  python src/manage.py fix_youtube_play_times <username> --since 2026-01-01
  python src/manage.py fix_youtube_play_times <username> --since 2026-01-01 --apply
  ```

  Only times the sync guessed can move. Plays confirmed by a Takeout import or a
  player keep theirs.

### Shorts

Shorts are synced and given the tag **Shorts**. In the Videos library or a smart
list, filter by that tag, or exclude it. YouTube lists them without a length,
channel or position, so they show as In progress. Home's In Progress shelf leaves
Shorts out, because there is nothing to resume; the library still lists them.
Removing the tag from a Short keeps it off.

The history's Shorts evidence also classifies the shared video item (see
`app.services.video_format`), so the library's Format filter can keep Shorts
apart from regular videos, livestreams and replays without relying on the
per-user tag. The tag stays separate: removing it does not unclassify the
video, and a video classified another way is never tagged from the tag's
presence alone.

### Position is not time watched

YouTube reports where a video would resume, as a percentage. It does not report
how long anyone watched. Seeking, rewatching and leaving a stream running all
move it. Floppy stores it as the play's position:

- only for the video's newest day, because YouTube keeps one position per video;
- never backwards;
- never over a position a scrobbler reported;
- and marks the video completed at 80%. A livestream, or a replay that reached
  the end faster than it could have played, is not completed. Home's In Progress
  shelf leaves such a visit out; the library still lists it.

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

Plays from one page announce their History and Statistics days once for the
page (and a Takeout import's updated plays once per batch of the import), not
once per play, so a backfill of thousands of plays schedules refreshes by the
day touched rather than by the play. A sync that finds nothing new announces
nothing.

The Activity tab lists every run. No browser and no new dependency is involved.

With **Send plays to YouTube** on, Import History on that tab starts with one **Send plays
to YouTube** row counting the videos in history, being checked, waiting and not
confirmed. Opening it lists the ten latest.

## Limits

- Shorts have a title only; see [Shorts](#shorts).
- The web history does not clearly separate YouTube Music listening, so some may
  arrive as videos.
- Nothing is recorded while YouTube's watch history is paused or deleted.
- Floppy asks for English day headings. An unrecognised heading is skipped, never
  guessed.

## Troubleshooting

| Message | What to do |
|---|---|
| "That cURL copy contains no Cookie header" | Select a request whose copy includes Cookie: or `-b`, as in [Connect](#connect) |
| "Floppy couldn't read that cURL command" | Copy the full command again; do not edit or run it |
| "No YouTube sign-in found in that" | The cookies are there but you are signed out in that window. Sign in, reload and copy again |
| "A link doesn't carry your sign-in" | Copy the request as cURL, not its address |
| "YouTube signed this session out" | Reconnect with a new copy from a private window |
| "YouTube is asking for cookie consent" | Accept it in the private window, then copy again |
| "limiting requests" or "wants a human check" | Wait; Floppy retries on its own. Do not shorten the interval |
| "returned a page Floppy can't read" / "couldn't read the dates" | YouTube changed its page. Check for a Floppy update and open an issue. Never attach the cookie or a raw response |
| Plays from a TV are missing | Check the TV uses the same account and channel and that watch history is on |

## Other ways to get history in

- **Google Takeout:** Providers > YouTube > Import, real timestamps, no
  credentials, manual.
- **A client on each device:** `POST /api/v1/videos/youtube/<video id>/plays/`.

Statistics uses measured playback when available. Takeout does not include watch
duration, so the shared estimator uses published runtime and surrounding
evidence to estimate each play. A reported position can bound an estimate. A livestream replay reports a full bar however little of it was played, so its position counts only when the replay is 30 minutes or shorter.
Videos without sufficient evidence add plays but no minutes. Rankings and
percentages become more complete as metadata is found. The lookup
continues in a single chain of bounded batches across all watched videos and
pauses when YouTube rate-limits requests or repeated lookups fail. The scheduler
recovers a lost chain after a pause or worker restart. Videos are processed by
their latest play, newest first; unavailable items are retried later. Each
resolved runtime marks affected Statistics days for the existing snapshot sync,
so shorter date ranges can update before the full history is processed. Deleted, private,
live or otherwise unavailable videos may never provide a runtime.

A watch page that does not include the video's details is not an answer: the
length stays unknown and is asked for again after six hours, five times, then
weekly. Only a page that describes the video can record that it has no length.
Play estimates pick up a new length on the next duration reconciliation sweep.

## Watch Later

The connected YouTube session can also read your Watch Later playlist. To copy
it one way into TubeHaus, enable **Sync Watch Later from YouTube** under
**Providers > TubeHaus > Sync**. See [TubeHaus Watch Later](tubehaus.md#sync-watch-later-from-youtube)
for how additions, removals and retries work.

## Sending TubeHaus watches to YouTube

**Experimental and off by default.** It writes to your real account through the
same unofficial session, and has not yet been confirmed against live YouTube.
Turn it on under **Providers > YouTube > Sync > Platform sync**: open **Send plays to YouTube**, switch on **TubeHaus** and save. Both
YouTube and TubeHaus must be connected.

**What is sent.** Viewing TubeHaus measured that started after you turned the
switch on: at least 30 seconds, or half of a shorter video. Only the stretch you
watched is reported, once per video and day, after five quiet minutes.

**What is never sent.** YouTube history, Takeout, TubeHaus library imports,
manual plays, live streams and plays you deleted. On a TubeHaus server that does
not record sittings, the time watched is the movement between two readings, so a
video seen in only one reading (often a Short) is skipped.

**Confirmation.** Floppy looks in your history before sending and three times
after. A write YouTube accepts but never lists ends as *Not confirmed* and is not
sent again. A write after midnight is listed under the new day; Floppy does not
import it back as a second play (a real rewatch of that video on that day is
skipped too).

**Turning it off** (or disconnecting) drops what was waiting. A different
YouTube account turns it off.

### When something goes wrong

Send both of these:

```bash
python manage.py youtube_history_report --username NAME
```

and the log download from **Settings > Advanced**. Every decision is a
`youtube_send` line saying why a video was queued, skipped, sent, retried or
given up. Neither contains cookies, links or titles; both contain video ids.

## Testing a history write

`youtube_history_probe` writes one video by hand
([#2768](https://github.com/dannyvfilms/Floppy/issues/2768)), to find out
whether a connected session can write at all. With
`--send` it changes the real account, so use a test account with watch history
on, and a video you really watched that is not in its recent history.

```bash
python manage.py youtube_history_probe --username NAME --video URL
python manage.py youtube_history_probe --username NAME --video URL --send
python manage.py youtube_history_probe --username NAME --video URL --watched-seconds 90 --send
```

The first line is a dry run. The second asks only for a history entry. The third
also reports the seconds you watched. `RECORDED` means the video showed up in the
history read back afterwards; an accepted request alone proves nothing.

## Sources considered

| Source | Why it was or was not chosen |
|---|---|
| Internal `youtubei/v1/browse` with `FEhistory`, signed with `SAPISIDHASH` | Chosen. Plain HTTPS, account-wide, has day and resume position. The approach used by [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [OpenCLI](https://github.com/jackwener/OpenCLI/pull/2386) |
| OAuth device sign-in as YouTube's TV app | Nicer to set up, but it borrows Google's own app credentials, yt-dlp dropped it and [ytmusicapi reports it restricted](https://github.com/sigma67/ytmusicapi/issues/813) |
| A managed headless browser | Large image and memory cost for the same data |
| [Data Portability API](https://developers.google.com/data-portability) | Official and timestamped, but only for the EEA, UK and Switzerland, daily at best, 30 or 180 day consent, restricted scope needing Google verification, and no progress. A possible second provider |
| YouTube Data API v3 | Cannot read watch history |


## Watch time and evidence

Statistics, History, game watch summaries and the video plays API use the same
per-play duration. The API accepts optional `observedSeconds` (elapsed playback
for this play, cumulative across retries) and `observedStartedAt` (an explicit
playback start with a time zone). It returns `observed_seconds`,
`observed_started_at`, `watch_seconds` and `duration_evidence`. An unknown duration is null. A measured
zero is zero. Reported progress remains the position reached and retains its
existing update semantics. The published runtime remains on the video.

Takeout reimports retain distinct source times alongside the canonical video-day.
Google's [watch history help](https://support.google.com/youtube/answer/95725)
documents a record of watched videos without defining its timestamps as playback
starts or stops. The estimator treats consecutive observations as approximate
sequential bounds. A gap can include idle time. History Sync records the provider
day and order, and a successful sync attests the observation window for newly
discovered plays. Synthetic display timestamps never train the profile.
Importers skip video-days recorded as deleted. A new direct playback report can
track that day again.

Elapsed playback takes priority over a reported position. Everything else is an
estimate, and History marks it with `~`. Statistics adds estimates into its
totals. Each sync keeps a position that changed, with the time it was seen and
the format the video had then. A play is estimated from the first of these that
applies:

- **Movement between syncs.** Movement slow enough to have been played counts in
  full. A larger jump counts for no more than the time that passed. On a
  livestream or its replay such a jump counts for nothing, because the bar can
  sit at the live edge.
- **The position already on the bar** when the video was first seen. After a
  sustained watch on an earlier day only the new part counts. A single early
  position the day before, such as an autoplay preview, takes nothing away.
  For a history-only first observation in a short sync window, a position beyond
  twice the window plus one percent of the runtime leaves watch time unknown.
  The visit and position remain. Later movement or timed playback can establish
  time without counting that unexplained opening. Delayed history reports can
  therefore undercount a genuine watch.
- **A livestream with no timing** counts as one swipe when it arrived in the same
  sync as mostly Shorts. YouTube lists a day's Shorts apart from its other
  videos, so list order cannot show that a stream came up between two of them.
- **A bar at 10%** counts for at most 45 seconds. That is the lowest position
  YouTube reports, so it says the video was opened, not that a tenth was played.
- **A Short with no timing** counts for its length, up to 90 seconds. YouTube
  never reports how far a Short got, so one swiped away early still counts in
  full. While the length is still being looked up the time is unknown.
- **A long replay with no timing** counts as a visit, not as the whole recording.
- **The published runtime** of an ordinary video with no position or later start.

None of this needs a Takeout import. The estimates come from the sync alone;
Takeout's start times sharpen them when a viewer has imported some.

A livestream watched for an hour and one passed in a second can look identical in
the history. When nothing around it helps, its time stays unknown.
Shorts routes, YouTube's live badge, player broadcast flags and an explicit
broadcast end distinguish known content formats without an additional request.
When the source does not identify the format, it stays unknown.

The model keeps elapsed playback, intervals between source events, completion
ratios, transitions and session and daily summaries distinct. It uses the 80th
percentile for a typical upper duration and the median for eligible event gaps.
Mean plus standard deviation and median absolute deviation are computed for
comparison. The initial minimum is eight observations. The 30-minute limits
select potentially continuous intervals and useful sync windows, and the
three-minute limit selects consecutive Short intervals. These are provisional
until measured viewing and attested intervals can validate them on representative
data. Elapsed observations and plausible extended watches can exceed them.
The sync window and the estimated daily capacity constrain uncertain plays.
Unused time can be idle. Measured playback and ordinary viewing are reserved first. Credible
Movie and Episode playback intervals can provide a probable interruption for
uncertain YouTube viewing. Audio and other media do not train the profile.

A play's own interval to the next event beats what is typical of other plays.
When another video started before this one could have finished, it counts only
up to that start, whatever its length. A video started more than once on a day
is bounded by its roomiest start, and the newest start has no bound. A video of
24 hours or more, or a live one, takes the interval only when the next start
came within one of the viewer's sittings (the 80th percentile of session
length, at least 30 minutes).

Takeout plays imported before plays recorded their source are marked as Takeout
once, by migration, from their video-day key and watch time.

The default worker sweeps viewing dates newest first in bounded batches and
stores its cursor in the database. Newly added plays are taken without waiting
for the next sweep. It revisits dates to pick up new import, metadata and video
playback evidence, and invalidates History and Statistics only where the
counted time changed. Each batch logs totals of what it examined and changed.
Readers do not train or recalculate estimates on requests or when a filter
changes. Upgrading the schema preserves all existing plays. The initial
background sweep fills estimates as evidence allows.

To see why a play counts what it does, without writing anything:

```bash
python manage.py diagnose_youtube_durations --user-id 1 --channel "Channel name"
```

The output includes titles and watch times, so treat it as private.

## Ads in Takeout

Takeout lists ads in the watch history, marked "From Google Ads". They are not
imported. Imports made before that rule did write them, where each one looked
like a video and cut short the video it interrupted.

Uploading the same export again removes them. A play is removed only when every
time it holds belongs to an ad in that file and neither a client nor the history
sync has seen it. A video left with no plays goes too, unless it has a rating or
a note. No deletion marker is left, so a later real watch is recorded, and the
watch time of the affected dates is estimated again. The import result says how
many were removed.

Only the English label is recognised. German exports can be imported, but the
German label is not known yet, so ads in them may be imported as watches.
