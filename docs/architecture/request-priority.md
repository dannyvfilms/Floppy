# Request priority

What a person is waiting on goes first. Everything else can wait.

A Gunicorn worker has a few threads and no notion of priority. After a restart
on a slow disk, Home rows the user had already left and a calendar app polling
its feed held every thread, and a Check-in waited about 30 seconds.

## Request lanes (`app/request_lanes.py`)

| Lane | Requests | At once, per worker |
| --- | --- | --- |
| write | Anything not GET, HEAD, OPTIONS or PROPFIND | never held |
| page | Home rows | `REQUEST_PAGE_LANE_SLOTS` (2) |
| feed | Calendar feed, list RSS and JSON | `REQUEST_FEED_LANE_SLOTS` (1) |
| read | Every other GET | the host's Gunicorn thread budget |

- Gunicorn runs `GUNICORN_WAITING_THREADS` (8) more threads than that budget,
  so waiting requests do not use up the threads a write needs.
- Page and feed requests also wait while a write is running.
- A waiting request whose client has gone is dropped with status 499, before it
  touches the database.
- No request waits longer than `REQUEST_LANE_MAX_WAIT_SECONDS` (20); after that
  it runs anyway. Lanes delay work, they never refuse it.
- The wait shows as `lane_ms` in `slow_request` and `Server-Timing`.
- `REQUEST_PRIORITY_ENABLED=False` turns lanes off.

```mermaid
flowchart TD
    R[Request] --> L{Lane}
    L -->|write| RUN[Run]
    L -->|read| Q1{Thread budget free?}
    L -->|page or feed| Q2{Lane slot free and no write running?}
    Q1 -->|yes| RUN
    Q2 -->|yes| RUN
    Q1 -->|no| W[Wait]
    Q2 -->|no| W
    W -->|a place frees| RUN
    W -->|20 s passed| RUN
    W -->|client has gone| X[Dropped with 499]
```

When adding an endpoint that is polled by another program, or that a page loads
after it is already usable, add it to `LANE_PATTERNS`.

## Background work yields

Each running request (feed polls aside) holds a shared `flock`. The kernel
drops it if the process dies, so it cannot stick.

- The database cache warmer stops between chunks while a request is running
  (`DB_WARM_MAX_YIELD_SECONDS`, 600, in total).
- A queued Celery task waits up to `BACKGROUND_TASK_MAX_YIELD_SECONDS` (30)
  before it starts. Tasks on the `interactive` queue never wait.

A task that is already running is not paused. A long task that reads a lot
should call `request_lanes.wait_for_quiet` between batches.

The SQLite verification slice runs without Django, so it reads the same
`REQUEST_PRIORITY_DIR` setting and probes the same `floppy-foreground.lock`
marker directly. It pauses between verification units and between page-sweep
chunks while a request holds the marker, then continues after its own bounded
wait so a busy server cannot starve verification.

## Reproducing slow-disk behaviour

`scripts/slow_disk_repro.py` boots the image against a copy of a real database
with the Docker VM's disk throttled (150 reads and writes per second,
100 MB/s) and the page cache dropped, replays Home rows, a calendar poll and a
game page, and times a Check-in. A spinning disk is the test instrument: costs
a fast disk hides become seconds.

```bash
python3 scripts/slow_disk_repro.py --db src/db/db.sqlite3 --build --prepare
```

```bash
python3 scripts/slow_disk_repro.py --build --runs 3 --label after
```

`--quiet` removes the competing requests, which separates queueing from the
Check-in's own cost.
