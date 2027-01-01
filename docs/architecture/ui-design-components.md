# Floppy component design contracts

What a well-designed Floppy component looks like on **web, iOS and Android**. The
companion [layout contracts](ui-design-layouts.md) say how components are arranged
into screens. Behaviour, ownership and approval rules live in
[ui-modernization.md](ui-modernization.md) and the
[architecture registry](../ui/architecture-registry.json); this document adds only
the visual layer.

These are **design direction**. They do not approve any existing implementation,
and they are not an owner sign-off or a `Design reference`. Existing code is
evidence, not authority. Some contracts describe capabilities the code does not
have yet: [design-index.json](../ui/design-index.json) records which are
implemented and which are only proposed, and `ui:find` prints it.

## How to use this document

Do not read it top to bottom. Ask the tools, which print the parts that apply:

```bash
npm run ui:find -- C-ROW            # or a family, or a term such as badge
npm run ui:plan -- preference --layout settings
npm run ui:review -- origin/latest
```

Each contract has a **card** that the tools read. Its lines carry different weight:

| Line | Meaning |
| --- | --- |
| `Must` | Invariant. Work that breaks it is not done, unless the maintainer accepts an exception. |
| `Default` | Recommended value or arrangement. Depart from it only with a stated reason. |
| `Review` | Heuristic for a person looking at frames. Judge it in context; legitimate platform and component variations exist. It is never a static-analysis failure. |

`Use` and `Choose` say when the contract applies. The tables and prose
under a card give the values; where they list numbers without saying otherwise,
those are defaults.

**Every rule needs an automatic check**, so that places that break it can be found.
A new or changed `Must` or `Default` line ends by naming its check, as
"Checked by `npm run <script>`", and says what the check cannot see. Older lines do
not all have one yet: `npm run check:ui-contracts` counts them, and `-- --list`
prints them.

Identifiers (`F-…` foundations, `C-…` components) are stable. Cite them in plans,
pull requests and reviews: "follows C-ROW.3, F-PLAT.2". Do not restate a contract
elsewhere; link to its identifier.

---

## F-PLAT — Platform of origin

#### Card

- Use: deciding what is shared and what belongs to iOS, Android or web.
- Must: brand (theme colour, artwork and media cards, content icons, statistics visuals, role names, spacing scale, information order, copy) is shared; chrome (bars, back, sheets, dialogs, menus, pickers, switches, segments, press and focus feedback, row anatomy, type values, elevation) follows the platform.
- Must: web is its own platform of origin. A shared component rendered in a browser resolves web values without the caller passing a prop.
- Must: an iOS idiom ships with its Android counterpart in the same change. An Android screen that was not run is "unverified", not "same as iOS".
- Default: put platform values in a token table rather than branches inside a component; comment every carve-out.
- Review: on Android, chevrons, centred titles, "< Back" text, white-thumb switches, wheel pickers, dim-only press, fake blur, 17 pt body and 700-weight headings are iOS tells.
- Review: on web desktop, grabbers, bottom sheets, 50 px rows, 17 px text, no hover or focus state and "Done" in a dialog header are phone tells.
- Review: on iOS, ripples, more_vert, secondary-action FABs and uppercase button labels are Android tells.
- Must: a change with a chrome part shows a frame per platform it ships to, each traceable to an F-PLAT.4 row. On web check 1440 and 390 wide, keyboard only, with Cmd-click on links.

### F-PLAT.1 The problem this solves

A shared component tuned on one platform carries that platform's chrome everywhere
else: iOS grouped rows, switches and dimming on a Pixel, or phone rows, grabbers
and 17 pt text in a desktop browser. The safe default must be the platform the
component is running on. A web page should get the web treatment, and Android the
Android treatment, without the caller remembering to ask.

### F-PLAT.2 The two-layer rule

Every component has a **brand layer** and a **chrome layer**.

| Layer | What it contains | Who decides | Same on all platforms? |
| --- | --- | --- | --- |
| Brand | Colour roles and theme, artwork and media cards, content icons, statistics visuals, semantic type role *names*, spacing scale, information order, copy | Floppy (this document) | **Yes** |
| Chrome | Navigation bars and back, sheets and dialogs, menus, pickers, switches, segmented controls, press and focus feedback, list-row anatomy, type ramp *values* and weights, elevation, platform glyphs (back, share, more, close) | The platform of origin | **No, deliberately** |

A Floppy screen should be recognisable as Floppy on every platform because of its
brand layer (theme colours, artwork, cards, statistics, icons). It should feel at home
on each platform because of its chrome layer. Users should never notice "this is an
iPhone app on my Pixel" or "this is a phone app in my browser".

### F-PLAT.3 File and code conventions

- `.native.jsx` must be **platform-neutral**: only brand-layer decisions, or chrome
  decisions that are genuinely correct on both iOS and Android.
- An iOS idiom goes in `.ios.jsx` (or `Platform.select({ ios })`). Its Android
  counterpart goes in `.android.jsx` (or the `android` branch) **in the same change**.
  "Android gets the iOS version" is not a default; "Android gets nothing" (blur) is a
  feature loss unless an opaque alternative is designed.
- Prefer platform values in a token table over branches inside a component:
  `textRole('cardTitle')` resolves per platform; the component does not branch.
- Every carve-out carries the one-line comment the repo already requires.

### F-PLAT.4 Chrome reference table

Use this when a component has a chrome part. "Web" means desktop and mobile browsers.

| Element | iOS | Android (Material 3) | Web |
| --- | --- | --- | --- |
| Press feedback | Background highlight or opacity 0.6 while pressed; no ripple | Ripple (`android_ripple`, bounded to shape; unbounded radius 24 for icon buttons); state layer 10–12 % of content colour | Hover background (surface-hover), pressed darker, `cursor: pointer`, 2 px focus ring in accent with 2 px offset for keyboard focus only |
| Back | Chevron-left + previous title or "Back", leading; none in the page while the Duo's rail shows it (L-NAV.2) | Arrow-left icon only, leading, 48 dp target | Browser back works; in-page back is a text link with arrow-left, or the chevron alone beside tabs (L-NAV.2) |
| Screen title | Centred standard title, or large title (left, 34 pt bold) on root screens | Left-aligned top app bar title (22 sp, weight 400–500) | Left-aligned page heading in content (F-TYPE `pageTitle`) |
| Overflow | `ellipsis` horizontal, opens a native menu | `more_vert` (vertical dots), opens a dropdown menu | Horizontal ellipsis, opens a popover menu |
| Share | Square with up-arrow | Three-node share glyph | Square with up-arrow or "Share" text |
| Close | "Cancel"/"Done" text in sheet bar, or circular X (SheetCloseButton) | X icon, leading, in full-screen dialogs; bottom sheets dismiss by drag or scrim | X icon trailing in dialog header, plus Escape |
| Sheet | Detented sheet, grabber, 10–12 pt top radius from the system | Modal bottom sheet: drag handle 32×4 dp, 28 dp top radius, scrim; on ≥600 dp width use a dialog | Centred modal dialog ≤ 560 px wide (forms ≤ 640), radius `lg`, no grabber |
| Alert / confirm | System alert, centred, stacked or side-by-side buttons, destructive in red | Dialog, title left-aligned, text buttons right-aligned, confirm rightmost | Modal dialog, actions right-aligned, primary rightmost, Cancel left of it |
| Menu | Native context/pull-down menu (system material) | Dropdown menu, surface-container, radius 4–8, no blur | Popover, radius `md`, 1 px border, shadow-md, no blur needed |
| Exclusive choice of 2–5 | Segmented control | Segmented buttons (outlined, checkmark on the selected segment) or filter chips | Segmented button group or tabs |
| Switch | System switch (green or accent track, white thumb) | M3 switch: on = accent track + on-accent thumb (larger); off = outlined track + outline-coloured small thumb | Toggle switch styled like the existing OptionSwitch |
| Date / time | Inline or compact system picker; wheels only on iOS | Material date picker dialog (calendar) and time dialog | Native `<input type="date">` or the shared calendar popover |
| Text field | Inline field in a grouped row, value right-aligned **only** for short values in Settings-style rows; otherwise label above | Outlined or filled field with floating label; supporting text below; never right-aligned inline inputs | In a desktop editor's label column when short (C-ROW.8); otherwise label above, bordered input, helper text below |
| List row disclosure | Trailing chevron for navigation rows | **No chevron.** Row is pressable; trailing area holds value, switch or nothing | Trailing chevron only in settings-like lists; otherwise the row is a link |
| Grouped section header | 13 pt secondary colour, as authored (no forced uppercase) | 14 sp, weight 500, **accent colour**, sentence case | 12 px, weight 600, uppercase, 0.05em tracking, muted colour (the baseline) |
| Separators | Hairline, inset to the text start | 1 dp outline-variant full width, or none (spacing only) | 1 px border colour, full width inside the group |
| Elevation | Mostly flat; shadow only for floating elements | Tonal elevation: surface-container levels; shadow `elevation` only for FAB, menus, sheets | Border for resting cards; shadow only for floating (menus, dialogs, FAB) |
| Materials | Blur/vibrancy allowed for bars, sheets, menus | **No blur.** Opaque surface-container colour (or 92–95 % opaque) | `backdrop-filter` allowed with an opaque fallback; never needed for readability |
| Floating primary | Rare; prefer toolbar or nav bar button | FAB (56 dp, radius 16) is idiomatic for the screen's one create/act action | Fixed bottom-right round button is acceptable (the statistics FAB) |
| Typography | SF ramp (F-TYPE) | Roboto / M3 ramp (F-TYPE) | System UI stack, web ramp (F-TYPE) |
| Minimum target | 44×44 pt | 48×48 dp | 24×24 px minimum (WCAG 2.2 AA), 32 px for primary controls, 44 px on touch widths |

