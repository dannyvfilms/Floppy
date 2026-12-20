# Personal media associations

A viewer can link tracked media they own (for example an interview video) to
titles and people it relates to. These links are personal tags, not shared
metadata.

## Contract

- `MediaAssociation` rows are owned by one user and point from a source
  `Item` to exactly one typed target: a title `Item` (movie, TV, anime, game
  and the other targetable types in `TARGET_ITEM_TYPES`) or a `Person`.
  Conditional unique constraints reject duplicate links from the same source
  to the same target by the same viewer.
- The source must be media the viewer tracks; associations to media the
  viewer does not track are rejected as not found. Targets must be titles or
  people Floppy already knows, addressed by stable provider identity
  (`source` + `media_id` for titles, `source` + `source_person_id` for
  people). There is no free-text target.
- All reads and writes go through
  `src/app/services/media_associations.py`. Every query is scoped to the
  requesting user, so another viewer cannot read, create or remove someone
  else's association. Removal deletes only the identified owner's row.
- Associations never write shared provider credits
  (`ItemPersonCredit`/`ItemStudioCredit`), never appear in filmographies,
  cast/crew, related-title recommendations, play counts or public/shared
  payloads, and never feed video game attribution. `VideoGameLink` behavior
  is unchanged; a personal association to a game does not move watch time.
- Target pages show a **Personal Media** section listing only the signed-in
  viewer's linked source media, reverse-queried with video rows prefetched
  in one query (`personal_media_payloads`). Manual titles are visible as
  candidates only to viewers who track them.
- Public detail views and tokens without `watchlist:write` omit personal
  association controls and reverse listings from the detail projection.

## Surfaces

- Web/PWA: the Track window's Metadata tab (`Related Media` section in
  `src/app/metadata_panel.py` over the shared `MetadataSection` React card)
  manages links for tracked media. The API
  (`/api/v1/videos/<source>/<media_id>/associations/`,
  `/api/v1/associations/candidates/`, `/api/v1/associations/personal/`)
  and `/api/v1/associations/media/<media_type>/<source>/<media_id>/` expose
  the same service to native clients. Web and Expo share the Related Media
  editor on the detail page and the Personal Media list on target pages.
- Uploading screenshots/clips or attaching untracked external URLs is not
  part of this contract. It needs its own owner-only file/URL handling and
  must not reuse cover uploads as a general attachment store.
