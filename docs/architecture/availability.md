# Server availability

Media cards can say which of a user's servers hold a title, and the library can
filter on it. The same records drive the source labels in Collection.

## One table, one registry

`CollectionSourceState` holds one row per user, item, provider and server.
`integrations.availability.PROVIDERS` lists the providers. Cards, the settings
page, the filters and the API read that registry and name no server themselves.

## A provider must report removals

This is only useful if it disappears when the file does.

| Provider | How it stays true |
|----------|-------------------|
| Radarr, Sonarr, Mylar3, Kapowarr | Each scheduled sync compares the whole library and prunes |
| Jellyfin | Webhooks as things change, plus a full listing every 6 hours |
| Plex | A full listing of the servers the account owns every 6 hours, from a fresh section list |

The listings (`integrations.inventory`) run only for users who turned on the
collection badge, and once when they turn it on. They match titles Floppy already
stores and create none. Like the other sources, what they record also appears in
Collection.

A listing removes rows only after a complete read. An unreachable server, an
owned Plex server that did not answer, a failed page or an empty library raises
before anything is pruned, so the previous rows stay.

## Adding a provider

1. Add the key to `CollectionSourceState.SOURCE_CHOICES`.
2. Add how to tell it is connected in `integrations/availability.py`. A test
   fails if the two differ.
3. Report its library with `record_inventory`, only after a complete read.

The card chip, the filter choices and the API pick it up.

## What people see

Settings, Media Cards, "Top-left badge" set to Collection replaces the status in a card's top-left
corner with where the title is collected. It is off until chosen. The chip names
the servers that hold the title, or else the recorded format such as Blu-ray. A
show or season counts when any of its episodes does. An upcoming-date chip and a
media type chip stay. Public and shared pages always show status.

While the collection badge is on, the desktop status menu in that corner is not
offered; status is still changed from the card's track action.

The Collection filter adds "On <server>" for each connected server
(`collection=on_radarr`). It works whether or not the badge is on, but Plex and
Jellyfin are only fully listed while it is.

A title is matched by its TMDB, TVDB or IMDB id. A title tracked only under
another provider's id, such as a MyAnimeList anime, is not matched by the Plex
or Jellyfin listing.