### F-PLAT.5 "Wrong platform" tells for reviewers

Reject in review when a frame shows:

- On **Android**: trailing chevrons on rows; centred screen titles; "< Back" text; iOS
  segmented control; white-thumb switch; wheel pickers; opacity dim with no ripple;
  half-transparent fake blur; 17 pt body; bold 700 headlines everywhere; hairline inset
  separators; a grabber on a dialog that is not a bottom sheet.
- On **web desktop**: grabber handles; sheets sliding from the bottom on a wide window;
  50 pt touch rows in a dense table; no hover or focus state; text at 17 px; iOS-style
  "Done" in a dialog header instead of footer actions.
- On **iOS**: Material ripple; `more_vert`; FAB used for secondary actions; left-aligned
  ALL-CAPS button labels.

### F-PLAT.7 Web is a platform of origin too

Web is not "the phone design, wider". Its users have a pointer, a keyboard, a
resizable window, browser history, tabs and text selection. The v26.10.29 web release
(server templates plus Tailwind) is the web's native idiom for Floppy and the visual
baseline; shared React on the web inherits **that**, not the phone.

**Who decides on web.** The platform-value tables in this document have a Web column.
When a shared component renders through react-native-web it resolves the Web column,
by platform detection (`Platform.OS === 'web'` or a `.web.jsx` file), **not by a prop
the caller must remember**. A `variant` prop may still choose between real web layouts
(compact vs roomy), but its default on web is a web layout.

**Web idioms Floppy follows.**

| Concern | Web rule |
| --- | --- |
| Pointer | Every interactive element has a hover state (surface-hover fill or underline for links) and `cursor: pointer`; disabled shows `not-allowed`. Hover never hides the only way to reach an action (keyboard and touch still reach it). |
| Keyboard | Visible focus ring (2 px accent, 2 px offset) on `:focus-visible` only. Tab order follows reading order. Menus and listboxes move with arrow keys, close with Escape. Enter submits forms. |
| Links | Destinations are real `<a href>`: middle-click, Cmd-click, "copy link" and Back work. A card or row that navigates is a link, not a pressable with `onPress` navigation. |
| Text | Selectable by default (titles, synopsis, metadata, notes). Only controls are `user-select: none`. |
| Density | Desktop rows 40–44 px, controls 32–36 px tall, body 14 px. Touch-width web (< 600 px wide and coarse pointer) grows targets to 44 px but keeps the web anatomy. |
| Layout | Content has a maximum width (F-SPACE, L-WIDTH); pages never stretch text across a 2,560 px monitor. Side navigation (Sidebar) is the primary nav on wide windows; no bottom tab bar. |
| Overlays | Menus are popovers anchored to their trigger, opening below. They open above only when about six rows do not fit below and there is more room above; a longer menu scrolls. Dialogs are centred modals with a scrim, Escape and focus return. No bottom sheets at ≥ 600 px window width (L-WIDTH); below that, a bottom sheet is acceptable but with no grabber unless it is drag-resizable. |
| Tooltips | Icon-only buttons show their label as a tooltip on hover and focus (after ~500 ms). Truncated text shows the full text in a `title` or tooltip. |
| Tables | Dense comparable data (library table view, rankings on wide screens) uses a real table: header row, aligned columns, sortable headers, row hover. Phones get lists instead. |
| Scrolling | The page scrolls, not a nested panel, unless the panel is a sidebar or dialog. Native scrollbars stay visible; no custom momentum or rubber-banding. Horizontal rails show arrow buttons on hover for mouse users. |
| Forms | Labels above inputs; native `<input>`, `<select>`, `<input type="date">` where they preserve the design; submit with a real `<form>`; validation text under the field. |
| Materials | `backdrop-filter` only on sticky chrome (header) with an opaque fallback, as `input.css` does. Cards are never frosted. |
| Typography | System UI font stack, web ramp from F-TYPE (14 body, 12 meta). No iOS ramp sizes (17 body, 15 secondary). |
| Feedback | Hover and pressed states change background, not opacity. No haptics language ("tap"): copy says "select" or "click" only where needed, preferably neutral verbs. |

