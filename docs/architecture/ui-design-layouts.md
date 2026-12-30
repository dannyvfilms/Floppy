# Floppy layout and composition contracts

How components are arranged into screens. Companion to the
[component contracts](ui-design-components.md) (foundations `F-…`, components
`C-…`). This document adds composition rules (`L-…`), section patterns (`S-…`) and
page archetypes (`A-…`). The card lines (`Must`, `Default`, `Review`) carry the
weight described there, and the same limit applies: this is design direction, not
approval of any existing page.

**Interaction intent and layout are separate axes.** `ui:plan <task>` answers what
the user does and which controls; `--layout` answers how the screen is arranged;
`--compose` answers how one section is arranged.

```bash
npm run ui:plan -- preference --layout settings
npm run ui:plan -- --layout dashboard
npm run ui:plan -- --compose S-INSIGHT
```

Layout grammar (reading order, zones, hierarchy, grouping) is shared. The chrome
around it follows the platform (F-PLAT.4, web F-PLAT.7). Files that implement each
archetype are listed in [design-index.json](../ui/design-index.json).

---

# Part 1 — Composition grammar

## L-HIER — Visual hierarchy

#### Card

- Use: deciding what is prominent on a screen.
- Must: every screen has exactly one primary object, one page title or display line and at most one accentStrong control per viewport.
- Default: produce prominence by position, scale, weight, contrast, colour and only then containers (L-HIER.3).
- Default: the primary action follows the identity it acts on; rare and destructive actions go to overflow or the end.
- Review: two titles saying the same thing, artwork that pushes title and action below the fold, a row of many equal-weight icon buttons.

**L-HIER.1 Every screen has exactly one primary object.** Name it before drawing
anything: "this movie", "my library", "my year in numbers", "notification settings".
The primary object gets the largest type role on the screen (`pageTitle` or
`display`) **or** the largest artwork, never competing versions of both at full
strength. On a detail page the artwork and title are one identity unit (see A-DETAIL),
so they share prominence rather than compete.

**L-HIER.2 Prominence budget.** Per viewport, at most:

| Element | Count |
| --- | --- |
| `display` or `pageTitle` | 1 |
| `accentStrong` filled control (primary action or FAB) | 1 |
| Hero-scale artwork (wider than 50 % of the content width or taller than 40 % of the viewport) | 1 |
| `sectionTitle` headings | as many as sections; they are all the same level |
| Accent-coloured data emphasis | 1 per section |

If a design needs two of a "1" row, one of them is not primary; demote it.

**L-HIER.3 How prominence is produced, in order of preference.** 1) Position (first in
reading order, top-left in LTR, top on phones). 2) Scale (type role step, artwork
size). 3) Weight. 4) Contrast (text → textSecondary → textMuted). 5) Colour (accent).
6) Containers. Reach for the next tool only when the previous ones are exhausted.
Containers are last: a box around something makes it *separate*, not *important*.

**L-HIER.4 Secondary information is visibly secondary.** Metadata, provenance,
counts, timestamps and explanations use `secondary`/`meta` roles and muted colour, and
sit after the thing they describe. If metadata is set at the same size and weight as
the title (a common failure in statistics tiles and detail facts), the hierarchy is
flat; fix the roles, not the layout.

**L-HIER.5 Actions follow the object.** Primary action directly after the identity it
acts on (title block or hero), secondary actions beside it at lower prominence, rare
or destructive actions in an overflow menu or at the end of the page. Never put the
primary action above the identity, or far away in a footer, on a detail or dashboard
page. (Editors and sheets follow platform placement instead; see A-EDITOR.)

## L-GROUP — Containers and grouping

#### Card

- Use: deciding whether content needs a container.
- Choose: proximity, then section, then divider, then grouped surface, then card (L-GROUP.1).
- Must: one container level; no cards in cards or grouped surfaces in grouped surfaces.
- Default: a card only for a single target, a comparable peer in a grid or rail, or a chart frame.
- Review: more than half the viewport is borders and fills, or several boxes each holding one fact.

**L-GROUP.1 Decision ladder.** For any set of related content, pick the first that
works:

1. **Proximity only** (no container): items that are obviously one thing — a title
   and its meta, a heading and its paragraph, a rail of cards. Default.
2. **Section** (heading + content, no surface): a named part of a page. Separation
   comes from F-SPACE section gap (24 / 32) and the heading.
3. **Divider**: a list of peers on the same surface (rows, episode list). Prefer
   spacing on Android (F-PLAT.4) and dividers on iOS/web.
4. **Grouped surface** (C-ROW container): settings-like label/value rows and
   controls that need a shared touch area.
5. **Card** (layer 1): a self-contained object the user can act on as a whole, or a
   visualisation that needs its own frame (chart card, metric tile, media card).

**L-GROUP.2 Card test.** A card is justified only if at least one is true: (a) the
whole card is one target; (b) it is one of several comparable peers laid out in a
grid or rail; (c) it frames a chart or visual whose edges would otherwise be unclear.
A paragraph, a single fact, a heading or a form section is not a card.

**L-GROUP.3 One container level.** A card does not contain cards. A grouped surface
does not contain grouped surfaces. Inside a container, sub-groups use spacing (12–16)
and an optional `groupLabel`, never another border. Statistics metric tiles inside a
statistics section are the one allowed layer-2 case (F-SURFACE.2).

**L-GROUP.4 No redundant headings.** A heading names a group only when the group's
content does not already name itself. A section titled "Details" containing a grouped
surface titled "Details" is one heading too many. A card whose content is one chart
with its own title needs no section heading above it.

**L-GROUP.5 Over-segmentation.** If more than half the viewport is borders and
backgrounds rather than content, or if three or more adjacent boxes each contain one
or two facts, merge them into one section with rows or a fact grid (S-FACTS).

## L-SURFACE — Who paints the surface

#### Card

