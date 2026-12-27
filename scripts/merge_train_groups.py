"""Test several approved pull requests as one commit and land them together.

latest is strict, so without this at most one pull request can merge per full CI
run. With MERGE_TRAIN_GROUP=true, merge_train.py calls ``step`` on every run:

1. Nothing in flight: merge two or three approved pull requests on top of
   latest, on a branch nobody opens a pull request for (GROUP_BRANCH). Pushing it
   starts the required checks once, for all of them.
2. Checks running: hold every other refresh, so nothing moves latest meanwhile.
3. Checks green: move latest to exactly that commit. It contains each pull
   request's own head, so GitHub marks each one merged by itself.
4. Checks red, or anything changed: drop the branch. After a failure its pull
   requests go back to the ordinary one at a time train.

The token belongs to an administrator, whom the ruleset on latest lets through,
so GitHub does not enforce the required checks on step 3. This file has to, and
re-reads everything from GitHub on each run. The only state is the branch: one
merge commit per pull request, ending in a MEMBER line. latest only ever moves
forward (force=false), so a merge that got there first wins.

No pull request code is checked out or run here; GitHub does the merging.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timedelta

BASE_BRANCH = "latest"
GROUP_BRANCH = "merge-train/group"  # the required workflows run on pushes to it
BUILD_BRANCH = "merge-train/build"  # merges are made here; nothing runs on it
FAILED_BRANCH = "merge-train/failed"  # the last group that failed
ACTIONS_APP = 15368  # the ruleset only accepts checks reported by GitHub Actions
MIN_SIZE, DEFAULT_SIZE, MAX_SIZE = 2, 3, 4
MERGE_PARENTS = 2
MEMBER = re.compile(r"^Merge-Train-Member: #(\d+) ([0-9a-f]{40})$", re.MULTILINE)
# Changes to CI itself, or to the design rules lint compares features against,
# are tested alone.
ALONE = re.compile(
    r"^(\.github/|scripts/(merge_train|ui_review|ui_patterns|ui_design|ui_template_controls|check_ui_architecture))"
)


@dataclass
class Group:
    """The pull requests merged on a group branch, read back from its commits."""

    tip: str
    base: str
    members: list[tuple[int, str]]
    created: datetime


@dataclass
class Outcome:
    """What the train should print, and whether it must leave the other PRs alone."""

    lines: list[str] = field(default_factory=list)
    hold: bool = False
    problem: bool = False


def size(value: str | None) -> int:
    """Return the group size from the repository variable, between MIN_SIZE and MAX_SIZE."""
    try:
        return max(MIN_SIZE, min(MAX_SIZE, int(value or DEFAULT_SIZE)))
    except ValueError:
        return DEFAULT_SIZE


class Groups:
    """One run's view of the group branch. ``train`` is the merge_train module."""

    def __init__(self, train, owner: str, name: str, *, dry_run: bool):
        """Remember the repository and whether writing is allowed."""
        self.train = train
        self.owner = owner
        self.repo = f"repos/{owner}/{name}"
        self.dry_run = dry_run

    def _api(self, *args: str):
        out = self.train._gh("api", *args)
        return json.loads(out) if out.strip() else None

    def _ref(self, branch: str) -> str | None:
        try:
            return self._api(f"{self.repo}/git/ref/heads/{branch}")["object"]["sha"]
        except subprocess.CalledProcessError as error:
            if "HTTP 404" in (error.stderr or ""):
                return None
            raise

    def _delete(self, branch: str) -> None:
        self._api("-X", "DELETE", f"{self.repo}/git/refs/heads/{branch}")

    def _create(self, branch: str, sha: str) -> None:
        self._api(f"{self.repo}/git/refs", "-f", f"ref=refs/heads/{branch}", "-f", f"sha={sha}")

    def read(self, branch: str) -> Group | None:
        """Read a group back from its branch; None when the branch does not exist.

        A commit only counts when its MEMBER line names its own second parent.
        """
        tip = self._ref(branch)
        if tip is None:
            return None
        members: list[tuple[int, str]] = []
        created = None
        sha = tip
        while len(members) <= MAX_SIZE:
            commit = self._api(f"{self.repo}/git/commits/{sha}")
            created = created or self.train._time(commit["committer"]["date"])
            found = MEMBER.findall(commit["message"])
            parents = [p["sha"] for p in commit["parents"]]
            if len(found) != 1 or len(parents) != MERGE_PARENTS or found[0][1] != parents[1]:
                break
            members.insert(0, (int(found[0][0]), parents[1]))
            sha = parents[0]
        return Group(tip, sha, members, created)

    def _stale(self, group: Group, prs: list[dict], latest: str) -> str | None:
        """Return why this group may no longer land, whatever its checks say."""
        if group.base != latest or not group.members:
            return "latest moved"
        ready = {
            p["number"]: p["headRefOid"]
            for p in prs
            if not p["isDraft"] and p["autoMergeRequest"]
        }
        for number, head in group.members:
            if number not in ready:
                return f"#{number} is no longer approved"
            if ready[number] != head:
                return f"#{number} has a new commit"
        return None

    def _checks(self, group: Group, now: datetime) -> tuple[str, str]:
        """Return ('passed' | 'failed' | 'running', reason) for the required checks."""
        runs: dict[str, list[dict]] = {name: [] for name in self.train.REQUIRED_CHECKS}
        pages = self._api(
            "--paginate", "--slurp", f"{self.repo}/commits/{group.tip}/check-runs?per_page=100"
        )
        for run in (r for page in pages for r in page["check_runs"]):
            if run["name"] in runs and (run.get("app") or {}).get("id") == ACTIONS_APP:
                runs[run["name"]].append(run)
        done = [r for found in runs.values() for r in found if r["status"] == "completed"]
        bad = sorted({r["name"] for r in done if r["conclusion"] != "success"})
        if bad:
            return "failed", f"{', '.join(bad)} did not pass"
        if all(runs.values()) and len(done) == sum(map(len, runs.values())):
            return "passed", "all required checks passed"
        age = now - group.created
        if not any(runs.values()) and age > self.train.STALLED_AFTER:
            return "failed", "its checks never started"
        if age > self.train.HUNG_AFTER + timedelta(minutes=30):
            return "failed", "its checks did not finish in time"
        return "running", "required checks are queued or running"

    def advance(self, group: Group, prs: list[dict], latest: str, now: datetime) -> Outcome:
        """Land, keep waiting for, or drop the group that is being tested."""
        names = _names(n for n, _ in group.members) or "an unreadable branch"
        stale = self._stale(group, prs, latest)
        verdict, reason = ("stale", stale) if stale else self._checks(group, now)
        if verdict == "running":
            return Outcome([f"group {names} in flight: {reason}"], hold=True)
        if self.dry_run:
            action = "land" if verdict == "passed" else "drop"
            return Outcome([f"dry run: would {action} group {names}: {reason}"], hold=True)
        if verdict == "passed":
            try:
                self._api(
                    "-X", "PATCH", f"{self.repo}/git/refs/heads/{BASE_BRANCH}",
                    "-f", f"sha={group.tip}", "-F", "force=false",
                )
            except subprocess.CalledProcessError as error:
                message = self.train._github_message(error.stderr or "")
                moved = "HTTP 422" in (error.stderr or "")
                if moved:
                    self._delete(GROUP_BRANCH)
                return Outcome([f"group {names} not landed: {message}"], hold=not moved, problem=not moved)
            self._delete(GROUP_BRANCH)
            return Outcome([f"group {names} landed on {BASE_BRANCH} as {group.tip[:9]}"], hold=True)
        if verdict == "failed":
            if self._ref(FAILED_BRANCH):
                self._delete(FAILED_BRANCH)
            self._create(FAILED_BRANCH, group.tip)
        self._delete(GROUP_BRANCH)
        after = "; trying its pull requests one at a time" if verdict == "failed" else ""
        return Outcome([f"group {names} ({group.tip[:9]}) dropped: {reason}{after}"])

    def _why_alone(self, pr: dict, files: list[str] | None, failed: set) -> str | None:
        """Return why this pull request cannot be in a group, or None."""
        if pr["isCrossRepository"]:
            return "it comes from a fork"
        if pr.get("_route") == self.train.UI:
            return "it still has built UI bundles to take out"
        # Unfinished checks are fine: the group is tested as a whole before it lands,
        # and a queued pull request rarely has a green run on its newest commit.
        checks = self.train._checks(pr, self.train.REQUIRED_CHECKS)
        if any(c["conclusion"] in self.train.FAILED for c in checks):
            return "one of its own checks failed"
        if pr["number"] in {number for number, _ in failed} and (
            (pr["number"], pr["headRefOid"]) in failed or not self.train._all_required_passed(pr)
        ):
            return "its last group failed; it has to pass alone on a new commit first"
        if files is None:
            return "its changed files could not be listed"
        if any(ALONE.match(path) for path in files):
            return "it changes CI or design rules"
        return None

    def _files(self, latest: str, head: str) -> list[str] | None:
        """Return the files the pull request changes, or None if unknown or cut short."""
        try:
            data = self._api(f"{self.repo}/compare/{latest}...{head}")
        except (subprocess.CalledProcessError, ValueError):
            return None
        files = data.get("files") or []
        if len(files) >= self.train.COMPARE_FILE_LIMIT:
            return None
        return [n for f in files for n in (f["filename"], f.get("previous_filename")) if n]

    def choose(self, waiting: list[dict], latest: str, now: datetime, limit: int) -> tuple[list[dict], list[str]]:
        """Pick pull requests to test together, in the train's own order.

        The first in the queue has to be one of them. Otherwise groups forming
        behind a pull request that must go alone would keep it waiting forever.
        At most one changes migrations.
        """
        ranked = sorted(waiting, key=lambda p: self.train._rank(p, self.train.NORMAL, now))
        if len(ranked) < MIN_SIZE:
            return [], []
        last = self.read(FAILED_BRANCH)
        failed = set(last.members) if last else set()
        chosen: list[dict] = []
        notes: list[str] = []
        migration = False
        for pr in ranked:
            files = None if pr["isCrossRepository"] else self._files(latest, pr["headRefOid"])
            why = self._why_alone(pr, files, failed)
            if not why:
                migrates = self.train._touches_migrations(files)
                if migrates and migration:
                    why = "the group already has a migration"
                else:
                    migration = migration or migrates
                    chosen.append(pr)
            if why:
                notes.append(f"#{pr['number']} not grouped: {why}")
            if not chosen or len(chosen) == limit + 1:  # one spare, in case of a conflict
                break
        return chosen, notes

    def start(self, chosen: list[dict], latest: str, limit: int) -> Outcome:
        """Merge the chosen pull requests on top of latest and start their checks."""
        if self.dry_run:
            names = _names(p["number"] for p in chosen[:limit])
            return Outcome([f"dry run: would test {names} together"], hold=True)
        if self._ref(BUILD_BRANCH):  # left behind by a run that was interrupted
            self._delete(BUILD_BRANCH)
        self._create(BUILD_BRANCH, latest)
        lines: list[str] = []
        merged: list[int] = []
        tip = latest
        try:
            for pr in chosen:
                if len(merged) == limit:
                    break
                number, head = pr["number"], pr["headRefOid"]
                # The first line is the one GitHub writes for a merged pull request.
                message = (
                    f"Merge pull request #{number} from {self.owner}/{pr['headRefName']}\n\n"
                    f"{pr.get('title') or ''}\n\nMerge-Train-Member: #{number} {head}"
                )
                try:
                    commit = self._api(
                        f"{self.repo}/merges", "-f", f"base={BUILD_BRANCH}", "-f", f"head={head}",
                        "-f", f"commit_message={message}",
                    )
                except subprocess.CalledProcessError as error:
                    if "HTTP 409" not in (error.stderr or ""):
                        raise
                    commit = None
                if commit:
                    tip = commit["sha"]
                    merged.append(number)
                    continue
                lines.append(f"#{number} not grouped: it conflicts with the others")
                if not merged:
                    break
            if len(merged) < MIN_SIZE:
                return Outcome([*lines, "no group: fewer than two pull requests merge cleanly together"])
            self._create(GROUP_BRANCH, tip)
        finally:
            self._delete(BUILD_BRANCH)
        return Outcome([*lines, f"group {_names(merged)} started: testing them together as {tip[:9]}"], hold=True)


def _names(numbers) -> str:
    return " + ".join(f"#{n}" for n in numbers)


def step(train, repo: tuple[str, str], prs: list[dict], latest: str, result, now: datetime, *, dry_run: bool, limit: int) -> Outcome:
    """Do this run's group work. ``result`` is the ordinary train's Plan."""
    groups = Groups(train, *repo, dry_run=dry_run)
    try:
        group = groups.read(GROUP_BRANCH)
        if group:
            return groups.advance(group, prs, latest, now)
        if result.in_flight:
            return Outcome()
        waiting = [p for lane in result.ranked.values() for p in lane]
        chosen, notes = groups.choose(waiting, latest, now, limit)
        if len(chosen) < MIN_SIZE:
            return Outcome(notes)
        outcome = groups.start(chosen, latest, limit)
    except subprocess.CalledProcessError as error:
        # Unknown state: leave everything as it is, and make the run red.
        message = train._github_message(error.stderr or "")
        return Outcome([f"group step failed, will retry: {message}"], hold=True, problem=True)
    outcome.lines = [*notes, *outcome.lines]
    return outcome
