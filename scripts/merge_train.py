#!/usr/bin/env python3
# ruff: noqa: T201, EXE001
"""Keep approved pull requests up to date with latest so auto-merge can land them.

latest requires a pull request to be up to date before it merges, and GitHub's
merge queue is not available on a personal repository. Auto-merge alone then stalls:
after any merge every other waiting PR is behind and nothing updates it. This script
is the queue. It only ever does one thing to a PR: merge latest into its branch
(GitHub's "Update branch"), which restarts that PR's own CI. GitHub's native
auto-merge then lands whichever up-to-date PR goes green first. Nothing else is
created, merged or pushed, unless MERGE_TRAIN_GROUP is "true": then
merge_train_groups.py also tests several PRs as one commit and lands them.

PRs with auto-merge switched on (the owner's approval) run in two lanes:

- normal: up to MERGE_TRAIN_DEPTH (default 2) PRs are refreshed and tested at the
  same time. A PR already running or green on the current latest never holds the
  others back. Free slots go to PRs that are already green on an older latest,
  earliest green first, then to the rest in approval order; a PR waiting longer
  than FAIRNESS_AFTER counts as ready so it cannot starve. A previously failed PR
  is retried once per new latest, last. If lint fails again after a refresh that
  changed nothing else, the next retry waits for LINT_RETRY_PAUSE.
- migration: any PR that changes src/*/migrations/ (added, deleted or renamed, or
  a diff too large to inspect) is refreshed one at a time in approval order, as
  before, and has to pass migration-order against the latest it merges into.

When one PR merges, every other in-flight PR is behind again; the next run
refreshes it against the new latest (the strict rule makes that retest
mandatory, so a stale green result can never merge).

"Behind" is decided by comparing the PR head with the current latest commit, not by
GitHub's mergeStateStatus, which reads UNKNOWN while it recalculates and BLOCKED
while checks run. A PR that cannot merge as it is (conflict, failed or hung required
check, checks that never started, a fork branch the token may not update) is skipped
with the reason, so it cannot hold the queue; its author has to act.

The run exits 0 when a PR was updated, one is in flight, or the queue is empty.
An unmodifiable contributor fork is an expected manual handoff, not a broken
automation: the contributor must update it, and the warning stays visible. A
stalled queue with merge conflicts or failed checks still exits 1.

Usage: merge_train.py [--dry-run]    (needs GH_TOKEN and GH_REPO)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

REQUIRED_CHECKS = {"lint", "test (3.12)", "migration-order"}
PARKING_CHECKS = REQUIRED_CHECKS
FAILED = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
PASSED = {"SUCCESS", "SKIPPED", "NEUTRAL"}
HUNG_AFTER = timedelta(hours=2)  # a required check this old and still pending is stuck
# An up-to-date PR with no required check runs this long after its last commit never
# got CI (for example a change CI ignores); one green this long that GitHub still has
# not merged is stuck on something else. Either would hold the queue forever.
STALLED_AFTER = timedelta(minutes=30)
FAIRNESS_AFTER = timedelta(hours=2)  # Bound bypasses of non-failing stale PRs.
# Lint gives the same answer for the same code, so a refresh rarely turns it green,
# and each one runs the whole suite again. It can: a fix on latest may be what the
# PR needs. So a repeated lint failure slows the retries down and never ends them.
LINT_RETRY_PAUSE = timedelta(hours=6)
REFRESHED_BY = {"GitHub", "floppy-merge-train"}  # committers of the train's refreshes
UNKNOWN_RETRIES = 3  # GitHub recalculates mergeability on request; ask again
UNKNOWN_WAIT_SECONDS = 10
ATTEMPT_MARKER = re.compile(r"<!-- merge-train-base:([0-9a-f]{40})(?::(refused))? -->")
MIGRATION_PATH = re.compile(r"^src/[^/]+/migrations/")
COMPARE_FILE_LIMIT = 300  # GitHub's compare API lists at most this many files
DEFAULT_DEPTH = 2
NORMAL, MIGRATION = "normal", "migration"
UI = "ui"
UI_INPUTS = ("frontend/", "src/static/ui/", "package.json", "package-lock.json", "scripts/build_ui.mjs", ".npmrc")
UI_MARKER = re.compile(r"<!-- merge-train-ui-v2:([0-9a-f]{40}):([0-9a-f]{40}):(started|failed) -->")
OLD_UI_MARKER = re.compile(r"<!-- merge-train-ui:([0-9a-f]{40}):([0-9a-f]{40}):(started|failed) -->")
UI_ATTEMPT_TIMEOUT = timedelta(minutes=30)  # a "started" refresh this old counts as failed
SHA_RE = re.compile(r"^[0-9a-f]{40}$")

QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    ref(qualifiedName: "refs/heads/latest") { target { ... on Commit { oid committedDate } } }
    pullRequests(states: OPEN, baseRefName: "latest", first: 100) {
      nodes {
        id
        number
        title
        body
        headRefName
        author { login }
        createdAt
        isDraft
        isCrossRepository
        maintainerCanModify
        mergeable
        mergeStateStatus
        headRefOid
        comments(last: 20) { nodes { body createdAt author { login } } }
        autoMergeRequest { enabledAt }
        commits(last: 2) { nodes { commit { committedDate committer { name } parents { totalCount } statusCheckRollup { contexts(first: 100) {
          nodes { ... on CheckRun { name status conclusion startedAt completedAt } }
        } } } } }
      }
    }
  }
}
"""


