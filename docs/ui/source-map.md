# UI source ownership map

Scanned barcode prefill: `src/app/scanned_barcode.py` remembers the searched code
for the titles a search returned. The web add-copy form fills its custom-field
input from `collection_views`; Expo `DetailFeatures` fills the `Barcode` row of
`CollectionCopyDialog` from the title's collection entries response.

Expo shared imports: `expo/app/surfaces/SearchResultsSlot.jsx` takes `SearchResults.jsx` and
`DetailFeatures.jsx` takes `ArtworkPicker.jsx` by extension; a bare name resolves to the server
page adapter on web. The add-copy price and place go to `PUT .../collection/` (`src/api/fork_views.py`).

YouTube watch-time reasons come from `src/app/history_processor.py`. The web detail
sheet mounts `WatchEvidence` (`frontend/ui/ActivityTimeline.jsx`, through
`frontend/ui/mountWatchEvidence.js`) in
`src/templates/app/components/session_history_row.html`, and Expo `DetailFeatures`
renders `ActivityTimeline` from `MediaActivityTimelineView`. Position observations
belong to the play and are shown as context, never as extra plays.

Average Daily Activity: `StatisticsInsights.jsx` owns composition and context;
`StatisticsRankings.jsx` owns the shared interest rows and
`statisticsInterestRows.js` supplies their merged populations.
Active-day figures are rows in the Habits group, not a second line under the
headline (C-HEADING).
`StatisticsActivity.jsx` owns `TrendBars` and `Insight`, used by the daily mix,
yearly counts, Rating Distribution and Activity Trends.
It also owns the Activity Overview's Reading Progress view, which draws the
`reading` series of `daily_hours_by_media_type` with the daily hours bars.
`expo/app/components/SheetHost.ios.jsx` keeps the navigable Statistics sheet body
out of flow: in flow, a tall body sized the sheet to itself and nothing scrolled.
`StatisticsSummary.jsx` owns the sheet state; the PWA summary island and
`expo/app/screens/StatisticsScreen.jsx` host it. These surfaces are fully React
owned; the server summary remains a first paint fallback until the PWA page
owns first paint. The Expo host uses the full detent for the activity sheet.
Verification: the PWA renders in Chromium at desktop and phone widths; the Expo
preview renders on an iPhone 16 simulator and an Android API 35 emulator. Native
frames use the preview fixture. Platform evidence is recorded separately in the
change review.

