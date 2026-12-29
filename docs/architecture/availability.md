# Server availability

Media cards can say which of a user's servers hold a title. The same records
drive the source labels in Collection.

## One table, one registry

`CollectionSourceState` holds one row per user, item, provider and server.
`integrations.availability.PROVIDERS` lists the providers. Cards, the settings
page and the API read that registry and name no server themselves.

## A provider must report removals

A badge is only useful if it disappears when the file does.

| Provider | How it stays true |
|----------|-------------------|
| Radarr, Sonarr, Mylar3, Kapowarr | Each scheduled sync compares the whole library and prunes |
| Jellyfin | Webhooks as things change, plus a full listing every 6 hours |
| Plex | A full listing of the servers the account owns every 6 hours |

The listings (`integrations.inventory`) run only for users who chose Plex or
Jellyfin, and once when they first choose one. They match titles Floppy already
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

The settings toggle, the badge and the API pick it up.

## What cards show

The badge is chosen per user under Settings, Media Cards, and is off until then.
A disconnected server stops badging at once. Public and shared pages never show
it. Episode cards do not show it; a show's card shows it when the server holds
any of its episodes.

A title is matched by its TMDB, TVDB or IMDB id. A title tracked only under
another provider's id, such as a MyAnimeList anime, is not matched by the Plex
or Jellyfin listing.
