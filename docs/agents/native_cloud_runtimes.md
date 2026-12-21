# Native screenshots (iOS and Android)

Real iOS and Android frames are evidence level 1 (see "Cross-platform by default" in
`AGENTS.md`). Two ways to get them. The local path needs no Expo account and no cost.

## Local: Mac with Xcode and an Android SDK (tested)

`scripts/env_capabilities.sh` lists what is installed. The real app runs in Expo Go, so no
native build is needed. Use the no-auth preview routes (they render the real shared
components without signing in):

```bash
# 1. Start Metro once for the preview route, from expo/
cd expo
EXPO_PUBLIC_SEARCH_PREVIEW=1 npx expo start --port 8091      # add --ios or --android to open it

# 2. Boot devices if none are running (first Expo Go open installs it automatically)
xcrun simctl boot "iPhone 16 Pro"                             # or any name from: xcrun simctl list devices available
emulator -avd Floppy_Android_API_35 -no-audio &               # names: emulator -list-avds

# 3. Open the app: press i / a in the Metro terminal, or
xcrun simctl openurl booted exp://localhost:8091
npx expo start --android --port 8091                          # installs and opens Expo Go on the emulator

# 4. Record frames from every booted device into .floppy/review-shots/<label>/
scripts/native_shots.sh before-search
```

Tips:

- Run `scripts/native_shots.sh before-<x>` on the merge base and `after-<x>` on your change.
  Look at the images before you report anything.
- Another route is another env var (`EXPO_PUBLIC_RAIL_PREVIEW=1`) or a new preview route in
  `expo/app/routes/`. Restart Metro when you change the variable.
- The first open can time out while Expo Go installs and bundles; open it again.
- Capture light and dark: `xcrun simctl ui booted appearance dark`, and
  `adb shell cmd uimode night yes` on Android.
- Expo Go has no custom native modules. A change that needs `expo-hinge`, `zeroconf` or
  another native module needs a development build instead (`npx expo run:ios`), which is
  slower and not covered here. Say so in the PR if that applies.
- iPhone Duo simulators exist on Xcode 27 (`xcrun simctl list devices available | grep Duo`).
  Use one for hinge and posture changes instead of a browser viewport.
- `scripts/review_screenshots.py --ios` adds a simulator frame to its web report; it does not
  launch or drive the app.

Report level 1 for a platform only when the real app was on screen in the image.

Another session holding Metro (8081) or a simulator is never a blocker: start your own Metro on a free port (`npx expo start --port 8091`, or any unused one) and boot or reuse another simulator. The preview routes do not sign in, so to show a signed-in page (a detail page, a library) log in to the local app with a test account instead.

## Hosted: an Expo account (opt-in, not used by the project)

Nothing here runs in CI and nothing is billed to the project. A contributor with their own
Expo account can use it when they have no Mac. Hosted builds and tests draw on that person's
EAS plan, and the hosted Simulator service is a waitlisted preview that is not on the free
tier; check expo.dev/pricing first.

- `expo/eas.json`: a `native-preview` profile that builds the search preview as an iOS
  Simulator build and an Android APK.
- `expo/.maestro/search-preview.yaml`: a Maestro flow that launches the build, checks the
  screen and takes a screenshot (`maestro test .maestro/search-preview.yaml` also works
  locally against a build installed on a running simulator).

```bash
cd expo
npx eas-cli login && npx eas-cli init       # first time only
npx eas-cli build --profile native-preview --platform ios      # or android
```

EAS Workflows can run Maestro flows on cloud devices after a build (Expo's "e2e tests"
workflow docs). Write that workflow in your own fork. There is deliberately no `.eas/workflows`
file or CI job in this repository.

To inspect grouped controls in the real adaptive sheet, run
`EXPO_PUBLIC_SHEET_PREVIEW=grouped npx expo start --port 8091` from `expo/`.
Clear the name to see validation, expand Genres and switch Calendar Links feeds.
This fixture uses local selections and the shared picker without account URLs.
The default sheet example remains available with `EXPO_PUBLIC_SHEET_PREVIEW=1`.

Use `EXPO_PUBLIC_SHEET_PREVIEW=discover` to compare the Discover list destination
sheet. Picking a sample list dismisses the sheet and displays the chosen name
without making a request.

### Rail-aware review

Library, List Details and sheet previews run in the production shell via PreviewFrame. Supply `?orientation=landscape_left`, `landscape_right` or `portrait` on the preview route or set `EXPO_PUBLIC_PREVIEW_ORIENTATION` before Metro starts. Leave it unset to rotate freely. Check the resulting orientation, toolbar edge, header, first and last controls and nested pickers in the captured image. A forced orientation does not change the fold.
### Browse fixtures and multiple screens

Set `EXPO_PUBLIC_BROWSE_PREVIEW` to `info`, `edit`, `progress` or `copy` before starting Metro to inspect local examples. Clear it for normal routing. When a simulator has multiple displays, use `xcrun simctl io <device> enumerate` and set `FLOPPY_IOS_DEVICE` to its UDID and `FLOPPY_IOS_DISPLAY` to the active display UUID for `scripts/native_shots.sh`. Inspect the resulting frame to confirm the pose.
