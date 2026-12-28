# Who can open a self-made title

A title someone creates themselves (`Item.source == "manual"`) is private to the people
it belongs to. Everyone else on the server gets the same answer as for a title that does
not exist, so nothing confirms that it does.

The catalog stores each title once for the whole server and a manual item has no owner
column. Belonging is therefore worked out from the rows that point at it. The rule lives in
one place: `src/app/services/manual_access.py`.

## Who may open one

| The viewer | Opens it |
|---|---|
| Tracks it, or tracks the show or a season of it | Yes |
| Has it in their collection, or has a saved play state for it | Yes |
| Follows the manual podcast show, or listened to one of its episodes | Yes |
| Can read a list it is on: theirs, one they collaborate on or view, public, or unlisted | Yes. A listed show opens its seasons and episodes; a listed episode does not open the show |
| Was invited to it with Watch Together and has not declined | Yes |
| Anyone else, signed in or not | No, it does not exist for them |

Adding an entry to an existing title through the API is stricter: `may_use_manual_title`
wants the title in your library already. The web tracker accepts any title you may open, so
someone who finds a title on a shared list can track it from there.

Manual music artists, albums and tracks have an owner column and use
`visible_music_catalog` (`src/app/models/music.py`). Permanent `/floppy/...` addresses use
`can_view_identity` (`src/app/services/floppy_identity.py`).

Titles from a provider (TMDB, MusicBrainz, Open Library and so on) are public and are never
checked.

## Where it is asked

- **Every web URL and form address:** `ManualTitleAccessMiddleware`. A new route that takes
  `source` and `media_id`, or `item_id`, is covered without doing anything.
- **Every API URL:** the `CanOpenManualTitle` permission, installed globally. A view that
  sets its own `permission_classes` must list it.
- **Ids inside a request body or query**, and podcast show ids: the view asks, because only
  it knows what the number means. Use `openable_item_or_404`, `openable_item`,
  `openable_item_ids` (bulk) or `openable_podcast_show_or_404` instead of
  `Item.objects.get(id=...)`.
- **A search over the whole catalog:** narrow it with `library_items`.
- **Importers:** a file can name any id. The CSV importer gives a row its own title when the
  id belongs to someone else, and the CLZ importer only reuses a title the user may open.

`src/app/tests/test_manual_title_access.py` walks every route in the URL configuration as a
second person and fails if one names, links or changes the first person's title. Add a case
to `IdsInsideRequestsTests` for a new endpoint that reads an id from its body.

## Who may change one

The person who made a title changes the title itself, and everyone who has it sees the
change. Anyone else who has it changes only their own view, the way a provider title works.

| | The person who made it | Anyone else who has it |
|---|---|---|
| Name, description, cover, release date of a movie, show, season or episode | Changes for everyone | Changes for them alone. Unlocking the field returns the original |
| Other details of those (genres, runtime and so on) | Changes for everyone | Not offered, and refused |
| Books, games and other types without a permanent address | Changes for everyone | Not offered, and refused. Provider titles of these types have no personal edits either |
| Artist, album and track position of a song | Changes their own entry | Changes their own entry |
| Episodes of a manual podcast show | Adds, edits and deletes them | Listens only |

`may_change_original` decides. The catalog does not record who made a title, so the maker is
**the first person to add it among those who still have it**: the oldest tracking row, or the
oldest collection copy when nobody tracks it. Row order is used because dates can be edited
or imported. If the maker removes the title while someone else keeps it, that person
becomes the one who can change it, so a title is never left without anyone.

Personal values are `MetadataFieldOverride` rows. They show where a provider title's do: the
details pages, the editor and the API's detail and metadata replies. Lists and cards show the
original. A field someone has not changed keeps following the original. All cover routes go
through `custom_metadata.save_personal_image`; a new route that writes a title's name, cover
or details must ask `may_change_original` too. `src/app/tests/test_manual_title_edits.py`
holds the rule.

## What stays shared

- **Uploaded cover files.** `/covers/<sha256>` is served to anyone who has the full address.
  The name is a hash of the picture, so it cannot be guessed or listed.
- **Published reviews** show the title they are about, because the writer published them.
