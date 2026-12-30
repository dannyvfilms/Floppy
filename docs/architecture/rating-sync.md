# Rating sync-back

For which services can and cannot be synced to, see
[Bidirectional sync: which services can do it](bidirectional-sync-services.md).

TMDb was the first rating destination; the others share its parts (see
"Rating services"). Rating sync uses the watched-state
transactional outbox, worker, sweeper and backoff in
`integrations.state.outbound`; it does not introduce a second delivery queue.

## Explicit edits

`integrations.state.ratings.rating_edit` opts a UI/API writer into outbound
rating delivery. It locks the user's row before reading tracking data, wraps
the edit and enqueue in one transaction, and collects actual score changes.
An error response rolls the transaction back. Imports, provider observations,
ordinary model saves and inherited replay ratings never enter this scope.

Movie, show and episode saves collect changes through scoped signals. Episode
queryset updates emit `episode_scores_changed`, collected by
`record_episode_rating_edits` while a direct writer is in scope. Writers that
bypass model signals must emit this same signal. No HTTP request to a provider runs in the edit request;
the commit callback only kicks the worker. A lost kick leaves a pending intent
for the existing sweeper.

`RatingSyncEdit` retains the latest explicit edit per user/item, including a
clear that deleted an episode's rating-only row. It is not a tracking entry or
a watch. It is recorded even before a destination is connected, so an optional
export can still honor a prior clear.

## Shared provider contract

`enqueue_rating_change(user, item, score)` fans out to bindings that have both
outbound approval and the adapter's `rating.push` capability. A null score is
an explicit removal; zero is a score. Export may restrict fanout to its
requested `client_kind`.

Rating adapters implement `RatingAdapter` alongside, or independently of,
`StateAdapter`: resolve an exact identity, normalize a score, read the personal
rating, and idempotently set or clear it. A `RemoteRating(None)` means known
unrated; a missing remote response means unknown. Retries read first and compare
the normalized score, including a clear, before repeating an uncertain write.
Provider calls are uncached and separate from shared metadata responses.

Deliveries have an operation (`watched` by default for existing rows, or
`rating`) and a nullable rating value. Revision uniqueness, pending coalescing
and the in-flight constraint include the operation. A binding lock allocates
rating revisions. Newer revisions supersede pending old ratings, and an old
in-flight failure cannot retry over a newer edit. Watched-only adapters retain
their existing interface and task names. Rating-only approval does not enable
the watched-state change log.

## Rating services

One engine serves every service. A service is one entry in
`integrations/rating_services.py`, one adapter in `integrations/state/adapters/`,
and, where Floppy has no other login for it, one flow in
`integrations/rating_login_flows.py`. Pages, actions (`integrations/rating_views.py`),
export, the scheduled check, conflicts and Activity rows are shared.
`integrations.tests.test_rating_services` holds each entry to the same contract.

| Service | Titles | Login | Scale on the wire | Limits |
|---|---|---|---|---|
| TMDb | movie, show, episode | its own connection | 0.5-10 | |
| Trakt | movie, show, season, episode | device code with the Trakt app keys | 1-10 whole | endpoints not checked against Trakt's published docs |
| MyAnimeList | anime, manga | the MyAnimeList connection | 1-10 whole | bring in only; the MyAnimeList sync sends |
| Hardcover | book | the user's own token, never the instance's | 0.5-5 stars | only books already in the library |
| MangaBaka | manga | the import's access token | 0-100 | only series already in the library |
| MangaUpdates | manga | username and password | 1-10, one decimal | no rating list: each series is read |
| MusicBrainz | track | OAuth with the user's own application | 0-100 | tracks only; no rating list; one request a second |
| TVmaze | show, episode | username and API key | 1-10 whole | TVmaze Premium |

A service with no rating list is read one title at a time, a window of
`MAX_ITEM_READS` per run. A title outside the window is unknown, never unrated.
Nothing is ever added to a remote library to hold a rating.

None of the services other than TMDb has been run against a live account; their
requests are tested against canned replies built from each service's published
API description.

**Display ratings** (Providers, Connection tab) hides a service's score where
Floppy already has one. It does not fetch a second score for a title whose
details come from another service.

## TMDb setup and behavior

In **Settings → Integrations → TMDb ratings**, connect your TMDb account by
approving the request on TMDb, then explicitly enable rating sync. Application
API credentials resolve through the existing Metadata settings. Personal TMDb
session IDs are encrypted separately. The callback is bound to the initiating
authenticated browser session, expires with TMDb's request token, verifies the
remote account, and is single-use. Reconnecting disables existing bindings;
sending must be enabled again.

