# Batch sync

For a client that mirrors a library (history, ratings, collection, lists) without one request per
title. `GET /api/v1/capabilities/` lists these routes under `batch`; a server without that key has
only the single-item routes.

## Writes

| Route | What one item does | Scope |
| --- | --- | --- |
| `POST /api/v1/plays/batch/` | Add a movie or episode play | `watchlist:write` |
| `POST /api/v1/plays/batch/remove/` | Remove one play | `watchlist:write` |
| `POST /api/v1/collection/batch/` | Add, update or remove an owned copy | `watchlist:write` |
| `POST /api/v1/ratings/batch/` | Set or clear a rating | `watchlist:write` |
| `POST /api/v1/lists/{list_id}/items/batch/` | Add or remove a list entry | `lists:write` |

Send `{"operation_id": "<your id, max 64>", "items": [...]}`, at most 500 items
(`SYNC_BATCH_MAX_ITEMS`). The reply is `202 {operation_id, task_id}`; the writes run in the
background. Poll the same route plus `{operation_id}/` (read scope) until no result is `pending` or
`running`.

Every item needs a `client_ref` of your own, and names a title with `media_type`, `source`,
`media_id` and, where they apply, `season_number`, `episode_number` and `library_media_type`
(`anime` for the Anime library). Each item does what the single-item route does, including creating
a title Floppy does not know yet. One bad item does not stop the others.

| Route | Further item fields |
| --- | --- |
| plays | `media_type` `movie` or `episode`; `end_date`, `external_id`, `skip_if_watched` |
| plays/remove | `external_id`, or `consumption_id` with `record_type`; neither removes the latest play |
| collection | `action` `set` (default) or `remove`; `format` (the single route's `media_type`), `resolution`, `hdr`, `is_3d`, `audio_codec`, `audio_channels`, `bitrate`, `collected_at`; `all` on remove |
| ratings | `media_type` `movie`, `tv`, `season` or `episode`; `score` (0-10, `null` clears); `scored_at` |
| list items | `action` `add` (default) or `remove` |

Rating a title you do not track starts tracking it as Planning; it is not a play.

## Results

Each result has `client_ref` and `result`: `created`, `updated`, `removed`, `already_exists`,
`skipped`, `not_found`, `failed`, or while unfinished `pending`, `running`, `interrupted`.
`not_found` and `failed` carry `reason` and `retryable`. Added plays carry `consumption_id` and
`record_type`; removals carry `remaining_plays`.

Resubmitting an `operation_id` with the same items runs only what did not succeed. Changing an item,
or adding or dropping one, is `409`.

## Reading plays

`GET /api/v1/plays/?limit=&offset=&updated_since=` (`watchlist:read`, `limit` up to 1000) lists every
movie and episode play: `media_type`, `source`, `media_id` (the show's, for an episode),
`library_media_type`, `season_number`, `episode_number`, `end_date`, `consumption_id`,
`record_type` and `external_id`.

A row with `record_type` `movie` is a movie marked completed that has no separate play. Removing a
movie's last play leaves the movie completed, so such a row can remain; removing that row stops
tracking the movie.

With `updated_since`, the reply has every play of each title that changed, and `titles` names those
titles. Replace your plays for each named title with the ones returned: a title with none returned
has had all its plays removed. Read `titles` from the first page, page through `results`, and send
that page's `synced_at` as the next `updated_since`.
