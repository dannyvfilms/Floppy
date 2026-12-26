# Incremental cross-platform UI

## Interaction contract (required before UI edits)

Start with `npm run ui:plan` from the app root. Choose a task, then use
`npm run ui:find -- <interaction>`. Run without a query
to browse. The `patterns` section of the [architecture registry](../ui/architecture-registry.json)
owns the names, source modules, examples, states and avoided alternatives. The
[component register](../ui/component-register.md) describes rollout and the
[source map](../ui/source-map.md) identifies the mounted surface. A registered
component or old screenshot alone is insufficient precedent.

1. Describe the task as an interaction. Search both the task and its constituent
   actions, for example `npm run ui:find -- tracking` and `npm run ui:find -- date`.
2. Read the owner API and at least one actual consumer. Follow web, Expo and
   platform suffixes through the entry points. Check page parity before editing.
3. Write down the family, chosen implementation, example and any missing capability.
   Reuse the semantic composition first. Extend it for a real gap. Supply values,
   permissions, callbacks and capabilities from features. Keep visual decisions in
   the owner and browser or OS services in adapters.
4. Include a standalone line like `UI families: tracking, date` in the PR and explain
   the choice. Run the architecture check against the target commit using
   `UI_ARCH_BASE=origin/latest npm run check:ui-architecture` (use the parent branch
   for a stack), then run the existing parity, asset and test gates.

```mermaid
flowchart TD
    A[Describe the task as an interaction] --> B["npm run ui:plan, then npm run ui:find"]
    B --> C[Read the owner and one real consumer, on web and Expo]
    C --> D{Does the existing component cover it?}
    D -->|yes| E[Reuse it]
    D -->|a real gap| F[Extend the owner]
    E --> G[Name the design contract IDs that apply]
    F --> G
    G --> H["PR carries the 'UI families' and 'Design contracts' lines"]
    H --> I["npm run check:ui-architecture, then the parity, asset and test gates"]
```

