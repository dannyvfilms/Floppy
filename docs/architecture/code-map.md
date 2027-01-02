# Code map

Statistics provider name and franchise attribution helpers live in
`src/app/stats_utils.py` and are shared by rankings and Media Story.

The page to read before the other architecture documents: which module owns a
subject, where new code of each kind goes, and what to search before adding a
helper. Each line points at the document that governs the subject; this page
does not restate those rules.

`scripts/check_code_map.py` fails when a path or test label in backticks here
does not exist. A change that adds a module or moves a responsibility updates
this page in the same pull request.

Start UI work with `npm run ui:plan` and `npm run ui:find`.
`scripts/ui_review.mjs` maps a diff to protected review scopes, checks signed
design references for the discovery command, and reports maintainer design
acceptance for `.github/workflows/design-acceptance.yml`, separate from
technical lint. The patterns in
`docs/ui/architecture-registry.json` drive `scripts/ui_patterns.mjs`, called by
`scripts/check_ui_architecture.mjs`. The same scan uses
`scripts/ui_heading_checks.mjs` for repeated titles and Back controls,
`scripts/ui_row_checks.mjs` for grouped rows and picker state, and
`scripts/ui_type_checks.mjs` for resolvable typography requirements. Dynamic
typography observations remain available for review without blocking the scan.
`scripts/ui_color_checks.mjs` checks resolved paint and
`scripts/ui_navigation_checks.mjs` checks destination placement.
`scripts/ui_choice_checks.mjs` checks explicit choice values,
`scripts/ui_toolbar_checks.mjs` checks toolbar ownership and controls, and
`scripts/ui_surface_checks.mjs` checks nested surfaces. Their advisory results
remain separate from baseline-compared findings. The existing
`scripts/surface_metrics.py` workflow supplies measured geometry to
`scripts/ui_toolbar_metrics.py`, `scripts/ui_layout_metrics.py`,
`scripts/ui_choice_metrics.py` and `scripts/ui_sheet_metrics.py`.
Media text, action and contrast observations use
`scripts/ui_media_metrics.py`, `scripts/ui_action_metrics.py` and
`scripts/ui_contrast.py`. Empty and recovery state traces use
`scripts/ui_feedback_metrics.py`. Heading and navigation observations use
`scripts/ui_heading_metrics.py` and `scripts/ui_navigation_metrics.py`.
Their Python tests run through the existing
`scripts/tests` unittest discovery.
`docs/ui/rule-coverage.json` links the design rules to their checks and known
violations. `scripts/ui_design.test.mjs` verifies the ledger against the contracts.
Django fallback starts are parsed by
`scripts/ui_template_controls.py`. `scripts/expo_dashboard.py` joins scan results
to page reach and source-map IDs for `npm run ui:inventory`. The dashboard uses the same
iOS and Android import trees, counting each path once per page. Its separate shell inventory
resolves app frame, drawer and search imports from `expo/App.js` for each platform.
`scripts/tests/test_expo_dashboard.py` covers platform resolution and page totals.
`scripts/ui_library.mjs` counts the uses that still set a shared component's look, for the dashboard's Components tab; `frontend/ui/InteractionGallery.jsx` is its live examples. See `docs/architecture/ui-modernization.md`.
Design contracts are defined once in `docs/architecture/ui-design-components.md`
and `docs/architecture/ui-design-layouts.md`; `docs/ui/design-index.json` maps them
to families, owners, layouts and proposed capabilities, and
`scripts/ui_design.mjs` prints them for `ui:find` and `ui:plan`.

`frontend/pages/MusicView.jsx` owns music tabs, page state and the two web
grid entry points. `expo/app/screens/MusicScreen.jsx` composes detail pages
from `frontend/ui/MusicParts.jsx` and editor adapters from
`expo/app/components/MusicParts.jsx`. Those adapters frame notes, listen dates and
manual episodes with the sheet editor toolbar (`frontend/ui/RatingSheet.jsx` over
`renderBrowseSheet`), confirm loss with `frontend/settings/ConfirmDialog.jsx` and
build their rows from `frontend/ui/GroupedRows.jsx`.

Tracking numeric fields and manual entry scores share
`frontend/ui/NumberPickerRow.jsx`. The manual entry browser form binds its
native input through `frontend/ui/mountCreateEntryScore.jsx`.

## Where things live

Django apps live under `src/`. Paths below are repository-relative.