- Use: composing a page, section or sheet out of shared components.
- Choose: the component that owns one set of related content paints its background, border, radius and inset; a page or layout wrapper paints none (L-SURFACE.1).
- Must: a wrapper that only arranges children adds no background, border, radius or padding of its own.
- Must: never recolour a component from its parent to make it show up; remove the extra surface or tell the component it is embedded (L-SURFACE.2).
- Default: a section needs a heading and spacing, not another card.
- Review: two rounded boxes around the same content, a `surfaceStrong` or `surfaceDim` palette override in a page file, or a frame showing only one empty border between page and content.

**L-SURFACE.1 One owner per region.**

| Part of the screen | Owns | Paints |
| --- | --- | --- |
| Page (screen, provider page, settings column) | identity, navigation, order, gaps, outer inset | nothing |
| Section (SettingsCard, RowGroup, chart card) | one set of related content | one surface at layer 1 (F-SURFACE.1) |
| Control inside a section | its own hit area | layer 2 fill |
| Sheet or dialog | the floating layer | layer 3; its sections follow L-SURFACE.2 |

A heading outside a surface belongs to the section, not to a card of its own.

**L-SURFACE.2 The same component in another place.** Use the component's own switch,
never a parent palette override.

| Where it sits | SettingsCard | RowGroup / GroupSurface | SetupGuide |
| --- | --- | --- | --- |
| Directly on a page | framed (default) | default | default |
| Inside another section | `framed={false}` | not allowed; use rows of the outer group | `guide.bare` |
| Inside a sheet or dialog | framed, on the sheet canvas | default | default |
| Server-owned body mounted beside it | `framed={false}` | not applicable | not applicable |

**L-SURFACE.3 Allowed nesting.** Only when the inner box is a different kind of thing
from the outer one: a metric or artwork tile inside a statistics section
(F-SURFACE.2); a value to copy or a code block inside its instructions; a text
input or toggle row drawn as a control. Anything else needs a sentence at the code
saying why, and a before/after frame in the PR.

Good: provider page (no surface), then tabs, then one card per section.
Bad: provider page card, holding tabs and section cards.

## L-NAV — Secondary navigation

#### Card

- Use: moving between related views below a page title.
- Choose: by what it controls and how many there are: destinations with their own URL, tabs; 2 to 4 short options that redraw one section, a segmented control inside that section (C-SELECT); actions on the current view, a toolbar or buttons, never tabs (L-NAV.1).
- Must: navigation sits at the scope it controls and outside every surface whose content it replaces.
- Must: the selected item is visible without scrolling by hand, has a non-colour indicator and is announced as selected.
- Must: every destination keeps its URL, deep link and back behaviour.
- Must: one visible Back per screen. Where the rail or bar shows Back (iPhone Duo), neither the page nor a step inside it draws another, and the rail's Back leaves the step first (L-NAV.2).
- Default: a row that does not fit scrolls sideways and fades at the clipped edge; nothing is hidden behind "More".
- Review: tabs inside the card they switch, a segmented control with five or more segments or unequal long labels, the current tab off screen.

**L-NAV.1 Choosing.**

| Situation | Control | Where |
| --- | --- | --- |
| Views of one object, each with a URL (provider tabs) | `Tabs` | page level, under the identity, on the page background |
| 2 to 4 short views of one section | segmented control | inside that section |
| Destinations of the app | Sidebar or platform tab bar | chrome |
| Commands | toolbar, buttons, menu | beside what they change |

Provider pages have up to six destinations with long labels, so they use `Tabs` at
every width, including providers with fewer, so that all providers behave alike.
Floppy has no shared segmented navigation control; do not build a local one.

**L-NAV.2 Back.** The shell owns Back. A step inside a page (rating one title at a
time, a wizard step) uses `PageBack`, which knows the device:

| Device | Who shows Back | What it does inside a step |
| --- | --- | --- |
| iPhone Duo with its rail | the rail; `PageBack` draws nothing | ends the step, then leaves the page |
| iPhone Duo top row pose, other iPhones | `PageBack` in the page; the edge swipe also works | the same |
| Android | `PageBack` in the page; the system Back also works | the same |
| Web | `PageBack` in the page; the adapter handles browser Back | the same |

`Screen` applies the same rule to its header Back. Sheets follow C-SHEET-NAV.
Beside tabs, `PageBack compact` is the chevron alone at the start of their row.
Do not leave a row behind when Back is hidden: a counter or status that shared the
row belongs beside the tabs or the control it describes.

## L-SPACE — Spatial rhythm

#### Card

- Use: alignment and vertical rhythm of a page.
- Default: one left content edge; full-bleed heroes and rails break it on purpose and the first rail item still starts on it.
- Default: one section gap per page.

Builds on F-SPACE (`inner < between < section`).

- **Alignment axis.** Every screen has one left content edge (page margin). Headings,
  body text, the first card of a rail, grouped surfaces and toolbars all start on it.
  Only full-bleed elements (hero backdrops, rails that scroll edge to edge) break it,
  and they break it on purpose: a rail scrolls to the screen edge but its first item
  starts on the content edge.
- **Vertical rhythm.** Section gap 24 `compact` and `medium`, 32 from `expanded` (F-SPACE); heading-to-content 8–12;
  between peers 12 / 16. Never mix two different section gaps on one page.
- **Right edge.** On wide layouts, trailing actions and section actions align to the
  content's right edge, not the window's.

## L-WIDTH — Content width classes

#### Card

- Use: any responsive decision.
- Must: a desktop page is not the phone list stretched. A list of short rows (a directory or collection) becomes a grid of wide items, two across and read left to right, from 600 of content width (never two separate lists with half the items each); a form stays one column, or two related groups side by side (L-COLUMNS).
- Must: classify by measured content width (after sidebar, safe areas and hinge), never by device name.
- Default: compact below 600, medium 600–839, expanded 840–1199, wide from 1200; sheets and narrow panes are compact.
- Must: a group of label and value rows is at most 720 wide on any page, not only on forms. More room goes to a second group beside it (L-COLUMNS), never to a longer gap between a label and its value.
- Default: maximums 680 reading, 720 forms, 1440 dashboards, 1280 detail.

Responsive decisions use the **measured content width** (the post-inset container: the
window minus sidebar/rail, safe areas and Duo hinge per `device-poses.md`), never the
device name. A Duo half, an iPad in split view and a narrow browser window are all
"compact" if their content is narrow.

