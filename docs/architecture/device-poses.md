# Device poses

A layout can be written for a pose instead of a screen size. A pose is a fold (the hinge) and an orientation (the
window). The same names work in Expo, in the PWA and in tests, so "Media Details when the Duo is open vertical" means
one thing everywhere.

| Pose | Fold | Window | Typical device |
| --- | --- | --- | --- |
| `closed-vertical` | closed | taller than wide | Duo closed in portrait, an iPhone in portrait, the PWA on a phone |
| `closed-horizontal` | closed | wider than tall | Duo closed in landscape, an iPhone in landscape |
| `open-vertical` | fully open | taller than wide | Duo flat, held tall; an iPad in portrait |
| `open-horizontal` | fully open | wider than tall | Duo flat, held wide; an iPad in landscape, a desktop PWA window |
| `partial-vertical` | partially open | taller than wide | Duo part open (one screen is the window, the other is reserved) |
| `partial-horizontal` | partially open | wider than tall | Duo part open in landscape |

`orientation` is `vertical` when the window is as tall as it is wide or taller, and `horizontal` when it is wider.

## Is this a Duo?

A pose does not answer this: an iPhone and an iPad have poses too. Use the one signal for where the code runs, and do
not write new inset numbers or screen sizes.

| Where | Ask | Defined in |
| --- | --- | --- |
| Expo app | `pose.hasHinge` | `expo/app/data/useDevicePose.js` |
| Installed web app, CSS | `var(--rail-left)`, `var(--rail-right)`, `var(--rail-top)`: the rail's width, else 0 | `src/static/css/input.css` |
| Installed web app, scripts | `readRail()` from `frontend/ui/rootStyle.web.js`; a plain script reads the `--rail-*` properties | the same CSS |
| Safari tab | `html[data-safari-rail]` (the rail is outside the page) | `src/static/js/safari-rail.js` |
| Tests | `DUO`, `NOT_DUO` and `apply_screen` | `src/app/tests/duo_presets.py` |

On the web the answer is about the rail on screen now, not the hardware: a Duo screen with no rail in the page gets the
ordinary layout. When a new screen is measured, add it to the presets first. `test_duo_presets_browser.py` then shows
whether the CSS definition still tells the two lists apart.

## A device with no hinge

An iPhone, an iPad and the PWA in a browser report no hinge, so their pose comes from the window alone. A window whose
**short side is under 600** is one small screen: `closed`. A window at least 600 on both sides has room for two
screens: `open`. `partial` only comes from a real hinge.

That is the point of the rule. Anything written for `closed-vertical` also holds on an iPhone in portrait, and
anything written for `open-horizontal` also holds on a tablet or a wide PWA window, so improving a Duo pose improves
the devices closest to it. 600 is the PWA's phone breakpoint and the shell's full-width menu rule, measured on the
short side so a phone in landscape is still one small screen.

## Using a pose

All the logic is `frontend/ui/devicePose.js`, which has no platform imports:

```js
import { poseValue, isPose } from '../ui/devicePose';

const columns = poseValue(pose, { default: 1, open: 2, 'open-horizontal': 3 });
if (isPose(pose, 'partial')) { /* ... */ }
```

`poseValue` takes the most specific key that matches (a whole pose, then a fold, then an orientation) and falls back to
`default`, so a rule can start broad and be narrowed for one pose.

- **Expo:** `useDevicePose()` (`expo/app/data/useDevicePose.js`) combines `expo-hinge` and the window size. Media
  Details also gets `pose` on its `heroViewport`.
- **PWA:** `frontend/settings/pose.web.js` sets `data-pose`, `data-pose-fold` and `data-pose-orientation` on `<html>`
  and fires a `devicepose` event on `window` when it changes. `window.__devicePose` holds the current pose. CSS can use
  the attributes, or the Tailwind variants `pose-closed`, `pose-open`, `pose-vertical` and `pose-horizontal`, which
  are media queries with the same thresholds and so work on first paint, before the script runs.