def _commit(pr: dict) -> dict:
    return pr["commits"]["nodes"][-1]["commit"]


def _commit_checks(commit: dict, names: set[str]) -> list[dict]:
    rollup = commit["statusCheckRollup"] or {"contexts": {"nodes": []}}
    return [c for c in rollup["contexts"]["nodes"] if c.get("name") in names]


def _checks(pr: dict, names: set[str]) -> list[dict]:
    return _commit_checks(_commit(pr), names)


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _failure_reason(pr: dict, now: datetime) -> str | None:
    """Return why a check or a conflict parks this PR, or None."""
    if pr["mergeStateStatus"] == "DIRTY" or pr["mergeable"] == "CONFLICTING":
        return "merge conflict with latest; its author has to resolve it"
    for check in _checks(pr, PARKING_CHECKS):
        if check["conclusion"] in FAILED:
            return f"check '{check['name']}' failed; its author has to fix it"
    for check in _checks(pr, REQUIRED_CHECKS):
        pending = check["status"] != "COMPLETED" and check["startedAt"]
        if pending and now - _time(check["startedAt"]) > HUNG_AFTER:
            return f"required check '{check['name']}' has been pending for hours"
    return None


def _old_non_migration_failure(pr: dict) -> bool:
    latest_date = pr.get("_latest_date")
    if not latest_date:
        return False
    failures = [
        check
        for check in _checks(pr, REQUIRED_CHECKS - {"migration-order"})
        if check.get("conclusion") in FAILED
    ]
    return bool(failures) and all(
        check.get("completedAt") and _time(check["completedAt"]) < _time(latest_date)
        for check in failures
    )


def _lint_failed_again(pr: dict, now: datetime) -> bool:
    """Report whether lint failed on the head and, before that refresh, too.

    Only while the pause lasts, and only when the head is a refresh: a commit from
    the author may hold the fix, so it always gets its retry.
    """
    commits = [node["commit"] for node in pr["commits"]["nodes"]]
    if len(commits) < 2:  # noqa: PLR2004
        return False
    before, head = commits[-2:]
    refreshed = (
        (head.get("parents") or {}).get("totalCount") == 2  # noqa: PLR2004
        and (head.get("committer") or {}).get("name") in REFRESHED_BY
    )
    failed = [
        [c for c in _commit_checks(commit, {"lint"}) if c["conclusion"] in {"FAILURE", "TIMED_OUT"}]
        for commit in (before, head)
    ]
    return refreshed and all(failed) and any(
        c["completedAt"] and now - _time(c["completedAt"]) < LINT_RETRY_PAUSE for c in failed[1]
    )


def _attempt_marker(pr: dict) -> tuple[str, str | None] | None:
    match = ATTEMPT_MARKER.search(pr.get("body") or "")
    return (match.group(1), match.group(2)) if match else None


