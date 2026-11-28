# Catalog identity and playback

Floppy gives each movie, show, season and episode record a typed UUID. The identity keeps the original catalog address after the Item is deleted. An anime listing receives a typed address once its catalog identifies it as a movie or an episodic title.

- Web detail addresses use `/floppy/{kind}/{uuid}/`.
- REST details use `/api/v1/floppy/{kind}/{uuid}/`.
- The available kinds are `movie`, `show`, `season` and `episode`.
- A known legacy bookmark redirects temporarily and carries `Cache-Control: no-store`. If several original records share an old address, the web page offers the viewer the addresses they can access.

## Links, editions and parts

Link decisions retain their actor, scope and history. A shared change requires `app.manage_floppy_catalog` on the authenticated account. API tokens also need the applicable integration scope. A personal correction affects only its owner. Detail pages, lists and API reads apply their existing visibility checks before using a group.

Each source record keeps its own UUID. When linked records separate, every previously published address still resolves. An explicit separation blocks indirect links through other records. Catalog evidence can confirm a match within its own type and order. It cannot replace an explicit separation. The provider switch service confirms its exact inventory and evidence again under a database transaction before changing a tracker.

Title links group equivalent titles for browsing. Manual lists skip a linked peer when adding an existing title. Smart rules keep their physical Item memberships. A list card can show the viewer’s tracking on a peer. Collection quick-add reuses an owned copy across linked titles. An explicit add can create another physical copy. An edition can have a different running order or version. An edition-specific watch requires an explicit choice when the title offers several editions. Part membership identifies the content present in a package. A completed first part does not establish completion of another part.

## Saved plays, progress and sync

An addressed watch retains its viewer, original Floppy address, selected edition and concrete play ID. A server play retains the registered source account, server and event key when the source supplies them. Correcting one viewer's server record can move where that viewer sees a source play. The original receipt and the other viewers' data remain associated with their own sources.

History and Statistics count persisted viewing events. Progress counts distinct verified episode members in the selected catalog. Library filters apply to eligible physical tracker rows before selecting a representative from a linked group. In the separate-entry view, each row continues to address its original Item and tracker. Movie history responses expose exact edit URLs for MoviePlay records and for legacy tracker rows.

The season's REST episode rows include `watched`, `watch_count` and `last_watched_at` for the authenticated viewer's completed plays across verified matches. The existing per-tracker fields still describe the physically addressed entry. The episode's `air_date` stays independent of the viewer's viewing dates.

Flat History responses retain the provider-addressed `url`. The item includes its typed permanent address as `floppy_kind` and `floppy_id` when available.

The importer saves eligible unresolved deliveries before advancing the cursor. The worker can retry them when evidence changes. Reliable keys identify one delivery within the registered source scope. Floppy marks receipts without a reliable key as uncertain. Deleting a recognized source play keeps its receipt so redelivery cannot restore the watch.

Only an owner can attach playback to a manual Item. A saved mapping identifies the exact library bucket and episode order.

Linked reads use indexed title membership. Shared membership and a viewer's explicit corrections remain separate. Affected signed sync contexts can request a fresh snapshot. Legacy feeds carry per-viewer changes in sequence. Link publication invalidates the relevant cached library and statistics data after commit.

A manual list row keeps the saved Item's address. When the viewer's rating comes from a linked tracker they own, REST includes `tracking_address` for writing to that tracker.

## Field preferences

Each viewer can select a provider order for detail fields and set a different order for titles, descriptions, posters, backdrops, logos, episode thumbnails and release dates. A field without its own order inherits the viewer's default. An explicitly listed order limits selection to those providers. Canonical detail reads use persisted fields and cached supplementary data. A confirmed withdrawal can fall through to another provider. A failed or partial response retains the last confirmed value. Explicit metadata refresh and background backfill can save a requested secondary catalog’s fields on the tracked Item after verifying its provider address. The secondary observations retain their provider and language. An episode needs verified native membership in both catalogs before a secondary thumbnail can be saved.

The deferred gallery can fetch photos and trailers for a live title using default metadata. Gallery reads use cached artwork when the selected detail is restricted to stored data.

An eligible owner may set or clear a private value at the original typed address. An exact override wins over values inherited from linked live records. An empty string is an intentional override. Clearing a live field clears the viewer’s overrides across its linked live records. An archived address keeps its existing private override until its owner clears it. Shared Custom metadata and local covers retain their original visibility. An episode can use a backdrop from its known parent show. The field attribution records the supplying catalog, actual language when provided, and the source title. Older values can have unknown attribution.

Provider ratings retain their own score, scale and vote count. Metadata orders use TMDB, TheTVDB and MyAnimeList. Rating visibility applies separately to TMDB, TheTVDB, IMDb, MyAnimeList, Trakt, Rotten Tomatoes and OpenCritic. Enabled scores with saved values can appear together in the detail score row. Rating visibility and manual edits leave other viewers' settings and private ratings untouched.

## Export and restore

CSV exports retain original provider addresses and include the typed Floppy UUID for supported Items. Each movie tracker has a portable key. Each play carries its own source-qualified key, date, addressed title and selected edition. Reimporting the archive preserves distinct plays that shared a timestamp.

The importer accepts a known UUID when its native address agrees and the viewer can access its active Item. A tombstone keeps its original address when a provider reuses that address. An unfamiliar UUID can match one accessible local identity at an unambiguous native address. A valid unoccupied provider address with its own title can create a local Item. A native episode ID from an uploaded backup remains private until official evidence establishes the shared ID.

Unresolved tracker, list membership and collection copy rows stay in the importing viewer's private archive. Their matching backup categories include those rows on export. List memberships in the archive use the list name, and an ambiguous name keeps the membership in the archive. A playback receipt carries its source and event provenance separately. Restoring an installation from its database preserves published addresses, link decisions, pending source events, manual selections and sync state.