See the component live, with its rule and the screens that still override it, in the
[Components tab](../ui/expo-dashboard.md#components) before editing.

This contract says which interaction and which owner. Two companions say how it
looks and how it is arranged: [component contracts](ui-design-components.md)
(`F-…`, `C-…`) and [layout contracts](ui-design-layouts.md) (`L-…`, `S-…`, `A-…`).
Each identifier is defined once, there. [design-index.json](../ui/design-index.json)
connects them to families, owners and layouts, and records which described
capabilities are implemented and which are only proposed.

Before a UI edit, identify the applicable IDs:

- `npm run ui:find -- <family, term or ID>` for components and foundations.
- `npm run ui:plan -- <task> --layout <archetype>` for a page. Intent and layout
  are separate choices.
- `npm run ui:plan -- --compose <S-id>` for one section of an existing page.
- `npm run ui:review -- origin/latest` for the contracts the changed files reach.

Name the IDs in the plan and in a `Design contracts:` line in the PR. `Must`
lines are obligations for the changed code, `Default` lines need a stated reason
to depart, and `Review` lines (printed as "Look for") are reviewer judgment. No
static check enforces them, and they grant no design acceptance. The contracts and
the index are protected: changing them follows [design authority](#design-authority).

### Find existing debt and verify selection

**Opportunistic modernization.** Before editing a file, run
`npm run ui:inventory -- --file <path>` (or `-- --changed` for everything you have
touched since `origin/latest`). Each line names the construct, its confidence and the
canonical component to use instead, with the screens and platforms that reach it.
`deterministic` findings break a rule; fix those in code you are already changing.
`heuristic` ones (a bare `Pressable`, `Alert.alert`, a Django control) need judgment,
since a platform implementation can be legitimate. A family with no detector reads
0, which is not compliance. Do not start a migration batch for debt in files you
are not editing. `npm run ui:catalog [-- --family <id>]` lists each family's canonical
components, platform variants, recorded verification and sign-off (unknown stays
unknown), then the shared components that no family owns yet: each is a feature
composition, adapter, helper or a candidate for a new or extended family, to be
classified by the owner, never promoted by an agent.

Run `npm run ui:inventory` for the checkout. Add `-- --family group --screen home`
for file and line locations or `-- --json` for all findings and observed usage.
For another revision use `python3 scripts/expo_dashboard.py --ref <ref> --json`.
This reads source as data with the current policy. It includes pre-existing
constructions, even when CI accepts an unchanged line. Compare like policy
versions. A location counts once across all screens. An explicit tab, switch or
radio role takes precedence over its generic selected or checked state. Reach is static import
reach from registered roots by platform. An inferred match only shares a
register ID with a page root. Neither establishes runtime display. Check
shared imports, conditional rendering and server fallbacks against the source
map. Use `--screen unplaced` for files without an inferred page. Zero findings
means no recognized competing syntax. Some families have only positive usage
signals. Neither a count nor a clean scan proves visual or behavioral parity.

PR selection must match changed named owner implementations or rendered uses
from catalog modules, including aliases and namespace imports. Declare all
changed families. Existing unchanged calls, lookalike names and unused imports
do not qualify. New shared JSX also needs a matching local design decision.
For composition with no changed direct family usage, give a standalone
`UI composition: <specific explanation of existing composition>` line.
This never waives construction checks. Rehearse with
`UI_ARCH_BASE=<base> UI_REVIEW_BODY=<path-to-body> npm run check:ui-architecture`.
Reviewers still check prop forwarding, indirect wrappers, dynamic branches,
disabled states and whether the chosen control fits the interaction.

### Menu and selection layout contract

The selection family owns this layout. A feature supplies options, values and
callbacks; it never adds its own spacing, check glyph or logo mapping.

**Intent decides the menu.** A *value selector* sets one field (`SelectField`,
`GroupedSelectRow`). A *multi-select* sets several. A *command menu* runs actions
(`DropdownMenu` with `DropdownItem`), with destructive commands last.

**Separate slots, in this order:** selection indicator, icon or logo, label,
trailing value or chevron.

- A selectable group reserves the indicator slot on every row, including when
  nothing is selected. Choosing, clearing or changing a value moves no label, no
  icon and not the menu itself.
- On iOS use a native `Picker` or `Toggle`, so the system owns the gutter. Never
  express selection with a row icon that exists only on the chosen row.
- Web and Android take the slot widths from `dropdownRowLayout` in
  `dropdownMetrics.js`. A command menu reserves no indicator slot.
- Trailing values and chevrons align at the row end.

**Icons and logos.** Value selectors are text only unless an image helps someone
tell options apart. Provider, brand and platform selectors may use the identity
logo when one exists for the set from the established source (`ProviderLogo`,
`src/static/img/`). If any row in a group has one, every row reserves the slot
and `fallbackIcon` fills the gaps. Command menus use action symbols. No
decorative icons. The game Platform picker ships without logos because only some
platforms have one.

**Long lists.** Keep the values that matter for this title in the first level and
put the rest behind a row that says what it opens ("Other Platforms…"), with
search, an empty state ("No results") and a way back that leaves the parent
form's draft alone. A value chosen from the long list shows, checked, at the top
of the first level. The row's trailing chevron is web and Android only: iOS 27
draws a menu item's symbol before its label, so iOS relies on the ellipsis.
iOS opens the long list in a native searchable sheet with a Close button.

### Choose the interaction before styling it

| User intent | Starting point | Reject in review |
| --- | --- | --- |
| Inspect or navigate | Push a destination with Screen and a stable Back path. Place the identity before supporting facts. | A sheet that becomes a second navigation stack, a chevron that changes a value |
| Change one value | A reversible on/off setting gets a switch. An exclusive choice shows the current value and opens a checked selector. A command gets a verb. | Several independent switches for one choice, Save for a command that already committed |
| Edit a bounded object | One title, one scrolling form, the smallest set of required fields first, then options. Show the error at its correction. | Nested cards for single facts, repeated headings, separate scroll areas for each group |
| Manage many items | Group by purpose. One primary row target and a reachable sibling menu, one Add per collection. Name what deletion retains. | A button strip per row, a swipe-only command, an interactive control inside another target |

Use the same outcome on each platform. The feature supplies content, order,
capabilities and effects. The owner sets scale, shape, semantic color, padding,
divider, pressed and focus treatments. Use existing theme roles and shared
spacing and typography. Reserve raw color for data such as a user-selected swatch.
A new component starts with a semantic API, two alternatives tested on the same
task, and the smallest real consumer. A novelty in appearance alone is no gap.

- **iOS** — Prefer system bars, Back, sheet dismissal, confirmation roles,
  menus and date controls. Use the leading cancel and trailing completion
  placements where the system supplies them. Allow Dynamic Type to reflow.
  Aim for [44 pt hit regions](https://developer.apple.com/design/human-interface-guidelines/buttons)
  even for small icons. Apple allows more than one prominent control in a
  view. Floppy chooses one emphasized commit per decision.
- **Android** — Use platform picker and [dialog](https://developer.android.com/develop/ui/compose/components/dialog)
  behavior, including Back and outside dismissal through the same draft guard.
  Aim for [48 dp targets](https://developer.android.com/codelabs/jetpack-compose-accessibility).
  Test keyboard insets and TalkBack order. Keep iOS material and wheel styling in iOS adapters.
- **Web** — Use links for destinations and native form semantics for submits.
  Verify focus order, 200% zoom and keyboard-only use. A [modal dialog](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/)
  contains focus, supports Escape through the dismissal guard, and restores
  focus to its trigger or a surviving neighbor. Prefer initial focus on a safe
  action for irreversible loss. Keep hover-only actions available by keyboard.

### What reviewers should see

Apple's [sheets](https://developer.apple.com/design/human-interface-guidelines/sheets),
[lists](https://developer.apple.com/design/human-interface-guidelines/lists-and-tables),
[menus](https://developer.apple.com/design/human-interface-guidelines/menus),
[pickers](https://developer.apple.com/design/human-interface-guidelines/pickers) and
[typography](https://developer.apple.com/design/human-interface-guidelines/typography)
inform the conventions below. System controls supply local conventions, scaling,
focus, calendar behavior and materials when available. Prefer them behind platform
adapters when they preserve the model and accessibility. A grouped React surface,
custom wheel or themed browser popover is a Floppy approximation. Review its actual
behavior including large text, locale and input devices.

| Interaction | Required composition and acceptance criteria |
| --- | --- |
| Navigation and sheets | Keep one active task. Present a title and a clear way back. Pair explicit completion with cancel or back. Return focus and preserve parent state after dismissal. Use a step inside the existing host for subflows. Use native navigation and system bar material where supported. Keep readable opaque surfaces when transparency is unavailable. Bound the body once and keep actions reachable with the keyboard open. |
| Grouped management | Give each section one purpose. Put identity before secondary metadata, with the value or disclosure trailing. Use row activation for the common action and a labeled contextual menu for alternatives. Provide a visible route to swipe or long-press actions. Use one add action per collection. Grouped labels, dividers, spacing and feedback come from the row owner. |
| Actions and confirmation | One emphasized action per task. Prefer system confirmation and cancellation placements. Floppy permits a pinned editor bar when host chrome cannot provide both. Secondary actions remain quieter, destructive actions are explicit, separated and never the safe default. Name what will be lost or retained. Prevent duplicate submits, expose pending state and preserve drafts on failure. Reserve FormSaveBar for persistent preference changes. |
| Tracking and dates | Map media-specific capabilities to TrackDialog and TrackForm. A field can be absent without inventing another form. Keep date-only values date-only. Show current value before expansion, allow one active panel, preserve locale, precision, clear and quick actions. Use the grouped date row in native editors. Test invalid duration, required score criteria and reopen. |
| Selection and notes | Use a switch for a binary setting, a checked menu or selector for a choice, and a labeled action for a command. Keep the measured trigger, selection and back path through nested menus. Write, Preview and formatting share one horizontally accessible toolbar. Preserve text selection, unsaved edits and preview safety. |
| History and media | Separate event identity, action, time and detail. Use structured rows and the existing artwork and card system. Reserve artwork dimensions on load and measure the post-inset container on resize. Follow [device poses](device-poses.md) for edge ownership, scroll bleed and rotation. Only deliberate background art may sit under chrome at rest. |
| Feedback | Distinguish initial load, no results, validation, retryable failure and saving. Keep existing content during refresh. Identify the invalid field, announce errors, and pair busy visuals with accessible text. |

**Floppy choices.** Use the active theme's surface, text, secondary, muted, accent,
border and danger roles across all [theme states](theming.md). Use Title for
hierarchy, body text for labels and secondary text for metadata. Allow wrapping
and font scaling. Use the existing spacing scale (4, 8, 12, 16, 24) for new
composition, with smaller gaps inside a section than between sections. Preserve
media aspect ratios. Check contrast without depending on color alone. Aim for
44 pt touch targets on iOS and 48 dp on Android. Verify names, roles, checked,
expanded, disabled and busy states, logical focus order and alternative input.

On web preserve browser form submission, keyboard traversal, Escape, focus return,
hover and responsive density. Android retains system back, touch targets and
native picker behavior. All three must expose the same data and permitted actions.
A mechanical port preserves the accepted baseline. In an authorized modernization
replace obsolete variants with the contract and explain each intentional change
against the baseline. Never preserve a defect solely to match a picture.
A check that fails because you edited a shared component is work to do in that
component, never a reason to leave it unedited or to duplicate it. Extend the
canonical component to keep the current appearance; show any remaining difference
before and after for every consumer.

**Check the owner before adding another rule.** A caller can pass a pending
flag without blocking repeated activation. Test the production button adapters
by activating twice during a simulated slow request, then once after success.
The first interval must emit no additional writes and the last action must
work. Until both adapters enforce that contract, bind disabled to pending too.
The feature owns validation and concurrent writes before the first render.
Static analysis can find a nameless icon, but cannot decide whether a label
truthfully describes a destructive callback.

### Design authority

Registration records architecture. The checks establish mechanical compliance.
Runtime evidence describes a state on a platform. None grants design approval.
`ui:find` names the implementation to reuse, a production example to inspect
and a behavior to try. An unapproved example may have weak hierarchy or
density. Reuse the API and reassess its arrangement.

1. **Routine composition** — Keep the same owner, intent and behavior. Run
   `npm run ui:review -- origin/latest` to see the scope before opening a PR.
   Ordinary compositions require no special approval. Trace the action to its
   write and compare success, failure and cancellation visually.
2. **Protected change** — Owner files and platform variants, shared foundations,
   catalog changes, sign-offs, extensions and policy changes need maintainer
   acceptance (step 3). Check two different consumers where available, the most constrained
   pane, long content, keyboard, larger text and a failure. Show the alternatives,
   missing capability, impact, actual comparisons by platform and reversal plan.
   Keep competing designs provisional. Changing a rule requires a separate PR.
3. **Review** — On PRs targeting `latest`, the `Design review` check
   (.github/workflows/design-acceptance.yml) classifies the diff with
   `ui:review` and reports the protected scopes with their examples, while
   the work is still a draft. The technical `lint` check reports only code
   and documentation results, so a pending maintainer decision never reads
   as a lint failure. A maintainer is the repository owner or a user
   GitHub reports with `write` or `admin` permission; there is no separate
   reviewer list to maintain and no particular review text is required.

   - **Maintainer-authored PRs** pass the check as authored. Marking such a
     PR ready for review is the maintainer's explicit acceptance, including
     its design decisions, and Owner Auto-merge then enables auto-merge
     exactly as before. Read the reported scopes before that transition;
     there is no further label, approval or auto-merge step.
   - **Contributor-authored PRs** pass with a maintainer's approving review
     of the exact head commit. A maintainer whose latest review requests
     changes blocks acceptance until they review the new revision, and a
     new head needs a fresh approval. The check re-runs automatically on
     review events.

   No separate required status check or ruleset change is needed:
   `lint`, tests and migration order remain the required enforcement for
   everyone, and for contributor PRs the maintainer's existing manual
   auto-merge step stays deliberate. Stacks are checked at integration.
   Review changes to the workflows themselves separately under repository
   rules.

   This gate asks for deliberate maintainer attention; it is not a security
   boundary. GitHub cannot distinguish an agent acting with maintainer
   credentials from the maintainer, and bot reviews carry no maintainer
   judgement. Agents must therefore never mark a draft ready, approve or
   otherwise grant acceptance themselves without explicit maintainer
   authorization: the accepting action stays with the human maintainer, in
   multi-maintainer projects and for a sole maintainer.
4. **Precedent** — Accepting a change does not promote it. Only the owner can
   append `Design reference: <id>@<fingerprint>.` to a real owner sign-off in
   the register covering the example and owner paths. Inspect all platform
   variants before promotion. Obtain the fingerprint from `npm run ui:find -- <id>`.
   Discovery reads that line from fetched `origin/latest`, never from the feature.
   A different example, catalog entry, owner or platform variant requires
   re-review. A file sign-off alone still means only what its author inspected.

### Ownership and enforcement

New shared presentation modules under `frontend/ui/` (including JavaScript
without JSX) record `design` in their existing architecture
entry, for example `{"families":["selection"],"kind":"composition","reuse":"SelectField chooses one library audience"}`.
List every directly rendered family in the file. A sibling module cannot
supply the evidence. Use `composition` for arrangements, `extension` for owner changes and `new` only
with a documented `gap`. A new family also records `evaluated`, `gap` and
`verification` alongside the standard catalog fields. Existing consumer and
owner exports must resolve. An alternative needs a separate reviewed policy
decision describing the platform limitation, evaluated APIs, parity evidence,
affected consumers and retirement condition. No per-feature suppression.

The checker compares each file to Git, locally HEAD by default. Unchanged control
subtrees may remain during migration. Adding, copying, moving across files or
editing a detected competing control consumes no exemption. Removing it retires
that debt. The same rule covers visible Django control starts. Keep hidden
transport fields in templates. Implementation privileges are scoped to specific
modules. A previously declared successor can take over when the old exports retire.
Review policy edits separately from feature changes.

For a stacked or older PR, run `npm run ui:audit -- <base> <head>` from the
checkout containing the current policy. It compares the merge base with the head
without switching branches. This diagnostic reports control additions. Run the
normal architecture gate separately for metadata, ledgers and classifications.
MusicView no longer exports modal or detail implementations. Import the page view by
name for its mounted album and relationship parts. Use the named interaction
families for tracking, date selection, notes and sheets.

Static checks cover common syntax, including import aliases. Dynamic styles,
arbitrary wrappers, indirect data flow, visual hierarchy, correct API choice and
assistive technology still need human review. Compare the selected consumer to
the proposed result in [review captures](../agents/pr_screenshots.md). Exercise
both appearance and behavior. A passing check does not establish visual parity.

## Decision and limits

Keep Django's server-rendered web application, backend, domain rules, integrations,
database and API. The shared settings-card shell on provider Connection and Import
is the first authorized React/React Native Web browser pilot. Its implementation
and coexistence boundary are documented in [settings cards](../ui/settings-cards.md).
AniList now extends that shared shell into a [fully React-owned provider
region](../ui/provider-pages.md): Overview, Connection, Import and Activity. The
global Django shell remains server-owned. Every provider now uses the same React
header, tabs and data-driven Overview cards; unported tab bodies remain separate
server-owned siblings under that shared shell.
Every component created or edited by an agent, including copy or styling changes,
must migrate to the shared React pattern in the same change. Incremental migration
prepares reusable presentation for eventual native iOS and Android apps and reduces
a future bulk migration. Users should not notice the framework change: preserve
appearance, interactions, responsive behavior, accessibility and performance.
Reuse or extend existing shared components before introducing a new one; keep
domain logic, permissions and transport in feature adapters. Only a concrete
compatibility blocker permits deferral, with evidence, a reopening condition and
explicit reporting to the user. Task size and trivial edits are not exemptions.
Every change updates the component register and source map for each affected
surface, including ownership state, remaining legacy consumers and retirement
conditions. Browser and actual iOS/Android verification remain separate. No component
has been verified on iOS or Android, and native products remain separately scoped.
The migration unit is the reusable component, not a provider or page. Use the
[shared controls](../ui/react-components.md) for fields, selects, buttons, chips,
tabs, dialogs and card layouts wherever those elements are reworked. Feature code
supplies domain behavior; a bounded component adoption needs no whole-page rewrite.
Use the [component register](../ui/component-register.md) for
component status and the [source map](../ui/source-map.md) for ownership.

The product direction supports the existing self-hosted web experience, eventual
genuine iOS/Android clients connected to a Floppy server, and possible standalone
manual tracking later. A hosted service is optional. Native applications, device
storage, data migration and synchronization each need separate authorization and
design. Server integrations, webhooks, scheduled jobs and some metadata services
remain server capabilities; a local client must communicate those limits.

## Why this candidate, and what is still uncertain

RNW renders React Native primitives through React DOM and supports server rendering.
It warns that document-wide CSS can interfere with component styles.
[RNW rendering](https://necolas.github.io/react-native-web/docs/rendering/).
React supports mounting multiple roots into selected portions of an existing page
and requires unmounting roots before external code removes their containers.
[React createRoot](https://react.dev/reference/react-dom/client/createRoot).
Together these support investigating Django-hosted islands; they do **not** prove
Floppy's HTMX lifecycle, Alpine ownership, Tailwind reset or deployment compatibility.

Expo supports web builds and platform-specific modules.
[Expo web](https://docs.expo.dev/workflow/web/),
[platform modules](https://docs.expo.dev/router/advanced/platform-specific-modules/).
Use shared React Native primitives for native candidates. Conventional React DOM,
HTML, Tailwind classes and jQuery widgets do not become native UI through JSX.
Expo DOM components use a WebView on native and cannot satisfy the genuine native
requirement by themselves.
[Expo DOM components](https://docs.expo.dev/guides/dom-components/).
RNW provides accessibility APIs; actual keyboard, semantics and assistive technology
behavior still require platform testing.
[RNW accessibility](https://necolas.github.io/react-native-web/docs/accessibility/).

### Alternatives

- Continue Django/HTMX/Alpine: smallest current maintenance burden and good server
  rendering, but offers no shared native view implementation. Remains the default
  for untouched components and explicitly documented migration deferrals.
- React DOM islands alone: workable web composition, but their DOM views would
  need native replacements. Useful only for explicitly web-specific exceptions.
- Whole Expo web application or SPA: potentially shares more screens, but adds
  routing, authentication and rendering migration before it solves a component
  need. Outside this initiative's scope.
- Separate native views with shared data contracts: less presentation reuse, but
  a valid fallback if RNW islands cannot preserve desktop semantics, performance
  or maintenance simplicity. Document the failed gates before adopting it.

## Existing seams and constraints

`src/templates/base.html` owns navigation, search, common scripts, HTMX boost,
authentication redirects, CSRF injection, modal containers and response events.
`base_public.html` supplies a distinct public/authentication shell. Inline Alpine
code matters as much as files in `src/static/js/`. `package.json` pins React,
React DOM, RNW and esbuild alongside Tailwind. `npm run build:ui` emits self-hosted
assets under `src/static/ui`, which Git ignores; `npm run check:ui` says whether the
local build matches the source.
The tiny page loader fetches the shared React runtime when an island appears. The
header search form is an island on every signed-in page, so the runtime (about 97 KB
gzipped plus 5 KB of CSS) loads on each of them. This is deliberate: the application
is moving to React page by page, and a runtime that loads everywhere is the end state.
There is no native application or Expo build pipeline.
The deployed stylesheet is `src/static/css/main.css`, generated from `input.css`.

Media cards already have one contract in `app/card_surfaces.py` and a template tag;
do not create a parallel card system. The library query engine already normalizes
filters and bounded results. Preserve those backend boundaries. Read the existing
[media card](media-card.md), [library query](library-query.md),
[theming](theming.md), [API scopes](api-scopes.md),
[local covers](local-covers.md) and [statistics sync](statistics-sync.md) contracts.

Potentially shared: artwork framing, rating/status/progress presentation, labels,
simple controls, filter state transformations and display formatting. Sharing
Python domain logic would require a service call or a separately designed local
equivalent; never silently duplicate authoritative rules in JavaScript.

Platform boundaries remain for browser links/SEO, document focus/portals, large
tables, file upload and download, camera/barcode access, date inputs, clipboard,
drag-and-drop, navigation/deep links, charts, credentials, storage and background
work. Chart.js, Select2, SortableJS, marked, lazySizes, ZXing browser decoding and
the service worker are web implementations, not native dependencies. Keep shared
models/intent where useful and choose platform renderers only when needed.

## Rules for a future proof and migrated components

### Ownership and coexistence

1. Django retains routes, page shell, public content and permissions. Mount a
   bounded island into an explicit container; React owns its descendants. Alpine
   and HTMX must not mutate those descendants. Avoid nested duplicate state owners.
2. Initialize idempotently on full load and HTMX insertion. Unmount before cleanup
   or replacement, release listeners/timers/requests and prevent duplicate roots.
   Exercise boosted navigation, back/forward, partial and out-of-band swaps.
3. Pass escaped, serializable props using Django's `json_script` or an equivalent
   existing safe serialization boundary. Never embed raw template context or HTML
   as a shared component API. Django HTML is not React hydration output. For the
   retained partial settings-card consumers, a Django block tag composes a React-owned header and a
   **sibling** Django-owned body slot. The latter is intentionally partial migration,
   not HTML injected into React. Its controls retain their existing owners until
   separately ported. No React root contains an Alpine/HTMX form.
   AniList uses one full provider root, with React-owned forms and dialogs posting
   to the existing Django handlers. Its legacy descendants are a fallback replaced
   before interaction; they are not initialized by Alpine/HTMX within that root.
4. Preserve useful server-rendered content and links on public/indexable pages.
   Do not introduce a JavaScript-only public replacement. Choose fallback or
   separately justified SSR only if the experiment demonstrates a need; do not
   introduce a JavaScript server alongside Django by default.
5. Replace the affected legacy call sites when the new component is accepted.
   Temporary coexistence requires named surfaces, reason, owner/related work and
   a concrete retirement condition in the register. Share one bundle/runtime
   across islands; do not create a second independently maintained web app.

### Presentation and data

Use explicit values and callbacks expressing user intent. Presentation must not
read Django contexts, construct server URLs, import ORM concepts or hold transport
credentials. A web boundary may map existing server data and callbacks; add adapters
only for the actual component, not a speculative repository/provider framework.

Web session requests keep CSRF, same-origin and existing permission enforcement.
Native transport will need a chosen server URL, secure credential storage, supported
authentication/scopes, expiry/revocation and TLS handling. Existing APIs in
`src/api/urls.py`, `fork_urls.py` and `contracts/openapi.yaml` are starting evidence,
not a promise of parity with every template form. Check required fields, pagination,
errors, ownership and writes against their contract tests before choosing an island.
HTMX fragments and cache polling endpoints are not portable data contracts.

Native navigation keeps Logout available before the server returns a navigation
model. The device removes its saved credentials and cancels requests when the
user signs out. Remote session termination is best effort and has a time limit.
The authentication entrance retains the address for editing. Network failures
alone leave the saved session intact so Retry can recover it. Browser logout
continues to depend on the server clearing its same-origin session cookie.

Keep provider/source/media identity separate from navigation URLs and database row
identity. Represent dates/timezones, nullable ratings, progress units and repeat or
session identity explicitly. Preserve server normalization and validation. Avoid
assuming every capability is available, every write has network access, or a server
URL is permanent. These constraints leave room for local tracking; they do not
establish offline queues, conflict rules, stable local IDs or a sync protocol.

Use semantic theme values from the existing palette, radius and motion contract.
For an experiment, map only the tokens it needs to RN styles; do not establish an
independent native palette or add a styling framework. CSS variables, `rem`, SVG
includes and Tailwind breakpoints need explicit native equivalents. Share design
meaning, not an untested claim of identical styling syntax. Keep localization,
pluralization, title preferences and accessible names supplied explicitly.

### Smallest tooling experiment

For native Phase B work, pin compatible React, React DOM, RN, RNW and Expo
versions after checking their supported combination. First try one web entry with
a small build command and a `react-native` to RNW alias, emitted through Django's
existing static asset path and container collection. A disposable Expo test harness
can verify the same source on iOS and Android; it must not become a second product.
Select the bundler based on this proof, rather than adding Vite, Metro, a monorepo,
Expo Router, a UI kit or a native styling layer to production now.

Verify deterministic locked builds, source-run development, cache busting, static
collection, offline/self-hosted deployment without a CDN, and publication workflow
requirements. Measure compressed/transferred JS, parse/execution, layout shift,
mount latency and repeated-navigation memory before/after on representative mobile
and desktop browsers. Set explicit acceptable budgets in the experiment before
acceptance; the browser pilot's budgets/results are in its component guide. One runtime per page is
required; loading cost may make a tiny component an unsuitable production island.

## Behavioral parity and verification gate

Migration never authorizes redesign. Preserve controls, appearance, responsive
layout, loading/empty/success/error states, validation, permissions, keyboard,
mouse/touch, focus restoration, accessible semantics and performance. An approved
redesign may change only what its issue specifies. Never remove difficult behavior
to claim parity. Do not treat an existing accessibility gap as permission to regress.

For the affected component record existing screenshots/states and relevant targeted
tests, then compare the replacement at phone/tablet/desktop widths and theme states
required by the theming contract. Exercise interaction, failure, slow responses,
auth expiry, repeated swaps and public/read-only surfaces. Use browser automation
where behavior merits it; follow repository test tags and commands. A future native
claim requires running the same component source on **both iOS and Android** with
platform/version, simulator/device, interactions, accessibility checks and result
recorded. A successful build, JSX or a web preview is insufficient.

Keep implementation status separate from verification. If a gate fails, retain the
working component, record the blocker and reassess the architecture. Do not set
`Ready` until the foundation and component-specific assessment pass.

## From React on the web to native apps

Reaching 100% on the component register means Floppy's web interface runs on React.
It does not produce iOS and Android apps, and it does not even mean the components
could run on a phone. This section records the path, what the code does today, and
the rules that keep a native app from forcing a second rewrite of the components
migrated now. It was written after comparing the plan with an outside review of the
same question; the comparison is below.

### The path

1. **Web React (phases A to D below).** Every interface is a React component mounted
   by Django. Outcome: a modernized web application. Not a native app.
2. **Native-ready presentation and data.** Shared presentation is written with React
   Native primitives and semantic tokens (rendered by react-native-web in the
   browser), takes everything it shows as props, and touches no browser API.
   Browser behavior lives in a thin web adapter. The data a component needs is also
   available as JSON from the API, not only embedded in a server-rendered page.
3. **A native client.** An Expo app (not a second product: see the tooling
   experiment) with a server-address setup step, authentication that does not rely
   on browser sessions, secure credential storage, native navigation and the device
   features Floppy needs (barcode scanning, share, deep links). Platform-specific
   renderers are allowed where the platform differs; sharing logic, tokens and
   models is the goal, not identical code on every platform.
4. **Distribution.** Signed builds, device testing on iOS **and** Android (see the
   verification gate), store or direct distribution.

Steps 1 and 2 overlap on purpose: a component migrated to the web *and* written to
the step-2 rules never needs migrating again. A component migrated to the web only
needs its presentation rewritten later, once per component.

### What the code does today

Measured on 3 Nov 2026 with `python3 scripts/ui_migration_metrics.py --native`
(method in [migration measurement](../ui/migration-measurement.md)):

- Of 27 React presentation files (2,864 lines), **4 files (123 lines, 4%)** import
  `react-native`: `RatingStars`, `AlphabetBar`, `SettingsCard` and `Chip`.
- The other **23 files (96%)** write HTML tags with CSS class names, including the
  shared controls (`controls.jsx`: `Button`, `Badge`, `Spinner`, fields, dialogs),
  the media card (`MediaCard.jsx`), the sidebar, the search bar, the popup host, the
  bulk toolbar and the provider pages. They have 216 references to browser-only APIs
  (`window`, `document`, `htmx`, `fetch`, event listeners) and 352 `className` uses.
- The shared card's data is already a plain props model built in
  `app/media_card_model.py`, which is the right shape. But the model reaches React
  through `json_script` in a server-rendered page, and saves refresh cards through
  HTMX out-of-band fragments. The API in `src/api` does not serve card models.

So the component register's "React-owned" means *React DOM on the web*. This is the
conflict with the plan: the plan says shared presentation should use React Native
primitives and that a native claim needs "the same component source" on both
platforms, yet phase C lets every browser port proceed with no native gate, and most
ports have been written as DOM. Left alone, the finished web migration would need its
presentation rewritten a second time.

### Rules for shared presentation from now on

These replace "prefer React Native primitives" for new and edited shared components.

1. **Presentation is primitives plus tokens.** A shared component draws with
   `react-native` primitives (`View`, `Text`, `Pressable`, `Image`, `TextInput`) and
   style objects built from semantic theme tokens, not HTML tags and Tailwind or CSS
   classes. The build already aliases `react-native` to react-native-web.
2. **Presentation is props-only.** It receives values and callbacks expressing user
   intent. No `window`, `document`, `htmx`, `fetch`, `localStorage` or URL building.
3. **Browser behavior is an adapter.** Mounting, hover, touch reveal, HTMX events,
   Alpine bridges, portals, camera and drag-and-drop live in a `mount*.jsx` or
   `*.web.jsx` file next to the presentation, so a `*.native.jsx` can replace it.
4. **A server-rendered fallback stays on the web.** It is not shared presentation.
5. **Data has a JSON contract.** A component's props come from a model builder that
   returns plain JSON (as `media_card_model.py` does). When a component is touched,
   the same model must be reachable from the API, and its write responses must be
   JSON the component can apply, not an HTMX fragment. HTMX fragments and polling
   endpoints are not portable data contracts.
6. **Web-only is an explicit register state.** Charts, camera and barcode decoding,
   drag-and-drop, large tables and similar web implementations are recorded as
   web-only with a reason and what a native screen would use instead. Expo DOM
   components (a WebView on native) may bridge a web-only screen temporarily. They
   never count as native and are recorded as an exception, never as a migration.
7. **Record native readiness per component.** Each React-owned or partial register
   entry has a `- Native readiness:` line. `Ready` needs primitives, no browser API,
   a JSON data path, and the verification gate below. Until the gate passes the
   most it can say is `Primitives`. `DOM` means a presentation rewrite is still owed.

Converting the shared controls first is the highest-leverage step: the card, popups,
sidebar and provider pages all compose `controls.jsx`, so moving `Spinner`, `Badge`,
`Chip`, `Button` and the fields to primitives moves every consumer at once. After
that, split `MediaCard.jsx` into a props-only view and a web adapter for hover,
touch and HTMX.

### Recommended: one native proof before more DOM ports (needs approval)

The plan keeps native proof out of the way of browser ports. That is the source of
the rework risk, so this section proposes one narrow proof now; it is not yet
authorized, and native products remain separately approved (phase E):

1. A disposable Expo test harness (it must not become a second product) renders one
   shared component from this repository.
2. The first target is the media card view, fed from a new JSON endpoint that serves
   the existing `media_card_model` for real library items on a Floppy server.
3. Run it on an iOS and an Android simulator or device, record platform, version and
   result per the verification gate, and write down every component convention that
   the proof forced to change.

Browser migration continues in the meantime under the rules above; the proof shows
whether the rules are enough before more components are written.

### How this compares with the outside review

| Point in the review | Position in this plan |
| --- | --- |
| 100% React on the web does not give native apps | Already stated here. Added the measured gap above. |
| React components are not React Native components | Already stated. The code did not follow it: 96% of presentation is DOM. Rules 1 to 3 close the gap. |
| Add a second measure for native readiness | Adopted. `ui_migration_metrics.py --native` and the `Native readiness` register lines. The web percentage must not be read as native progress. |
| Start a native proof of concept early | Proposed above and awaiting approval. It changes the old "native proof is not a blocker" stance only for this one proof. |
| Expo DOM components as a bridge | Allowed only as a labelled temporary exception for web-only screens, never counted as native. |
| API-driven data layer instead of server-rendered HTML | Rule 5. Existing APIs are starting evidence, not parity (see Presentation and data). |
| Self-hosted server address, authentication and secure storage first | Already listed under Presentation and data. Needed before any native screen does real work. |
| `apps/` and `packages/` monorepo layout, Expo Router | Not adopted. This plan deliberately avoids a monorepo, Expo Router or a UI kit until the proof selects a bundler. The layout in the review is illustrative. |
| App store review needs more than a repackaged website | Not verified here. Treat a WebView-only app as an open risk. |

## Progression and maintenance

- **A — Inventory/preparation:** maintain the register, source ownership and these
  constraints. Unchanged components retain their existing implementations.
- **B — Architecture proof:** the user authorized provider Connection/Import cards
  as the first browser pilot, replacing the proposed rating-only starting point.
  Validate the island lifecycle, existing form ownership, themes, fallback and
  deployment before extending the pattern. Native parity remains unverified;
  verify the same source on iOS and Android before native acceptance. If runtime
  cost is disproportionate, record it and reassess rather than force adoption.
- **C — Incremental modernization:** every component creation or edit, including
  copy and spacing, includes the shared React implementation in the same task.
  Reuse the card pilot's web boundary; do not create a parallel app or bundle/runtime
  per component. Native proof is not a blocker for browser ports, but new and edited
  shared presentation follows the native-ready rules in [From React on the web to
  native apps](#from-react-on-the-web-to-native-apps). Deferral requires
  an evidenced compatibility blocker, a reopening condition in the register and
  explicit reporting to the user; task size is not an exemption.
- **D — Completion passes:** use register status, affected surfaces and dependencies
  to plan focused consolidation and retire duplicate implementations.
- **E — Native products:** separately approve server-connected native applications;
  evaluate local persistence, offline tracking and synchronization independently.

For every UI change, find the stable component ID, read its contract, assess
scope, preserve behavior, validate the risky changes and update only affected
records/source mappings. Record issue/PR links when known; do not invent owners or
verification. Use Git history when assessing frequently changed components; record
recurring deferrals against their ID so they can inform a focused pass. Never run a
full audit for a small edit. The source map contains a lightweight completeness
check; no new build dependency or CI gate is needed for this documentation.