def _all_required_passed(pr: dict) -> bool:
    checks = _checks(pr, REQUIRED_CHECKS)
    return {c["name"] for c in checks} == REQUIRED_CHECKS and all(
        c["status"] == "COMPLETED" and c["conclusion"] in PASSED for c in checks
    )


def _up_to_date_verdict(pr: dict, now: datetime) -> tuple[str, str]:
    """Judge a PR whose head already contains latest: in flight, or stuck."""
    checks = _checks(pr, REQUIRED_CHECKS)
    since_commit = now - _time(_commit(pr)["committedDate"])
    if len({c["name"] for c in checks}) < len(REQUIRED_CHECKS):
        if not checks and since_commit > STALLED_AFTER:
            return "skip", (
                "required checks never started on its latest commit (a change CI "
                "ignores, such as docs only, needs a manual merge)"
            )
        if since_commit > HUNG_AFTER:
            return "skip", "some required checks never appeared within the CI timeout"
        return "wait", "required checks are queued or running"
    if _all_required_passed(pr):
        finished = max(_time(c["completedAt"]) for c in checks)
        if now - finished > STALLED_AFTER:
            return "skip", (
                f"required checks passed but GitHub still reports "
                f"{pr['mergeStateStatus']} (a review, rule or conversation may be "
                "holding it)"
            )
        return "wait", "all required checks passed; GitHub should merge it"
    return "wait", "required checks are running"


def judge(pr: dict, behind: int | None, now: datetime) -> tuple[str, str]:
    """Return (verdict, reason) for one queued PR: 'update', 'wait' or 'skip'."""
    conflicted = pr["mergeStateStatus"] == "DIRTY" or pr["mergeable"] == "CONFLICTING"
    if pr.get("_ui_candidate") and pr.get("_ui_state") == "failed":
        return "skip", "UI bundle refresh failed; push a new commit to retry"
    if pr.get("_ui_state") == "started" and behind != 0:
        return "wait", "UI bundle refresh is running"
    if conflicted and pr.get("_ui_candidate"):
        pr["_route"] = UI
        return "update", "merge conflict with latest; trying a UI bundle rebuild"
    if conflicted:
        return "skip", "merge conflict with latest; its author has to resolve it"
    if any(
        c.get("name") == "migration-order" and c.get("conclusion") in FAILED
        for c in _checks(pr, {"migration-order"})
    ):
        return "skip", "required check 'migration-order' failed; migration conflicts need manual reconciliation"
    if behind is None:
        return "skip", "could not tell whether it is behind latest; will retry"
    latest_oid = pr.get("_latest_oid")
    marker = _attempt_marker(pr)
    old_failure = _old_non_migration_failure(pr)
    if behind > 0 and old_failure:
        # A refusal (":refused", written by older versions) means no refresh
        # happened, so it does not use up the one retry for this base.
        if marker and marker[0] == latest_oid and marker[1] != "refused":
            return "skip", "branch refresh already attempted for this base; failed checks still need attention"
        if _lint_failed_again(pr, now):
            hours = LINT_RETRY_PAUSE // timedelta(hours=1)
            return "skip", (
                "check 'lint' failed again after a refresh; its author has to fix it "
                f"(a new commit is retried at once, otherwise {hours} hours after the failure)"
            )
        if pr.get("_ui_candidate"):
            pr["_route"] = UI
        return "update", f"required check failed before latest advanced; refreshing {behind} commits"
    reason = _failure_reason(pr, now)
    if reason:
        return "skip", reason
    if behind == 0:
        return _up_to_date_verdict(pr, now)
    if pr["isCrossRepository"] and not pr["maintainerCanModify"]:
        return "skip", (
            f"{behind} commits behind latest on a fork branch that maintainers "
            "may not update; the contributor has to merge latest into it or "
            "enable 'Allow edits from maintainers'"
        )
    if pr.get("_ui_candidate"):
        pr["_route"] = UI
        return "update", f"{behind} commits behind latest; UI bundles need a rebuild"
    return "update", f"{behind} commits behind latest"


@dataclass
class Plan:
    """What one run should do.

    ``ranked`` lists, per lane, the PRs to refresh in order; ``free`` is how many
    of them may start now.
    """

    ranked: dict[str, list[dict]] = field(default_factory=dict)
    free: dict[str, int] = field(default_factory=dict)
    in_flight: int = 0
    queued: int = 0
    manual_only: bool = True  # every skip so far is a fork permission handoff
    notes: list[str] = field(default_factory=list)


