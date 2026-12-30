# Komga

Floppy reads your reading progress from [Komga](https://komga.org) on a schedule.
Nothing is ever written back to Komga.

Connect it under **Settings > Providers > Komga** with your server URL and an API key.

## Library types

After the first sync, the **Import** tab lists your libraries. Choose what each holds:

| Type | Tracks |
|---|---|
| Automatic (default) | EPUB files as books, everything else as comic issues |
| Books | Every file as a book |
| Comics | Each issue, and the series with the number of finished issues |
| Manga | The series only, with chapters and volumes read |
| Do not import | Nothing. What was already imported stays |

If **Media types** turns off what a library holds, its reading is skipped and the
import results say so. Turning the type on again picks up new reading only.

Saving a change reads your whole history again. An entry this sync made under the
old type is replaced, unless you have changed it (score, notes, Paused or Dropped,
a second read, or a different source). Then it is kept and the sync says so.
A change is applied to the books and series you have reading progress on. An old
entry is removed only once its replacement is saved, and never while another
Komga book or series is tracked on the same title.

## Series

- **Matching.** A manga is matched by the MyAnimeList or MangaBaka link in Komga's
  series metadata, then by an identical title you already track. A comic series is
  matched by its Comic Vine volume link, then by an identical title you already
  track. Floppy does not search providers by title. With no match, it makes a
  title of your own (when creating missing titles is on).
- **Manga progress.** Komga does not say whether a file is a chapter or a volume,
  so Floppy counts a number only when the file name or title says so
  (`c042`, `Ch. 42`, `v03`, `Volume 3`). Page counts and bare numbers are not used.
- **Comic progress.** Distinct issue numbers finished. A part-read issue does not count.
- **Completed.** Only when Komga marks the series ended, gives its total and you
  have finished that many.
- Series progress is read from the whole series and is never lowered by a sync.
  Marking a book unread in Komga does not reduce it.

## Covers

A title Floppy made for you that has no cover gets the Komga book or series cover,
copied into Floppy's [local cover storage](../architecture/local-covers.md). Titles
from a metadata provider are shared by everyone on the server, so Komga's picture is
never put on them. A run fetches at most 100 covers; a title Komga has no cover for
is asked again after a week.

## Older servers

Books are read with `POST /api/v1/books/list`. A server without it is read with the
older `GET` endpoints.
