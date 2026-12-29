# Library query engine

`src/app/library_query/` is the one engine for list-shaped library surfaces.
A surface describes what it wants as a `LibraryQuery` and asks
`LibraryQueryExecutor` for a page:

| Surface | Entry point |
|---|---|
| Web media list | `app.media_list_views.media_list` |
| Media-list API, including the all-types root endpoint | `app.media_list_filters.get_media_list_entries` |
| Smart-list membership: full sync, incremental sync, live matches | `lists.smart_rules` |
| Smart and custom list pages | `lists.views_helpers.paginate_list_items` |
| Home library shelves and list shelves | `users.home_screen._library_row_window`, `_custom_list_row_window` |

It replaced four implementations, each with its own filters, sorts and
pagination. Because of that, a performance fix in one (#691, #1004) missed
the others (#1248), and their semantics drifted apart.

The engine also pages separate entries by tracker row. Several specialized surfaces keep their own ordering or pagination:

- TV's "time left" order, which is grouped and caches its own order. It takes
  its filtered candidates from the engine as item ids and reads the menu
  columns as `item_values_for_menu` rows, so a cold build does not hydrate a
  tracker and item per show. It ranks those candidates from grouped rows
  (`app.tv_show_facts`, `app.tv_sort.build_time_left_records`), not from
  hydrated seasons and plays, reads each show's released breakdown once, and
  reuses that ranking result for the page's progress annotation. Its groups put
  a caught-up show after the shows still in progress, where the API and Home
  (episodes left) put it first. Shows with nothing known stay last in both
  directions;
- the podcast show view;
- the music artist and album views;
- Home's "recently unrated" shelf, which is bounded by its time window.

## Contract

- **Videos Title comparisons** use `title` and `title_mode` against the stored
  title without regard to case. The results and Select all matching combine
  Title with Channel and the other filters. The existing `search` parameter
  still searches across titles and provider IDs.
- **Video format is its own filter.** `video_format` matches the shared
  item's canonical class (`short`, `regular`, `live`, `archive`) from
  `app.services.video_format`; `unknown` matches videos with no class yet
  (blank on the item), never other media types. It is separate from
  `format`, which matches a collected copy's format, so the two never
  cross-match. The filter is SQL, so it applies before pagination on the
  web list, the API and smart-list membership alike.

- **Alphabet selection is web view state.** The optional `initial` URL parameter
  selects an ASCII letter, `0-9`, or `other`; empty/invalid values mean All. SQL
  reads the viewer's preferred displayed title with its existing fallback order,
  before counting and pagination. Separate-entry/time-left orders and named
  artist/album/podcast trackers apply the same buckets before their own paging;
  cached variants include the initial and title preference. List pages narrow
  their authorized, resolved membership (including smart-list unions) without
  changing saved rules. It is not an API parameter or a persisted smart rule.
  The numeric control displays `#` before A, while submitting the existing `0-9`
  value. The other control displays the first actual glyph from its authorized
  title scope while submitting `other`; its representative title is read as one
  narrow value, with no library-wide model hydration. List scopes retain viewer
  title preferences independently of the owner's tracking data.
- **Candidates are `Item` rows.** Tracker state (status, score, dates) is read
  through subqueries, so an item is one candidate however many tracker rows
  (repeat viewings) it has.
  - `trackers.tracker_sources` is the one place that maps a library to its
    tracker model, including anime-library routing.
- **Grouped video pages count title identities.** Apply viewer permissions,
  library bucket and filters to physical Items first. In the requested ordering
  the first qualifying Item represents each effective Floppy title. A descending
  score, progress or last-watched sort therefore picks the highest score, most
  progress or latest activity among the eligible source Items. Ascending picks
  the lowest or earliest. The existing title, season, episode and Item ID ties
  also select the representative when the sort values agree. SQL selects the
  first row per identity before the page offset. Python ranks the qualifying
  candidates in batches and reduces them in the same order. Only title links
  affect this grouping. Edition and part relationships keep their own meaning.
- **Separate entries retain their tracker and Item IDs.** Where supported, the
  web and Expo gear save the same per-library preference. REST takes
  `separate_entries=1`. Status, score and date ranges must fit one tracker's
  record. The list returns its `entry_id` and original Item `id`. Use both to
  edit that record with `.../history/<entry_id>/?tracker_item_id=<id>`. This
  distinguishes a Movie tracker from a MoviePlay with the same integer ID.
  Select-all returns the displayed physical Item IDs in either view. Smart-list
  membership likewise continues to reference physical Items.
- **Membership is an uncorrelated `pk IN (…)`.** A correlated `EXISTS` makes
  SQLite walk every user's items; on the real library that took 35 s instead
  of 0.05 s.
  - Search supplies an owner-scoped set of tracked and collected item ids,
    including shows with collected episodes, before matching titles. Typeahead
    reads those items without hydrating tracker, season or episode graphs.
  - Collected-episode lookup starts at the owner's collection index. Its
    media-type expression prevents SQLite from scanning the entire episode
    catalogue and probing ownership once per episode.
- **Per-item subqueries go through the item's own rows.** Examples are latest
  status, score and "newest row" sorts. `TrackerSource.item_rows` compares the
  owner as `owner + 0`. Without that, SQLite (which has no statistics here)
  picks the `(user, created_at)` index and scans all of the user's rows for
  every item.
- **`page(offset, limit)` returns ordered `Item`s and the total.** Decorating
  them is the surface's job, and it only ever handles one page. Decorating
  means tracker rows (`media_list_entries_for_items`), card art and progress.
- **`ids()`, `contains()` and `matches()` serve smart-list membership.**
  `matches()` returns a `pk` subquery when every filter is SQL, so a scope can
  be passed on without loading it.
  Membership is stored as `CustomListItem` rows, and every reader of a smart
  list (list page, Home shelf, lists API, CSV export, RSS and arr feeds)
  calls `lists.tasks.schedule_smart_list_sync` before answering from them.
  That queues one debounced full sync per list per minute on the default
  queue, so readers other than the app's own pages converge too, including
  date-relative rules that change with no write. A list nobody reads is not
  refreshed; there is no periodic job.
- **One ordering everywhere.** The sort value comes first, with nulls last.
  Ties then go to the lower-cased title, season, episode and id, all in the
  requested direction (`executor.tie_breakers`). Equal values cannot move
  between pages.
  - `random` is a seeded hash of the id. Home carries the seed through
    load-more.
  - **"Last Watched" is activity; "End Date" is completion.** The media list
    and Home map their `end_date` choice to the `last_watched` key, which uses
    `end_date` when set and `progressed_at` otherwise, so an in-progress item
    sorts by when it was last played. Two rows contribute no activity: a
    completed row without a watch date, and a planned row with no progress
    recorded (#1797) — the latter was never played, and its progress time is
    its creation time, so counting it would push a just-added planned title
    above titles actually in progress. Custom list detail keeps `end_date` as
    the literal completion date because its label says "End Date". The API
    accepts both: `end_date` is unchanged, `last_watched` is opt-in.
  - **"Activity & Releases" is the later of activity and release.** Its value
    is the most recent of the Last Watched activity and the latest eligible
    release that has already occurred: for a show, the latest released
    episode past its watch progress (dropped seasons, future and undated
    episodes never count, `attach_episode_queue`'s eligible set); for a
    season, the same within the season; for other media, the item's release
    date once released. Generic metadata writes are not activity, and a
    future release cannot promote an item. Types that store their dates
    compute it in SQL; shows and seasons price their episodes in the batched
    scan, as the next-episode air date does.

## Two paths, derived rather than listed

A query runs on the SQL path when its sort has a SQL form and no active filter
needs Python. A sort's SQL form is either `sql` (one value) or `sql_order`
(composite keys over annotations). No list of "SQL-safe" filters is kept.

```mermaid
flowchart TD
    Q[LibraryQuery] --> D{"Sort has a SQL form, and no active filter needs Python?"}
    D -->|yes| S["SQL path: filter, order, count and page in the database"]
    D -->|no| N["Scan path: SQL conditions narrow the candidates first"]
    N --> B[Read the rest in batches, keep a compact rank row per match]
    B --> O[Rank in Python]
    S --> P[One page of results]
    O --> P
```

- **SQL path:** filtering, ordering, `COUNT` and `LIMIT`/`OFFSET` all run in
  the database.
- **Scan path:** every SQL condition narrows the candidates first. The rest
  are read in batches of `DEFAULT_BATCH_SIZE`, keeping only a compact rank row
  per match.
  - Tracker rows are loaded only when a predicate or sort needs them. They
    come one batch at a time, with the same prefetches and aggregation Home
    and the list use.
  - Filters can declare a per-batch `prepare` step for bulk annotation.
  - A show's tracker row is attached as grouped facts
    (`app.tv_show_facts.TrackedShow`: four value queries a batch, no season,
    play or event model) when every Python sort and filter of the query
    declares `tv_facts`. Home's Up Next, upcoming, recent, completion and
    episodes-left orders, the caught-up filter, and the library's progress,
    plays, start date, end date, last watched, runtime, time watched and
    (API) time-left orders do: a show has one tracker row, and those values
    are its `TV` properties. Runtime and time watched also prefill the
    episode runtime index for the batch. Any other reader of the tracker row
    keeps the hydrated graph for the whole scan.
  - A movie's tracker rows are attached as `app.movie_rows.MovieRow` (one
    value query a batch, no model) when the sort declares `movie_rows`
    (runtime, time watched) and no filter reads the tracker.
  - A sort whose Python value reads only the item (`item_only`: time to
    beat, author) loads no tracker row at all.
  - Memory is bounded by the batch and the page. Computing values in Python is
    still one pass over the narrowed candidates.

Home caches a Python-ordered shelf's id order for longer than the rendered
section, so "load more" and a warm revisit cost one page. A random shelf keeps
the short row lifetime: each new seed is a different order.

### Display levels on mixed Home shelves

An All Media library row stores selected families in `filters.media_types` and
one display level per hierarchical family in `filters.media_subviews`. TV can
show shows, seasons or episodes; music can show artists, albums or tracks;
podcasts can show shows or episodes. Missing selections preserve the original
mixed-row defaults: TV shows, music tracks and podcast episodes. The dedicated
music and podcast row defaults are independent.

Ordinary mixed shelves retain the normal executor path. A shelf with another
display level uses `users.home_mixed_rows`: item sources contribute the engine's
compact `rank_rows()` values, and Home's existing album, artist and podcast-show
adapters contribute equivalent ranks from batches of their trackers. One global
order uses nulls last, stable entity identities and the row's random seed. Only
the requested page is decorated; only its projected cards persist shell Items.
The combined identity order uses the existing Home cache registry and tracker
invalidation, including the row's display choices in its cache key.

Status and rating refer to the displayed entity, not its parent. TV child
membership is scoped through the viewer's TV library, including anime routing;
episode state comes from active episode plays and excludes archived/rating-only
rows. Collection and tags refer to the displayed Item (the existing shell for
projected entities). Release filtering uses the album's release date, a podcast
show's first publication date, or an unknown date for artists. Unknown dates
follow the shared Released/Not Released rule. Caught-up filters apply to shows
and seasons, as on other engine queries.

## Where filters come from

The engine is one half. The other half turns what a surface was given into
`FilterValues`, and there are exactly two of those:

| Input | Parser | Used by |
|---|---|---|
| A URL query string | `app.media_list_filters.parse_media_list_filters` | Web media list (`strict=False`), API (strict), custom list pages (`strict=False`) |
| Saved rule JSON | `lists.smart_rules.normalize_rule_payload`, then `adapters.filter_values_from_rules` | Smart lists, Home shelves |

`strict` is the API contract: comma-separated values split, and an invalid
value is a 400. The web pages read repeated parameters only, and an invalid
value (a stale bookmark) means "not filtering". Relative date windows ("in the
last 7 days") resolve with `smart_rules.resolve_relative_date_windows` in both
parsers.

On the page side, `static/js/libraryFilterState.js` is the filter menu's state
(values, labels, clear) for every page that shows `filter_menu.html`. A page
hands it its current filters in the smart-rule vocabulary:
`MediaListFilters.menu_state()` for URL filters, the normalized rules for smart
lists.

The media list's Python-built paths (separate entries, time left) apply the
rating and date ranges through the engine too (`apply_range_filters`), and the
ranges are part of their cache keys.

## Adding a filter or sort

- **Filter:** add a `FilterDef` to `filters.FILTERS` in the form it can be
  evaluated in:
  - `row`: a condition on one tracker row. All row conditions share one
    subquery, so they hold on the same row.
  - `sql`: a condition on the item.
  - `predicate`: Python. Declare `needs` for what it reads.

  Then add the field to `spec.FilterValues` and map it in `adapters`. Parse
  it in `parse_media_list_filters` (URL surfaces) and `normalize_rule_payload`
  (saved rules), add it to `MediaListFilters.menu_state()`, and give the menu
  state a default in `libraryFilterState.js`.
- **Sort:** add a `SortDef` to `sorts.SORTS`, or `sorts.register(...)` it from
  the surface that owns it, as Home does for its upcoming, recent, completion
  and episodes-left orders.
  - Give it a `sql` expression, or `sql_order` plus `batch_values`. The two
    must order identically; see `users.tests.test_home_row_paging`.
  - `tracker=True` marks values derived from tracker rows.
  - Set `tv_facts=True` (on a `SortDef` or a `FilterDef`) only if, for a
    show, the Python code reads nothing beyond what `TrackedShow` defines:
    status, creation date, progress, first and last play, completed episodes,
    the released counts, the runtime members and the seasons' number, status
    and progress. It reads through `getattr` with a default in places, so a
    missing attribute would not fail; it would reorder. Add the sort to
    `users.tests.test_home_row_show_facts`, which compares it with the
    hydrated order in both directions.
  - Set `movie_rows=True` only if, for a movie, the value reads the item and
    the row's status, progress, end date and creation date (`MovieRow`);
    `app.tests.test_library_query.MovieRowOrderTests` compares the orders.
  - Set `item_only=True` on a Python sort whose value reads nothing but the
    candidate item; the scan then loads no tracker row for it.

`app.tests.test_library_query` checks that every SQL sort orders the same way
on the scan path. A new sort is covered automatically.

`app.tests.test_list_semantics` checks what each sort and filter means, on a
library larger than one page: the web list, the media API the Expo library
reads and a Home shelf must show the same order, and the list, the API and
"select all" on both must keep the same titles. State the order in the table
(`ORDERS`, or a `FilterCase` for a filter); the test fails until a new key has
a row. A surface that differs on purpose goes in its `EXEMPT` table with the
reason.

A ranking scan leaves behind `watch_providers` and every `Item` column stored
after it (`_UNRANKED_ITEM_COLUMNS` in `executor.py`): SQLite walks that large
value to reach them. A sort or filter that reads one of those columns must take
it out of the list, or the scan reloads it row by row. Queries that narrow a
list of item ids by type or source use `app/query_hints.py`, so the ids drive
the query instead of the type index.

## Semantics that surfaces choose

| Option | Meaning | Used by |
|---|---|---|
| `FilterValues.status_match="latest"` | Status and rating read the item's most recent row by activity | Media list, API, Home, new smart lists |
| `FilterValues.status_match="any"` | Status and rating match any row | Saved smart lists, custom-list pages |
| `collection_attributes` | A collected copy's platform and format count | Everywhere except saved smart lists |
| `season_effective_status` | A season must also read as the status through its episode history. A season stored In Progress, Dropped or Paused always does, so only other statuses pay for the derivation | Home |
| `LibraryQuery.routing="library"` | Anime tracked on TV rows follows the user's anime-library preference | Everywhere except saved smart lists |
| `LibraryQuery.routing="model"` | Anime tracked on TV rows stays in TV | Saved smart lists |

Saved smart-list rules carry `semantics_version`. Rules saved before the
engine have no version, and they keep the semantics they were built with: any
row, the item's own platform and format, model routing. No list's membership
changed. This was verified against a copy of the real library, with every
smart list identical and 521 incremental checks identical.

## Behaviour changes in this pass

Each of these was measured with a differential harness before its surface
switched over. They are intentional:

- **Home now matches the media list its title links to:**
  - latest-row status;
  - a statusless tracker row (an imported rating) is not part of "All";
  - anime-library routing;
  - a collected copy's platform and format;
  - movie plays count completed viewings;
  - the platform sort sorts by platform (Home silently fell back to title).
- **Home "descending popularity" still means most popular first.** The row's
  link to the media list now passes the matching rank direction.
- **Platform sorts by the platform a card displays:** the collected copy's
  platform, else the one an active filter asked for, else the item's only
  platform. Items listing several platforms sort last. The API previously
  sorted by the first listed platform.
- **Runtime, time watched and time to beat sort a zero value last,** as
  unmeasured, and a title with no author sorts last by author. Nulls sort
  last in both directions everywhere. A list page's
  rating sort used to put unrated items first when ascending.
- **Filters the media list ignored on types whose UI does not show them now
  apply to every type,** for example author on the movie API.
- **"No status" on its own means only statusless items** on every surface.

## Child-list sorts (detail page episodes, issues, tracks)

A detail page's children share the library's sort vocabulary through one
catalog, `CHILD_SORTS` in `src/app/library_query/sorts.py` — the same
place a library sort is registered, so a new sort is defined once.
Keys reuse the library keys where the meaning is the same (`title`,
`release_date`, `runtime`, `score`, …); `number` is the child's own
number. Each entry carries its default direction; labels come from the
`users.models` choice labels (with the library's per-type relabelling,
for example podcast `end_date` reads "Last Listened").

A surface declares the capabilities it can execute and advertises only
those: catalog sorts (`number`, `title`, `release_date`, `runtime`)
work untracked; viewer sorts (`score`, `status`, `plays`,
`time_watched`, `date_added`, `start_date`, `end_date`) join only where
the viewer's rows are joined. `child_sort_options()` generates the
server-declared options web and native both consume;
`resolve_child_sort()` validates a request against the capabilities
and falls back to the surface default — an unsupported key never
errors and never advertises. Unknown values sort last in either
direction, then the number, the normalized title (the same
`app.title_sort` key the library uses) and a stable final key, so
paging a sorted list neither repeats nor drops a row. Sorting never
changes canonical order: provider/alternate episode order and
disc/track numbering still drive playback navigation; a requested
sort only reorders browsing. With no sort requested, surfaces keep
their existing default (podcasts newest first; TV/provider lists in
provider order).

Execution per surface, always applied before slicing:

- **Podcast episodes** (SQL): `app.podcast_views.ordered_episodes`
  orders `PodcastEpisode` rows in the database, shared by the detail
  page's first page, the HTML infinite scroll and the JSON pages; the
  fork API's limit/offset adapter passes the sort through and echoes
  the resolved options. Viewer sorts annotate one bounded subquery
  over the viewer's `Podcast` rows per episode (latest score/status,
  play count, summed minutes, first/earliest/latest dates); untracked
  episodes are unknown, not zero. Critic rating and popularity are
  not advertised — episodes carry neither.
- **TV season, flat anime and comic issues on the web** (provider
  dicts): `app.activity_builders.sort_detail_episodes` orders the
  dicts with `sort_child_dicts` before `_paginate_detail_episodes`;
  the load-more querystring carries the sort to later batches.
- **Season episodes, flat anime preview and comic issues APIs**:
  the same dict sorter runs before pagination; responses echo
  `sorts`/`sort`/`direction` (native consumes them in
  `expo/app/data/detailTransport.js`).

Not yet sorted this way: music album track lists and the native
Music screen's podcast tab keep their canonical order (follow-ups);
TV viewer sorts (score/status/watched) need the tracked-episode
enrichment moved ahead of pagination on the web season page and the
season API, and are likewise follow-ups — the catalog gains them by
declaring the capability, with no new option lists to maintain.

## Still O(n)

- Python predicates: provider availability, author, progress, and a season's
  effective status where it has to be derived.
- Python sorts: time to beat, author, runtime, time watched, next episode air
  date, time left, a show's dates, progress and plays, a show's or season's
  Activity & Releases value, and Home's Up Next, upcoming, completion and
  episodes-left orders. These scan the SQL-narrowed candidates.
  - Time to beat and author read only the candidate items; movies' runtime
    and time watched read light rows; shows' runtime and time watched read
    facts.
  - Other types' runtime and time watched (anime, books) and TV's next
    episode air date still hydrate each candidate's tracker graph.
  - For shows, Home's orders and the caught-up filter are O(n) in value rows,
    not in models: one item per candidate is all a scan builds.
  - Home's shelves share their shows' facts and released-episode counts
    (`app.tv_show_facts.SharedShows`, opted into with
    `LibraryQueryExecutor(share_shows=True)`). Records are kept per
    candidate show, not for the whole library: the first shelf computes the
    shows it ranks, later shelves read them and add only shows they have not
    seen. Plain values, one cache entry per user under the Home registry
    (any tracker write clears it), lifetime `HOME_ROW_RELEASED_CACHE_TTL`
    because released counts move with air dates. Measured on a cold Home of
    10,000 shows: each later TV shelf asks 14 queries instead of 62, the
    whole Home 618 instead of 797, and a shelf built alone costs what it did.
    An earlier whole-library copy was rejected for making a lone shelf
    several times slower; computing only the candidates avoids that.
  - Season shelves and the TV `next_episode_air_date` order still hydrate
    each candidate; on that Home they are about two thirds of the cold CPU.
- `ids()` for smart-list sync is O(n) by definition and runs in the
  background.