- **The web has no `partial`.** There is no hinge API in the browser, so the PWA reports `closed` or `open` by size.

## One system for the shell and the screens

The Expo shell reads the same pose, not the hinge directly. `menuGeometry` (the sidebar's width and gap) takes the pose
for the fold and only adds the hinge's measured position (the division) to say where a partially open window splits.
The shell's "is there a side rail" check, the page scroll view that reaches under the rail, and the settings menu on
the rail all ask `pose.hasHinge` (a hinge is reported at all) together with the system's vertical bar. Nothing else in
the app imports `expo-hinge`: `useDevicePose` is the one place that does, so a new pose rule is written once.

The sidebar's narrow-window rule is not the pose's: a content area under 600 wide gets the full-width menu on any
device, which is why a phone in landscape keeps its side menu while a phone in portrait gets the full-width one.

## Rail buttons on a screen and in a sheet

On an iOS device with the vertical system rail (a closed iPhone Duo), a page's controls sit in the rail as Liquid Glass
buttons. Buttons placed next to each other share one glass background, which is how Calendar groups Filters and
Settings (`CalendarRailControls.ios.jsx`, expo-router `Stack.Toolbar placement="bottom"`). Statistics uses the same toolbar to group Range, Media type, and Refresh. Its Preferences button has a separate glass background.

A sheet cannot use the page's toolbar: while a sheet is up the rail belongs to the sheet. `AdaptivePresentationSheet`
therefore puts its own controls in the rail through the SwiftUI toolbar in `SheetHost.ios.jsx`: Close is the
`cancellationAction` item, and a caller's `railItems` (`{ value, label, icon }`) become `primaryAction` items under it,
one grouped column, with the open one shown as a button-style toggle. The Tracking sheet passes its sections this way
(`trackRailItems` in `TrackPresentation.jsx`, used by Media Details and by the card menu's Edit Tracking), and the
form hides its Section row while the rail has them; without a rail the Section row stays. When the rail is too short,
such as a half-height sheet, the system folds the last items into a "..." menu in the same group, so there is no limit
to code around.

Three rules keep this working, each learned from a fault that is easy to reproduce and hard to diagnose:

- **The item list must not change size while the sheet is open.** `@expo/ui`'s `Toolbar` wraps the sheet body in one
  more layer per item, so a change in the number of items rebuilds the body's `RNHostView` around the same React Native
  view. The old and new hosts then share that view: the new one skips the touch handler the old one still holds, and
  the old one removes it, or the view itself, when it disappears. The body then ignores taps and scrolls, or shows
  blank, while the rail buttons keep working; which one you get depends on device speed, so a simulator can pass while
  a phone fails. Pass the full list from the first frame (Tracking sends every section before its tabs load and takes
  only their labels later).
- **The stack is keyed on the item count.** When the count does change (a shared sheet switching from Lists to
  Tracking, or opening at all), `SheetHost` mounts a fresh `NavigationStack` and body with their own native views, so
  there is no shared view to fight over. Do not replace this with a delayed mount: a one-frame delay was tried and
  left the body blank on slower devices.
- **Every item needs a `label`.** A `Button` or `Toggle` with only `systemImage` draws an empty glass bubble, and
  `bottomBar` placement does not reach the rail at all (it draws a stray bar at the bottom of the window).

`SheetHost` also lets the body run under the bottom safe area inside the `NavigationStack`, which would otherwise end
the content about 35 points above the sheet's edge. To check a change here, open Edit Tracking on the closed Duo
simulator, tap a date and type in Tags after switching sections; a rail that only looks right is not enough.

## The top row in the app (open, upright)

Held open and upright, the Duo has one row along the top that only its right corner uses, by the clock and the signal.
The app puts its own top bar (menu button, then search, as on a phone and in the PWA) in that row and reserves the
corner. The system navigation bar is hidden there, because it swallows taps across the whole row even where it is
empty; a drag in from the left edge goes back. It returns while a rail dialog is up, to hold the close button. Beside
an open menu there may not be room next to the clock, so the bar sits just below it. `usesTopRow` and `topRowPadding`
(`expo/app/safeAreaSpacing.mjs`) hold the rule and the width of the corner, which the system does not report, so it is
measured.

## Checking a pose

Both platforms have a small readout of the pose and window size, off by default:

- Expo: start Metro with `EXPO_PUBLIC_POSE_DEBUG=1`.
- PWA: open a page with `?pose=debug` (`?pose=off` turns it off again; the choice is remembered in the browser). A few pages redirect and drop the query, such as the media lists; on those run `localStorage.setItem('floppy:pose-debug', '1')` once.

In Device Hub, put the PWA and the Expo app on the two screens, turn the readout on in both, and fold, flip and
half-open the device: both should name the same pose wherever the PWA can know it.

## The rail on the web (safe areas)

An installed web app fills the whole screen, rail included, and iOS reports the rail as a safe-area inset. A Safari tab
is different: the rail sits outside the page and every inset is 0.

Measured on the iPhone Duo simulator (iOS 27.1) in the installed web app, in points:

| Pose | Page size | Top | Right | Bottom | Left | Where the clock and signal sit |
| --- | --- | --- | --- | --- | --- | --- |
| Closed, upright | 466 x 657 | 0 | 84 | 34 | 0 | A column down the right |
| Closed, landscape, camera top left | 678 x 445 | 0 | 0 | 34 | 84 | A column down the left |
| Closed, landscape, camera bottom right | 678 x 445 | 0 | 84 | 34 | 0 | A column down the right |
| Open, landscape (either way up) | 951 x 648 | 0 | 84 | 34 | 0 | A column down the right |
| Open, upright (either way up) | 669 x 930 | 61 | 0 | 34 | 0 | A row in the top right corner only |

The closed front screen is 466 x 678. `window.screen` reports that in every pose, so it cannot tell poses apart.

### Rules

- **Use the rail variables, not a screen size.** `--safe-*` (in `src/static/css/input.css`) are what the system
  reports, and ordinary phones report them too: up to about 68 at both sides of a phone turned sideways, and 62 on top
  of one held upright. To move something out of the Duo's status area use `--rail-left`, `--rail-right` and
  `--rail-top`, which are 0 unless the inset is too big to be a notch (the top one also needs the unfolded, upright
  width), so other phones and tablets do not change. A width breakpoint cannot do this: it
  also matches phones that have no rail.
- **Rail on the left or right:** keep content out of it. A full-screen overlay gets this for free when it uses the
  `fixed inset-0` classes, and so does a React Native `Modal`: a transparent border as wide as the rail keeps the
  contents inside while the dimmed background still covers the whole screen. Something placed against one edge uses
  `max(<gap>, var(--rail-right))`. Never assume the rail is on the right.
- **Status row along the top (open, upright):** the top bar shares that row. It reserves only the corner the status
  icons use, through the `600px` to `767.98px` portrait rule in `input.css`. The same rule lifts the controls 5px so they sit level with the
  clock, as in the app. Popups start below the row, through the
  matching rule next to the rail-safe overlay rule.
- **After rotating in the installed PWA, the available viewport can shrink
  (#2354).** On the Duo, rotating from landscape to portrait commits an inset
  layout viewport (669×869 with `env()` insets at 0, close to Safari 27.1's
  documented small-viewport size) instead of the full 669×930 cover viewport,
  and it stays inset (951×587) back in landscape. No script or meta rewrite
  we tried (settle reflows, viewport-meta removal/mutation across painted
  frames, scroll restoration) makes WebKit recompute it; see
  webkit.org/blog/18486 and bugs 301994/313800. Accept the available viewport:
  styles already key off `env()`/`--rail-*`, so the header sits at the top of
  the drawable area and popups at its top edge, exactly as in a full viewport.
  What must not shrink with it is the *pose*: `pose.web.js` therefore takes
  the orientation from `screen.orientation.type` on iOS, uses Device
  Posture/Viewport Segments when the browser offers them, keeps re-applying
  the pose until size+orientation are stable through a rotation, and retains
  the last settled fold across an orientation flip when the short side moved
  by no more than the insets in play (a rotation does not fold the hinge).
- **The strip above a shifted window (#2354).** The recordings show the inset window is also *drawn lower*:
  `getBoundingClientRect` still says the header is at y=0, but 100lvh (669) exceeds `innerHeight` (587) and the
  header renders that many pixels down, with the page's canvas colour in the gap, so the bar looks like it stops
  short of the top. The difference is the only signal. `pose.web.js` sets `data-viewport-inset` (the gap in px, standalone
  only) and `html[data-viewport-inset]` paints the canvas in the header's colour (`--color-sidebar`), so the
  header reaches the top of the screen. The header's controls stay in the drawable area. Verified by logic test
  only; on-device confirmation is still needed.
- **Open and upright in the installed app, the header follows the pose, not the insets (#2354).** The status icons
  sit about 22px below the middle of a header that starts at y=0, and `env()` reads 0 after a rotation, so the
  header drops 1.375rem (`--header-safe-top`) and reserves 15rem at its right (the clock, Wi-Fi, location, recording and call indicators; a page cannot see which are showing) whenever `data-pose="open-vertical"` in
  standalone display mode. Verified from on-device recordings only.
- **Do not reset a safe-area padding in a size-based rule.** A `padding-right: 1rem` for the closed Duo in landscape
  once pushed the search bar into the rail.
- To check, use the presets in `src/app/tests/duo_presets.py`. To screenshot a real page in Chrome, give a preset's
  insets to the DevTools command `Emulation.setSafeAreaInsetsOverride`, then confirm on the Duo with the app added to the Home Screen.

## Verifying a page against the rail

Use `PreviewFrame` for native page previews. It renders the production `AppFrame` (NativeRoot, ShellSlot and the page body). Mount the actual screen inside it. A fixture that only supplies content needs one `Screen`. A scrolling list must receive its `renderScroll` props, including the page insets. Keep plain fixture padding out of the shell.

NativeShell reserves the rail and reports the current pane in ShellLayoutContext. Screen.ios extends the scroll surface under the rail so a gesture can begin there, then restores the gutters around the content. Measure the inner grid or rail after padding. For a FlatList subtract its resolved left and right content padding once. Recompute on layout changes, including a sidebar opening without a window resize. Place floating actions inside the padded pane. Only artwork and scroll backgrounds may bleed.

Keep sheet controls in AdaptivePresentationSheet and SheetHost. Nested menus use the closest RailModalHost and measure their trigger in window coordinates. Inspect the actual buttons and text on both rail edges and after returning upright. Rotation tests do not establish a hinge transition. Record the active display and whether a screenshot uses the shell, a standalone body or a browser preset.

For long editors, use the editor toolbar contract in `AdaptivePresentationSheet` (`renderBrowseSheet` with `editor`, `cancelLabel` and `primaryAction`): Cancel and the primary action stay in the header — or in the system rail as the checkmark on Duos, with the rail close routed through the same guarded `onRequestClose` — and the editor owns a bounded, keyboard-aware scroll view (the rating editors' `RatingSheet` scroll is nested-scroll enabled so a sheet opened over Tracking does not hand its gesture to the sheet underneath). Let SheetHost reserve the system rail; do not rebuild a footer beside the scroll body. Check a long form and a long criterion name on the cover. Both the row actions and the toolbar must remain reachable, and a dirty draft must ask before the rail close dismisses it.