| Class | Content width | Typical | Columns for page layout |
| --- | --- | --- | --- |
| `compact` | < 600 | phone, Duo half, narrow pane | 1 |
| `medium` | 600–839 | large phone landscape, small tablet, Duo open portrait | 1, or 2 when one column is supporting (≤ 320) |
| `expanded` | 840–1199 | tablet, laptop with sidebar | 2 (primary + supporting) |
| `wide` | ≥ 1200 | desktop | 2, content capped (below) |

**Maximum widths** (web and tablets): reading text 680 (≈ 70 characters at 14–16 px);
forms and settings 720; dashboards and grids 1440; detail pages 1280 for the primary
column + supporting column. Centre or left-align the capped content consistently per
archetype (left-align beside the sidebar on web; centre on tablets without one).

**Constrained panes** (a sheet on tablet, a sidebar panel, a Duo half): treat as
`compact` even if the device is large. Components inside sheets never ask for the
window width.

## L-COLUMNS — Two groups side by side

#### Card

- Use: two related groups of short rows, in an editor or on a page.
- Must: `GroupColumns` places them; it measures its own width, so a narrow dialog on a wide screen stacks. Stacked order is the reading order.
- Must: grouped rows on a desktop page go side by side when there are two related groups. A group on its own stops at 720 and leaves the rest empty (L-WIDTH).
- Must: rows keep their height. Never stretch a row or add an empty one to level the columns.
- Default: two columns at most, equal in width, 24 apart, sharing a top edge; each at least 288, or 320 with touch rows. Both have a group label or neither does.
- Default: in an editor both columns hold the same number of rows, or differ by one. Rows that come from data may differ more.
- Look for: a group stretched across a desktop page, groups stacked with room beside them, one column running well past the other, a value far from its label, long text squeezed into a column.

Split by meaning first: what happened on the left, details about it on the right. On a
page, the overall figures go on the left and their breakdown on the right. Then move the
rows that fit either side until the counts match. Long text, notes and actions go under
both columns at full width. The rows themselves follow C-ROW.8.

## L-DENSITY — Density and responsive change

#### Card

- Use: what changes when width shrinks or grows.
- Choose: reflow, reduce columns, move secondary information, collapse, then drop redundant decoration, in that order.
- Must: never remove information or a permitted action, and never shrink touch targets below the platform minimum.
- Default: growing adds whitespace or columns of peers, not wider text or bigger artwork.

When width shrinks, adapt in this order (stop at the first that fits):

1. **Reflow**: wrap toolbars and chip rows, fact grids drop columns, text wraps.
2. **Reduce columns**: grids recompute from item minimum width (A-BROWSE), two-column
   pages stack supporting below primary.
3. **Move secondary information**: a supporting sidebar becomes sections after the
   primary content; metadata moves under the title instead of beside it.
4. **Collapse**: secondary filters into one Filter button and sheet; secondary
   actions into overflow; long lists into "See all".
5. **Remove redundant presentation**: drop decorative icons, duplicated counts,
   eyebrow captions. Never remove information or a permitted action (feature loss).

When width grows, do the reverse, but **never stretch**: beyond the class maximum, add
whitespace or columns of *peers*, not wider text or bigger artwork.

Targets: density never reduces a touch target below 44 pt / 48 dp on touch platforms.
Web desktop may be denser (F-PLAT.7) because the pointer is precise.

---

# Part 2 — Section patterns

Reusable building blocks. Archetypes are assembled from these.

## S-HEAD — Heading, subtitle, content, contextual action

#### Card

- Use: a named section with at most one contextual action.
- Default: action trailing on the title baseline; subtitle below on compact, optionally inline from expanded.
- Must: the section follows C-HEADING; a long translated title wraps and the action stays on the first line.

```
compact                                   expanded / wide
Section title            See all ›        Section title  subtitle text…        See all
Subtitle, one line (optional)             ───────────────────────────────────────────
[content]                                 [content]
```

- Heading per C-HEADING. Action is a text button (web: link) aligned to the title's
  baseline, trailing. At most one action; more go in an overflow beside it.
- On `expanded`+ a short subtitle may sit inline after the title (`secondary`,
  textMuted); on `compact` it goes below.
- Long translated titles wrap; the action stays on the first line, trailing.

## S-HEAD-SELECT — Heading paired with a selector or filter

#### Card

- Use: a heading with a selector or filter that changes only this section.
- Default: the section trigger (C-SELECT.2): the compact `ToolbarMenu`, which is `StatisticsMenu` (system Liquid Glass menu) on iOS, never a filled toolbar trigger or a local pill; on compact it moves to its own line.
- Must: Statistics sections (Top Content, Top Interests) and the Related titles picker use that one component, with the same props and theme palette, so they look and act the same.
- Must: a selector that changes the whole page is a view toolbar (C-TOOLBAR), and the title is never shrunk to fit.
- Must: a section of charts or comparisons outside Statistics uses the same heading, `StatisticsSectionHeading`: icon badge, title, one-line subtitle, and the section's selector as a chip in the trailing slot. Never a standalone field above the section.

Used by Home shelves ("In Progress · Recent ▾"), detail child lists (sort), statistics
sections and the Ratings page's Agreement tab ("Rating Comparison · All Media ▾").

- The selector is **part of the heading line** when it changes only this section's
  content: title, then a quiet select trigger (C-SELECT.2 in-row style: no fill,
  `secondary` colour, chevron). Do not use a filled toolbar trigger in a section
  heading.
- When the selector changes the whole page, it is a page toolbar (C-TOOLBAR view
  toolbar), not part of a section heading.
- `compact`: title on line 1, selector on line 2 if the combined width exceeds the
  line. Never shrink the title to fit.
- Platform: iOS opens a native menu; Android a dropdown menu; web a popover. The
  trigger looks the same quiet way on all three.
- **Trailing accessory slot**: the heading owns one trailing slot, and the
  section's primary selector goes there. A page never places a standalone selector
  above or beside a section instead of in its heading. Give the heading an explicit
  title even when the section is the only thing on the page.
