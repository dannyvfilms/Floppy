# Expo build dashboard

A local page that shows, for every screen in the Expo app (`expo/`), how much of it is React Native,
how much is shared with the web build, and how much the owner has signed off. It reads the code and
the registers directly, so it is always as current as the branch it reads. Nothing is stored in it.

## Run it

```bash
python3 scripts/expo_dashboard.py --serve
```

Open <http://127.0.0.1:8765>. By default it reads the `latest` branch from git, so a commit that
reaches `latest` appears on the open page within a few seconds. Use Python 3, Node and the locked root npm dependencies.

| Option | Effect |
| --- | --- |
| `--ref <branch\|tag\|commit>` | Read another ref instead of `latest`. |
| `--worktree` | Read the files on disk in this checkout, uncommitted edits included. Use it to preview a register change before merging. |
| `--fetch` | Fetch the ref from its remote at most once a minute, so a stale local `latest` catches up. |
| `--port`, `--no-open` | Change the port; do not open a browser. |
| (no `--serve`) | Write a one-off snapshot to `.floppy/expo-dashboard.html` and open it. |

The script is `scripts/expo_dashboard.py` with its page in `scripts/expo_dashboard.template.html`.

## Native shell

On **Pages**, expand **Native shell, drawer and search** to compare the iOS and Android owners.
The scan follows direct imports from `expo/App.js` through `ShellSlot` and `SearchSlot`.
The frame follows the normal `ShellSlot` branch, `NativeShell` on iOS and `Shell` on Android.
Update this mapping when the branch changes. The wizard and standalone screens bypass the frame.
An unresolved owner is marked **import not found**. The shell list contributes no files to
page totals. A page that imports a listed file directly still counts it.

## Components

The **Components** tab shows one registered family at a time.

- **Platform screenshots** show actual gallery captures, linked to W3C, Apple HIG and Material 3 guidance. Each shows its revision, scenario and scoped verdict. Activate a frame to download it.
- **Placement and usage** describes which interaction belongs here and where it sits.
- **Live example** runs the shared React components with local demo data. It includes working examples such as selection, dismissal and editing. The dark and light toggle changes the preview theme.
- **Automatic misuse detection** lists current source findings and the rule ledger’s enforcement, partial coverage, guidance or approval status. Expand a rule to see its checks and known audit occurrences.
- **Component owners** shows files and platform variants, along with appearance overrides by call site.
- **Unregistered components** lists shared exports observed in JSX, their platform files and consumers. Use the preview filter to see exports with a fixture and screenshots. The other uncatalogued files list can include utilities and components without an observed import.

By default, coverage comes from the scanned revision. To bring in the audit ledger from a separate local branch, run:

```sh
python3 scripts/expo_dashboard.py --serve --coverage-ref phase2/2426-rule-coverage
```

The tab labels that ledger’s revision separately. A missing ledger or rule is unknown. Partial coverage may rely on supplied runtime measurements, and source occurrence counts do not show that a component works at runtime.

The goal for each count is zero: the component and its contract decide, and one change there reaches every screen.
A count includes uses that only pass the theme through, because the screen could still change it.

`scripts/ui_library.mjs` does the counting. It reads the chosen ref as data and never runs it, while the examples and
rules always come from this checkout. For hand-built controls that bypass a component, use `npm run ui:inventory`.

Add platform guidance in `docs/ui/component-comparisons.json`. To add a live example, register the family in `frontend/ui/InteractionGallery.jsx`. A family can point to another registered gallery via the registry’s `gallery` key. Pass values and the
theme only: an example that needs styling shows a gap in the component.

The same examples run on a device in development. From `expo/`:

```bash
EXPO_PUBLIC_INTERACTION_PREVIEW=action npx expo start
```

## What the bars mean

Each page has three stacked bars, weighted by lines of code (switchable to file count). The files
on a page are everything reachable from its Expo screen and shared view, traced separately for iOS and
Android. Extensionless imports prefer the platform variant, then `.native`, then the base file.
Explicit extensions select the named file. Each path counts once per page, even when both
platforms use it. The fourth field of each page file entry in the JSON lists its platforms.
Logic and data files are hidden unless you tick the box.