def _ready_at(pr: dict, now: datetime) -> datetime | None:
    """Return when this PR counts as ready, or None while it is not.

    A PR approved for longer than FAIRNESS_AFTER counts from its approval, green or
    not. A green PR's check times move forward with every retest, so ranking it by
    them would send it to the back each time another PR overtakes it. Before that,
    ready means green on all required checks.
    """
    enabled = _time(pr["autoMergeRequest"]["enabledAt"])
    if now - enabled >= FAIRNESS_AFTER:
        return enabled
    if _all_required_passed(pr):
        return max(_time(c["completedAt"]) for c in _checks(pr, REQUIRED_CHECKS))
    return None


def _rank(pr: dict, lane: str, now: datetime) -> tuple:
    enabled = _time(pr["autoMergeRequest"]["enabledAt"])
    if _old_non_migration_failure(pr):
        return (2, enabled, pr["number"])
    if lane == MIGRATION:  # migrations keep strict approval order
        return (0, enabled, pr["number"])
    ready = _ready_at(pr, now)
    return (0, ready, pr["number"]) if ready else (1, enabled, pr["number"])


def _manual_skip(pr: dict, reason: str) -> bool:
    """Report whether a skip is only a fork permission boundary.

    That is a healthy manual handoff. Failed checks, conflicts, API errors and
    unknown states remain actionable automation failures.
    """
    return pr["isCrossRepository"] and "fork branch that maintainers may not update" in reason


def plan(
    prs: list[dict],
    behind: dict[int, int | None],
    migrating: dict[int, bool],
    now: datetime,
    depth: int = DEFAULT_DEPTH,
) -> Plan:
    """Sort the approved PRs into in flight, to refresh (ranked per lane) and skipped.

    A PR whose migration status is unknown goes to the migration lane: failing
    closed only costs it parallelism.
    """
    queue = sorted(
        (p for p in prs if not p["isDraft"] and p["autoMergeRequest"]),
        key=lambda p: (p["autoMergeRequest"]["enabledAt"], p["number"]),
    )
    result = Plan(queued=len(queue), manual_only=bool(queue))
    capacity = {NORMAL: max(1, depth), MIGRATION: 1}
    flying = {NORMAL: 0, MIGRATION: 0}
    waiting: dict[str, list[dict]] = {NORMAL: [], MIGRATION: []}
    for pr in queue:
        number = pr["number"]
        lane = MIGRATION if migrating.get(number, True) else NORMAL
        verdict, reason = judge(pr, behind.get(number), now)
        if verdict == "skip":
            result.notes.append(f"#{number} skipped: {reason}")
            if not _manual_skip(pr, reason):
                result.manual_only = False
        elif verdict == "wait":
            flying[lane] += 1
            result.notes.append(f"#{number} in flight ({lane} lane): {reason}")
        else:
            pr["_reason"] = reason
            waiting[lane].append(pr)
    result.in_flight = sum(flying.values())
    for lane in (NORMAL, MIGRATION):
        result.ranked[lane] = sorted(waiting[lane], key=lambda p: _rank(p, lane, now))
        result.free[lane] = max(0, capacity[lane] - flying[lane])
    return result


def unsettled(prs: list[dict]) -> bool:
    """Report whether GitHub is still calculating mergeability for a queued PR."""
    return any(
        p["mergeable"] == "UNKNOWN"
        for p in prs
        if not p["isDraft"] and p["autoMergeRequest"]
    )


