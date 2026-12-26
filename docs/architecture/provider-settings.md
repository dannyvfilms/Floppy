# Provider settings

Settings are organized around services rather than separate configuration
screens. `users.provider_catalog` declares each provider's supported
capabilities, media types and tabs. The directory at `/settings/providers`
combines search, capability and media-type filters. A provider's canonical page
is `/settings/providers/<slug>`, with `?tab=<tab>` selecting a section.

Tabs appear only when the provider supports their contents, in this order:
Overview, Connection, Metadata, Import, Tracking, Sync, Activity. File-only
imports have no Connection tab. A configured credential makes an operation
available; it does not mean that an import, intake rule or outbound sync is
enabled or healthy.

The directory uses the Import Data tile layout with shared source identities and
short descriptions. Detailed capability and setup state lives on provider pages. Its unboxed search and two dropdowns follow the Lists hub toolbar;
search and filters combine without replacing the toolbar. Credential and outbound
settings share a provider row.

The page shell reuses the existing forms, validation, action routes and jobs.
Credential setup does not silently enable capabilities. Existing combined
connect-and-import workflows disclose their immediate and recurring intake
before the setup action. Connection owns credentials and setup identity; Import owns historical
and recurring inbound pulls; Tracking owns event-driven intake; Sync owns
outbound writes from Floppy. A recurring import is still Import.

## Metadata source preferences

`users.metadata_views.metadata_context` builds credentials and source controls
for a provider. Credential storage and resolution stay in
`app.providers.credentials`; personal keys, instance-wide keys and environment
values retain their existing precedence and permission checks. Provider pages
do not render stored personal secrets or place them in navigation URLs. Connection
shows instance and personal fields inline; instance fields remain read-only for
non-superusers and when their values are set in the environment. The Read-only
badge explains access, and the key badge links to the provider or opens its
additional setup instructions when needed.

Metadata source cards share the existing user preference for each library type.
TV, anime, books and comics have a selectable default; other library types show
their supported sources without inventing a new preference. Changing a default
affects new titles. Existing library conversion and migration remain separate,
explicit operations with their existing data-safety warnings.

### Move an existing TV show

The single-show confirmation and the library-wide Settings action move only
the current viewer's tracking. The scheduled TVDB move and the administrator's
duplicate command can affect several viewers. The command's username option
selects candidate shows. Its preview checks every viewer who would be affected.

Floppy verifies the TMDB and TVDB series addresses and checks both libraries
for tracking that would overlap. An episode number or a similar title is
insufficient to identify an episode across catalogs. When Floppy cannot
verify a move, the confirmation and the command report the reason. An explicit
single-show preview or library-wide move can collect missing official episode
evidence before checking the move again. Tracking changes only after the
transaction rechecks that evidence and the viewer's library.

Floppy records the catalog, series, episode order and edition that supplied
each native season or episode ID. A series can use a different ID space from
its episodes. A link between episodes needs an explicit provider reference
and unique membership in the relevant catalogs. Reports from a viewer's media
server retain their owner and source. Existing IDs with unknown provenance
require independent verification before they can authorize a switch.

An IMDb episode rating records the title that supplied its score and vote
count. Floppy uses the provider's verified IMDb episode ID when available.
For the standard episode order it can also look up a rating by season and
episode number. The rating link opens the IMDb title that supplied the value.
Historical scores remain visible while their rating subject is unknown. The
episode page adds the link when the rating refresh records that subject.
A number-based rating lookup never creates a catalog link.

For an approved move, each tracker keeps its identifier and the address of
its first source Item. The original provider Item remains available. Submitting
the single-show form verifies that its match and library inventory still agree
with the preview. The writer checks the inventory again under a database lock
before updating tracking.

SQLite and PostgreSQL enforce parent and episode ownership when a writer uses
an address that changed during a switch, as well as immutable published
identities and manual watch addresses. A migration that rebuilds an Item, TV,
Season, Episode, MoviePlay, Anime, FloppyIdentity or EpisodeOrder table on
SQLite must remove the `0238_identity_database_triggers` triggers before the
rebuild and reinstall them afterward. Verify that a stale or immutable write
still fails on the upgraded database.

A library's default metadata provider supplies its catalog records. A viewer
can also rank display sources for video titles and artwork, choose a different
order for an individual field, and control which public provider ratings they
see. Supplemental services for other media retain their own roles. See
[Game artwork](game-artwork.md).

### Published display fields

An explicit catalog refresh and the metadata backfill collect fields from
successful TMDB, TVDB and MyAnimeList responses. The writer checks the
physical source and native address before attaching a value. A season
listing can supply an episode thumbnail only when the episode's stored native
ID matches the official series and season. A show's backdrop remains on the
show so readers can name the artwork's actual source. Viewing a page or
selecting a preference does not publish provider data. A refresh in a viewer's
own language stores a separate observation when the item participates in field
selection. Shared catalog columns use the server language. The background
language repair leaves those columns alone for participating libraries.
Refreshing catalog art also preserves any uploaded cover already on the Item.

The stored request language identifies which lookup supplied the data. A
field's own language comes from the provider's translation or artwork record
when available. Each field and aggregate rating has its own observation
time. An explicit withdrawal supersedes an older value. A missing optional
key or a failed fetch leaves the last successful value available. Concurrent
partial fetches can contribute different fields. TheTVDB artwork roles use
its published type catalog. Its popularity score is separate from a viewer
rating. [TVDB API guide](https://github.com/thetvdb/v4-api#scores)

The first selection of Custom saves the Item's stored values once. Later
selections preserve that shared snapshot, including any shared edits and
cover. A normal catalog edit of a supported display field belongs to the
signed-in viewer's permanent title address. Explicitly editing Custom or a
manual Item retains the shared editing behavior. A partial edit changes only
the fields supplied.

An owned title on any display provider can also be edited in place from its
Metadata tab (issue #1798). Only fields whose values actually changed are
saved: supported display fields go to the viewer's private overrides on video
titles, and the remaining shared fields are locked in the manual payload
(`_locked_fields`), which also stops metadata refreshes overwriting them.
A field can be locked without editing it, and unlocking hands it back to the
provider. Provider displays overlay exactly the locked
fields — including a cleared field, which hides the provider value — while
untouched fields keep following the provider. The Custom snapshot carries no
lock, so it never leaks into a provider display. Non-video titles have no
permanent address, so all of their edits are shared and marked the same way;
a comic issue's edited title also replaces the placeholder name in its
series' issue list. The apps read the editable specs and values from the
`editor` block of `GET /api/v1/metadata/items/{id}/` and save through the
matching PATCH.

## Shared destinations and compatibility

Activity uses the existing import runs, schedules, sync results and matching
records. A provider's Activity tab scopes or links to those same records; it
does not introduce a second logging system.

Data Management contains file exports, backup restoration, imported-data
cleanup and library repair. Access & Tokens contains credentials and client
authorizations granting access to Floppy. Those authorizations are distinct
from credentials Floppy uses to access a provider.

Legacy settings URLs redirect to a provider tab, filtered directory or shared
destination and retain useful query parameters. Existing mutation endpoints
remain valid. Return destinations supplied by forms are validated with
`app.helpers.safe_return_url` before navigation.

When adding a capability, declare it from implemented behavior, reuse the
appropriate settings context and form, and check both its provider destination
and the existing action endpoint. Do not infer capability support from the
presence of an API key.
