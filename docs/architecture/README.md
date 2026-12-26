# Architecture

How Floppy works, one subject per page. Each page records a contract: what the
code promises, why, and which test or check holds it. Where a page and the code
disagree, the code wins and the page should be fixed.

New here? Read this page, then the [code map](code-map.md), which says which
module owns each subject and where new code goes.

## The system at a glance

Floppy normally runs as one container. `supervisord` starts every process in it.

```mermaid
flowchart LR
    subgraph clients [Who talks to Floppy]
        WEB[Browser and PWA]
        APP[Expo app on iOS and Android]
        API[API clients and MCP]
        MS[Media servers]
    end
    subgraph box [One container, run by supervisord]
        NG[nginx, also serves static files]
        GU[gunicorn running Django]
        CI[Celery worker, interactive queue]
        CB[Celery worker, celery queue and beat]
        CD[Celery worker, discover queue]
    end
    RD[(Redis: task broker and cache)]
    DB[(SQLite, or PostgreSQL when DB_HOST is set)]
    EXT[Metadata providers and sync destinations]

    WEB --> NG
    APP --> NG
    API --> NG
    MS -->|webhooks| NG
    NG --> GU
    GU --> DB
    GU -->|queue tasks, read cache| RD
    RD --> CI
    RD --> CB
    RD --> CD
    CI --> DB
    CB --> DB
    CD --> DB
    CI --> EXT
    CB --> EXT
    CD --> EXT
```

- The web process answers quickly and hands slow work to a worker. See
  [request priority](request-priority.md) and [webhook delivery](webhook-delivery.md).
- The `interactive` queue is only for work a person is waiting on. Everything
  else goes on the `celery` queue. On the smallest hosts one worker reads every
  queue and task priority keeps the order.
- The cache can be lost at any time. State that must survive is in the database
  ([statistics sync](statistics-sync.md), [watched-state sync](watched-state-sync.md)).

## Why each piece is there

Each row says what the piece does in Floppy and what that means for a change you make.

| Piece | What it does here | What follows from it |
|---|---|---|
| Django | Renders pages on the server and owns the data model, permissions, sign-in and the REST API | A page is usable before any script loads. Permissions and the colour theme are decided on the server, never in the browser ([theming.md](theming.md)) |
| SQLite (default) | Holds all lasting data in one file. No database service to run | Only one write runs at a time, so a long write blocks every other write. Bulk work is done in bounded chunks ([calendar-reload.md](calendar-reload.md)), and startup checks the file before migrating ([sqlite-startup.md](sqlite-startup.md)) |
| PostgreSQL | Replaces SQLite when `DB_HOST` is set, or with the bundled deployment ([deployment-bundled.md](../deployment-bundled.md)) | Every query and migration must work on both databases. CI replays upgrades on both |
| Redis as cache | Keeps rebuilt results: rendered lists, Home rows, Statistics days, provider replies | Redis may drop any entry when memory is short. Anything that must not be lost goes in the database, which is why Statistics keeps its dirty days there ([statistics-sync.md](statistics-sync.md)) |
| Redis as task queue | Holds Celery tasks until a worker takes them | After a webhook is answered, the queued message is the only copy of the event, so its task must be safe to run twice ([webhook-delivery.md](webhook-delivery.md)) |
| Celery | Runs what a request cannot wait for: webhooks, imports, scheduled syncs, Statistics | There are three queues. `interactive` is only for work a person is waiting on; anything else put there delays webhooks. Background tasks give way to live requests ([request-priority.md](request-priority.md)) |
| gunicorn | Runs Django on a few threads: two to four requests at a time by default | A connection that stays open takes one of those places. This is why open pages poll and do not hold a stream ([live-updates.md](live-updates.md)), and why slow reads wait in lanes |
| nginx | Serves static files and passes the rest to gunicorn, adding the client address | Running gunicorn alone gives unstyled pages and a refused sign-in. Use Django's `runserver` for local work |
| supervisord | Starts the processes above. How many workers run depends on the host's memory and CPU | On the smallest hosts one worker reads every queue, so task priority, not a separate process, keeps webhooks first |
| htmx and Alpine | Drive the pages that are still server-rendered: partial updates and small interactions | These pages are being moved to shared components. A page swapped in place must clean up its own timers and listeners ([in-place-navigation.md](in-place-navigation.md)) |
| React Native Web and Expo | One set of components in `frontend/ui/`, shown on the web inside server pages and in the iOS and Android app | A shared component uses `react-native` primitives and no browser API, and a change must land on all three platforms ([ui-modernization.md](ui-modernization.md)). The built bundles are not committed: run `npm run build:ui` |
| Tailwind CSS | Styles the server-rendered pages. The built stylesheet is committed | Running Floppy needs no CSS build. A class that is not yet in the stylesheet does nothing until Tailwind is run again |

