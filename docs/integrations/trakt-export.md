# Trakt data export import

Settings > Providers > Trakt > Import > Source: Export file. Upload the `.zip`
from a Trakt data export (loose `.json` files work too). A successful import is
not proof that nothing was lost; read the section report it prints.

## Choices

| Choice | Default | Other |
|---|---|---|
| Repeats | **Combine.** Watches of one title within its runtime (up to 3 hours, 3 hours when unknown) count as one. With **Overwrite**, a show marked finished may also get episodes filled in that the file does not list. | **Keep all.** Every watch in the file is stored at its own time, and no watch is added that the file does not list. |
| Action | **Import.** | **Preview.** Reports what an import would change and writes nothing. |

Importing the same file again adds nothing with either Repeats choice. With
**Keep all**, watches are matched to stored ones by title and exact time.

Over the API, send `keep_plays` and `preview` (`"1"` to turn on) with
`POST /api/v1/imports/trakt-export/` or the provider file import.

## What the preview covers

It reads the file and your library, without contacting TMDB: watches that would
be added, combined or are already stored; records with no TMDB number; titles
**Overwrite** would delete and rebuild, with their stored watches; and Trakt
lists that would be deleted or lose items. A title TMDB no longer has can still
turn out unresolved in the import.

## Result report

For each section (history, watchlist, ratings, notes, comments, collection) the
result gives the number of records in the file, imported, skipped and
unresolved, and names the records left out with the reason (up to 20 names per
reason). Lists report items TMDB could not match.

## What is not preserved

Trakt history ids are not stored by the export import. Play counts in
`watched-movies.json` and `watched-shows.json` are not read; history is.

## Failure and retry

Sections are read one after another and saved together at the end.

- **Stops before or during saving:** no watches, ratings or watchlist entries
  are saved, and an **Overwrite** deletes nothing. Collection entries are written
  as they are read, so some may already be saved.
- **Stops during lists** (the last step): watches, ratings and watchlist are
  saved; your earlier Trakt lists are unchanged.

There is no resume point. Fix the problem and upload the same file again with
**Only new items**; what is already stored is skipped.
