# Live updates

How an open page finds out that something changed elsewhere, and how it waits
for background work. Every repeating server check in Floppy follows these rules,
on web, iOS and Android.

## The rules

1. **One timer engine.** `frontend/ui/poller.mjs` decides when a check may be
   sent. Checks never overlap. A hidden tab, a backgrounded app or an offline
   browser sends nothing, and checks at once on return. Failures double the wait
   up to five minutes and honour `Retry-After`. Slow answers stretch the wait up
   to three times the interval.
2. **Ask "did anything change?" first.** A page that stays live repeats the
   change stamp it last saw. If the user's stamp is the same, the server answers
   204 before the view does any work.
3. **One check per page.** Add to the page's existing check instead of adding a
   second timer.
4. **A check that waits for a job must end.** Stop when the job is done, and set
   a limit when it might never be.
5. **An open tab is not a person.** Polls never count as someone using Floppy,
   so they do not hold back maintenance (`app/interactive_requests.py`).

```mermaid
sequenceDiagram
    participant P as Open page
    participant V as Server
    loop each interval, while the page is visible and online
        P->>V: check, with the change stamp last seen
        alt stamp unchanged
            V-->>P: 204, the view does no work
        else stamp moved
            V->>V: run the view
            V-->>P: current content
        end
    end
    Note over P,V: A failure doubles the wait, up to five minutes.
```

## Which one to use

| You are writing | Use |
|---|---|
| A Django template | `hx-trigger="live-poll" data-live-poll="15"` (seconds) |
| A React page or shared component | `usePoller(run, { intervalMs })` from `frontend/ui/usePoller.js` |
| An app screen that shows tracking data | `useLibraryChanges(onChange)` from `expo/app/data/libraryChanges.js` |
| The view a template asks | `@live_poll` from `app/live_updates.py`, when its answer depends only on the user's tracking |

Template options: `data-live-first` (seconds before the first check),
`data-live-skip` (a selector; skip while it matches, such as an open panel) and
`data-live-background` (keep going while hidden, for a sign-in finished in
another tab). Answer 286 to stop, or return markup without `data-live-poll`.

`usePoller` stops when `run` returns `false` and retries later when it throws.
Pass `maxChecks` with `onLimit` for a job that might never finish.

A view without `@live_poll` that is still asked on a timer goes in
`_POLL_URL_NAMES` in `app/interactive_requests.py`.

## The change stamp

`app.live_updates.live_stamp` joins two markers: the Statistics sync state,
which every bulk write and import already moves, and a cached token moved by the
save, delete and episode-rating signals. The second one covers what Statistics
has no day for, such as episode ratings and undated plays. It moves only after
the commit; otherwise a page could store the new stamp with the old data and
never ask again. Losing the cache costs one extra check, never a missed change.

The stamp is per user, not per title, so a change to another title also makes
the page look. The page then compares what it shows and usually redraws nothing.
During a long import, open pages therefore do full checks.

A write that sends no signal and marks no Statistics day must call
`live_updates.note_change(user_id)`. A new bulk write is caught by
`app.tests.test_bulk_write_refresh`.

What is not tracking does not move the stamp: Now Playing, artwork and import
progress. Their views stay undecorated.

## Why polling

By default Floppy works on two to four requests at a time. A held connection
(server-sent events, long polling) would keep one of those places busy for every
open tab. An unchanged check takes about two milliseconds.

## Applying the answer

A check must not rebuild what has not changed: replacing a card reloads its
artwork and the page flashes. Now Playing hands each answer to the cards already
mounted (`frontend/ui/playbackRefresh.web.mjs`) and swaps the row only when a
card starts or ends. A single failed check leaves the page as it was.

## What enforces it

- `scripts/poller.test.mjs`: the timer rules.
- `scripts/pollingGuard.test.mjs`: fails when a page starts its own polling loop.
  Its `ALLOWED` list names the older checks that already end on their own.
- `app.tests.test_live_updates`: which writes move the stamp, and that an
  unchanged poll never reaches the view.
