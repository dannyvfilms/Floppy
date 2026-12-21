# Statistics page payload

The Statistics page used to carry the complete model in its first response:
every media type's heat map (one cell for every day since the first play),
every ranking mode and contributor row, each media type's story and the daily
hours of every type. For a library with decades of history that was about 8 MB
of HTML, and `json_script` serialising it dominated the request.

## What the first response carries

`statistics_react_props(lean=True)` in `src/app/statistics_views.py` builds the
page model. It keeps what the first screen draws and what filtering by media
type needs without a request:

| Part | First response |
| --- | --- |
| Summary, highlights, goals, insights, comparison | complete |
| Heat maps (all, and one per media type) | compact: first day, week count, last day and `[day number, count, ...]` pairs for active days only (`_compact_heatmap_weeks`); `expandHeatmap` in `frontend/ui/statisticsActivityData.js` rebuilds the weeks |
| Rhythm and hours-by-month/weekday/time series | complete (small) |
| Top Content, Rated, Media Types rankings | complete |
| Top Interests and Ratings by Interest | the Genres mode and its contributor rows; other modes are listed in `interestKinds` / `ratingInterestKinds` |
| Media Story | the all-types story; each type's story is named in `deferredScopes` |
| Daily hours ("Hours by Media Type") | left out, `dailyDeferred` is true |
| Streak insights: each type's ranked rows | left out, the type is marked `rankings_deferred`; read with `section=streak&kind=<type>` when its drill-down opens |

Nothing is truncated. A deferred part is the complete value from the same
snapshot.

## Reading the rest

`GET /statistics/detail` (`statistics_detail`) serves `section=daily`,
`section=story&scope=<type>` and `section=interests&mode=<mode>&rating=0|1`.
It reads the same cached snapshot as the page (`statistics_cache`), so it never
aggregates. `props.detailUrl` carries the page's range, comparison and snapshot
time; `frontend/ui/statisticsDetail.web.js` keeps one store per URL, asks for
each part once, and writes an answer into the store that asked, so an answer
that arrives after the range or snapshot changed cannot reach the newer page.
Media-type filtering stays client-side for everything the page carried.

The splitting rules live in `src/app/statistics_deferred.py`. The merge rules
live in `frontend/ui/statisticsDeferred.mjs`.

## The streak rankings

The ranked rows behind Streaks list every title, channel or track that ever had a
streak. On the production library they were 45.7 MB for video and 8 MB for
music, 55 MB in all, and the API sent them twice (`statistics.streaks` and
`insights.streaks`). They dominated the page and the API far more than anything
measured locally, so they are left out of both and read per type
(`lean_streaks`, `streak_rankings_detail` in `statistics_deferred.py`).

## Other consumers

- `?format=json` returns the complete model, unchanged in shape (dense heat
  map weeks, every mode, daily hours, every story).
- `GET /api/v1/statistics/overview/` is unchanged by default, so existing
  clients keep the streak rows. `?lean=1` leaves them out (Expo sends it), and
  `GET /api/v1/statistics/streak-rankings/?kind=<type>` (same range parameters)
  returns one type's rows. The shared components accept both forms: the loaders
  (`requestInterestMode`, `requestDailyHours`, `requestStreakRankings`) exist
  only where a part was left out. Expo still sends interest modes, stories and
  daily hours whole (about 8 MB on the largest library); deferring them there
  is a separate change.
- The overview also projected every TV row's progress and dates one show at a
  time (about 4,000 queries, 19 s on production). It now loads the seasons and
  episodes of all embedded shows together first; the output is unchanged.

## Keeping it small

`app.tests.views.test_statistics_payload` fails when a deferred dataset returns
to the first response, when a heat map stops being compact, or when a small
library's props pass a byte budget. Add a new heavy dataset to
`statistics_deferred.py` instead of to the first response.

## Measured

Largest local library (All Time), summary props: 12.6 MB (973 KB gzip) before,
1.3 MB after; writing them into the page 0.98 s before, 0.1 s after.

Production container (`Floppy`, main account, All Time, warm, read-only runs of
the old and new code against the live database):

| | Before | After |
| --- | --- | --- |
| Statistics page HTML | 68.3 MB (7.7 MB gzip), 19.5 s | 2.1 MB (425 KB gzip), 2.7 s |
| `/api/v1/statistics/overview/` | 110.9 MB (13.7 MB gzip), 25 s | `lean=1`: 8.4 MB (1.35 MB gzip), 6.7 s |
| Streak rows for Video, on demand | n/a | 42 MB (5 MB gzip), 8.2 s |
| Streak rows for Music, on demand | n/a | 7.4 MB (0.9 MB gzip), 2.8 s |

Largest former contributors on production: streak rankings 55 MB (twice in the
API), contributor rows 3.3 MB and interests 1.7 MB (API), media story 1.1 MB,
heat maps 0.8 MB, daily hours 0.5 MB. Locally the heat maps dominated instead.
Everything else in the API reply was identical to the old reply (compared by
hash).