| Subject | Owning modules | Governing document |
|---|---|---|
| Native screen history and return freshness | `expo/App.js` (history entries), `expo/app/navigation/ScreenLayer.jsx` (retained screens), `expo/app/navigation/retainedStack.mjs` (how many stay and when they reread), `expo/app/data/writeVersion.mjs` | `docs/ui/component-register.md` |
| Native incoming links | `expo/app/routes/+native-intent.js` (Expo Router launch and resume), `expo/app/data/incomingLinks.js` (playback and provider handoff), `expo/App.js`, `expo/app/screens/ProviderDetailScreen.jsx` and `expo/app/screens/OnboardingScreen.jsx` | `docs/ui/source-map.md` |
| Now Playing system surfaces | `src/app/services/playback_surface.py`, `src/app/services/playback_push.py`, `src/api/fork_views_playback_surface.py`, `src/app/tasks_playback_surface.py`, `src/app/checkin_session.py` (timed game pause and resume), `expo/modules/now-playing/`, `expo/app/data/useNowPlayingSurface.native.js`, `expo/plugins/iosSigning.js` and `scripts/build-ios-personal.sh` | `docs/architecture/now-playing-surfaces.md` |
| Models and their querysets | `src/app/models/` (one file per subject; `src/app/models/item.py` scopes catalog rows to a series, library and episode order for detail and Collection; `src/app/models/manager.py` holds the per-row hydration and progress annotations shared by detail, Home and list pages) | `docs/agents/domain_model.md` |
| List-shaped pages (media list, list pages, Home shelves, list API) | `src/app/library_query/` decides which rows and in what order; `src/app/media_list_views.py` renders one page of them; `src/app/media_list_filters.py` is the API entry; `src/app/backdrops.py` supplies the opt-in list `backdrop` field | `docs/architecture/library-query.md` |
| Search page filters and people | `src/app/search_filters.py` reads the filters, applies them to the library and TMDB rows and finds people by name; `src/app/search_views.py` builds the page; `frontend/ui/searchFilters.js` holds the state for web and Expo | `docs/ui/source-map.md` |
| Media cards and rails | `frontend/ui/MediaCard.jsx`, `frontend/ui/MediaCard.web.jsx`, `frontend/ui/MediaCardActions.jsx` (quick actions and reorder controls), `frontend/ui/ArtworkImage.jsx` and platform adapters, `frontend/ui/Rail.jsx` and platform adapters, `expo/app/surfaces/MediaCardSlot.jsx` (native action host) | `docs/architecture/media-card.md` |
| Detail pages | `src/app/floppy_identity_views.py` (permanent bookmarks, legacy redirects and signed forms), `src/app/identity_track_forms.py` (explicit edition and addressed play creation in the ordinary tracker dialog), `src/app/metadata_panel.py` (props for the Track window's Metadata tab sections, drawn by `frontend/ui/MetadataPanel.jsx` over the server forms), `src/app/services/floppy_identity.py` (viewer and public-list access shared with the API), `src/app/media_details_views.py`, `src/app/detail_types.py` (what differs per media type on the shared detail page: title identity, tracking button label and hidden fact keys), `src/app/podcast_views.py` (show page and the episode/show/history adapters the track modal shares), `src/app/detail_secondary_props.py` (sidebar fact formatting shared with the API, and the cached genre tallies behind it), `src/app/season_details_views.py`, `src/app/detail_builders.py`, `src/app/detail_related.py` (also the stable Related Titles categories served to `frontend/ui/DetailRelated.jsx` through `frontend/ui/relatedTitleModel.js`, persisted per media type by `DetailRelatedTheme.web` and `expo/app/data/relatedTitlePreferences.js`); music pages in `src/app/music_views.py`, with the artist page's albums and totals (shared with the artist API) in `src/app/music_artist_page.py` | `docs/architecture/media-card.md` |
| Person pages and credit ages | `src/app/people_views.py` (person and studio pages), `src/app/credit_ages.py` (age at a credit and its wording, used by the pages, cast cards and `/api/v1/people/.../credit-age/`), `src/app/credits.py` (stored people and credits) | `docs/architecture/media-card.md` |
| Published reviews | `src/app/review_views.py` (durable review links and the per-profile review board), `src/app/services/reviews.py` (every note-bearing tracker, visibility enforced server-side); the note text itself stays on the tracker row and its existing editor | `docs/agents/view_authentication.md` |
| History | `src/app/history_views.py`, `src/app/history_processor.py`, `src/app/history_cache*.py`, `src/app/history_artwork.py` (wide art for the list layout), `frontend/ui/HistoryRow.jsx` (shared list presentation), `frontend/ui/HistoryFeed.jsx` with `frontend/ui/historyRecycling.js` (which entries stay mounted in the app, in blocks), `frontend/ui/MediaCard.jsx` (runtime badge), `expo/app/routes/history-preview.jsx` (native row review) | `docs/architecture/history-memory.md` |
| Expo sheet dismissal and nested pickers | `expo/app/components/AdaptivePresentationSheet.jsx` owns presentation lifecycle and overlay placement; `expo/app/surfaces/SelectRowPicker.ios.jsx` supplies Liquid Glass single and multiple selections | `docs/ui/react-components.md` |
| Anime Seasons (MyAnimeList seasonal grid in Discover) | `src/app/anime_seasons.py` (the season read, preset row and page model), `src/app/anime_seasons_views.py` (web page), `src/api/fork_views_discover.py` (`/api/v1/discover/anime-seasons/`), `mal.seasonal_anime` in `src/app/providers/mal.py` | `docs/ui/component-register.md` (DISCOVER) |
| Floating search scroll edge | `expo/app/surfaces/NativeShell.ios.jsx` (search layout and safe-area coverage), `expo/app/components/Screen.ios.jsx` (content inset), `expo/app/data/useEdgeColor.js` (theme tint), `frontend/ui/ScrollEdgeBlur.jsx` and `frontend/ui/FrostedSurface.jsx` (platform presentation) | `docs/ui/source-map.md` |
| Progress page (what is left to watch) | `src/app/progress_page.py` (the read, built from `src/app/tv_sort.py` time-left records), `src/app/progress_views.py` (page and breakdown), `src/api/fork_views_progress_page.py` (`/api/v1/progress/`) | `docs/architecture/library-query.md` |
| Ratings page (coverage, unrated and rated lists, similar titles, agreement) | `src/app/ratings_page.py` (the reads), `src/app/ratings_views.py` (page shell), `src/api/fork_views_ratings.py` (`/api/v1/ratings/`, including the back-to-back rating write) | `AGENTS.md` |
| Statistics | `src/app/statistics*.py` (pipeline), `src/app/statistics_deferred.py` (what the page leaves out of its first response and serves from `statistics_detail`; see `docs/architecture/statistics-payload.md`), `src/app/stats_*.py` (sections), `src/app/statistics_streaks.py` (shared calendar-day streak model, per-content day attribution, streak insight payloads), `src/app/statistics_goal_cards.py` (Highlights candidates), `frontend/ui/statisticsHighlightScope.js` (live Highlights selection), `src/app/statistics_rankings.py` (ranked activity, ratings and interest contributors), `src/app/statistics_title_facts.py` (facts about each title kept between range rebuilds), `src/app/media_concepts.py` (versioned, conservative table that folds differently worded provider labels into one shared concept for Media Story; related concepts are parent links, never merges), `src/app/statistics_title_terms.py` (subjects several channels share in video titles, found deterministically and labelled as inferred), `src/app/services/podcast_categories.py` (fills a tracked show's empty genres from its feed's Apple categories), `src/app/services/youtube_api.py` (optional YouTube Data API key: batched video topics and languages, refreshed at 20 days and deleted at 30), `src/app/services/youtube_game_inference.py` (links an untagged episode to the game its explicitly tagged series names, as an inferred, correctable `VideoGameLink`; also names a video's game franchise for Media Story), `src/app/services/youtube_metadata.py` (category, keywords, channel id and publish date read from the watch page the game-tag lookup already fetches), `src/app/statistics_temporal.py` (how an interest developed across the months of a year: transition, emerging, sustained, concentrated), `src/app/statistics_baselines.py` (which years an annual Media Story year is compared with: local, historical, transition), `src/app/statistics_trends.py` (Your Media Story observation discovery, scoring and selection, fed by the aggregator day walk through `TrendCollector`; snapshot export/offline replay; diagnostics via the `simulate_media_story` and `diagnose_media_story` commands), `src/app/statistics_export.py` (text and CSV export of every statistic in a range's snapshot, walked generically so new statistics appear without edits; per-year sections), `src/app/statistics_scope.py` (server-side `media_type` projection of a range payload for both API read surfaces), `src/app/statistics_views.py` (web view and comparison labels and totals shared with `src/api/fork_views_statistics.py`); `frontend/ui/StatisticsSummary.jsx` (overview and Highlights) and `frontend/ui/StatisticsRankings.jsx` (Top Content, Top Interests and drill-down), `frontend/ui/StatisticsMediaStory.jsx` (Your Media Story featured observation and period rail) and `frontend/ui/statisticsInterestRows.js` (interest merging and identical-studio consolidation); range, media, compare, export and refresh controls in `frontend/ui/StatisticsToolbar.jsx` (export delivery: `frontend/ui/statisticsExport.web.js` and `.native.js`) (web bridge: `mountStatisticsSummary.jsx` and `src/static/js/date-range.js`; iOS system menus and rail: `expo/app/surfaces/StatisticsMenu.ios.jsx`); preferences form in `frontend/ui/StatisticsPreferences.jsx` with Expo trigger adapters `expo/app/surfaces/StatisticsPreferencesTrigger.jsx` and `expo/app/surfaces/StatisticsPreferencesTrigger.ios.jsx` | `docs/architecture/statistics-sync.md` |
| Discover | `src/app/discover/`, `src/app/discover_views.py`, `src/app/tasks_discover.py` | |
| Writing plays and tracking state | `src/app/services/` (one module per write subject; `src/app/services/manual_music.py` creates or relinks a manual Artist -> optional Album -> Track hierarchy for the custom-entry form and metadata editor; `src/app/services/rewatch_actions.py` is the TV/season rewatch start/stop/cancel layer the web views and API share; `src/app/services/album_merge.py` is the one album merge — eligibility, read-only plan, transactional execution and the durable `AlbumMergeAlias` — used by canonicalisation, scrobble dedupe, enrichment, artist merges and the manual superuser action in `src/api/fork_views_music.py`, mounted on the web artist page by `frontend/ui/mountAlbumMergeIsland.jsx`), `src/app/fork_services_*.py` (movie, episode, music, podcast and history writes the API shares), `src/app/services/podcast_listening.py` (sittings within a podcast listen and the listening rows History and Statistics read), `src/app/save_views.py`, `src/app/track_actions.py` | `docs/architecture/watched-state-sync.md`, `docs/architecture/podcast-plays.md` |
| Metadata providers | `src/app/providers/` (one module per provider; `src/app/providers/services.py` dispatches and owns the HTTP session) | `docs/architecture/outbound-fetch.md`, `docs/architecture/provider-credential-consumers.md` |
| Switching a tracked TV show's provider | `src/app/services/tv_switch_decision.py` verifies the provider pair, inventories retained records and coordinates shared moves. `src/app/services/sync_lock.py` protects the transaction. `src/app/services/library_migration.py` transfers one viewer's tracking. | `docs/architecture/provider-settings.md` |
| Stored Rotten Tomatoes scores and the background lookup behind the Critic Rating sort | `src/app/services/rottentomatoes_scores.py`, `src/app/tasks_rottentomatoes.py` | |
| Backloggd community game ratings (experimental, off by default) | `src/app/providers/backloggd.py` (public page parsing), `src/app/services/backloggd_scores.py`, `src/app/tasks_backloggd.py` | |
| Catalog season and episode IDs | `src/app/services/episode_evidence.py` validates provider response fields and records provider responses and viewer-scoped reports. `src/app/models/episode_evidence.py` stores the source, scope and revision of each observation. `src/app/services/episode_matching.py` checks membership and typed IDs. `src/app/services/imdb_ratings.py` selects the IMDb title whose aggregate rating is displayed. | `docs/architecture/provider-settings.md` |
| Permanent video addresses and viewer groups | `src/app/models/floppy_identity.py`, `src/app/services/floppy_identity.py` | `docs/architecture/catalog-identity.md` |
| Who may open a self-made (manual) title | `src/app/services/manual_access.py`; asked for every URL by `ManualTitleAccessMiddleware` (`src/app/middleware.py`) and `CanOpenManualTitle` (`src/api/authentication.py`) | `docs/architecture/manual-title-access.md` |
| Trusted field observations from metadata sync and provider refresh | `src/app/services/metadata_observations.py` | `docs/architecture/provider-settings.md` |
| Stored display metadata and viewer field overrides | `src/app/models/metadata_observation.py` | `docs/architecture/provider-settings.md` |
| Viewer field order, stored metadata projection, and owner overrides | `src/app/services/metadata_fields.py` selects values and supplies shared browser and API provenance and rating visibility. `src/app/services/metadata_resolution.py` loads the per-viewer source and language preference. `frontend/providers/MetadataFields.jsx` presents priorities, field sources and overrides on Django and Expo. | `docs/architecture/catalog-identity.md` |
| Linked episode history and completion | `src/app/services/identity_watches.py`, `src/app/services/progress_breakdown.py` | `docs/architecture/catalog-identity.md` |
| Watched together (sharing one entry with other people, their answers, automatic adding) | `src/app/services/watch_together.py`, `src/app/models/watch_together.py`, `src/app/tasks_watch_together.py`, `src/api/fork_views_watch_together.py` | A share copies title, status, dates and progress, never the score or notes |
| Retained source playback | `src/integrations/external_references.py` manages source records and `src/integrations/playback_portable.py` exports and restores them. | `docs/architecture/catalog-identity.md` |
| Game metadata (two sources) | `src/app/providers/igdb.py` (default), `src/app/providers/vndb.py` (visual novels, no credentials; `NEVER_STAND_IN_SOURCES` in `src/app/config.py` keeps it from answering for IGDB) | `docs/agents/media_type_integration.md` |
| Game artwork | `src/app/game_artwork/` | `docs/architecture/game-artwork.md` |
| Imports, scheduled syncs and webhooks | `src/integrations/imports/`, `src/integrations/tasks/`, `src/integrations/webhooks/` | `docs/architecture/webhook-write-rules.md`, `docs/architecture/webhook-delivery.md`, `docs/architecture/connection-health.md`, `docs/architecture/audiobooks.md` |
| Undo one import run | `src/app/services/import_undo.py` (finds every model with an `import_run` field; no per-provider list). Rows are stamped by `stamp_import_run` in `src/integrations/import_scope.py`, so importers never set it. A new play or tracker model needs the field; `app.tests.test_import_undo` fails without it | |
| Calibre catalog import | `src/integrations/imports/calibre.py` (reads the CSV, keeps owned copies); title and author normalisation shared with other importers is `src/integrations/imports/title_matching.py` | `docs/integrations/calibre.md` |
| Reading a hosted ListenBrainz account | `src/integrations/listenbrainz_api.py` (read-only client for listenbrainz.org), `src/integrations/tasks/_listenbrainz.py` (polling new listens, full-history export and its cancel). The file import is `src/integrations/imports/listenbrainz.py`; scrobblers submitting to Floppy go through `src/api/listenbrainz_views.py` | `docs/integrations/listenbrainz.md` |
| Trakt data export import | `src/integrations/imports/trakt_export.py` (reads the file through the Trakt importer), `src/integrations/imports/trakt_export_preview.py` (what an import would change, writes nothing), `src/integrations/imports/trakt_export_report.py` (per-record outcomes). | `docs/integrations/trakt-export.md` |
| Importing only some media types | `src/integrations/imports/media_types.py` lists what each source offers and holds the running import's choice; `helpers.should_process_media` and `bulk_create_media` enforce it, and importers that write elsewhere ask `media_types.selected` | |
| Netflix import and its review | `src/integrations/imports/netflix_export.py` (reads the file), `src/integrations/imports/netflix.py` (matches and records), `src/integrations/netflix_settle.py` (settles whole shows, suggestions), `src/integrations/netflix_triage.py` (review rules) | `docs/agents/netflix_import.md` |
| Lifetime of queued scheduled imports | `src/integrations/schedule_expiry.py` gives every recurring import schedule one period to be picked up, so a stalled worker cannot leave a backlog. |  |
| Backups and exports | `src/integrations/exports.py` owns the restorable CSV backup, scheduled backups and provider-shaped exports; `src/integrations/portable_export.py` owns the read-only portable ZIP of concept-specific CSVs and must not change the backup format | `docs/architecture/portable-export.md` |
| View caches | `src/app/cache_utils.py` | `docs/architecture/view-caches.md` |
| Durable archive of tracked metadata and artwork (`LOCAL_ARCHIVE`) | `src/app/local_archive.py` (tracked inventory, manifest reconciliation, retained URL and backdrop resolution), `src/app/models/local_archive.py` (entry/asset/alias manifest), `src/app/tasks_local_archive.py` (bounded background reconcile), `src/app/image_cache.py` (approved downloader, pinned cleanup and archive serving), `src/app/backdrops.py` (archived backdrop fallback) | `docs/architecture/local-archive.md`, `docs/architecture/provider-offline.md` |
| Jellyfin watched-state push | `src/integrations/jellyfin_sync.py`, `src/integrations/state/adapters/jellyfin.py` | `docs/architecture/watched-state-sync.md` |
| A rating-sync service (what differs per service, its login, shared pages and actions) | `src/integrations/rating_services.py`, `rating_login_flows.py`, `rating_views.py`, `src/integrations/state/rating_logins.py`; adapters share `state/adapters/rating_http.py`; where each title's rating is stored: `state/rated_rows.py` | `docs/architecture/rating-sync.md` |
| Bringing a provider's ratings in (comparison, conflicts, first import) | `src/integrations/state/rating_pull.py` over the service adapters in `src/integrations/state/adapters/`; runs in `src/integrations/tasks/_ratings.py`. Outbound edits stay in `src/integrations/state/ratings.py` | `docs/architecture/rating-sync.md` |
| Background tasks | `src/app/tasks.py`, `src/app/tasks_*.py`, `src/integrations/tasks/`, `src/lists/tasks.py`, `src/events/tasks.py`; queues in `src/config/celery.py` and `src/config/settings.py`; Statistics worker reverse routes in `src/app/statistics_urls.py` | `AGENTS.md` (queue rule under Local Commands) |
| Request priority (what a person waits on goes before deferrable and background work) | `src/app/request_lanes.py`; `scripts/slow_disk_repro.py` reproduces slow-disk behaviour | `docs/architecture/request-priority.md` |
| Checks an open page repeats on a timer (what changed elsewhere, is the job done) | `src/app/live_updates.py` (change stamp, `live_poll`), `src/api/fork_views_live.py`, `frontend/ui/poller.mjs`, `frontend/ui/usePoller.js`, `frontend/ui/livePoll.web.js`, `frontend/ui/playbackRefresh.web.mjs` (applies a Now Playing check to the cards already on Home), `expo/app/data/libraryChanges.js` | `docs/architecture/live-updates.md` |
| Calendar and release events | `src/events/` | `docs/architecture/calendar-reload.md` |
| Lists and smart lists | `src/lists/` (`src/lists/smart_rules.py` for rules, `src/lists/sort_preferences.py` for saved default sorts, `src/lists/covers.py` for a chosen list cover, `src/lists/editor.py` for what the web's settings, cover and preview windows receive, `src/lists/metadata_refresh.py` for Sync Metadata on a whole list, `src/lists/views_*.py` by subject) | `docs/architecture/library-query.md` |
| Text search that ignores accents and case | `src/app/text_search.py` (`fold_text`, and the `folded` lookup: `title__folded__contains=fold_text(query)`), `frontend/ui/foldText.mjs` for client filtering, `src/static/js/fold-text.js` for server-rendered pages | |
| Tags and favorites | `src/app/tag_views.py` (tag CRUD, per-item assignment and bulk actions), `src/app/tag_presentation.py` (display name, artwork and the media types that use a tag), `src/app/favorites.py` (the reserved per-user Favorites tag and the heart state, for items and people via `PersonTag`), `src/api/fork_views_people.py` (person favorite and tag endpoints) | `docs/architecture/favorites.md` |
| Home, settings and accounts | `src/users/` (`src/users/home_screen.py` for Home, `src/users/provider_views.py` for provider settings, `src/users/provider_payload.py` for the page model the web page and the app share, `src/users/provider_forms.py` for each provider's options, `frontend/settings/HomeScreenEditor.jsx` and `frontend/settings/homeScreenModel.js` for the Home screen editor) | `docs/architecture/provider-settings.md` |
| Permanent Floppy address and watch transport | `src/api/fork_views_identity.py` serves typed reads and owner actions. `src/app/services/identity_watches.py` retains the selected consumption. `src/integrations/playback_portable.py` restores individual private watches and their original addresses from an export. `src/app/services/sync_lock.py` publishes relationship corrections to affected viewers. | `docs/architecture/api-scopes.md` |
| REST API | `src/api/` (endpoints in `src/api/fork_views_*.py`, routes in `src/api/fork_urls.py`); `src/api/fork_views_capabilities.py` builds `/api/v1/capabilities/` from the update validator, record models and import dispatch maps | `docs/architecture/api-scopes.md` |
| Game franchises/collections (catalogue browsing) | `src/app/providers/igdb.py` (`game_group_profile`, `get_group_fields`), `src/app/game_group_views.py` (shared loader + web page + JSON contract), `src/api/fork_views_game_groups.py`, `src/app/tasks_game_groups.py` (membership backfill) | `docs/architecture/api-scopes.md` |
| MCP server (stdio and hosted HTTP) | `mcp_server/floppy_mcp/` (`client.py` for the REST hop, `hosted.py` for per-request bearer authentication) | `mcp_server/README.md` |
| REST change feeds and playback write receipts | `src/api/fork_views_sync.py` serves watched and progress feeds and records client checkpoints. `src/api/idempotency.py` handles receipt-backed playback and scrobble requests. | `docs/architecture/api-scopes.md` |
| Bundled MCP server and first-party Agent Skill | `mcp_server/floppy_mcp/server.py` exposes the agent-shaped tools; `mcp_server/floppy_mcp/skill.py` advertises the SEP-2640 Skills extension and `mcp_server/floppy_mcp/skills/floppy-history/SKILL.md` is the canonical skill text it serves. | `mcp_server/README.md` |
| SQLite, startup and process runtime | `src/config/` | `docs/architecture/sqlite-runtime-safety.md`, `docs/architecture/sqlite-startup.md` |
| Django templates and template tags | `src/templates/`, `src/app/templatetags/`, `src/users/templatetags/` | `docs/ui/source-map.md` |
| React UI (web) and Expo (native) | `frontend/` (shared components in `frontend/ui/`), `expo/` | `docs/architecture/ui-modernization.md`, `docs/ui/component-register.md` |
| Management commands | `src/<app>/management/commands/`; reports keep their checks in a module the command calls (`src/app/preflight.py` for `floppy_preflight`, `src/app/data_invariants.py` for `check_data_invariants`) | `AGENTS.md` (Testing) |
| Tests | `src/<app>/tests/`; repository scripts' tests in `scripts/tests/` | `docs/architecture/test-suite-cost.md` |
| Release publication issue recovery | `scripts/release_issue_recovery.py`, called by `.github/workflows/docker-image.yml` after a verified release | `docs/releasing.md` |
| Merge train (keeps approved PRs up to date) | `scripts/merge_train.py` (planning), `scripts/merge_train_groups.py` (optional, tests several PRs as one commit), `scripts/merge_train_ui.py` (UI bundle rebuild and publication), `.github/workflows/merge-train.yml`, `.github/workflows/pr-signal.yml` (wakes the train on PR changes) | `docs/architecture/merge-train-throughput.md` |

### Names that do not explain themselves

- **`stats_*` and `statistics_*`.** There is a consistent meaning, with two
  exceptions. `src/app/stats_*.py` compute one section of the Statistics page
  (time, score, activity, one media type) from rows they are given.
  `src/app/statistics*.py` are the pipeline around them: `statistics.py`
  orchestrates and re-exports the sections, and the others build, cache,
  aggregate, refresh and sync days and ranges. The exceptions are
  `statistics_highlights.py` and `statistics_talent.py`, which compute
  sections. Rule for new files: a section calculator is `stats_<section>.py`;
  pipeline code is `statistics_<stage>.py`.
- **`fork_`.** The prefix marks a file that was kept apart from a file shared
  with the upstream project, so upstream changes could merge cleanly. It says
  nothing about the subject. In `src/api/`, every endpoint module is
  `fork_views_<subject>.py` wired through `fork_urls.py`; add new endpoints to
  the matching subject file, or a new `fork_views_<subject>.py` beside them.
  Everywhere else, do not start a new `fork_` file: name it for its subject.
- **`src/app/views.py`** is mostly an index that re-exports the subject view
  modules (`*_views.py`) for `src/app/urls.py`, plus a few views of its own.
  Put a new view in the subject's `*_views.py`, not in `views.py`.
- **List logic has one home.** Which rows a list page shows and in what order
  is `src/app/library_query/`. `src/app/media_list_views.py` turns one page
  into a response. `src/app/models/manager.py` hydrates and annotates rows
  once they are chosen; its full-list `get_media_list` remains only for the
  surfaces `library-query.md` lists as keeping their own pipeline.
- **`*_helpers.py` and `*_utils.py`.** Each is tied to its subject:
  `history_cache_utils.py` (History cache keys), `stats_utils.py` (Statistics
  values), `metadata_utils.py` (storing provider metadata on items),
  `video_helpers.py` (video plays API and YouTube imports),
  `collection_helpers.py` (collection metadata, known game platform options), `cache_utils.py` (view-cache
  keys and clearing). `src/app/helpers.py` takes small value and request
  helpers with no narrower subject. Do not add a new `utils` module.
- **Jellyfin collection copies.** `src/integrations/jellyfin_collection.py`
  stores each version of a Jellyfin item as one collection copy with its media
  info, linked through `CollectionEntrySource`;
  `src/integrations/tasks/_jellyfin_collection.py` runs it after `ItemAdded`
  and, after a removal, checks which of a title's other versions are gone.
  `src/integrations/tasks/_jellyfin_library.py` (Import library now) records
  every movie already on the server through the same ownership and copy code,
  and dates new copies by when Jellyfin added the movie.
  It removes nothing that is missing from the listing, but a movie whose match
  was changed in Jellyfin leaves its former title.
  Stream values become the edit form's labels in `collection_av_labels`
  (`src/app/collection_helpers.py`), the mapping other servers should reuse.
- **Which server holds a title.** `src/integrations/availability.py` (provider
  registry, card collection lookup, filter choices, `record_inventory`) and
  `src/integrations/inventory.py` (full Plex and Jellyfin listings, run by
  `src/integrations/tasks/_availability.py`). See `docs/architecture/availability.md`.
- **Personal media associations.** `src/app/models/media_association.py` stores
  viewer owned links to titles and people. `src/app/services/media_associations.py`
  owns reads and writes; `src/api/fork_views_media_associations.py` adapts
  them for the web and native clients. See
  [Media associations](media-associations.md).
- **TubeHaus history sync.** `src/integrations/tubehaus_api.py` (client) and
  `src/integrations/imports/tubehaus.py` (plays, keyed like YouTube history). See
  `docs/integrations/tubehaus.md`.
- **TubeHaus Watch Later sync.** `src/integrations/tubehaus_watch_later.py`
  owns opt-in, account identity and playlist reconciliation.
  `src/integrations/youtube_history_api.py` validates the complete source playlist
  and `src/integrations/tubehaus_api.py` reads and changes the destination list.
  Scheduled runs share the YouTube history task and session lock.
- **RomM game sync.** `src/integrations/imports/romm.py` (client, played games
  and play sessions, one game entry per session). See
  `docs/integrations/romm.md`.
- **YouTube history sync.** `src/integrations/youtube_history_api.py` (session
  cookie client and page parser), `src/integrations/imports/youtube_history.py`
  (plays, backfill and back-off), `src/integrations/youtube_history_export.py`
  (opt-in send of TubeHaus viewing), the report command
  `src/integrations/management/commands/youtube_history_report.py`, the hand-run write experiment
  `src/integrations/management/commands/youtube_history_probe.py`, and `src/integrations/youtube_views.py`
  (connect). It writes the same `VideoPlay` rows as the plays API and Takeout,
  flagged `from_history_sync`. See `docs/integrations/youtube-history.md`.
- **YouTube watch duration.** `src/app/play_duration.py` resolves per-play watch
  time for readers. `src/app/services/youtube_duration.py` estimates and reconciles
  complete viewing dates from provider evidence. The bounded background sweep is
  registered in `src/app/tasks_youtube_game.py`. See
  [YouTube history](../integrations/youtube-history.md#watch-time-and-evidence).
- **YouTube play times.** `src/app/services/youtube_play_times.py` moves the
  sync's guessed times off movies, episodes and other known sessions;
  `fix_youtube_play_times` previews or applies it to older days.
- **YouTube game watch time.** `src/app/services/youtube_game.py` reads and
  backfills the tag and published runtime from the watch page.
  `src/app/services/video_game_associations.py` resolves stored evidence and
  writes viewer choices for the detail and bulk APIs, including reset and
  Media Story invalidation.
  `src/app/services/youtube_game_watch.py` matches that tag to a game and
  totals credited time from the viewer's dated `VideoPlay` rows.
  The PWA and Expo use `frontend/ui/useDeferredYoutubeWatch.js` to request the
  private summary after the detail renders. That request can start a bounded
  game-specific backfill on the default worker in `src/app/tasks_youtube_game.py`.
  The scheduled and opened-game paths share a provider cooldown after HTTP 429
  so a rate limit does not mark the individual video unavailable.
  `src/app/models/video.py` records progress-report evidence and the Takeout
  importer records export evidence on the same video-day. A play can have both
  sources, or a third when the history sync saw it. The private play API
  returns the flags, all false for older
  plays whose sources have yet to be established.
  The private game summary returns `reported_position_seconds` and
  `runtime_estimate_seconds` alongside their combined `seconds`. A reported
  position takes precedence, and later zero-position reports preserve it.
  Any dated play without a usable position can contribute the full runtime
  as an estimate. Tracker status provides no watch credit by itself.
  `src/api/fork_views_library.py` owns bulk video game assignment and known
  game search for the Videos library on all platforms. The watch service reads
  and populates the detail summary cache in a batch for the search results.
- **Video format.** `src/app/services/video_format.py` owns the canonical,
  provider-neutral class stored on the shared video item (`Item.video_format`:
  short, regular, live, archive; blank is unclassified) and its provenance.
  Ingestion (Takeout, history sync, the plays API) records explicit Shorts
  evidence; `youtube_game.py` records the player-response class on the same
  item. `youtube_duration.py` reads the canonical class through that module.
  The library `video_format` filter is separate from `format` (a collected
  copy's format).

### Helper homes

These small helpers were once written again in module after module, and the
copies drifted. Each now has one home; import it, do not copy it.
`app.tests.test_helper_homes` fails when a new top-level copy appears and
names the module to import from.

- `coerce_int`, `coerce_list`, `wants_json`, `minutes_to_hm` ("1h 9m") and
  `seconds_to_clock` ("1:02:03"): `src/app/helpers.py`, beside
  `seconds_to_hm` and `minutes_to_hhmm`. Each docstring states what it does
  with missing, blank and odd values.
- `no_store` (OAuth responses): `src/integrations/oauth_models.py`, the one
  module all four OAuth endpoint modules already import.
- `_now` and `_parse_date` have no shared home: the old copies each returned
  something different (an ISO string, a minute-rounded time, a feed date, a
  query parameter). Name a new one for what it returns, as the renamed copies
  are (`_now_iso`, `_parse_tvdb_datetime`).
<!-- Shared view builders: add the public modules that own detail-page builders here. -->

### Split view files

Split a view file only when it holds several subjects that share little and
change often; one long subject stays in one file. Each subject moves to
`<subject>_views.py` beside it, the old file re-exports its views so URL names,
`urls.py` and imports keep working, and moves are pure (same names and bodies,
one subject per commit). A helper one subject uses moves with it; a helper
several subjects use goes to one module in that app named for the purpose,
never left in the old file for others to reach into.

`src/integrations/views.py` is the first file split this way. Its subject
modules so far: `src/integrations/webhook_views.py` (media-server and Seerr
webhooks), `src/integrations/cover_proxy_views.py` (Audiobookshelf and Plex
cover proxies), `src/integrations/stremio_views.py` (Stremio connect and the
add-on; its AIOStreams `watch_state` protocol is
`src/integrations/aiostreams_watch_state.py`), `src/integrations/mal_sync_views.py` (MyAnimeList sync),
`src/integrations/tautulli_views.py` (Tautulli connect, user choice and webhook). Their shared
helpers are in `src/integrations/view_helpers.py`. Connect and import views
for the other sources are still in `views.py`; a new view for a split subject
goes in that subject's module.

`Dockerfile.bundled` and `bundled/` are the optional Floppy (Bundled) image:
`bundled/bundled-services.sh` (embedded PostgreSQL and Valkey lifecycle and the
refusals that protect data, sourced by `entrypoint.sh` only when
`FLOPPY_BUNDLED=true`), `bundled/supervisord.d/` (the supervised services) and
`bundled/floppy-bundled-backup`. `scripts/bundled_smoke.sh` is its boot test.
See `docs/deployment-bundled.md`.

## Where new code goes

| New code | Home | The rule that matters |
|---|---|---|
| A page view | The subject's `*_views.py` in its app; route in that app's `urls.py` | Authentication and public routes: `docs/agents/view_authentication.md` |
| An API endpoint | `src/api/fork_views_<subject>.py`, route in `src/api/fork_urls.py` | Declare its scope: `docs/architecture/api-scopes.md` |
| A filter or sort for a list-shaped page | `src/app/library_query/filters.py` or `src/app/library_query/sorts.py` | "Adding a filter or sort" in `docs/architecture/library-query.md`, which also lists the tests and surfaces to update |
| A title sort or comparison | `src/app/title_sort.py` (`title_sort_key` in Python, `title_sort_expr` in SQL) | Orders by the title without a leading "The ", "A " or "An "; the displayed title never changes. The two must agree: keyset paging compares one with the other |
| A cache for a page | Key builder and registration in `src/app/cache_utils.py` | Clear it through `clear_library_view_caches`: `docs/architecture/view-caches.md` |
| A bulk write to tracking rows (`update`, `bulk_create`, `bulk_update`) | Where the write is; a row in `src/app/bulk_write_refresh.py` | Say how the library pages, Statistics and History learn about it: `app.tests.test_bulk_write_refresh` fails until you do |
| A rule that changes seasons when a show's status changes | `TV._propagate_status_to_seasons` in `src/app/models/tv.py`, one narrow branch per transition. Season to show rules are in `Season.save` | Guard on the exact transition (`tracker.previous`), touch only seasons, add a row in `src/app/bulk_write_refresh.py` for a bulk write |
| A background task | `src/app/tasks_<subject>.py` (or the owning app's `tasks`) | Default `celery` queue unless a page waits on it: `AGENTS.md`, Local Commands |
| A call to a metadata provider, including its image lookups | `src/app/providers/<provider>.py`. The one exception: game logos and backdrops from art-only services go in `src/app/game_artwork/` | Pages never wait on it (rule 2): fetch in a task or on save, render what is stored. Outbound rules: `docs/architecture/outbound-fetch.md`; credentials: `docs/architecture/provider-credential-consumers.md` |
| An import or scheduled sync | `src/integrations/imports/<source>.py` | A run that finds no change writes nothing (see the rules below) |
| A new media type | Follow the playbook | `docs/agents/media_type_integration.md` |
| A value helper (parse, format, coerce) | The module of the subject it serves: a parser for one provider's response stays in that provider's module, a Statistics formatter in `src/app/stats_utils.py`. Only a helper that several subjects need goes in `src/app/helpers.py` | Search first (below) |
| What shows when artwork is missing or fails to load | `frontend/ui/missingArtwork.js` (the picture), drawn by `frontend/ui/ArtworkImage.jsx` (iOS and Android) and `frontend/ui/ArtworkImage.web.jsx`; `src/static/js/image-fallback.js` covers images the server's pages draw; test `scripts/artworkImage.test.mjs` | C-ARTWORK in `docs/architecture/ui-design-components.md` |
| A user-defined rating scale (named criteria, ranges, weight tiers) and how an entry's criteria become its 0-10 score | `src/users/rating_scales.py` (rules, saving, API payloads); models in `src/users/rating_scale_models.py`; tests `users.tests.test_rating_scales`; UI rules in `frontend/ui/ratingScaleModel.js` | `docs/architecture/rating-sync.md` (final score only leaves Floppy) |
| A shared UI component | `frontend/ui/` | `docs/architecture/ui-modernization.md`; register it in `docs/ui/component-register.md` |
| How tall a shared button is, and its touch target | `frontend/ui/buttonSize.js` (web), `frontend/ui/buttonSize.native.js` (iOS and Android), `frontend/ui/controls.css` (draws the web sizes); test `scripts/buttonSize.test.mjs` | C-ACTION.2 in `docs/architecture/ui-design-components.md` |
| The colours of a shared button | `frontend/ui/buttonTones.js` (iOS and Android, connected to the theme by `expo/app/theme.js`), `frontend/ui/controls.css` (web); test `scripts/buttonTones.test.mjs` | C-ACTION.2 in `docs/architecture/ui-design-components.md` |
| The colours shared components use | `expo/app/theme.js` (live native shell and search palettes), `frontend/ui/themeTokens.js` (the dark theme, shared with `expo/app/themeState.js`), `frontend/ui/theme.js` (apps), `frontend/ui/theme.web.js` (web), `frontend/ui/themePalette.js` (a component names the theme colours it uses); test `scripts/themeSource.test.mjs` | `docs/architecture/theming.md` |
| Browser-only input behaviour on every page (keyboard shortcut, game controller) | A plain script in `src/static/js/`, loaded from `src/templates/base.html`, with a `scripts/*.test.mjs` for its pure logic | `src/static/js/gamepadNavigation.js`; listed in `docs/ui/component-register.md` (SEARCH) |
| A test | `src/<app>/tests/test_<subject>.py` | Tag benchmarks and browser tests `slow`: `AGENTS.md`, Testing |

**Recorded server answers for the Expo app.** `expo/app/data/__recorded__/`
holds the real JSON of the endpoints the native detail, library, list, History and
Home readers use, recorded from the sample library by
`src/api/tests/test_native_recordings.py`. That test fails when a committed file no
longer matches what the server returns, and the `*TransportCore.test.mjs` files read
each file through the real reader (`expo/app/data/recordedAnswers.mjs`).
Changing the shape of one of these endpoints means refreshing the files
(`FLOPPY_RECORD_NATIVE=1 scripts/test.sh api.tests.test_native_recordings`) and
reading the native diff: a changed field is one a native screen may read.

## Four rules the code holds to

Each rule has tests that fail when it breaks.

1. **A page hydrates one page of rows**, whatever its filters and sort need.
   `api.tests.test_media_list_page_cost`, `app.tests.test_media_list_projection`,
   `app.tests.test_library_query`.
2. **A page renders what is stored** and does not wait for background or
   provider work, or for the database writer.
   `app.tests.test_read_pages_do_not_write`, `app.tests.test_statistics_cache`
   (serving makes no provider call), `app.tests.test_music_page_repair`.
3. **One function clears view caches:** `clear_library_view_caches` in
   `src/app/cache_utils.py`. `app.tests.test_view_cache_invalidation`. A write
   that skips signals is listed with how it refreshes:
   `app.tests.test_bulk_write_refresh`.
4. **A recurring task with nothing to do costs milliseconds** and writes
   nothing. `integrations.tests.test_recurring_sync_unchanged`,
   `app.tests.test_backfill_day_keys`, `app.tests.test_runtime_backfill_requeue`.

## Before adding a helper, module or abstraction

Run these three searches. Each one alone has found an existing copy that a
new helper would have duplicated. The example is a helper that reads a year;
replace the words with your own.

```bash
# 1. By name: the verbs and noun you would have used, with or without a leading underscore
rg -n "def _?(get|parse|coerce|extract)_\w*year" src --glob '!**/tests/**'

# 2. In the declared homes for small helpers
rg -n "^def " src/app/helpers.py src/app/*_utils.py src/app/*_helpers.py src/*/helpers.py

# 3. By what it wraps: the expression at its core
rg -n "\.year\b|\[:4\]|fromisoformat\(|parse_date\(" src --glob '!**/tests/**'
```

If a copy exists, use it, or make the existing one public in its subject
module. If several private copies exist, consolidate them in one subject
module rather than adding another.

### Grouped forms and summaries

Use `frontend/ui/GroupedRows.jsx` for grouped action, input and disclosure rows or segmented summary cards.
See `frontend/ui/CalendarLinks.jsx` for responsive switches and `frontend/ui/ListInformation.jsx` for breakdowns.

### Expo preview layout

`expo/app/data/drawerHref.js` dispatches the server sidebar hrefs consumed by `expo/App.js` on iOS and Android. Browser destinations resolve in `src/app/urls.py`.

Settings URLs resolve in `src/users/urls.py` and `src/integrations/oauth_urls.py`. The Expo Settings tab opens Account. SettingsScreen pushes child pages onto the app stack, and `settingsHref` maps the current entry back to its drawer location.

`expo/app/components/PreviewFrame.jsx` mounts the same AppFrame exported by `expo/App.js` as the signed-in app. See [device poses](device-poses.md#verifying-a-page-against-the-rail) for the scroll and inset contract.

### Browse sheets

Use `renderBrowseSheet` in `expo/app/components/AdaptivePresentationSheet.jsx` for native list, progress, copy and rating dialogs. Read panels use sheet scrolling. Editors pass the toolbar contract (`cancelLabel`, `primaryAction`, `dismissGuarded`, `onRequestClose`) and provide their own bounded scroll view. Keep the action and dismissal callbacks in the feature.

Custom scores use `frontend/ui/RatingCriteriaSheet.jsx` in detail and tracking. The Ratings page gear edits their scale with `frontend/ui/RatingScaleEditor.jsx`; `frontend/pages/useRatingSettings.js` owns the scale choice and presets, and `frontend/ui/ratingPrecision*.js` carries whole or decimal stars to every star row. Both frame through RatingSheet: Expo passes `renderBrowseSheet` as `renderSheet` for the editor toolbar, rail actions and guarded dismissal; the browser mounts fall back to the shared `Dialog`. Read-only Statistics/List Information panels keep RatingSheet's card host.

### Mobile Grid

Use `libraryGridLayout` in `frontend/ui/mediaCardSizing.js`. The browser preference observer lives in `frontend/ui/shelfWidth.web.js` and the account reader in `expo/app/data/useMobileGridLayout.js`. See the [layout register](../ui/component-register.md#choosing-a-card-layout) for consumers.

Browse card sizing lives in `frontend/ui/mediaCardSizing.js`. Pass the window for the layout breakpoint and the measured usable pane for card arithmetic. `MediaCardSlot` subtracts flattened Screen content padding once for a virtualized Library. Grouped Library, ListResults and CollectionBrowser measure inside that padding.