- **Second selector** (proposed): a section with two selectors (for example Rank by and
  Group by) keeps the primary one in the trailing slot and puts the other on a
  secondary line directly under the heading, right-aligned to the primary trigger and
  introduced by a short secondary label ("Group by"). Both lines stay inside the
  heading block so the list below starts after one gap. Do not add a third selector;
  past two, the choices belong in a filter sheet (C-TOOLBAR).
- **Responsive** (proposed): the secondary line is the same on every width. On
  `compact` the primary trigger also drops to its own line when it does not fit
  beside the title, and the title is never shrunk or truncated to make room.
- Build it with the shared heading's accessory props, not with a local row.
- Placement: the trigger sits at the trailing end of the heading line, aligned `end`. Related titles on a detail page is this heading (`Related titles` + the category picker) above its shelves.

## S-SHELF — Media shelves and related content

#### Card

- Use: media shelves and related content.
- Default: heading plus one rail of the existing media card at fixed widths per width class; last card cut off on touch.
- Must: an empty Home shelf is hidden; related content reuses the same card design.
- Must: related content is a horizontal rail per category, picked with the section trigger (S-HEAD-SELECT), never a grid.
- Must: phone widths and touch screens show no scroll arrows; the row is swiped and the cut-off card signals it.
- Must: a collapsible row is toggled by tapping its title, with no separate button; the chevron shows beside the title only while collapsed. A title that links elsewhere does not collapse.
- Review: web rails are keyboard scrollable; a mouse on a wider screen also gets arrows.

- Shelf = S-HEAD (or S-HEAD-SELECT) + one horizontal rail of media cards (C-MEDIA-CARD).
- Card width is a fixed step per width class, not a fraction of the screen:
  poster 2:3 cards 112 (compact) / 136 (medium) / 152 (expanded) / 168 (wide); square
  cards same widths; 16:9 cards 240 / 280 / 300 / 320. Gap 12 / 16.
- The last visible card is cut off (≈ 30–50 % showing) on touch platforms to signal
  scrolling. On web with a mouse, from 640 wide, the heading carries previous and next
  arrows and the rail is keyboard scrollable; cut-off is still preferred. Phone widths,
  touch screens and the native apps have no arrows.
- First card starts on the content edge; the rail scrolls to the screen edge.
- Empty shelf: hide the shelf entirely on Home; on a detail page show S-OPTIONAL.
- Related content on detail pages uses the same shelf, never a different card design.
- Must: related content on a detail page is one shelf per category, each a horizontal `Rail` (web `Rail.web`, native windowed rail) of `MediaCard`s at the shelf step; never a wrapped grid with Show more. Steam DLCs are a 16:9 shelf of the same kind. The category picker follows S-HEAD-SELECT.

## S-IDENTITY — Artwork with metadata, ratings and actions

#### Card

- Use: artwork with title, facts, actions and ratings.
- Default: order is identity, facts line, primary action, secondary actions, the user's state, public scores, synopsis.
- Default: primary action full width on compact, inline after the facts from expanded.
- Must: artwork keeps its ratio (C-ARTWORK).
- Must: the progress, public score and rating cards share one type: the top line is 18 semibold ("7.9", "Rate this show", "Your Progress") and the second line matches the vote count (12, or a 20 pt row of stars or the bar).
- Must: a season's picker leads the date line under the title; it never takes a row of its own.

The core of every detail page and many rows.

```
compact (poster)                     expanded (poster)
┌────────┐ Title (pageTitle)          ┌──────────┐  Title (pageTitle)
│ poster │ 2024 · 2h 47m · PG-13      │          │  2024 · 2h 47m · PG-13 (secondary)
│ 2:3    │ (secondary)                │  poster  │  [Primary]  [◇][◇][◇] [⋯]
│ 112w   │                            │  2:3     │  [score tiles] [your rating]
└────────┘                            │  240w    │  Synopsis (body, ≤ 680)
[ Primary action — full width ]       └──────────┘
[◇][◇][◇][⋯]  secondary
[score tiles, scroll]
Synopsis (3 lines + Read more)
```

Order is fixed everywhere: **identity (art + title) → facts line → primary action →
secondary actions → user's own state (rating, progress) → public scores → synopsis**.
Art top-aligns with the title block. On `compact`, the primary action is full width
under the identity (as on mobile); on `expanded`+ it sits inline after the facts.

## S-INSIGHT — Numbers with charts and explanation

#### Card

- Use: numbers with charts and explanation.
- Default: number or sentence first, then the chart, then the breakdown; metric tiles 2, 3 and 4–5 across by width.
- Must: every chart has a title saying what it answers (C-STATS).
- Review: more than one unrelated chart in a card, holes in the tile grid.

```
Section title                        [period ▾]
One-sentence explanation (secondary)
┌ metric ┐┌ metric ┐┌ metric ┐             ← tiles: label above value (C-STATS)
[ chart ......................... legend ]  ← one chart card
"Thursdays are your busiest day." (secondary)  ← takeaway, optional
```

- Lead with the **number or sentence**, then the chart that explains it, then the
  breakdown. A chart never appears without a title that says what it answers.
- Metric tiles: 2 columns `compact`, 3 `medium`, 4–5 `expanded`+. Equal width.
  An odd tile out on `compact` spans full width rather than leaving a hole.
- One chart per card. Two charts belong together only when they share an axis or
  answer the same question (e.g. hours by type donut + its legend table).

## S-METRIC-DETAIL — One headline metric with supporting facts and ranked content

> Status: proposed, awaiting maintainer approval.

#### Card

- Use: the drill-down for a single metric (a streak, a total, a score): one primary figure, supporting facts, then the ranked content behind it.
- Default: primary metric, then a hairline, then supporting metrics, then a breakdown or ranked list under its own S-HEAD-SELECT heading.
- Must: one primary metric per view; every figure has a label above it (C-STATS) and tabular figures (F-TYPE.6); a fact with a date range shows the range as its own line, not joined to the figure.
- Review: facts strung together with middle dots, the same count shown in a heading and its rows, two figures competing for the hero size.