**iOS tells on web** (add to F-PLAT.5's web list): inset-grouped 24-radius containers;
labels at 17 px semibold; rows at 50 px on desktop; trailing chevrons on every row;
"Done"/"Cancel" in a dialog *header* instead of footer actions; a grabber; a sheet
rising from the bottom of a wide window; segmented controls styled as the iOS pill
with sliding thumb; opacity dimming on press with no hover; iOS SF-symbol-style
glyphs where the web set has its own (share, more); "Swipe to…" affordances; a
full-screen modal for a short edit; title centred in a dialog.

**Android tells on web** (less common, same rule): ripples on desktop, FAB for
secondary actions, `more_vert`, uppercase button labels.

---

## F-TYPE — Typography

#### Card

- Use: any title, body, label or metadata text.
- Must: components ask for a semantic role; values are per platform (F-TYPE.2). Data-dense one-offs (chart axes, heatmap initials) may stay literal with a comment.
- Must: font scaling stays on and nothing that contains text has a fixed height.
- Must: web and Android use their own columns in F-TYPE.2, never the iOS values, and Android has no 700-weight Roboto headings.
- Default: at most three text levels on one surface (title, body or secondary, meta); separate them by size, then weight, then colour.
- Default: tabular figures for numbers that change or compare.
- Review: at 200 % text size, and with German labels, nothing clips or shrinks.

### F-TYPE.1 Decision

One **semantic role vocabulary**, resolved to **platform values**. Components ask for a
role, never a size. The role names are brand layer (shared); the values are chrome
layer (per platform). The web ramp (12 / 14 / 16) and the iOS ramp (13 / 15 / 17)
must not be mixed on one platform.

Literal sizes are not all defects. Data-dense one-offs (chart axis labels, heatmap day
initials, rating digits inside a star) may stay literal with a comment. Anything that is
a title, body, label or metadata uses a role.

### F-TYPE.2 Roles

Sizes: web px / line-height; iOS pt (HIG text style); Android sp / line-height (M3 style).

| Role | Use | Web | iOS | Android | Weight (web / iOS / Android) | Colour |
| --- | --- | --- | --- | --- | --- | --- |
| `display` | The one hero sentence or number on a page (Statistics "You've spent…") | 36 / 40 | 34 (Large Title) | 36 / 44 (displaySmall) | 700 / 700 / 500 | text; emphasised numbers in accent |
| `pageTitle` | Page or root-screen title | 28 / 34 | 28 (Title 1) in content; 34 when it is the system large title | 28 / 36 (headlineMedium) | 700 / 700 / 500 | text |
| `sectionTitle` | A section inside a page ("Activity Rhythm", "Seasons") | 20 / 28 | 20 (Title 3) | 22 / 28 (titleLarge) | 600 / 600 / 500 | text |
| `sheetTitle` | Sheet titles | 18 / 26 | 17 (Headline) in nav bar; 20 in content | 22 / 28 (titleLarge) | 600 / 600 / 400 | text |
| `dialogTitle` | Dialog titles | 18 / 26 | 17 (Headline) | 24 / 32 (headlineSmall) | 600 / 600 / 400 | text |
| `cardTitle` | Card, rail item, row primary text | 16 / 22 (14 / 20 in dense grids) | 17 (Headline / Body for rows) | 16 / 24 (titleMedium or bodyLarge in lists) | 600 / 600 / 500 | text |
| `body` | Paragraphs, synopsis, descriptions | 14 / 20 (16 / 24 for long reading, e.g. notes, synopsis) | 17 (Body) | 16 / 24 (bodyLarge) | 400 | text |
| `secondary` | Supporting line under a title; row secondary text | 13 / 18 | 15 (Subheadline) | 14 / 20 (bodyMedium) | 400 | textSecondary |
| `meta` | Dates, counts, provider, durations | 12 / 16 | 13 (Footnote) | 12 / 16 (bodySmall) | 400 (500 when it is the only text in a chip) | textMuted |
| `caption` | Eyebrows over artwork ("FIRST PLAY"), legend labels, chart axes | 11 / 16, uppercase, 0.06em tracking only for eyebrows | 12 (Caption 1); eyebrow not uppercased, 600 | 11 / 16 (labelSmall), 500 | 600 eyebrow / 400 axis | textMuted, or white on scrim |
| `label` | Button, chip, tab and segment text | 14 / 20 (13 / 18 for `sm`) | 17 (buttons), 15 (compact/inline), 13 (chips) | 14 / 20 (labelLarge), sentence case | 600 / 600 / 500 | from the control's tone |
| `groupLabel` | Grouped-section header | 12 / 16 uppercase 0.05em | 13 (Footnote), as authored | 14 / 20 (titleSmall) | 600 / 400 / 500 | web/iOS textMuted; **Android accent** |
| `metric` | A statistic value in a metric card | 20 / 28 | 22 (Title 2) | 22 / 28 (titleLarge) | 700 / 700 / 500 | text; unit in `secondary` size, textSecondary |

Notes:
- **Android weights are lighter.** M3 headlines are regular or medium. Bold-700 Roboto
  headings are a direct iOS tell (F-PLAT.5). Floppy uses 500 for all Android
  emphasis, never 700, except `display` numbers that are accent-coloured (500 is still
  enough there).
- Numbers that change or compare (metrics, counts, durations, scores) use tabular
  figures (`fontVariant: ['tabular-nums']`, CSS `font-variant-numeric: tabular-nums`).
- Fonts: system stacks only (SF Pro, Roboto, the browser UI stack). No custom font.

### F-TYPE.3 Mapping existing roles

The role values live in `textRoles` (`frontend/ui/textRoles.js`). `Title` keeps
`role="heading"` and the level; its `size` resolves through that table. On web it keeps
its established sizes, including 20, 24 and 24 bold, which are not roles.

| `Title size` | Native role | Note |
| --- | --- | --- |
| `page` (web 28/700) | `pageTitle` | |
| `heading` (web 24/700) | `pageTitle` | used by secondary pages |
| `bar` (web 24/600) | `sectionTitle` | its consumers are sheet and section headings, not page bars |
| `sheet` (web 20/600) | `sheetTitle` | |
| `dialog` (web 18/600) | `dialogTitle` | |
| `compact` (web 16/600) | `cardTitle` | |

Card and grouped-row text that used the earlier shared card sizes now asks for
`cardTitle`, `meta` and `caption`. Dense row labels use `denseItemSize` (web body,
native secondary). Use a style object per role; do not add a second `Text` wrapper
unless a consumer needs behaviour beyond style.

### F-TYPE.4 Hierarchy without decoration

On one surface, at most **three** levels are visible: a title role, a body or
secondary role, and a meta role. Hierarchy comes from, in order: size step, weight,
colour (text → textSecondary → textMuted). Not from boxes, borders, background tints,
underline or extra icons. If two adjacent texts differ only in colour, they are the
same level; merge them or step one of them.

### F-TYPE.6 Metrics and supporting facts (proposed, awaiting maintainer approval)

- A metric is **label, then value, then range or note**, stacked and left-aligned, in
  that order, wherever it appears (tiles, headlines, detail views).
- The unit belongs to the figure: it sits on the figure's baseline one role down
  ("4" at `display`, "days" at `cardTitle`), never in a separate string.
- Figures use tabular numbers so columns and repeated values line up.
- Facts that are different things are different elements. Do not join unrelated facts
  with " · " (F-TYPE.5 reserves the middle dot for two facts about one thing).
- Exactly one figure per view is at `display` size.

### F-TYPE.5 Truncation, wrapping, scaling

- Titles of media: 2 lines then ellipsis on cards; 1 line in rows with meta beneath;
  never truncate on detail pages.
- Labels in buttons and chips: never truncate; the control grows or wraps the toolbar.
- Meta: 1 line, ellipsis at the end; if it carries two facts, separate with " · ".
- Native: `allowFontScaling` stays on. Chrome (tab labels, chips, badges) may cap
  `maxFontSizeMultiplier` at 1.5; body, titles and form text are not capped.
- No fixed heights on anything containing text. Use `minHeight`.
- Long translations (German is the test locale): a label that does not fit moves the
  trailing value below it (row) or wraps the toolbar to a second line, never shrinks
  the font.

---

## F-COLOR — Colour roles

#### Card

- Use: choosing any colour.
- Must: use theme roles; raw hex only for data (user swatches, media-type series, provider brands).
- Must: text contrast at least 4.5:1 on its real surface, large text, icons and control borders at least 3:1, in every theme state (theming.md).
- Must: colour is never the only signal for status or selection.
- Default: one accent job per area (selection, or the primary action, or emphasised data).
- Default: status colours mean state, never decoration.

Theme states are in [theming.md](theming.md). No new token architecture: this assigns meaning.

### F-COLOR.1 Role map and when to use each

| Role (native `palette.` / web `--color-`) | Use for | Never for |
| --- | --- | --- |
| `background` / `page-bg` | The page | Cards |
| `surface` / `surface` | Resting cards, grouped containers, toolbars at rest | Pressed or selected states |
| `surfaceStrong` / `surface-strong` | Controls on a surface (secondary buttons, input fills, segmented track) | Large areas |
| `surfaceMuted` / `surface-muted`, `hover` | Hover/pressed fill, selected row, placeholder art | Text backgrounds you want to read as cards |
| `panel` / `panel` | Sheets, dialogs, menus (the "raised" layer) | Inline cards |
| `border` / `border`, `surfaceBorder` | 1 px outlines of inputs and web resting cards; separators | Emphasis |
| `text` | Titles, body, values | Disabled |
| `textSecondary` | Secondary role | Titles |
| `textMuted` | Meta, captions, placeholders, group labels (web/iOS) | Anything that must pass 4.5:1 on `surfaceMuted` (check) |
| `accent` | Selection, links, focus ring, the emphasised number, Android group labels, active tab indicator, chart primary series | Large fills behind text unless `accentContrast` text is on it |
| `accentStrong` (#4f46e5) + `onAccentStrong` | The one primary button and FAB | Decoration, icons at rest |
| `link` | Inline text links | Buttons |
| `danger`, `dangerSoft`, `dangerText` | Destructive buttons, errors, destructive menu items | Warnings, "removed" counts |
| `success`, `warning` (+ web `*-text`) | Status only: completed, synced, stale, attention | Brand decoration |
| `overlay` | Scrims under sheets and dialogs | Artwork scrims (C-ARTWORK uses its own gradient) |

### F-COLOR.2 Rules

- **One accent job per area.** In a viewport, accent marks either selection, or the
  primary action, or emphasised data. If all three appear, the primary action uses
  `accentStrong`, selection uses an accent tint (12–16 % fill + accent text), and
  data uses accent text only.
- **Status colours are not decoration.** Green, amber and red mean state. Media-type
  colours in charts are data colours (C-STATS), not status.
- **Colour is never the only signal.** Status also has an icon or word; selection also
  has a check, weight or indicator.
- **Raw hex only for data** (user swatches, media-type series, provider brand logos).
  `Button.jsx`'s `defaultTones` hex values are fallbacks; consumers pass the palette.
- **Custom themes**: never assume the accent is indigo or the background is dark.
  Tints are computed from the role (`accent` at 12–16 % alpha), not fixed rgba values.
- Contrast: text ≥ 4.5:1 on its actual surface; large text, icons and control borders
  ≥ 3:1. Check every theme state in `theming.md`, including Projector and OLED.

---

## F-SURFACE — Surfaces, elevation and materials

#### Card

- Use: cards, groups, controls, menus, sheets, dialogs.
- Must: four layers only (page, resting card or group, control on a card, floating).
- Must: no card inside a card; metric and artwork tiles inside a statistics section are the one layer-2 case.
- Must: which component paints each surface follows L-SURFACE.
- Must: shadows mean floating; Android has no blur and uses the opaque layer colour.
- Default: selection is a tint plus an indicator, not a thicker border.

### F-SURFACE.1 Layers

There are exactly four layers. A component picks one; it does not invent a fifth.

| Layer | Web | iOS | Android |
| --- | --- | --- | --- |
| 0 Page | `page-bg` | `background` (grouped background on settings) | `background` (surface) |
| 1 Resting card / group | `surface` + 1 px `border` (light themes) or `surface` alone (dark) | `surface`, no border, no shadow | `surface` as surface-container-low; no border, no shadow |
| 2 Control on a card | `surfaceStrong` fill | `surfaceStrong` fill | `surfaceStrong` (surface-container-high) |
| 3 Floating (menus, sheets, dialogs, FAB, toasts) | `panel` + shadow-lg + 1 px border | System material or `panel` | `panel` (surface-container-high) + `elevation` 3–6, no blur |

### F-SURFACE.2 Rules

- **No card in a card.** Inside layer 1, group with spacing and a divider, not a second
  bordered box. Exception: media artwork tiles and metric tiles inside a statistics
  section, which are layer 2 tiles (fill, no border).
- **Frosted materials** are chrome, not brand. Allowed on iOS bars, sheets and menus
  and on web sticky headers with a ≥ 85 % opaque fallback. On Android use the opaque
  layer colour. Text over a material must pass contrast against the worst content
  behind it; if that is unknowable (artwork), add a scrim (C-ARTWORK).
- **Shadows mean floating.** A resting card has no shadow on any platform. The one
  carve-out is the web baseline's statistics tiles, which may keep a soft shadow-sm.
- Selected state is a fill change (accent tint) plus an indicator, not a thicker border.

---

## F-SPACE — Spacing and density

#### Card

- Use: gaps, padding, row heights and page margins.
- Must: inner gap is smaller than between-peer gap, which is smaller than section gap.
- Default: scale 4, 8, 12, 16, 24 (32 and 48 for page rhythm only).
- Default: rows 40–44 on web desktop, 44–50 on iOS, 56 or 72 on Android.
- Review: if a gap inside a card equals the gap between cards, fix the gap rather than adding a border.

Scale (existing): `xs 4, sm 8, md 12, lg 16, xl 24`, plus `32` and `48` for page-level
rhythm only.

| Relationship | Value |
| --- | --- |
| Icon to its label | 8 (6 inside `sm` buttons and chips) |
| Title to its secondary line | 2–4 |
| Lines of meta to each other | 2 |
| Elements inside a card or row | 8–12 |
| Card internal padding | 16 (12 for compact tiles ≤ 160 wide) |
| Between cards in a grid or rail | 12 (phone), 16 (≥ 600 wide) |
| Section header to its content | 8 (grouped), 12 (page sections) |
| Between sections | 24 (`compact`, `medium`), 32 (`expanded` and `wide`, ≥ 840; L-WIDTH) |
| Page horizontal margin | 16 phone (22 iOS shell, existing), 24 tablet, 32 desktop |

The rule: **inner < between < section.** If a gap inside a card equals the gap between
cards, the grouping is lost; fix the gap, do not add a border.

Density by platform: web desktop is the densest (rows 40–44, buttons 32–36); iOS rows
44–50; Android rows 56 single-line, 72 two-line (M3 lists). Do not port iOS 50 pt rows
to Android (too tight for two lines) or to desktop web (too loose).

---

## F-SHAPE — Corner radius

#### Card

- Use: corner radius.
- Default: radius tokens sm 6, md 10, lg 16, pill; custom themes override them.
- Default: inner radius is outer radius minus the padding between them, at least sm.

Tokens: `radius.sm 6`, `md 10`, `lg 16`, `pill`; custom themes override all three
with one value.

| Element | Radius |
| --- | --- |
| Chips, badges, segmented control outer, switches | `pill` |
| Buttons | `sm` (6; a custom theme's radius overrides) on every platform, set by the shared `Button` and not by the screen: screen palettes declare no `radius` and `scripts/buttonShape.test.mjs` fails if one does. A hand-written template button uses `ui-corner`, never a `rounded*` class (those take the theme's card radius); the same test enforces it. Never a pill. Icon-only controls may be circles (C-ACTION.4) |
| Inputs | `sm` web/iOS; Android outlined field 4 |
| Media artwork in cards | `sm` (posters) |
| Cards, metric tiles | `lg` |
| Grouped containers | Web 8 (the baseline, see C-ROW.2); Android `lg`; iOS the system inset radius (about 10–12) |
| Sheets (top corners) | iOS system; Android 28; web dialog `lg` |
| FAB | Android 16; iOS/web circle |

**Nesting rule:** inner radius = outer radius − padding between them (minimum `sm`).
A 16-radius card with 12 padding holds a 4–6 radius child, not another 16. The
current 24-radius native grouped container is the iOS 26 large-inset look; keep it in
`.ios`, use `lg` (16) on Android.

---

## F-ICON — Icons

#### Card

- Use: any glyph, icon button or icon slot.
- Must: a help or info trigger is clearly visible on light and dark surfaces (circle and letter in `textSecondary`).
- Must: an info icon beside text is no taller than that text's capitals and centred on them (F-ICON.2). Use `Tooltip` with `textSize`, never a fixed size.
- Must: an info trigger that annotates a title follows the title's last word inside the text, and wraps with it (F-ICON.4).
- Must: platform chrome glyphs (back, share, overflow, close, disclosure) follow F-PLAT.4; content icons are shared.
- Must: an actionable icon has an accessible label; a status icon is paired with text or a label.
- Default: icons take the colour of their text; sizes per F-ICON.2.
- Review: a first-letter fallback glyph in a frame is a missing icon.

### F-ICON.1 Kinds

| Kind | Example | Rules |
| --- | --- | --- |
| Content icon (brand) | media type, clock in "Avg. Daily", star | Floppy's outline set (24 grid, 2 px stroke at 24, round caps). Same on all platforms. |
| Platform chrome glyph | back, close, share, overflow, disclosure | Per F-PLAT.4. Add platform-specific specs to `actionIcons` (`back.ios`, `back.android`) rather than picking one. |
| Status indicator | synced, failed, completed | Filled or solid variant, status colour, always paired with text or an accessible label. |
| Provider logo | TMDB, Plex | Full colour, never tinted, never stretched; sits in a fixed square slot with `contain`. |
| Actionable icon | IconButton | See C-ACTION.4. |
| Decorative | sparkle beside "Your Highlights" | `accessible={false}`; remove if it adds nothing the heading does not say. |

### F-ICON.2 Sizes and colour

| Context | Glyph | Slot / target |
| --- | --- | --- |
| Inline with `meta` / `caption` | 14 | none |
| Info icon beside a heading, label or caption | text size minus 4, at least 12 (`infoIconSize`) | 24 px web, 44 pt iOS, 48 dp Android, without moving the text |
| In `sm` button, chip, badge | 16 | label height |
| In `md`/`lg` button, row leading, menu item | 20 | 24 slot |
| Toolbar / app bar icon button | 24 | 44 pt iOS, 48 dp Android, 36–40 px web |
| Metric tile leading | 20 glyph in a 40 circle with accent 15 % tint | fixed |
| Empty-state illustration | 40–48 | none |

- Icons take the colour of the text they sit with (`currentColor`), not their own.
  Exceptions: status icons (status colour), metric-tile icons (accent or the series
  colour), provider logos (brand).
- Optical alignment: centre the glyph on the **cap height** of the adjacent label, not
  the line box. With a 20 icon and a 14/20 label, `alignItems: 'center'` is correct;
  with multiline labels, align to the first line (top + 2). In a row that aligns its text on the
  baseline, the icon still centres itself (`alignSelf: 'center'`); it never sits on the baseline.
- The text-glyph fallback in `Icon.jsx` (first letter) is an error state, not a design;
  a frame showing it fails review.

### F-ICON.4 Info trigger beside a title

- Place it directly after the last word, as part of the text flow. On a title that
  wraps, it ends the last line. It never wraps to a line of its own.
- Never make it a sibling column or row item: that centres it on the whole block
  (or drops it below), and it stops reading as belonging to the words.
- Centre it on the capitals of the line it is on. This replaces the "first line"
  alignment in F-ICON.2, which is for leading icons.
- The target stays at platform size without adding space to the line (F-ICON.2).
- Web: keep the last word and the trigger in one `whitespace-nowrap` span.
  Native: put the trigger inside the title's `Text`, after a no-break space.
- The bubble opens from the trigger and stays inside the screen.
- The bubble is closed until asked for, floats above the page without moving
  anything, and closes on an outside tap, Escape or a tap on the bubble. A panel
  that pushes content down reads as a permanent part of the page.
- The bubble hugs its text (240 at most), has even padding, is centred on the
  trigger where the screen allows and points at it. It has no close button.
- Use the shared `Tooltip` (`inline` inside text). Do not hand-roll a trigger
  and panel.

This is Floppy's rule. Apple's Human Interface Guidelines do not say where an
info button beside a title goes (checked "Buttons" and "Offering help"); the
rule follows proximity: what annotates a word sits next to that word.

### F-ICON.3 Icon slots

`Button` has a leading `icon`. Everything else here is proposed; check
[design-index.json](../ui/design-index.json) before using it.

- `Button`: add `iconPosition: 'trailing'`
  only for disclosure-like buttons (dropdown triggers). Icon colour follows the tone.
  Busy keeps the icon slot width so the label does not shift.
- `Badge`: `icon` leading slot, 12–14 glyph, gap 4. Needed to retire the deferred
  icon-bearing pills.
- Rows: `leading` slot fixed 24 (icon) or 40 (avatar/art) wide so labels in a group
  align even when some rows have no icon (reserve the slot for the whole group or for
  none).
- Menus: one leading slot for icons and a separate leading or trailing indicator slot
  for the check, per the existing menu contract.

---

## F-MOTION — Press, state and feedback motion

#### Card

- Use: press, hover, focus and state transitions.
- Must: every platform shows a pressed state (ripple on Android, hover and focus on web).
- Must: respect Reduce Motion.
- Default: press in within 100 ms and out in 150–200 ms; state changes 150–250 ms; disabled 38 % opacity on Android, 50 % elsewhere.

- Press: per F-PLAT.4. Duration ≤ 100 ms in, 150–200 ms out. Disabled = 38 % opacity
  on Android (M3), 50 % elsewhere (existing).
- State changes (expand, select) animate 150–250 ms with the platform's standard easing;
  respect Reduce Motion (cross-fade instead of slide).
- Nothing animates layout on initial load except skeleton → content cross-fade.

---

# Components

## C-ACTION — Buttons and actions

#### Card

- Use: running a command. Destinations are links or rows, not buttons.
- Choose: by prominence: primary, secondary, tertiary, destructive-quiet; destructive filled only inside a confirmation. IconButton is the icon-only form of Button, FAB its one-per-screen Android form, and FormSaveBar places a primary Button for preferences only.
- Must: at most one accentStrong control per decision and per viewport.
- Must: every icon-only button has an accessible label.
- Must: the button keeps its width through idle, busy and done, and a filled danger button never rests on a page.
- Must: targets are at least 44 pt on iOS, 48 dp on Android, 24 px on web (32 px for primary controls).
- Must: the primary that commits a full-page form is `lg`, sits at the trailing edge under the last group and keeps its label while busy (C-ACTION.5).
- Default: destructive actions sit apart by at least 16 or a divider; commit placement per C-ACTION.5.
- Must: a rare or role-restricted command (an administrator's merge, a cleanup) is an item in the page's More actions overflow menu, never a standing button (C-ACTION.7).
- Must: a sheet's commit sits in its toolbar or footer, not in the body, and a destructive commit asks in a confirmation (C-ACTION.5).
- Review: two filled accent buttons side by side, uppercase labels, or buttons that differ only in colour.

**C-ACTION.1 Purpose.** Run a command. Destinations are links or rows, not buttons.

**C-ACTION.2 Hierarchy and variants.** Pick by prominence, top to bottom:

| Variant | Tone | Visual | Use | Limit |
| --- | --- | --- | --- | --- |
| Primary | `primary` | `accentStrong` fill, `onAccentStrong` label | The one commit of a decision (Save, Track, Add) | One per view or sheet |
| Secondary | `surface` | `surfaceStrong` fill, `text` label, `surfaceBorder` edge | Alternatives to the primary (Cancel in web footers, Edit) | Up to 2 beside a primary |
| Chosen value | `surface` with `chip` | The platform's neutral fill (iOS: system tertiary fill; elsewhere `surfaceStrong`), no edge | A date or time in a row that opens its picker | Any |
| Quiet footer | `ghost` | No fill, `textSecondary` label, `border` edge | Cancel beside a full-width primary | One per footer |
| Tertiary / text | `text` | No fill, no edge, `link` label; hover fill | Low-stakes actions, "See all", "Clear", a sheet's Back, the primary in an Android sheet footer | Any |
| Quiet text | `text-quiet` | No fill, no edge, `textSecondary` label; hover fill | A sheet's Cancel, so the primary beside it stands out | One per sheet |
| Destructive | `danger-solid` | Danger fill, white label | Only the confirm button inside a confirmation | Never a page's resting primary |
| Destructive quiet | `ghost-danger` | Danger label, no fill | Delete/Remove entry points that open a confirmation | Separated from other actions by ≥ 16 or a divider |
| Icon-only | IconButton | See C-ACTION.4 | Toolbars, cards | Must have a label |
| FAB (Android idiom) | — | 56 dp, radius 16, accentStrong, elevation 3 | Android only, and only where the screen already has a floating action; web/iOS keep their existing placement | One per screen |

Sizes: `sm` (32 web / 36 native min height, label 13), `md` (36 / 44), `lg` (44 / 50,
label 16 web, 17 iOS, 14 Android). On touch platforms the visual may be smaller than
the target; extend the hit area (`hitSlop`) to 44 pt / 48 dp.
The shared `Button` sets all of this: `buttonSize.native.js` and `buttonSize.js` hold the
numbers, `controls.css` draws the web ones, and `scripts/buttonSize.test.mjs` fails if they
drift or another rule resizes a button. A button that names no size is 36 high everywhere.
Screens choose a `size`, never a height or padding.

The shared `Button` also owns every tone's colours. `buttonTones.js` holds them for the apps and
`controls.css` for the web, both read from the theme, and `scripts/buttonTones.test.mjs` fails if a
screen passes `Button` a palette, style or unknown tone, or if a tone is below 4.5:1 in a built-in
theme. Primary is indigo in every built-in theme. A custom palette paints it with its own accent and
"Text on accent" colours, and mixes the other tones from its surface and text.

**C-ACTION.3 Anatomy.** `[icon 16–20] 8 [label]`, centred; padding 10–16 horizontal.
Pending: keep width (measure or `minWidth`), replace the icon with a spinner of the
same size, keep the label (or "Saving…" only if width is reserved). Replacing the
whole label with `…` shifts the width.

**C-ACTION.4 IconButton.** Glyph 20 (24 in app bars); visible container 32–40 circle on
web/iOS with `surfaceStrong`, **no container at rest on Android app bars** (standard
icon button) with a 40 dp state layer on press. Always `accessibilityLabel`; web shows a
tooltip of the same label on hover.

**C-ACTION.5 Placement.** A sheet's commit is its one primary action in the toolbar (web: footer), labelled with the verb ("Merge"), disabled until it can succeed. Geometry (A-EDITOR): a 44 pt toolbar line below the grabber, Cancel as plain text leading, the primary the regular `Button` trailing, both centred on the title's line and clear of the top edge; check every sheet against the Rating editor, not just your own. If the commit destroys or replaces data, it opens a confirmation, and the filled danger button exists only there. iOS: sheet commit trailing in the nav bar, Cancel leading.
Android: dialog actions bottom-right as text buttons, confirm rightmost; full-screen
dialog has "Save" text trailing in the top bar. Web: footer, right-aligned, primary
rightmost. FormSaveBar is for persistent preferences only (existing rule); it pins to
the bottom with `panel` surface and appears only when dirty.
A full-page form (not a sheet or dialog) has no nav bar to hold its commit: the primary is
`lg` (44 pt iOS, 48 dp Android), trailing, directly under the last group, and the label
stays "Create Entry" while busy with a spinner beside it (C-ACTION.3), never "Creating...".

**C-ACTION.6 Contextual actions.** When an action applies to one item among many
(cards, rows), do not show a filled button per item. Use the overflow menu or the
media card's quick-action row; show a text or icon button only when the action is the
item's main purpose.

**C-ACTION.7 Rare and role-restricted commands.** A command that most people never use,
or that only an administrator sees (merge albums, rebuild, bulk clean-up), is not a
standing button. Give the page one "More actions" icon button (the ellipsis, same size
and shape as the page's other icon buttons) that opens a menu of commands without check
marks (C-SELECT). The menu is absent when the person has no command in it. The command
opens a sheet or confirmation; the menu item never performs a destructive change itself.

## C-SELECT — Selection, menus, segmented controls, chips

#### Card

- Use: choosing a value or filtering.
- Choose: 2–4 short exclusive options that change the view, segmented control; 5 or more or long labels, select trigger with menu or picker; independent combining filters, filter chips; a filter with its own value, toolbar select; commands, overflow menu without checks.
- Must: an empty filter shows what it filters ("Capabilities", "Media types"), never a truncated "All ...", and takes the same outline as the search field beside it.
- Must: every selected state has a non-colour indicator and every trigger shows the current value.
- Must: a trigger never looks like a primary button.
- Must: on iOS a select row opens the system menu (`renderPicker={renderSelectRowPicker}` on `GroupedSelectRow`); a screen that omits it shows the shared sheet instead.
- Must: options are plain `{ value, label }`; an option `icon` is an already-rendered node, never an icon spec.
- Default: segmented controls stop at 4 segments; menu destructive items last, after a divider.
- Review: Android frames show segmented buttons or chips, not the iOS segmented control.

**The menu and selection layout contract in [ui-modernization.md](ui-modernization.md)
stands** (indicator slots, logos, alignment, native controls). This adds only the
visual choices it leaves open.

**C-SELECT.1 Which control.**

| Situation | Control |
| --- | --- |
| Exclusive, 2–4 short options, always visible, changes the view | Segmented control (iOS) / segmented buttons (Android) / segmented group (web) |
| Exclusive, 5+ options or long labels | Select trigger showing the current value → menu or picker |
| Several independent filters that combine | Filter chips (multi-select, check icon when selected) |
| A filter that has its own value ("This Year", "All media") | Select trigger in a toolbar (C-TOOLBAR) |
| Commands, not values | Overflow menu, no check indicator |

**C-SELECT.2 Trigger prominence.**
- Toolbar trigger: `surface` fill (dark) or `surface` + `border` (light), radius `sm`
  web / `md` native, height 40 web / 44 iOS / 48 Android, leading icon 20 optional, value in `label` weight,
  trailing chevron-down 16 in `textMuted`.
- In-row trigger (grouped row value): no fill, value in `secondary` colour, chevron
  (iOS up/down chevron, Android dropdown arrow, web chevron-down).
- A trigger never looks like a primary button. Accent colour only on the selected value
  inside the menu, not on the trigger at rest.
- Section trigger (a selector that changes only the section under its heading): the compact
  `ToolbarMenu` (`frontend/ui/StatisticsToolbar.jsx`), 34 high, radius pill, 12 px label, 12 px
  chevron, minimum width 86, `surfaceStrong` fill; on iOS the same props go to `StatisticsMenu`
  (system Liquid Glass menu). Statistics sections and Related titles share it; never a local
  pill. Pass the surface palette the page uses for Statistics.

**C-SELECT.3 Chips.** Height 32 (Android 32 dp, iOS 32, web 28–32), radius pill,
label 13–14 `label` role. Unselected: `border` 1 px, no fill (Android M3 filter chip)
or `surfaceStrong` fill (iOS/web). Selected: accent 15 % tint + accent label + leading
check 16 (the check is mandatory: selection must not be colour only). Gap 8; a chip row
scrolls horizontally on phones with a 16 edge inset, wraps on web.

**C-SELECT.4 Menus.** Item height 44 iOS / 48 Android / 32–36 web. Destructive items
last, separated by a divider, in `danger`. Group dividers between purposes, never
between every item. Width: max(trigger width, 200), max 320.

## C-ROW — Grouped rows and fields

#### Card

- Use: settings, forms and detail facts as short label and value pairs. Not media (C-CONTENT-ROW, C-MEDIA-CARD) and not one standalone fact.
- Choose: info, navigation, value, switch, editable, management or expandable row (C-ROW.4).
- Must: one heading per group. No section title sits over a group label; explanation is a footer under the group.
- Must: rows are separated by dividers, and a group with nothing in it says so in a row ("No additional settings"), not in a subtitle.
- Must: a row's subtitle (`detail`) is written to fit one line on a phone at the default text size: about 25 characters beside a value, 45 without one. Never stack facts as lines or clip the text to make it fit (C-ROW.5).
- Must: explanatory text under a heading, group or row is one line on a phone (about 44 characters, filled-in names and dates included). Longer text needs the maintainer's approval; approved text is cut to two lines with "More". Checked by `npm run check:ui-copy` (CI, `lint.yml`): a change that adds or edits a longer `help`, `intro`, `note` or `detail` string fails, in Python or JavaScript. It does not see text returned by a function or held in a variable.
- Must: all labels in a group start on the same x; the whole row is the target of a switch or navigation row.
- Must: the rows an expandable row opens start on the same x as its label. Opened rows with their own icon or logo are not indented: theirs lines up under the parent's. Rows without one are indented only past a lead icon or logo the parent row has; and never add an icon or checkmark just to fill the space.
- Must: no card inside a group.
- Must: a trailing placeholder is one to three words that fit on one line beside the label at 390 pt ("Optional", "Enter a name"); it never repeats or explains the label. Longer help is a footer under the group.
- Must: a wide control (a date field, a picker with search) is a labelled field under the group, not a trailing value; the group holds only values that fit on the row.
- Must: a sheet that chooses between items uses one-word select rows (Remove, Keep) and shows the outcome as value rows in a second group (C-ROW.6).
- Must: a group is at most 720 wide; on a wider page related groups sit side by side (L-WIDTH, L-COLUMNS).
- Default: groups that sit side by side have the same structure and footers of the same length, so their rows and buttons line up.
- Must: a row that sets other rows comes first in its group, always names its current choice, and the rows it changed are pointed out (C-ROW.9).
- Default: Android shows values as supporting text and no chevrons; web editors put labels in a fixed column with the value beside it (C-ROW.8), and labels sit above inputs only for long text; iOS keeps inset grouped rows.
- Must: a row's icon keeps its own 20 pt column; a long label or value never shrinks it, so every label starts on the divider's left edge.
- Must: if one row in a group has a logo, every row in it has one, including the rows an expandable row opens. Checked by `npm run check:ui-contracts` (CI, `lint.yml`): it reads `image` on the rows written inside a `RowGroup` or `ExpandableRow`. It reports and does not fail. It does not see rows drawn by another component, or the second branch of a condition whose first draws rows.
- Must: a facts row is one line. A long fact is split into short rows (Start, End; Runtime, Episodes, Seasons) or shortened; its value never wraps under the label.
- Default: in other rows labels wrap and the value drops below the label when the label needs more than 60 % of the width.
- Review: chevrons on Android, right-aligned inline inputs on web or Android, group headers at title size, opened rows indented under a label that has no icon.

**C-ROW.1 Purpose.** Settings, forms and detail facts: short label–value pairs and
controls. **Not** for media (use C-CONTENT-ROW or C-MEDIA-CARD) and not for one
standalone fact (just text).

**C-ROW.2 Anatomy.**

```
 group label (groupLabel role)                         ← 8 below
┌──────────────────────────────────────────────────────┐
│ [lead 24] 12 Primary label                  value  ›  │  ← single line
│           subtitle (optional, one line)               │
├──────────────────────────────────────────────────────┤  ← divider (inset to text on iOS)
│ [lead 24] 12 Label                          [switch]  │
└──────────────────────────────────────────────────────┘
 footer note (meta role), 8 above
```

| Part | iOS | Android | Web |
| --- | --- | --- | --- |
| Container | Inset grouped, `surface`, system ~10–12 radius (current 24 is acceptable only on iOS) | Grouped card `surface`, radius 16, 2 dp gap between rows *or* one card with dividers; 16 horizontal margin | `surface` + 1 px border, radius 8 (existing) |
| Row height | 44 min (50 current is fine), two-line 60 | 56 single, 72 two-line | 40–44 single, 56 two-line |
| Primary label | `cardTitle` (17 regular for plain rows, not semibold) | `body` 16 | `body` 14 |
| Secondary | `secondary` under label | `secondary` under label | `meta` under label |
| Value | Trailing, `secondary` colour, right-aligned | **Below the label as supporting text**, not trailing (M3 settings pattern); trailing only for short numerics | Trailing, `secondary` colour |
| Disclosure | Trailing chevron 14 in `textMuted` | None | Chevron only in settings navigation lists |
| Divider | Hairline inset to label start | None or 1 dp full width | 1 px full width |
| Text input row | Inline right-aligned input for short values (name, number) | Separate outlined field (label above / floating), not inline | Short value: in the label column, left-aligned (C-ROW.8). Long text: label above, full width |
| Switch | System | M3 switch (C-ROW.3) | OptionSwitch |

**C-ROW.3 Switch colours.** iOS: system default (track `accent`, white thumb). Android:
on → track `accent`, thumb `accentContrast`; off → track `surfaceStrong` with
`border` outline, thumb `textMuted`. A white thumb on Android is the iOS look.

**C-ROW.4 Variants.** Info row (no press), navigation row (press, disclosure per
platform), value row (opens selector), switch row (whole row toggles), editable row,
management row (leading art or icon, primary + meta, trailing overflow — one primary
target plus one sibling menu per the interaction contract), expandable row (chevron
rotates 90°/180°, body starts where the label starts: indented only past a lead icon or
logo, and not at all when the opened rows carry their own).

**C-ROW.7 Placeholders and wide controls.** The trailing slot is what is left after the
label, so it holds a value or a short hint. A hint that is clipped ("Or enter a new artist
name") is a defect; shorten it, or move the sentence into the group footer. A date field
needs the full width: place it under the group with its own label and keep the group to
rows whose value fits. Parent and artist search boxes follow the same rule: a labelled
field above or below the group, not a row.

**C-ROW.5 Multiline.** Labels wrap; the trailing value wraps under the label when the
label needs more than 60 % of the width. Leading and trailing items align to the
first line when the row has more than one line.

A subtitle is one line because of its wording. Drop what the label, the value or the
group heading already says, or move further facts into their own rows or an expandable
row. It may still wrap for text a person typed, a longer translation or a larger text
size. Two lines of explanation belong in the group footer, not under a label.

**C-ROW.6 Pick-and-confirm sheets.** A sheet that picks items and shows what will happen
(merge, move, replace) is built from rows, not paragraphs:

- One `RowGroup` holds one select row per choice, each labelled with one word naming its
  role ("Remove", "Keep"). The trailing value names the item by what tells items apart
  (type, year, track count), not by a title they share.
- One footer under the group, at most one short sentence ("Permanent. Affects every
  user's library."). No intro paragraph above the group.
- The outcome is a second group of value rows ("Tracks matched 3") headed "Result"; a
  reason the action is blocked is its footer. Counts are short labels, never a sentence.
- When the choice becomes valid the result appears on its own and the pair the person
  most likely wants is preselected. There is no Preview button.
- The commit lives in the sheet toolbar (C-ACTION.5), not as a button under the rows.

**C-ROW.8 Label column (web, from 1024 of window width).** An editor's rows put the label
in a column of fixed width and the value directly beside it, left-aligned, so the eye never
crosses empty space to match the two. `RowGroup labelWidth` owns it; no screen sets its own.

- Label column 104, one width for every group in the editor. Rows are 42 high, and no row
  is made taller to fill space: a group that is one row short ends one row early.
- No leading icons: the labels already line up. A short number keeps its stepper buttons.
- Only short values. Notes and other long text sit under the groups at full width.
- Below 1024, and in native apps, the same rows are inset grouped rows with trailing values.

**C-ROW.9 A row that sets other rows.** When one choice decides several values (when
something happened sets its status and dates), it is a select row, not a strip of buttons:

- It is the first row of the group it changes, and its value is always the current choice.
  If the person then edits a row by hand, it says so ("Chosen dates").
- The rows it changed are tinted for about a second.
- One line under the group, on a phone too, says what saving will do, in plain words. It does not
  repeat what the rows already show. Nothing is filled in on save that the form did not show first.
- What the person typed wins over what a choice would work out.

## C-FEEDBACK — Loading, empty, pending, error, success, unavailable

#### Card

- Use: loading, empty, pending, error, success and unavailable states.
- Must: no layout shift between loading and loaded, and a refresh never blanks existing content.
- Must: errors appear next to their correction; recoverable errors never open a modal.
- Default: skeletons at final size when the layout is known; one interruption at a time.
- Review: two spinners in one frame.

| State | Placement | Visual |
| --- | --- | --- |
| Initial load, layout known | In place | Skeleton blocks in `surfaceMuted` at the final size (cards, rows, metric tiles). No spinner. |
| Initial load, layout unknown | Centre of the content area, 96 from top | Spinner 24 + `secondary` text "Loading…" after 400 ms (nothing before) |
| Refresh | Keep content; platform refresh control (iOS pull, Android pull indicator, web inline spinner beside the refresh button) | Never blank the page |
| Pending action | In the control (C-ACTION.3) | Width stable |
| Empty (no data yet) | Centre of the area the content would fill | Icon 40 `textMuted` → 12 → `sectionTitle`-sized sentence → 4 → `secondary` explanation → 16 → one secondary button. Max width 360. |
| Empty (filter excludes all) | Same position, compact | One `secondary` line + "Clear filters" text button. No illustration. |
| Field error | Directly under the field | `meta` in `dangerText` + 14 icon; field border `danger` |
| Form / request error | Top of the form, above the first field | Inline banner: `dangerSoft` fill, radius `sm`, 12 padding, icon + one sentence + Retry text button |
| Success | Where the action was | Control returns to idle with a check for 1.5 s, or a toast (Android snackbar bottom, iOS/web toast top or bottom) only for actions whose result is off-screen |
| Unavailable (permission, provider down, offline) | In the section that cannot load | Muted sentence + reason + one repair action. Other sections still render. |
| Artwork missing | In the artwork slot | C-ARTWORK placeholder |

Rules: one interruption at a time; no modal for a recoverable error; errors use calm
copy (CLAUDE.local rule: short, one repair button, technical detail behind a
disclosure); reserve space so success or error does not push content.

## C-LABEL — Badges, status labels and chips

#### Card

- Use: badges (read-only metadata) and chips (interactive filters and toggles).
- Choose: badge when nothing happens on press; chip when it filters or toggles.
- Must: never two chips stacked one above the other on adjacent lines. Keep the status chip on the heading and make the link or action a row.
- Must: a badge has no press state unless it is a link; status never relies on colour alone.
- Default: at most 3 badges on a card, then "+N"; one badge size per surface.
- Review: accent-filled badges for neutral facts, badges that look pressable.

**C-LABEL.1 Badge vs chip.** A **badge** is read-only metadata (genre, format, year,
status). A **chip** is interactive (filter, toggle). They must look different: badges
have no press state and use a quieter treatment; chips have a target and a border or
fill per C-SELECT.3. A badge with `onPress` (link) is a link styled as a badge: give it
a hover/pressed state and a trailing arrow only if it leaves the page.

**C-LABEL.2 Tones.**

| Tone | Use | Visual |
| --- | --- | --- |
| `outline` (default) | Neutral metadata: genres, formats, counts | 1 px `border`, `textSecondary` label, no fill |
| `indigo` / accent | Highlighted metadata the user set (e.g. "Favourite", "In list") | accent 12 % fill, accent label |
| `status-*` (proposed) | Completed / in progress / paused / dropped / error | status colour 12 % fill + status-text colour + 12 icon |
| On-artwork | Over images | `overlay` 60 % black fill, white label, radius pill, no border |

Sizes: `xs` 20 tall (11 label) for dense cards only; `sm` 22–24 (12) default; `md`
28 (14) on detail pages; `tag` 24 fixed. On a single surface use one size.

**C-LABEL.3 Rules.** Max 3 badges in a card, then "+N". Badges never wrap mid-label
(`nowrap`). Status badges always have an icon or a word that conveys the state alone.

## C-HEADING — Page, section, rail, group and list headings

#### Card

- Use: page, section, rail, group and list headings.
- Choose: the level first (C-HEADING table); it decides role, trailing action and spacing.
- Must: a settings page does not repeat the selected menu destination as a second title and subtitle.
- Must: one page title per page.
- Must: one supporting line under a heading or a headline figure. Never stack two subtitles or grey captions; put further facts in tiles or rows.
- Default: sections at the same level use the same role, spacing and trailing treatment; a heading never sits in its own box.
- Review: a subtitle acting as a second title; two grey lines one above the other.

**Decision: these are one pattern with four levels, not separate designs.** They differ
in role and trailing content, not in anatomy.

```
[eyebrow caption]                     (optional)
Title (role by level)          [supporting action]
Subtitle (secondary role, 1–2 lines)  (optional)
```

| Level | Component | Title role | Subtitle | Trailing | Spacing after |
| --- | --- | --- | --- | --- | --- |
| Page | PageHeading / Screen title | `pageTitle` | optional `secondary` | ≤ 2 actions (icon buttons or a toolbar) | 24 |
| Section | PageSection, StatisticsSectionHeading | `sectionTitle` | optional `secondary`, one line, no period-heavy prose | one text action ("See all") or a menu | 12 |
| Rail | RailTitle | `sectionTitle` (phone may step to `cardTitle` + 600) | rarely | "See all" text button or chevron-right on iOS / arrow on Android / link on web | 8–12 |
| Group | GroupHeading | `groupLabel` | footer note instead | none | 8 |
| List header | ListHeader | `pageTitle` on list pages | count + owner in `meta` | list actions (C-TOOLBAR) | 16 |

Rules: a heading never sits in its own box; the leading decorative icon (e.g. the
sparkle circle before "Your Highlights") is optional and only at section level, 32
circle max; the subtitle is a sentence, not a second title. Android top-level titles
left-aligned, iOS per system nav bar, web left in content.

## C-SHEET-NAV — Navigable read-only sheets

> Status: proposed, awaiting maintainer approval. Extends A-EDITOR, which covers editing sheets.

#### Card

- Use: a read-only sheet that opens a second level of content (a drill-down) without leaving the sheet.
- Must: the presenter owns the header. Content never renders its own Back button; it hands the presenter a title and an optional `back` action.
- Must: Back pops one level and keeps the parent's selection and scroll position; Close dismisses the whole sheet. They are separate controls and never swap roles.
- Default: Back is a chevron with no text in the leading header slot, drawn with the same control as Close; the parent's title is only its accessible name. The sheet title names the current level and Close stays in its platform position.
- Review: a Back button below the header, two headings that say the same thing, Close that only goes back one level.

- **Root:** title, optional subtitle, Close. No Back.
- **Second level:** Back (chevron only, accessible name "Back to <parent>"; Apple HIG,
  Toolbars: prefer the standard Back symbol to a text label), the child title
  ("Music Streaks"), Close. One level only; deeper navigation belongs to
  a page, not a sheet.
- **Alignment:** web and Android keep the title where the root had it (A-EDITOR placement).
  iOS centres the title between Back and Close, as in a navigation bar. A platform keeps one
  rule in both states.
- **Dismissal:** the system Back key, scrim tap and swipe dismiss the sheet (Close
  semantics) on Android and iOS. Only the header Back button pops a level. This keeps the
  platform meaning of the system gesture.
- **State:** the parent's scroll offset is restored where the presenter can address its
  scroll view (web). Where it cannot (iOS native sheet), say so in the PR.
- **Size:** header height is a `minHeight`, never fixed, so large text grows it (F-TYPE.5).
- Build it with the shared sheet presenters (`RatingSheet`, `AdaptivePresentationSheet`)
  and `SheetBackButton`; a feature passes `title` and `back` and draws no chrome.

#### Read-only sheet header and actions

Applies to every read-only sheet, drill-down or not (Statistics insight, ranking and export
preview sheets). Added after the export preview shipped with the wrong header and placement.

- Must: the subtitle is one short line a person would say, such as the range and media
  filter ("All Time · All media"). Never a file name, id or path; it must not wrap, because a
  two-line subtitle pushes the header into the sheet's top edge.
- Must: actions that act on the sheet's content (Copy, Share, Download) are passed to the
  presenter as `actions` (`{ key, label, systemImage, onPress, disabled }`). The feature never
  draws its own button row or puts actions above the content.
- Must: actions sit where the platform keeps them, as in A-EDITOR: at the bottom of the sheet,
  never at the top of the body.
  - iPhone Duo and any iOS sheet with the system rail: the rail owns them, as a group at the
    bottom of the rail with Close alone at the top. Order reads top to bottom as the
    least committing action first and the hand-off last: Copy above Share.
  - Other phones and tablets: a bottom bar under the scrolling body, right-aligned, with the
    hand-off (Share, Download) rightmost.
  - Web: the sheet footer, right-aligned, with the hand-off rightmost (Copy, then Download).
- Must: a sheet that has actions opens in a layout where they are visible without scrolling
  (the rail or a bar outside the scroll view); a footer rendered inside the scroll body is not.
- Default: Copy before Share and Download in every placement; the same labels and icons
  on every platform (`doc.on.doc`, `square.and.arrow.up`, `arrow.down.circle`).
- Review: a file name as the subtitle, a subtitle that wraps, Copy or Share above the content,
  actions in the rail's upper group, a hand-built Dialog where `RatingSheet` and the page's
  `renderSheet` already exist.

## C-TOOLBAR — Filter, contextual, bulk and statistics toolbars

#### Card

- Use: filter, sort, period and bulk-action bars.
- Choose: view toolbar (changes what is shown) or selection toolbar (acts on chosen items, only in selection mode).
- Must: bulk actions are absent when nothing is selected, and selection mode swaps the toolbar without moving content.
- Must: a filter toolbar is one line at every width. Labels shorten or end in an ellipsis; controls never wrap to a second line.
- Must: no Clear button in the bar. "Clear all filters" is the last row of the Filters menu.
- Must: its menus open down, under their trigger, and scroll when long (`dropdownPlacement`).
- Must: a view toolbar above a section heading (a stack of titled rows) draws its controls as chips, `<FilterBar above="heading">`; directly above a list or grid it stays plain text, the default `above="list"`.
- Must: a view toolbar has at most three controls: Filters, Status and Sort. Anything else goes inside Filters.
- Default: one control height per bar.
- Review: accent-filled filter triggers, a view toolbar inside a card, a long label where a short one says the same.

**Decision: two archetypes, not five and not one.**

1. **View toolbar** (FilterToolbar, FilterBar, StatisticsToolbar, PeopleToolbar):
   changes *what is shown*. Lives at the top of content, scrolls with it (sticky only
   on web desktop when content is long). Anatomy: `[primary scope select (flex)] 8
   [secondary selects…] 8 [icon buttons: filter, sort, refresh]`. The media
   list is the reference: Filters, Status and Sort as plain text selects on one line, on
   phones too. An unset filter shows its short name ("Status", not "All statuses"), several
   set filters show the first and a count ("Anime +2"), and a page with its own wording
   gives `FilterBar` a shorter `summaryShort` for phones ("Winter 2027" for "Released:
   Winter 2027"). Controls follow C-SELECT.2 trigger sizing; one height for every control
   in the bar.
2. **Selection toolbar** (BulkToolbar, BulkActionBar): acts *on chosen items*. Appears
   only in selection mode, replaces the view toolbar or the app bar: leading Close/X,
   "N selected" in `cardTitle`, trailing actions (icon buttons with labels on web, ≤ 3
   then overflow). iOS: bottom toolbar; Android: contextual top app bar in
   `surfaceStrong` (M3); web: sticky bar at top of the list with `panel` surface.

Statistics' toolbar is a view toolbar with a period select as its scope; it is not a
third archetype.

**C-TOOLBAR.2 What the toolbar sits on.** Plain text controls directly above a heading read
as a second heading line. There, `FilterBar` takes `above="heading"` and uses the C-SELECT.3
chip: 32 high, outlined at rest; filled, with an accent outline and a leading check, once it
narrows the results.
Sort and its direction share one chip and are never marked as selected, because they always
have a value. The menus, sheets, options and labels are the same in both styles, so a page
chooses only the position, never a local chip row. Search uses it above its titled rows.
A page that has chips shows all three controls, as the media list does: a control whose
choices apply to only part of the page narrows to that part (a status leaves only your
library) and is not dropped. The chips stay on one line and long names are shortened.

## C-ARTWORK — Artwork, scrims and placeholders

#### Card

- Use: posters, covers, backdrops, stills, avatars, scrims and placeholders.
- Must: reserve the frame before load.
- Must: the placeholder is the media-type icon on surfaceMuted, not words or a stock image.
- Default: ratios and radius per the table; a bottom gradient scrim only where text sits on art.
- Review: flat dark overlays over a whole image, spinners over art.

| Kind | Ratio | Radius |
| --- | --- | --- |
| Poster (film, TV, book, game cover, comic) | 2:3 | `sm` |
| Square (music, podcast, board game box when square) | 1:1 | `sm` |
| Backdrop / still / episode | 16:9 | `md` in cards, 0 for full-bleed heroes |
| Highlight card (statistics) | 16:9 phone, 3:2 web tile | `lg` |
| Avatar (people) | 1:1 | pill |

- **Reserve the frame** before load (existing media contract).
- **Placeholder**: `surfaceMuted` fill with the media-type icon 32 in `textMuted`,
  centred. The words "Artwork unavailable" are not a
  placeholder; neither is a generic landscape picture. Use the media-type
  icon so the slot still says what it is.
- **Scrim**: a bottom gradient from transparent to 75 % black over the bottom 45 %;
  text on it is white, `caption` eyebrow + `cardTitle` title, 12–16 inset. Use the
  scrim only when text sits on art. Never a flat dark overlay over the whole image.
- **Loading**: native fades in over 150 ms; web keeps lazy-loading. No spinner over art.

## C-MEDIA-CARD — Media cards and rails (validate, do not redesign)

#### Card

- Use: a media item in a grid or rail. Validate the existing card; do not redesign it.
- Must: the same item uses the same card on every surface (docs/architecture/media-card.md).
- Default: title cardTitle up to 2 lines, one subtitle, meta 1 line; press feedback per platform.
- Review: per-card filled buttons instead of quick actions or overflow (C-ACTION.6).

The card's visual language stands (see [media-card.md](media-card.md)). Only these
foundation alignments apply:

- Title `cardTitle` (2 lines), meta `meta` (1 line). On Android use weight 500.
- A card shows one subtitle, on one line. Join related facts into a short phrase
  ("sam, Dec 21") instead of adding a second subtitle, leave out what the row heading
  already says, and put first what must survive on a narrow card. More lines appear only when the viewer adds them to their card
  metadata, or the maintainer approves them for that surface.
- Press feedback per platform (ripple on Android, bounded to the card radius).
- Quick actions use C-ACTION.6.
- Rail spacing per F-SPACE; rail heading per C-HEADING.

## C-CONTENT-ROW — Media content rows

#### Card

- Use: a media item or event shown as a row that leads with artwork (seasons, episodes, issues, history, list items, progress).
- Choose: content row when artwork leads; grouped row (C-ROW) when a label leads.
- Must: one row-level target; secondary actions in a per-row overflow menu.
- Default: not placed inside a grouped container; height follows the art.
- Review: button strips on each row.

**Boundary with C-ROW:** a content row leads with **artwork** and represents a media
item or event; a grouped row leads with a **label** and represents a setting or fact.
A content row is not placed inside a grouped container; it sits on the page or in a
section with dividers or 8 gap.

Anatomy: `[art 2:3 at 48 wide, or 16:9 at 96 wide] 12 [title cardTitle 1–2 lines / meta
line / optional progress bar 4 tall] [trailing: status or overflow]`. Height follows the
art. One row-level target; per-row overflow menu; no button strips.

`CardRow` should not become a family; it is a content-row layout and should be listed
under C-CONTENT-ROW in discovery.

## C-STATS — Statistics presentation grammar

#### Card

- Use: hero sentence, metric tiles, highlight cards and chart cards.
- Must: every chart has a title and a text alternative; series colours come from statisticsPalette and match across platforms and themes.
- Default: label above value; units smaller than the value; at most one accent-coloured number per tile.
- Default: metric tiles hold up to four figures. More than four become one grouped card (C-ROW): label leading, value trailing.
- Review: legends that depend on colour or truncate with no way to read the full name.

**C-STATS.1 One card grammar, three sizes.**

| Element | Anatomy | Type |
| --- | --- | --- |
| Hero | Sentence in `display`, key numbers in `accent`; delta line below in `secondary` with a trend icon and status colour on the word only | `display` |
| Metric tile | Layer 2 tile, 16 padding: `[icon 20 in 40 tinted circle]` then label (`meta`, textSecondary) above value (`metric`). Phone: icon left, text right; web ≥ 840: icon top, text below | label `meta`, value `metric` |
| Highlight card | C-ARTWORK highlight with scrim: eyebrow `caption` ("FIRST PLAY") + title `cardTitle` white | |
| Chart card (InsightFrame) | Layer 1, 16–24 padding: C-HEADING section level (title + one-line subtitle), legend trailing on web or below title on phone, then the chart | title `sectionTitle` |

The label is above the value everywhere (people scan the label to find the number).
Units are smaller than the value (`8 / 10`: "/ 10" in `secondary` size,
textSecondary).

**C-STATS.2 Charts.** Series colours come from `statisticsPalette` per media type and
are the same on every platform and theme. Sequential intensity (heatmaps, rhythm)
uses one hue (accent) from 15 % to 100 %, with "Less/More" legend. Gridlines and axes
in `border` / `textMuted`; axis labels `caption`; no chart backgrounds other than the
card. A donut's centre total uses `metric`. Every chart has a text alternative
(the summary sentence or a table on web).

A chart that compares two distributions draws both with the same hue and the same bar
size: the viewer's at full strength, the comparison faded behind it. The viewer's bars
never fade on hover, and a text legend names both. With nothing to compare, the chart
shows one distribution and no comparison legend.

**C-STATS.3 Platform.** The grammar is brand layer and identical everywhere; only
layout (tile grid columns, legend placement) and press feedback differ.

---

# Maintainer decisions (accepted 2026-12-14)

Accepted design direction for implementation agents. These are not owner sign-offs
on any component and approve no existing implementation.

1. **Android type weights at 500** (F-TYPE.2). 700 Roboto is the most visible iOS
   tell on Android.
2. **Android grouped rows**: values as supporting text and no chevrons (C-ROW.2).
3. **Android FAB** for the one main action per screen, only where a screen already
   has a floating action (for example the statistics filter button).
4. **Web body at 14** (F-TYPE.2), matching the v26.10.29 baseline; 16 for long-form
   reading only.
5. **Placeholder art** uses the media-type icon instead of words or a stock image
   (C-ARTWORK).

Also accepted as direction: **web is a platform of origin** (F-PLAT.7). Shared
components resolve the web treatment on web by default.
