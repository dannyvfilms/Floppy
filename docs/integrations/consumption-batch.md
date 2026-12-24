# Consumption batches

`POST /api/v1/consumptions/batch/` plans or applies many consumption creates (for example a
historical backfill) without a long write transaction. Scope: `watchlist:write`; reading an
operation needs `watchlist:read`. Up to `CONSUMPTION_BATCH_MAX_ITEMS` (100) items per request.

## Workflow

1. **Dry-run** (default, `execute` omitted or `false`). Nothing is written. Each item is
   `{client_ref, media_type, source, media_id, status, start_date, end_date, progress, ...}`
   (the same fields as `POST /api/v1/media/{media_type}/`). The response is `200` with a
   result per item: `would_create`, `would_append`, `skip`, `ambiguous`, `invalid`
   (`errors` names the fields), `unavailable` (provider unreachable) or `not_found`.
   `existing` lists the item's current consumptions so the caller decides what counts as a duplicate.
2. **Equivalence is the caller's**, never a server window. Add
   `skip_if_existing: {"status": "Completed", "overlaps": true}` to an item to skip it when an
   existing entry has that status and dates intersecting the requested range.
3. **Execute** with `{"execute": true, "operation_id": "<your id, max 64>", "items": [...]}`.
   Returns `202 {operation_id, task_id}`; poll `GET /api/v1/consumptions/batch/{operation_id}/`
   (per-item `pending`, `running`, `created`, `skipped`, `failed`, `interrupted`, plus `consumption_id`).
   `/api/v1/tasks/{task_id}` reports the Celery task itself.
4. **The first execute fixes the operation's item set.** Resubmit the same `client_ref` set to
   finish unfinished items; a payload change is `409 idempotency_conflict`, and adding or
   dropping refs is `409 operation_id_items_mismatch`. A `200` reply means every item already
   finished and carries the stored results.

## MCP

`manage_consumption_batch` wraps this workflow:

- `action="plan"` (default) posts the dry run and returns the per-item `results`.
- `action="execute"` requires `operation_id`; it returns `202` with `task_id` while queued or
  `200` with stored `results` when everything already finished.
- `action="status"` reads the durable per-item receipts. A task id alone is not a result.

Resolve titles with `resolve_game` first; the batch executor takes exact `source`/`media_id`
only. A server without the batch route answers `404`/`405`, reported as
`error_kind: "unsupported"` rather than a failed write.

## Guarantees

- Each item is its own short transaction (consumption and its result row commit together), so a
  failing item never undoes the others and SQLite's writer lock is released between items.
- `(user, operation_id, client_ref)` is the idempotency key. Resubmitting an operation only runs
  unfinished items; reusing an `operation_id` with different item content is `409 idempotency_conflict`,
  and changing the `client_ref` set is `409 operation_id_items_mismatch`.
- An item stuck `running` for 15 minutes is reported `interrupted` and may be reclaimed on resubmit.
  A claim writes a fresh ownership token; the receipt is finished with a conditional update inside
  the consumption's transaction, so a stale worker whose claim was reclaimed cannot commit a second
  consumption or overwrite the newer receipt.
- Values are stored exactly as sent (`progress_source: "request"`). Nothing is filled from HLTB.
- v1 takes provider ids only (no title resolution), and not manual, video or episode items.
  `skip_if_existing` is validated per item: a malformed filter marks only that item `invalid`.

Code: `api/consumption_create.py` (shared create/plan), `api/consumption_batch.py`,
`api/fork_views_consumption_batch.py`. Tests: `api.tests.test_fork_consumption_batch`.