```
Current streak                       ← label (meta)
4 days                               ← hero figure + unit (display / cardTitle)
Dec 10 – Dec 13, 2026                ← date range (secondary)
────────────────────────────
Longest streak                       ← supporting metric, same label/value/range shape, one step down
9 days
Dec 1 – Dec 9, 2026
Active days     Latest activity      ← metadata pairs, label above value, wrap on narrow widths
14              Dec 13, 2026
[ Ranked Streaks      Rank by ▾ ]    ← S-HEAD-SELECT heading, second selector on its own line
rows…
```

- The primary metric is the only text at `display` size. Its unit sits beside it at
  `cardTitle`. Supporting metrics use `cardTitle` values; metadata pairs use `body`.
- Label, value and range always stack in that order and share a left edge. Pairs wrap
  to one column on narrow widths instead of shrinking.
- Ranked content states what it is ranked by in its heading subtitle, and rows do not
  repeat the sort value beside the count they already show.
- A sheet titled "Music Streaks" does not open with a second "Music Streaks" heading;
  the first element under the header is the primary metric.

## S-ROWS — Grouped settings and management rows

#### Card

- Use: grouped settings and management rows.
- Default: the group label is the only heading; consequences in a footer note; one add action; destructive rows last in their own group.
- Must: rows follow C-ROW.

C-ROW in a section. Section heading is the `groupLabel` above the surface (no extra
`sectionTitle`). A footer note explains consequences under the surface. One add
action per collection, at the top of the group as a row ("Add…") or in the heading
action slot. Destructive rows last, in their own group (see A-SETTINGS).

## S-FACTS — Facts and metadata

#### Card

- Use: facts and metadata.
- Default: list or two-column grid on compact, up to 4–6 columns from expanded; uncontained.
- Must: missing facts are omitted, not shown as "Unknown" or a dash, unless the absence means something.

- `compact`: a grouped list of label/value rows, or a two-column fact grid when every
  value is short.
- `expanded`+: a fact grid of up to 4–6 columns (label `meta` textMuted above value
  `secondary`/`body` text), as on the desktop detail page under the synopsis.
- Facts are uncontained (no card) unless they are a self-contained aside in the
  supporting column (A-DETAIL). The desktop "Details" side card with one fact per row
  ("Budget $190,000,000") is acceptable as a supporting-column group, not as a card per
  fact.
- Missing facts are omitted, never "Unknown" or "—" unless the absence is meaningful.

## S-OPTIONAL — Optional, empty and partially populated sections

#### Card

- Use: optional, empty and partially populated sections.
- Choose: omit when nothing can be done; keep heading with one quiet action when the user can fill it; render partial data at its natural size.
- Must: never show an empty card frame, and one failed section does not stop the others.

| Situation | Treatment |
| --- | --- |
| Optional section with no content and nothing the user can do | Omit the section entirely (heading included) |
| Empty but the user can fill it (notes, rating, lists) | Keep the heading; one `secondary` line + one quiet action ("Add a note") |
| Partially populated (2 of 6 facts, 1 related item) | Render what exists at its natural size; do not stretch one item to fill the row or show placeholders for the rest |
| Loading | Skeleton at the final size (C-FEEDBACK) |
| Failed to load | C-FEEDBACK "unavailable" inside the section; other sections render |

Never show an empty card frame.

---

# Part 3 — Layout archetypes

Six archetypes cover Floppy. Each lists: goal and reading order, zones, proportions,
components, width adaptation, missing/long content, variants, platform chrome,
anti-patterns, acceptance, references.

## A-DETAIL — Detail and identity pages

#### Card

- Goal: what is this, where am I with it, and what can I do?
- Zones: hero, identity and primary action, then primary column (synopsis, parts, history, notes) with supporting column (facts, providers), then related shelves.
- Adapt: supporting column becomes sections after the primary content on compact; pick the variant by available art, not media type.
- Must: on a 390 × 844 phone the title and primary action are visible without scrolling.
- Must: on a phone a cover-led header centres the cover and puts the title under it, full width. A title is never squeezed into a column beside the cover.
- Default: primary column at most 840, supporting 280–360.
- Review: scores larger than the primary action, a card per fact, the same title three times, an upscaled cover as backdrop.

**Question.** "What is this, where am I with it, and what can I do?" Reading order:
identity → my state and primary action → what it is about → its parts (seasons,
tracks, issues) → context (facts, people, related).

**Zones.**

```
expanded / wide (web, tablet)
┌──────────────────────────────────────────────────────────────────┐
│ HERO (optional backdrop, full-bleed, ≤ 60 vh)                     │
│  ┌art┐  clear logo or Title · facts line                          │
│  │   │  [Primary][◇ ◇ ◇ ⋯]   [my rating][scores]                  │
│  └───┘                                                            │
├────────────────────────────────────────────┬─────────────────────┤
│ PRIMARY COLUMN (≤ 840)                      │ SUPPORTING (280–360)│
│  Synopsis                                   │  Facts (S-FACTS)    │
│  Parts: seasons / episodes / tracks         │  Where to watch     │
│  My history                                 │  Studios, genres    │
│  Notes                                      │  Collection         │
├────────────────────────────────────────────┴─────────────────────┤
│ RELATED (S-SHELF, full width): collection, recommendations, cast  │
└──────────────────────────────────────────────────────────────────┘
compact: HERO → identity (S-IDENTITY) → Primary → my state → synopsis →
         parts → facts → related shelves → secondary facts
```

**Proportions.** Hero art: poster 240 wide on `expanded`, 280 on `wide`; 112–160 on
`compact` centred above the title, or the backdrop variant below. Primary column : supporting
≈ 2.5 : 1. Supporting column never exceeds 360.

**Variants and selection.**

