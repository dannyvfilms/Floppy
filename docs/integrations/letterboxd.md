# Letterboxd import

Floppy imports a Letterboxd data export: the `.zip` Letterboxd produces from
Settings → Import & Export → Export your data, or its loose CSV files, or one
CSV in Letterboxd's import format (the shape Floppy's own Letterboxd export
writes). No Letterboxd account connection or API key is involved; the file is
the whole input. The reverse direction — a Letterboxd-ready CSV of what you
watched in Floppy — is under Settings → Export as before and is unchanged.

The runnable half is `src/integrations/tests/imports/test_letterboxd.py`. If
this page and that file disagree, the file is right.

```bash
SECRET=test-only scripts/test.sh integrations.tests.imports.test_letterboxd
```

## Supported files

Read from the archive root, or from inside one wrapper folder (as when the
downloaded folder is rezipped). Anything under a `deleted/`, `orphaned/` or
`likes/` folder is excluded, so deleted content in the export never lands in
the library. Profile, comments, follower and like files are not imported.

| File | Imported as |
|---|---|
| `diary.csv` | One watch per row, on its `Watched Date`, with the row's rating, review tags and flag. Repeat rows are genuine rewatches. |
| `reviews.csv` | Private notes attached to the watch row for the review's date (the film's latest watch when undated). A dated review with no diary row still records the watch. |
| `watched.csv` | Films marked watched but never logged: completed, with no viewing date. A film already in the diary is not repeated. |
| `ratings.csv` | The film's current rating, stored on its watch rows; a film with only a rating gets a statusless entry. |
| `watchlist.csv` | Planning entries, except films the history already covers. |
| `lists/<name>.csv` | A private list with the exported name, description and tags, in list order. Re-importing replaces lists imported from Letterboxd before. |

List files carry a `Letterboxd list export` preamble (one metadata row, a
blank line, then `Position,Name,Year,URL,Description` rows); a plain CSV list
file with those item columns is also accepted.

Columns are matched by header name, so extra columns are ignored. The
recognized variants are `Name`/`Title`, `Year`, `Rating` (and `Rating10`),
`Tags`, `Review`, `Watched Date`/`WatchedDate`, `Rewatch`, `Letterboxd URI`/
`URL`, and `tmdbID`/`TMDB ID` and `imdbID` when a file carries them.

## Matching films

Official exports carry no TMDB or IMDb ids — only a title, year and a
Letterboxd link that cannot be resolved without scraping letterboxd.com,
which Floppy does not do. Films therefore resolve the way the Trakt
importer's title search does:

1. An explicit TMDB id, or an IMDb id resolved through TMDB's find.
2. Otherwise a TMDB title search that must return exactly one film whose
   normalized title matches exactly and whose year equals the export's year.

Ambiguous and unfound titles are skipped with a warning naming the film;
nothing is guessed. Match decisions are not saved for later runs, so each
import repeats the same conservative matching.

## Ratings, reviews and tags

- Ratings must be half-stars from 0.5 to 5. They are stored doubled on
  Floppy's 0–10 scale, so 4.5 stars is a 9. A value outside that grid imports
  the film unrated, with one summary warning.
- `ratings.csv` is the film's current rating, so it is stored on the film's
  watch entries and wins over the rating a diary row recorded on the night. A
  diary rating is kept when the film has no `ratings.csv` row.
- Reviews become private notes on the watch they were written for (HTML in a
  review is flattened to plain paragraphs). Nothing is published. Floppy
  notes have no spoiler marker, so a review Letterboxd marked as containing
  spoilers imports as a private note like any other, with one summary
  warning; the `spoilers` marker is not kept as a tag.
- Diary and review tags become tags on the film. Floppy tags items rather
  than individual watches, so tags from every diary entry for a film are
  collected onto it.
- A malformed or blank diary date imports the watch undated rather than
  inventing one. The `Date` column in `watched.csv` and `watchlist.csv` is
  when the film was marked, not watched, and is never used as a viewing date.

## Modes and re-importing

Only **New** and **Overwrite** apply, as with a Trakt data export: the
watchlist-only and collection-only modes would silently run the full import,
so the upload form and the API refuse them.

- New adds what is missing. A watch already recorded on the same date is
  skipped, an undated watch for a tracked film is skipped, and ratings,
  reviews and tags for films tracked before the run are left as they are.
  Re-importing the same archive therefore adds nothing.
- Overwrite replaces each film the archive touches. An upload with no diary,
  watched or reviews file is downgraded to New with a warning, so a lone
  `ratings.csv` cannot strip the watch status of every rated film.
- Films you deleted in Floppy are never recreated, in either mode.

Rows that cannot be trusted (no title, or more columns than the header
declares) are skipped and counted in one warning. A file that cannot be
decoded, or has no Name/Title column, is skipped with its own warning.
Progress and the warnings summary appear with the import task, like every
other file import.

## Archive safety

Members are only ever read in memory. The reader caps the member count and
the total uncompressed size, skips members whose paths are absolute or escape
the archive, and never reads `deleted/`, `orphaned/` or `likes/` content, so
a crafted archive cannot smuggle excluded sections in under a familiar name.

## Known limits

- Per-watch diary ratings are historical snapshots. When `ratings.csv` also
  rates the film, the current rating replaces them on the watch entries; the
  snapshot is kept only when the film is absent from `ratings.csv`.
- List item notes (the `Description` column in a list file) are not imported:
  Floppy lists have no per-item notes. Their count is reported in the import
  warnings.
- Two watches of one film on the same calendar date collapse into one, the
  same way Letterboxd's own importer combines them.
- Likes, comments, followers and profile data in the export are not imported.
