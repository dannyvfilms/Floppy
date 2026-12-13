# Favorites

A favorite is one of the viewer's own tags. There is no favorites table, no
boolean on an item and no second membership store: heart state is membership of
a single reserved tag, so tag filtering, smart lists, saved views, bulk tag
editing and export/import apply without a parallel query path.

## Reserved tag

`Tag.kind = "favorites"` gives the tag an identity that survives a rename. The
value is blank for every ordinary tag. A unique constraint on `(user, kind)`
where `kind` is non-empty allows at most one reserved tag per viewer.

The tag is created only by the first successful favorite action
(`src/app/favorites.py`). Opening a rating surface or visiting Tags does not
create or expose it, so a viewer who never favorites has no extra tag.

If the viewer already owns an ordinary tag named `Favorites` (or
`favourites`, since names are case-insensitively unique), that tag keeps its
identity and its items. The reserved tag takes the next free numbered name
(`Favorites 2`, …) rather than being silently reclassified.

Removing the last assignment leaves the tag in place. Deleting the tag through
the ordinary tag UI removes its associations and returns the feature to its
unused state; the next favorite creates the tag again.

## Surfaces

The heart lives in the shared rating popup (`frontend/ui/RatingChip.jsx`) on
web and native. It writes only tag membership, never the score; the score
control writes only the score. Five-star scales place it inline after a
vertical divider, wider scales give it its own row.

Web writes go to `favorite_toggle` (`src/app/tag_views.py`); the Expo app and
other API clients use `GET`/`POST /api/v1/items/<item_id>/favorite/`. Both call
the same service and clear the tag-view caches, while the normal `ItemTag`
signals keep smart lists, Discover and Statistics current.

Tag editing, bulk tag actions and the tag detail API all write the same rows,
so removing or adding the reserved tag there changes the heart on the next
render. There is no heart or favorites badge on media cards, and no dedicated
favorites page or navigation item; build a view with the existing tag filter or
a smart list.

## People

A person can be favorited and tagged with the same tags. `PersonTag`
(`src/app/models/discovery.py`) joins a `Tag` to an existing `Person`
(identity is source plus `source_person_id`); there is no synthetic item and no
flag on `Person`. The person heart is membership of the same reserved tag, so
one Favorites tag serves media and people, and it is still created only by the
first favorite action. Favoriting needs no status, rating, list membership or
provider call. Deleting a tag, or a `Person`, removes its `PersonTag` rows (no
person merge workflow exists to reconcile).

Writes are explicit desired state, not toggles:

- `GET`/`POST /api/v1/people/<source>/<id>/favorite/` with `{"favorited": bool}`
- `GET /api/v1/people/<source>/<id>/tags/`
- `PUT`/`DELETE /api/v1/people/<source>/<id>/tags/<tag_id>/`

All return one projection, `favorites.person_tag_state`
(`{favorited, tags[]}`), which web and native render as the only source of
truth. A person who is not saved, or a tag owned by another viewer, is a 404.
Writes clear the tag-view caches. The person hero shows Favorite, Tags, Lists
and History as one action row and reuses `TagPreview` and `TagAssignmentDialog`.

After assignment, `/tags` counts people alongside items and shows a People chip
that opens `/tags/<id>/people` (web) or the `TagPeople` screen (native, backed by
`GET /api/v1/tags/<id>/people/`), with an empty state.

Limits: CSV and portable export are item-only, so person tag membership is not
exported by them (a full database backup keeps it), and this is not a lossless
round trip. Smart-list rules over people are a follow-up.