| Variant | Use when | Hero |
| --- | --- | --- |
| `backdrop` | A 16:9 backdrop **and** a clear logo or strong title exist (films, TV, games with art) | Full-bleed backdrop with bottom scrim; clear logo replaces the title text (title stays as accessible text); poster beside on `expanded`+, hidden on `compact` (backdrop + logo carry identity, as on mobile) |
| `poster` | Portrait art, no usable backdrop (books, comics, manga, board games) | No full-bleed image; surface-coloured header; poster 2:3 beside the title; on `compact` centred above it |
| `square` | Music albums, podcasts, artists | Square art 1:1 beside title (compact: 160 centred above title is acceptable for albums) |
| `person` | People, artists as people | Round or 2:3 portrait 120–160; name `pageTitle`; known-for shelf first in parts zone; biography is A-READ text (≤ 680, 4 lines + More) |
| `text-first` | Art missing, tiny, or secondary to information (custom items, YouTube channels with only an avatar) | No hero; small art 64 beside title or media-type placeholder (C-ARTWORK); information leads |

Choosing at runtime: pick by **available art**, not media type. A film without a
backdrop uses `poster`; a book with a wide cover uses `poster` still (2:3 frame,
contain). Unusual aspect ratios are fitted in the variant's frame with `contain` on a
`surfaceMuted` background; never crop a cover to the wrong ratio by more than 10 %.

**Parts zone** (DetailChildren, DetailEpisodeCards, DetailIssueCards): heading with
count and sort (S-HEAD-SELECT); content rows (C-CONTENT-ROW) on `compact`; a grid of
16:9 episode cards on `expanded`+ is acceptable; seasons as a shelf when > 3.

**Missing or long content.** No synopsis → omit the section, facts move up. Very long
titles wrap in full; detail pages never truncate a title (F-TYPE.5).
Many seasons → shelf. Many cast → shelf with "See all". Unknown runtime → omit from the
facts line, never "0m".

**Editor sheet by platform.** iPhone: top toolbar (Cancel, centred title, regular primary). Closed Duo: the system rail holds Close and a checkmark primary and the header is the title alone. Android: the title sits left under the handle, and Cancel and the primary are text buttons in a footer at the bottom right, confirm rightmost, the primary in the accent colour. Web: footer, right-aligned, primary rightmost. `AdaptivePresentationSheet` implements all four; a feature passes `cancelLabel` and `primaryAction` and draws none of it.

**Platform chrome.**
- iOS: backdrop runs under a transparent nav bar (existing `artworkBleed`); back
  chevron and actions float over the art on a material; title appears in the nav bar
  once the identity scrolls away.
- Android: backdrop under a transparent top app bar that turns `surface` on scroll;
  back arrow; overflow `more_vert`; the primary action stays inline (Check-in); a FAB
  only where the page already has a floating action (C-ACTION.2).
- Web: the hero is in the page (no floating bar over it); the sidebar stays; actions
  have tooltips; the poster and backdrop carousel arrows appear on hover; facts and
  supporting column are text-selectable; links to people and studios are real links.

## A-BROWSE — Home, library and discovery

#### Card

- Goal: Home picks what is next, Library finds and manages, Discover finds new things.
- Zones: Home is stacked shelves; Library is title, view toolbar and one results area; Discover is shelves then a grid.
- Adapt: width changes column count (from a minimum item width) and toolbar collapse, never card design.
- Must: Home and Library show identical cards for the same item; selection mode swaps toolbars without moving the grid.
- Default: grid for media, list for text-led items, table only for comparisons from expanded.
- Review: shelves used for a complete collection, fixed 2-column grids on wide screens, a filter row and bulk bar together.

**Question.** Home: "what should I pick up next?" (preview, curated). Library: "find
and manage things in my collection" (complete, controllable). Discover: "find new
things" (curated + search). Same visual language (cards, headings), different
structure.

| | Home | Library | Discover |
| --- | --- | --- | --- |
| Structure | Vertical stack of shelves (S-SHELF) | One results area with a view toolbar | Shelves, then a grid on "See all" |
| Header | Minimal: no page title on native (the shell is the title); web may show none | `pageTitle` (media type) + count (`meta`) + view toolbar | `pageTitle` + search |
| Filters | Per-shelf selector (S-HEAD-SELECT) | Page view toolbar (C-TOOLBAR) | Category chips |
| Selection / bulk | None | Selection mode + selection toolbar | None |
| Results | Rails | Grid, list or table (below) | Rails, grid |

**Result presentation choice.**

| Use | When |
| --- | --- |
| Grid | Default for media; artwork is the fastest way to recognise items |
| List (C-CONTENT-ROW) | Items are text-led (podcast episodes, history), or `compact` with progress controls |
| Table | Web/`expanded`+ only, when the user compares columns (dates, scores, progress); mirrors as a list on `compact` |
| Shelves | Previews of several queries; never for a complete collection |

**Grid columns** come from item minimum width, not a fixed count:
`columns = floor((contentWidth + gap) / (minCardWidth + gap))` with poster
`minCardWidth` 104 (compact, gives 3 on most phones), 136 (medium+), 152 (wide); gap 12
/ 16. Cards stretch to fill the remainder (max +20 %), never a ragged right edge.

**Header density.** The view toolbar sits directly under the page title (12 gap) and
does not stick on phones; on web wide it may stick under the global header with a
material background. Count and sort summary live in the toolbar line, not as a second
heading. In selection mode the selection toolbar replaces the view toolbar in place
(no layout jump).

**Missing or long content.** Empty library (nothing ever added): C-FEEDBACK empty with
one action ("Search to add"). No matches: compact empty with "Clear filters". Long
titles: 2 lines on cards. Missing art: C-ARTWORK placeholder in the same frame.

**Platform chrome.** iOS: search in the nav bar / shell; bulk actions in a bottom
toolbar. Android: top app bar with search; contextual app bar in selection mode;
pull-to-refresh indicator. Web: sidebar nav; table view available; hover reveals card
quick actions but they remain keyboard-focusable; Cmd/Shift-click for range selection
in selection mode; cards are links.

## A-DASH — Analytical dashboards (Statistics)

#### Card

- Goal: tell the story of the user's media life: headline, key numbers, memorable artwork, patterns, rankings.
- Zones: view toolbar, headline sentence with highlights, metric tiles, asymmetric chart cards, full-width history and rankings.
- Adapt: one column with a highlight carousel and 2-up tiles on compact.
- Must: every chart has a title, a one-line reading guide and a text alternative.
- Default: one display sentence per page; summary first and drill-down for the full list.
- Review: a grid of identical title-and-number cards, three equal chart cards in a row, a long stretch with no artwork or sentence.