For interaction ownership run `npm run ui:find`. The [registry](architecture-registry.json)
maps each family to the implementation and a live consumer. Follow the
[selection workflow](../architecture/ui-modernization.md#interaction-contract-required-before-ui-edits)
before tracing a route below.

[Component contracts and statuses](component-register.md) explain each stable ID.
Each path has one primary owner; cross-family consumption is described in the
register. Ownership does not mean every member can share one native renderer.
Inline scripts/styles belong to their owning template.

This map covers application HTML/text templates, the frontend component/build sources, JavaScript modules/selfchecks,
vendored scripts/localizations, and CSS. Template SVG icons, fonts, logos, favicons
and the web manifest belong to `TOKENS`/`WEB-UTILITIES` as assets, not independent
components. Translation catalogs, generated staticfiles, third-party admin templates
and uploaded media are outside this application-source map. Vendored library source
was identified by dependency/use, not audited internally.

Update a file's owner here when adding, moving or removing it, and update its affected
contract. Shared includes are owned once; record consumers in the register. Add an ID
only for an independently meaningful behavioral contract.

## Consistency check

Run from the repository root after any inventory, path or status change:

```bash
python3 scripts/check_ui_docs.py
```

It checks that every register entry has one status from the register's vocabulary, that
every backticked path in the register exists, that this map has one section per register
entry with the same `Status:` line, that every template, script, stylesheet and frontend
source file is mapped exactly once, and that no mapped path is missing. It cannot judge
whether a status is true; the register header says how to check that, and
`python3 scripts/ui_migration_metrics.py` measures the migration.
`config.tests.test_ui_docs` runs the same check in the test suite.

## SHELL

For the Settings destination and its active state in Sidebar and ShellSlot, see SET-NAV.

The Expo index subscription updates AppFrame in place. `expo/App.js` reads the page and status bar background at render. ShellSlot supplies the live shell palette to NativeShell on iOS and Shell on Android, and SearchSlot supplies GlobalSearch. Both use the shared Sidebar. These React owners have no legacy native color path. Web retains mountSidebar and GlobalSearch.web with CSS tokens and the server fallback described below. The Home theme transition was inspected separately in Chromium, iOS Simulator and Android emulator.

The development route `expo/app/routes/interaction-preview.jsx` enters the application AppFrame through `expo/app/components/PreviewFrame.jsx`. The index route can select it at startup.

Restored adapter evidence: **web — Runtime**, PWA Home and Sidebar inspected beside Expo; browser source is unchanged. **iOS — Runtime**, Home, Sidebar, Search and populated library/provider Search Results inspected in Expo Go on the Duo. **Android — Runtime for Search preview only**, screenshot inspected; full Home, Sidebar and Search Results rendering remains unverified, with platform bundle and transport checks only. These checks do not establish complete interaction, theme or accessibility parity.

`src/app/sidebar_model.py` emits the personal collection root. Web follows Django routes. In Expo, `ShellSlot.jsx` → `App.js` → `app/data/drawerHref.js` selects CollectionScreen (type and search), Library (saved query) or PeopleScreen (IGDB group, sort and library filter). Group href dispatch is dormant in the drawer. Only filtered Collection links key the screen by stack depth. DetailScreen navigates by identity. Routing checks are structural for web, iOS and Android.

`expo/app/surfaces/ShellSlot.jsx` → shared `Sidebar` and native drawer; direct flex layout, guided setup separate from navigation. The Expo adapter mounts the shared `Sidebar` directly in the drawer, preserving its full-height flex layout and the reviewed navigation spacing. Guided setup remains separate from the drawer; no setup banner is inserted above its rows. Account-backed pins, loading/retry, sign-out errors and onboarding remain adapter-owned. Shared Sidebar ownership stays fully React-owned with the existing coexisting web fallback and retirement conditions.

`expo/App.js` passes the active Library or History query to `ShellSlot.jsx`. `expo/app/data/drawerHref.js` puts the active route in the same deployment path as the Django drawer links before `savedViewHref.mjs` compares the filters. `Sidebar.jsx` owns the disclosure and selected row. The PWA's `mountSidebar.jsx` compares with the browser address, and `src/app/sidebar_model.py` supplies Home's selected state using the deployed URL. The React sidebar and Django fallback still coexist.

Web link highlight: `app/sidebar_model.py` → `mountSidebar.jsx` → `sidebarLinkActive` in `savedViewHref.mjs`. The server value applies until the path changes; only the web adapter uses this helper.

Expo session writes use the connected server's HTTP origin in `authTransportCore.js`. Request URLs and the Referer keep the mount path. In-memory native destination pins are projected from the active server and account in `ShellSlot.jsx`. The web mount persists its pins through Django. Runtime drawer selection was checked separately in Chromium, iPhone 16 Expo Go and the Android Expo Go emulator.

Sidebar retains the accepted text metrics and anchored menu presentation while platform keyboard/menu-layer behavior stays in adapters. Account-backed pins and the legacy local-storage adoption path remain. Ownership and fallback retirement conditions are unchanged; the integration does not establish new iOS or Android runtime acceptance.

The saved-view/sidebar fallback adapter loads before Alpine and also registers immediately when Alpine is already running, preserving its once guard. Browser regression coverage checks script order, late real-fallback insertion and Explore toggling without page errors. Shared Sidebar remains React-owned with the same coexisting server fallback and retirement conditions; actual iOS/Android runtime was not reverified by this browser bootstrap fix.

Saved views use `frontend/ui/Sidebar.jsx` → `IconButton`, `DropdownMenu`, `Button` and `frontend/settings/ConfirmDialog.jsx`. Both the web session (`mountSidebar.jsx` with `webRequest.web.js`) and Expo (`ShellSlot.jsx` with `libraryTransport.js`) delete through `expo/app/data/libraryTransportCore.js`. Only web reloads the current URL to update server markup. The web build includes the library transport dependencies. Navigation buttons read browser tokens from `theme.web.js` and the registered button theme on native. Mobile web uses `mountShell.jsx` with `RailModalProvider` and `RailModalHost` so the backdrop leaves the server aside keyboard accessible. Native uses the existing drawer. These React controls coexist with the Django fallback until the remaining server layout and no-JavaScript navigation retire.

Web runtime verified keyboard cancellation, return focus and retry. iOS Simulator displayed the confirmation via a fixture. Android emulator exercised Back and offline retry.

Sidebar account destinations are supplied by the web adapter as links; unmodified Logout submits a CSRF-protected POST, and the server fallback links to confirmation. Native uses its navigation and session adapters instead of browser links. The shared Sidebar remains React-owned with the same fallback retirement conditions. Web interaction was tested in Chromium; iOS and Android exports passed, but sidebar runtime was not verified on either platform.

`frontend/ui/Sidebar.jsx` renders the local Logout row without a model for
`expo/app/surfaces/ShellSlot.jsx`. The native adapter owns retry and sign-out;
`expo/app/data/authTransport.js` and `authTransportCore.js` own local credential
removal. The browser adapter still supplies the full model. The existing web
fallback remains until complete parity and the no-JavaScript policy permit retirement.

For this recovery change, web rendering was not rechecked. On the iOS simulator
and Android emulator, Expo Go showed the offline drawer before and after the
change. Logout returned to the saved address screen on both. The native
transport regression tests passed.

The Django head conditionally initializes the development toolbar when its root exists. Provider browser coverage exercises responses without that root. Shell ownership and existing fallback retirement conditions are unchanged; iOS and Android do not consume this browser adapter and were not verified for it.

Native screen adapters omit empty headers and read heading/section colors at render time. Settings pages share `SettingsSurface`, and changing its active page resets the scroll container. Setup renders outside the signed-in header. Browser file pickers keep a hidden file input attached until selection, cancellation or failure, then remove it; file access stays in the web adapter. Browser verification is recorded per surface; iOS is not verified, and Android is not verified. Native readiness remains `Primitives`.

Status: `Partial / coexisting`

- `src/static/js/libraries/alpinejs-3.14.9.min.js`
- `src/static/js/libraries/htmx-2.0.4.min.js`
- `src/static/js/fold-text.js`
- `frontend/ui/useSidebarEdge.web.js`
- `src/static/js/safari-rail.js`
- `src/templates/app/components/sidebar_navigation_items.html`
- `src/templates/app/components/sidebar_pin_menu.html`
- `src/templates/base.html`
- `frontend/ui/GlobalSearch.jsx`, `frontend/ui/mountGlobalSearch.jsx`, `frontend/ui/global-search.css` (header search form inside `base.html`; suggestions stay a server fragment)
- `frontend/ui/Sidebar.jsx`, `frontend/ui/mountSidebar.jsx`, `frontend/ui/savedViewHref.mjs`, `frontend/ui/sidebar.css`, `frontend/ui/dropdownMetrics.js`, `src/app/sidebar_model.py` (signed-in sidebar inside `base.html` and Expo; saved-view rows follow the current address after in-place navigation; on web the row being navigated to shows a spinner and the page dims while the reply is pending; Explore overlays the media-type rows at its content height, capped to the sidebar viewport, scrolls its options when needed and closes when the last option is pinned; native adapter supplies 44-point rows, a 25-point top inset on iOS side-rail layouts, margins accounting for each safe-area inset, and hides Appearance; the onboarding banner stays a server slot)
- `expo/app/surfaces/ShellSlot.jsx`, `expo/app/surfaces/NativeShell.ios.jsx`, `expo/app/surfaces/NativeShell.jsx`, `expo/app/surfaces/NativeRoot.ios.jsx`, `expo/app/surfaces/NativeRoot.jsx`, `expo/app/safeAreaSpacing.mjs`, `expo/app/surfaces/menuGeometry.mjs`, `expo/app/routes/_layout.jsx`, `expo/app/routes/index.jsx`, `expo/App.js` (Expo navigation model, native toolbar and drawer/canvas transition; on a phone (no rail) the shared `TopBar` (menu button, then search) sits in flow above the page and a left-edge drag goes back, while a rail device keeps the floating search and toolbar buttons; iOS animates drawer geometry in both fold directions unless Reduce Motion is enabled; an iOS screen-scoped safe-area provider supplies live horizontal insets while the navigator supplies vertical insets; the foreground shell reserves those insets and shared spacing subtracts them from the usual Search and sidebar margins; `useVerticalBarEdgeIOS` supplies the rail trait and reserved regions remain for fold layout; Android and web retain the shared modal path)
- `frontend/ui/Icon.jsx`, `src/app/icon_specs.py` (shared icon shapes for React; used by the sidebar and the card hover buttons)
- `src/app/card_events.py` (the floppyCardUpdate event sent by `media_save` and the score views so React cards refresh their status chip and rating)
- `src/templates/base_public.html`
- 2026-11-26 Android back gesture: `expo/App.js` (`BackHandler` walks the in-app history).

- `expo/app/components/NativeStatusBar.jsx`, `expo/app/themeColor.js`, `expo/app/theme.js`, `expo/app/systemColor.ios.js`, `expo/app/systemColor.js` (iOS system semantic colors; other hosts retain the existing proof palette)
- `expo/app/components/Screen.jsx`, `expo/app/components/Screen.ios.jsx` (shared screen presentation; iOS applies the remaining 22-point page margin after the shell's safe-area inset on each side)
- `frontend/ui/ScrollEdgeBlur.jsx`, `frontend/ui/ScrollEdgeBlur.native.jsx`, `frontend/ui/ScrollEdgeBlur.web.jsx`, `frontend/ui/FrostedSurface.jsx`, `frontend/ui/FrostedSurface.native.jsx`, `frontend/ui/FrostedSurface.web.jsx` (the soft edge under a floating search bar: plain tinted fallback, native gradient with stepped blur layers on iOS, and masked backdrop-filter; `FrostedSurface` frosts the bar itself through `GlobalSearch`'s `backdrop` prop; colour comes from `expo/app/data/useEdgeColor.js`)

## SETTINGS-CARD

Status: `Web Migrated`

- `frontend/settings/Chip.jsx`

- `frontend/settings/SettingsCard.jsx` (optional headingLevel preserves native Activity's level-2 sections; default browser hierarchy/appearance and current owners remain unchanged; browser recheck pending, iOS/Android unverified)
- `frontend/settings/index.js`
- `frontend/settings/mount.jsx`
- `frontend/settings/root.web.js`
- `frontend/settings/statusTones.js`
- `frontend/settings/webPalette.js`
- `frontend/settings/settings-card.css`
- `src/templates/app/components/ui_asset_refresh.html`
- `scripts/build_ui.mjs`
- `src/templates/users/components/settings_card.html`
- `src/templates/users/components/settings_link_chip.html`

The generated UI subtree (`src/static/ui/`) belongs to this island runtime. It is
built, not committed, so its files are not listed here. The Python composition tag is documented in the register.

## FORM-CONTROLS

- `frontend/ui/InteractionGallery.jsx` (live examples for the Expo developer route and the dashboard)
- `frontend/ui/mountInteractionGallery.web.js` (browser host in the dashboard's Components tab)

- `frontend/ui/Modal.jsx`, `frontend/ui/Modal.native.jsx`, `frontend/ui/Modal.web.jsx` (shared modal boundary and header close controls; Duo canvas host and topmost rail dismissal; existing dialog consumers retain their mapped surface ownership)
- `frontend/ui/DropdownMenu.jsx` (`FORM-CONTROLS` shared anchored presentation, consumed by Sidebar and the opt-in SelectField popover; web and Android runtime regression unverified)
- The web mount root in `frontend/settings/` gives `DropdownMenu` the web's safe area from the `--safe-*` variables, so menus stay out of the iPhone Duo rail (see `docs/architecture/device-poses.md`).
- `frontend/ui/SheetBackButton.jsx` and `frontend/ui/SheetCard.jsx` (`FORM-CONTROLS`; the read-only sheet header's Back action and the browser sheet card behind `ModalSheet` in `Modal.jsx`/`Modal.web.jsx`/`Modal.native.jsx`; consumers: `RatingSheet` and, through its `back` prop, `AdaptivePresentationSheet`; the Statistics streak sheet navigates with them).
- `frontend/ui/Title.jsx` (`FORM-CONTROLS` shared title for sheets, dialogs, form bars and pages: 16, 18, 20 and 24 pt at 600, and 24 and 28 pt at 700; consumers: `AdaptivePresentationSheet`, `Screen`, `ListDetailScreen`, `MusicParts`, `controls/Dialog`, `SelectField`, `MediaCardFormControls`, `HistoryFeed`, `PeopleToolbar`, `BulkActions`, `TagManagement`, `TrackForm`, `SmartRules`, `StatisticsSections`, `ListHeader`, `ListRecommendationsView`, `DeviceConnect`; universal react-native, web and native; `DeviceApproval`, hero and detail headings and Home row titles keep their own)
- The Expo sheet header and hosted confirmations are fully React-owned. `renderBrowseSheet` presents rating editors with a toolbar. Plain panels use the same close request when supplied. `Modal.web.jsx` returns focus to a connected opener without scrolling if focus falls to the document body. Browser rating dialogs outside a host retain their own modal focus handling. Chromium verified hosted confirmation, focus and retained scroll. Android verified the plain close tap and Keep Editing in a rating fixture. iOS Simulator verified the same fixture’s close callback and system confirmation, without a physical tap. No legacy host replacement remains.
- `expo/app/components/AdaptivePresentationSheet.jsx`, `expo/app/components/SheetCloseButton.jsx`, `expo/app/components/SheetCloseButton.ios.jsx`, `expo/app/components/SheetHost.jsx`, `expo/app/components/SheetHost.ios.jsx`, `expo/app/components/useSheetInsets.js`, `expo/app/components/useSheetInsets.ios.js` (Expo UI sheet adapter and platform close controls; iOS applies a reduced horizontal safe-area inset to content while the close control can occupy the Duo rail; Detail actions consume it, while other modal surfaces remain on `Modal` until individually migrated). The preview rendered on a physical Duo; browser and Android rendering remain unverified.
- Detail and Collection use the embedded `CollectionCopyDialog` inside `AdaptivePresentationSheet`. Web retains its dialog host. `DropdownMenu` supplies the sidebar and optional `SelectField` popover; multi-select is opt-in. The native modal host isolates registration from active-entry updates and sheets host nested dialogs locally. These remain partial/coexisting until remaining consumers migrate; Duo opened the Collection sheet and selected Format, while browser, Android and multi-select runtime remain unverified.
- Game Platform choices (#2337): first level is the title's platforms (web) or the default platforms (native); "Other Platforms…" opens the full searchable list, fed by `known_game_platform_options` (`src/app/collection_helpers.py`: configured defaults, catalog `Item.platforms`, the viewer's saved platforms) through `collection_copy_form_props` and `game_platforms` on `GET /api/v1/collection/fields/`. Web and Android render it with `SelectField`; iOS with `SelectRowPicker.ios` (native searchable sheet). Layout rules: "Menu and selection layout contract" in `docs/architecture/ui-modernization.md`; platform evidence in the component register.
- `SheetCloseButton.ios.jsx` sizes the glass control to the Duo rail; the Android and web control retains its existing size. The revised iOS alignment was inspected on a physical Duo; Android and web appearance is unchanged.
- `AdaptivePresentationSheet.jsx` supplies the shared header and delegates rail close placement to its iOS host. The Duo sheet was inspected on device; Android and web rendering remain unverified.
- On an iOS vertical rail, `SheetHost.ios.jsx` uses a native navigation toolbar cancellation action to place the shared sheet's close button below system status controls; the body retains its prior edge spacing. Duo runtime inspection covered the Lists sheet at half and full height and dismissal. Expo web and Android keep their existing presentation and were not runtime inspected for this change.
- Detail Rotten Tomatoes extras: `app.providers.rottentomatoes` resolves page URLs and scores via site search and caches matches for a week. Movies, shows, anime and seasons display cached scores when the viewer enables Rotten Tomatoes ratings. The links menu reads the cached page URL separately. The Web fragment `views.rt_extras` can resolve a cache miss on legacy pages and update the score row and links menu. Permanent Web detail pages, REST and Expo read stored scores. Episode pages carry no Rotten Tomatoes extras.
- `SheetHost.ios.jsx` also takes `railItems` from `AdaptivePresentationSheet` and shows them as grouped `primaryAction` toggles under Close; `expo/app/surfaces/TrackPresentation.jsx` (`TrackPresentation`, `trackRailItems`) supplies the Tracking sections for `DetailFeatures` and `MediaCardSlot`, and the form drops its Section row while they are on the rail. The item list stays fixed while the sheet is open and the native stack is keyed on the item count, or the body loses its touch handler or goes blank (`docs/architecture/device-poses.md`). `SheetHost.jsx` (Android, web) ignores the items, so those platforms keep the Section row. iOS runtime on the closed iPhone Duo simulator; a rail-less iPhone, Android and web were not run.
- `SheetHost.ios.jsx` passes `interactiveDismissDisabled` a plain boolean. The object form was ignored by iOS, so a swipe could close a tracking sheet during a save and leave its edit button unresponsive. A guarded sheet (saving or unsaved changes) now stays open. iOS runtime on the iPhone Duo simulator: swipe during a delayed save, failure message with the draft kept, then a successful retry. Android and web use their own hosts and did not change.
- `expo/app/surfaces/DetailFeatures.jsx` (Expo detail action-row dialogs use the shared adaptive sheet with the sidebar background token and existing embedded tracking/tag/forms, including grouped source and external links from `DetailSlot`; web Detail remains on its existing dialogs; progress, collection and other consumers remain on `Modal`). Links, tracking, notes, tags, lists and More to Cover were inspected on a physical Duo; other actions, browser and Android runtime verification remain pending.
- Detail external links: `_build_detail_link_sections` (`src/app/detail_builders.py`) emits a Trakt chip for movie/TV/anime/season detail pages from `Item.provider_external_ids` (`trakt_slug`/`trakt_id`, persisted by `app.services.trakt_popularity`); the web links popover, `/api/v1/.../detail/` payload and the Expo links sheet consume the same data, so no presentation changed.

Status: `Partial / coexisting`

The shared React Native `TextField` keeps its large fixed-height input vertically centered without imposing a line-height; legacy browser fields remain owned by `controls.jsx` and CSS.

PR #1878: `Modal.web.jsx` closes open dialogs on Escape while the native implementation remains platform-owned. Universal tooltips provide the tooltip role, and provider credential dialogs expose their accessible name. Shared catalog pin state uses `aria-pressed`; `FeatureList` distinguishes its text body for stable geometry checks.
Issue #2477: `Modal.web.jsx` renders the react-native-web Modal only once it has been opened, so body portals stack in open order; covered by `scripts/modalPortalOrder.test.mjs`.
Early input: `Modal.web.jsx` (a closing layer leaves focus where it was moved), `frontend/ui/mountDetailTrackSplit.jsx` (takes over an actions menu already opened on the server's button) and `src/static/js/mediaStatusDateHandler.js` (drops the previous Track form when a new one is requested); covered by `src/app/tests/test_track_form_timing_browser.py`.

- `frontend/ui/controls`
- `frontend/ui/controls.css`
- `src/static/css/libraries/select2-4.1.0.min.css`
- `src/static/js/i18n/de.js`
- `src/static/js/i18n/en.js`
- `src/static/js/i18n/fr.js`
- `src/static/js/keepPopupsOnScreen.js`
- `src/static/js/libraries/jquery-3.7.1.min.js`
- `src/static/js/libraries/select2-4.1.0.min.js`
- `src/static/js/libraries/sortablejs-1.15.3.min.js`
- `src/templates/users/components/form_save_bar.html`
- `src/templates/users/components/info_tip.html`

## TOKENS

System theme resolution uses the React Native-supported `auto` override on iOS and Android, avoiding the Android null-argument startup failure while continuing to follow the operating system. Explicit light/dark, presets and custom themes retain their values. Web CSS resolution and its guarded Appearance adapter are unchanged. Theme logic tests cover both system schemes and valid platform overrides; runtime evidence is recorded separately from complete theme/state acceptance.

Status: `Existing (no UI work needed)`

Custom native surface/panel opacity and runtime radius getters are live; static module-level radii and true backdrop blur remain incomplete. Browser effect comparison pending; iOS and Android not verified.

- `frontend/ui/rootStyle.web.js` (web palette reads, one style snapshot per task; `readRail()` for the iPhone Duo status rail)
- `src/static/css/input.css`
- `src/static/css/main.css`

## ARTWORK-LOADING

Status: `Legacy`
- `src/app/artwork_sizes.py` (card image size; consumers `src/app/media_card_model.py`, `src/api/fork_views_detail.py`, `src/api/serializers.py` `card_image`, `src/users/home_screen.py` flip prefetch). `frontend/ui/ArtworkImage.native.jsx` renders through `expo-image` (native-only cache carve-out).

- `src/static/js/artwork-loading.js`
- `src/static/js/image-fallback.js`
- `frontend/ui/missingArtwork.js`
- `src/static/js/libraries/lazysizes-5.3.2.min.js`

## ASYNC-STATE

Status: `Legacy`

- `src/static/js/cache-updater.js`
- `src/static/js/cache-updater.selfcheck.mjs`

## SPINNER

Status: `Web Migrated`

Shared `Spinner` lives in `frontend/ui/controls` and `controls.css` (FORM-CONTROLS); its consumer templates are mapped under their own families.

- `frontend/ui/mountSpinner.jsx`
- `src/templates/users/components/spinner.html`
- Consumers (12 templates, 16 sites): `app/collection_list.html`, `app/media_list.html`, `app/person_detail.html`, `base.html` (barcode fallback), `app/components/library_move_results.html`, `app/components/media_metadata_panel.html`, `lists/add_item.html`, `lists/custom_lists.html`, `lists/list_detail.html`, `lists/recommend_item.html`, `lists/smart_list_detail.html`, `lists/components/smart_rules_builder.html`.


## BADGE

Status: `Partial / coexisting`

Shared `Badge` lives in `frontend/ui/controls` and `controls.css` (FORM-CONTROLS); its consumer templates are mapped under their own families.

- `frontend/ui/mountBadge.jsx`
- `src/templates/users/components/badge.html`
- `src/users/templatetags/ui_tags.py` (`{% badge %}`)
- Consumers: `app/components/detail_episode_actions.html`, `app/music_album_detail.html`, `app/components/detail_music_artist.html`, `detail_music_album.html`, `detail_music_track.html`, `detail_secondary_content.html`, `cells/media_genres_cell.html`, `media_metadata_panel.html`, `lists/components/add_item_preview_modal.html`, `recommend_preview_modal.html`, `integrations/library_panel.html`, `integrations/seerr_status.html`, `users/components/whats_new.html`, `users/onboarding/metadata.html`

## BUTTON

Status: `Partial / coexisting`

Shared React Button owns disabled and busy semantics in the universal implementation and browser adapter. Native Button delegates to the universal implementation. The browser maps pending commands to disabled buttons or inert links, preserving submit behavior when ready. See BUTTON in the register for consumers and remaining server fallbacks.

2026-12-21: `Button` owns its corner on every platform (`Button.jsx`, `Button.web.jsx`, `frontend/ui/controls.css`); screen palettes declare no button `radius`, checked by `scripts/buttonShape.test.mjs`. Hand-written template buttons use `ui-corner` (`src/static/css/input.css`), found by `scripts/templateButtons.mjs` in the same test.

2026-12-22: `Button` owns its height and touch target (`Button.jsx`, `Button.web.jsx`, `IconButton.jsx`, `buttonSize.web.js`, `buttonSize.native.js`, `controls.css`), checked by `scripts/buttonSize.test.mjs`.

Portable Button presentation also supports opt-in palette sizing for native provider/setup consumers; explicit size wins and the web small default stays unchanged. Browser size/radius fixes await final comparison; current iOS/Android interaction verification is open. Existing adapter/legacy consumers retire with their owning forms.

Async text geometry (C-ACTION.3) lives in `Button.jsx` for Expo iOS and Android and `Button.web.jsx` for browser islands. The sizing row measures the other state with the current label scale. Interaction Gallery, tracking and confirmation editors, onboarding, and settings reach these owners directly; legacy Django wrappers retain their owned form attributes and classes.

- `frontend/ui/Button.jsx`
- `frontend/ui/themeTokens.js`, `frontend/ui/theme.js`, `frontend/ui/theme.native.js`, `frontend/ui/theme.web.js`, `frontend/ui/themePalette.js` (the one source of shared component colours)
- `frontend/ui/buttonTones.js` (every button tone's colours, read from the theme `expo/app/theme.js` registers)
- `frontend/ui/buttonSize.js`, `frontend/ui/buttonSize.web.js`, `frontend/ui/buttonSize.native.js` (button heights and touch targets)
- `frontend/ui/Button.native.jsx`
- `frontend/ui/Button.web.jsx`

- `frontend/ui/mountButton.jsx`
  - 2026-12-15 (#2495): takes optional `icon` and `alpine` props for the episode row eye and cube buttons (`src/app/templatetags/app_tags.py` `episode_track_button`, `episode_collection_button`; `ui_tags.icon_button`).
- `src/templates/users/components/button.html`
- `src/users/templatetags/ui_tags.py` (`{% button %}`)
- Consumers (22 templates, 65 sites): `users/account.html`, `users/cards.html`, `users/_reading_server_modal.html`, `users/components/provider_import.html`, `provider_instance_credentials.html`, `provider_personal_credentials.html`, `tmdb_proxy.html`, `media_type_provider_modal.html`, `users/providers/integrations/jellyfin.html`, `users/providers/mal_sync.html`, `users/onboarding/media_types.html`, `metadata.html`, `import_status.html`, `components/connect_trakt.html`, `lists/custom_lists.html`, `integrations/oauth_device.html`, `integrations/match_fix.html`, `app/components/collection_modal.html`, `collection_entry_summary.html`, `music_track_notes.html`, `history_day.html`, `fill_track_song.html`.
- Remaining legacy: Alpine-bound, in-place htmx, icon and composed-attribute buttons (see the BUTTON register entry).

## WEB-UTILITIES

Status: `Legacy`

- `src/static/js/copy-item.js`
- `src/static/js/serviceworker.js`

Page consumers load `copy-item.js` from their own `js` block. The Access page copies through shared React components and does not need it.

## ERRORS-DOCS

Status: `Partial / coexisting`

- `src/templates/400.html`
- `src/templates/403.html`
- `src/templates/403_csrf.html`
- `src/templates/404.html`
- `src/templates/500.html`
- `src/templates/api/docs.html`
- `src/templates/includes/error_report_panel.html`

Interactive/native recovery uses shared ErrorRecovery and ErrorReportPanel. The native traceback wrapper explicitly selects the shared module; web keeps its existing adapter. Root error documents and API docs remain server-owned fallbacks. Native-priority dependency tests pass; native error-screen appearance remains unverified.

- `frontend/errors/ErrorReportPanel.jsx`
- `frontend/errors/ErrorReportPanel.native.jsx`
- `frontend/errors/ErrorReportPanel.web.jsx`

## MEDIA-CARD

`MediaCard.jsx` and `MediaCard.web.jsx` place the status or type chip below
the selection checkbox. The web position is in `src/static/css/input.css`.
Card consumers and fallback retirement conditions remain unchanged.

The shared `frontend/ui/MediaCard.jsx` supplies `CornerChip` for the
History video row's passive runtime overlay.
Existing card consumers keep their current appearance.

Top Content and Top Interests in `frontend/ui/StatisticsRankings.jsx` are fully React-owned in the PWA summary island and the Expo Statistics screen. The heading is shared with Highlights in `StatisticsSummary.jsx`, and `StatisticsView.jsx` passes the native sheet adapter through. Ranked lists and drill-down extend the same `HistoryRow` used by History List on web and Expo. The compact rank menu uses `StatisticsToolbar.jsx` on web and Android and `StatisticsMenu.ios.jsx` on iOS for the platform Liquid Glass surface. The drill-down renders in the web `RatingSheet` and Expo `AdaptivePresentationSheet`. The Expo adapter keeps the header above the list, with SwiftUI scrolling on iOS and nested React Native scrolling on Android. Closing waits for the presentation host to finish. Ranking rows share the History entry's larger landscape thumbnail and the card's single-line title. Type icons and text share one theme-aware tint. Server fallback panels support older snapshots and web before hydration. Chromium, iPhone Duo Expo Go and Android API 35 Expo Go each have runtime review evidence.

The shared rankings component labels these interest modes Countries and Languages. Snapshot reads refresh ranking artwork through the History backdrop cache for both PWA and Expo. Interest merging and studio consolidation live in `frontend/ui/statisticsInterestRows.js`, shared by the PWA island and the Expo Statistics screen.

Average Rating uses the same React owned `InterestSection` and `RankedRows` as
Top Interests, and `TrendBars` from `StatisticsActivity.jsx` for the exact
distribution. Consumers are the PWA Statistics summary island and Expo Statistics
on iOS and Android. The distribution keeps the leading rating selected until the
pointer moves over a bar or the user taps one. `NavigableSheetScrollView` in
`SheetCard.jsx` restores the ranking position on Back. The Expo sheet hosts use
it for this navigation. The
iOS navigation path uses React Native scrolling because SwiftUI does not expose
the offset. The server summary remains a first paint fallback until hydration.
Chromium desktop and phone verified the selector, drill-down and scroll position.
Expo Go on iPhone 16 and Android API 35 verified the sheet and platform drill-down.

The shared ranking rows distinguish backdrops from square and portrait art, use a controller icon for games, and label genre artwork with its selected contributor's media type. The Statistics summary shares compact card geometry and places the compact toolbar beside the hero on desktop and tablet widths from 768px. The shared and browser `MediaCard` implementations render poster-shaped podcast artwork whole over a blurred fill. Chromium reviewed the Statistics page at desktop, tablet and phone widths and the podcast poster; an iPad Expo preview reviewed the tablet toolbar, and iOS and Android Expo previews reviewed ranking rows and the poster. Existing owners and fallback retirement conditions are unchanged.

Statistics Highlights supplies the `wrapTitle` and `subtitleAlways` model options to `frontend/ui/MediaCard.jsx` and `frontend/ui/MediaCard.web.jsx`. Those options keep the title and goal measurements visible in Comfortable cards on both surfaces. The Statistics fallback remains in `app/components/statistics/highlight_set.html` while the web summary island hydrates.

The web summary adapter and Expo Statistics screen supply the same Home shelf width using the account's Mobile Grid preference; the shared Highlights rail consumes that width. The browser fallback follows the same phone sizing until hydration. Chromium verified both settings and the fallback; Android Expo Go rendered both preview states. The iOS bundle builds, but its new sizing has not been inspected in a simulator.

The iOS `NativeCardMenu.ios.jsx` defines the full rounded `MediaCard` as the system context-menu preview shape for Home, Library, Search and other MediaCardSlot consumers. Android's Material menu and the Expo web dropdown have no corresponding lifted preview; browser card ownership, remaining consumers and retirement conditions are unchanged. Browser, iOS and Android runtime verification are recorded separately in the component register.

`expo/app/surfaces/MediaCardSlot.jsx` composes `AdaptivePresentationSheet` with the shared `TrackDialog` and `ListsForm` (with inline Create list) for card tracking and list actions, matching Detail on Expo iOS, Android and web. The browser card adapter and other modal hosts remain; their retirement conditions are unchanged. Browser, iOS and Android runtime verification is pending independently.

Quick status uses the shared MediaCard and MediaCardActions, the browser card adapter and the Expo MediaCardSlot on Home, Library and Search. Existing fallback consumers and retirement conditions are unchanged. Manual untracked items and non-generic tracking retain their existing flow. Browser search and iOS library rendered; interaction verification and Android runtime verification remain pending separately.

- `frontend/ui/mediaCardQuickStatus.web.js` (browser quick-status transport for the media card)

`frontend/ui/mediaCardQuickStatus.web.js` owns browser status transport; Expo uses `expo/app/surfaces/mediaCardTransport.js`. Native long presses use system context menus and iOS system feedback or Android vibration; Expo web retains the shared dropdown because system menus are native-only.

- `frontend/ui/cardModels.js` (one adapter per kind of data the card shows: highlights, people, credits, DLC, related titles, ranked rows, music, lists)
- `frontend/ui/cardMenu.js`, `frontend/ui/cardMenuHost.js` (the press-and-hold menu, built once and installed by the native app)
- `frontend/ui/sidebarPins.web.js` (browser sidebar pins for the list card's pin action; Expo has no sidebar)
- `expo/app/mediaCardReuse.test.mjs` (guard: only the card may draw a card gradient), `src/templates/app/icons/pin.svg` (the list card's pin icon)
- `src/templates/app/components/music_tracker_card.html`, `src/templates/app/components/card_shell.html` (first-paint shells for cards React draws; `card_shell.html` is the shared poster-and-title shell used by `album_grid.html`, `artist_relation_grid.html`, `person_card_inline.html`, `person_filmography_card.html`, `active_playback_card.html` and `statistics/highlight_set.html`)

`MediaCard` consumes long presses on its artwork and title, while `MediaCardSlot` supplies the native menu and its “Update status” submenu on Home, Library, Search and other slot consumers. The Expo web adapter uses a shared dropdown submenu. Existing fallback ownership and retirement conditions remain unchanged; browser, iOS and Android interaction verification is pending separately.

`expo/app/surfaces/NativeCardMenu.ios.jsx` renders the iOS context menu and its menu-style Picker; `NativeCardMenu.android.jsx` supplies the Android Material menu and haptic, while `NativeCardMenu.jsx` supplies the shared dropdown on Expo web. The Picker changes the native submenu control; its iOS runtime appearance is not yet verified.

Custom-list grid and table adapters supply podcast show status and score to the existing card and table components; native list detail receives those fields through the list API, and smart-list rules resolve show trackers by provider identity. Presentation ownership and remaining consumers are unchanged. Browser: before/after grid and table captures at desktop and phone widths. iOS and Android runtime verification is pending.

Shared MediaCard preserves the accepted status-specific icon shapes and colors, with provider icons as a fallback for unknown statuses. Native action hosts and progress renderers remain supplied by adapters. Ownership and remaining server consumers are unchanged; browser and native verification are recorded independently.
- Render cost: `frontend/ui/MediaCard.jsx` and `MediaCard.web.jsx` are memoized; `expo/app/surfaces/MediaCardSlot.jsx` (`SlotCard`, optional windowed `virtualized` mode); test `scripts/cardRenderCost.test.mjs` with `scripts/test-support/`.

Status: `Web Migrated`

PeopleScreen now consumes canonical credit card models with an opt-in hover metadata policy and 16px grid gap; runtime/count chips wait for reveal. Final browser Person check confirms the status icon and no runtime overlap; minor title truncation and toolbar spacing remain. Studio navigation, badge, count and layout checked. iOS and Android not verified.

- `src/templates/app/components/card_lines.html`
- `src/templates/app/components/media_card.html` (shell: wrapper classes, props script and first-paint poster and title; React replaces it on mount)
- `frontend/ui/MediaCard.jsx`, `frontend/ui/MediaCard.web.jsx`, `frontend/ui/mediaCardBehavior.js`, `frontend/ui/statusChipIcons.js`, `frontend/ui/mountMediaCard.jsx`, `frontend/ui/media-card.css`, `frontend/ui/CardScrim.jsx`, `frontend/ui/CardScrim.native.jsx`, `frontend/ui/CardScrim.web.jsx`, `src/app/media_card_model.py`, `src/app/card_surfaces.py` (React Native primitives on native surfaces; native poster action reveal follows server `actions.clickable`; native scrim uses an SVG gradient; the browser adapter retains DOM links, htmx integration and web-only slots; compact Up Next cards use the localized short label)
- `src/templates/app/components/media_card_list.html`
- `src/templates/app/components/media_card_status_chip.html` (out-of-band save fragment only; no card renders it)

## POPUP-HOST

Status: `Partial / coexisting`

- `frontend/ui/ModalHost.web.jsx`, `frontend/ui/mountModalHost.jsx` (shared popup host, mounted once from `base.html`; the card hover buttons and the Add-to-lists buttons open it through `floppy-open-modal`; the Track body is still the server form, see the register; unmounting a host disposes the React islands inside it, so the Track dialog is not stranded when Escape closes the popup mid-load)
- `frontend/ui/ListsFormView.jsx`
- `frontend/ui/modal-forms.css`

## RATING

Status: `Partial / coexisting`

- `frontend/ui/RatingStars.jsx`
  - Half stars: left half of a star picks x.5 (#2164).
- `frontend/ui/mountRatingStars.jsx`
- `src/templates/app/components/rating_stars.html`
- `src/templates/app/components/derived_tv_rating_coverage.html`
- `src/templates/app/components/derived_tv_rating_detail.html`
- `src/templates/app/components/detail_episode_rating_chip.html`
- `src/templates/app/components/detail_seasons_row.html`
- `src/templates/app/components/detail_row_rating_button.html`
- `src/templates/app/components/detail_score_and_actions.html`
- `src/templates/app/components/detail_collection.html` (the Collection card shared by the detail and comic issue pages)
- `src/templates/app/components/detail_score_chip.html` (score URLs use the concrete `item.media_type`, so grouped anime posts as `tv` — #2363; the slot id keeps the library type)
- `src/templates/app/components/detail_score_chip_slot.html`
- `src/templates/app/components/detail_score_chips.html` (includes the optional Backloggd chip for games)
- `src/templates/app/components/detail_observed_rating_chips.html` (web-only fallback for enabled ratings from stored provider observations in title, season and episode rows; retires when those rows adopt the shared React score row)
- `expo/app/data/detailTransportCore.js` (supplies the separate Rotten Tomatoes labels, counts and links to the Expo score cards)
- `src/templates/app/components/rt_extras.html`
- `src/templates/app/components/media_card_rate_button.html`
- `src/templates/app/components/media_card_rating.html`
- `src/templates/app/components/media_card_rating_oob.html`
- `src/templates/app/components/rating_picker.html`

## LIBRARY

Status: `Partial / coexisting`
- Native windowing: `expo/app/surfaces/LibraryGrid.jsx` and `MediaCardSlot.jsx` render the grid as a `FlatList` with the page as header/footer from `frontend/pages/LibraryPageView.jsx` (`renderScroll`); web paging unchanged.
- Video progress text: `src/app/models/video.py` (server) and `expo/app/data/clockText.js` (native Library and List rows).
- Quick progress dates (#2510): `expo/app/data/homeProgressCore.js` (request body `timezone`), `src/templates/base.html` (`X-Timezone` on every htmx request), `src/app/quick_dates.py` (server rule), `src/static/js/mediaStatusDateHandler.js` (date-only "now" uses the local day).
- Connection lost toast: `src/static/js/mediaStatusDateHandler.js` (`trackModalHandleConnectionLost` on `htmx:sendError` and `htmx:timeout`), `src/templates/base.html` (`#htmx-toast-outlet` stacking on phones). Native counterpart: `expo/app/data/errorPages.js` (`offline` page).
- Quick progress fit (#2739): `frontend/ui/ProgressChanger.jsx` owns how a long count fits a narrow card (spacing closes before the count would wrap), for every web and native consumer listed below.
- Quick progress (#1601): with Preferences → Library Buttons on, TV and Season library cards carry the shared `ProgressChanger` under the card on web (`media_grid_items.html`, hidden while bulk-selecting) and native (`LibraryGrid` items through `MediaCardSlot` and `HomeProgress`, hidden while selecting; grouped rows keep the plain card). Web writes go through `progress_edit`, whose `floppyCardUpdate` refreshes the card's status chip, progress bar and lines in place and drops the card when its new status leaves the active status filter; native writes go through `/progress/`, and `LibraryScreen` folds the returned row back into the loaded rows (removing it past the filter) without resetting paging. The preference is separate from Home Buttons and defaults off on every surface.

- `expo/app/screens/LibraryScreen.jsx`, `expo/app/data/libraryFilterQuery.js`; its three toolbar filter dropdowns are the `FilterBar` toolbar variant on `DropdownMenu`/`DropdownItem`)
- `expo/app/surfaces/LibrarySettings.jsx`, `expo/app/surfaces/LibrarySettings.ios.jsx`, `expo/app/surfaces/LibrarySettingsGear.jsx` (the media list settings menu: header gear everywhere, a system Liquid Glass bottom-toolbar menu on the iOS side rail. The shared entry preference switches between a title representative and individually addressable tracker rows)
- `expo/app/surfaces/LibraryGrid.jsx`
- `expo/app/surfaces/LibraryBulkActions.jsx`
- `expo/app/data/libraryTransport.js`
- `expo/app/data/libraryTransportCore.js`
- `src/api/fork_views_library.py`
- `src/api/fork_views_lists.py`

- Native `LibraryPageView` passes optional `PageHeading` title/count styles for library typography and mobile badge padding; other page compositions preserve defaults. Shared presentation remains `Partial / coexisting`, `Primitives`; final browser spacing comparison and iOS/Android runtime verification remain outstanding.

- Shared/native ownership: `expo/app/screens/LibraryScreen.jsx`, `frontend/pages/LibraryPageView.jsx`, `expo/app/data/libraryTransportCore.js`; `Partial / coexisting`, `Primitives`. Groups use server card props and group-specific ordering; entry mode preserves distinct tracking keys and item-based selection. Web templates below remain until page composition, filters and pagination migrate. Browser: group overview/drilldown/return and separate-entry preference persistence exercised at 375x812; the movie settings control showed one linked title or three original tracker rows. iOS Simulator and Android emulator each exercised the same saved preference and displayed the three separate scores of 9, 8 and 7. Other grid and table states retain their own verification records.

- `src/templates/app/components/_release_year_fetch_js.html`
- `src/templates/app/components/game_grouped_items.html`
- `src/templates/app/components/game_grouped_ungrouped.html`
- `src/templates/app/components/game_grouped_ungrouped_page.html`
- `src/templates/app/components/grouped_lanes.html` (Group By lanes: one row of the group's own media cards per group)
- `src/templates/app/components/group_cover_tile.html` (Group By tile: up to four of the group's covers)
- `src/templates/app/components/media_grid_items.html`
- `src/templates/app/components/media_settings_menu.html`
- `src/templates/app/media_list.html`

## ALPHABET

Status: `Web Migrated`

- `frontend/ui/AlphabetBar.jsx`
- `frontend/ui/mountAlphabet.jsx`
- `frontend/ui/alphabet.css`
- `src/templates/app/components/alphabet_filter.html`
- `src/templates/app/components/alphabet_results_empty.html`
- `frontend/ui/AlphabetBar.web.jsx`
- `frontend/ui/AlphabetBar.native.jsx`

The web adapter observes the result tree, so replacing the first poster during
card hydration repositions the rail without a grid resize.

## FILTERS

Status: `Partial / coexisting`

- The shared `DropdownMenu.jsx` radio row exposes the active Title operator through its checked state. `FilterBar.jsx` reuses it for web and native Title comparisons.
- Activity & Releases sort (#1261): `frontend/ui/FilterBar.jsx` groups the `activity_or_release` sort under the Date level (`isDateSort`) for web and Expo; `expo/app/screens/LibraryScreen.jsx` supplies the label in its `SORTS` list. The web entry comes from `MediaSortChoices` via the server-rendered sort choices. Consumers: web media lists and the native Library. `Partial / coexisting`; browser verified, iOS/Android rendering of the menu not verified (see the component register entry).
- Videos' Format section (canonical `video_format`: Short-form, Regular video, Livestream, Livestream replay, Unknown) is data-driven on both consumers: the native `FilterBar` section comes from `libraryFilterSections`/`show_video_formats` in `libraryTransportCore.js`, and the web Alpine menu (`filter_menu.html`, `libraryFilterState.js`) renders the same server options. The web menu remains `Partial / coexisting` legacy (its full migration is the existing page-migration condition, not this change); no new legacy component was created.
- `frontend/ui/FilterBar.jsx` (one-line toolbar, no Clear button; `src/app/anime_seasons.py` sends `summaryShort` for phones; menus placed by `frontend/ui/dropdownMetrics.js` inside `frontend/ui/Modal.native.jsx`'s `RailModalHost`, which fills the page in `expo/app/surfaces/NativeShell.ios.jsx`; also used by `SeasonPicker`, `SettingsMenu`, `PeopleRow` and `DropdownMenu`)
- `FilterBar.jsx` → `DropdownMenu.jsx` owns measured toolbar placement, checked rows, detail wrapping and the stacked `DropdownField` used in the filter sheet. `App.js` supplies `SystemToolbarMenu.ios.js` on iOS, where lists that need search open `AdaptivePresentationSheet`. Discover's web `mountFilterChips.jsx` and native `DiscoverView` use `DiscoverScreen`'s media category chips. See the component register for the Library fallback and platform verification.
- `frontend/ui/mountFilterBar.jsx` — its `sortDefault` intent posts list-page saved-sort saves (**#1761**) to `list_sort_default` and refreshes the menu state in place; `expo/app/screens/ListDetailScreen.jsx` does the same through `listTransportCore`'s `loadSortDefault`/`saveSortDefault` (`GET`/`PUT`/`DELETE /api/v1/lists/{id}/sort-default/`), hydrating the effective sort before items load. Server state comes from `lists.sort_preferences` via `app.filter_bar` props.
- `frontend/ui/SettingsMenu.jsx`
- `frontend/ui/keyboardOverlapContext.js`
- `frontend/ui/devicePose.js`, `frontend/settings/pose.web.js` (settled-pose re-apply and reflow after rotation, viewport-inset detection from `--viewport-lvh`, #2354), `expo/app/data/useDevicePose.js`, `expo/app/components/PoseBadge.jsx` (device poses; see `docs/architecture/device-poses.md`)
- `expo/app/screens/LibraryScreen.jsx`
- `expo/app/data/libraryTransportCore.js`

- `src/static/js/libraryFilterState.js`
- `src/static/js/savedViews.js`
- `src/templates/app/components/filter_form.html`
- `src/templates/app/components/filter_menu.html`
- `src/templates/app/components/filter_range_panel.html`
- `src/templates/app/components/filter_toolbar.html`
- `src/templates/app/components/filter_toolbar_scripts.html`
- `src/templates/app/components/sidebar_saved_views.html`

## TABLES

Status: `Partial / coexisting`

- `frontend/ui/MediaTable.jsx`
- `expo/app/screens/LibraryScreen.jsx`
- `expo/app/surfaces/TableSlot.jsx`

- Shared `frontend/ui/MediaTable.jsx` distinguishes item/entry React keys while keeping item-based bulk selection. Consumer: native `LibraryScreen` through `TableSlot`; `Partial / coexisting`, `Primitives`. Legacy server tables below retire with their page migrations. Browser duplicate-entry table comparison not yet verified; iOS and Android runtime not verified.

- `src/templates/app/components/cells/album_artist_cell.html`
- `src/templates/app/components/cells/album_date_added_cell.html`
- `src/templates/app/components/cells/album_image_cell.html`
- `src/templates/app/components/cells/album_release_date_cell.html`
- `src/templates/app/components/cells/album_score_cell.html`
- `src/templates/app/components/cells/album_status_cell.html`
- `src/templates/app/components/cells/album_title_cell.html`
- `src/templates/app/components/cells/artist_date_added_cell.html`
- `src/templates/app/components/cells/artist_end_date_cell.html`
- `src/templates/app/components/cells/artist_image_cell.html`
- `src/templates/app/components/cells/artist_name_cell.html`
- `src/templates/app/components/cells/artist_release_date_cell.html`
- `src/templates/app/components/cells/artist_score_cell.html`
- `src/templates/app/components/cells/artist_start_date_cell.html`
- `src/templates/app/components/cells/artist_status_cell.html`
- `src/templates/app/components/cells/audience_rating_cell.html`
- `src/templates/app/components/cells/critic_rating_cell.html`
- `src/templates/app/components/cells/episodes_left_cell.html`
- `src/templates/app/components/cells/last_watched_cell.html`
- `src/templates/app/components/cells/media_author_cell.html`
- `src/templates/app/components/cells/media_date_added_cell.html`
- `src/templates/app/components/cells/media_end_date_cell.html`
- `src/templates/app/components/cells/media_entry_source_cell.html`
- `src/templates/app/components/cells/media_genres_cell.html`
- `src/templates/app/components/cells/media_image_cell.html`
- `src/templates/app/components/cells/media_media_type_cell.html`
- `src/templates/app/components/cells/media_notes_cell.html`
- `src/templates/app/components/cells/media_release_date_cell.html`
- `src/templates/app/components/cells/media_score_cell.html`
- `src/templates/app/components/cells/media_start_date_cell.html`
- `src/templates/app/components/cells/media_status_cell.html`
- `src/templates/app/components/cells/media_synopsis_cell.html`
- `src/templates/app/components/cells/media_tags_cell.html`
- `src/templates/app/components/cells/media_title_cell.html`
- `src/templates/app/components/cells/next_episode_air_date_cell.html`
- `src/templates/app/components/cells/platform_cell.html`
- `src/templates/app/components/cells/popularity_cell.html`
- `src/templates/app/components/cells/progress_cell.html`
- `src/templates/app/components/cells/runtime_cell.html`
- `src/templates/app/components/cells/time_left_cell.html`
- `src/templates/app/components/cells/time_to_beat_cell.html`
- `src/templates/app/components/cells/time_watched_cell.html`
- `src/templates/app/components/cells/user_rating_cell.html`
- `src/templates/app/components/table_column_config_scripts.html`
- `src/templates/app/components/table_column_menu.html`
- `src/templates/app/components/table_items.html`

## BULK

Status: `Partial / coexisting`

- Videos exposes Title in `frontend/ui/FilterBar.jsx` through its text, operator and Apply controls. `mountFilterBar.jsx` commits both values to the web filter form. `expo/app/screens/LibraryScreen.jsx` commits both to native filter state. The shared library query uses Title and Channel for results and matching bulk IDs.
- Videos selection exposes Assign game through `mountBulkToolbar.jsx` and `LibraryBulkActions.jsx`. Both mount the React-owned `BulkGameDialog` in `BulkActions.jsx`; the browser selection bridge and native query adapters retain their existing owners.
- The same dialog serves the Game row in Media Details through `DetailSecondary.jsx`, the web sidebar adapter and Expo's detail transport.
- `src/api/fork_views_library.py` owns the shared search/write route at `/api/v1/library/bulk/video-game/`. Search supplies `BulkGameDialog` with a watch-time label for each edition from the viewer's cached game summaries. Assignment validates the caller's video selection, upserts the per-user game links and invalidates the viewer's watch totals and channel breakdowns.

- `frontend/ui/BulkActions.jsx`
- `expo/app/surfaces/LibraryBulkActions.jsx`
- `expo/app/data/libraryTransportCore.js`

- `src/static/js/bulkSelection.js`
- `src/templates/app/components/bulk_selection_toolbar.html`
- `src/templates/lists/components/bulk_select_button.html`
- `frontend/ui/mountBulkToolbar.jsx`
- `frontend/ui/mountBulkActions.jsx` (mounted once from `base.html` for signed-in users; the job dock)
- `src/app/bulk_action_views.py`, `src/app/services/bulk_show_plays.py` (endpoints and the Add Plays job; the shared `ActionMenu` lives in `frontend/ui/controls`)
- Delete selected (#2295): library-only. Web: trash action in `mountBulkToolbar.jsx`/`BulkActionBar.web.jsx` opens the `ConfirmDialog` delete dialog in `mountBulkActions.jsx`, posting to `bulk_delete` (`src/app/bulk_actions.py` `apply_bulk_delete`, grouped by tracking model through `bulk_media_delete`). Native: danger-solid delete button on `BulkToolbar` (`BulkActions.jsx`) opens the same `ConfirmDialog` in `LibraryBulkActions.jsx`, posting via `bulkDelete` (`libraryTransportCore.js`) to `api_library_bulk_delete` (`fork_views_library.LibraryBulkDeleteView`, scope `watchlist:write`). List pages pass no `deleteUrl`, so the web action is hidden there; native ListDetail keeps remove-from-list. Verification: browser (Chromium, signed-in library); iOS Simulator and Android emulator (Expo Go, real `BulkToolbar`/`ConfirmDialog` via a no-auth preview route).
- Remove from list (#2636): web manual list pages pass `removeUrl`/`listId` through `build_bulk_action_data` to `mountBulkToolbar.jsx`; `mountBulkActions.jsx` confirms and posts to `lists.views_list_actions.bulk_list_remove`. Native `ListDetailScreen` keeps its existing remove path.

## SEARCH

`expo/app/surfaces/SearchSlot.jsx` → shared `GlobalSearch`; `expo/app/screens/SearchScreen.jsx` → shared `SearchPageView`; `expo/app/surfaces/SearchResultsSlot.jsx` → shared `SearchResults` → `HomeShelves` → `MediaCard`. Expo `SearchSlot` supplies the reviewed media-type menu, barcode scopes and copy to shared `GlobalSearch`; keyboard overlap, authenticated suggestions and scanner behavior remain in native adapters. `SearchScreen` adds no extra top inset to results. `SearchResultsSlot` supplies MediaCardSlot to each shared shelf card for in-place actions; token results, streaming provider rows, music routing and manual-entry navigation remain. Shared presentation remains React-owned with the existing coexisting web fallback and retirement conditions. Native shelf actions use the MediaCardSlot host; unsupported media retain their existing detail flow.
 Native `SearchScreen` saves the scroll offset before opening a result or row and restores it after content loads on Back. `Screen` forwards the scroll ref on both native platforms. The web browser retains its own history navigation.
 A row title opens that row as a grid: `SearchResults` `RowGrid`, `focusRowId`/`onFocusRow` (web `?grid=<rowId>`, Expo `Search` `gridRow`); `Rail` omits paging arrows on native.
GlobalSearch and SearchResults retain the accepted menu/results geometry and theme accent. Browser keyboard overlap stays in keyboardOverlap.web.js; the native adapter supplies its own overlap hook and WindowedRail. Token results, manual-entry navigation and streaming provider rows remain. Existing ownership and fallback retirement conditions are unchanged; native runtime remains separately verified.

Filters and people (#2198): `frontend/ui/searchFilters.js` (state, URL and `useSearchFilterBar`) feeds the shared `FilterBar` inside `SearchResults` on web (`SearchResults.web.jsx`) and Expo (`SearchResultsSlot.jsx`). `src/app/search_filters.py` builds the bar and applies the filters to the library and TMDB rows; `GET /api/v1/people/search/` answers the People filter; `searchRows.withPersonCards` draws the People row. `SearchResults` passes `above="heading"`, so the bar's Filters, Status and Sort controls are chips there on web and native (`chip` on `expo/app/surfaces/SystemToolbarMenu.ios.js`).

Suggestion requests (2026-11-16): `GlobalSearch` cancels the superseded request with an `AbortController` and passes `signal` to the platform loader; web loads through `frontend/ui/webRequest.web.js`, Expo through `searchTransportCore` and `authTransportCore` `send`. Both send a per-box `sid` (made in `GlobalSearch.web.jsx`, and per transport by `searchBoxId` in `searchTransportCore`) that `search_views.suggestion_superseded_check` uses to stop older All-media requests early.

ParentPicker's native manual-entry consumer opts into an unframed search field. The web create-entry template places each island's configuration within the host parent required by the loader, and the adapter explicitly imports shared presentation rather than resolving itself; its fallback remains. The mounted web picker retains its plain input, overlaid results and original result IDs. The manual-entry form now uses the same picker for music Artist and Album, with the album query scoped to the selected artist and reset when the artist changes. The TV manual-entry browser acceptance test covers parent search and selection; both web roots mounted and Expo also selected Deep Field. Music artist/album picker coverage is in the manual music tests; the real Expo app rendered those pickers on a booted iPhone 16 Pro and the Android emulator, where Android created a manual Artist -> Album -> Track entry. Ownership remains partial/coexisting and retirement still requires complete parity and web adoption. iOS and Android runtime verified for the create form; picker search on device remains unverified.

- `src/templates/app/icons/magnifying-glass.svg` (connected SVG shared by GlobalSearch, CollectionBrowser, ProviderDirectoryView and remaining server-template search controls; shared SearchIcon is mapped under SHELL)

Status: `Partial / coexisting`

- `expo/app/surfaces/SearchSlot.jsx` (Expo search transport, scanner and iOS focus presentation; suggestion identity and destination are retained when opening detail; the shared `GlobalSearch` is mapped under SHELL)
- `src/app/search_views.py` (`_all_scope_barcode_groups`: All-scope ISBN fan-out and saved Barcode matches)
- `src/static/js/barcode-scanner.js`
- `src/static/js/barcode-scanner.selfcheck.mjs`
- `src/static/js/libraries/zxing-library-0.21.3.min.js`
- `src/static/js/searchAutocomplete.js`
- `src/static/js/gamepadNavigation.js` (game controller focus navigation; browser only, listed under SEARCH with the other global keyboard script)
- `scripts/gamepadNavigation.test.mjs`
- `src/static/js/searchShortcut.js`
- `src/templates/app/components/search_local_album_cards.html`
- `src/templates/app/components/search_parent_season.html`
- `src/templates/app/components/search_parent_tv.html`
- `src/templates/app/components/search_suggestions.html`
- `src/templates/app/search.html`
- `src/templates/app/components/results_heading.html`

## RAILS

`Rail` reduces the bottom space below cards by 4px for its Home, Search, detail
and other consumers on web and Expo; consecutive detail rails use Home's 12px
section gap. Existing partial/coexisting ownership and
server fallback retirement conditions are unchanged; Android runtime is unverified.

Rail retains optional per-item width and card windowing APIs. Native Home/Search use WindowedRail to mount nearby cards; web retains its established DOM/image lazy-loading behavior. This native-specific mount policy is documented beside WindowedRail and is not a visual redesign. Existing ownership, web consumers and retirement conditions remain.

Status: `Legacy`

- `src/static/js/horizontal-scroll.js`
- `src/static/js/horizontal-scroll.selfcheck.mjs`
- `src/templates/app/components/_scrollable_row.html`

## HOME

`expo/app/screens/HomeScreen.jsx` → shared `HomeView` → `HomeShelves` → default shared `MediaCard`; native adapter retains `WindowedRail`, row-title destinations and authenticated Home transport. The Expo Home adapter uses the default shared `HomeShelves` / `MediaCard` presentation, without an extra Library grid host, top inset, per-card progress row or floating settings button. Home row title navigation, bounded row loading, sorting, artwork refresh, signed-in transport and windowed native rails remain. Deliberate platform difference: the owner-approved native shelf opens Detail from card actions; the web adapter retains its existing in-place actions and quick progress controls. Page ownership stays partial/coexisting; server fallbacks and retirement conditions are unchanged. Home groups are consecutive same-type runs of the one global row order (#2356) and key by their run `key` (falling back to media type); with media-type headers on, a header repeats where the type changes back.
- Render cost: `frontend/ui/HomeShelves.jsx` (`ShelfCard`, stable labels/palette/loadMore).

Web Home retains its existing quick progress actions. Expo uses the reviewed shared shelf-card composition described above.

HomeView forwards optional card/progress renderers and row-title callbacks; the web supplies its progress renderer and Expo uses the default reviewed cards. HomeShelves retains the accepted common card widths and the three-request FIFO fetch gate on web and Expo. Mixed/video rows do not adopt a separate widening policy. Django placeholder fallback suppression and single-flight row builds remain; native has no HTMX fallback. Existing ownership and retirement conditions remain. Final integration browser and native evidence is recorded separately.

Status: `Partial / coexisting`

- `src/templates/app/components/home_artwork_poller.html`
- `src/templates/app/components/home_deferred_groups.html`
- `src/users/home_screen.py` (Upcoming library shelves hydrate next events for visible cards; the shared Home presentation feeds the web and Expo adapters).
- `src/templates/app/components/home_grid.html`
- `src/templates/app/components/home_groups.html`
- `src/templates/app/home.html`
- Web parity pass against v26.10.29: `frontend/pages/HomeView.jsx` forwards `renderCard` and `renderProgress`; `frontend/ui/HomeShelves.jsx` keeps the accepted common shelf width; `frontend/ui/Rail.jsx` retains optional per-item sizing for other consumers.
- Home row title links (#1899): `frontend/ui/HomeShelves.jsx` (`onOpenRowTitle`, `canOpenRowTitle`), `frontend/ui/mountHome.jsx`, `expo/app/screens/HomeScreen.jsx`, `expo/app/screens/LibraryScreen.jsx` (`filtersFromQuery`, `params.query`) and `expo/app/data/homeRowDestinationCore.js`.
- Empty-Home action copy (#2355): `HomeShelves` empty-state default label, `src/app/home_presentation.py` `home_labels()` (`openSettings`, which the web island and the Expo Home payload both read) and the Django fallback in `src/templates/app/home.html` all say "Configure Home Screen"; the `/settings/home-screen` destination is unchanged. Verification: web Runtime, iOS Runtime and Android Runtime (Expo Go, temporary preview route, removed after capture) before/after on each platform.
- Rate-then-reload (#2022): `frontend/ui/HomeShelves.jsx` reloads a card's row (at its loaded count, through the existing `onLoadRow`/`applyRow` path) after its rating save settles, and hands `renderCard` a bound `rate` handler as its third argument; `frontend/ui/mountHome.jsx` posts the score (`rateOnHome`, same fields as the card's former htmx fallback) and passes the requested limit through to the loader. `expo/app/surfaces/MediaCardSlot.jsx` has an `onRate` prop fired after `saveScore`, wired by `expo/app/screens/HomeScreen.jsx`. A filtered row (e.g. the Not Yet Rated preset) therefore drops a just-rated item and refills from the next match; rows without a loader (search results) are unchanged. Rating behavior: JS logic and Python membership/refill tests, UI bundle build. Preset menu: web runtime at desktop and phone widths, Android runtime in Expo Go with a temporary fixture. iOS runtime and native rating submission remain unverified.

- `frontend/ui/fetchGate.js` (shared Home row request concurrency).
- `frontend/ui/homeRowLoading.js` (shared Home lazy-row decision: which waiting rows are visible, near or far, and in what order they start).
- `frontend/ui/homeRowWatcher.web.js` (browser adapter: IntersectionObserver row positions for lazy Home rows; the look-ahead is a pixel margin from the viewport height, rebuilt on resize, because a percentage margin resolves against width).
- `expo/app/data/homeRowWatcherCore.js` (Expo adapter: measures waiting Home rows on scroll and layout for lazy loading).
- `frontend/ui/homeTransportCore.js` (shared Home endpoints: row windows, sort, cover refresh and row-page merge, over an injected request; used by `mountHome.jsx` and, through the `expo/app/data/homeTransportCore.js` re-export, by Expo `homeTransport.js`).
- `frontend/ui/basePath.web.js` (web-only `withBasePath`: prefixes root-absolute API paths with the BASE_URL mount path from the `floppy-base-path` meta tag; used by `webRequest.web.js`, `SearchResults.web.jsx`, `mountProgressPage.jsx` and `mediaCardQuickStatus.web.js`).
- `frontend/ui/webRequest.web.js` (web-only request for adapters that drive a shared transport core: cookie session, CSRF on unsafe methods, in-flight sharing of identical GETs, optional AbortSignal and timing hook).

## PLAYBACK

Status: `Partial / coexisting`

- Expo Router calls `expo/app/routes/+native-intent.js` on iOS and Android. Only `floppy-expo://now-playing?session=<64 lowercase hex digits>` navigates. The index passes that reference to `App.js`, where `incomingLinks.js` matches the mounted account’s native surface before opening detail. `floppy-expo://connect/<slug>` for trakt, simkl, mal, anilist, plex and tmdb only refreshes the matching React provider or setup screen. A cold callback starts normal session restoration. Unknown links leave the current screen alone. Local preview routes remain available in development. No incoming URL chooses a server or acts as a drawer link. Browser OAuth still finishes on Django. No legacy receiver remains.

- `frontend/ui/IconButton.jsx`, `frontend/ui/RailTitle.jsx` (new shared round icon button and Home row heading; consumers: `PlaybackCard`, and `Rail` for `RailTitle`; universal react-native, web and native).
- `frontend/ui/PlaybackCard.jsx`, `frontend/ui/PlaybackTheme.web.jsx`, `frontend/ui/mountPlaybackCard.jsx` (shared presentation, browser adapter and server-fragment fallback; Now Playing renders a 16:9 MediaCard with its section heading and controls above it, using the standard MediaCard indigo for both playing and paused/stale progress fills)
- `frontend/ui/playbackRefresh.web.mjs` (web only: applies a Now Playing check to the mounted cards instead of swapping the row; installed by `mountPlaybackCard.jsx`)
- Now Playing "saving" state (#1869): `PlaybackCard.jsx`, `playbackTransport.js`, `PlaybackSlot.jsx`; web Home fragment and native Home card both show it. Still partial / coexisting, same retirement condition.
- `expo/app/surfaces/PlaybackSlot.jsx`, `expo/app/data/playbackTransport.js`, `expo/app/data/settingsTransport.js`, `frontend/ui/mediaCardSizing.js` (native Now Playing follows the server's web detail destination; cards span up to three 110 pt cards plus two 16 pt gaps on compact mobile, two 168 pt cards plus a 12 pt gap on comfortable mobile, and two on desktop; narrow layouts shrink to fit)
- `src/api/fork_views_playback.py` (`/api/v1/playback/home-cards/`, session-only cards and server-resolved Pause/Stop or Stop/Cancel actions)
- `expo/modules/now-playing/widget/NowPlayingWidget.swift`, `expo/modules/now-playing/ios/PlaybackSurfaceIntent.swift` (iOS Lock Screen artwork, system-background Dynamic Island and direct actions)
- `expo/modules/now-playing/ios/PlaybackSurfaceState.swift`, `NowPlayingSurfaceModule.swift`, `expo/plugins/iosSigning.js` (iOS signing, local activity lifecycle and artwork storage)
- `expo/modules/now-playing/android/src/main/java/app/floppy/nowplaying/SurfaceNotification.kt`, `SurfaceReceiver.kt` (Android system Live Update and standard notification fallback, with direct actions)
- `expo/app/surfaces/DetailFeatures.jsx` and `PlaybackSlot.jsx` refresh their check-in state after system actions. The native module forwards successful actions on iOS and Android. Detail also refreshes on foreground return. Shared presentation stays unchanged.
- `expo/app/data/useNowPlayingSurface.native.js`, `src/app/services/playback_surface.py` (native registration and current-card projection). Web keeps its existing Home card.
- `src/templates/app/components/_scrollable_row_js.html` (browser playback width measures an ordinary Home media-grid card and spans three on compact mobile, two on comfortable mobile, or two on desktop)
- `src/templates/app/components/active_playback_card.html`
- `src/templates/app/components/detail_checkin_state.html`
- `src/templates/app/components/active_playback_cards.html`

## DISCOVER

Status: `Web Migrated`

- `src/templates/app/anime_seasons.html`, `src/app/anime_seasons.py`, `src/app/anime_seasons_views.py` (Anime Seasons page: the mount root over server media cards in a page slot; the season read for web and native), `expo/app/screens/AnimeSeasonsScreen.jsx`, `src/templates/app/components/anime_season_row.html`, `src/templates/app/components/anime_season_row_cards.html`, `expo/app/surfaces/AnimeSeasonRow.jsx`, `expo/app/data/animeSeasonCards.js` (the next season preset row)
- `src/templates/app/components/anime_season_row.html`
- `src/templates/app/components/anime_season_row_cards.html`
- `src/templates/app/components/discover_row.html`
- `src/templates/app/components/discover_row_preview.html`
- `src/templates/app/components/discover_rows.html`
- `src/templates/app/components/discover_tab_content.html`
- `src/templates/app/discover.html`

## DETAIL

Django's title and season score rows and the episode header include
`src/templates/app/components/detail_observed_rating_chips.html` for saved
secondary-provider scores. It uses the existing web provider score card structure.
Expo's iOS and Android detail screens use the same score data in `DetailScoreRow`.

On iOS and Android, `expo/app/surfaces/DetailSlot.jsx` reads the grouped-anime
flag from the detail response. `DetailFeatures.jsx` shows seasons through
`WindowedRail` and `MediaCard`, including when the show opens by its permanent
address. The web detail lists the same seasons through `detail_secondary_content.html`
and `detail_seasons_row.html`. Flat anime uses the separate episode preview.
If the season's episode request fails, Expo's shared `DetailChildren` retains
the saved episodes, their permanent links and pagination alongside the retry.

The typed Django detail route (`src/app/floppy_identity_views.py`) keeps the exact source Item in the movie, show, season and episode renderers. Expo's `DetailScreen.jsx` composes the same record controls registered under METADATA-REVIEW.

On an episode with a permanent address, both Expo platforms take the watch count from the viewer's linked records. `expo/app/data/loadDetailHeader.mjs` passes the original source and instance ID of each entry through to the notes and play-history controls in `expo/app/surfaces/DetailFeatures.jsx`. Physical tracking state still drives edits to the selected tracker.

For season episode rows, `expo/app/data/detailTransportCore.js` honors the server's explicit watched or unwatched state. It keeps the catalog air date separate from the viewer's watch date and uses physical tracker data only with an older response. `DetailEpisodeCards` in `frontend/ui/DetailPage.jsx` shows the latest watch and repeat count. Django’s `detail_episode_history_line.html` and the native card share the count text through `DetailActivitySubtitle`. The signed row history link and native activity query pass the individual episode’s permanent ID.

The game Time card is shared through `frontend/ui/People.jsx` (`MediumExtras`).
Web uses `mountPeople.jsx`; Expo uses the shared detail view. Time Watched
expands to show each channel's video count and watched duration. Videos are
managed from their own Game row.
Web uses `src/users/templatetags/ui_tags.py` and `frontend/ui/mountPeople.jsx`,
with `game_lengths_section.html` as the Time to Beat server fallback.
iOS and Android use `DetailMediumExtras` with the same data via
`expo/app/surfaces/DetailSlot.jsx` and `frontend/ui/detailSecondaryModel.js`.
`frontend/ui/useDeferredYoutubeWatch.js` loads just the watch-time summary
after either surface displays its detail, independently of the rest of the card.
The loader retains the pending flag with any partial duration. `MediumExtras`
places the spinner before the Calculating label when there's no duration and
uses the shared `ExpandableRow` to put it before the interim total while
the channel disclosure remains usable.
Each poll has its own timeout so an active backfill can keep updating the card.
It checks for updated totals while `src/app/tasks_youtube_game.py` processes
the opened game's eligible videos with user-facing priority on the default
Celery worker.
`src/app/services/youtube_game_watch.py` supplies game matching and watch time.
`src/app/services/youtube_game.py` stores published
runtime in the shared YouTube tag lookup so completed imports can contribute
time even without a recorded playback position. Ownership
coexists until the PWA detail shell can retire the server-rendered Time content.

Media Details uses shared `DetailSecondary`, `DetailMetadata`, `DetailWatchProviders`,
The tracked YouTube Game row is owned by `DetailMetadata` on web, iOS and
Android. Its label and game name share a row. The icon exposes provenance on
web hover and the row announces it to assistive technology. Selecting the row
opens game management and navigation. `mountDetailSidebarCard.jsx` and `expo/app/data/detailTransport.js`
provide transport; `detailSecondaryModel.js` maps the stored association. Public
views omit it. The row and picker are React owned; the surrounding web detail
shell remains coexisting until it adopts the shared detail layout.
`DetailStudios`, `DetailPromotedFacts` and `DetailMediumExtras` for Expo's saved
sidebar/content layout. `DetailView` reuses `Rail`, `PersonCard`, `MediaCard` and
`DetailRelated` for people, recommendations and related grids. Expo detail cast,
crew, seasons and recommendation rails use Home's responsive card width and windowed
rail, with `MediaCard` for people as well as media. Web detail cast and crew use
the web media card; seasons and recommendations use Home's mounted rail and media
cards. Ownership remains partial/coexisting until the web detail shell migrates.
Trakt movie/TV recommendations are a second source for the one Recommendations row,
offered only when a Trakt client ID is configured. When both sources have titles the
header carries `RecommendationSourceMenu` in `frontend/ui/DetailRelated.jsx` (the Related Titles
dropdown; rules in `recommendationSources.js`). Web: `mountRails.jsx` swaps the cards
held in `_scrollable_row.html`'s inert `<template>`, lazy-loading the menu so other
rows carry none of it; `menuPalette.web.js` and `relatedModeStorage.web.js` are shared
with `DetailRelatedTheme.web.jsx`. Native and Expo Web: `DetailView.jsx`. The detail
API keeps the two lists as separate sections. Both web and API rows proxy Trakt
artwork through the shared image cache because Trakt prohibits hotlinking.
Detail season card indicators are projected by the detail API using the Home card
rules; the web season cards use the Home card surface. Detail recommendations use
the Home card surface without the alternative-title control. The web rail owns
the item width once mounted, so its embedded cards fill the rail item.
Episode cast and crew also mount the shared people rail over a server fallback;
the episode template remains partially owned until its remaining sections migrate.
The Expo detail adapter omits its Notes slot when there are no notes, avoiding an
empty section gap. Browser and Android verification for that state is separate.
`DetailScoreRow` places the viewer rating beside provider scores; `ProgressCard` has an opt-in
detail presentation. Django's season header gets its Trakt score from
`src/app/season_details_views.py`. Expo's `DetailScoreRow` gets season scores
through `src/api/fork_views_detail.py`. Both honor the viewer's rating
preferences before rendering. `DetailBackdrop` and its layout logic anchor sharp
artwork and clearlogos to the inner content strip. Intentional native carve-out:
artwork extends underneath the search bar and into the side rail; the PWA keeps
its search divider. Search overlay and overflow are enabled only for Details.
Expo fades the sharp image in from halfway through the search overlay while retaining the blur
behind it; the PWA has a separate header and needs no equivalent offset.
For mobile clearlogos, `DetailBackdrop` reports the fade endpoint to the shared
hero or browser adapter, placing the logo bottom and subtitle top equally around that line.
Desktop remains on its separate carousel layout.
`expo/app/data/prepareDetailArtwork.mjs`, `expo/app/data/loadDetailHeader.mjs`, `expo/app/screens/DetailScreen.jsx`
and `expo/app/surfaces/DetailFeatures.jsx` start native header requests
alongside detail, prepare gallery artwork as soon as it arrives, and coordinate the initial reveal; the web hero adapter waits for its images and keeps a bounded
fallback. The PWA's cold gallery request starts immediately. The server detail
shell and deferred secondary sections remain partial/coexisting.
`expo/app/data/detailTransportCore.js` keeps deferred gallery requests available
to live permanent addresses. The web fragment and REST gallery use the selected
stored fields when the viewer has configured the detail. The first detail
response serves stored fields before the deferred photos and trailers load.
`ProviderLogo` renders native SVG sources in its native adapter. Shared components
remain props-only; permissions, requests and dialogs stay in feature adapters.
PWA secondary templates remain server-owned; ownership is partial/coexisting.
Retire those consumers only after shared web mounting preserves all section
preferences, responsive states and interactions. Genre/link modal contents remain
deferred. Current backdrop revision evidence: web — runtime, mobile PWA on iPhone
Duo compared before and after; desktop comparison pending. iOS — runtime, Expo on
iPhone Duo compared before and after. Android — unverified; runtime comparison
pending. These checks do not establish complete page parity.

- `expo/app/surfaces/detailActions.mjs`, `expo/app/surfaces/detailLoads.mjs` (Expo detail action state: the result of a rating or episode watched shows before the server answers, failed writes are put back, and only the changed parts reload; album, track and podcast show payloads load in parallel). Consumed by `expo/app/screens/DetailScreen.jsx`, `expo/app/surfaces/DetailFeatures.jsx` and `expo/app/surfaces/DetailSlot.jsx`; no shared presentation changed. Web Detail keeps its server fragments, which already update in place from the write response. Evidence: web runtime; iOS runtime (simulator); Android runtime (emulator, rating only). The detail progress dialog's cancel-rewatch action posts to the rewatch API through `cancelRewatch` in `detailTransport.js` and reloads the progress card; a stale 409 refreshes it (#2291).
- `frontend/ui/DetailBackdrop.jsx`, `frontend/ui/DetailBackdrop.native.jsx`, `frontend/ui/DetailBackdrop.web.jsx`, `frontend/ui/detailHeroLayout.js` (inner-area hero geometry and platform image gradients).
- `frontend/ui/DetailActivitySubtitle.jsx`, `frontend/ui/mountDetailActivitySubtitle.jsx`, `src/templates/app/components/detail_activity_subtitle.html` (shared activity subtitle, browser history-button adapter and server fallback); Expo receives formatted text from `expo/app/data/detailTransportCore.js`. The subtitle is shared React-owned; the surrounding detail page remains partial/coexisting.
- `frontend/ui/mountDetailBackdrop.jsx` mounts the shared mobile backdrop in the PWA; the server image remains its loading and no-JavaScript fallback. The surrounding hero and desktop carousel remain server-owned, so ownership is partial/coexisting.
- `frontend/ui/ProviderLogo.jsx`, `frontend/ui/ProviderLogo.native.jsx`, `frontend/ui/ProviderLogo.web.jsx` (provider logo presentation).
- `frontend/ui/DetailSecondary.jsx`, `frontend/ui/detailSecondaryModel.js` (ordered metadata and secondary-section composition; no Time to Beat row for VNDB games, matching `src/templates/app/components/detail_secondary_content.html`; the `game_groups` sidebar slot renders IGDB franchise/series refs from `franchises_linked`/`collections_linked` via `DetailGameGroups`, web-mounted by `mountDetailSidebarCard.jsx` and Expo-intercepted through `onOpenGameGroup`).
- `scripts/detailHeroLayout.test.mjs`, `scripts/detailSecondaryModel.test.mjs` (geometry and safe projection regression checks).

Status: `Partial / coexisting` — Expo uses the shared detail composition; the browser page remains server-owned.

- Shared `DetailView` slots (`actionsSlot`, `scoreSlot`, `sectionsSlot`, `childrenSlot`, `onOpenPerson`, `onOpenTitle`) with `DetailActionBar`, `DetailScoreRow`, `DetailCollectionBlock`, `DetailNotesBlock`, `DetailRelatedGrid`, `DetailIssueCards`, `DetailEpisodeCards` and `DetailEpisodeHeader`: `Partial / coexisting`, `Primitives`; native `DetailScreen` owns the page payload and navigation, and `surfaces/DetailFeatures.jsx` owns the track dialog and check-in, tags, notes, lists, activity history, progress card, collection copies, cover and edition pickers, Seerr and metadata sync through `detailTransport.js`/`mediaCardTransport.js`. `DetailComposition.jsx` `SeasonSelector` serves both native season headers through the shared `frontend/ui/SeasonPicker.jsx`; web `detail_title_block.html` includes `detail_season_picker.html`, which `frontend/ui/mountDetailSeasonPicker.js` replaces with the same picker (the season links stay as its fallback), and keeps `.detail-season-switcher` visible over a title logo (`input.css`/`main.css`). Web detail and episode shells below remain until their composition and interactions migrate. Browser: compared with the web pages at 375px through the Expo web build (film, show, season, episode, anime, comic, book); one check-in, note, list membership, tag and track save were written and undone. iOS and Android runtime not verified.

- `frontend/ui/SeasonPicker.jsx`, `frontend/ui/mountDetailSeasonPicker.js`, `src/templates/app/components/detail_season_picker.html` (shared season picker for native detail headers and web. The web adapter reads Django's season links, which remain the no-script fallback). Status: `Partial / coexisting`.
- Phone detail header (2026-12-28, #1779): `DetailHeader` `stacked` centres the cover with the title under it; `DetailView` sets it on phones, `PeopleView` opts out, and `input.css` does the same for the server-rendered page.
- Tooltip bubble (2026-12-28, #1779): `frontend/ui/controls/Tooltip.jsx` hugs its text, points at its trigger and has no close cross; all consumers change with it.
- Detail page design (2026-12-23): `GroupedRows.jsx`, `DetailSecondary.jsx`, `ProgressCard.jsx`, `RatingChip.jsx` and `DetailComposition.jsx` (detail page design pass: full-size row icons, one-line fact labels, one type scale for the progress, score and rating cards, season picker in the date line; also `detail_title_block.html` on phone web). See the component register.
- `src/templates/app/components/detail_action_buttons.html`
- `src/templates/app/components/detail_link_menu.html` (details and episodes share player, request and download links from `integrations.arr_library.server_link_groups`; see INTEGRATION-PANELS)
- `src/templates/app/components/detail_activity_subtitle_slot.html`
- `src/templates/app/components/detail_mobile_meta.html`
- `src/templates/app/components/detail_notes_section.html`
- `src/templates/app/components/detail_promoted_content.html`
- `src/templates/app/components/detail_synopsis.html`
- `src/templates/app/components/detail_title_block.html`
- `src/templates/app/components/detail_title_with_alternative.html` (title with its other name, using the shared `Tooltip` island; #1779)
- `src/templates/app/components/detail_watch_providers.html`
- `src/templates/app/components/series_graph_tooltip.html`
- `src/templates/app/components/trakt_series_graph_fragment.html`
- `src/templates/app/components/video_details_extra.html`
- `src/templates/app/media_details.html`
- External-link producers: `src/app/providers/igdb.py`, `src/app/providers/tmdb.py`, and `src/app/detail_builders.py`. Steam links are game-only; IMDb Parent's Guide applies to TMDB movies/TV and any detail item with a stored `imdb_id`. Local chip marks: `src/static/img/steamdb-logo.svg`, `protondb-logo.png`, and `pcgamingwiki-logo.svg`; the guide reuses `imdb-logo.png`.
- `expo/app/screens/DetailScreen.jsx`
- `expo/app/surfaces/DetailSlot.jsx`
- `expo/app/surfaces/DetailFeatures.jsx`
- `expo/app/data/detailTransport.js`
- `expo/app/surfaces/detailIdentity.mjs`
- `src/api/fork_views_detail.py`
- `src/api/fork_urls.py`
- `frontend/ui/menuPalette.web.js` (recommendation source picker)
- `frontend/ui/recommendationSources.js` (recommendation source picker)
- `frontend/ui/relatedModeStorage.web.js` (recommendation source picker)
- `frontend/pages/DetailView.jsx` (shared detail composition and recommendation source picker)
- `frontend/ui/DetailComposition.jsx`
- `frontend/ui/DetailPage.jsx` (action bar, score row with named Tomatometer and Popcornmeter cards, collection, notes, related grid, issue and episode cards; mounted by `expo/app/surfaces/DetailFeatures.jsx`)
- 2026-12-15 (#2495): `frontend/ui/DetailPage.jsx` `EpisodeCard` collection control is `IconButton` (cube) instead of a text pill; consumed by `expo/app/surfaces/DetailFeatures.jsx`, which still supplies the `collection` action. No new owner or consumer.
- `frontend/ui/DetailEpisode.jsx` (episode title line and picker; mounted by `expo/app/surfaces/DetailFeatures.jsx`)
- 2026-11-23 `absoluteFillObject` removal for React Native 0.88: `frontend/ui/SelectField.jsx`, `frontend/ui/BulkActionBar.native.jsx`, `frontend/ui/People.jsx`, `frontend/ui/PeopleToolbar.jsx`, `frontend/ui/PreferencesForm.jsx`, `frontend/ui/DetailPage.jsx`, `frontend/settings/AppearanceEditor.jsx`, `frontend/users/UsersManagement.jsx`, `expo/app/components/BarcodeScannerModal.jsx`; guard `expo/app/styleSheetCompat.test.mjs`.
- 2026-11-23 Android accessibility roles: `role` instead of `accessibilityRole` for web-only ARIA roles in `frontend/ui/MediaTable.jsx`, `frontend/ui/SetupGuide.jsx`, `frontend/ui/controls/FeatureList.jsx`, `frontend/ui/AlphabetBar.jsx`, `frontend/ui/BulkActions.jsx`, `frontend/providers/ProviderPageView.jsx`, `frontend/pages/SettingsSidebarView.jsx`, `frontend/errors/ErrorRecovery.jsx`, `frontend/ui/mountCollectionBrowser.jsx`, `expo/app/surfaces/TableSlot.jsx`, `expo/app/surfaces/MediaCardSlot.jsx`; guard in `expo/app/styleSheetCompat.test.mjs`.
- 2026-11-23 native Track sheet progress cap: `expo/app/surfaces/mediaCardTransport.js` (`progressMax`).

## CHILDREN

Status: `Partial / coexisting` — browser rows remain server-owned; Expo renders the shared child composition.

- `DetailChildrenTheme.web.jsx` bridges shared `DetailChildren` Track actions to the shared web modal host using a target outside hidden fallback rows. Native `DetailEpisodeCards`/`DetailIssueCards` adapt tracking/collection/history to JSON APIs with provider identity intact. Shared presentation: `Partial / coexisting`, `Primitives`; server row/form fallbacks remain until full interaction ownership migrates. Browser web Track bridge and native issue Add verified; new rows/history removed against baseline. Final native anime controls and restored comic fields pending; iOS and Android runtime not verified.
- Child-list sorting (#1958): ordering is server-owned from the `CHILD_SORTS` catalog in `src/app/library_query/sorts.py`. Native chips are shared RN presentation in `frontend/ui/DetailPage.jsx` (`DetailChildSortBar`, props plus `onSortChange` only) and `frontend/ui/DetailChildren.jsx`; adapters in `expo/app/surfaces/DetailFeatures.jsx`, `DetailSlot.jsx`, `detailLoads.mjs` and `expo/app/data/detailTransport*.js` carry the server-declared options and reset paging on change. The web form in `src/templates/app/components/detail_secondary_content.html` is a legacy sibling of the server template rows, not a new shared component; it submits the same catalog keys. Status unchanged (`Partial / coexisting`).

- `src/templates/app/components/_episode_scroll_restore.html`
- `src/templates/app/components/detail_episode_actions.html`
- `src/templates/app/components/detail_episode_collection_button.html`
- `src/templates/app/components/detail_episode_hero_track_button.html`
- `src/templates/app/components/detail_episode_history_line.html`
- `src/templates/app/components/detail_episode_nav.html`
- `src/templates/app/components/detail_episode_track_button.html`
- `src/templates/app/components/detail_row_actions.html`
- `src/templates/app/components/episode_card_rating.html`
- `src/templates/app/components/episode_card_title.html`
- `src/templates/app/components/episode_row.html`
- `src/templates/app/components/issue_row.html`
- `src/templates/app/components/seasons_grid.html`
- `frontend/ui/DetailChildren.jsx`

## TRACKING

For a new completed entry at a permanent address, `src/app/identity_track_forms.py` contributes signed intent and edition fields to `src/app/track_modal_views.py` and routes the validated form in `src/app/save_views.py`. Expo's `DetailFeatures.jsx` supplies the same fields to TrackForm. Its `mediaCardTransport.js` uses the record’s authorized watch endpoint and operation ID. Both adapters use the ordinary tracker save when a viewer marks a movie Completed with an empty end date.

- `frontend/ui/trackWhen.js` (the When row's rules, applied by `TrackDialog.jsx` for the two groups `TrackForm.jsx` lays out)
- `frontend/ui/PeopleRow.jsx` (the With row of the Tracking form)
- `frontend/ui/WatchTogether.jsx` (Home's Watched with you row, Access settings list) Always add is one request: the server accepts everything else waiting from that person.
- `frontend/ui/watchTogetherApi.js` (its transport, over `src/api/fork_views_watch_together.py` and `src/app/services/watch_together.py`)

Tracking form groups: the server names the groups and says whether people can be added (`labels`, `people` in `src/app/track_modal_views.py`).

TrackForm keeps the accepted tabbed dialog and field composition. Date shortcuts retain runtime pairing, and mountTrackForm submits the normalized payload and watches episode popup state. SelectField retains its original filter chevron with additive style props for other consumers. Existing ownership and retirement conditions remain; browser interaction coverage and native runtime are distinct checks.

Pending tracking mutations: `frontend/ui/TrackDialog.jsx` gates its shared Close routes. On Django web `frontend/ui/mountTrackForm.jsx` submits with HTMX, listens for HTTP failures and holds the draft across errors, alongside the Alpine wrapper and server form (`Partial / coexisting`). A server success can still close the wrapper. The server fallback retires once the browser consumers migrate their open state and remaining server tabs. `expo/app/surfaces/MediaCardSlot.jsx` and `expo/app/surfaces/DetailFeatures.jsx` with `expo/app/surfaces/TrackPresentation.jsx` are React-owned tracking hosts and supply the pending state to the presentation sheet. iOS keeps the dismissal modifier in place while changing its value with the pending state. Android and Expo web guard the host while pending. Card and Detail clear the draft on a successful mutation; card change events update consuming shelves without waiting for a second load.


Episode runtime resolution: the web episode shell requests a missing runtime after load; `mountTrackForm` supplies it to the shared `TrackForm`. Expo `DetailFeatures` and `mediaCardTransport` do the same and save both dates through the episode watch API. These consumers remain partial/coexisting with server-owned episode shells and forms; retire those fallbacks after all remaining consumers migrate. Web: Chromium episode-dialog interaction verified. iOS: the shared form was exercised in an Expo Go simulator fixture; the complete authenticated detail flow was not verified. Android: the shared form was exercised in an Expo Go emulator fixture; the complete authenticated detail flow was not verified.

Song and podcast episode consumers in `fill_track_song.html` mount TrackDialog through `mountTrackForm.jsx`. The adapter hides the legacy shell and moves its preview and history into TrackForm while mounted; the legacy shell remains the web fallback. Native tracking uses shared form surfaces without this web adapter. Retire the fallback after preview and history actions have shared presentation. Browser: podcast open, close, save and fallback tested in Chromium. iOS: runtime unverified. Android: runtime unverified.

The podcast show page, paginated episode rows, post-save replacement row and episode track modal share one episode/show/history adapter contract in `src/app/podcast_views.py`. The post-save row now carries the same episode description, episode-or-show artwork and runtime as the first page, and every surface reads one newest-first completed-play list. No template or reusable component changed, so presentation ownership and retirement conditions above are unchanged. Tests: `app.tests.views.test_podcast_show_detail`. Browser, iOS and Android rendering were not recaptured for this data-only change; the existing Chromium podcast coverage above still applies.

Shared `ManualEntryView` is consumed by native `SearchScreen` create-entry mode and, on the web, by the /create page through the `mountManualEntry` adapter; both drive it with `useManualEntryForm` over the shared search transport (cookie session and CSRF in the browser). Search transport supplies structured options, owner-scoped parents and web-form validation. Music adds Artist, optional Album, track number and disc number fields; selecting an artist resets the album search, and the server rejects a mismatched pair. Browser manual-entry/remaining popup consumers stay server-owned until parity and web adoption. Expo searched and selected Deep Field, created season 99, and the test entry was removed and verified absent. The music variant of this form rendered on a booted iPhone 16 Pro and on the Android emulator; Android created a manual Artist -> Album -> Track entry against a local server. iOS/Android detail and picker flows beyond that create run remain unverified, Primitives.

- `frontend/pages/ManualEntryView.jsx`
- `frontend/pages/mountManualEntry.jsx`
- `frontend/pages/useManualEntryForm.js`
- `frontend/ui/searchTransportCore.js`
- `frontend/ui/payloadGuard.js`

Status: `Partial / coexisting`

- `src/static/js/episodeBulkTrackForm.js`
- `src/static/js/mediaStatusDateHandler.js`
- `src/templates/app/components/album_track_modal.html`
- `src/templates/app/components/artist_track_modal.html`
- `src/templates/app/components/detail_track_action.html`
- `src/templates/app/components/detail_track_action_attrs.html`
- `src/templates/app/components/detail_track_open_attrs.html`
- `src/templates/app/components/detail_track_split.html`
- `frontend/ui/mountDetailTrackSplit.jsx` and `frontend/ui/DetailTrackSplit.jsx`:
  PWA mounts the shared split button over its server fallback;
  Expo consumes the same button through `DetailActionBar` in `DetailFeatures`.
  `primary.busy` shows the pending check-in state on both.
  Partial/coexisting; retire the web fallback after its modal and HTMX lifecycle
  migrate. Browser: Chromium compared desktop and phone fallback and shared menus
  and exercised edit/save. iOS and Android: Expo Go simulator/emulator component previews
  compared the button; signed-in detail flows were not exercised.
  `helpers.current_entry_key` picks the entry both platforms edit (#2268).
  Browser and iOS Simulator exercised a book with two reads; Android was not run.
- `src/templates/app/components/fill_track.html`
- `src/templates/app/components/fill_track_episode.html`
- `src/templates/app/components/fill_track_episode_bulk.html`
- `src/templates/app/components/fill_track_song.html` (album rows pass `play_count`, so the hidden fallback reads no per-track history)
- `src/templates/app/components/fill_track_song_listen_count.html`
- `src/templates/app/components/media_metadata_panel.html`
- `src/templates/app/components/podcast_show_track_modal.html`
- `src/templates/app/create_entry.html`

## DATE-TIME

Status: `Partial / coexisting`

- React owns clock editing. `src/app/track_modal_views.py` and `src/app/templatetags/track_tags.py` supply the user's clock to `frontend/ui/mediaCardForms.js`, `frontend/ui/TrackForm.jsx` and `frontend/ui/BulkEpisodeForm.jsx`. `expo/app/surfaces/mediaCardTransport.js` maps the native tracking values. Desktop and standalone pickers render `frontend/ui/DateTimePicker.jsx`. Grouped `frontend/ui/TrackDateRow.jsx` uses `frontend/ui/trackDatePanels.jsx` on web and via `expo/app/surfaces/TrackDatePanels.jsx` on Android. Both paths use `NumberInput` in `frontend/ui/NumberPickerRow.jsx` and clock conversion in `frontend/ui/dateTime.js`. `expo/app/surfaces/TrackDatePanels.ios.jsx` supplies system wheels on iOS.
- `expo/app/data/accountDisplay.js` resolves the clock preference through `expo/app/data/userDate.js` and supplies it to `expo/app/screens/HistoryScreen.jsx` → `HistoryEditDialog` in `frontend/ui/HistoryFeed.jsx` and `expo/app/components/MusicParts.jsx` → `DateEntryModal` and `frontend/ui/PodcastEpisodeManager.jsx`. Web episode editing uses `src/app/podcast_views.py` and `frontend/ui/mountPodcastEpisodeManager.jsx`. Chromium verified the two picker layouts. Android verified the editable grouped panel. iOS verified the 12- and 24-hour system wheels. These fixtures do not establish connected history writes. Legacy web fields coexist until shared mounts replace their fallback bindings.
- Activity history calendar is `Partial / coexisting`: `frontend/ui/DateTimePicker.jsx` and `mountDateTimePicker.jsx` own the web detail calendar, with `sessionHistory.js` bridging the server-owned list; `HistoryFeed.jsx` supplies `HistoryActivityCalendar` to native `DetailFeatures.jsx`, and native `HistoryScreen.jsx` uses the same picker. Remaining legacy field-picker consumers retire with their own migration. Browser: seeded detail dialog inspected and selection and month navigation exercised. iOS and Android: Expo Go intensity fixtures inspected; complete native dialog integration remains unverified.
- The Activity History play editor is `Partial / coexisting`: `components/session_history_row.html` owns open state, the backdrop and the fallback form; `frontend/ui/TrackDialog.jsx` (through `mountTrackForm.jsx`) owns the dialog it portals outside that overlay, so the row must not use `click.outside` (#2277).
- Shared `DateTimePicker` activity markers and selected-day background use the same spacing on web, iOS and Android. Browser, iOS and Android fixture comparisons cover the spacing adjustment; the consumers and remaining legacy ownership are unchanged.

- `src/static/js/calendar.js`
- `src/static/js/dateTimePicker.js`
- `src/templates/app/components/calendar.html`
- `src/templates/app/components/date_time_picker.html`
- `src/templates/app/components/date_time_picker_props.html`

## NOTES

Status: `Legacy`

- `src/static/js/libraries/marked-12.0.2.min.js`
- `src/templates/app/components/detail_notes_block.html`
- `src/templates/app/components/markdown_notes.html`
- `src/templates/app/review_detail.html`
- `src/templates/app/reviews_list.html`
- `src/templates/app/components/music_track_notes.html`
- `src/templates/app/components/music_track_notes_button.html`

## PROGRESS

Status: `Legacy`

- `src/templates/app/components/detail_progress_card_slot.html`
- `src/templates/app/components/progress_breakdown.html`
- `src/templates/app/components/progress_changer.html` Phone web hero stacking (#2174, #2175): the absolutely positioned `.detail-mobile-hero` is taller than the header on tall phones, so `.detail-carousel-grid__synopsis` is now positioned at `z-index: 1` beside the chips and actions in `src/static/css/input.css` (CSS only; no component change; the React synopsis island and the legacy fragment share that grid item). Browser: dark theme at 393px verified before/after; iOS: Expo `DetailScreen` rendered the synopsis legibly (runtime, no change needed); Android: Not verified.

## OWNERSHIP

Status: `Legacy`

Native CollectionFieldManager consumes all server media and field choices; CollectionBrowser can opt into its existing media-type rows from the sort sheet. Both expose checked state, and the native manager opens as a separate modal while web expands it inline. Web editor and Collection browser remain server-owned. Browser custom-field sorting exercised on both, grouped-row and accessibility recheck pending; iOS and Android not verified.

Collection page primary action (#2358): `frontend/ui/mountCollectionBrowser.jsx` (web adapter) requests `collection_modal` (`modalUrl` per item from `src/app/collection_views.py`, `entry_id` focuses that copy via `focus_entry_id` in `collection_entry_summary.html`, `embedded=1` drops the fragment's own title bar) and htmx-swaps it into an RN-primitive overlay shell with a secondary media-details link; `frontend/ui/MediaCard.web.jsx` routes its action overlay's card-wide click through `onOpen`; `frontend/ui/CollectionBrowser.jsx` passes card handlers to `renderCard` hosts; Expo `expo/app/screens/CollectionScreen.jsx` passes only `onOpenCopy` so grid/rows/table open `CollectionCopyDialog` (`frontend/ui/CollectionCopies.jsx`: `focusedCopyId` highlight, `onOpenDetails` secondary action, per-copy `customSummary`). Status: Partial/coexisting; since #2205 the web modal draws the shared dialog over its server fallback. Browser before/after + edit/delete/Escape drive-throughs verified; iOS ran in Expo Go but the shared simulator's stored server address blocked reaching the feature, Android not verified (see component register).

- `src/templates/app/collection_list.html`
- `src/templates/app/components/collection_entry_summary.html`
- `src/templates/app/components/collection_form_fields.html`
- `src/templates/app/components/collection_grid_rows.html`
- `src/templates/app/components/collection_items.html`
- `src/templates/app/components/collection_modal.html`
- `src/templates/app/components/collection_row_grid.html`
- `src/templates/app/components/collection_rows.html`
- `src/templates/app/components/collection_table_rows.html`

## CUSTOM-FIELDS

Status: `Legacy`

- `src/static/js/collectionCustomFields.js`
- `src/templates/app/components/collection_custom_field_inputs.html`
- `src/templates/app/components/collection_custom_fields.html`

## ARTWORK

Status: `Partial / coexisting`

- `src/templates/app/components/cover_change_section.html` (the current cover comes from `current_cover`, which is the viewer's own on a title someone else made)
- `src/templates/app/components/edition_picker_result.html`
- `src/templates/app/components/edition_picker_results.html`
- `src/templates/app/components/hardcover_edition_results.html`
- `src/templates/app/components/image_picker.html`
- `src/templates/app/components/image_picker_tiles.html`

Shared ArtworkPicker and EditionPicker presentation is consumed by the browser tracking/detail mounts and native DetailFeatures. Browser adapters explicitly import the shared module to prevent self-resolution. Server fallback fragments remain until all entry points retain equivalent behavior and permissions. Browser resolution tests pass; picker actions on iOS and Android remain unverified.

- `frontend/ui/ArtworkPicker.jsx`
- `frontend/ui/ArtworkPicker.web.jsx`
- `frontend/ui/mountArtworkPicker.jsx`
- `frontend/ui/mountEditionPicker.jsx`

## MUSIC

Status: `Partial / coexisting`

The artist relation and album grids are React islands over server-rendered fallbacks (`MusicRelationGrid`, `MusicAlbumGrid`, `mountMusicRelations`, `mountMusicAlbums`), also consumed by native `ArtistPage`. Their hosts leave layout to the mounted grid or the fallback, and native artist loading joins relation data before presenting it. Chromium artist-grid rendering was checked at desktop and phone sizes; a fixture preview of the grids ran in Expo Go on iOS. The full iOS artist flow and Android rendering remain unverified. Manual music adds `src/app/services/manual_music.py` (create and relink an Artist -> optional Album -> Track hierarchy), `src/templates/app/components/search_parent_artist.html` and `search_parent_album.html` (picker fragments), plus manual source/owner fields and a nullable `Track.album`/`Track.artist` in `src/app/models/music.py`. Manual rows are private to their owner, albumless tracks render under the artist and keep their own route, and provider repair/sync leaves them untouched. Browser rendering of the new fields was inspected in Chromium at desktop width; the real Expo form rendered on a booted iPhone 16 Pro and the Android emulator, where Android created a manual entry. Album and albumless track detail were inspected on web only. Album/track details, podcast pages and episode rows remain server-owned or Alpine; retire each remaining group when its component migration preserves the existing fallback and behavior. Native `MusicScreen` reuses shared presentation without an empty header/Back row and sets the shell Music/Podcasts context. Browser track-title navigation is verified; notes/date formatting and broader layout remain Partial. Native readiness is `Primitives`.

- `src/templates/app/components/album_grid.html`
- `src/templates/app/components/album_list_grid_items.html`
- `src/templates/app/components/artist_discography_container.html`
- `src/templates/app/components/artist_discography_groups.html` (each release-type group shows its first 24 albums; the heading counts every album in the group)
- `src/templates/app/components/artist_discography_more.html` (a group's "Show more" button, the shared React `button`, and the hidden length the cover poller sends back so an expanded group stays expanded)
- `src/templates/app/components/artist_discography_group_albums.html` (a group's album grid island and its button; `artist_discography_more` returns it one page longer, as one grid from the first album so rows stay aligned)
- `src/templates/app/components/artist_grid_items.html`
- `src/templates/app/components/artist_relation_grid.html`
- `src/templates/app/components/artist_relations_container.html`
- `src/templates/app/components/detail_music_album.html` (an album's own controls inside the shared action row)
- `src/templates/app/components/detail_music_album_tracks.html` (the Tracks section of the shared details page for an album: the first 50 track rows; totals cover every track)
- `src/templates/app/components/detail_music_album_track_rows.html` (one page of album track rows plus the scroll trigger that loads the next page from `music_album_track_rows`; links in later pages return to the album page)
- `src/templates/app/components/music_repair_poll.html` (hidden poller on an artist, album or track page while its background repair runs; reloads the page when `music_repair_status` reports it finished, or follows a merge to the surviving album or artist)
- `src/templates/app/components/detail_music_album_activity_subtitle.html`
- `src/templates/app/components/detail_music_artist.html` (superuser-only "Merge albums" button beside the Discography heading; ordinary layout unchanged for everyone else)
- `frontend/ui/mountAlbumMergeIsland.jsx` (web adapter: the Merge albums button and modal over the artist page, using the shared `AlbumMergePicker` and the `/api/v1` album-merge endpoints; mounted from `detail_music_artist.html` for superusers).
- `src/templates/app/components/detail_music_track.html`
- `src/templates/app/components/detail_music_track_actions.html`
- `src/templates/app/components/detail_music_track_button.html`
- `src/templates/app/components/detail_music_track_history_line.html`
- `src/templates/app/components/podcast_episode_list.html` (optional episode description and empty state)
- `src/templates/app/music_album_detail.html`
- `frontend/pages/MusicView.jsx` (React page states and tabs for MusicScreen, album and relation grid slots for both browser islands)
- `frontend/ui/MusicAlbumCard.jsx`
- `frontend/ui/MusicParts.jsx` (shared ArtistPage, AlbumPage, TrackPage and ShowPage imported by MusicScreen. Album and track hero Back links defer to the Duo rail when shown. Expo MusicParts supplies row and editor adapters only.)
- `frontend/ui/MusicRelationCard.jsx`
- `frontend/ui/mountMusicAlbums.jsx`
- `frontend/ui/mountListActionsMenu.jsx`
- `frontend/ui/mountListItemPreview.jsx`
- `frontend/ui/mountMusicRelations.jsx`

## PODCAST-EPISODES

Status: `Partial / coexisting`

- `frontend/ui/PodcastEpisodeManager.jsx`
- `frontend/ui/mountPodcastEpisodeManager.jsx`
- `expo/app/components/MusicParts.jsx` (`ManageEpisodesModal`)
- `src/templates/app/podcast_episodes_manage.html`

## PEOPLE

Status: `Legacy`

PeopleView's native full-page grid uses canonical MediaCard models and a render-grid slot; web filmography stays server-owned until shared adoption. Game-group catalogue pages share the same `PeopleView` hero, optional `RefreshNotice`, `FilterBar` toolbar and `StudioHero` without artwork; `frontend/ui/gameGroupFilters.js` maps the toolbar state to the server query. Pre-fix browser comparison captured person and credits; post-fix verification pending. iOS and Android not verified.

The `people_cast` web adapter supplies the episode route's provider to its legacy cast fallback when no media source is present; the shared React rail and fallback continue to coexist. Browser rendering is regression-tested; runtime verification is pending. Expo uses its native detail model and does not render the Django fallback; iOS and Android runtime verification is pending.

- `src/templates/app/components/detail_carousel_fragment.html` (also the detail-page title logo; on a season page it links to the show because it hides the title link; `Legacy` until the web detail hero migrates)
- `src/templates/app/components/detail_cast_grid.html` (iterates `people_cast_cards` supplied by `{% people_cast %}`)
- `src/templates/app/components/game_lengths_section.html`
- `src/templates/app/components/person_card_inline.html` (pre-mount fallback for the cast/crew `PeopleView` rail on media detail and episode pages; links come from `_people_cast_props`, #1953)
- `src/templates/app/components/person_filmography_card.html`
- `frontend/ui/useCreditAge.js`
- `frontend/ui/useCreditAge.web.js`
- `frontend/ui/creditAgeLoader.js`
- Age at a credit (#1908): `src/app/credit_ages.py`, `src/app/detail_builders.py`, `src/users/card_metadata.py`, `frontend/ui/cardModels.js`
- `src/templates/app/components/person_filmography_fragment.html`
- `src/templates/app/components/person_credit_cards.html` (one page of a person credit grid; the last card loads the next page on scroll, prompt 49-A)
- `src/templates/app/components/person_hero.html` (person hero island and its fallback, shared by the page and the talent fill-in)
- `src/lists/views_people.py` (person Add-to-lists JSON and toggle) with `src/templates/lists/list_detail.html` People section (saved people on a list)
- `src/templates/lists/components/list_people.html` (People section server fallback for the shared `ListPeople` island on list pages)
- `frontend/ui/ListPeople.jsx` (people on a list, Expo list detail and the web list page via `mountPeople.jsx`; read-only, people come off a list from the person page like media), `expo/app/screens/PeopleScreen.jsx` Add to lists sheet, `src/api/fork_views_people.py` (`PersonListsView`, `PersonListDetailView`)
- `src/templates/app/components/person_talent_poller.html` (asks every 3 s while play totals build)
- `src/templates/app/components/person_talent_ready.html` (out-of-band hero and credits once totals are built)
- `src/templates/app/components/person_media_strip_card.html`
- `src/templates/app/components/person_media_strip_row.html`
- `src/templates/app/components/youtube_player.html`
- `src/templates/app/person_detail.html`
- `src/templates/app/studio_detail.html`
- `src/templates/app/game_group_detail.html`, `src/templates/app/components/game_group_cards.html`, `src/app/game_group_views.py` (IGDB franchise/series catalogue page; the hero/toolbar/notice island uses `{% people_hero "game_group" %}` and the last card loads the next page; Expo reaches the same loader through `PeopleScreen` franchise/collection identities and `src/api/fork_views_game_groups.py`)
- `frontend/ui/gameGroupFilters.js` (shared FilterBar-to-query mapping for the game-group catalogue on web and Expo)
- `frontend/ui/PeopleToolbar.jsx`

## TAGS

Status: `Legacy`

- `src/templates/app/components/detail_tag_preview.html`
- `src/templates/app/components/fill_tags.html`
- `src/templates/app/components/tag_item_button.html`
- `src/templates/app/tag_index.html`
- `src/templates/users/components/media_tag_filter.html`

## METADATA-REVIEW

Status: `Partial / coexisting`. Web mounts `TvProviderSwitch` over the server form. The form remains the no-JavaScript fallback. Expo submits bulk moves from provider settings.

- `frontend/ui/MetadataReview.jsx` owns `TvProviderSwitch` and `FloppyIdentityControls` (the Floppy ID and Metadata fields disclosures are the shared `DisclosureRow` card rows from `frontend/ui/GroupedRows.jsx`). The identity disclosure presents a permanent link, authorized record corrections, personal integration source records, retained relationships and edition-specific watches. Ambiguous provider bookmarks list the visible original records. A removed movie or episode shows the original title and the viewing account’s retained watches, with dates from the shared watch summary.
- The Details and Collection sidebar cards (`DetailSecondary.jsx`, `mountDetailSidebarCard.jsx`) draw one-line rows with `GroupedRow singleLine`.
- `frontend/ui/floppyIdentity.js` owns pure permanent-address parsing, Floppy action-path validation, metadata-field request building, edition choice formatting, and metadata field/provider label constants shared across `MetadataReview.jsx`, `TrackForm.jsx`, `MetadataFields.jsx`, `mountMetadataReview.jsx`, and Expo transports.
- `frontend/ui/mountMetadataReview.jsx` posts Django's signed CSRF-protected forms (reusing `submitNativeForm` and `readThemePalette` from `frontend/providers/transport.web.js`), observes `document.documentElement` theme attribute changes via `MutationObserver` so live theme switches repaint mounted islands without reload, and opens provider-bookmark choices. The web provider-switch confirmation uses the resolved theme palette (`--color-accent`, `--color-warning-text`, `--color-error-text`, `--color-status-clean`) and shared `Button`, and submits the signed `switch_revision` from the Django view.
- `expo/app/screens/DetailScreen.jsx` mounts the same identity controls only for archived records, which have no Track sheet; Expo Track sheets add them in the Metadata tab through `TrackIdentityFooter.jsx`. Actions dispatch through `expo/app/data/detailTransport.js`. `src/app/services/floppy_identity.py` supplies the server-authorized capabilities to both transports.
- `src/integrations/external_references.py` scopes attached and detached source records to their owner and applies the chosen target.
- `src/app/metadata_sync_views.py` (web review, reason and submit)
- `expo/app/screens/ProviderDetailScreen.jsx` and `expo/app/data/providersTransportCore.js` (native bulk action)
- The metadata panel's sections mount the shared `MetadataSection` cards over their server forms on web, and the library-move results remain server-owned; the move is available when its destination library is enabled even if the source is disabled. Expo has no per-title move consumer. Retire these templates when the shared move flow and native transport replace them. Browser, iOS and Android runtime verification of this availability change are pending.
- `src/static/js/episodeOrderReview.js` (Alpine fallback for the episode-order review; like `EpisodeOrderingAdapter` in `mountMetadataReview.jsx` it posts one JSON `rows` field, read by `src/app/episode_order_views.py`)
- `src/templates/app/components/floppy_identity_controls.html` (signed no-JavaScript fallback rendered below the top hero block on movie, show, season and episode pages)
- `src/templates/app/components/library_move_results.html`
- `src/templates/app/components/remap_search_results.html`
- `src/templates/app/episode_ordering.html`
- `src/templates/app/floppy_identity_records.html` (archived permanent address and ambiguous source bookmark)
- `src/templates/app/tv_provider_switch.html`
- Related Media associations (issue #1978): `MetadataPanel.jsx` serves the web Track window; `DetailSecondary.jsx` serves the shared detail editor on web and Expo through `mountDetailSidebarCard.jsx` and `DetailScreen.jsx`. `PersonalMediaList` in `People.jsx` serves the sidebar on target details and person pages. Data comes from `src/app/services/media_associations.py`. The server fallback for the target list remains in `personal_media_section.html`. Status: coexisting; retire the fallback when web island coverage is complete. Browser and native runtime evidence is recorded in the change review.
- Season and episode sources (issue #1978 follow-up): the shared editor's requests now carry the season and episode numbers (`personalMediaRequest`), and the editor resets when they change. No layout or copy change. Web and Expo share this code; checked by unit tests only, not on an iOS or Android simulator.
- `src/templates/app/components/personal_media_section.html` (the viewer's Personal Media links, included from media secondary content and the person detail page)

## DETAIL-RELATED

Status: `Partial / coexisting` — Expo uses shared related cards; browser section chrome and Steam DLC cards remain server-owned.

- `src/templates/app/components/detail_secondary_content.html` (related and DLC sections, the Book "Format" and "Narrator" facts, and the manual podcast manager trigger)
- `frontend/ui/DetailRelated.jsx`, `frontend/ui/relatedTitleModel.js` (Related Titles mode picker and local category filtering per #2335; each category is a horizontal `Rail`, web `Rail.web` with `useShelfCardWidth`, native the windowed rail injected by `DetailView`; categories come from `app.detail_related` on web props and the native `related_sections` payload, modes persist per media type via `DetailRelatedTheme.web` on web and `expo/app/data/relatedTitlePreferences.js` on native)

## HISTORY

- History cards are sized to each day's measured width. The Expo feed turns on
  recycling in `frontend/ui/HistoryFeed.jsx`, using
  `frontend/ui/historyRecycling.js`, to unmount entries far from the screen.
- Music History uses `frontend/ui/HistoryFeed.jsx` and `HistoryRow.jsx` through `mountHistoryFeed.jsx` on web and `HistoryScreen.jsx` on native. The cache stores distinct listens. Grid projects album and day cards before pagination, with a play count and one line for the time range. List reads individual plays with timestamps. Web opens `session_history_modal.html` through `ModalHost.web.jsx` for the album or track. Native uses `HistoryActivityDialog` with the same scope. `history_cache_serialization.py` owns the grid projection, and `historyTransportCore.js` maps the native response.

- `expo/app/routes/history-preview.jsx` renders the shared History row with
  measured, estimated and unknown video fixtures for native review.

The shared `frontend/ui/HistoryRow.jsx` renders video list duration and
runtime from `video_history` in `src/app/history_entry_builders.py`.
`src/app/history_views.py` and `expo/app/data/historyTransportCore.js` map
the same fields for web and native. The shared row also serves reviews and
rankings, which retain their existing presentation. Chromium verified the
History list at desktop and phone widths in light and dark. Expo Go row previews
were verified on iPhone 16 Pro and Android API 35. The legacy page and its
fallback retirement conditions are unchanged.

The shared History card reads dated movie plays and legacy childless trackers from the same day builder. The web Track modal passes the concrete play and tracker IDs. Both native clients send the row’s record type to the History entry endpoint. A corrected card keeps the physical editing address separately from its displayed title. Episode activity opens the exact permanent address on both clients when available. The activity endpoint also resolves an unambiguous legacy source coordinate.

Status: `Legacy`

- `src/static/js/sessionHistory.js`
- `src/templates/app/components/fill_history.html`
- `src/templates/app/components/history_card.html`
- `src/templates/app/components/history_day.html`
- `src/templates/app/components/session_history_day.html`
- `src/templates/app/components/session_history_modal.html`
- `src/templates/app/components/session_history_row.html` (also the audiobook "stopped at" and book "at page" fragments)
- `src/templates/app/history.html`
- `src/templates/app/progress.html`, `src/app/progress_page.py`, `src/api/fork_views_progress_page.py` (Progress page heading and mount root; the list read for web and native), `expo/app/screens/ProgressScreen.jsx`
- `src/templates/app/ratings.html`, `src/app/ratings_views.py`, `src/app/ratings_page.py`, `src/api/fork_views_ratings.py` (Ratings page mount root; its reads and the rating write for web and native), `expo/app/screens/RatingsScreen.jsx`
- `expo/app/screens/HistoryScreen.jsx`, `expo/app/data/historyTransportCore.js` (+ `historyTransportCore.test.mjs`) (native History screen and transport; release-date mode pages by day through `limit`/`offset` on `/api/v1/history/release/`, like the activity feed)
- `frontend/ui/historyScrollAnchor.web.js` (browser adapter: Back or reload returns History to the day the reader left; loads the waiting days down to it first).
- `frontend/ui/historyRecycling.js` (which History entries stay mounted on Expo)
- `frontend/ui/historyFirstView.js` (shared first-view rule: about two screens of entries, whole days; `scripts/historyFirstView.test.mjs`). The server mirrors it in `src/app/history_views.py` (`HISTORY_FIRST_VIEW_ENTRIES`, `_first_view_day_count`). Waiting days load as they come near the screen through `HistoryFeed.web.jsx`'s own observer (1.5-screen look-ahead from `homeRowLoading.js`) on web and the Home watcher `expo/app/data/homeRowWatcherCore.js` in `HistoryScreen.jsx` on Expo. `frontend/ui/historyScrollAnchor.web.js` (browser only) returns Back to the day the reader left.
- History video plays carry separate tracker and play IDs from `src/app/history_entry_builders.py`. Web uses `history_views.py`, `media_card_model.py` and `track_modal_views.py` → `mountHistoryFeed.jsx` / `HistoryFeed.web.jsx` and `ModalHost.web.jsx` → `fill_track.html` / `mountTrackForm.jsx` / `mediaCardForms.js`. The tracking island hides fallback markup before paint. `frontend/settings/index.js` restores it on failed island load. `SettingsMenu.jsx` delegates browser anchor invalidation to `HistoryFeed.web.jsx`. Retain that coexisting form for legacy callers until HTMX submission retires.
- Expo uses `fork_views_history.py` → `expo/app/data/historyTransportCore.js` → `HistoryScreen.jsx` and `MediaCardSlot.jsx`’s `TrackAction` in `TrackPresentation`. Both clients use React-owned `HistoryFeed.jsx`, `HistoryRow.jsx`, `SettingsMenu`, `TrackForm.jsx` and `HistoryDeleteDialog` / `ConfirmDialog`. Delete addresses `VideoPlayDetailView` by external ID. The tracker ID belongs to the editor. Browser flows were exercised with a seeded server. iOS and Android ran `expo/app/routes/history-preview.jsx` locally, without authenticated persistence.
- `frontend/ui/HistoryRow.jsx` (History's list layout row, used by `frontend/ui/HistoryFeed.jsx`). Wide artwork comes from `src/app/history_artwork.py`.
- Missing artwork: native draws it in `frontend/ui/ArtworkImage.jsx` (used by `MediaCard.jsx`, `HistoryRow.jsx`, `People.jsx`, `ListPeople.jsx`, `ProgressShowCard.jsx`); the browser draws the same picture in `ArtworkImage.web.jsx` (both read `frontend/ui/missingArtwork.js`), and swaps `IMG_NONE` into server-drawn and `MediaCard.web` images through `src/static/js/image-fallback.js`.
- Expo `HistoryScreen.jsx` supplies the same compact month-bar inset to both layouts. The shared `HistoryFilterPanel` composes `RowGroup`, `GroupedSelectRow`, `GroupedRow`, `GroupedTextRow`, `TrackDateRow` and the shared checked dropdown rows. The iOS `SelectRowPicker.ios.jsx` provides stay-open Liquid Glass toggles and genre submenus anchored by a fixed-width row control. Android presents the shared checked options over the Compose sheet. Expo web hosts the choices in the existing History dialog. `AdaptivePresentationSheet.jsx` lets the native host finish dismissal, then `HistoryScreen.jsx` refreshes while retaining the previous result snapshot. Layout is in the iOS rail menu when present and in the Filter sheet elsewhere. Django mounts shared month, Filter and List presentation through `mountHistoryFeed.jsx` and retains its responsive Grid through `HistoryFeed.web.jsx`. `history_views.py` supplies the same bounded model for initial HTML and in-place JSON requests. The browser uses its opaque sticky search bar. Expo’s floating search layouts own the scroll edge through their shell. `GroupedRow` groups the Genres value and disclosure together, with the same indicator size and gap used by the shared History select rows. The server template remains the fallback for the full page until an equivalent no-script path is approved.

## STATISTICS

The shared `StatisticsToolbar` renders a busy indicator from adapter-supplied refresh state. `date-range.js` polls the web status while work is pending, for this indicator only (it never starts the page's reload wait; Refresh and a never-built range do), and Expo's Statistics screen polls the scoped refresh-status endpoint; the iOS system rail renders the same state in a toolbar view. Server fallbacks remain until their existing retirement conditions. Chromium and Android Expo Go verified the indicator; iOS runtime verification remains pending.

- `StatisticsMediaTypeOverview` is shared by web overview islands and the native Statistics screen; its stacked list panels constrain their width and truncate long titles. Server overview fragments remain fallbacks. Browser phone and desktop layouts and an iOS Expo Go preview were inspected; Android capture did not respond.
- `frontend/ui/InsightFrame.jsx`, `frontend/ui/InsightFrame.native.jsx` and `frontend/ui/InsightFrame.web.jsx` frame a summary card that opens a sheet; only the web file draws the hover outline.
- `frontend/ui/StatisticsInsights.jsx` (summary card detail sheets, each section a `BreakdownCard` from `GroupedRows.jsx`; the Streak sheet adds the shared `StreakHeadline`, By Media Type `BreakdownCard` rows and a media-type drill-down with back navigation, Longest/Current selection (`SelectField`), music track/album/artist and video/channel groupings and load-more; consumer: `StatisticsSummary.jsx` on the web summary island and Expo `StatisticsView`), `frontend/ui/statisticsInsights.mjs` (their view models, including `streakInsight`), `frontend/ui/statisticsSummaryMerge.mjs` (media-type selection and shared calendar-day/live-range streak merge for the summary card and opened sheet). Server data: `src/app/statistics_insights.py` and `src/app/statistics_streaks.py` (per-day `streak_activity` attribution and cached range `streaks`, also projected by the API `media_type` filter). Overview islands now serve video games only. Streak rows reuse `StatisticsRankings.jsx`'s exported `RankedRows`/`Metric` and `GroupedRows.jsx`'s `BreakdownRow` on web and Expo. Verification: Chromium desktop/phone against a seeded server (overview, drill-down, rank menu, back, close); Expo Go iOS 18.6 Simulator (overview sheet via `expo/app/routes/statistics-preview.jsx` review route) and Expo Go Android API 35 emulator (overview and drill-down); shared component logic also covered by `scripts/statisticsInsights.test.mjs`.

Status: `Partial / coexisting` — shared React islands and native presentation coexist with the server sources below.

- `frontend/ui/statisticsExport.native.js`
- `frontend/ui/statisticsExport.web.js`
- `frontend/ui/statisticsExportOptions.js`
- The export preview in `frontend/ui/StatisticsToolbar.jsx` is presented by `RatingSheet` through the page's `renderSheet` (`renderRankingSheet` on Expo, `ModalSheet` on web), the same read-only sheet path as the Statistics insight and ranking sheets. Its Copy, Share and Download actions are passed to the presenter as `actions`: `AdaptivePresentationSheet` puts them in the bottom of the Duo rail (Copy above Share), and in a bottom bar on other devices; the browser sheet shows them in its footer. The subtitle is the range and media filter, not the file name.
- `src/static/js/date-range.js`
- `src/static/js/libraries/chartjs-4.4.9.min.js`
- `src/static/js/libraries/chartjs-datalabels-2.0.0.min.js`
- `src/static/js/statistics-charts.js`
- `src/static/js/stats-media-merge.js`
- `src/static/js/stats-media-merge.selfcheck.mjs`
- `src/templates/app/components/featured_repeat_player.html`
- `src/templates/app/components/featured_repeat_player_content.html`
- `src/templates/app/components/featured_repeat_player_footer.html`
- `src/templates/app/components/role_leaders.html`
- `src/templates/app/components/role_leaders_grid.html`
- `src/templates/app/components/statistics/game_activity_overview.html`
- `src/templates/app/components/statistics/highlight_set.html`
- `src/templates/app/components/statistics/talent_section.html`
- `src/templates/app/statistics.html`
- Web parity pass against v26.10.29: `frontend/ui/StatisticsSummary.jsx` caps the summary card text block at the card width.
- `StatisticsActivityOverview` in `frontend/ui/StatisticsSummary.jsx` composes the headline, summary cards, and artwork. The headline centers the `Tooltip` trigger alongside the comparison subtitle. The shared React component `StatisticsSummaryCards` sizes the metric row on Django and Expo. `statisticsCardWidth` and `CARD_GAP` give these cards and the Highlights rail the same width (including the Mobile Grid preference) and gap, so their columns line up and cut off together. The row scrolls when five cards do not fit; `statistics-fallback.css` mirrors the widths for first paint. The web adapter and Expo transport supply elapsed calendar days. `StatisticsHighlights` and `HighlightCard` compose the Home `Rail` and shared portrait `MediaCard` with widths based on the measured Statistics content, wrapping titles, one dot-separated subtitle line, and Statistics-specific chips. Live filters select from bounded per-type candidates in `frontend/ui/statisticsHighlightScope.js`, including representative poster alternatives for aggregate winners. Historic moments follow the ranked winners in the same rail. `src/app/statistics_goal_cards.py` supplies the same filtered goal and history model to the PWA mount and the Expo overview endpoint. `src/templates/app/statistics.html`, `app/components/statistics/highlight_set.html`, and `frontend/ui/statistics-fallback.css` mirror the composition for first paint. On the iOS rail, `expo/App.js` opts into `NativeShell.ios.jsx`'s shared soft edge, and `StatisticsScreen.jsx` sets the gap below its measured floating search inset.
- `frontend/ui/StatisticsToolbar.jsx` owns toolbar presentation on web and Expo, including compact range, media, compare and refresh and the shared custom range dialog. `mountStatisticsSummary.jsx` mounts the web toolbar; `date-range.js` supplies state and actions for the PWA. `StatisticsSummary` is the Expo consumer through `StatisticsView`. The native iOS `StatisticsMenu.ios.jsx` adapter supplies system Liquid Glass; Android and web render the shared `DropdownMenu` with Search's `DropdownItem` rows. `src/templates/app/statistics.html` supplies the toolbar mount and layout reservation; the legacy controls have been removed. On an iOS side rail, the same range, filter and refresh actions register as one `Stack.Toolbar` group through `StatisticsRailControls` in `expo/app/surfaces/StatisticsMenu.ios.jsx`. Extra presets remain under More ranges, and Compare remains at the foot of the date menu. Liquid Glass presets use the range name alone. All three platforms use a consistent toolbar border and show media selections inside the menu. Other Statistics fallback sections continue to coexist with React. Chromium verified toolbar placement and behavior at mobile and desktop widths. iPhone Duo verified the native toolbar and Liquid Glass range, Compare and media menus. Android API 35 verified the shared toolbar, range/Compare menus and media filtering.

- `frontend/ui/StatisticsPreferences.jsx` supplies the floating trigger and the Collection group and picker rows. `src/templates/app/statistics.html` exposes the initial values and save route to `mountStatisticsSummary.jsx`. `frontend/ui/statistics-fallback.css` owns the PWA button positioning and standalone side-inset placement. `StatisticsRailControls` supplies the separate Preferences item on the native rail. `expo/app/surfaces/StatisticsPreferencesTrigger.ios.jsx` owns the floating GlassView outside the rail. `expo/app/surfaces/StatisticsPreferencesTrigger.jsx` supplies ordinary Expo placement. `StatisticsScreen` uses the shared half-height and full-height detents in `AdaptivePresentationSheet` and bounds the scrollable settings above the actions. The PWA uses the content-fitting mode of `RatingSheet`. The legacy Statistics preferences form has been removed. Chromium evidence covers ordinary and modeled rail geometry and persistence. Duo Safari hit testing confirmed that the decorative outer rail cannot host a webpage control. iOS evidence covers iPhone Duo Expo Go. Android evidence covers API 35 Expo Go.

- `frontend/ui/StatisticsMediaStory.jsx` (Your Media Story: section header over a `StoryBackdrop` artwork stage (exported by `frontend/ui/DetailBackdrop.jsx`, `.web.jsx` and `.native.jsx`) — landscape backdrop only, never the portrait poster — with hero headline/subtitle on the left, alpha masks dissolving all edges, and a horizontally scrolling row of `HighlightCard` posters (also exported there and used by Your Highlights in `frontend/ui/StatisticsSummary.jsx`) layered over the backdrop's lower fade, one per stacked-chart period) is consumed by `StatisticsActivityOverview` in `frontend/ui/StatisticsSummary.jsx` on the PWA summary island (`mountStatisticsSummary.jsx`) and by Expo through `StatisticsView` (model via `expo/app/data/statisticsTransportCore.js` `mediaStory`, screen wiring in `expo/app/screens/StatisticsScreen.jsx`). Mask stops shared by web and native: `frontend/ui/storyBackdropStops.js`. Card switching is load-gated (the backdrop crossfade starts once the new landscape has prefetched and been measured, with superseded loads cancelled and the previous layer kept mounted beneath and faded out with the same value) and the stage geometry is fixed per screen width and scope (computed headline reserve and tallest-in-scope artwork box), so switching periods neither flashes nor moves the rail; the shared card's `highlighted` outline is an overlay ring in `frontend/ui/MediaCard.jsx` as in `MediaCard.web.jsx`, keeping the border width (and therefore the poster box) constant. Server data: `media_story` built by `src/app/statistics_trends.py` during the range aggregate in `src/app/statistics_aggregator.py` (snapshot schema 35; observation card title/subtitle fields separate from representative identity and headline/subtitle; representative and contributor backdrops resolved through the same bounded `attach_list_art` pass as Top Content), re-localized per read by `refresh_media_story` from `src/app/statistics_cache.py`; diagnostics through the `simulate_media_story` and `diagnose_media_story` commands. No server-template fallback: before hydration the section is absent, and the legacy chart/heatmap markup below it is unchanged. Verification: web Runtime (Chromium desktop, tablet and phone, 2026-12-13; light theme not rechecked), iOS Runtime (Expo Go, iPhone Duo open and folded, 2026-12-13; card tap earlier on iPhone 16), Android Structural (export bundles, JS tests; no emulator frame). For the 2026-12-14 card-field change: web Runtime (Chromium desktop and phone, light and dark), iOS Runtime (Expo Go on iPhone 16 Pro through the no-auth `EXPO_PUBLIC_MEDIA_STORY_PREVIEW=1` route in `expo/app/routes/media-story-preview.jsx`, rendering the real shared component and its card fields), Android Structural only (JS tests and bundle checks; no valid emulator frame for this route).
- `frontend/ui/storyBackdropStops.js` — alpha stops for the story artwork, shared by the web and native `StoryBackdrop` in the `DetailBackdrop` files.

## RELEASE-CALENDAR

- `frontend/ui/calendarFilterState.js`: normalizes legacy per-media statuses and applies one status selection across applicable types for web and Expo. Browser: latest mobile layout inspected with an empty calendar. iOS and Android: latest layout not yet inspected.
- `ReleaseCalendar` uses equal mobile gaps from the grid to its divider and from the divider to filter chips, matching weekday-to-grid spacing; web and `CalendarSlot` share this presentation. The web server grid remains the no-JavaScript fallback. Browser: synthetic before/after inspected and all three gaps measured at 12 pixels. iOS and Android: native bundles built; runtime verification of this spacing is pending.
- Text roles (`textRoles.js` holds the table, `.web`/`.ios`/`.android` pick a column): per-platform semantic sizes (F-TYPE) used by `Title`, `ReleaseCalendar`, `CollectionCopies` and `GroupedRows` on web and Expo. Replaces the former shared card sizes. Web, iOS and Android calendar and detail surfaces compared before and after. Existing Collection and calendar server fallbacks remain.
- Grouped row platform look (`groupedVariant.js` resolves, `.web`/`.ios`/`.android` pick the platform): consumed by `GroupedRows.jsx`, `CollectionCopies.jsx`, `IntegrationPanels.jsx` and `TagManagement.jsx`.
- `frontend/ui/CardRow.jsx`: props-only shared row layout for calendar releases and Collection copies, including compact spacing, alignment and an optional first-row top inset. Calendar uses 2:3 artwork and a single metadata line; native calendar mapping limits page counts to books. Browser: synthetic before/after inspected for both cards. iOS: earlier row styling and page-label fix inspected on Duo; latest compact spacing and first-row inset need runtime verification. Android: bundle built, runtime not verified. Existing server fallbacks remain.
- Month navigation retains the visible shared `ReleaseCalendar` while `mountReleaseCalendar` fetches server props or `CalendarScreen` fetches Expo data, then swaps the month; the compact agenda divider uses the surface-border theme token. Expo omits the page heading and reduces top spacing, while web keeps its heading. The server-rendered calendar remains the no-JavaScript fallback. Browser: light and dark month swaps inspected; iOS: isolated Expo preview inspected; Android: native bundle built, latest runtime unavailable.
- Expo `CalendarScreen` presents an empty shared grid while its initial data loads, and `calendarTransportCore` overlaps event and status requests with calendar preferences. `accountDisplay` exposes the session-cached week start to avoid rearranging the grid when available. Web keeps its server-rendered first load. iOS: isolated loading and loaded previews inspected; Android: latest runtime unavailable.

- `ReleaseCalendar` and `DropdownItem`: shared mobile date/count grid header, attached agenda, available media chips and two-level media/status filter; web mount and `expo/app/surfaces/CalendarSlot.jsx` consume them. Saved per-media statuses merge into one selection and release-date restrictions retire. The server grid is the no-JavaScript fallback. Expo retains the mobile layout at wide sizes; `CalendarRailControls.ios.jsx` supplies grouped system filter and settings menus and a separate weekday/date Today control when the rail is present; `AdaptivePresentationSheet` hosts actions on other Expo devices. Latest layout was inspected in a browser with an empty calendar; iOS and Android verification is pending.

CalendarLinks renders grouped Collection cards (Calendar Links, Media Types, Status, Release Dates, Copy/Download Calendar) on Expo and mobile web, and its original tabbed card on desktop web. `expo/app/surfaces/SelectRowPicker.ios.jsx` is a SwiftUI Menu with a short closed label and a Liquid Glass menu of full names for the Calendar Type; Android and web use SelectField. The final Copy/Download card carries an ICS heading; mobile web shows the groups directly on the page because the Django links wrapper is a card only from md up. Runtime verification for this change is pending on web, iOS and Android.

Shared CalendarLinks accepts a session-required state from CalendarScreen. Calendar subscription URLs contain the permanent account token and require password-session sign-in; bearer calendar browsing remains. Defaults preserve browser/session links. Existing ownership and fallback retirement conditions remain; transport checks cover denial handling, while browser appearance and actual iOS/Android runtime for this state are not verified.

Add Copy fields (`CollectionCopyEditor`, mounted on web by `mountCollectionCopyFields.jsx` and on Expo by `CollectionCopyDialog`) render through the grouped rows extracted from CalendarLinks (`RowGroup`, `GroupedRow`, `GroupedSwitchRow`, `GroupedSelectRow`, `GroupedTextRow` in `GroupedRows.jsx`).

The Media Details sidebar cards render through the grouped rows (see the component register): web mounts `frontend/ui/mountDetailSidebarCard.jsx` over the Django cards in `src/templates/app/components/detail_secondary_content.html`, using `{% detail_sidebar_props %}` from `src/app/detail_secondary_props.py`; Expo reaches the same `DetailSecondary` and `MediumExtras` through `DetailView`. Platforms and Genres share `ExpandableRow` and `BreakdownRow` (`GroupedRows.jsx`, the latter also drawn by the Collection Summary; counts include the viewer's current item and zeros are hidden; Time Watched and Time to Beat open into it too, and `ExpandableRow` takes an `info` link, drawn right after the row label via `GroupedRow after`, for the Time to Beat source); the Time card (played, watched, time to beat) is `MediumExtras` in `People.jsx`, mounted on web by `people_extras "time"` in `src/users/templatetags/ui_tags.py`; Studio, author and game-group (franchise/series) rows deep-link through `DetailView` `onOpenStudio`/`onOpenPerson`/`onOpenGameGroup` set in `expo/app/screens/DetailScreen.jsx`; the iOS Collection add row is `DetailCollectionBlock actionRow` in `DetailPage.jsx`, set from `expo/app/surfaces/DetailFeatures.jsx`.

- `expo/app/surfaces/CalendarSlot.jsx`: passes `surfaceMutedSoft` to shared `ReleaseCalendar`; current 375x812 browser pair verifies blank-day fill, with subtitle wrapping still Partial. iOS/Android not verified, Primitives; browser ownership unchanged.

Status: `Partial / coexisting`

- `src/templates/events/calendar.html`
- `src/templates/events/components/calendar_grid.html` (pre-paint agenda: selected day's panel only, SURFACE-16)
- `src/templates/events/components/calendar_list.html`
- `frontend/ui/mountCalendarLinks.jsx`

## LISTS

Status: `Legacy`

- `expo/app/screens/ListDetailScreen.jsx` and `expo/app/data/listTransportCore.js` use the linked tracker's optional rating address. The shared rating control keeps the saved list entry's display and navigation.

Native ListsPageView/ListCard hide metadata through an opt-in prop, and ListDetailScreen offers desktop selection and its existing bulk bar in tier mode. Sidebar consumes per-server/user pins. Server list, import and tier consumers remain until shared adoption. Browser recheck pending; iOS and Android not verified.

Lists imports coexist. On iOS and Android, ListsScreen → ListImportDialog → renderBrowseSheet uses the platform sheet hosts and shared grouped fields, including MdblistConnect with server-provided choices. Native presentation is React-owned. Chromium uses mountListsPage → ListsPageView → the lists-dialogs slot. The React adapter guards navigation while Django owns forms until multipart, OAuth and sync parity. Chromium verified a delayed CSV POST. Expo fixtures showed the CSV, MDBList and Trakt editors on iOS Simulator and Android emulator and guarded Back on Android.

- `frontend/ui/MdblistConnect.jsx`
- `expo/app/components/ListImportDialog.jsx`
- `expo/app/data/sidebarListPins.js`
- `expo/app/data/sidebarListPins.web.js`
- `expo/app/data/sidebarListPinsCore.js`

- `src/templates/lists/components/fill_lists.html`
- `src/templates/lists/components/list_form.html`
- `src/templates/lists/components/list_grid.html`
- `src/templates/lists/components/list_item_button.html`
- `src/templates/lists/components/list_results_summary.html`
- `src/templates/lists/components/list_table.html`
- `src/templates/lists/components/list_table_rows.html`
- `src/templates/lists/components/list_toggle_refresh_handler.html`
- `src/templates/lists/components/list_visibility_chips.html`
- `src/templates/lists/components/list_actions.html`
- `src/templates/lists/components/search_result_cards.html`
- `src/templates/lists/components/list_actions_menu.html`
- `src/templates/lists/components/list_information.html`
- `src/templates/lists/components/list_information_trigger.html`
- `src/templates/lists/components/media_grid.html`
- `src/templates/lists/components/sidebar_pin_action.html`
- `src/templates/lists/custom_lists.html`
- `src/templates/lists/list_activity.html`
- `src/templates/lists/list_detail.html`
- `src/templates/lists/user_profile.html`

## SMART-RULES

Status: `Legacy`

- `src/templates/lists/components/smart_rules_builder.html`
- `src/templates/lists/components/smart_rules_summary.html`
- `src/templates/lists/smart_list_detail.html`

## LIST-CURATION

Status: `Legacy`

- `src/templates/lists/add_item.html`
- `src/templates/lists/components/add_item_preview_modal.html`
- `src/templates/lists/components/add_item_search_results.html`
- `src/templates/lists/components/recommend_preview_modal.html`
- `src/templates/lists/components/recommend_search_results.html`
- `src/templates/lists/list_recommendations.html`
- `src/templates/lists/recommend_item.html`

## TIERS

Native ListDetailScreen reuses ListBulkBar above TierBoard in selection mode; the web tier template remains authoritative and its tier tiles do not expose bulk-selection checkboxes. Browser recheck pending; iOS and Android not verified.

Status: `Legacy`

- `src/static/js/listTiers.js`
- `src/templates/lists/components/tier_board.html`
- `src/templates/lists/components/tier_tile.html`

## SET-NAV

`src/app/sidebar_model.py` supplies the Settings account link to Sidebar. Web follows Django URLs through `frontend/settings/mountSettingsView.jsx`. On iOS and Android, `expo/app/data/drawerHref.js` dispatches to `expo/App.js`, which passes the current page to `SettingsScreen.jsx` and the matching href to `ShellSlot.jsx`. SettingsView and Sidebar are React-owned. The web fallback coexists until no settings page needs server markup. Chromium verified the account link and nested highlight. Both native runtimes verified the Account tab and stacked destinations.

- `src/users/settings_nav.py` resolves label translations when serving each Django request. The web mount passes those labels into shared `frontend/pages/SettingsView.jsx`. Expo `SettingsScreen` uses the component's native navigation defaults on iOS and Android. Chromium verified both web languages in a single worker.

- `frontend/ui/ReorderList.jsx`

`frontend/pages/SettingsSidebarView.jsx`, `expo/app/surfaces/SidebarSettingsSlot.jsx`: native measured-layout drag handles and accessibility move actions; shared also by `HomeScreenEditor`. Sidebar drag saved/restored and web confirmed at 375x812; Home drag pending; Django Sidebar remains until full parity. Native readiness Primitives; iOS/Android not verified.

Native `SettingsScreen` consumes shared `SettingsView`, `SettingsNav` and `SettingsPage`, including the shared chevron and Data-only page spacing. These are React-owned presentation; web navigation and retained server content keep their existing ownership. Browser Data geometry checked at 375x812. iOS: Not verified. Android: Not verified. Native readiness: Primitives. Remaining consumers and retirement conditions are unchanged.

Status: `Partial / coexisting`

- `src/templates/users/base.html`
- `src/templates/users/components/_media_type_order_js.html`
- `src/templates/users/components/media_type_picker.html`
- `src/templates/users/sidebar.html`

## SET-PREFERENCES

SelectField exposes optional trigger, text and label styles for the native manual-entry form; defaults preserve existing preference and browser consumers. iOS and Android not verified.

Status: `Partial / coexisting`

Expo consumes `frontend/ui/PreferencesForm.jsx`, `frontend/ui/SelectField.jsx`, `frontend/pages/SettingsPreferencesView.jsx` through `expo/app/surfaces/PreferencesSlot.jsx`. Native section frames, icons, dropdowns and card link remain partial parity. Currency saved/restored in browser; iOS and Android not verified. Django/Alpine remains until complete parity.

- `expo/app/surfaces/SettingsSaveBar.jsx` adapts shared `FormSaveBar` to the Settings viewport; consumed by `SettingsScreen`, `PreferencesSlot`, `AppearanceSettingsSlot`. Home Screen uses an inline save action. Props-only shared presentation; native readiness Primitives.

- `src/templates/users/preferences.html`

## SET-APPEARANCE

Native custom opacity and runtime radius tokens are consumed by settings palettes; static radii and real backdrop blur remain incomplete. Browser effect comparison pending; iOS and Android not verified.

Status: `Partial / coexisting`

- `src/templates/users/appearance.html`
`frontend/settings/AppearanceEditor.jsx`, `frontend/pages/SettingsAppearanceView.jsx`, `expo/app/surfaces/AppearanceSettingsSlot.jsx`: opt-in docked save adapter and single page heading. Browser compared; full-size swatches and footer; Light saved and System default restored with web confirmation; custom effects/scrolled editor still partial. Django editor remains until parity; iOS/Android not verified, Primitives.

## SET-CARDS

Status: `Web Migrated`

- `src/templates/users/cards.html`: island root, props and the form it posts
- `frontend/settings/mountCards.jsx`: browser adapter (theme colours, preview request, address per type, form post)
- `frontend/pages/SettingsCardsView.jsx`, `frontend/settings/CardsEditor.jsx`, `frontend/settings/CardPreview.jsx`: shared page, web and native
- `expo/app/surfaces/CardsSettingsSlot.jsx`, `expo/app/data/settingsTransport.js`: native adapter (`/api/v1/user/cards/`)
- `src/integrations/availability.py`: the server names on the card's collection chip (`src/app/media_card_model.py`) and the "On <server>" choices of the Collection filter (`src/app/filter_bar.py`, `filter_menu.html`, the filter-options API); the "Top-left badge" dropdown that turns the chip on is in `frontend/settings/CardsEditor.jsx`; `MediaCard.web.jsx` draws the collection and slotless date chips

## SET-HOME

Status: `Web Migrated`

- `frontend/settings/HomeScreenEditor.jsx` (web and Expo): one flat, globally ordered row list (#2356) — no media-type sections. Add Row / Add List are page-level; creation chooses the media type (then row kind) in the menu. Each row shows its media-type label; label colours live in a "Label colors" block. `homeScreenModel.savePayload(rows)` emits the flat list, and `newRow` stamps the chosen `media_type`.
- `frontend/settings/homeScreenModel.js`
- `frontend/settings/HomeReorderList.jsx`, `frontend/settings/HomeReorderList.web.jsx`, `frontend/settings/HomeReorderList.native.jsx`
- `frontend/settings/HomeColorInput.jsx`, `frontend/settings/HomeColorInput.web.jsx`, `frontend/settings/HomeColorInput.native.jsx`
- `frontend/settings/mountHomeScreen.jsx` (browser adapter)
- `frontend/pages/SettingsHomeScreenView.jsx`, `expo/app/surfaces/HomeSettingsSlot.jsx`
- Shared `DropdownMenu.jsx` (mapped under `FORM-CONTROLS`): optional `onRequestClose` so Escape can step up one menu level; other consumers unchanged.
- Unified row filters (#2357): `HomeScreenEditor` draws one Filter chip per library row whose menu lists every `homeScreenModel.filterMenuFields` entry (Status included, server order) with its active value; `applyFilter` touches only the chosen field. Sort remains a separate chip. Same component on web (`mountHomeScreen`) and Expo (`HomeSettingsSlot`); no payload change.
- Not Yet Rated preset (#2022): `HomeScreenEditor` Add Row menu (`not_yet_rated`, beside Last Watched) and `homeScreenModel.newRow` seed an ordinary `library_query` row (Movies/TV as enabled, Completed, Not Rated, Progress All, `end_date` desc, TV level Seasons, title from the server `notYetRated` label in `src/users/home_screen.py`). No new row type, setting or migration; existing rows untouched. Web menu verified in Chromium at desktop and phone widths, and the menu and added row verified in Expo Go on Android with a temporary fixture. iOS remains structurally verified.
- Upcoming preset (#2471): `HomeScreenEditor` Add Row menu and `homeScreenModel.newRow` seed the row; `_has_upcoming_date_q` in `src/app/library_query/filters.py` limits it, `_annotate_upcoming` in `src/users/home_screen.py` dates shows, and `media_card_model._event_label` names the episode for `MediaCard`.
- `src/templates/users/home_screen.html`: page shell, props and save form only.

## SET-PROVIDERS

`frontend/ui/SetupGuide.jsx` owns the shared step list. `ProviderSettingsView`, `ProviderDetailView` and `OnboardingWizard` reuse the guide, including the Expo provider-detail and onboarding screens. Chrome verified list semantics on the mounted Jellyfin guide. iOS and Android each displayed the Navidrome Tracking guide. The Gonic guide (#2003) is data for the same component on the same surfaces; its browser evidence is in the component register, and it was not run on iOS or Android. The iOS simulator and Android emulator each rendered the session-authorized Jellyfin template with server ID, profile ID and optional media source ID. Token-only clients continue to show the session sign-in guidance for webhook setup.

Shared ProviderSettingsView and ProviderDetailView receive guidesSessionRequired from the provider adapter. Bearer responses omit credential-bearing webhook/install/configure guides and show password sign-in guidance; other connection forms, settings and browser/session defaults remain. Existing partial/coexisting ownership and full-parity retirement conditions remain. Transport/server regressions cover redaction; browser appearance and actual iOS/Android runtime for this state are not verified.

TextField exposes optional input/label styles and a decimal keyboard for native manual entry; existing consumers retain defaults. iOS and Android not verified.

Status: `Partial / coexisting`

- `frontend/providers/InstallCredentials.jsx` (Stremio install credentials; web and native)
- `frontend/providers/providersTransportCore.js` (one description of the provider endpoints; `expo/app/data/providersTransportCore.js` re-exports it)
- `frontend/ui/serverUrl.js`
- `src/users/provider_payload.py` (the page model the web page embeds and the API returns)
- `frontend/providers/ConnectionSettings.jsx`
- `frontend/providers/ProviderDirectoryView.jsx`
- `frontend/providers/ImportSettings.jsx`
- `frontend/providers/mountImportPreferences.jsx`
- `frontend/providers/ProviderMetadataView.jsx`
- `frontend/providers/ProviderPageView.jsx`
- `frontend/providers/TrackerSyncView.jsx` (the MyAnimeList Sync tab and Activity report; web and native)
- `frontend/providers/trackerSyncCore.js`
- `frontend/providers/mountTrackerSync.jsx`
- `frontend/providers/ProviderSendView.jsx` (the Sync tab send-watched flow for every provider that declares it; web and native)
- `frontend/providers/mediaTagFit.js`
- `frontend/providers/mount.jsx`
- `frontend/providers/provider-page.css`
- `frontend/providers/transport.web.js`
- `src/templates/users/providers/header_fallback.html`

- `src/templates/users/components/provider_card.html`
- `src/templates/users/components/provider_results.html`
- `src/templates/users/components/provider_row.html`
- `src/templates/users/components/provider_status_badge.html`
- `src/templates/users/provider_detail.html`
- `src/templates/users/providers.html`
- `frontend/pages/ProviderDetailView.jsx`
- `frontend/providers/ProviderImportPanel.jsx`
- `frontend/providers/ProviderLinkCard.jsx`
- `expo/app/screens/ProvidersScreen.jsx`, `expo/app/screens/ProviderDetailScreen.jsx`, `expo/app/screens/integrationPalette.js` (native SettingsSurface consumers; directory/frame/account-order fixes, medium themed controls; browser comparison remains partial)
- `expo/app/data/providersTransportCore.js` (retains browser account status and binary import payloads; current iOS/Android paths unverified)

Provider account state and bundled keys: `provider_ui._connection_card` and `provider_catalog.provider_state` (`account_linkable`) split a linked account from credentials; `credentials.ProviderCredentialSpec.bundled_only` (WeTrakr) hides every key surface. `mountAccountConnection` mounts the shared `ProviderLinkCard` device-code flow for WeTrakr through `transport.web.linkRequest` (replacing the Alpine connect box in `wetrakr_sync.html`), `ProviderLinkCard.initialDevice` resumes a pending code on web and via `ProviderDetailView` on native, and `ProviderSettingsView`/`readThemePalette` give the key chip and neutral badges real colors. Web verified in Chromium; iOS and Android unverified.

MyAnimeList Connection and Import ownership: web `provider_page` marks the MAL Connection/Import tabs React-owned, with `mountProvider` adapting safe view-model data into `ProviderSettingsView`/`ImportSettings`. Expo consumes `ProviderDetailView`/`ProviderImportPanel`; `providersTransportCore` sends the private-mode flag through the authenticated provider import endpoint. `privateImportAvailable` is based on the connected account, independent of `sync_enabled`. MAL Sync/Activity and unrelated provider bodies remain server-owned; no credentials/tokens enter presentation props. Capture web before/after and update per-platform evidence after verification.

Multiple Jellyfin connections (#2111): `provider_views` builds one `instances` row per `JellyfinAccount` (`editable`, no keys); the Sync and Import tabs use per-connection `provider_forms` models (`jellyfin_sync_<id>`, `jellyfin_push_<id>`, `jellyfin_history_<id>`, `jellyfin_pull_<id>`) and `fileImports` through `ProviderSettingsFormView` and `ProviderFileImportView`; `AccountSettings` renders Edit/Disconnect side by side per row (light-theme styling and chip text colours come from `frontend/settings/statusTones.js`); views, API routes and tasks address a connection by `instance_id`/`account_id`; `src/templates/users/providers/integrations/jellyfin.html` is the server fallback.

ProviderDetailView consumes portable AccountSettings/ProviderSettingsView, native-only active sign-in slots and CatalogGrantsCard on Stremio Tracking. Existing Django/web adapter bodies coexist until full browser parity and migration acceptance; no platform classification is changed by these native composition edits.

## CONNECTIONS

Shared ConnectionsView.DeviceApproval accepts a session-required state from ConnectionsScreen. Creating an account-bound device grant requires password-session sign-in; existing list/revoke controls and browser defaults remain. Existing ownership and fallback retirement conditions remain; browser appearance and actual iOS/Android runtime for this state are not verified.

Status: `Partial / coexisting`

- `frontend/pages/ConnectionsView.jsx`
- `expo/app/screens/ConnectionsScreen.jsx` (shared SettingsSurface plus explicit Save, Pause/Resume, complete capability states and server date labels; post-fix browser controls remain pending, iOS/Android unverified)

## REVIEW-QUEUE

Status: `Partial / coexisting`

- `frontend/pages/MetadataReviewView.jsx`
- `expo/app/screens/MetadataReviewScreen.jsx` (shared Activity settings shell; queue/preview ownership preserved; browser acceptance and current iOS/Android runtime verification pending)

## SET-METADATA

- `frontend/providers/MetadataFields.jsx` renders personal field priorities and rating switches under `ProviderMetadataView` on TMDB, TheTVDB and MyAnimeList, exports shared `Disclosure` for `FloppyIdentityControls`, and reads field and provider maps from `frontend/ui/floppyIdentity.js`. `FloppyIdentityControls` uses its field detail panel on permanent movie, show, season and episode addresses for sources, language, artwork, ratings and per-title overrides. Only episodes expose an episode thumbnail override. The provider API supplies write permissions. The browser adapters use session CSRF. Expo uses its authenticated request transport. Both keep artwork on the instance's configured image-cache path.

Status: `Partial / coexisting`

- `src/templates/users/components/media_type_provider_modal.html`
- `src/templates/users/components/metadata_admin_notice.html`
- `src/templates/users/components/metadata_library_repair.html`
- `src/templates/users/components/metadata_source_card.html`
- `src/templates/users/components/provider_credential_modal.html`
- `src/templates/users/components/provider_credential_row.html`
- `src/templates/users/components/provider_credential_status.html`
- `src/templates/users/components/provider_default_shortcuts.html`
- `src/templates/users/components/provider_instance_credentials.html`
- `src/templates/users/components/provider_personal_credentials.html`
- `src/templates/users/metadata.html`

## SET-IMPORT

Status: `Partial / coexisting`

PR #1878: Provider overview outline/focus and linked chip decoration are styled by universal React Native presentation; browser tests wait for current search-result overlays and mounted sidebar links instead of retired DOM wrappers.

PR #1878: Shared statistics presentation exposes stable RN Web test IDs for total labels, summary values, and status legend/ring geometry. Browser tests retain their substantive UI assertions across the native migration.

PR #1878: The file-import web adapter listens for preference changes on the shared page boundary, covering sibling islands with or without Alpine while retaining the universal file-picker presentation.

PR #1878: CLZ preference changes mirror their live values into fallback POST inputs regardless of Alpine ancestry. App tracking browser tests submit through the shared search island instead of a retired form.

PR #1878: The registered browser island loader discovers sidebar, global search, track form and statistics hosts consistently with its renderer dispatch list, restoring universal search mounting in browser workflows.

PR #1878: Provider overview, credential key, and import website hyperlinks receive DOM-only URL attributes from the browser mounts, while their universal JSX remains native-compatible.

PR #1878: The browser file-import mount now supplies a DOM chooser to the universal picker. Chosen `File` objects flow through the existing form transport; the server fallback remains active when the lazy module is blocked, reflects current preferences, and exposes semantic provider website links.

- `frontend/providers/ProviderFileImportView.jsx`
- `frontend/providers/ProviderSettingsFormView.jsx`
- `frontend/providers/MediaTypesRow.jsx`
- `src/users/provider_guides.py` (includes the Jellyfin KefinTweaks rating-flag warning and, for #2016, the `IndexNumberEnd` template field and its warning copy)
- `src/users/provider_forms.py`
- `src/templates/users/components/file_import_fallback.html`
- `src/templates/users/import_data.html`
- `src/templates/users/components/file_import_island.html`
- `src/templates/users/components/settings_form_island.html`

YouTube Takeout accepts `.tgz`/`.tar.gz` in the shared `ProviderFileImportView.jsx` upload model and the retained Django fallback. A focused Chromium browser check verifies the React-mounted provider picker accept list and description; React owns the provider-page import card, while the server fallback serves legacy import surfaces. Retire the fallback when those surfaces are removed. iOS/Android remain unverified.

Floppy/Yamtrack backup import advertises `.csv.gz`/`.gz` in the same shared model and Django fallback; the importer detects gzip by signature, and older plain `.csv` uploads are unchanged. Targeted server-render and importer tests cover the accept list and compact round trip; Chromium on macOS inspected the mounted import modal's copy and `.csv.gz` accept value. iOS/Android runtime remains unverified.

## SET-ACTIVITY

Status: `Partial / coexisting`

- `src/templates/users/components/import_activity.html`
- `src/templates/users/components/import_source_cleanup.html` (Delete all returns to the provider Activity tab and shows a pending state, #1968)
- `src/templates/users/components/outbound_service_activity.html`
- `frontend/pages/SettingsActivityView.jsx`, `expo/app/surfaces/ActivitySettingsSlot.jsx` (native central Activity: real MAL mapping tabs/dialog and outbound counts/results; opt-in page-card frames/icons/typography plus accessible panel/headings. Final Django/Expo populated receipt framing matched; all four empty tabs and Undo/Delete confirmation cancellation exercised. Disposable receipt/history/provenance cleaned after verification. Connected flows not exercised, iOS/Android unverified)
- `frontend/providers/ProviderActivityView.jsx` (shared by AniList WEB Activity and native central Activity; opt-in source identities/pageCards, rounded run/date/count layout, text actions, exact cleanup plural labels and the schedule-frequency edit dialog posting `edit_import_schedule`. Existing web defaults/details/copy/pagination remain; Django central/non-AniList consumers retire only after full browser port/acceptance.)
- `expo/app/data/activityTransportCore.test.mjs` (authenticated paging/action transport regression)

## SET-SIDEBAR

Status: `Partial / coexisting`

- `frontend/pages/SettingsSidebarView.jsx`, `expo/app/surfaces/SidebarSettingsSlot.jsx` (native page; up/down reorder)

## ACTION-ICONS

Status: `Web Migrated`

- `frontend/ui/actionIcons.js`

## SET-SYNC

Status: `Partial / coexisting`

- `src/templates/users/components/outbound_service_status.html`
- `src/templates/users/components/tmdb_rating_sync.html`
- `src/templates/users/providers/sync_forms.html`
- `src/templates/users/components/wetrakr_sync.html`
- `src/templates/users/components/push_destination/simkl_intro.html`
- `src/templates/users/components/push_destination/wetrakr_intro.html`
- `src/templates/users/components/push_destination_sync.html`
- `src/templates/users/components/simkl_sync.html`

## SET-DATA

Exports lists media types last in one closed row, draws backup folders as grouped rows and offers other-app exports with platform icons. Advanced uses the same grouped rows on web and native.

Shared RssFeedCard accepts a session-required model from DataSettingsSlot. Bearer clients show password sign-in guidance instead of a credential-bearing RSS URL; other Data cards and browser/session defaults remain. Existing ownership and retirement conditions remain; transport checks cover denial handling, while browser appearance and actual iOS/Android runtime for this state are not verified.

The web Exports page and native `DataSettingsSlot` share `ExportsController` and the `DataSettings.jsx` cards. Portable ZIP is web only (carve-out: the app has no binary ZIP save flow). iOS and Android evidence is reported in the PR.

Status: `Partial / coexisting`

- `src/templates/users/data_management.html`
- `src/templates/users/rss.html`
- `frontend/settings/BackupStatus.jsx`

## SET-ACCESS

Shared AccessTokenCard, AppTokensCard and CatalogGrantsCard receive a session-required state from AccessSettingsSlot and CatalogGrantsSlot. Bearer sign-in skips the account-token secret fetch, explains password sign-in for issuance, and preserves lists/revocation. Existing browser defaults, partial/coexisting ownership and full-parity retirement conditions remain. Transport tests cover the fetch boundary; browser appearance and actual iOS/Android runtime for this state are not verified.

Status: `Partial / coexisting`


The web Access page and native `AccessSettingsSlot` share `AccessController`, `AccessSettings.jsx` and `SettingsAccessView`. `DeviceApproval` owns the approval island with a server fallback. Primitives.

- `src/templates/integrations/oauth_applications.html`
- `src/templates/integrations/oauth_device.html`
- `src/templates/users/access_tokens.html` (loads `js/copy-item.js` as the copy fallback)

## AUTH

AuthScreen supplies the account payload's session-required state to shared PasswordCard, AuthenticatorCard and RecoveryCodesCard. Bearer profile/username access remains, with bootstrap secrets and credential actions withheld. Shared session/web defaults are unchanged. Server-rendering checks cover these states; browser appearance and actual iOS/Android runtime for this revision are not verified. Ownership remains partial/coexisting and existing server consumers retire only after full parity.

Native Settings embeds `AuthScreen` in account mode through `SettingsScreen`, using shared `SettingsAccountView` / `AccountSecurityView`. `AuthenticatorCard` accepts shared `RecoveryCodesCard` content so recovery stays in the same card; native Settings hides the separate sign-out and connection actions. Browser account remains server-owned until full parity. Browser: account route verified at 375x812; empty password/authenticator/recovery submissions rejected without credential changes. Exact visual parity remains partial. iOS: Not verified. Android: Not verified. Native readiness: Primitives.

Status: `Partial / coexisting`

Native `AuthEntrance` separates server selection from credentials, keeps manual entry, changes its suggested address with Local/Remote mode, and explains briefly that discovery is unavailable in Expo Go; browser authentication remains server-rendered.

Native device sign-in uses the first-party Floppy app client and a full-access token (`expo/app/data/authTransportCore.js`); account security calls `/api/v1/user/account/` for token sign-ins (`expo/app/data/authAccountCore.js`). Transport only, no presentation change.

- `src/templates/account/login.html`
- `src/templates/account/messages/logged_in.txt`
- `src/templates/account/messages/logged_out.txt`
- `src/templates/account/signup.html`
- `src/templates/allauth/elements/button.html`
- `src/templates/allauth/elements/button_group.html`
- `src/templates/allauth/elements/field.html`
- `src/templates/allauth/elements/fields.html`
- `src/templates/allauth/elements/form.html`
- `src/templates/allauth/elements/h1.html`
- `src/templates/allauth/elements/h2.html`
- `src/templates/allauth/elements/hr.html`
- `src/templates/allauth/elements/p.html`
- `src/templates/allauth/elements/provider.html`
- `src/templates/allauth/elements/provider_list.html`
- `src/templates/allauth/layouts/base.html`
- `src/templates/allauth/layouts/entrance.html`
- `src/templates/allauth/layouts/manage.html`
- `src/templates/socialaccount/connections.html`
- `src/templates/socialaccount/messages/account_connected_other.txt`
- `src/templates/socialaccount/signup.html`
- `src/templates/socialaccount/snippets/login.html`
- `src/templates/socialaccount/snippets/provider_list.html`
- `src/templates/users/account.html`
- `src/templates/users/password_recover.html`
- `frontend/auth/AuthEntrance.jsx`
- `expo/App.js` (the signed-out Expo entrance centers the shared auth form and logo with the same animated keyboard overlap as the search media-type dropdown in `expo/app/data/useKeyboardOverlap.js`, through opening and dismissal; Django sign-in uses the hosting server).
- `expo/app/screens/ListDetailScreen.jsx` (native list detail with the shared List Information panel and floating information button; consumers of `FilterBar`, `ListResults`, `BulkActionBar`, `ListMembership`)
- `frontend/ui/ListInformation.jsx` (shared List Information panel/modal; its completion and media-type bars reuse `BreakdownCard` from `GroupedRows.jsx`, the Collection Summary card's expandable stacked-bar shape, mirrored in the web Alpine adapter)
- `expo/app/routes/list-preview.jsx` (review-only fixture route for list detail captures)
- `frontend/ui/FloatingActionButton.jsx` (shared floating action button disc)
- `expo/app/surfaces/FloatingActionTrigger.jsx` and `FloatingActionTrigger.ios.jsx` (safe-area/Liquid Glass placement for the floating button; Statistics triggers delegate here)
- `expo/app/screens/LibraryScreen.jsx`, `expo/app/surfaces/LibraryBulkActions.jsx` (native Library header, settings gear `ActionMenu` and `FilterBar variant="toolbar"`, whose reset is in the Filters menu)
- `expo/app/surfaces/shellContext.js` (open page's media type for the header search), `expo/app/data/userDate.js` (+ `userDate.test.mjs`) (server time zone and user date format), `expo/app/data/accountDisplay.js` (display preferences from `/api/v1/user/preferences/`)
- `expo/app/screens/AuthScreen.jsx`
- `expo/app/data/serverDiscovery.native.js`
- `expo/app/data/serverDiscovery.web.js`
- `expo/app/data/serverDiscoveryCore.js`
- `expo/app/data/authTransportCore.js`

## SET-NOTIFICATIONS

Status: `Partial / coexisting`

Expo consumes shared `frontend/settings/NotificationSettings.jsx` cards, `frontend/ui/TextField.jsx` trailing help and `frontend/pages/SettingsNotificationsView.jsx` through `expo/app/surfaces/NotificationsSettingsSlot.jsx`. Native page framing, title icons, help order and save actions; Django/HTMX remains until full parity. Daily Digest saved/restored in browser; help panel opened/closed and The Matrix excluded/reincluded with web confirmation; artwork/row icons and detailed spacing still need final verification. iOS/Android not verified, Primitives.

- `src/templates/users/components/excluded_items.html`
- `src/templates/users/components/search_results.html`
- `src/templates/users/notifications.html`

## ONBOARDING

Status: `Legacy`

The browser wizard remains server-owned. Native shared presentation coexists through optional standalone/reorder/sign-in slots; retirement requires a complete browser wizard port and parity acceptance. Refreshed 375x812 comparison confirmed shell/logo/drag/icon/switch fixes; TV Shows toggled off/on with original selections restored and no Continue/save. Native title wrapping and 4px progress/card offset remain Partial. Later/connected steps and current iOS/Android runtime behavior are unverified; no provider keys entered.

- `frontend/onboarding/OnboardingWizard.jsx`
- `frontend/pages/OnboardingView.jsx`
- `expo/app/screens/OnboardingScreen.jsx` (standalone App/ShellSlot consumer; source icons/hero, local reorder/toggles, inline forms/uploads and provider sign-in adapter)

- `src/templates/users/onboarding/_layout.html`
- `src/templates/users/onboarding/components/connect_form.html`
- `src/templates/users/onboarding/components/connect_oauth.html`
- `src/templates/users/onboarding/components/connect_trakt.html`
- `src/templates/users/onboarding/components/connect_upload.html`
- `src/templates/users/onboarding/components/integration_plex.html`
- `src/templates/users/onboarding/import_status.html`
- `src/templates/users/onboarding/integration_setup.html`
- `src/templates/users/onboarding/media_types.html`
- `src/templates/users/onboarding/metadata.html`
- `src/templates/users/onboarding/service_setup.html`
- `src/templates/users/onboarding/services.html`
- `src/templates/users/onboarding/services_summary.html`

## SET-SYSTEM

Shared AdvancedSettings/CacheManagementCard, server advanced props and the Advanced fallback use the complete parenthesized provider-cache description. Server-rendering regression coverage verifies the copy. The island remains fully React-owned inside the coexisting server page; full page parity is required for retirement. Browser layout and actual iOS/Android runtime for this copy revision are not verified.

`SettingsAboutView` and `AboutController` are the About page on web and native; see "Settings About on grouped rows". iOS and Android are not verified.

`LogsCard`, `ImageCacheCard`, `CacheManagementCard` and `ServerPortCard` in `frontend/settings/AdvancedSettings.jsx` use shared `RowGroup`, grouped fields, `GroupNote`, `FormSaveBar` and `Button`. `ImageCacheCard` uses the save bar for the staged preference and a separate confirmation for clearing. Web `mountSettingsView` and Expo `AdvancedSettingsSlot` consume the same presentation and retain the saved preference separately from effective caching. The Advanced server fallback remains until full page parity permits shell retirement. Web and iOS frames are recorded in the PR artifact; Android rendering remains unverified.

Native `AdvancedSettingsSlot` wraps shared `SettingsAdvancedView` / `AdvancedSettings` cards in the shared page-card variant; translated labels and parsed icons come from the existing account-scoped API. Checkbox selected state now exposes aria-checked. Browser: six cache confirmations opened/cancelled; invalid port rejected, original input restored; image caching enabled then disabled with hydrated web confirmation. No cache clear or port mutation executed. Browser Advanced island remains React-owned and surrounding server shell remains coexisting; retirement requires full page parity. iOS: Not verified. Android: Not verified. Native readiness: Primitives.

Status: `Legacy`

- `src/templates/users/about.html`
- `src/templates/users/advanced.html`
- `src/templates/users/components/server_port.html`
- `src/templates/users/components/update_banner.html`
- `src/templates/users/components/whats_new.html`

## MATCH-REVIEW

Status: `Legacy`

- `src/static/js/matchFixReview.js`
- `src/templates/integrations/match_fix.html`

## NETFLIX-REVIEW

Status: `Web Migrated`

- `frontend/ui/NetflixTriage.jsx`, `frontend/ui/netflixTriageModel.js` (shared review)
- `frontend/pages/mountNetflixReview.jsx` (web transport)
- `expo/app/screens/NetflixReviewScreen.jsx`, `expo/app/data/netflixTransportCore.js` (native)
- `src/templates/integrations/netflix_pending.html` (page title and mount point)
- `src/integrations/netflix_triage.py`, `src/integrations/netflix_labels.py`, `src/integrations/views.py`, `src/api/fork_views_netflix.py`
- `src/integrations/imports/netflix_export.py` (reading the file), `src/integrations/imports/netflix.py` (matching), `src/integrations/netflix_settle.py` (settling whole shows, suggestions), `src/integrations/tasks/_media_imports.py` (`retry_netflix_pending`)
- `src/users/views.py` (`rollback_import_run` Netflix branch)

## INTEGRATION-PANELS

Status: `Partial / coexisting` (library panel React-owned on the web; Seerr request dialog/status legacy)

- `frontend/ui/IntegrationPanels.jsx`
- `frontend/ui/mountIntegrationPanels.jsx`
- `src/templates/integrations/library_panel.html` (server fallback + props)
- `frontend/ui/mountRequestPanel.jsx` (web adapter for the shared `RequestPanel`, whose list is drawn by the collection rows; the expand arrow sits left of a row's button)
- `src/templates/integrations/plex_extras.html` (HTMX fragment: the public catalog "Plex" chip for the links menu)
- `src/integrations/plex_watchlist_push_views.py` (Plex watchlist payload and link fragment)

## LIVE-UPDATES

Status: `Partial / coexisting`.

- `frontend/ui/poller.mjs`
- `frontend/ui/usePoller.js`
- `frontend/ui/pollEnvironment.js`
- `frontend/ui/pollEnvironment.web.js`
- `frontend/ui/pollEnvironment.native.js`
- `frontend/ui/livePoll.web.js` (web-only: runs htmx requests for Django templates)
- `expo/app/data/libraryChanges.js`, `expo/app/data/libraryChangesCore.mjs` (native detail pages)

## DEVICE-CONNECT

Status: `Legacy`

- `src/templates/integrations/trakt_device_code.html`

## STREMIO

Status: `Legacy`

- `src/templates/integrations/stremio_configure.html`

## MIGRATION

Status: `Partial / coexisting`

PR #1878: the Track dialog adapter (`mountTrackForm.jsx`) posts its payload, mirrors the card's Alpine open flag when it has no legacy modal root, and `mediaCardForms.js` passes date shortcuts and runtime through to `TrackForm.jsx`; shared status options set `aria-checked`.

Manga volume progress (#1567): `src/app/forms.py` (`MangaForm`), `src/app/track_modal_views.py` (field order), `src/templates/app/components/detail_secondary_content.html` (volume line), `src/api/fork_views_detail.py` and `expo/app/data/detailTransportCore.js` / `expo/app/surfaces/detailActions.mjs` (native detail and tracking labels). Shared `TrackForm` is unchanged and renders the new server field; no new component or browser API was added.

Track dialog layout restore: `TrackForm.jsx`, `TrackFormTabs.jsx`, `SelectField.jsx`, `DateTimePicker.jsx`, `TagManagement.jsx` and `CollectionCopies.jsx` render the v26.10.29 layout (title bar, icon sidebar, two-column General grid, dropdown selects, date chips, Delete / Update footer) from the shared React form. Browser verified; iOS and Android not verified.

- `frontend/auth/AccountSecurity.jsx`
- `frontend/discover/DiscoverScreen.jsx`
- `frontend/discover/mountDiscover.jsx`
- `frontend/errors/ApiDocs.jsx`
- `frontend/errors/ErrorRecovery.jsx`
- `frontend/errors/mountErrorRecovery.jsx`
- `frontend/pages/AuthView.jsx`
- `frontend/pages/CalendarView.jsx`
- `frontend/pages/CollectionView.jsx`
- `frontend/pages/DiscoverView.jsx` (the whole page on web, iOS and Android; web text is translated by `page_props` in `src/app/discover_presentation.py`)
- `frontend/pages/useDiscoverPage.js` (its state on all three)
- `frontend/pages/ErrorsView.jsx`
- `frontend/pages/HistoryView.jsx`
- `frontend/pages/HomeView.jsx`
- `frontend/pages/LibraryPageView.jsx`
- `frontend/pages/ListDetailPageView.jsx`
- `frontend/pages/ListsPageView.jsx`
- `frontend/pages/AnimeSeasonsPageView.jsx`, `frontend/pages/useAnimeSeasonsPage.js` (the Anime Seasons page composition, its filter intents and native loading state)
- `frontend/pages/PageChrome.jsx`
- `frontend/pages/PeopleView.jsx`
- `frontend/pages/ProgressPageView.jsx`, `frontend/pages/useProgressPage.js` (the Progress page composition and its loading state)
- `frontend/pages/RatingsPageView.jsx`, `frontend/pages/useRatingsPage.js`, `frontend/pages/useRatingSession.js`, `frontend/pages/mountRatingsPage.jsx` (the Ratings page composition, its loading and filter state, the Rapid Rating queue and the web mount)
- `frontend/pages/ProvidersView.jsx`
- `frontend/pages/SearchPageView.jsx`
- `frontend/pages/SettingsAboutView.jsx`
- `frontend/pages/SettingsAccessView.jsx`
- `frontend/pages/SettingsAccountView.jsx`
- `frontend/pages/SettingsAdvancedView.jsx`
- `frontend/pages/SettingsAppearanceView.jsx`
- `frontend/pages/SettingsDataView.jsx`
- `frontend/pages/SettingsNavLink.jsx`
- `frontend/pages/SettingsNavLink.web.jsx`
- `frontend/pages/SettingsNotificationsView.jsx`
- `frontend/pages/SettingsPreferencesView.jsx`
- `frontend/pages/SettingsUsersView.jsx`
- `frontend/pages/SettingsView.jsx` (optional `navColumnStyle`; the web adapter passes a sticky, self-scrolling menu column for #1525; pinned only when the columns fit side by side, 672px and up; native unchanged; browser verified, iOS/Android unverified)
- `frontend/pages/StatisticsView.jsx`
- `frontend/pages/TagsPageView.jsx`
- `frontend/pages/UtilitiesView.jsx` (native About > Open Utilities > Copy Server URL exercised in Expo; exact connected address copied and prior clipboard restored. WEB About static-cache utilities have a different platform scope; Partial browser parity, iOS/Android unverified.)
- `frontend/pages/registry.js` (page registry; `netflixReview`: shared `NetflixTriage` on web and native)
- `frontend/providers/AccountSettings.jsx`
- `frontend/providers/ProviderContext.jsx`
- `frontend/providers/ProviderSettingsView.jsx`
- `frontend/providers/mountDirectory.jsx`
- `frontend/providers/mountFileImport.jsx`
- `frontend/providers/mountSettingsForm.jsx`
- `frontend/settings/AboutController.jsx`
- `frontend/settings/AccessSettings.jsx`
- `frontend/settings/AdvancedSettings.jsx`
- `frontend/settings/AppearanceEditor.jsx`
- `frontend/settings/Chip.web.jsx`
- `frontend/settings/ConfirmDialog.jsx`
- `frontend/settings/AccessController.jsx`
- `frontend/settings/settingsTransportCore.js`
- `frontend/settings/ExportsController.jsx`
- `frontend/settings/MaintenanceController.jsx`
- `frontend/settings/useCardStatus.js`
- `frontend/settings/webSettingsPages.web.jsx`
- `frontend/settings/DataSettings.jsx`
- `frontend/settings/NotificationSettings.jsx`
- `frontend/settings/island-reveal.css` (the sidebar root is excluded from the hide rule; see the Shell navigation entry in the component register)
- `frontend/settings/mountAbout.jsx`
- `frontend/settings/mountAdvanced.jsx`
- `frontend/settings/mountBackupStatus.jsx`
- `frontend/settings/mountSettingsView.jsx` (passes the web-only sticky menu style with a 32px bottom gap, #1525)
- `frontend/ui/ArtworkImage.jsx`
- `frontend/ui/ArtworkImage.native.jsx`
- `frontend/ui/ArtworkImage.web.jsx`
- `frontend/ui/Badge.jsx`
- `frontend/ui/BadgeTheme.web.jsx`
- `frontend/ui/BulkActionBar.native.jsx`
- `frontend/ui/BulkActionBar.web.jsx`
- `frontend/ui/BulkEpisodeForm.jsx`
- `frontend/ui/BulkJobDock.native.jsx`
- `frontend/ui/BulkJobDock.web.jsx`
- `frontend/ui/CacheStatusCard.jsx`
- `frontend/ui/CalendarLinks.jsx`
- `frontend/ui/CollectionBrowser.jsx`
- `frontend/ui/CollectionCopies.jsx`
- `frontend/ui/VolumeCopies.jsx`
- `frontend/ui/CollectionCustomFields.jsx`
- `frontend/ui/ColumnMenu.jsx`
- `frontend/ui/CopyBlock.jsx`
- `frontend/ui/CopyField.jsx`
- `frontend/ui/DateTimePicker.jsx`
- `frontend/ui/DetailChildrenTheme.web.jsx`
- `frontend/ui/DetailCompositionTheme.native.jsx`
- `frontend/ui/DetailCompositionTheme.web.jsx`
- `frontend/ui/DetailRelatedTheme.native.jsx`
- `frontend/ui/DetailRelatedTheme.web.jsx`
- `frontend/ui/DeviceApproval.jsx`
- `frontend/ui/DeviceConnect.jsx`
- `frontend/ui/FormSaveBar.jsx`
- `frontend/ui/GlobalSearch.web.jsx`
- `frontend/ui/ActivityTimeline.jsx`, `frontend/ui/mountWatchEvidence.js` (the Activity history sheet)
- `frontend/ui/HistoryFeed.jsx`
- `frontend/ui/HistoryFeed.native.jsx`
- `frontend/ui/HistoryFeed.web.jsx`
- `frontend/ui/HomeShelves.jsx` (shared browser and native Home shelf rows; compact phone cards are 110 pt wide)
- `frontend/ui/IconRenderer.native.jsx`
- `frontend/ui/IconRenderer.web.jsx`
- `frontend/ui/InstallPromptCard.jsx`
- `frontend/ui/ListCard.jsx`
- `frontend/ui/ListFormView.jsx`
- `frontend/ui/ListHeader.jsx`
- `frontend/ui/ListMembership.jsx`
- `frontend/ui/ListRecommendationsView.jsx`
- `frontend/ui/ListResults.jsx`
- `frontend/ui/ListSearchView.jsx`
- `frontend/ui/ListsForm.native.jsx`
- `frontend/ui/ListsForm.web.jsx`
- `frontend/ui/MarkdownNotes.jsx` (shared editor, including the Expo detail notes sheet and tracking forms)
- `frontend/ui/MarkdownPreview.native.jsx` (native link opening and failure feedback)
- `frontend/ui/MarkdownPreview.jsx` (native preview rendering and accessible links)
- `frontend/ui/MarkdownPreview.web.jsx`
- `frontend/ui/MediaCard.native.jsx`
- `frontend/ui/MediaCardActionHost.jsx`
- `frontend/ui/MediaCardActions.jsx`
- `frontend/ui/MediaCardFormControls.jsx`
- `frontend/ui/ModalHost.native.jsx`
- `frontend/ui/PageSlot.web.jsx`
- `frontend/ui/PageBack.jsx` (`SHELL`): Back for a step inside a page, and `ShellBackContext`, which the native shell in `expo/app/surfaces/NativeShell.ios.jsx` and `ShellSlot.jsx` provides. `RatingSession` draws the control; `MusicScreen` claims Back for album and track steps while retaining the hero links, or draws the control for standalone tracks. Both consumers are React-owned. The React-owned `expo/App.js` asks the mounted step first, then pops the screen or restores the previous tab. Android gets the gesture back only when all three are empty.
- `frontend/ui/ParentPicker.jsx`
- `frontend/ui/ParentPicker.web.jsx`
- `frontend/ui/People.jsx`
- `frontend/ui/PreferencesForm.jsx`
- `frontend/ui/ProgressBar.jsx`
- `frontend/ui/ProgressBreakdown.jsx`
- `frontend/ui/ProgressBreakdownTheme.web.jsx`
- `frontend/ui/ProgressCard.jsx`
- `frontend/ui/ProgressCard.native.jsx`
- `frontend/ui/ProgressCard.web.jsx`
- `frontend/ui/ProgressChanger.jsx`
- `frontend/ui/ProgressChangerTheme.web.jsx`
- `frontend/ui/ProgressDetailTheme.web.jsx`
- `frontend/ui/ProgressDialog.jsx`
- `frontend/ui/ProgressShowCard.jsx`
- `frontend/ui/Rail.jsx` (shared horizontal rail; Statistics uses zero end padding to align two cards with its content edges)
- `frontend/ui/Rail.web.jsx` (also warms posters ahead of the scroll once the screen's own have loaded)
- `frontend/ui/FavoriteButton.jsx` (the labelled Favorite row in the rating popup, plus `favoriteAction()` and `favoriteColor()` used by the person page quick row and the native media quick row)
- `frontend/ui/personTagsCore.js` (person tag store)
- `frontend/ui/usePersonTags.js` (its hook)
- `expo/app/screens/TagPeopleScreen.jsx` (people for a tag)
- `src/templates/app/tag_people.html` (web fallback)
- `frontend/ui/RatingChip.jsx` (shared score chip and popup; the popup is a `DropdownMenu` with the stars and a labelled Favorite row through `favorited`/`onFavoriteToggle`)
- `frontend/ui/NumberPickerRow.jsx` (shared numeric rows and vertical field steppers in tracking and manual entry)
- `frontend/ui/mountCreateEntryScore.jsx` (manual entry web form adapter; server-rendered input remains as fallback)
- `frontend/ui/inlineNumbers.js`
- `frontend/ui/inlineNumbers.native.js`
- `frontend/ui/inlineNumbers.web.js`
- `frontend/ui/RatingComparison.jsx`: the fully React-owned Compare question, answers, result and confidence readout. The question is centered across the two poster answers, the poster facts use the shared `MediaCard` subtitle, and the secondary buttons use the same measured widths. `ProgressBar` renders confidence in the web and Expo rating sessions.
- `frontend/ui/RatingCriteriaSheet.jsx`
- `frontend/ui/RatingScaleEditor.jsx`
- `frontend/pages/useRatingSettings.js` (the Ratings gear menu: Stars, Decimals and custom scales, web and native)
- `frontend/ui/ratingPrecision.js`, `frontend/ui/ratingPrecision.native.js` and `frontend/ui/ratingPrecision.web.js` (whole or decimal stars); `expo/app/data/useRatingPrecisionSync.js` loads it at app start
- `frontend/ui/RatingSheet.jsx` provides the shared React sheet frame for Rating Scale and Rating Criteria. Statistics Preferences uses its content-fitting mode on the PWA.
- `frontend/ui/ratingScaleModel.js`
- `frontend/ui/ratingSessionModel.js`: scale conversion, drafts, number keys and paging for Rapid Rating, and the comparison rules: what to ask next, how confident the answers are, and the rating they point to.
- `frontend/ui/RatingSession.jsx`: one title at a time. Its Back is `PageBack`; the place in the queue sits beside Rate and Compare. The fully React-owned Rate and Compare modes share a score and action section and a nearby ratings rail. At wide content widths, the active comparison's padded `GroupSurface` spans the poster and answer rows and holds both the score controls and the nearby ratings rail. The rail uses the shared `MediaCard.jsx` and `MediaCard.web.jsx` with embedded artwork presentation. Rate places its nearby ratings rail below the score group. On narrow panes, the controls follow the artwork in reading order. The web mount and Expo Ratings screen use the same composition; there are no legacy consumers.
- `expo/app/screens/RatingsScreen.jsx`: the React-owned Expo entry point uses the native `Screen` for session spacing. The Duo's floating search has a smaller content inset to keep the session tabs close to it.
- `frontend/ui/RatingSpread.jsx`: one Agreement chart. It uses Statistics' `TrendBars`, whose bars take an optional `behind` value drawn as a faded bar of the same size behind it. `shares` draws each side as a share of its own titles, for All finished.
- `frontend/ui/RatingStarIcon.native.jsx`
- `frontend/ui/RatingStarIcon.web.jsx`
- `frontend/ui/RefreshNotice.jsx`
- `frontend/ui/ReleaseCalendar.jsx` (calendar filter/menu dialogs: uniform floating corners; compact bottom-sheet corners preserved)
- `frontend/ui/Reveal.jsx`
- `frontend/ui/Reveal.native.jsx`
- `frontend/ui/Reveal.web.jsx`
- Sidebar's web Reveal clips a transform-animated panel, while its native counterpart keeps the measured-height animation. The web clip is `visibility: hidden` while closed so the panel's load-time measurement records no layout shift (web-only; `frontend/ui/sidebar.css`). The shared Sidebar and its web and Expo consumers retain their existing ownership and fallback retirement conditions; browser regression and native runtime evidence are recorded separately in the component register.
- `frontend/ui/SearchResultCard.jsx`
- `frontend/ui/SearchResultCard.native.jsx`
- `frontend/ui/SearchResultCard.web.jsx`
- `frontend/ui/SearchResults.jsx`
- `expo/app/data/useMobileGridLayout.js`
- `frontend/ui/SearchResults.web.jsx`
- `frontend/ui/searchFilters.js`
- `frontend/ui/searchRows.js`
- `frontend/ui/alpineScope.web.js` (mirrors the page's Alpine scope for `mountFilterBar`, `mountMediaCard` and `MediaCard.web`; waits for Alpine when an island draws first)
- `frontend/ui/shelfWidth.web.js`
- `frontend/ui/keyboardOverlap.web.js`
- `expo/app/data/useKeyboardOverlap.js`
- `expo/app/surfaces/WindowedRail.jsx`
- `frontend/ui/SelectField.jsx`
- `frontend/ui/SetupGuide.jsx`
- `frontend/ui/Shell.jsx`
- `frontend/ui/SmartRules.jsx`
- `frontend/ui/StatisticsRankings.jsx`
- `frontend/ui/statisticsInterestRows.js`
  - Interest merging for Top Interests, shared by the PWA island and the Expo Statistics screen: studios whose unrounded duration and full contributing-title set match collapse into one row before the top-twenty slice.
- `frontend/ui/statisticsHighlightScope.js`
- `frontend/ui/Spinner.jsx`
- `frontend/ui/Spinner.web.jsx` (web: the same ring turned by CSS)
- `frontend/ui/Spinner.native.jsx` (iOS and Android: the shared ring)
- `frontend/ui/SpinnerTheme.web.jsx`
- `frontend/ui/StatisticsActivity.jsx` (the activity row below Your Media Story on web and Expo: Activity Trends and Activity Overview, using the shared section heading and dropdown)
- `frontend/ui/statisticsActivityData.js` (its data shaping: media-type combining, trend takeaways, daily-hour grouping, calendar captions)
- `frontend/ui/StatisticsCharts.jsx`
  - Shared Statistics bar charts size their vertical axis to its labels and bound the number of scale ticks for large totals; bars narrow with their slot so neighbours never overlap. Web islands and Expo `StatisticsView` consume the same presentation; the web Chart.js fallback remains until the fallback retirement conditions in the component register are met.
- `frontend/ui/StatisticsSections.jsx`
- `frontend/ui/StatisticsSummary.jsx`
- `frontend/ui/StremioConfigurator.jsx`
- `frontend/ui/TagManagement.jsx`
- `frontend/ui/tagTypes.js`
- `frontend/ui/TextField.jsx`
- `frontend/ui/TierBoard.jsx`
- `frontend/ui/ToggleChip.jsx`
- `frontend/ui/ViewToggle.jsx` (each wide-screen icon passes its name as `IconButton` `hint`, shown on mouse hover)
- `frontend/ui/TrackDialog.jsx`
- `frontend/ui/TrackForm.jsx`
- 2026-11-26 Track form score in tenths: `frontend/ui/TrackForm.jsx` (`ScoreRow`), `frontend/ui/mediaCardForms.js` (`scoreInputToStored`). 2026-12-12 (#2233): the non-grouped `NumberStepper` in the same file requests the decimal pad for fractional steps, and the coexisting `src/templates/app/create_entry.html` score input takes `step="0.1"`/`inputmode="decimal"`; consumers unchanged (Expo library table quick-track, desktop web form, manual create-entry page).
- `frontend/ui/TrackFormTabs.jsx`
- `frontend/ui/TrackTabsGrouped.jsx`
- `frontend/ui/TrackDateRow.jsx`
- `frontend/ui/dateRowLayout.js`
- `frontend/ui/TrackCalendar.jsx`
- `frontend/ui/trackDatePanels.jsx`
- `frontend/ui/groupedVariant.android.js`
- `frontend/ui/groupedVariant.ios.js`
- `frontend/ui/groupedVariant.js`
- `frontend/ui/groupedVariant.web.js`
- `frontend/ui/textRoles.android.js`
- `frontend/ui/textRoles.ios.js`
- `frontend/ui/textRoles.js`
- `frontend/ui/textRoles.web.js`
- `frontend/ui/separatorColor.js`
- `frontend/ui/separatorColor.web.js`
- `frontend/ui/separatorColor.native.js`
- `frontend/ui/fieldLocks.js`
- `frontend/ui/trackDuration.js`
- `frontend/ui/barcodeEntry.native.js`
- `frontend/ui/barcodeEntry.web.js`
- `frontend/ui/clipboard.js`
- `frontend/ui/clipboard.native.js`
- `frontend/ui/clipboard.web.js`
- `frontend/ui/controls/ActivityList.jsx`
- `frontend/ui/controls/Catalog.jsx`
- `frontend/ui/controls/ComboField.jsx`
- `frontend/ui/controls/Dialog.jsx`
- `frontend/ui/controls/FeatureList.jsx`
- `frontend/ui/controls/FilePicker.jsx`
- `frontend/ui/controls/FilePicker.native.jsx`
- `frontend/ui/controls/FilePicker.web.jsx`
- `frontend/ui/controls/Form.jsx`
- `frontend/ui/controls/Menu.jsx`
- `frontend/ui/controls/Navigation.jsx` (shared Tabs explicitly exposes aria-selected; native Activity supplies a named tabpanel. Empty tabs compared on both browser surfaces; semantics recheck pending, iOS/Android unverified)
- `frontend/ui/controls/Tooltip.jsx` (info icon size from `infoIconSize` in `frontend/ui/infoIconSize.js`; used by `Rail`, `SetupGuide`, `ImportSettings`, `StatisticsSummary` and the Steam import field)
- `frontend/ui/controls/inlineTrigger.js` (how the Tooltip trigger sits inside a line of text; #1779)
- `frontend/ui/controls/inlineTrigger.native.js`
- `frontend/ui/controls/inlineTrigger.web.js`
- `frontend/ui/infoIconSize.js`
- `frontend/ui/dateTime.js`
- `frontend/ui/installPrompt.native.js`
- `frontend/ui/installPrompt.web.js`
- `frontend/ui/markdown.js`
- `frontend/ui/mediaCardForms.js`
- `frontend/ui/mountBulkEpisodeForm.jsx`
- `frontend/ui/mountCheckInState.jsx`
- `frontend/ui/mountCollectionBrowser.jsx`
- `frontend/ui/mountCollectionCopyFields.jsx`
- `frontend/ui/mountDetailSidebarCard.jsx`
- `frontend/ui/mountCollectionFields.jsx`
- `frontend/ui/mountCopyField.jsx`
- `frontend/ui/mountDateTimePicker.jsx`
- `frontend/ui/mountDetailChildren.jsx`
- `frontend/ui/mountDetailComposition.jsx`
- `frontend/ui/mountDetailRelated.jsx`
- `frontend/ui/mountDeviceApproval.jsx`
- `frontend/ui/mountDeviceConnect.jsx`
- `src/templates/app/components/view_toggle.html` (island host for the shared `ViewToggle` on manual lists, smart lists and Collection; plain layout links are the fallback)
- `src/templates/app/components/filter_bar.html` (island host for the toolbar's Filters, Status and Sort dropdowns; props from `src/app/filter_bar.py`)
- `frontend/ui/mountSettingsMenu.jsx`
- `frontend/ui/mountHistoryFeed.jsx`
- `frontend/ui/mountHome.jsx`
- `frontend/ui/mountLibraryPage.jsx`
- `frontend/ui/mountListDetailPage.jsx`
- `frontend/ui/mountListsPage.jsx`
- `frontend/ui/mountMarkdownIslands.jsx`
- `frontend/ui/mountMediaTable.jsx`
- `frontend/ui/mountParentPicker.jsx`
- `frontend/pages/mountAnimeSeasonsPage.jsx`
- `frontend/ui/mountPeople.jsx`
- `frontend/ui/mountProgressBreakdown.jsx`
- `frontend/ui/mountProgressChanger.jsx`
- `frontend/ui/mountProgressDetail.jsx`
- `frontend/ui/mountProgressPage.jsx`
- `frontend/ui/mountRails.jsx`
- `frontend/ui/mountRatingChip.jsx` (also mounts the shared `ScoreChip` from `DetailPage.jsx` for web source scores)
- `frontend/ui/mountReleaseCalendar.jsx`
- `frontend/ui/mountSearchResults.jsx`
- `frontend/ui/mountShell.jsx`
- `frontend/ui/mountStatisticsSections.jsx`
- `frontend/ui/mountStatisticsSummary.jsx`
- `frontend/ui/mountStremioConfig.jsx`
- `frontend/ui/mountTags.jsx`
- `frontend/ui/mountTrackForm.jsx`
- `frontend/ui/people-parity.css`
- `frontend/ui/serviceWorkerStatus.native.js`
- `frontend/ui/serviceWorkerStatus.web.js`
- `frontend/ui/statistics-fallback.css`
- `frontend/ui/useDeferredYoutubeWatch.js`
- `frontend/users/UsersManagement.jsx`
- `src/static/js/searchParentFallback.js`
- `src/templates/app/components/date_time_picker_legacy.html`
- `src/templates/app/components/date_time_picker_react.html`
- `src/templates/app/components/detail_composition.html`
- `src/templates/app/components/detail_related.html`
- `src/templates/app/components/edition_picker.html`
- `src/templates/app/components/people_hero.html`
- `src/templates/app/components/people_island.html`
- `src/templates/app/components/rating_chip.html`
- `src/templates/users/components/progress_changer.html`
- `src/templates/users/manage_users.html`

## PAGE
- `PageHeading` optional title/count styles are passed through native `LibraryPageView`; other consumers retain defaults. Status `Partial / coexisting`, readiness `Primitives`; final library browser spacing check and iOS/Android runtime verification remain outstanding. Server headings retire with their owning page migrations.

Status: `Partial / coexisting`

## SET-USERS

UsersSlot supplies UsersManagement with its credential-management capability. Bearer list/filter/delete behavior remains subject to server permissions; creation, privilege mutation and password reset display password-session guidance. Shared session/web defaults and existing fallback retirement conditions remain. Server-rendering checks cover these states; browser appearance and actual iOS/Android runtime for this revision are not verified.

Native `UsersSlot` omits the duplicate heading; shared `UsersManagement` uses the native page variant and shared chevron icons. Shared `TextField` / `SelectField` use the supplied field-border token. Browser: empty Create user rejected; current-account password dialog opened without entering a credential and cancelled. Existing credentials/roles unchanged. Browser adapter and remaining server fallback remain until full visual/control parity. iOS: Not verified. Android: Not verified. Native readiness: Primitives.

Status: `Partial / coexisting`

## BULK_ACTIONS

Status: `Partial / coexisting`

## CONTROL-KIT

`frontend/ui/controls/FeatureList.jsx` owns the contribution rows in `ProviderMetadataView`, mounted by the browser provider adapter and Expo's provider-detail screen. The same list roles serve all three platforms. Chrome verified the Audiobookshelf contribution list and its static items. iOS and Android each displayed the TheTVDB contributions. The Django provider page retains a pre-mount fallback.

Status: `Partial / coexisting`

- Collection detail Summary, GroupSurface, CollectionEpisodeList, CollectionEpisodeToggle, CollectionShowMore and GroupHeading: shared props-only `CollectionContextCard` in `CollectionCopyDialog`, used by the Expo detail sheet and the web Collection dialog through a browser adapter. Status: partial/coexisting; web retains its server-owned editing controls inside the shared group; the native Collection screen and detail sheet use the same group for copies; detail shows season audit rows and read-only episode disclosures including missing locally known episodes; web and Expo initially show five collection rows with the shared show-more control; the web footer compensates for its server-rendered final row’s different margin and keeps the collapsed and expanded spacing consistent, with a consistent divider position and season edits and removal through the collection API. Resolution breakdown, completion and the Missing row use episode coverage; the latest copy determines each episode’s resolution, and specials are excluded from show totals. A secondary disclosure groups copies by season and episode with titles and comma-separated resolutions, initially limiting the list to five rows when an item has multiple copies. PWA: earlier Summary inspected on a physical Duo; grouped entry card and edit interactions not runtime verified. Desktop browser: not verified. iOS: grouped entries, expanded episodes including a Missing row, and 68-of-69 summary inspected on a physical Duo; save and remove not runtime verified. Android: not verified.

- `frontend/ui/sectionSpacing.js`: `sectionSpacing` shares Home shelf and Collection section gaps across viewport sizes. Web, iOS and Android: pure shared layout rule; runtime verification follows its consumers.

DropdownMenu → DropdownMenuContent owns keyboard-driven layout inside the modal host, including an explicit iOS height animation on the Duo rail; Android applies the settled keyboard size; its existing web and native consumers and retirement conditions are unchanged. The user accepted the quartic animation on a physical iOS Duo; browser and Android animation remain unverified.

- Episode label formatting: `ProgressBreakdown` serves the web progress mount and Expo `ProgressDialog`; history, media cards, and tracking dialogs receive their labels from their existing server adapters. Shared presentation remains React-owned, with existing legacy web history consumers coexisting; retirement conditions are unchanged. EpisodeOrdering uses shared React presentation on web with a coexisting server fallback; native metadata review remains unported. Retirement of the fallback requires preserving its no-JavaScript behavior. Browser, iOS, and Android verification are recorded separately in the component register.

- Calculated play duration flows through the existing History, Statistics, and Detail adapters to their shared presentation and coexisting web fallbacks. Shared `StatisticsCharts` keeps its responsive hook in every loading state; the native Detail adapter resolves structured History items lacking web URLs. Component ownership and retirement conditions remain unchanged; platform evidence is recorded in the component register.

- 2026-11-18 card polish: `frontend/ui/MediaCard.web.jsx`, `frontend/ui/MediaCard.jsx` (progress bar height), `expo/app/screens/LibraryScreen.jsx` (auto-load, button only for table, grouped grids and errors), `src/app/media_card_model.py` (Next Episode wording), `src/static/css/input.css`.
- MEDIA-CARD adapters and menu: `frontend/ui/cardModels.js`, `frontend/ui/cardMenu.js`, `frontend/ui/cardMenuHost.js`, `expo/app/surfaces/cardMenuInstall.js`.

- Track dialog phone tabs (2026-12-24): below 640 px the `TrackFormTabs.jsx` tab strip scrolls sideways so icons keep their size; the wide rail is unchanged.
- Track dialog short-window fix (issue #2134): `TrackForm.jsx` caps the sidebar shell height to `min(92% of the window, window - 4rem)` and `TrackFormTabs.jsx` caps the 576 px General-pane floor to the space under the header, so the footer is never clipped.
- 2026-11-23 provider header tags: `frontend/providers/ProviderPageView.jsx` clips its hidden measuring row so the `+N` tag chip cannot widen the page; fit logic stays in `frontend/providers/mediaTagFit.js`.
- 2026-11-23 `frontend/providers/provider-page.css`: fallback media tags are one clipped line.
- 2026-11-23 provider logos: `frontend/providers/ProviderPageView.jsx` and `frontend/ui/controls/Catalog.jsx` use `frontend/ui/ProviderLogo` (SVG-capable on native); `expo/app/data/providersTransportCore.js` makes logo paths absolute.
- 2026-11-23 `frontend/ui/TrackDateRow.jsx`: Clear button in the open date panel; `expo/app/surfaces/MediaCardSlot.jsx`: tabs effect moved below the `status` state.


Track modal on web (2026-11-24): `TrackForm` takes `groupedContent`, which under 1024 px (phones and an open iPhone Duo; desktop is unchanged) uses the Expo grouped rows (Details and Dates groups, date rows with calendar and editable time wheels, Presets) and `TrackTabsGrouped` tab bodies (Discover, Status history) inside the web tab navigation and footer; `trackDatePanels.jsx` (`TrackTimeSteppers`) is the shared time panel for web and Android. Web runtime verified (375 px phone; desktop confirmed unchanged); iOS unchanged; Android not verified. Left server-rendered or on the existing tag dialog: Metadata, Collection, Episode plays (richer than the Expo bodies) and Tags (tag deletion has no grouped equivalent yet).

Track modal follow-up (2026-11-24): Score uses the Status picker, rows follow Expo's order, date rows clear with an X button, `MarkdownNotes` has a `grouped` design (Write/Preview and tools on one row, borderless text area in a card, hint behind an info icon), and the grouped form takes Expo's Delete row and Cancel / Update footer used by the grouped Track form, and Expo's `trackFields` offers Source for every type that accepts it.

- `--card-cap` phone breakpoint (#2214): `src/static/css/input.css`; cap applies 481-600px (unfolded Duo), cards fill up to 480px. `DetailRelated` no longer mirrors it: it is a rail per category (#2335) at the shelf step.
- 2026-11-29 WeTrakr account import (#1292): on the Import tab `frontend/pages/ProviderDetailView.jsx` shows the WeTrakr account form (provider form `wetrakr_import`) and, when not connected, a "Connect first" card from `accountImportAction` (`expo/app/data/providersTransportCore.js`), both above the file upload. Web keeps the server template (`provider_import.html`) with the settings-form island. Browser: checked. iOS: checked in the simulator (Expo Go). Android: not verified.

- 2026-11-29 provider import sources (#1292): a provider with more than one way to import (WeTrakr, Hardcover, Trakt, Jellyfin) shows one card with a `Source` dropdown (`frontend/providers/ProviderFileImportView.jsx`, model built by `users.provider_ui`); AniList (`ImportSettings.jsx`) uses the same dropdown instead of its toggle. Frequency, time and mode come only from the import preferences card, including `ProviderImportPanel.jsx`. Server fallback: `import_sources_fallback.html`. This replaces the earlier WeTrakr-only layout. Browser: default state seen for WeTrakr only; switching sources and iOS not yet checked. Android: not verified.

- 2026-11-30 AniList source labels (`ImportSettings.jsx`, `ProviderSettingsView.jsx`): the Source options read "Public profile" and "Private profile", as on Trakt. Browser: settings-card tests pass. iOS and Android: not verified.

- 2026-11-30 native import card: with a `Source` dropdown the Expo Import tab draws the "Import options" card above the schedules (`ProviderDetailView.jsx`), matching the web. iOS: account and export-file sources checked for WeTrakr in the simulator. Android: not verified.

- 2026-11-30 AniList and Jellyfin on the shared import layout (#1292): both draw `Import preferences` beside the Source card like the other providers. AniList's own `ImportSettings` composition is removed (`ImportSettings.jsx` keeps `ImportPreferencesCard`); Jellyfin's automatic-pull toggle is now the `Import Frequency` choice on a per-connection preferences card (`hideTime`, `note`, connection save in `mountImportPreferences.jsx`/`transport.web.js` and `ProviderDetailView.jsx`).

ListenBrainz account: `src/users/provider_views.py`, `provider_payload.py` and `provider_forms.py` feed the shared
`ProviderDetailView` on web and Expo; `src/integrations/tasks/_listenbrainz.py` reads the account.

ListenBrainz import: `src/users/provider_ui.py` (`FILE_IMPORTS["listenbrainz"]`) feeds the shared
`ProviderFileImportView` on web and Expo; `src/integrations/imports/listenbrainz.py` reads the upload
and records plays through `src/integrations/webhooks/listenbrainz.py`.

Letterboxd import (#2448): `src/users/provider_ui.py` (`FILE_IMPORTS["letterboxd"]`) feeds the shared
`ProviderFileImportView` on web and Expo with no new component; the server fallback is the
`letterboxd` block in `provider_import.html` (provider Import tab island, plus the legacy modal).
The upload (export `.zip` or loose CSVs) posts to `integrations.views.import_letterboxd`; Expo posts
one file to `api_provider_file_import`. Verification: web Runtime (Chromium, desktop/phone,
light/dark); Android Runtime (Expo Go on the API 35 emulator driven to Providers → Letterboxd →
Import, frame inspected); iOS Unverified (the app launched on an iPhone 16 Pro simulator to the
login screen, but Maestro needs Java 17+ and only Java 8 is installed here, and idb is absent, so
the login could not be driven; the same shared component and API served Android).

Tautulli (issue #1449, 2026-11-30): `src/users/provider_forms.tautulli_forms`, `provider_guides._tautulli_guide`
and `provider_views.ACCOUNT_CONNECTIONS["tautulli"]` feed the shared settings components on web and Expo;
`src/integrations/tautulli_views.py` handles the posts and `src/static/img/tautulli-logo.svg` is its icon.
Web: browser checked. iOS and Android: not verified.
Its Import tab is `provider_ui._tautulli_sources` on the shared Source card. Guide actions are forms; web and Expo post the form named by
the action key (`ProviderDetailView.jsx`).

BookOrbit: `src/users/provider_views.py` (`ACCOUNT_CONNECTIONS`, `CONNECTION_HELP`, account import action) feeds the shared
connection and import cards; `src/integrations/imports/bookorbit.py` runs the read-only sync.
Vestigo (2026-12-18): `src/users/provider_views.py` (`ACCOUNT_CONNECTIONS`, `CONNECTION_HELP`) and
`src/users/provider_payload.py` (`SYNC_NOW`, `SYNC_COPY`) feed the shared provider page; `src/integrations/imports/vestigo.py` runs the read-only sync and
`src/static/img/vestigo-logo.svg` is its icon.
RomM (issue #2219, 2026-12-29): the same files as Vestigo feed the shared provider page;
`src/integrations/imports/romm.py` runs the read-only sync and `src/static/img/romm-logo.svg` is its icon.
TubeHaus (issue #2257, 2026-12-29): `src/users/provider_views.py` (`ACCOUNT_CONNECTIONS`, `CONNECTION_HELP`) and
`src/users/provider_payload.py` (`SYNC_NOW`, `SYNC_COPY`) feed the shared provider page;
`src/integrations/imports/tubehaus.py` runs the read-only sync and `src/static/img/tubehaus-logo.svg` is its icon.
YouTube history sync (issue #1553, 2026-11-30): `src/users/provider_forms.youtube_forms`,
`provider_ui._youtube_sources` and `provider_views.ACCOUNT_CONNECTIONS["youtube"]` feed the shared
settings components on web and Expo; `src/integrations/youtube_views.py` handles the posts.
`provider_guides._youtube_guide` supplies the signed-in guide-request steps to `SetupGuide`
through `ProviderSettingsView`. Web, iOS and Android
review frames cover the updated shared guide.
MangaBaka scheduled imports (issue #1635, 2026-12-01): `provider_views.ACCOUNT_CONNECTIONS["mangabaka"]`
feeds the shared connection card; `provider_ui._mangabaka_sources` and `provider_forms` (`mangabaka_import`)
feed the shared `ProviderFileImportView` on web and Expo; `integrations.views` (`mangabaka_connect`,
`mangabaka_disconnect`, `import_mangabaka`) handles the posts.
List order editing (issue #2280, 2026-12-07): `src/templates/lists/list_detail.html` and
`src/templates/lists/components/smart_rules_builder.html` wrap their toolbars in `filter_bar reorder=can_edit`;
`frontend/ui/mountFilterBar.jsx` reads and writes the page's `isOrderEditing`; `frontend/ui/FilterBar.jsx`
draws the actions. Sortable and the reorder endpoints stay in the list templates and `src/lists/views_add_reorder.py`.

- Record identity placement (2026-12-06): `floppy_identity_controls.html` and `media_metadata_panel.html` (web), `expo/app/surfaces/TrackIdentityFooter.jsx` (consumers `DetailFeatures.jsx` and `MediaCardSlot.jsx`), `floppyModel` in `expo/app/data/detailTransportCore.js` (consumers `DetailSlot.jsx` and `mediaCardTransport.js`), and the tab `footer` in `frontend/ui/TrackFormTabs.jsx` put `FloppyIdentityControls` in the Track dialog's Metadata tab. `DetailScreen.jsx` renders them on the page only for archived records.
- `frontend/ui/MetadataPanel.jsx` (Metadata tab cards, 2026-12-06; web adapter `mountMetadataSection` in `frontend/ui/mountMetadataReview.jsx`, props from `src/app/metadata_panel.py`, fallback `media_metadata_panel.html`). `DisclosureRow` and `GroupedTextRow` in `GroupedRows.jsx` are used by `FloppyIdentityControls` (`MetadataReview.jsx`) and `providers/MetadataFields.jsx`.
- Metadata editing in place (issue #1798): `src/app/custom_metadata.py` owns the editable specs (`editor_payload`), the changed-only routing in `save_metadata_form_for_viewer` (private overrides for video display fields, locked shared fields listed under `_locked_fields` in `manual_metadata`) and `build_provider_overlay_metadata`; `src/app/services/metadata_resolution.py` and `src/api/fork_views_detail.py` apply that overlay on provider displays (the API also prefers an issue's edited title in comic lists, as `src/app/media_details_views._enrich_comic_issues` does on web). Web surface: `src/app/track_modal_views.py` renders the form for owned titles on any provider into `media_metadata_panel.html`; `frontend/ui/MetadataPanel.jsx` draws the shared cards with `GroupNote` and `Explanation`. Expo surfaces: `expo/app/surfaces/mediaCardTransport.js` (`loadMetadataTab` editor fields, `saveItemMetadata`), `frontend/ui/TrackTabsGrouped.jsx` (grouped Metadata body, `useMetadataEditor`) and `frontend/ui/TrackFormTabs.jsx` (labels), forwarded by `TrackDialog.jsx`/`TrackForm.jsx`, hosted by `expo/app/surfaces/MediaCardSlot.jsx` and `expo/app/surfaces/DetailFeatures.jsx`. Status: partial/coexisting with the web server form; see the component register. Field locks: `FieldLock` in `frontend/ui/GroupedRows.jsx` and drafts in `frontend/ui/fieldLocks.js`, used only by `MetadataSection` (web) and `TrackTabsGrouped` (Expo); storage and refresh protection are `locked_fields`/`locked_columns` in `src/app/custom_metadata.py` and `Item._hold_locked_fields`. Where the Expo editor is shown, read-only rows and the artwork URL group that repeat an editable field are hidden.

## GROUPED-ROWS

Status: `Web Migrated`

- `frontend/ui/GroupedRows.jsx` owns the fully shared React rows and breakdown cards.
  The Game row uses its single-line value and icon hint for video attribution.
  `GroupNote` takes `flush` for a message on the page itself (NetflixTriage).
Consumers include CollectionCopies and mountCollectionCopyFields, CalendarLinks,
DetailPage, DetailSecondary, mountDetailSidebarCard, People, IntegrationPanels,
HistoryFeed, ListInformation, ListsFormView, MarkdownNotes, MetadataPanel,
MetadataReview, provider MetadataFields, NumberPickerRow, RatingCriteriaSheet,
RatingScaleEditor, StatisticsInsights, StatisticsPreferences, TrackDateRow,
TrackForm and TrackTabsGrouped. No transitional exports or legacy row consumers remain.
Copy-specific editing, season selection and ownership stay in CollectionCopies.
The Expo index routes the grouped fixture to `expo/app/routes/sheet-preview.jsx`.

Browser checks cover the Calendar page and grouped fixtures. iOS Duo and 16 Pro
and Android API 35 each rendered the Expo sheet previews. Other consumers retain
their own verification records.

### Discover list destinations (MEDIA-CARD)

`expo/app/screens/DiscoverScreen.jsx` uses `expo/app/surfaces/DiscoverSlot.jsx`
for editable-list loading, selection and saving. `expo/app/surfaces/DiscoverListPicker.jsx`
hosts `ListDestinationRows` from `frontend/ui/ListsFormView.jsx` in the adaptive
sheet. The old native modal is retired. The web `frontend/ui/ModalHost.web.jsx`
keeps the React membership editor. See the register for platform evidence.

## Native review frames

`expo/App.js` provides AppFrame to `expo/app/components/PreviewFrame.jsx` and the signed-in app. Library, list and sheet previews under `expo/app/routes/` reuse this React shell. Screen.ios owns scrolling gutters. Floating controls stay in the shell pane. See [shell previews](component-register.md#shell-previews) for scope and remaining standalone cases.

## Browse presentation

<`expo/app/components/AdaptivePresentationSheet.jsx` exports `renderBrowseSheet` and owns the editor toolbar contract: `cancelLabel`/`primaryAction` render as Cancel-leading/primary-trailing header actions (or Duo rail buttons via `SheetHost.ios`), `onRequestClose` is the single guarded dismissal path behind Cancel, close, rail close and host dismissal, and `dismissGuarded` gates native dismissal per platform host (`SheetHost.ios` interactive-dismissal disabled for the toolbar presentation, `SheetHost.android` gesture/Back/backdrop gating, `SheetHost.web` community-sheet pan-down gating). Lists and ListDetail screens pass it to ListFormView and ListInformation as applicable; ProgressScreen passes it through ProgressPageView and DetailFeatures supplies it to ProgressDialog; CollectionScreen supplies it to CollectionCopies, which adopts the same toolbar and dirty guard in its sheet path. GroupedRows owns grouped rows and switch help; `frontend/settings/Chip.jsx` supplies suggestion chips; `frontend/settings/ConfirmDialog.jsx` is the one confirmation presenter and renders through the platform `Modal` (`frontend/ui/Modal.jsx` variants), registering with `RailModalHost` inside sheets so it paints in the sheet canvas on Expo Web, iOS and Android. The fallback hosts are the shared `Dialog` for ListForm and ProgressDialog and `RatingSheet` for ListInformation; server list forms coexist as described in the [register](component-register.md#browse-dialogs-and-editors). `expo/app/routes/browse-preview.jsx` renders these states in PreviewFrame with public-URL, tags, members, rewatch and existing-copies fixtures. List Details places FloatingActionTrigger in the safe pane outside the scrolling body.

**Custom ratings** · DetailFeatures and MediaCardSlot pass `renderBrowseSheet` as `renderSheet` through TrackDialog and TrackForm; DetailFeatures also opens RatingCriteriaSheet directly, and RatingsScreen uses the same presenter for RatingScaleEditor with distinct save/delete `pendingAction`. `RatingSheet` turns that presenter call into the canonical editor toolbar and owns the bounded nested scroll; without a presenter (browser `mountRatingChip`/`mountRatingScaleEditor`) the editors fall back to the shared `Dialog`. Read-only panels (Statistics preferences/insights, List Information) keep the `RatingSheet` card host. Use `EXPO_PUBLIC_RATING_PREVIEW=criteria` or `scale` to inspect both editors in the shell.

## Mobile Grid consumers

`frontend/ui/shelfWidth.web.js` observes the body preference for mountCollectionBrowser and mountDiscover. Expo CollectionScreen, ListDetailScreen, DiscoverSlot and LibraryGrid read useMobileGridLayout from the account adapter. Pass it through CollectionView, ListResults and DiscoverView to React card layouts. `frontend/ui/mediaCardSizing.js` owns grid sizing. HomeShelves supplies shelf width and `frontend/ui/media-card.css` sizes desktop Collection columns. Browser Library and List Details retain the server wrappers described in the [register](component-register.md#choosing-a-card-layout).

**Browse grids** · LibraryGrid and MediaCardSlot (Expo Library), ListResults (Expo List Details) and CollectionBrowser (Collection and Discover) → mediaCardSizing.js. React owns the measured layout. Retain server grid CSS for Library and List Details until the server results are replaced. Chromium desktop and mobile fixtures checked separately from Expo Go shell captures on iPhone 16 Pro, Duo cover and Android API 35. Unfolded native rendering remains unverified.

## REVIEWS

Status: `Partial / coexisting`

- `frontend/ui/ReviewShareFields.jsx`
- `frontend/ui/Reviews.jsx`
- `frontend/ui/mountReviews.js`
- `frontend/ui/shareLink.native.js`
- `frontend/ui/shareLink.web.js`
- `frontend/ui/systemConfirm.js`
- `frontend/ui/systemConfirm.native.js`
- `frontend/ui/systemConfirm.web.js`
- `src/app/review_views.py`
- `src/app/services/reviews.py`
- PR #1725 provider surfaces: `frontend/providers/ProviderPageView.jsx` and `frontend/providers/provider-page.css` are layout only; section components under `frontend/providers/` and `frontend/ui/SetupGuide.jsx` own their surfaces; `frontend/ui/controls/Navigation.jsx` centres the current tab by index. Page colour for edge fades comes from `frontend/providers/mount.jsx` and `expo/app/screens/integrationPalette.js`.
- Providers grouped rows (2026-12-16): `frontend/providers/*View.jsx`, `AccountSettings.jsx`, `ConnectionSettings.jsx`, `ImportSettings.jsx`, `ProviderImportPanel.jsx`, `ProviderLinkCard.jsx`, `MetadataFields.jsx` and `frontend/pages/ProviderDetailView.jsx` draw their sections with `frontend/ui/GroupedRows.jsx`; the directory pin is `frontend/ui/IconButton.jsx`. `frontend/ui/SetupGuide.jsx` takes `grouped` from provider pages only. `src/templates/users/providers/overview_fallback.html` and `frontend/providers/provider-page.css` mirror the Overview list. Entry: component register, provider section.
- Providers review changes (2026-12-16): `frontend/providers/ProviderDirectoryView.jsx`,
  `ConnectionSettings.jsx`, `ProviderSettingsView.jsx`, `ProviderMetadataView.jsx`, `ProviderFileImportView.jsx`,
  `frontend/ui/GroupedRows.jsx` (`Explanation`), `frontend/ui/controls/Tooltip.jsx`,
  `frontend/pages/SettingsActivityView.jsx` and `expo/app/surfaces/ActivitySettingsSlot.jsx` (native rows for
  Connections and Matching review), `src/templates/users/providers.html` (matching fallback).

Up Next cards (Home episode feed) now open the queued episode's page on click and keep the original three hover/menu actions: the existing Track action edits the displayed episode (released episodes only), Lists stay on the series, and History filters to the episode like a standalone episode card. There is no separate "Open series details" or episode button; unreleased episodes keep the safe series Track action. The episode action carries its own `media` identity, and `expo/app/screens/HomeScreen.jsx` keeps it via `withActionIdentity` (`serverCardCore.js`) instead of overwriting every action with the series identity. Server model in `media_card_model.py`; shared `MediaCard`, `MediaCardActions`, the web adapter and Expo `cardMenu` consume the existing `link` and `track` action kinds, so no shared component changed and consumers and retirement conditions are unchanged. Browser: runtime, Chromium-based pane (three hover actions, card click to S01E01, Track modal for S01E01, and phone tap-reveal then episode navigation inspected). iOS: runtime, iPhone 16 simulator in Expo Go against a local server (long-press menu showed Mark Watched with no series Track action; tap reveal showed three actions; Mark Watched opened the episode Track sheet; Add watch completed S01E01; card tap opened the S01E01 detail page). Android: not run.

- `frontend/ui/statisticsDetail.web.js` (web-only fetch adapter for Statistics detail; consumer: `mountStatisticsSummary.jsx`)

Statistics first-load payload: `frontend/ui/mountStatisticsSummary.jsx` reads the page's `detailUrl` through `frontend/ui/statisticsDetail.web.js` (web-only fetch adapter) and merges answers with `frontend/ui/statisticsDeferred.mjs`; `StatisticsActivity.jsx` and `StatisticsRankings.jsx` call the optional loaders on the model (`requestDailyHours`, `requestInterestMode`). Heat maps arrive compact and are rebuilt by `expandHeatmap` in `statisticsActivityData.js`. See `docs/architecture/statistics-payload.md`.

Statistics streak rankings: `frontend/ui/StatisticsInsights.jsx` (`Streak`, `StreakDrilldown`) asks the model's `insights.requestStreakRankings` for a type's ranked rows when its drill-down opens and shows "Loading…" until they arrive. Web supplies the loader from `mountStatisticsSummary.jsx`; Expo from `expo/app/screens/StatisticsScreen.jsx` through `loadStreakRankings` in `expo/app/data/statisticsTransportCore.js`. Both merge with `mergeStreaks` in `statisticsDeferred.mjs`.

- 2026-12-21 `frontend/ui/MusicParts.jsx` `ArtistMoreMenu` (More actions menu holding Merge albums) and the grouped-row `AlbumMergePicker`; `expo/app/components/AdaptivePresentationSheet.jsx` header title alignment (#1714).
- `expo/app/components/AdaptivePresentationSheet.jsx`: editor toolbar line geometry fixed (44 pt line, 20 pt top inset, regular `Button` primary).
- `expo/app/components/AdaptivePresentationSheet.jsx`: Android editor layout (left title, footer text buttons).
- 2026-12-22 `frontend/ui/controls/Navigation.jsx` (`ScrollRow`, `Tabs`): a row appears already at its selected item; only choosing another item animates. `frontend/settings/mountSettingsView.jsx` keeps the scroll positions of the page content it moves into the settings frame.
- 2026-12-23 (#2468) `frontend/ui/sidebarWidth.mjs` (consumer `useSidebarEdge.web.js`), `frontend/ui/mountListActionsMenu.jsx` (web list menu rows), `frontend/ui/useSidebarEdge.web.js` (web-only; consumer `mountSidebar.jsx`), `frontend/ui/NumberPickerRow.jsx` and `IconButton.jsx` (hold to repeat), `frontend/ui/ArtworkPicker.jsx` (remove action; consumers: item covers, list covers), `expo/app/surfaces/CoverDialog.jsx` (Expo cover sheet; consumers `DetailFeatures.jsx`, `ListDetailScreen.jsx`), `frontend/ui/foldText.mjs` (accent and case folding for client filters).
- 2026-12-23 (#2468) `frontend/ui/ArtworkPicker.jsx` (`CoverEditor`; consumers `mountListActionsMenu.jsx`, `CoverDialog.jsx`), `frontend/ui/MediaCardFormControls.jsx` (`Toast`; consumers `DiscoverScreen.jsx`, `ListDetailScreen.jsx`), `frontend/ui/mountListActionsMenu.jsx` (`list_form.html`), `frontend/ui/mountListItemPreview.jsx` (`add_item_preview_modal.html`, `recommend_preview_modal.html`), `expo/app/surfaces/ListMenu.jsx` and `expo/app/surfaces/ListMenu.ios.jsx` (consumer `ListDetailScreen.jsx`), `src/lists/editor.py` (props for the web windows).
- 2026-12-23, Pocket Casts listening sittings (#2519): no component changed. History rows use the existing time-range line, and the provider copy now says listening is checked every 15 minutes (`users/provider_ui.py` view model for the shared provider page; `users/components/provider_import.html` server fallback, text only). Web and Expo read the same data; no carve-out. Follow-up: the History grid merges an episode's sittings for a day into one card (server projection), and History List rows (web `_history_feed_entry`, Expo `HistoryScreen` and `historyTransportCore`) show each sitting's time range and minutes (`HistoryRow` lets a podcast date line wrap to two lines, on web and Expo). Grid cards for sittings count "N sessions" (web card model and `history_card.html`, Expo captions); "plays" stays for completions. Web checked in Chromium; iOS and Android not yet run.
- 2026-12-24 `frontend/settings/mountSettingsView.jsx` (every Settings page): the same adapter also brings a selected tab back into its row when the row scrolled while the frame was mounting (web only; browser verified, iOS and Android not affected and not checked).


## Toolbar system menu

- `expo/app/surfaces/SystemToolbarMenu.js`, `expo/app/surfaces/SystemToolbarMenu.ios.js` (the menu `FilterBar` toolbar triggers open on iOS; `frontend/ui/FilterBar.jsx` takes it from `SystemMenuContext`, provided in `expo/App.js`).

The Django detail page puts 24px below its Time card wrapper (#2600), so the
next section no longer touches it. Web only: the Expo screen already spaces its
sections. Verified on web at desktop and phone width.

`mountDetailSidebarCard.jsx` spaces its cards with a class (#2600): a card that
renders nothing takes no gap, and with the carousel Studios starts level with the
right column, as the server-rendered headings did.

## Mobile navigation window

Android `ShellSlot.jsx` mounts `Shell.jsx` → `MobileNav` → `NavigationModal`
in `Modal.jsx`. The native modal reserves the status bar. Web `mountShell.jsx`
uses the same drawer through `Modal.web.jsx`, which has no Android window flags. iOS
`ShellSlot.jsx` uses `NativeShell.ios.jsx` for its navigation rail and drawer.
The shared drawer remains React-owned with the existing web fallback.

- Tracking sheet height: `trackSnapPoints` in `expo/app/surfaces/TrackPresentation.jsx` supplies the detents to `AdaptivePresentationSheet` for `DetailFeatures` (through `TrackPresentation`), `MediaCardSlot` (tracking only; Lists keeps the default) and `TrackingModal` in `expo/app/components/MusicParts.jsx`. Android uses the full detent because the Compose sheet does not resize the hosted form for the keyboard. iOS and web retain both detents. Android emulator runtime verified score entry and save on the detail editor; the media-card and Music sheets are checked by tests only. Web and iOS routing checked structurally; their runtime behavior was not recaptured. Retire the carve-out when Android reliably resizes for the keyboard.

MediaCard owns bulk selection on web, iOS and Android.
MediaCard.web uses IconButton for card commands and retains real navigation
links; ArtworkImage.web owns card and row fallback states and Rail.web excludes
checkboxes from drag gestures. Consumers include Home, Library, credits,
Search, lists and detail. Server card shells remain first-paint fallbacks until
their host pages own first paint. Chromium, iPhone 16 Pro and Android emulator
runtime frames were reviewed separately. Native WindowedRail retains its
windowing; web retains lazy images. MediaCardSlot owns the menu-to-editor
boundary.

- History list row date line (time and duration): `src/app/history_views.py` `_history_row_date_line` for the web island; `rowDateLine` in `expo/app/screens/HistoryScreen.jsx` over `historyTransportCore.js` for Expo; drawn by `frontend/ui/HistoryRow.jsx`.
- Audience and Critic Rating list sorts (#2671): web order in `src/lists/views_helpers.py` `LIST_SORT_KEYS`; app order in `expo/app/screens/ListDetailScreen.jsx` (`src/api/helpers.py`); card note in `frontend/ui/ListResults.jsx`.
- Grouped sort rows (#2671): `sortRows` in `frontend/ui/FilterBar.jsx`; labels `rating` and `userRating` from `src/app/filter_bar.py`.
- Library rating sorts in the app (#2671): `AUDIENCE_MEDIA_TYPES` and `CRITIC_MEDIA_TYPES` in the Expo library screen; grouped Games ordering is server-side.

- `expo/app/components/AdaptivePresentationSheet.jsx`: the iOS body is out of flow inside a flexed frame so its scroll view is bounded by the sheet; Android and web keep the body in flow.
2026-12-27: link actions on the browser `MediaCard` (grid overlay and list row, `MediaCard.web.jsx`) render through `IconButton` with `linkProps`: a real anchor with the same 36 px target and look as the other actions. The native card already draws links in the 36 pt `MediaCardActionButton`. Checked by `scripts/buttonSize.test.mjs`.
- Search people row: `_people_row` in `src/app/search_views.py` sends person lines as `parts`; `frontend/ui/searchRows.js` turns them into the shared person card for `SearchResults.web.jsx` and `SearchResultsSlot.jsx`.
- 2026-12-28 (#2426) `frontend/ui/TrackDialog.jsx` (asks before dropping edits; consumers `mountTrackForm.jsx`, `MediaCardSlot.jsx`, `DetailFeatures.jsx` through `TrackPresentation.jsx`), `expo/app/components/MusicParts.jsx`, `expo/app/surfaces/ShellSlot.jsx` (Android header margins, search text per page)
- 2026-12-28 (#2426) `expo/app/components/SheetHost.android.jsx` and `AdaptivePresentationSheet.jsx`: Back on a sheet with unsaved edits asks instead of doing nothing (`askOnBack`; Android only, iOS has no Back button).
- 2026-12-28 (#2426) `expo/app/components/BarcodeScannerModal.jsx`: uses `AdaptivePresentationSheet`; keeps the ISBN field and its button above the keyboard.

- Komga library types (2026-12-29): `src/users/provider_forms.py` (`komga_libraries`) posts to `integrations.views.komga_libraries`; consumers `frontend/providers/ProviderDetailView.jsx` (web) and `expo/app/screens/ProviderDetailScreen.jsx` (native), both through `ProviderSettingsFormView`.
- 2026-12-29 (#2165) `calibre_import` in `src/users/provider_ui.py` describes the Calibre upload card drawn by `frontend/providers/ProviderFileImportView.jsx` on web and Expo.
- Jellyfin library source (2026-12-29, #2112): the existing Jellyfin `Import options` card on the Import tab gains a third `Source`, `Jellyfin library`, with `Import library now`. Changed: the server model only (`users.provider_ui.jellyfin_file_imports`, `users.provider_forms`, key `jellyfin_library_<account>`); `ProviderFileImportView` draws it on web and Expo with no component change, and the Django fallback is `import_sources_fallback.html`. Results appear in Activity under `Jellyfin Library`.

- 2026-12-28 (#1636) `frontend/providers/MediaTypesRow.jsx`, consumed by `ProviderFileImportView.jsx` and `ProviderSettingsFormView.jsx` (web `mountFileImport.jsx`/`mount.jsx`, Expo `ProviderDetailScreen.jsx`). Server model: `integrations/imports/media_types.py` via `users/provider_ui.py` and `users/provider_forms.py`.
- 2026-12-28 (#1636) `frontend/ui/GroupedRows.jsx` `ExpandableRow`: a custom body is indented only when the row has an icon or logo, so it starts where the label does (C-ROW). Affects `MediaTypesRow.jsx` and `TrackerSyncView.jsx` sync-problem details; `IntegrationPanels.jsx` (logo) is unchanged. Verified: web and iPad simulator on the media types row; sync-problem details and Android not verified.
- 2026-12-28 (#1636) `frontend/providers/ProviderImportPanel.jsx`: the Sync now card takes the shared `MediaTypesRow` when the account brings in more than one type (Audiobookshelf, Kavita, Komga, BookOrbit, Stremio), and the choice is saved for scheduled syncs. `ProviderFileImportView.jsx` and `ProviderSettingsFormView.jsx` start the row from the saved choice. Consumers: web `providers/mount.jsx` and `ProviderDetailScreen.jsx`. Android not verified.
- 2026-12-29 (#2189) TMDB rating sync and display switch: server form models in `src/users/provider_forms.py` (`tmdb_forms`), actions in `src/integrations/tmdb_views.py`, comparison in `src/integrations/state/rating_pull.py`; rendered by `frontend/providers/ProviderSettingsFormView.jsx` for web and `ProviderDetailScreen.jsx`.
- Rating services: `users/provider_forms.py` `rating_forms` (models) → `frontend/providers/ProviderSettingsFormView.jsx` (web and Expo); actions in `integrations/rating_views.py`.

Trakt export choices (#1892): `users.provider_ui._trakt_sources` `selectFields` -> `ProviderFileImportView` (web and Expo) -> `POST /integrations/import/trakt/export` or `api/v1/providers/trakt/file-import/` (`keep_plays`, `preview`).
- Idle Sync prompt: `users/provider_views.py` `_sync_needs_connection` -> `page.connectFirst` -> `ProviderDetailView` (web and Expo), ahead of `TrackerSyncView` and `ProviderSendView`.

- Streaming rows: `DetailWatchProviders` in `frontend/ui/DetailSecondary.jsx`, fed by `secondary.watch_providers` (API) and `web_sidebar_payload` (`src/app/detail_secondary_props.py`, `details` and `providers` cards).

## TubeHaus Watch Later

`src/users/provider_forms.py` supplies the destination Sync tab's saved switch and
manual action. The form model's `groupColumn` uses `GroupColumns` in
`ProviderDetailView` and keeps both controls in a single readable column.
`ProviderDetailView` and `ProviderSettingsFormView` render the controls on web via `frontend/providers/mount.jsx` and on iOS and Android via
`expo/app/screens/ProviderDetailScreen.jsx`. With no saved TubeHaus account, the shared Sync prompt opens the Connection
tab. The Watch Later controls are React-owned. The provider page retains its existing shared view and host adapters.

## YouTube Sync tab

`src/users/provider_forms.py` builds the switch and counts; `frontend/pages/ProviderDetailView.jsx` draws it on every platform.
- 2026-12-27 notes toolbar row and played time: `frontend/ui/MarkdownNotes.jsx` (`TOOL_ICONS`, `groupedTools`, `copyNotes` with `frontend/ui/clipboard.js` (with `.web.js` and `.native.js`)), `expo/app/data/libraryTransportCore.js`, `expo/app/data/listTransportCore.js`.
- 2026-12-31 environment credentials shown as set: `frontend/providers/ConnectionSettings.jsx` (`FieldRow`), fed by `users.provider_ui.provider_credentials` on web and by `users/provider_payload.py` in Expo.

## Settings About on grouped rows

- Status: `React-owned` on web and native. `SettingsAboutView` draws every section as grouped rows (C-ROW), `AboutController` loads release notes and specification previews, and `webSettingsPages.web.jsx` (web) and `AboutSettingsSlot` (Expo) host it. `about.html` is a mount host.
- `CacheStatusCard` is grouped rows too (also used by Utilities); `mountCacheStatus.jsx` is removed.
- Removed: `AboutSettings.jsx` and its ten cards, the server-rendered About tables and schema modal, and the per-card mounts. `mountAbout.jsx` keeps only the update-notice toast.
- The specification preview opens in `RatingSheet`. About sits after Account in the settings menu.
- Carve-outs: static-cache status and the install button are browser only; the in-page update row and the Utilities row are native only.
- Every About and static-cache row has a leading icon from `actionIcons` (seven shapes added there); specification and attribution items name theirs in `about_props`.
- Attribution and Floppy licence rows use the official logos from `static/img` (`GroupedRow image`); rows with no logo file keep a line icon.
- The Version row drops the `-g<hash>` part of a between-releases version, which the Commit row already shows, so it stays on one line.

## Tag display name, artwork and media type filter

Changed: TagManagement (consumers `TagsPageView.jsx`, `mountTags.jsx`, `mountPeople.jsx`, `mountTrackForm.jsx`, `mountBulkActions.jsx`, `DetailFeatures.jsx`, `PeopleScreen.jsx`, `LibraryBulkActions.jsx`), tagTypes, TrackTabsGrouped, mountArtworkPicker (`WebCoverDialog`; consumers `mountTags.jsx`, `mountListActionsMenu.jsx`), TagsPageView, `expo/app/screens/TagsScreen.jsx`.
- YouTube send history row: `frontend/ui/GroupedRows.jsx` `ExpandableRow` (`detail`, `accessory`) and `frontend/providers/ProviderActivityView.jsx`; data from `users/provider_ui.py` `_youtube_send_result`. Web and iOS simulator checked; Android not run.
- 2027-01-01 (#2753) Comics default level: `app.helpers.default_comic_subview` decides for `media_list`, the library preferences API (`expo/app/screens/LibraryScreen.jsx`) and Comics Home shelves (`users/home_screen.py`); `frontend/settings/homeScreenModel.js` defaults and labels the shelf's level.
- 2027-01-01 (#2753) Library level menu: `src/app/filter_bar.py` → `frontend/ui/FilterBar.jsx` and `mountFilterBar.jsx` (web Comics and Music libraries).

## Volume covers and wanted volumes (#2205)

- The dialog, `frontend/ui/CollectionCopies.jsx` (`CollectionCopyDialog`, `CollectionCopyList`) and
  `frontend/ui/VolumeCopies.jsx` (`CopyThumb`, `RowChevron`, `WantedCopyList`): Expo
  `DetailFeatures.jsx`, `CollectionScreen.jsx`, and `mountCollectionCopyFields.jsx` (web).
- Web mount, `frontend/ui/mountCollectionCopyFields.jsx` (`mountCollectionDialog`): `collection_modal.html`, through
  `data-collection-dialog-root` in `frontend/settings/index.js`. Props come from
  `_collection_dialog_props` in `src/app/collection_views.py`.
  `mountCollectionBrowser.jsx` hides its own title while the dialog is on a sub-page.
- Data: `/api/v1/collection/<id>/cover/`, `/api/v1/collection/wanted/<id>/...` and the
  `wanted` list on the collection entries endpoints.

## Add to list offers only editable lists

- `expo/app/data/libraryTransportCore.js` (`addableLists`) is the one rule for `expo/app/surfaces/mediaCardTransport.js` (title and person pickers, consumed by `MediaCardSlot.jsx` and `DetailFeatures.jsx`) and `LibraryBulkActions.jsx` (through `libraryTransport.js`). It follows `can_edit` from `GET /api/v1/lists/`. The server-rendered web pickers already filter on the server.

## Progress card on grouped anime (#2774)

`detail_score_chips.html` and `save_views.py` render `detail_progress_card_slot.html` with the row's `tv` type on a grouped anime page. Expo asks for the card through `hasProgressCard` in `expo/app/data/detailTransportCore.js`. `GET /api/v1/media/anime/<source>/<id>/progress-card/` answers for grouped anime. `app/carousel.py` treats TMDB `anime` as `tv`, so the web carousel and the API gallery serve grouped anime pages.

## NATIVE-RETAINED-STACK

Status: `Partial / coexisting`.

- `frontend/ui/screenFocus.js` (focus flag), read by `usePoller.js`, `Modal.jsx`/`.native`/`.web` and `expo/app/components/AdaptivePresentationSheet.jsx`.
- Retained history: `expo/App.js`, `expo/app/navigation/`, writes counted in `expo/app/data/writeVersion.mjs`.
