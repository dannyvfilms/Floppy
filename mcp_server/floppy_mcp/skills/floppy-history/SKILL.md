---
name: floppy-history
description: Reconstruct and backfill historical Floppy plays, especially games, without guessing a game's edition or inventing dates.
---

# Floppy historical play backfill

Use this skill when a user wants to add plays that happened in the past,
reconstructed from memory, notes, a spreadsheet, screenshots or another
tracker, rather than logging something they are watching or playing now. It is
written for games and applies the same reasoning to other media types.

## Ground rules

- Exact media identity is not play history. Resolving a release proves which
  item you are about to track; it says nothing about when or how often the user
  played it. Never infer dates from release years, provider metadata or a
  "Completed" status.
- Never invent release dates, play dates, progress, ratings or HowLongToBeat
  values. If the user did not give a date, ask for it or leave the play open for
  review.
- Only the user defines duplicate equivalence. Do not hardcode a 30/60-day
  window; ask which repeated plays count as the same play.
- Do not guess an edition, platform, remaster or regional release. Ambiguity is
  a question for the user, not a coin flip. Keep unresolved rows for review.

## Workflow

1. Resolve identity. Call `resolve_game` with the title and any platform or
   year range the user gave.
   - `exact`: one release matches every constraint; use its `source` and
     `media_id`.
   - `likely`: confirm the candidate with the user before writing.
   - `ambiguous`: show the candidates and let the user choose.
   - `no_match`: report that the release was not found; do not substitute a
     similar title.
   - `error_kind: provider_unavailable` is an outage, not a missing game: retry
     or tell the user the provider is down.
2. Read current state. Call `get_media_state` with the resolved identity.
   `tracked: false` with an empty `consumptions` list means the item is valid
   but untracked, so a historical import can create it on the first play.
   `MEDIA_NOT_FOUND` means the identity is wrong; `PROVIDER_UNAVAILABLE` is
   retryable. List the existing `consumptions` before planning a write so the
   reconstruction does not duplicate a play that is already recorded.
3. Build a read-only plan. For each historical play record the exact
   `start_date` and `end_date` (ISO 8601), the `status`, and the progress for
   that one entry. Progress is per entry, never a lifetime or multi-play total.
   Check the returned `progress_unit` rather than assuming from media type:
   minutes for games, episodes for TV and anime, plays for board games and
   music, minutes for podcasts.
4. Reconcile duplicates with the user. Match against the existing consumptions
   and the user's stated duplicate policy. Keep unmatched or uncertain rows in
   a review list instead of writing them.
5. Write one play at a time. Use `track_media` with `mode: "new_play"`, the
   historical dates, and a fresh, stable `idempotency_key` for that intended
   play, for example `"zelda-botw-2019-03-07"`. Reuse the key only when
   retrying the identical call, never for a second or different play.
6. Verify. Read the entry back with `get_media_state` or the `verify` reference
   in the result, matching the consumption by `consumption_id`, dates and
   progress. Report what was written, not just that the call succeeded.

## When a write is uncertain

A timeout, 499, 502 or 504 with `write_state: "uncertain"` means the play may
have committed. Do not blindly retry. Read the item's consumptions first; if
the play is present, stop. If it is genuinely absent, retry the identical call
with the same `idempotency_key`. `skip_if_duplicate: true` is only a
best-effort read-then-write comparison of dates, progress and status, not a
lock and not a date window.

## Older Floppy instances

This skill assumes the semantic tools are present. If a server does not list
`resolve_game`, `get_media_state` or `track_media`, it is an older instance:
do not call missing tools. Fall back to `search_media` plus explicit user
confirmation, and stop before writing if the older tools cannot verify the
result. Prefer upgrading the MCP server over approximating the workflow.

## Out of scope

Do not use this skill to import a whole tracker export; use the matching
`run_import` service when the source is supported. Do not paste API tokens,
hostnames or other instance secrets into notes or play entries.