**Question.** "What does my media life look like?" It is a **story about the user's
taste**, not a report. Reading order: the headline sentence → a few key numbers → the
memorable moments (artwork) → patterns (charts) → rankings and breakdowns (drill-down).
This describes the existing information architecture; it is not a redesign.

**Zones.**

```
wide (web)
[view toolbar: period ▾  media ▾  compare ▾  ⟳]                   (right-aligned)
┌ HEADLINE (display sentence) ─────────┐ ┌ highlight ┐┌ highlight ┐┌ highlight ┐
│ "You've spent 2,880 hours with 11…"  │ │  artwork  ││  artwork  ││  artwork  │
│ delta line                           │ └───────────┘└───────────┘└───────────┘
└──────────────────────────────────────┘
[metric][metric][metric][metric][metric]                       ← S-INSIGHT tiles
[ chart card (2/3) ............... ] [ chart card (1/3) ..... ]   ← asymmetric
[ full-width chart card: activity history ....................... ]
[ rankings: shelf or table ....................................... ]

compact
[period ▾ (flex)] [filter] [⟳]
HEADLINE sentence
highlight carousel (one card, page dots)
metric tiles 2-up
chart cards full width, one per section
rankings as rows / shelves
```

**Layout rules.**
- **Asymmetric pairs** on `expanded`+: a chart that needs width (rhythm, history
  heatmap) takes 2/3 or full; a compact chart (donut, small bar) takes 1/3. Never
  three equal chart cards in a row; never pair two wide charts.
- **Full-width sections** for time series (activity history) and rankings tables.
- **Artwork** is the consumer warmth: highlights and rankings show covers. A
  dashboard section without any artwork or headline sentence for more than one
  viewport feels clinical; interleave.
- **Numbers**: one `display` sentence per page; `metric` values in tiles; chart
  centres use `metric`. Everything else is `secondary`/`meta`.
- **Colour**: media-type series colours from `statisticsPalette` only for media-type
  breakdowns; single-hue accent ramps for intensity; status colours only for deltas
  (up/down) and only on the word or arrow.
