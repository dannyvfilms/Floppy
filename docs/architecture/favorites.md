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
