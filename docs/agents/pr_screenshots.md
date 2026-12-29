# PR screenshots

`scripts/pr_screenshots.py` captures before/after screenshots of a pull request and can put them in the PR description. It exists because UI PRs need visual proof and taking it by hand across several branches does not scale.

## Run it

```bash
uv run --no-sync python scripts/pr_screenshots.py 1370 1373          # capture only
uv run --no-sync python scripts/pr_screenshots.py 1370 --post        # capture, then update the PR description
uv run --no-sync python scripts/pr_screenshots.py 1370 --pages home,library --no-before
```

Output lands in `.floppy/pr-shots/<pr>/before/` and `.../after/` (gitignored). Open the PNGs and look at them before posting.

| Flag | Meaning |
|---|---|
| `--post` | Upload the images and rewrite the screenshot section of the PR description |
| `--no-before` | Skip the merge-base capture (new pages have nothing to compare against) |
| `--pages a,b` | Override the page list for this run |
| `--repo owner/name` | Repository that owns the PRs (default `dannyvfilms/Floppy`) |
| `--port N` | Local port for the temporary server (default 8299) |

## What it does

1. Asks `gh` for the PR head commit and the merge-base with its base branch.
2. Creates a throwaway Git worktree per commit directly under the shared `trees/` folder. The worktrees are removed after capture. Your checkout is never touched.
3. In each worktree: migrate a fresh SQLite database, seed it with `scripts/pr_screenshots_seed.py`, collect static files, and start gunicorn. Redis runs privately on port 6391 and is stopped afterwards.
4. Logs in with headless Chromium and screenshots every page at desktop (1280px) and phone (390px) widths, in light and dark.
5. With `--post`, uploads the images and writes them into the PR description between `<!-- pr-screenshots:start -->` and `<!-- pr-screenshots:end -->`. Re-running replaces that block and leaves the rest of the description alone.

A page whose route does not exist at a commit is skipped, so a brand-new page produces after shots only.

## Choosing pages

Pages are named routes resolved in `scripts/pr_screenshots_seed.py`. Which pages a PR gets is the `PR_PAGES` dict at the top of `scripts/pr_screenshots.py`. A PR not in the dict gets `home`, `library` and `history`.

To add a page:

1. Add `"name": resolve("route_name", ...)` to the `paths` dict in the seed script.
2. Add the name to the PR's entry in `PR_PAGES`, or pass `--pages`.

If the page needs data that is not seeded (a configured Home row, a podcast, a TV episode), extend the seed. The seed creates a `shots` user, three movies, and a band with members and an album with three tracks. It runs inside `manage.py shell` on whichever commit is being captured, so it tolerates fields a commit does not have yet (for example `origin_url`).

## Requirements

- `gh` authenticated, version with `gh auth token`.
- `redis-server` on `PATH`.
- Playwright's Chromium already installed (`~/Library/Caches/ms-playwright` on macOS). Do not run `playwright install` from this script.
- Project virtualenv synced (`uv sync --locked`).

## Uploading images

GitHub has no public API for attaching images to a PR. The script uses the undocumented `uploads.github.com/user-attachments/assets` endpoint with your `gh` token. That endpoint only accepts uploads to a repository you can push to, so images go to your fork (`origin`), not the upstream repository, and are then referenced from the upstream PR description. An uploaded asset returns 404 until a description references it, which `--post` does immediately.

`gh` 2.99 adds `gh pr edit --attach`, which would replace the upload code, but it needs write access to the PR's own repository.

## Cloud sessions

`--post` does not work from a Claude cloud session: its GitHub proxy accepts only JSON request bodies, so the image upload is refused with HTTP 415. Do not retry it, and do not commit the images to a branch to get around it.

Capture as usual, look at the PNGs, then publish them in one HTML page as a private Claude artifact and put its link in the PR description and your reply. Label each frame before or after, with platform and width, and state what was not captured. Use seeded data only.

## Limits

- Seeded data only. A change that depends on specific library content or a non-default setting needs a seed change to show up.
- Pages are full-page screenshots after `networkidle`. Hover states and open dialogs are not captured.
- Each PR takes about two minutes (two servers). Run several PRs in one invocation and let it work through them.
- The seed relies on Manual-source items, so nothing needs the network.

## Review screenshots for web and Expo

`scripts/review_screenshots.py` is the repeatable capture for a UI change that touches search or the shared header, on both surfaces:

```bash
uv run --no-sync python scripts/review_screenshots.py            # export Expo, capture web and Expo
uv run --no-sync python scripts/review_screenshots.py --no-export # reuse the last Expo export
uv run --no-sync python scripts/review_screenshots.py --ios      # also record a booted iOS Simulator frame
```

