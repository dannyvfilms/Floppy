# Merge train throughput: parallel refreshes, serial migrations

`latest` stays strict: lint, test (3.12) and migration-order from GitHub Actions
are required, and a branch must be up to date to merge. GitHub's merge queue needs
an organization, so the train (`scripts/merge_train.py`, run by
`.github/workflows/merge-train.yml`) is the queue.

The train does one thing: it merges `latest` into an approved PR's branch
(GitHub's "Update branch"). That restarts the PR's own CI, and GitHub's native
auto-merge lands it when it is green and still up to date. The train never opens
PRs. Unless [groups](#testing-several-prs-as-one-commit) are switched on, it also
never creates branches, merges anything or touches `latest`. Every PR merges as
itself, with its own commits and author.

## What wakes it

A push to `latest`, a finished required-check workflow, and a 15 minute safety
net. Pull request changes (auto-merge on or off, ready, draft, closed, new head)
arrive through `.github/workflows/pr-signal.yml`: it runs on `pull_request` with
no permissions and does nothing, and the train and the `auto-merge` label sync
run when it finishes (`workflow_run`), using their copy on `latest`.

Do not use `pull_request_target`. GitHub blocks it on public repositories by
default, and a blocked run shows only "Startup failure". The signal does not
run for a pull request with merge conflicts; the schedule covers that.

## Who is in the queue

Any open, non-draft PR targeting `latest` with native auto-merge on. Owner or
contributor, fork or not, makes no difference. A fork whose author turned off
"Allow edits from maintainers", or one GitHub refuses to let the token update
(HTTP 403), can't be refreshed. That fork is reported as a manual handoff, and
everything else keeps moving. The job summary quotes GitHub's reason for a
refusal. A refused PR is retried on every run, because a refusal changes nothing
on the branch.

Skipped, with the reason in the job summary: real merge conflicts, failed
required checks, required checks hung for hours or never started, a green PR
GitHub hasn't merged within 30 minutes (some other rule is holding it), and PRs
whose state the API couldn't report this run (retried next run).

## Two lanes

**Normal lane.** PRs that don't touch migrations. Up to `MERGE_TRAIN_DEPTH`
(repository variable, default 2, `1` gives the old one-at-a-time train) of them
can be up to date and testing at once. A PR that is already up to date and
running or green never blocks the others. Free slots are filled in this order:

1. PRs already green on an older `latest`, earliest green first. A PR approved
   more than two hours ago ranks by its approval time instead, green or not, so
   it can't starve. Its check times would not do: every retest moves them
   forward, which would send an overtaken PR to the back each time.
2. Other approved PRs, oldest approval first.
3. PRs whose required check failed before `latest` moved get one refresh per new
   `latest`. When lint fails again on a refresh that changed nothing else, the
   next one waits six hours, or for a new commit. Lint gives the same answer for
   the same code, and each retry runs the whole suite.

**Migration lane.** Any PR whose diff against `latest` adds, deletes or renames
anything under `src/*/migrations/` goes here. This includes rename sources, a
diff too large for the compare API to list (300 files), and a PR whose diff the
API couldn't return. One migration PR is refreshed at a time, oldest approval
first, as before. It must pass migration-order (duplicate numbers per app, graph
check with `latest` merged in) against the `latest` it merges into. A migration
PR in flight doesn't block the normal lane.

## Why this is safe with strict on

Strict mode means no stale green result can merge. When any PR lands, every
other in-flight PR is behind again and blocked. The next train run (woken by
the push to `latest`) refreshes it against the new `latest`, and it has to pass
again. Two migration PRs that each passed alone can't both land, because the
second must retest after the first and migration-order then sees the clash.

## What it costs and what it buys

With strict on, at most one PR can merge per full CI run on a given `latest`.
Each merge makes the rest retest. Running several refreshes at once doesn't
raise that ceiling. What it removes is idle time:

- the next PR is already testing when the current one lands,
- a PR that turns red after its refresh no longer costs a whole serial slot,
- no single PR (in flight, red, stuck or a refused fork) can hold every other
  PR in place.

The price is CI minutes. Of the PRs refreshed together, only the first to go
green merges; the others' runs are discarded and they refresh again. With depth
`d`, up to `d - 1` runs per merge are thrown away. The default is 2: with 20
runners shared by every pull request, a simulated backlog of nine approved PRs
landed 16 to 21% sooner at depth 2 than at 3, because the discarded third run
held runners the others were waiting for.

## Wakeups

The train runs on a push to `latest`, on PR events (opened, edited,
auto-merge on/off, ready/draft, synchronize, reopened, closed), when App
Tests, Lint or Migration Order finish on a PR, on a 15-minute schedule as a
safety net, and by hand (dry run by default). One run is pending at a time, and
GitHub drops the waiting run when a newer one arrives. So every run plans the
whole queue, even one woken by a PR that isn't approved: it may have replaced the
run for a push to `latest`. Such a run stays green when the queue is stuck, so
unrelated PRs don't repeat the alarm.

## Rebuilding UI bundles during a refresh

The React bundles in `src/static/ui/` are committed and content-hashed, so two
frontend PRs often conflict there even when their source merges cleanly, and a
clean merge can still leave stale bundles. With the repository variable
`MERGE_TRAIN_REBUILD_UI` set to `true`, the train fixes this for an
owner-authored, same-repository, non-draft PR with auto-merge on, when the PR
changed UI build inputs (`frontend/`, `src/static/ui/`, `package.json`,
`package-lock.json`, `scripts/build_ui.mjs`, `.npmrc`) and either `latest`
changed them too or the merge conflicts. Everything else, including forks and
every non-UI refresh, keeps the API update and never installs Node. Unset the
variable to roll back.

Three separated steps, so no privileged token runs PR code:

1. **Plan** (`merge-train` job, as before): picks the PRs, respects lanes and
   depth, posts a hidden "started" comment and lists them in the `ui_refresh`
   output instead of calling the API. Dry runs only print.
2. **Build** (`ui-build` job): read-only token, no secrets, no stored
   credentials. Merges the exact head and `latest` SHAs. A conflict is tolerated
   only if every unmerged path (including deleted and renamed ones) is under
   `src/static/ui/`; any other conflict, migrations included, stays manual. It
   then deletes the output directory and runs `npm ci --ignore-scripts`,
   `npm run build:ui` and `npm run check:ui` on Node 22, and fails if the build
   changed any source file.
3. **Publish** (`ui-publish` job, has the token): treats the build output as
   data. It checks file names, types, sizes and checksums, that the PR is still
   open, owner-authored, same-repository with auto-merge on and its head unchanged
   and that `latest` has not moved, then redoes the merge itself and requires the
   same merged non-generated tree as the build. Only then does it write the files
   into `src/static/ui/` and push one merge commit (parents: PR head, `latest`)
   with a plain push, which GitHub refuses if the branch moved, so newer agent
   work is never overwritten. Nothing from the artifact is executed.

The ordinary required checks then run on that commit, and the branch still has to
be up to date to merge. No branches or PRs are created and nothing is merged or
bypassed.

A failed or unavailable rebuild posts a "failed" comment with the reason for that
head and `latest` pair. The PR then falls back to the plain API behaviour (a
conflicting PR is parked as before), so each pair is tried once and one PR's
failure never holds up the others. A refresh still running after 30 minutes
counts as failed. Only the owner's comments are read.

## Testing several PRs as one commit

Strict mode allows one merge per full CI run. `scripts/merge_train_groups.py`
raises that to one group per run, without opening a PR for the group. It is off
unless the repository variable `MERGE_TRAIN_GROUP` is set:

| Value | Effect |
| --- | --- |
| unset, or anything else | Off. The script is not loaded. |
| `dry-run` | The job summary says which PRs would be tested together. Nothing else changes. |
| `true` | On. |

`MERGE_TRAIN_GROUP_SIZE` sets how many PRs a group may hold: 2 to 4, default 3.

How a group runs:

1. When no PR is in flight, the train merges the PRs at the front of the queue on
   top of `latest`, one GitHub-made merge commit each, and pushes the result to
   the branch `merge-train/group`. App Tests, Lint and Migration Order run on it
   once. (GitHub does not count manually started runs as required checks, so the
   run has to come from a push.)
2. While they run, the train refreshes nothing else, so nothing it does moves
   `latest`. An earlier batching attempt failed because single merges kept
   overtaking it.
3. When all three are green, `latest` moves to exactly that commit. Each PR's own
   head is now on `latest`, so GitHub marks each PR merged, with its own merge
   commit and its original commits and authors.
4. When one is red, the group is dropped and its PRs go one at a time. They are
   not grouped again until they have a new commit or another group has failed.
   The branch `merge-train/failed` remembers them. A group is also dropped when
   `latest` moves, or a member gets a new commit or loses its approval.

A PR can be in a group when it is approved, not a draft, not from a fork, and its
own required checks passed. These go alone: PRs whose UI bundles need a rebuild,
PRs that change `.github/`, the train or the UI design rules, and PRs whose file
list GitHub cuts short. A group holds at most one migration PR and one PR that
changes the UI build. A PR that conflicts with the group is left out. The first PR
in the queue is always in the group; if it has to go alone, no group starts, so
groups can't keep it waiting.

The train's token belongs to an administrator, whom the ruleset lets through, so
**GitHub does not enforce the required checks on step 3; the script does**. It
accepts only `success` from GitHub Actions for every required check on that exact
commit, reads approvals and heads again on each run, and moves `latest` only
forward, so a merge that got there first wins. The built-in workflow token would
be held to the rules, but its pushes start no workflows, so no image would be
published. If a required check is added to the ruleset, add it to
`REQUIRED_CHECKS` in `scripts/merge_train.py`.

Costs: the publish gate cannot reuse a group's test run and runs its tests again
after the group lands. A dropped group's checks run to the end.

To roll back, unset `MERGE_TRAIN_GROUP` and delete `merge-train/group` if it
exists.