def _gh(*args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["gh", *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def _fetch(owner: str, name: str) -> tuple[list[dict], str]:
    data = json.loads(
        _gh(
            "api",
            "graphql",
            "-f",
            f"owner={owner}",
            "-f",
            f"name={name}",
            "-f",
            f"query={QUERY}",
        )
    )["data"]["repository"]
    latest = data["ref"]["target"]
    prs = data["pullRequests"]["nodes"]
    for pr in prs:
        pr["_latest_oid"] = latest["oid"]
        pr["_latest_date"] = latest.get("committedDate")
    return prs, latest["oid"]


def _touches_migrations(paths: list[str]) -> bool:
    return any(MIGRATION_PATH.match(path) for path in paths)


def _compare(owner: str, name: str, latest: str, head: str) -> tuple[int | None, bool]:
    """Return (commits on latest the head lacks, whether the PR changes migrations).

    The diff is latest...head, the PR's own changes. Rename sources count as well
    as destinations. A diff GitHub truncates is treated as changing migrations.
    On an API error behind is None (the PR is skipped and retried next run).
    """
    try:
        data = json.loads(
            _gh(
                "api",
                f"repos/{owner}/{name}/compare/{latest}...{head}",
                "--jq",
                "{behind: .behind_by, files: [.files[]? | .filename, (.previous_filename // empty)],"
                " count: (.files | length)}",
            )
        )
        behind = int(data["behind"])
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError):
        return None, True
    truncated = data.get("count", 0) >= COMPARE_FILE_LIMIT
    return behind, truncated or _touches_migrations(data.get("files") or [])


def _github_message(stderr: str) -> str:
    """GitHub's own reason from gh's error output (no credentials appear there)."""
    first = next((line for line in stderr.splitlines() if line.strip()), "")
    return first.removeprefix("gh: ").strip()[:200]


def _refusal(stderr: str) -> str:
    if "HTTP 403" in stderr:
        return (
            "GitHub will not let the token update the head repository "
            f"(GitHub said: {_github_message(stderr)}); retrying on the next run. "
            "If it keeps failing, the contributor has to merge latest into the branch"
        )
    if "HTTP 422" in stderr or "HTTP 409" in stderr:
        return f"merge conflict while updating; its author has to resolve it: {stderr}"
    return f"GitHub refused to update it: {stderr}"


def _report(lines: list[str], problem: bool) -> None:
    """Print the decisions, and append them to the Actions job summary."""
    for line in lines:
        skipped = " skipped: " in line
        print(f"::warning::{line}" if skipped else line)
    if problem:
        print("::error::Nothing advanced: every PR in the queue is stuck (see above).")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and lines:
        with Path(summary).open("a", encoding="utf-8") as handle:
            handle.write("### Merge train\n" + "\n".join(f"- {x}" for x in lines))
            handle.write("\n")




def _touches_ui(paths: list[str]) -> bool:
    return any(path == i or (i.endswith("/") and path.startswith(i)) for path in paths for i in UI_INPUTS)


def _changed_files(owner: str, name: str, base: str, head: str) -> list[str] | None:
    """Files changed from base to head (renames count both names); None if unknown.

    A diff GitHub truncates is treated as touching everything, which only costs a
    rebuild that finds nothing to do.
    """
    try:
        data = json.loads(
            _gh(
                "api",
                f"repos/{owner}/{name}/compare/{base}...{head}",
                "--jq",
                "{files: [.files[]? | .filename, (.previous_filename // empty)], count: (.files | length)}",
            )
        )
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError):
        return None
    if data.get("count", 0) >= COMPARE_FILE_LIMIT:
        return [UI_INPUTS[0]]
    return data.get("files") or []


def _ui_comments(owner: str, name: str, number: int) -> list[dict]:
    """Read all comments so an older status remains discoverable after discussion."""
    pages = json.loads(_gh("api", "--paginate", "--slurp", f"repos/{owner}/{name}/issues/{number}/comments?per_page=100"))
    return [
        {"databaseId": c["id"], "body": c.get("body"), "createdAt": c["created_at"],
         "updatedAt": c["updated_at"], "author": c.get("user")}
        for page in pages for c in page
    ]


def _ui_comment(pr: dict, owner: str) -> dict | None:
    """Find the newest status written by the owner, including the old format."""
    return next((c for c in reversed((pr.get("comments") or {}).get("nodes") or [])
                 if (c.get("author") or {}).get("login") == owner
                 and (UI_MARKER.search(c.get("body") or "") or OLD_UI_MARKER.search(c.get("body") or ""))), None)


