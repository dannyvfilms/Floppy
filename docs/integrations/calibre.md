# Calibre

Floppy imports the books in a Calibre library from a catalog CSV. No running
Calibre server is needed.

## Export from Calibre

1. Select the books you want, or the whole library.
2. Open the menu on **Convert books** and choose **Create catalog**.
3. Choose **CSV** and pick the fields. `title` is required. `authors`, `isbn`,
   `identifiers` and `uuid` make matching and re-imports more reliable.

Then upload the file under **Settings > Providers > Calibre > Import**.

## What is imported

| Calibre | Floppy |
|---|---|
| Each book | A digital copy in your collection |
| `timestamp` (date added) | When the copy was collected, never a read date |
| `tags` | Your tags on the book |
| `rating` | Only if you choose a status for rated books |

Books are matched to your library by ISBN or title and author, then to Hardcover
and Open Library. A book neither knows is added as your own manual book, keeping
its authors, ISBN, series, publisher, publication date and description.

No book is marked read by default. Calibre's metadata download can fill the
rating column with a public rating, so ratings are opt-in: choose **Rated books
are read** or **Rated books are planned**. A book you already track keeps its
status and dates.

## Importing again

Books already imported are skipped, identified by `uuid`, or by `library_name` and
`id` together, or else by title, author and ISBN. **Overwrite** refreshes their collected date, tags and rating instead. A
book removed from Calibre is not removed from Floppy.

## Not imported

Custom columns (`#name`), cover and ebook files (their paths are on your
computer), reading positions, and XML or EPUB catalogs.