- **Native conversion**: *React Native* imports `react-native` and has no DOM markup. *Neutral*
  composes other components. *Mixed / DOM* still has HTML tags, `className` or browser globals.
- **Code ownership**: *Shared with web* is a `frontend/` file the web build also imports.
  *Frontend, native only* is in `frontend/` but no web page uses it yet. *Reused native* is code
  under `expo/` used by two or more pages. *Unique native* is code under `expo/` used by one
  page only, which is where a duplicated solution would show up.
- **Sign-off**: *Signed off* is the owner's review, from the component register (below).
  *Registry: iOS + Android* and *one platform* are the verification that agents recorded in
  `docs/ui/architecture-registry.json`; that is evidence, not the owner's sign-off.

A page marked *Legacy page* is one the page registry (`frontend/pages/registry.js`) lists as
`legacy`: the Expo screen owns its own composition instead of rendering a shared view.

## Recording a sign-off

The dashboard reads sign-offs from `docs/ui/component-register.md`. Add one line to the component's
family entry:

```text
- Sign-off: 2026-11-19, owner. Covers `frontend/ui/MediaCard.jsx`, `frontend/ui/MediaCard.web.jsx`. Web: Chrome at 2x. iOS: iOS simulator. Android: not run.
```

- Start with the date (`YYYY-MM-DD`), a comma and who signed off, then a period.
- List every covered file by repository path in backticks. Only listed files count.
- Give per-platform evidence as `Web:`, `iOS:` and `Android:` followed by a short phrase and a period.
- Delete the line to revoke the sign-off.
- If a covered file is changed on a later day than the date, the dashboard shows it as *Re-review*
  and stops counting it until a new line is added. In worktree mode the same check uses
  `HEAD`. Uncommitted edits to covered files also require re-review. If the checkout
  has no Git history, the dashboard leaves the records visible but excludes them from the total.
- A path that is on no page tree (a typo, or a file Expo does not render) appears in a banner at the top.

Only the owner's own statement creates a sign-off. An agent records what it ran under
`Verification` and in the architecture registry, and does not add or edit a `- Sign-off:` line.
The rule is repeated in [the register's maintenance section](component-register.md#status-and-maintenance).

## Limits

- Sizes count non-comment lines. Components are detected from imports and JSX, not by running the app.
- The tree stops at another page's screen, so shared screen helpers are listed once under the page that owns them.
- Page conversion bars still measure
  the native tree only. Conditional templates and dynamic imports require review.
- Sign-offs come from the ref being read. A line added on a branch shows after it reaches `latest`,
  or immediately with `--worktree` on that branch.
- The Components tab stays useful after native sign-off.


### Refresh platform screenshots

Generate the dashboard snapshot first with `python3 scripts/expo_dashboard.py --worktree --no-open`.
Use Chromium and Playwright for web captures. For native captures, start the local development
preview with `EXPO_PUBLIC_INTERACTION_PREVIEW=catalog EXPO_PUBLIC_COMPONENT_PREVIEW_CONTROL=8265`.
Open that Expo project on the chosen simulators. On Android, reverse the Metro port and 8265.
Then run the capture script with the selected device IDs.

```sh
python3 scripts/capture_dashboard_components.py --web --ios YOUR_UDID --android YOUR_SERIAL
python3 scripts/expo_dashboard.py --worktree --no-open
```

Each new frame starts **Unverified**. In `.floppy/component-evidence/manifest.json`, set
`status` to `pass` or `update` and record the exact observed criterion in `note`.
The verdict covers that scenario and revision. Other states and actual production
uses still need their own evidence. Each recapture clears the previous verdict.
Keep screenshot packs in local review storage. Use `--evidence-dir` to open a shared
pack or generate a self-contained dashboard snapshot with embedded images.

Use the unregistered filters to find formalization, consolidation and infrastructure recommendations. `docs/ui/component-triage.json` records the rationale per owner and export. An export without a recommendation remains in Needs triage. Screenshots show the mapped fixture in context.

The unregistered list puts the most observed JSX uses first. Apply **With a preview** to focus on exports with a fixture, and filter by recommendation to find infrastructure or consolidation candidates. When a fixture is native-only, capture it by passing the two native devices and its `--family` without `--web`.