def _ui_state(pr: dict, owner: str, now: datetime) -> str | None:
    """Return "started" or "failed" for a refresh already tried on this head and latest.

    A failure parks this head even when latest moves. Old-format failures are
    retried once with the fixed fetch strategy. Only the owner's status counts.
    """
    comment = _ui_comment(pr, owner)
    match = UI_MARKER.search(comment.get("body") or "") if comment else None
    if not match or match.group(1) != pr["headRefOid"]:
        return None
    if match.group(3) == "failed" or now - _time(comment.get("updatedAt") or comment["createdAt"]) >= UI_ATTEMPT_TIMEOUT:
        return "failed"
    return "started"


def _ui_candidate(owner: str, name: str, latest: str, pr: dict, behind: int | None) -> bool:
    """Whether this PR should be refreshed by the UI bundle rebuild instead of the API."""
    if (
        pr["isDraft"]
        or pr["isCrossRepository"]
        or (pr.get("author") or {}).get("login") != owner
        or not behind
    ):
        return False
    own = _changed_files(owner, name, latest, pr["headRefOid"])
    if own is None or not _touches_ui(own):
        return False
    if pr["mergeStateStatus"] == "DIRTY" or pr["mergeable"] == "CONFLICTING":
        return True
    theirs = _changed_files(owner, name, pr["headRefOid"], latest)
    return theirs is None or _touches_ui(theirs)


def _post_started(owner: str, name: str, pr: dict) -> str:
    """Record that a refresh was requested; return the comment id for the publisher."""
    body = (
        f"<!-- merge-train-ui-v2:{pr['headRefOid']}:{pr['_latest_oid']}:started -->\n"
        "The merge train is rebuilding the UI bundles for this branch."
    )
    comment = _ui_comment(pr, owner)
    endpoint = (f"repos/{owner}/{name}/issues/comments/{comment['databaseId']}" if comment
                else f"repos/{owner}/{name}/issues/{pr['number']}/comments")
    try:
        args = ("-X", "PATCH", endpoint) if comment else (endpoint,)
        return str(json.loads(_gh("api", *args, "-f", f"body={body}"))["id"])
    except (subprocess.CalledProcessError, ValueError, KeyError) as error:
        message = "could not record the UI refresh status; will retry"
        raise UpdateError(message) from error