- **Descriptive headings**: chart titles say what it shows ("Activity Rhythm"), the
  subtitle says how to read it in one line ("Each cell is one day. Brighter means
  more."), an optional takeaway sentence says what it means.
- **Progressive disclosure**: summary first; drill-down opens a destination (or a
  sheet on `compact`) for one metric/ranking with its full list; legends and
  tooltips carry exact values; the page never shows every breakdown at once.

**When insights belong together.** Same section when they answer one question with
the same period and filter (hours by type + its legend table). Separate sections when
they answer different questions (rhythm vs completion) even if they share data.

**Missing or long content.** Little data (new user): headline adapts ("You've logged 3
plays this year"), charts with < 3 data points are replaced by a sentence; empty
highlight slots are omitted, not placeholders. Long media-type names in legends wrap
or show full names in tooltip (web) — never truncate without access to the full text.

**Platform chrome.** iOS: period selector as a native menu; drill-down as a pushed
screen. Android: same as a dropdown menu; the existing filter FAB is the one Android
floating action. Web: toolbar right-aligned under the header; charts have hover
tooltips and a keyboard-accessible data table alternative; drill-down is a URL.

## A-READ — Editorial and public content

#### Card

- Goal: read and share long text and public pages.
- Zones: capped reading column with optional aside, related shelf below.
- Adapt: on compact the aside becomes a subject strip above the text.
- Must: at 1440 wide the column is at most 680; at 200 % text it reflows without horizontal scrolling.
- Default: long text is uncontained on the page background.
- Review: reviews in bordered cards, metadata larger than the body, statistics competing with the text.

**Question.** Read and share: reviews, notes, long descriptions, public lists, biographies,
public profile pages.

**Zones.**

```
expanded / wide
            ┌ READING COLUMN (≤ 680) ──────┐   ┌ ASIDE (240–300, optional) ┐
            │ eyebrow (caption): Review     │   │ subject card: art + title │
            │ Title (pageTitle)             │   │ rating given              │
            │ author · date (meta)          │   │ quick facts (S-FACTS)     │
            │ ─────────────────────────────  │   └───────────────────────────┘
            │ Body (Markdown, body 16/24)    │
            │ …                              │
            └───────────────────────────────┘
            [related: shelf, full content width]
compact: subject strip (art 48 + title + rating) → title → author → body → aside facts
```

**Rules.**
- **Uncontained.** Long text never sits in a card. It sits on the page background in
  a capped column. Cards are for the aside's subject card at most.
- **Type.** Reading body is the F-TYPE long-reading `body`: 16 / 24 on web (accepted exception to the 14
  default), iOS 17, Android 16 / 24. Paragraph spacing 12–16. Headings inside
  Markdown map to `sectionTitle` (h2) and `cardTitle` (h3); no deeper levels.
- **Markdown** (MarkdownNotes): links in `link` colour and underlined; block quotes
  with a 3 px accent rule and `textSecondary`; code in `surfaceMuted` with radius `sm`;
  images full column width, radius `sm`; lists with 1.5 em indent.
- **Supporting information** (subject, rating, author, stats) is in the aside on
  wide and *before* the text on compact, in muted roles, never larger than the title.
- **Public lists**: header (title, owner, item count, description as A-READ text ≤ 680),
  then the list as A-BROWSE grid or ranked rows; ranks in `metric` role numerals.

**Platform chrome.** Web: text selectable, headings have anchor links, share copies
the URL, print looks clean (no sidebar). iOS/Android: native share sheet; Dynamic Type
reflows the column; no aside (it becomes sections).

## A-SETTINGS — Settings, management and grouped information

#### Card

- Goal: find a setting, see its value, change it safely; or manage a collection.
- Zones: one column of groups on compact; sidebar plus a column capped at 720 from expanded on web and tablets.
- Adapt: destinations push on phones and replace the content pane on wide layouts.
- Must: every setting shows its current value without opening it.
- Must: the page paints no surface around its sections (L-SURFACE) and secondary navigation sits above them (L-NAV).
- Default: destructive actions in a final, separated group that opens a confirmation.
- Review: a card per setting, paragraphs above controls, one long phone list on desktop, nested grouped surfaces.

**Question.** Find a setting, understand its current value, change it safely. Management:
see a collection, act on one item, add one.

**Structure decision.**

| Content | Presentation |
| --- | --- |
| A handful of related preferences | Grouped section (S-ROWS) on the settings page |
| A topic with > ~8 rows or its own sub-areas | Navigation destination (a row that pushes a page) |
| An integration / account with status, credentials and actions | Settings card (SettingsCard): identity + status badge + primary action, details on its own page |
| A collection the user manages (lists, rules, connections) | Management list: S-ROWS with management rows, one Add, per-row menu |
| Values that need explanation | Footer note under the group, not a paragraph above it |

**Layout.**
- `compact`: settings home is a list of destinations grouped by purpose; each page is
  one column of groups.
- `expanded`+ (web, tablet): two panes — sidebar navigation (Sidebar, 240–280) and a
  content column capped at 720. Selecting a destination replaces the content pane;
  the sidebar shows the current item selected (accent tint + indicator). Do not
  show both a sidebar and a list of the same destinations in the content.
- **Destructive actions** (delete account, disconnect, reset) live in a final group
  titled by consequence ("Danger zone" is acceptable on web; native prefers no title
  and a footer explaining the loss), separated by section gap, using quiet destructive
  rows that open a confirmation.
- **Repeated labels**: do not repeat the group name in each row ("Sync: Plex", "Sync:
  Jellyfin" under "Sync" → "Plex", "Jellyfin").
- **Empty collections**: S-OPTIONAL "fillable" treatment with the Add action.

**Platform chrome.** iOS: inset grouped (C-ROW iOS); pushed destinations with chevrons;
switches toggle immediately. Android: grouped cards with values as supporting text, no
chevrons, group labels in accent; top app bar back. Web: sidebar + content; web row
anatomy (C-ROW web); FormSaveBar only for staged preferences; URLs per destination.

## A-EDITOR — Editors, sheets and dialogs

#### Card

- Goal: change one object and return, or move to a destination when the task is larger.
- Zones: header with title and identity strip, one scrolling body (required then optional fields), platform footer or header actions.
- Adapt: full width on phones; web dialog 560, forms 640, two-pane 800; tablet sheets at most 640.
- Must: one title, one scroll owner, the draft survives failure, actions stay reachable with the keyboard open.
- Must: the commit is the one primary action in the header toolbar (web: footer), never a button in the body; a destructive commit asks first, and only that confirmation holds a filled danger button.
- Must: a sheet header with a subtitle keeps the title on the close button's line, with the subtitle hanging below it.
- Must: on iPhone the toolbar is one 44 pt line below the grabber (top inset 20, side inset 16): Cancel as a plain text button leading, the title centred, the primary as the regular `Button` trailing (no `size` or shape override), all on the same centre line. A subtitle hangs under the title and never moves the buttons. No control touches the sheet's top edge.
- Default: action placement per F-PLAT.4.
- Default: short fields are grouped rows, two groups side by side when they fit (L-COLUMNS, C-ROW.8); long text goes under them.
- Default: a sheet that picks between items is a RowGroup of one-word select rows with a value-row result group; it shows the result when the choice is valid, so it has no Preview button, no intro paragraph and one short footer (C-ROW.6).
- Review: a sheet that grows its own navigation, Save in two places, a dialog far wider than its fields, a filled button resting in a sheet body, toolbar buttons riding the top edge or off the title's line, a pill or otherwise restyled primary in a sheet toolbar.
- Read-only sheets (insights, rankings, export previews) follow C-SHEET-NAV "Read-only sheet header and actions": one-line friendly subtitle, actions at the bottom (the Duo rail group, a bottom bar, or the web footer), Copy above Share.

Behaviour and placement stand (ui-modernization interaction contract, sheet and
tracking families, F-PLAT.4). This adds visual balance.

**Bounded task vs destination.** Use a sheet/dialog when the edit is about one object,
fits in ≤ ~2 screen heights on `compact`, and the user returns to where they were.
Use a destination (pushed page / URL) when it has its own sub-navigation, takes
minutes, is shareable, or contains another collection to manage.

**Zones.**

```
┌ HEADER ───────────────────────────────────┐  iOS: Cancel | Title | Save
│ identity strip: art 40 + title (cardTitle)│  Android sheet: handle, Title left
├───────────────────────────────────────────┤  web: Title left, X right
│ BODY (one scroll owner)                    │
│  required fields (group 1)                 │
│  optional fields (group 2, may be expandable)
│  notes (markdown)                          │
├───────────────────────────────────────────┤
│ FOOTER (web, Android dialog): Cancel  Save │  iOS: none (actions in header)
└───────────────────────────────────────────┘
```

**Rules.**
- **Width**: web dialog 560 (simple) / 640 (forms such as TrackForm) / 800 (two-pane
  editors, rare). Tablet sheets ≤ 640 centred or as a form sheet. Phone: full width.
- **Header**: one title (`sheetTitle`); the identity strip names the object being
  edited when the title is generic ("Track"). Never a second heading inside the body
  repeating the title.
- **Field grouping**: C-ROW groups by purpose, required first. 2–4 groups; more means
  the task is too big (consider tabs like TrackTabsGrouped, or a destination).
- **Tabs inside an editor** (TrackTabsGrouped): segmented on iOS, segmented buttons on
  Android, tabs on web; placed directly under the header, sticky.
- **Density**: rows at platform height; sections 24 apart; the footer or header
  actions are always visible (keyboard included).
- **Errors** at the field; a request error banner at the top of the body.

**Platform chrome.** iOS: detented sheet; Cancel leading, Save trailing in the
header; large sheets for forms. Android: modal bottom sheet on `compact` for short
edits, full-screen dialog (X leading, Save trailing text in the top bar) for forms;
dialog on `medium`+. Web: centred modal with footer actions right-aligned, primary
rightmost; Escape cancels through the draft guard; no grabber; on `compact` web, a
full-height sheet is acceptable.

