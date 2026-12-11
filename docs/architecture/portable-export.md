# Portable export

Floppy has two export formats with different jobs. The CSV backup is the
lossless, restorable format written by the scheduled backup and consumed by the
importer. The **portable export** is a separate, read-only archive for
spreadsheets, personal tools and archives. Its code is
`src/integrations/portable_export.py`; the browser route is
`/export/portable` and the API route is
`/api/v1/export/portable/`.

Changing the portable export does not change the backup CSV, the backup
schedule, webhooks or the REST API. Floppy cannot restore a portable export.

## The archive

The download is a ZIP named `floppy_portable_<date>_<time>.zip` containing:

| File | Contents |
| --- | --- |
| `library.csv` | One row per tracked title, plus one row per episode play. Music artists, albums and podcast shows are included as `music_artist`, `music_album` and `podcast_show`. |
| `plays.csv` | One row per distinct consumption record: movie plays, podcast listens, video views and audiobook listening sessions. |
| `lists.csv` | Custom list definitions owned by the viewer. |
| `list_items.csv` | List membership and order. |
| `collection.csv` | Owned copies, including physical and purchase details. |
| `README.txt` | The format name, version, generation time, conventions and column meanings. |

`FORMAT_VERSION` in the module and the `README.txt` carry the same number. Bump
it when a column is removed, renamed, or changes meaning. Adding a column at the
end is backward-compatible and does not need a bump; reading tools should ignore
columns they do not know.

## Identifiers and joins

- `record_id` is `<media_type>:<row>` and is stable within one archive. Join
  `list_items.csv` and `collection.csv` to `library.csv` with it.
- `source` + `source_id` identify the catalog item across tools.
- `floppy_id` is the permanent item UUID on this installation; `floppy_kind`
  names its type. Both are blank when an item has no permanent address.
- `parent_record_id` joins a season to its show and an episode to its season.
- An episode row in `library.csv` is one play. Repeated episode plays are
  separate rows. A movie's repeat plays are separate rows in `plays.csv`.

## Values and units

- Dates are ISO 8601 with a UTC offset. Blank means the date is unknown or was
  not set.
- A blank cell means unset or not applicable, never zero.
- Booleans are `true` or `false`.
- `rating_0_10` is always the underlying 0.0-10.0 rating, regardless of the
  viewer's display scale. Blank means unrated.
- `progress` is read with `progress_unit`: `episodes`, `pages`, `issues`,
  `minutes`, `plays`, `percentage` or `seconds`. A blank `progress_unit` means
  progress is not meaningful for that row.

## Privacy and spreadsheet safety

The archive contains only the requesting viewer's tracking, list and collection
data. It excludes provider credentials, tokens, cookies, settings and
`Item.watch_providers`, which are refetchable metadata rather than library data.
The viewer's own notes are included.

Text cells that begin with `=`, `+`, `-` or `@` are prefixed with an apostrophe
so spreadsheet software treats them as text instead of executing them as
formulas. This deliberately turns a custom value such as `-5` into text; the
leading apostrophe is the standard spreadsheet escape.

## Adding a media type

`library.csv` iterates `MediaTypes.values` through the media model managers, so a
new tracked media type appears without a second export implementation. Add its
`progress_unit` (or leave it blank when progress has no unit) and extend
`plays.csv` only when the type records distinct plays in its own table.