It picks free ports (never reuses another session's server), seeds a throwaway user and one saved book with a Barcode field, then writes `.floppy/review-shots/<timestamp>/` with PNGs, `manifest.json` (each check, expected versus actual) and a self-contained `report.html`. Web cases run at desktop and phone widths; each search scope asserts the camera and spinner state. The Expo web build cannot sign in, so Expo cases use the no-auth `search-preview` route (`EXPO_PUBLIC_SEARCH_PREVIEW=1`, `npm run export:search-preview` in `expo/`), which renders the real `SearchSlot` and also runs in Expo Go. Expo web is react-native-web in Chromium: it is not iOS or Android runtime evidence. `--ios` only records the Simulator's current frame; launch Expo Go and drive it yourself.

## Compare two running PWA checkouts

The same review tool can capture matched routes and open controls on two existing
servers, without migrations, seeding, static collection or form submission:

```bash
uv run --no-sync python scripts/review_screenshots.py --comparison-config .floppy/review-comparison.json
```

The configuration supplies `output`, a private Playwright `storage_state` file,
`bases` and `labels` dictionaries with matching keys, `viewports`, and `cases`:

```json
{
  "output": ".floppy/review-shots/comparison",
  "storage_state": ".floppy/private-browser-state.json",
  "bases": {"latest": "http://localhost:8000", "branch": "http://localhost:8010"},
  "labels": {"latest": "Latest working checkout", "branch": "Candidate PWA"},
  "viewports": {"desktop": {"width": 1280, "height": 900}, "phone": {"width": 390, "height": 844}},
  "summary": ["Record both commit IDs, dirty checkout state and data provenance here."],
  "cases": [{"id": "collection", "name": "Collection", "path": "/collection/?layout=grid", "note": "Compare against Library.", "decision": "review"}]
}
```

Each case may provide a `hover` selector and a `click` selector or ordered list to
open a menu or modal. `click` may also be a dictionary keyed by viewport name,
for example to open the phone drawer before Explore. Password fields and `#token`
are masked automatically; `mask` may list additional sensitive selectors.
`reuse_captures: true` reuses successful captures from the existing manifest;
`recapture` lists case IDs that should be refreshed anyway.
Use only read-only controls; the runner does not distinguish a destructive button
from an ordinary one. `decision` may be `review`, `latest`, `branch`, `polish` or
`neither`. Captures cover the first viewport in the account's current theme, not
all page content or all six theme states. The manifest records HTTP status,
redirects to sign-in, browser exceptions and horizontal overflow. A captured page
is not automatically a parity pass.

Output includes paired PNGs, `manifest.json` and a self-contained `report.html`
with desktop/phone selection, per-case decisions and notes, and a JSON decision
download. Browser-local choices are convenience state; export them for a durable
handoff. Images and report stay outside git. The browser-state file contains login
credentials: keep it private and delete it after capture; it is never embedded in
the report. Normal GET navigation can still update the account's last-view
preferences. Use throwaway data if those changes must be isolated.

For an anonymous preview omit `storage_state`. A comparison case can include
`native_frames` keyed by device or pose. Each entry maps the same side names as
`bases` to PNG paths relative to the comparison config. For example,
`"native_frames": {"Duo closed": {"latest": "before/duo.png", "branch": "after/duo.png"}}`.
Use inspected frames from `scripts/native_shots.sh`. Unlike browser captures these
are embedded as supplied, without masking. Keep secrets out of the frames.
Native pairs remain visible when switching browser viewport.

A comparison case can set `"native_only": true` with `native_frames` to append shell or rotation checks to a browser report without repeating an unrelated browser URL. Label the display and rail edge. Retain the web comparison for the underlying component.

## Interaction reference states

Run the existing Expo start command with `EXPO_PUBLIC_MUSIC_PREVIEW=track`.
Change the value for the initial state or pass `example` to the music-preview
route. Use the same running shell for matched comparisons. These examples
supply local models to production components. Exercise writes separately.

| Value | Inspect |
| --- | --- |
| track | Grouped status selection, decimal score, notes and submit. Check a long title and keyboard dismissal. |
| episodes | Primary row opens Edit. Open the ellipsis menu, verify the anchored Delete action, cancel and return. Check Add with an empty and a valid title. |
| loading, empty, error, pending | Distinct loading, no rows, retry, and disabled editor actions during submission. |
| date, calendar, time | Date and time at rest and expanded. One panel at once, quick actions retained, calendar absent in time mode. |
| notes | Write and Preview beside scrolling formatting tools. Enter text, toggle Preview and check selection after returning. |
| confirm, history, releases | Destructive action and cancel in the short sheet, structured event hierarchy and selected edition. |

For media density use the existing library preview. Compare compact and standard
sizes, artwork loading, rotation and the rail with the production screen.
A fixture must use the production stylesheet pair from base.html and the same
theme class as the rendered surface. The review command rejects missing button
tokens and browser exceptions. A case can use `"click": {"latest": ["..."], "branch": ["..."]}`
when the interaction path changes. Check analysis and status in the manifest.
To repeat one emulator without replacing iOS frames set `FLOPPY_ANDROID_ONLY`
to the adb serial when running `scripts/native_shots.sh`.