def _write_ui_output(requests: list[dict]) -> None:
    """Hand the refresh requests to the build and publish jobs (workflow output)."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write(f"ui_refresh={json.dumps(requests, separators=(',', ':'))}\n")


def _depth() -> int:
    try:
        return max(1, min(10, int(os.environ.get("MERGE_TRAIN_DEPTH") or DEFAULT_DEPTH)))
    except ValueError:
        return DEFAULT_DEPTH


def _group_step(repo: tuple[str, str], prs: list[dict], latest: str, result: Plan, now: datetime, *, dry_run: bool):
    """Run the group step when MERGE_TRAIN_GROUP asks for it; None when it is off.

    "true" switches it on, "dry-run" only reports what it would do.
    """
    mode = os.environ.get("MERGE_TRAIN_GROUP")
    if mode not in {"true", "dry-run"}:
        return None
    import merge_train_groups  # noqa: PLC0415 (never loaded while it is off)

    outcome = merge_train_groups.step(
        sys.modules[__name__], repo, prs, latest, result, now,
        dry_run=dry_run or mode == "dry-run",
        limit=merge_train_groups.size(os.environ.get("MERGE_TRAIN_GROUP_SIZE")),
    )
    if mode == "dry-run":  # reporting must not change what the train does
        outcome.hold = outcome.problem = False
    return outcome


class UpdateError(Exception):
    """GitHub refused a branch update in a way the owner has to look at."""


def _update(owner: str, name: str, pr: dict) -> str | None:
    """Merge latest into the PR branch.

    Return None on success, or a skip line when GitHub refuses a contributor
    fork (a manual handoff). Raise UpdateError for refusals that are real errors.
    """
    number = pr["number"]
    try:
        _gh(
            "api", "-X", "PUT", f"repos/{owner}/{name}/pulls/{number}/update-branch",
            "-f", f"expected_head_sha={pr['headRefOid']}",
        )
    except subprocess.CalledProcessError as error:
        # Nothing was refreshed, so nothing is recorded: the PR is retried on
        # the next run instead of being parked until latest moves again.
        failure = f"#{number} skipped: {_refusal(error.stderr.strip())}"
        if pr["isCrossRepository"] and "HTTP 403" in error.stderr:
            return failure
        raise UpdateError(failure) from error
    return None


def main(argv: list[str]) -> int:
    """Fetch the open PRs and refresh every one that has a free slot in its lane."""
    dry_run = "--dry-run" in argv
    owner, name = os.environ["GH_REPO"].split("/")
    prs, latest = _fetch(owner, name)
    # GitHub keeps one waiting run and drops the one it replaces, so this run may
    # stand in for a push to latest. It always plans, whatever woke it. A run woken
    # by some other PR only stays green when the queue is stuck, to avoid repeats.
    ci_head = os.environ.get("CI_HEAD")
    unrelated = bool(ci_head) and not any(
        p["headRefOid"] == ci_head and not p["isDraft"] and p["autoMergeRequest"]
        for p in prs
    )
    for _ in range(UNKNOWN_RETRIES):
        if not unsettled(prs):
            break
        time.sleep(UNKNOWN_WAIT_SECONDS)
        prs, latest = _fetch(owner, name)
    behind: dict[int, int | None] = {}
    migrating: dict[int, bool] = {}
    for p in prs:
        if not p["isDraft"] and p["autoMergeRequest"]:
            behind[p["number"]], migrating[p["number"]] = _compare(
                owner, name, latest, p["headRefOid"]
            )
    now = datetime.now(UTC)
    if os.environ.get("MERGE_TRAIN_REBUILD_UI") == "true":
        for p in prs:
            if not p["isDraft"] and p["autoMergeRequest"]:
                p["_ui_candidate"] = _ui_candidate(owner, name, latest, p, behind[p["number"]])
                if p["_ui_candidate"]:
                    # The GraphQL window can omit an older status after discussion.
                    # Never create a second comment when the full history cannot be read.
                    p["comments"] = {"nodes": _ui_comments(owner, name, p["number"])}
                    p["_ui_state"] = _ui_state(p, owner, now)
    result = plan(prs, behind, migrating, now, _depth())
    lines = list(result.notes)
    group = _group_step((owner, name), prs, latest, result, now, dry_run=dry_run)
    if group:
        lines += group.lines
        if group.hold:
            _write_ui_output([])
            _report(lines, group.problem)
            return 1 if group.problem else 0
    updated = 0
    errors = False
    ui_requests: list[dict] = []
    for lane in (NORMAL, MIGRATION):
        free = result.free[lane]
        for pr in result.ranked[lane]:
            number = pr["number"]
            if free == 0:
                lines.append(f"#{number} waiting for a free {lane} slot ({pr['_reason']})")
                continue
            if dry_run and pr.get("_route") == UI:
                lines.append(f"dry run: would rebuild UI bundles for #{number} ({lane} lane): {pr['_reason']}")
                free -= 1
                updated += 1
                continue
            if dry_run:
                lines.append(f"dry run: would update #{number} ({lane} lane): {pr['_reason']}")
                free -= 1
                updated += 1
                continue
            if pr.get("_route") == UI:
                if not SHA_RE.match(pr["headRefOid"]) or not SHA_RE.match(latest):
                    lines.append(f"#{number} skipped: unexpected commit ids for a UI refresh")
                    continue
                try:
                    comment_id = _post_started(owner, name, pr)
                except UpdateError as error:
                    lines.append(f"#{number} skipped: {error}")
                    errors = True
                    continue
                ui_requests.append(
                    {
                        "number": number,
                        "branch": pr["headRefName"],
                        "head": pr["headRefOid"],
                        "base": latest,
                        "started_comment": comment_id,
                    }
                )
                lines.append(f"#{number} UI bundle rebuild requested ({lane} lane): {pr['_reason']}")
                free -= 1
                updated += 1
                continue
            try:
                refused = _update(owner, name, pr)
            except UpdateError as error:
                lines.append(str(error))
                errors = True
                continue
            if refused:
                lines.append(refused)
                continue
            lines.append(f"#{number} updated ({lane} lane): merged latest into its branch; {pr['_reason']}")
            free -= 1
            updated += 1
    _write_ui_output(ui_requests)
    advancing = bool(updated or result.in_flight)
    stuck = bool(result.queued) and not advancing and not result.manual_only
    problem = errors or (stuck and not unrelated)
    _report(lines or ["queue empty"], problem)
    return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
