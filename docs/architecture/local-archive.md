# Local archive of tracked media

`LOCAL_ARCHIVE=true` turns Floppy's access-driven image cache into an
ownership-driven archive. While an item is tracked, its stored metadata and
approved artwork are kept under `FLOPPY_DATA_DIR` even when nobody has viewed
the page and even after the ordinary thirty-day cache window. Turning the mode
off restores the saved image-cache preference; it does not delete the archive.

This is the server-side half of the Offline & Standalone work (issue #1600).
It does not add a client database, disconnected writes or a provider catalogue
mirror. Search, Discover and adding a title Floppy has never stored still need
the provider; see [provider offline](provider-offline.md).

## What is archived

The inventory comes from real tracking relations, not `Item.objects.all()`:

- rows in every trackable `Media` subclass with a non-null status, plus tracked
  TV episodes;
- the stored parent show and season rows and the stored seasons and episodes
  of a tracked show or season, because the detail page and History read them;
- tracked music albums and artists, including the artist of a tracked album;
- tracked podcast shows and their stored episodes.

Discovery/search candidates, untracked recommendations, cast and an artist's
full remote discography are not followed. A list-only or collection-only entry
is **not** a tracking promise: its artwork stays in the ordinary cache and is
eligible for normal expiry. If one of those entries is also tracked, its normal
tracked asset is retained. A manually uploaded cover is a permanent
[local cover](local-covers.md) and is never copied, evicted or reclassified by
this archive.

The stored metadata fallback (`app/services/metadata_fallback.py`) already
renders title, synopsis, release date, runtime, genres, rating, source URL and
stored children. The archive fills missing normalized metadata for tracked
Items that were imported without it, using the same provider fetch path as
`backfill_item_metadata`, including scoped personal IGDB credentials. It records
fields that the provider genuinely does not have and does not retry them on
every pass. Archive repair fills missing fields and preserves populated values.
`python src/manage.py backfill_item_metadata --tracked-only` is the
manual, archive-scoped repair command; `--force` still means every Item and is
not what the archive uses.

## Artwork lifecycle and retention

`ArchiveEntry`, `ArchiveAsset` and `ArchiveAssetUrl` in the database are the
durable manifest. Each tracked entity owns artwork roles (cover, game logo,
game backdrop, and the movie or show detail backdrop, which a reconcile
fetches if nobody has viewed it). A cover whose cards use a smaller provider
size also keeps that size (`card_cover`, see `app/artwork_sizes.py`). `ArchiveAsset` records
the last good provider URL and the bytes; `ArchiveAssetUrl` maps a URL that has
been seen, including one whose replacement failed, to the asset that should
answer it. Rewriting an approved image URL prefers a retained asset and serves
it through `/local-archive/<signed token>`, so a provider URL change does not
lose the last good poster when the replacement is unavailable.
The manifest also supplies retained detail backdrops when their Redis hints
expire, and when the gallery request fails the detail page shows that backdrop
alone. Title logos, extra gallery photos and trailers for movies and shows are
not archived. A failed replacement records its URL and failure reason separately
from the last good bytes. Permanent failures are reconsidered after an explicit
retry or a URL change.

Downloads reuse `app/image_cache.py`: the same approved-host boundary, redirect
checks, MIME and image verification, size ceiling, ScreenScraper credential
handling and atomic file publish. There is no second downloader. A URL that is
outside the approved hosts is recorded as unsupported rather than fetched.
The archive does not add provider credentials to stored URLs.

A retained URL hash is pinned. `cleanup_stale_images()` and Clear Cache skip
pinned files, so archived artwork does not depend on viewer access times.
When the last tracked reference disappears, the entry and its assets become
unretained; the files return to normal cache retention and can expire after the
usual thirty days. No shared asset is deleted just because one of its users
stopped tracking it. Disabling `LOCAL_ARCHIVE` is not a purge, and there is no
silent eviction of archived files; removing the archive is an explicit operator
action on the data directory.

A failed fetch never removes good bytes. Transient failures back off from one
hour to one day; permanent 404/410 and unapproved artwork are recorded as
missing or unsupported and are not retried until an explicit reconcile. The
archive checks a provider's short-lived circuit-breaker marker before opening
a socket and reports an incomplete archive when storage is full or unwritable
without changing existing files. Ordinary tracking keeps working.

## Background work

A reconcile inventories the tracked union and processes one bounded batch
(`LOCAL_ARCHIVE_BATCH_SIZE`, default 100). The nightly Celery beat run and
"Reconcile archive now" keep queueing batches until every tracked entry has been
checked once; a newer full pass replaces the running one. Startup
and each tracked/progress write queue a deduplicated run after commit, so bulk
imports are covered by the periodic safety net rather than one task per row.
Untouched entries are processed first on both SQLite and PostgreSQL, followed
by the oldest processed entries. Empty provider responses back off without
clearing stored metadata.
The batch reuses the existing provider rate limits. It resumes safely after a
restart because the manifest and retry times are in the database, not Redis or
file access times.

Settings → Advanced shows the archive alongside external image caching: tracked
items, retained artwork, pending, unavailable, known missing, bytes, last scan
and a superuser "Reconcile archive now" action. It distinguishes archive
artwork from transient cache and explains the `LOCAL_ARCHIVE` image-caching
override.

## Storage, backup and restore

Files live under `FLOPPY_DATA_DIR/image-cache`; the manifest lives in the
database. SQLite and PostgreSQL deployments both keep the bytes because the
directory is the persistent data volume. A database-only dump or portable CSV
does **not** contain the image bytes. Back up `FLOPPY_DATA_DIR` (or at least
its `image-cache` directory) together with the database and restore both. After
a restore, the next reconcile repairs any manifest row whose file is missing.
Archived files are deduplicated by URL, so shared artwork is stored once.

## Platform behaviour

The server owns the archive; the web/PWA, iOS and Android clients receive the
same rewritten URLs and stored metadata through the existing page and API
contracts. No client-local archive or offline write queue is introduced here.

## Regression coverage

- `app.tests.test_local_archive` covers tracked scope, shared URLs, retention,
  changed URLs with a failed replacement, permanent versus transient failures,
  two users, cleanup and Clear Cache protection, storage failure and disabled
  mode.
- `app.tests.test_image_cache` covers the approved downloader, archive serving
  and pinned cleanup.
- `users.tests.views.test_image_cache` covers the settings ownership, archive
  override copy and reconcile action.
