# Statistics sync

How the Statistics page stays warm, why it is built this way, and what to check
when it looks wrong. Replaces the chunked "refresh run" design (#1272).

## The promise

The page serves the last published numbers while background work runs. The
Refresh control indicates a pending sweep, including between worker slices.
When the visible range is rebuilt, the page can show it while older history
continues in the background. Two things show progress:

* the **Refresh** button, and
* a range that has **never** been built (fresh install, new user), which shows
  "Building your statistics for the first time…" once and reloads when ready.

A small "Updated N minutes ago" next to the Refresh button is the only other
indicator.

## Two layers

| Layer | Unit | Where | Rebuilt when |
| --- | --- | --- | --- |
| Day payload | one user, one local day | versioned `stats:day` cache key | the day is dirty, missing, or today/yesterday |
| Range snapshot | one user, one predefined range | database (`StatisticsSnapshot`) + cache copy | its generation trails the user's (see "Which ranges a change reaches"), or it was built on an earlier local day |

Day payloads are derived and rebuildable, so they stay in the cache. A range
payload also reads live database state (undated items, current status and
score, reading completions, talent), which is why a change makes every range
stale by default while only the days it touched need rebuilding.

### Title facts

What every range needs to know about a title and that does not depend on the
range (metadata row, the viewer's tags, studios, the game a video is about) is
kept per title in the cache (`app/statistics_title_facts.py`), so ranges share
it between rebuilds. A title's facts are dropped when a day holding it is
rebuilt and when the rows behind them are saved or deleted (`app/signals.py`).
Video game answers depend on rows across the library, so a change to a game, a
video's tag or a link retires all of them. Writes that skip model signals are
picked up after the six hour timeout. A new fact that ranges read from the
database belongs here, with its invalidation.

## Which ranges a change reaches

A mark whose reason is in `statistics_sync.DAY_ONLY_REASONS` (YouTube watch-time
estimates and video runtimes) changes only how long existing plays lasted. In
the same transaction as the generation bump, `mark_days` moves each snapshot
that was current and holds none of the marked days to the new generation, so
the sync skips it. All Time holds every day and is always rebuilt. A marked day
with today's month and day, in any year, rebuilds every range, because the "On
this day" card reads those dates whatever the range. A skipped range keeps its
"Updated" time.

Every preset except Yesterday ends today, so this saves most for changes to old
days. Measured for a one-day watch-time change made on Monday 2026-12-07, out of
11 ranges: today 11, yesterday 9, 10 days ago 6, 40 days ago 5, 120 days ago 4,
400 days ago 1 (All Time). Before, every case rebuilt all 11.

Other reasons stay unscoped on purpose. A save, delete or import can change
things a range reads from the database outside its own days: the Highest Rated
list goes by the date a score was given, not the date of the play; status,
score, tags and library membership are read live; and "On this day" release
cards scan the whole library. Add a reason to the set only if none of those can
move.

The reconciler also selects users with snapshots from an older schema. This
recovers upgrades when the first queued sync is deferred or lost, even if the
user's generation and day markers are otherwise current.

Workers reverse the media, album, podcast and image-cache links in Statistics
snapshots through the lightweight `app.statistics_urls` routes during aggregation. A parity test
compares those paths to the web URL configuration without importing the web
configuration in a worker.

Daily reading units remain separate from minutes. When an entry lacks a
recorded duration, its elapsed start-to-end interval supplies minutes, split
at local day boundaries; it does not replace pages or play counts. Recorded
durations take precedence, and audiobook listening sessions remain separate.

Statistics Highlights uses the same day payloads for engaged titles. Range snapshots cache eligible genre, medium, decade, and platform artwork using recorded engagement among matching titles that have covers. Each candidate group keeps a small ranked set of matching posters. The Highlights model reserves the title cards’ covers and prefers unused illustrations for aggregate cards. Platform artwork follows the same collection selection and unambiguous platform metadata as the ranking. Range snapshots keep the release and personal anniversaries separately so both can appear when available. The web and API adapters use the same goal model and restrict Highest Rated by the date the score was given.

Top Content groups video watches by their stored channel and totals their plays and minutes. Watches without a channel cannot be attributed and are omitted from that ranking, though their time still contributes to the overall total. Ranking artwork uses the same cached and asynchronously warmed backdrops as History, with the cover as a fallback. Country interests use the stored production-country metadata, and spoken-language interests use the title's listed languages; neither records where a viewing occurred or which audio track was played. Takeout entries explicitly marked as Google ads are excluded during import, but older stored video plays do not carry an ad marker.

Your Media Story (`app/statistics_trends.py`) is built in the same range aggregate: the day walk buckets per-title activity into the stacked Plays-by-Media-Type chart's periods (day/week/month/year by span, mirroring `chooseBucket` in statistics-charts.js) through `TrendCollector`, then one batched metadata read (the rankings fields plus provider keywords, game themes, platforms and canonical author/item identities) feeds candidate generation. Grouped metadata dimensions are scored with a conditional preference baseline (median share of the relevant consumption scope) while titles and media-type surges retain consumption-baseline scoring; dimension specificity weights, within-dimension metadata specificity, historical prevalence, meaningful independent contributors and diminishing breadth refine the score. Selection keeps a bounded diverse pool, uses semantic subject identity across media scopes, escalating dimension/consecutive/subject repetition penalties, refined contributor-overlap and artwork deduplication, then a deterministic reassignment pass. The snapshot publishes a selection for all media plus one per media type (`media_story.byScope`), with template ids and structured variables for headline, subtitle, and separate observation card title/subtitle fields instead of frozen prose; `_finalize_for_read` re-localizes all text, strips diagnostics and refreshes backdrops per request. Adding it raised `SNAPSHOT_SCHEMA_VERSION` to 35 and `STATISTICS_CACHE_VERSION` to 21. The `diagnose_media_story` and `simulate_media_story` management commands expose full diagnostics (up to 50 candidates per period, original and preference-adjusted baselines, scoring factors, rejection/selection reasons, representative choices); `simulate_media_story` also exports a portable scoring-input snapshot and replays it without the production database. Diagnostics are never published in a normal snapshot.

## Durable state (`app/models/statistics.py`)

* `StatisticsDirtyDay(user, day, token)` — one row per dirty day. Marking is an
  upsert that rewrites the token. A sync clears only rows whose token still
  matches what it read, so a day re-marked mid-rebuild stays dirty.
* `StatisticsSyncState(user)` — `generation` counts changes; the synced
  generations, `synced_day`, the lease and `full_sweep_requested_at` let one
  query find unfinished work.
* `StatisticsSnapshot(user, range_name)` — the published payload, stored
  dehydrated: model rows become references re-fetched on read
  (`statistics_sync.dehydrate_payload` / `hydrate_payload`).

Why the database: the cache is `volatile-lru` and shares its budget with
provider payloads (`app/redis_tuning.py`). The old design kept the dirty list,
the freshness token, the run lock and the published payloads there, so an
eviction dropped invalidations or blanked a page, and the dirty list was a
non-atomic read-modify-write. `BackfillReconcileState` moved out of the cache
for the same reason (#521).

## Marking (`app/statistics_sync.py`)

* `mark_days(user_id, days)` — upserts dirty rows, drops those day payloads,
  bumps the generation, and queues a sync on commit.
* `mark_aggregate(user_id)` — a change no day captures (undated items, status,
  score, credits — talent is aggregated per range from the database). Bumps the
  generation only; no day is rebuilt.
* `mark_rows(user_id, rows)` — for bulk writes that skip signals.

Credits are the one field marked through `request_credits_statistics_refresh`
instead of `mark_aggregate` directly. A credits backfill drain completes a batch
about every minute, and marking every batch kept the sync running back to back
for the whole backfill against the same single SQLite writer (#1706). Credits
marks are coalesced to `STATISTICS_CREDITS_MARK_SECONDS` (default 600, the
heavy-range max delay, so heavy ranges are not made due more often than today).
The first batch marks immediately; later batches schedule one trailing
`app.tasks.mark_credits_statistics_refresh`, so the last credits written are
still published even after the backfill stops.

The older names still work and route here: `invalidate_statistics_days` →
`mark_days`, `invalidate_statistics_cache` and `schedule_all_ranges_refresh` →
`mark_aggregate`, `invalidate_all_statistics_days` → drop every day payload and
request a full sweep (imports, provider migrations, preference changes).

## The sync

`statistics_sync_task(user_id)` runs `run_sync` on the background `celery`
queue at `CELERY_TASK_PRIORITY_STATISTICS_SYNC = 2`: ahead of follow-up imports
and backfills (3+) on that worker. Ordinary syncs are bulk derived work, so
they never share the interactive worker's only slot with webhook scrobbles or a
manual refresh. Urgent requests (a manual Refresh, a range that has never been
built) override the queue to `interactive`, because the user is waiting. On the
minimal tier one worker consumes every queue, so priority ordering still
separates them; on the other tiers the processes do.

When an interactive browser request is active, the background task yields before
claiming its database lease or between day slices and ranges. The reconciler
finds deferred work after browsing quiets down. Snapshot publication uses one
database upsert per range to avoid a read-then-write lock upgrade.

```mermaid
flowchart TD
    W[A save, delete, import or scrobble] --> MK[mark_days or mark_aggregate]
    MK --> DB[(Dirty days and generation, in the database)]
    MK -->|on commit| Q[Queue statistics_sync_task]
    REC[Reconciler] -->|finds unfinished work| Q
    Q --> L{Lease free?}
    L -->|no, a sync is running| STOP[Return]
    L -->|yes| D[Build dirty days, today and yesterday, newest first]
    D --> H[Publish hot ranges that trail]
    H --> HV{Heavy ranges due?}
    HV -->|yes| P[Publish heavy ranges]
    HV -->|no, changes still arriving| REL[Record progress, release the lease]
    P --> REL
    REL -->|changes landed meanwhile| Q
    REL --> PAGE[The page serves the published snapshots]
```

1. Claim the database lease (a sync already running → return).
2. Read the generation and the dirty rows (with tokens).
3. Build days, newest first, in prefetched slices of
   `STATISTICS_SYNC_SLICE_DAYS`: dirty days, today and yesterday, and on a full
   sweep every day payload the cache is missing (a missing
   `stats:sync:day_epoch:{uid}` key, written without a TTL, means the cache was
   flushed). Clear each slice's dirty rows as it lands.
   Within a slice, days no more than `PREFETCH_MAX_GAP_DAYS` (31) apart share
   one prefetch, built when the first of them is reached
   (`statistics_day_builder.SpanPrefetches`). A prefetch reads every row
   between its first and last day, so a save on a day four years back used to
   read four years of plays just to rebuild it alongside today: on a
   40,000-play library 1.8 s and 28 MiB, against 0.08 s and 0.2 MiB now.
4. Publish ranges that trail: the hot ranges (Today … Last 30 Days) on every
   pass — a scrobble reaches them in seconds. The heavy ranges (Last 90 Days …
   All Time, the user's default first among them) wait until changes have been
   quiet for `STATISTICS_SYNC_HEAVY_SETTLE_SECONDS` (90 s) but never trail by
   more than `STATISTICS_SYNC_HEAVY_MAX_DELAY_SECONDS` (10 min); a new day, a
   full sweep or a manual refresh makes them due at once. On a large library
   one All Time aggregate takes ~15 s and cannot be split, which is why it is
   not rebuilt on every pass while changes keep arriving.
   Under constant change only a range or two fit after the hot ones, so heavy
   ranges overdue past the max delay take turns, longest waiting first.
   During a full sweep, a finite range whose own days are ready can publish
   before unrelated older dirty days; an incomplete range is never published.
   Each range builds any calendar day it has never built with one prefetch per
   slice first.
5. Record progress, release the lease, and queue another pass if changes landed
   meanwhile.

**It never aborts.** A snapshot built at generation *g* is still newer than the
one it replaces; a change during the sync simply causes another pass. The old
design aborted on every version change and needed a settling window to stop
restarting in a loop.

**It is bounded.** After `STATISTICS_SYNC_TASK_BUDGET_SECONDS` (10 s) it stops
at the next slice or range, queues its own continuation and returns, so a range
aggregate cannot hold a worker indefinitely and the same SQLite writer is not
occupied for a whole All Time rebuild.

A range aggregate cannot stop partway, so the budget is enforced by choosing
what to start: each finished range records its cost (`stats:sync:range_seconds`),
and a task starts a further range only if it is expected to fit in what is left.
The first range a task builds always runs, so a range dearer than a whole budget
still gets a task of its own. At each slice and range boundary the sync also
looks at the broker and yields when a webhook (0) or page refresh (1) is queued: the
worker cannot be preempted, so this is how a background sync steps aside
between slices while webhook work is waiting on the same SQLite writer. The
worst case is therefore the budget plus one range.
A sync more than 5 s over budget logs `stats_sync_overrun` naming its slowest
range; `stats_sync` carries `days` and `days_ms` for the day-building phase,
and each `stats_range_summary` carries `missing_days` and `days_ms` so the
range's own day-building can be told apart from its aggregation. A range that
is slow with `missing_days=0` is aggregation work, not a cold cache.
`phases_ms` then says which part: wall milliseconds per phase of the aggregate
as `phase:ms` pairs (`day_fetch` and `day_merge` are the walk over the day
payloads, the rest is the finish), and `days_decoded` is how many day payloads
it read.

Ranges of one pass share an in-memory memo of lookups that do not depend on
the range: the History index and the History days the highlight cards read,
and the tracker rows the cards show (loaded by `_fetch_media_objects`, and the
top-rated ones annotated with their progress totals). Nested ranges show many
of the same rows, so each row is loaded and annotated once per pass and every
range gets its own copy of it, related item included: a range's per-card
attributes (`aggregated_score`) never reach another range, and the rows the
memo keeps are never handed out. It lives for the pass only: it is never
cached and never part of a snapshot, and a pass still stops at any range
boundary. A range that follows others in a pass is cheaper than the same range
built first, so its recorded `stats:sync:range_seconds` can understate what it
costs at the start of a continuation; the first range of a task always runs,
so this can only let one range start a little late, never stop one starting.

Those rows are narrow. The cards read a few item columns (title, image, ids,
numbers), so every place that loads a row a range payload keeps defers the
wide item columns in `history_cache_utils.HISTORY_UNREAD_ITEM_FIELDS`
(`watch_providers` alone is ~146 KiB a TMDB title): `_fetch_media_objects`,
`hydrate_payload`'s `_fetch_instances`, and `stats._annotate_top_rated_media`,
including the season and episode items it prefetches under a show. The one
exception is a manual anime, manga or comic in the top-rated cards, loaded
whole because its progress total is read from its custom details. A deferred
column that something does read comes back with one query per row, so
`test_statistics_narrow_rows` fails on any such query while a range is built
or rendered. The change needs no cache or schema bump: the snapshot format
(references) is unchanged, and an entry cached with whole rows before an
upgrade renders exactly as a narrow one.

The reading rollups do not keep their titles in the payload, but they read the
same wide item table for release dates and authors. That pass projects only
`id`, `authors`, `release_datetime`, `source`, `media_type` and `media_id`
instead of loading whole rows; on a synthetic 2,000-title fixture with provider
JSON the load fell from about a second to about 25 ms, for the same authors and
release years.

The ranges do not share their walk over the day payloads. On the profiled
library (3,414 active days) the walks of every bounded range together cost
about a quarter of a second of CPU per heavy pass, against several seconds for
the rest; sharing them would mean freezing about thirty accumulators at every
range boundary, and the calendar ranges (This Week, This Month, This Year) do
not nest with the rolling ones.

A save does not share its day rebuild with History either. One dated save
queues one History refresh (the user's own style: the index, then the saved
day) and one sync (the saved day, today and yesterday in one prefetched slice,
then the hot ranges); both run on the `celery` worker. The two builders read
the same media tables for that day, but not the same rows: History hydrates
narrow model rows for what ended that day (or started that day with no end),
while the sync reads `.values()` rows overlapping the slice's span and buckets
them per day. Feeding both from one fetch would mean rewriting one builder
onto the other's row shape and putting a History build inside the sync's
lease, budget and interactive yields. Measured per save on 1k and 10k movie
libraries (`DATA-06A`, SQLite and PostgreSQL): the sync is about 200 queries
and History about 34, of which the saved day is 14 History queries against the
slice's 14 family queries. Even sharing all of that would save at most
about 9% of the combined wall time on either database. The highlights already reuse History's
published index (no query on a warm index). Outputs of both pipelines match a
fresh build of the saved day, apart from the volatile `history_version` and
`backfill.scheduled_credits`.

The highlights ("on this day") read the History day cache and keep any day they
had to build, so a History cache that keeps losing days (see the coverage repair
reasons in the log) also makes every Statistics range slower. The "today in
history" release candidate scan cannot use a date index - it matches a
month/day across every year - and a range asks for it once per media type, so
its handful of matching items is cached for
`statistics_highlights.TODAY_RELEASE_CACHE_TIMEOUT` (5 min). Every range and
media type of a sync pass then shares one scan; the random card choice is still
made per range.

Top talent (`statistics_talent._aggregate_top_talent`) reads credits without
joining `app_person`, then reads each credited person's gender and name once.
Joined, a person credited on many titles was looked up again in every 500-item
credit batch; when a range credits most known people (All Time on a large
library), one sequential read of `app_person` replaces the per-person lookups.
On a 700 MB PostgreSQL library (938k credits, 230k people) All Time went from
2.07M to 0.33M page reads with an identical payload. Page reads are the cost
that matters on a host short of memory, where each becomes a disk read.
`test_statistics_talent_person_lookup` holds both paths.

## Lease fencing — an expired worker is inert

The lease carries a fencing token (`StatisticsSyncState.lease_token`), rotated
on every claim. Every state-touching operation is fenced on it:

* **Claim** (`_claim_lease`) is one atomic `UPDATE` that installs a fresh token;
  only a free-or-expired lease (or an explicit takeover) can win it.
* **Renew** (`_renew_lease`) and **release** only match the caller's token, so
  an expired worker can neither extend a successor's lease nor release it and
  admit a third sync while the successor runs.
* **Publication** (`publish_snapshot`) runs its ownership renewal and its
  snapshot write inside one transaction, and the write itself refuses to move a
  range to an older generation (`generation__lte` update, insert on miss,
  `IntegrityError` on a lost insert race). Redis publication is not atomic
  with database commit. `load_snapshot` checks the durable generation,
  publication time and schema version before accepting a cache entry, so a
  delayed write or outer transaction rollback cannot expose the wrong
  revision. A warm read adds one indexed metadata query; the payload column
  is fetched only on a miss. Equal-generation rebuilds are distinguished by
  publication time. Status pollers also read only durable metadata; a separate
  Redis metadata copy could otherwise describe a rolled-back publication.
* **Day publication** renews ownership inside a transaction after building
  each slice, holding the state-row write lock through the cache writes and
  dirty-day clearing. A worker that lost its lease during the expensive
  build cannot overwrite its successor's days. The full-sweep epoch marker
  uses the same fence.
  This deliberately includes Redis I/O in the writer transaction: a delayed
  cache publication blocks other SQLite writers. Moving that publication
  outside the transaction is unsafe with the current shared day keys:
  a takeover can publish newer days before the old Redis write arrives, and
  a subsequent lease check cannot undo that overwrite. Snapshot publication
  avoids this race through durable revision validation; day readers do not
  have that protocol.
* **Markers** (`hot/heavy_synced_generation`, `synced_day`) advance
  monotonically (`Greatest`) and only under the caller's token, so a stale pass
  cannot regress what a successor recorded; the full-sweep clear is likewise
  fenced and bounded by the pass's start time.

A worker that loses its lease gets `status="lost_lease"` and stops touching the
user's state; the inline read path treats that like `busy` and leaves durable
work for the successor. Dirty-day clearing also checks the captured dirty
token so a newer invalidation remains queued. **Drain all old workers before
upgrading and restart them together after migration 0196.** Old workers do
not rotate or honor the fencing token; mixed-version execution does not have
the new ownership guarantees.

Regression: `app/tests/test_statistics_lease_fencing.py` drives claim/renew/
release/publication/marker schedules deterministically, including the
successor-arrives-mid-range case.

## The reconciler — why a lost message cannot strand a page

`Reconcile statistics sync` is published every 60 s on the default `celery`
queue, with no queue override in its route. A page does not await this periodic
sweep; viewer-requested urgent syncs choose the interactive lane independently.
Background-worker saturation can delay periodic recovery until capacity returns.
The sweep finds users
whose lease is free and who have dirty rows, an unsynced generation, a pending
full sweep, overdue heavy ranges, or a `synced_day` before today — and queues a
sync for each. That covers every way a sync message can go missing (a dropped
or starved message, a worker restart, a second consumer on the same Redis) and
also midnight rollover and the first build after an upgrade: users with no
state row are bootstrapped with a full sweep.

Beat gives each new reconciler message a 60-second publication lifetime
(`options.expire_seconds` for Django's database scheduler). The source-owned
canonical entry explicitly clears any previous absolute expiry (`expires=None`)
in favor of that rolling lifetime; its persisted enabled/disabled state is
preserved. These fields rely on the configured Django DatabaseScheduler, and
apply only to this canonical entry, leaving differently named legacy rows alone.
When the background worker resumes, Celery discards expired ticks before running their database
queries; the next fresh tick still finds durable unfinished work. Redis may
retain expired envelopes until a consumer discards them. This applies to new
publications; older messages without an expiry keep their original lifetime.
It does not detect duplicate Beat producers or remove legacy periodic schedules.
Routing changes also affect new publications only: previously queued messages
retain their original queue and expiry, and remain registered for consumption.

Non-urgent marks and the reconciler do not publish a second per-user sync message
while the last one is still waiting. An enqueue reserves `stats:sync:pending:{uid}`; the task
deletes it when it starts, and the marker expires after the lease window
(`STATISTICS_SYNC_LEASE_SECONDS`) if delivery was lost before that. So a busy
worker sees one queued sync per user instead of one per 60 s tick. A lost
publication becomes eligible for recovery when its marker expires and a fresh
tick can run. The 5-second gate also coalesces rapid marks. Urgent viewer
requests bypass the pending marker and use the interactive queue.

## The read path

`statistics_cache.get_statistics_data` loads the snapshot (cache, then
database). Stale → `ensure_sync` (gated, idempotent) and serve it anyway. None
→ an empty payload with `statistics_building=True`, and an urgent sync.
`/api/cache-status/` reports the snapshot and never touches a running sync.

A **custom range** (any dates that are not a predefined range, on web and in
`/api/v1/statistics/overview/`) has no snapshot. It is added up from its day
payloads, which for a full history at 10k items is seconds of web CPU, so
`statistics_cache._custom_range_result` remembers the result for 15 minutes
under a token made of what makes a snapshot stale: the change generation, the
local day and timezone, the snapshot and day schema versions, plus the dates
and the user preferences the aggregate reads. Any mark (`mark_days`,
`mark_aggregate`, preference changes) therefore reaches the next load with no
invalidation of its own. The comparison period's minutes are remembered the
same way. A result is not kept when a day payload was missing (the background
build that fills it in marks nothing), while a bulk import runs (its marks
are deferred) or while a full sweep is pending (it rebuilds day payloads
without a mark). Each user keeps one entry per kind, so a new range replaces the
last. A second request for the same range while the first is computing waits
for it (`cache_utils.wait_for_build`) instead of computing it again. The walk
also reports the days it found missing, so scheduling their background build
no longer reads the whole range a second time.

Eager/test mode (`CELERY_TASK_ALWAYS_EAGER` or `TESTING`) has no worker, so the
read path rebuilds the requested range inline and `ensure_sync` is a no-op.
Custom ranges and the comparison-period minutes build their missing days the
way the sync does (`statistics_cache._eager_day_builder` →
`statistics_sync._build_days`, one range-wide prefetch per slice), not one day
at a time; the day payloads and stored rows are the same
(`app/tests/test_statistics_eager_day_builds.py`). An empty library's page went
from about 9,000 queries to under 500. The prefetch also carries audiobook
listening minutes, so a prefetched day issues no query of its own. Tests that exercise the real queueing override both settings and patch
`app.tasks_interactive.statistics_sync_task.apply_async`
(`app/tests/test_statistics_sync.py`).

### Media-type scoped API reads

Both `GET /api/statistics/` (legacy) and
`GET /api/v1/statistics/overview/` accept an optional `media_type` query
parameter: one statistics bucket (`tv`, `movie`, `anime`, `manga`, `game`,
`boardgame`, `podcast`, `video`, `music`, `book`, `comic`). Omitted means every
type and ignores the saved Statistics filter; an unknown, comma-separated or
empty value returns 400 with `valid_values`. The parameter is request-scoped
and never written as a preference.

The legacy view filters its `get_user_media` buckets before building counts,
charts, ratings and the timeline, and passes the bucket to
`get_filtered_historical_data` so activity counts only that type's history
(TV-backed anime follows the grouped-anime and configured split rules). The
overview projects the already-loaded range payload with
`app/statistics_scope.py`: per-type buckets are reduced, combined entries are
replaced by the selected type's values, and sections for other types are
emptied. Aggregates the payload only stores cross-type are rebuilt from the
same inputs the page uses: talent is re-aggregated with
`_aggregate_top_talent(media_type=...)`, goals are limited with
`build_goal_cards(..., media_types=[type])`, and attribution uses the shared
per-type history, summary, score and ranking buckets. The published snapshot is
not mutated and range cache keys do not change, so an unfiltered request after
a filtered one still returns the full payload. Example:
`/api/v1/statistics/overview/?start_date=all&end_date=all&media_type=movie`
returns only movie distribution, score, ranking, heatmap, consumption, goal
and insight entries; `media_types.selected` still reports the saved UI filter.
The MCP `get_statistics` tool forwards the same parameter. The separate
`/api/v1/statistics/talent/` fragment still serves its all-media talent
section; a filtered overview is the scoped talent source.

### Person pages

A person page shows "N tracked plays" and the time watched per title. Those
come from one watched-item context per user: every play in the library, built
by `statistics_talent._build_person_talent_context`. The page renders what is
stored and never waits for background work.
`statistics_cache.get_ready_person_talent_totals` reads the totals, or the
context for the current history version, from the cache. When that context is
missing it queues `Build person talent context` once per history version and
uses the last built context instead, so the numbers trail a new play by one
build. With nothing built yet the page shows "Counting plays"; the web page asks
again every 3 s (`?talent=1`, cache reads only, at most 40 times) and swaps in
the hero and credits once ready, and the Expo screen re-requests on
`talentPending`. Before this, the page built the context inline: 30 to 220 s on
a large library on spinning disks, almost all of it SQLite reading rows, which
the request timer now reports as `db_fetch_ms`.

## Manual refresh

`request_manual_refresh(user, range_name)` marks every day in that range dirty,
requests a full sweep (so the heavy ranges are due too), and queues an urgent
sync on the interactive lane, since the user is waiting on it. It no longer
throws away every day payload the user has.

## What marks changes

The range snapshot contains the Top Content and Top Interests rankings. Content
uses the same merged activity totals as the charts and applies the range to
rating dates. Interest totals retain per-type membership for media filters,
with up to 20 ranked contributors per group referenced through a shared row
table. Studio groups also carry their full canonical title set and best credit
rank, so the shared client merge can collapse studios with identical
contributions without trusting the truncated contributor list. Personal tag assignments, renames and removals mark the range aggregates
without rebuilding day rows.

Average Rating uses the same range population as the score distribution: the
canonical titles in the activity range, including qualifying titles with no
tracked duration. A stored zero is a rating; a null score is not. The exact
distribution retains fractional scores alongside the older integer buckets.
Top Rated instead uses the date the score was given and remains a separate
ranking.

The shared interest dimensions also produce rating groups. Each group stores
the complete score sum in tenths and the number of canonical rated titles,
before retaining its highest 20 contributors per media type. The client merges
sums and counts across selected types before ranking, and shows the sample
size. Time and rating contributors have separate tables. Collection platform
choices take precedence over a single catalog platform; ambiguous catalog
platforms are omitted. Snapshot reads refresh artwork for both tables without
recalculating groups when a dropdown changes.

Signals (`app/signals.py`, `_handle_media_cache_change`) mark the days a media
row touched; a change with no day marks the aggregate. A `pre_save`/`post_save`
pair marks the day a Movie, Music, Podcast, Game, BoardGame, Anime, Manga, Book,
Comic or VideoPlay entry moved *away* from (Episode already did this). Video
plays written in bulk (a YouTube sync page, a Takeout import) collect their
marks in `signals.batch_video_play_changes` and mark each touched day once
per batch instead of once per play (#2327). Audiobook listening
sessions (`BookListeningSession`) mark the day they started on, since Statistics
reports their minutes apart from page counts. Paths without
signals mark explicitly: generic imports
(`invalidate_all_statistics_days`), the TV and season completion fan-outs,
episode-order remaps, music track relinks and TV provider migrations.

A recurring poll must not use that blanket drop: one changed row would send
thousands of days back to the sync, and the next poll arrives before it has
caught up. Importers listed in `DAY_SCOPED_IMPORTERS`
(`integrations/tasks/_media_imports.py`) write through the ORM (signals mark the
day, including the day a moved row left, for History as well as Statistics),
through `helpers.bulk_create_media`, or through a bulk write they report with
`helpers.note_bulk_rows`. The task then calls `helpers.publish_bulk_rows` to
refresh just those days in History and Statistics (undated rows re-aggregate),
and `coalesce_import_changes` drops the full sweep it requested up front.
A write that moves rows between libraries (Stremio promoting a show to grouped
anime) calls `helpers.note_full_refresh()`, which falls back to the blanket drop.

A poll whose upstream has not changed must write nothing and count nothing as
imported: `coalesce_import_changes` then restores the generation it bumped up
front, and the task skips its calendar reload. Count only rows the run actually
wrote; report rows it looked at and left alone as `unchanged`, a metric key
that is not imported media. `integrations/tests/test_recurring_sync_no_change.py`
(tagged `slow`) runs every recurring importer twice against the same fake
upstream and holds that line.

Not in the list: Trakt (its durable, resumable import publishes through
`durable.publish_pending`, which still drops everything) and the one-off file
importers, where a full refresh after a big upload is what the user expects.
Add an importer only after checking that every write it makes takes one of the
paths above.

If you add a write path that bypasses signals (`bulk_create`, `bulk_update`,
`queryset.update`) on anything Statistics reads, mark it, and add its row to
`src/app/bulk_write_refresh.py` (`app.tests.test_bulk_write_refresh` fails
until you do).

## Retired

`statistics_refresh_run.py`, the refresh lock, the Redis dirty list, the
per-user `history_version` as a freshness token (it remains only as the change
token for the per-person talent caches), `STATISTICS_REFRESH_CHUNK_*`,
`STATISTICS_REFRESH_RUN_LEASE`, `STATISTICS_HISTORY_DEBOUNCE_SECONDS` and
`CELERY_TASK_PRIORITY_STATISTICS_CONTINUATION`. The task names
`app.tasks.refresh_statistics_cache_task` and
`app.tasks.continue_statistics_refresh_task` stay registered for one release and
run a sync, so messages queued by the previous version drain cleanly.

## #1272 — what went wrong

The reporter's worker logged the START of two refresh runs but never received
a chunk continuation, so neither run finished. Every further Refresh only
recorded a follow-up against the still-live lock, and the page polled until its
180 s timeout. Nothing could recover it: progress depended on each
self-published continuation arriving, and no periodic task looked for stuck
runs. Separately, `cache_status` deleted a live run's lock whenever the
published entry looked fresh, and the next chunk aborted silently. The sync
above has no message whose loss matters, and polling never touches it.

## Log lines

| Line | Meaning |
| --- | --- |
| `stats_mark user_id days reason` | a change was recorded |
| `stats_sync user_id status ranges elapsed_ms` | a sync pass ended (`done`, `continued`, `busy`, `lost_lease`) |
| `stats_range_summary user_id range generation elapsed_ms missing_days days_ms days_decoded phases_ms` | one range published (`days_ms` is the day-building part of `elapsed_ms`; `phases_ms` splits the aggregate) |
| `stats_snapshot_superseded user_id range generation` | a publish was skipped: a newer generation is already out |
| `stats_reconcile candidates queued` | the reconciler found unfinished work |
| `stats_sync_enqueue_failed` | the broker refused a sync; the reconciler will retry |

`StatisticsSyncState.last_error` holds the last exception a sync raised.


The [YouTube duration sweep](../integrations/youtube-history.md#watch-time-and-evidence)
updates per-play watch estimates on the default worker. It dirties the days
whose estimates changed, so Statistics, goals and top content use the same
duration even when a filter hides the surrounding evidence.

## Game time allocation

A game entry's time lands on days one way, and every figure reads that one
allocation: the period total and chart, the per-title ranking, the daily
activity count, and the genre and decade splits.

- **No recorded progress, both dates set:** the elapsed interval, clipped to
  each calendar day it covers. This is exact to the interval, not to sessions.
- **Recorded progress:** the cumulative minutes land whole on the completion
  date. The record is not a session log, so spreading it across start and end
  would invent history.

Lifetime totals do not change. A year can differ from earlier builds when an
entry with recorded progress started in one year and ended in another. Media
Story diagnostics list any candidate larger than the total it is a share of
(`reconciliationFailures` per period); the displayed share is never clamped.

## Share and export

The Share or export menu on Statistics offers Share as Text and Share as CSV. Choosing one shows the whole document in a preview, and the preview's buttons copy it, download it (web) or open the system share sheet. The menu produces one Markdown or CSV document
for the selected range and media filter (`app/statistics_export.py`; web
`/statistics/export`, native `/api/v1/statistics/export/`). It reads the same
snapshot the page reads and walks every key it finds, so a statistic added to
the snapshot later is exported with no change to the export. Only the layout and
artwork keys in `PRESENTATION_KEYS` are left out, each with a stated reason, and
identifiers, links and image keys are dropped by name. A multi-year range adds
one labelled section per calendar year, clipped to the range and marked partial
when it does not cover the whole year; All Time uses each year with activity.

Intentional limits are written into the document: ranked lists keep the top
`RANKING_LIMIT` per media type because that is what the snapshot stores, and a
year or range still being built is marked so the export can be repeated.