Future direct UI/API rating edits send automatically. Connecting or enabling
sync never exports existing ratings. **Export existing ratings** is a separate
action, runs on the default Celery queue, and may replace or remove existing
TMDb ratings. The export reads items in batches and re-reads each score under
the same user lock as a direct edit. Latest rating edit wins across tracking
entries (`scored_at`, then row ID); legacy scored entries without a timestamp
use `created_at`. Explicit clear records participate in that comparison.

Only native, confirmed TMDb movie, show and episode identities are written.
Custom episode orders, other metadata sources, ambiguous identities and
unsupported items are skipped. Seasons stay local. Scores round to the nearest
half-point, with ties rounded up, and clamp to 0.5–10. Floppy's original score
is unchanged. Clears delete the TMDb rating; deleting tracking history is not a
rating clear. Sending never imports; incoming ratings are a separate opt-in (below). TMDb may remove a rated title from
its watchlist according to the user's TMDb account settings.

Settings show connection health, delivery counts and recent results. Only
credential rejection marks the connection broken. The existing delivery
sweeper re-probes broken accounts when due. Disconnect/disable retires pending
deliveries and prevents future claims; an HTTP call already in flight may
finish. Disconnect also attempts remote session revocation, reporting when it
cannot be confirmed.

## Incoming ratings

**Bring in my TMDB ratings** approves `rating.pull` in the inbound direction,
independently of sending. Turning it on moves nothing. The user runs one of:
compare (writes nothing), bring in, send what TMDB lacks, or fill both sides.
None of them replaces a rating that disagrees. After a bring-in or fill run,
`Schedule incoming rating sync` checks each such profile every six hours.

`integrations.state.rating_pull` compares each tracked movie, show and episode
with `RatingSyncBaseline`, the last score both sides held (in TMDb's scale, so
a local 7.3 matching TMDb's 7.5 stays 7.3):

| Since the last agreement | Result |
| --- | --- |
| Only TMDb changed | Brought in |
| Only Floppy changed | Left for the outbound queue |
| Both changed, or they never agreed and both have a value | Conflict |
| Missing from TMDb's list | Cleared locally only after `account_states` confirms it |

A partial or unreadable list aborts the run, so it cannot read as a clear.
Titles with a queued delivery or an edit newer than the list are skipped until
the next run. Writing a rating never creates or deletes a tracker and does not
use `Media.save`, which can merge planning rows. Imported ratings are not sent
to other destinations.

Not covered yet: titles from other metadata sources, custom episode orders,
season ratings, and episodes with no tracking row (counted as not in the
library).

## Upgrade and validation

Migration `integrations.0059_rating_sync` adds account/edit records and extends
the outbox without rewriting existing tracking scores or watched intents.
Deploy migrations and restart web/Celery processes together: old processes do
not understand rating deliveries. Back up the database first. Reversing the
migration removes rating-only delivery intents before restoring watched-only
uniqueness, and removes the new account/edit tables. Local tracking ratings and
watched intents survive; remote TMDb ratings are not reversed.

Migration `integrations.0084_rating_sync_baseline` adds the baseline table and
one report field; existing outbound-only settings are unchanged.

Run `scripts/test.sh integrations.tests.test_rating_sync
integrations.tests.test_rating_pull` for the rating contract and `integrations.tests.test_state_outbound` for watched regression
coverage. Ordinary tests mock TMDb and never write to a real account.

## Custom rating scales

A custom rating scale (`users.RatingScale`) only describes how an entry's score is
derived. The entry still stores one internal 0-10 `score`, and that final score is the
only value the outbox sees: `enqueue_rating_change(user, item, score)` gets the
calculated score, or the manual override when the user typed one over it. Per-criterion
values (`users.EntryRating`) never leave Floppy, so a provider sees the same shape it
saw before and TMDb's half-point rounding applies to the final score as usual.

Saving criteria goes through the same writers as a flat score (the track form,
`update_media_score`, and media or history `PATCH`), so it runs inside `rating_edit`
and a changed score is enqueued exactly once. A save that leaves the score unchanged
(for example a criterion edit that rounds to the same value) enqueues nothing. Clearing
every criterion of an entry that had criteria clears its score, which is an explicit
removal; a save that carries no criteria for an entry rated before the scale existed
leaves that historical score alone.

Editing a scale never rewrites saved scores: a renamed or reordered criterion keeps its
id, a removed criterion is archived, and deleting a scale that has ratings archives it.
Changed ranges or tiers apply the next time an entry's criteria are saved.

Deferred (not part of the first stage, tracked on #1748): criteria for podcast show ratings (the chip there keeps the flat score), media-type profiles (one
scale for the user today), CSV `criterion:<key>` import and export columns, and AniList
`advancedScores` import and push. Until then the AniList importer keeps reading its
overall score, and a push sends the final score as before.