## What happens after a change

A play, a status change or an import is one write, followed by several
follow-ups. Each follow-up has its own page.

```mermaid
flowchart TD
    SRC[Web form, REST API, webhook or import] --> WR[Write to the database]
    WR --> ST[Mark Statistics days dirty]
    WR --> VC[Clear the user's view caches]
    WR --> LS[Move the user's change stamp]
    WR --> WS[Record a watched-state change]
    ST --> SY[Background sync rebuilds days and ranges]
    LS --> PG[Open pages notice on their next check and redraw]
    WS --> OUT[Outbox delivers it to media servers set up to sync]
```

| Follow-up | Page |
|---|---|
| Statistics days and ranges | [statistics-sync.md](statistics-sync.md) |
| Media list, Home and time-left caches | [view-caches.md](view-caches.md) |
| Open pages finding out | [live-updates.md](live-updates.md) |
| Telling a media server | [watched-state-sync.md](watched-state-sync.md), [rating-sync.md](rating-sync.md) |

## One interface, three platforms

```mermaid
flowchart LR
    DJ[Django views and templates] -->|props| IS[React parts inside server pages]
    DJ -->|REST API| EX[Expo app screens]
    SH[Shared components in frontend/ui] --> IS
    SH --> EX
    IS --> W[Web and PWA]
    EX --> N[iOS and Android]
```

Presentation is written once in `frontend/ui/` and used by the web pages and the
Expo app. Server pages still exist for parts that have not moved yet. The rules
are in [ui-modernization.md](ui-modernization.md).

## The pages

### Start here

| Page | What it explains |
|---|---|
| [code-map.md](code-map.md) | Which module owns each subject, where new code goes, what to search before adding a helper |

### Requests, memory and logs

| Page | What it explains |
|---|---|
| [request-priority.md](request-priority.md) | Which requests wait for which, and how background work yields to them |
| [stalled-requests.md](stalled-requests.md) | The watchdog that logs a request that hangs or whose worker is killed |
| [live-updates.md](live-updates.md) | How an open page checks for changes or waits for a job: one poller and a change stamp |
| [in-place-navigation.md](in-place-navigation.md) | Swapping a page in place with `hx-boost`, what a page must clean up, when not to use it |
| [view-caches.md](view-caches.md) | The media list, Home, genre-count and time-left caches, and the one function that clears them |
| [memory-envelope.md](memory-envelope.md) | The peak memory Floppy reaches during routine jobs, and what bounds it |
| [history-memory.md](history-memory.md) | What a History request costs a web worker and which paths are still unbounded |
| [log-levels.md](log-levels.md) | What each log level means, and the start and finish lines that make a hang visible |
| [log-redaction.md](log-redaction.md) | Where credentials are removed from log output, and what the rules do not cover |

### Database and startup

| Page | What it explains |
|---|---|
| [sqlite-startup.md](sqlite-startup.md) | What is checked before Floppy starts, snapshots before migrations, verification while serving |
| [sqlite-runtime-safety.md](sqlite-runtime-safety.md) | SQLite settings at run time, including the guard against WAL-reset corruption |
| [sqlite-recovery-decisions.md](sqlite-recovery-decisions.md) | How a broken relationship is repaired, and why "keep and start" was retired |
| [provider-storage-safety.md](provider-storage-safety.md) | Which database fields are bounded and which hold provider text of any length |

### Library data and its rules

