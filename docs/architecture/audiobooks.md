# Audiobooks

An audiobook is a format of a book, not a media type. It is a `book` Item with
`format="audiobook"`, progress in minutes and `runtime_minutes` as its length.
An ebook or print copy of the same work is a separate Item, so pages and minutes
are never mixed; the book page links the formats.

## What each source provides

| Source | Progress and status | Dated listening sessions |
| --- | --- | --- |
| Audiobookshelf | yes | yes |
| BookOrbit (read only) | yes | yes |
| Plex music library | yes | no |

History only shows sessions a server reported. A current position alone never
creates a session.

## One audiobook on two servers

Audiobookshelf and BookOrbit can share one Item:

- BookOrbit joins an existing audiobook by title and author, unless the running
  times show a different recording.
- If BookOrbit synced first, the first Audiobookshelf sync moves that copy onto
  the Audiobookshelf Item. This needs an equal title, a shared author and
  running times within 3%.
- A book they share keeps the furthest position while unfinished, so the server
  that is behind cannot undo the other. A book on one server can still rewind.
- A status the user chose is kept as described in
  `app/services/synced_status.py`.

A book already listed twice is left alone. Removing the copy that is not from
Audiobookshelf lets the next BookOrbit change join the remaining one.

Plex audiobooks do not take part in these rules. A new audiobook source must
say how it matches, and add its cases to
`integrations/tests/imports/test_shared_audiobooks.py`.
