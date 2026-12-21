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

## Other consumers

- `?format=json` returns the complete model, unchanged in shape (dense heat
  map weeks, every mode, daily hours, every story).
- Expo builds its own model from `/api/v1/statistics/overview/` and sends the
  whole payload; the shared components accept it unchanged, because the loaders
  (`requestInterestMode`, `requestDailyHours`) are absent there and compact heat
  maps are only expanded when present. Applying the same deferral to that API is
  a separate change.

## Keeping it small

`app.tests.views.test_statistics_payload` fails when a deferred dataset returns
to the first response, when a heat map stops being compact, or when a small
library's props pass a byte budget. Add a new heavy dataset to
`statistics_deferred.py` instead of to the first response.

## Measured (largest local library, All Time)

| | Before | After |
| --- | --- | --- |
| Summary props | 12.6 MB (973 KB gzip) | 1.3 MB |
| Page HTML | n/a | 1.5 MB (283 KB gzip) |
| `json_script` time | 0.98 s | 0.1 s |
| Detail request | n/a | daily 517 KB, story 136 KB, one interest mode 0.9 to 1.6 MB |

Largest former contributors: per-type heat maps 7.9 MB, the all-types heat map
1.0 MB, rankings 2.1 MB, Media Story 0.9 MB, daily hours 0.5 MB.