| Page | What it explains |
|---|---|
| [library-query.md](library-query.md) | The one engine behind the media list, list API, smart lists and Home shelves |
| [status-rules.md](status-rules.md) | How a season's and a show's status is decided |
| [catalog-identity.md](catalog-identity.md) | Permanent addresses for movies, shows, seasons and episodes |
| [favorites.md](favorites.md) | A favorite is membership of one reserved tag, not a separate store |
| [media-associations.md](media-associations.md) | Personal links from one tracked item to related titles and people |
| [podcast-plays.md](podcast-plays.md) | What a podcast listen is, and the one service that writes it |
| [music-listen-hooks.md](music-listen-hooks.md) | The signal fired once for each completed music scrobble |
| [calendar-reload.md](calendar-reload.md) | How a calendar reload is split into bounded chunks |

### Statistics

| Page | What it explains |
|---|---|
| [statistics-sync.md](statistics-sync.md) | Dirty days, range snapshots and the background sync that keeps the page warm |
| [statistics-payload.md](statistics-payload.md) | What the first Statistics response carries and what is fetched later |

### Integrations and the API

| Page | What it explains |
|---|---|
| [webhook-delivery.md](webhook-delivery.md) | From a media server's webhook to a saved play: queueing, retries, ordering, expected delay |
| [webhook-write-rules.md](webhook-write-rules.md) | Which webhook events may create or change tracking rows |
| [connection-health.md](connection-health.md) | When an account is marked disconnected, and how it recovers |
| [watched-state-sync.md](watched-state-sync.md) | How watched state moves between Floppy and a media server without losing history |
| [rating-sync.md](rating-sync.md) | Sending ratings back to a service through the same outbox |
| [bidirectional-sync-services.md](bidirectional-sync-services.md) | Which services can be synced back to, and why not for the others |
| [api-scopes.md](api-scopes.md) | What an integration token may reach, and what a new endpoint must declare |
| [outbound-fetch.md](outbound-fetch.md) | The safety checks on fetching a URL a user typed in |
| [portable-export.md](portable-export.md) | The read-only export archive, and how it differs from the restorable backup |

### Providers, artwork and offline use

| Page | What it explains |
|---|---|
| [provider-settings.md](provider-settings.md) | How Settings is organized around services, and where metadata values come from |
| [provider-credential-consumers.md](provider-credential-consumers.md) | Inventory of where provider credentials are loaded and used |
| [provider-offline.md](provider-offline.md) | What still works when the server is up but a metadata provider is not |
| [game-artwork.md](game-artwork.md) | Where a game's logo and backdrop come from, and in which order |
| [local-covers.md](local-covers.md) | Covers a person uploads, links or picks: storage, limits, permissions |
| [local-archive.md](local-archive.md) | Keeping metadata and artwork of tracked media on disk (`LOCAL_ARCHIVE`) |

### Interface

| Page | What it explains |
|---|---|
| [ui-modernization.md](ui-modernization.md) | The move to shared React components for web, iOS and Android, and its checks |
| [ui-design-components.md](ui-design-components.md) | How each component should look |
| [ui-design-layouts.md](ui-design-layouts.md) | How components are arranged into sections and pages |
| [media-card.md](media-card.md) | The one media card, and what may differ between the pages that show it |
| [theming.md](theming.md) | How a colour theme is resolved on the server, and the states a colour change must hold in |
| [device-poses.md](device-poses.md) | Writing a layout for a fold and orientation instead of a screen size |
| [platform-adaptation.md](platform-adaptation.md) | What belongs to shared presentation and what to a platform adapter |
| [now-playing-surfaces.md](now-playing-surfaces.md) | Now Playing on the Lock Screen, Dynamic Island and Android Live Updates |

### Build, tests and merging

| Page | What it explains |
|---|---|
| [build-inputs.md](build-inputs.md) | Vendored browser libraries and installer downloads that the lockfiles do not cover |
| [test-suite-cost.md](test-suite-cost.md) | What the test suite costs, how it is split into shards, the saved test database |
| [merge-train-throughput.md](merge-train-throughput.md) | How approved PRs are kept up to date and merged |

## Adding a page

Add the page to the matching table above, with one line saying what it explains.
A page that describes a sequence, a state or a decision should carry a Mermaid
diagram next to the text. A page that is a list of rules or a table does not
need one.
