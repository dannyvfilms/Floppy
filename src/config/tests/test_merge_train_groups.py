"""Tests for scripts/merge_train_groups.py, which lands several PRs as one commit.

Its token bypasses the ruleset on latest, so most of these check what it refuses.
"""

import itertools
import json
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import yaml

from config.tests import test_merge_train as base

_ROOT = Path(__file__).resolve().parents[3]
train = base.train
REPO = "repos/o/r"
LATEST = "a" * 40
GROUP, BUILD, FAILED = "merge-train/group", "merge-train/build", "merge-train/failed"


def sha(number):
    """Return a full-length head SHA for a PR number."""
    return f"{number:040x}"


def green(number, **kwargs):
    """Build an approved PR whose own checks passed."""
    head = kwargs.pop("head", sha(number))
    made = base.pr(number, checks=kwargs.pop("checks", base.passed()), **kwargs)
    made["headRefOid"] = head
    made["title"] = f"Title {number}"
    return made


def red():
    """Return one failed required check next to two that passed."""
    lint, *others = base.passed()
    return [(lint[0], "COMPLETED", "FAILURE", *lint[3:]), *others]


class FakeGitHub:
    """Branches, commits and checks, enough to build and land a group."""

    def __init__(self, prs, *, behind=2, files=None, conflicts=(), latest=LATEST):
        """Start with only latest; ``files`` maps a head SHA to its paths."""
        self.prs = prs
        self.behind = behind
        self.files = files or {}
        self.conflicts = set(conflicts)
        self.refs = {"latest": latest}
        self.commits = {}
        self.checks = {}
        self.updated = []
        self.writes = []
        self.committed = base.NOW
        self.fail_reads = False

    def error(self, code):
        raise subprocess.CalledProcessError(1, "gh", stderr=f"gh: refused (HTTP {code})")

    def __call__(self, *args):
        fields = {}
        for flag, value in itertools.pairwise(args):
            if flag in {"-f", "-F"}:
                key, _, content = value.partition("=")
                fields[key] = content
        method = args[args.index("-X") + 1] if "-X" in args else ("POST" if fields else "GET")
        path = next((a for a in args if a.startswith("repos/")), None)
        if path is None:
            return self.graphql()
        path = path.removeprefix(f"{REPO}/")
        if method != "GET":
            self.writes.append((method, path))
        return json.dumps(self.route(method, path, fields, args) or {})

    def graphql(self):
        for made in self.prs:
            made.setdefault("title", "")
        latest = {"oid": self.refs["latest"], "committedDate": base._iso()}
        return json.dumps({"data": {"repository": {
            "ref": {"target": latest}, "pullRequests": {"nodes": self.prs}}}})

    def route(self, method, path, fields, args):
        if path.startswith("compare/"):
            head = path.split("...")[1]
            names = self.files.get(head, ["src/app/x.py"])
            if "--jq" in args:
                return {"behind": self.behind, "files": names, "count": len(names)}
            return {"files": [{"filename": n} for n in names]}
        if path.endswith("/update-branch"):
            self.updated.append(int(path.split("/")[1]))
            return {}
        if path.startswith("git/ref/heads/"):
            branch = path.removeprefix("git/ref/heads/")
            if self.fail_reads:
                self.error(502)
            if branch not in self.refs:
                self.error(404)
            return {"object": {"sha": self.refs[branch]}}
        if path == "git/refs":
            branch = fields["ref"].removeprefix("refs/heads/")
            if branch in self.refs:
                self.error(422)
            self.refs[branch] = fields["sha"]
            return {}
        if path.startswith("git/refs/heads/"):
            branch = path.removeprefix("git/refs/heads/")
            if method == "DELETE":
                del self.refs[branch]
                return {}
            if fields["force"] != "false" or not self.contains(fields["sha"], self.refs[branch]):
                self.error(422)
            self.refs[branch] = fields["sha"]
            return {}
        if path == "merges":
            if fields["head"] in self.conflicts:
                self.error(409)
            parents = [self.refs[fields["base"]], fields["head"]]
            made = f"{len(self.commits) + 1:040d}"
            self.commits[made] = (fields["commit_message"], parents)
            self.refs[fields["base"]] = made
            return {"sha": made}
        if path.startswith("git/commits/"):
            message, parents = self.commits.get(path.split("/")[-1], ("Older work", ["f" * 40]))
            return {"message": message, "parents": [{"sha": p} for p in parents],
                    "committer": {"date": self.committed.isoformat()}}
        if "/check-runs" in path:
            return [{"check_runs": self.checks.get(path.split("/")[1], [])}]
        message = f"unexpected call: {method} {path}"
        raise AssertionError(message)

    def contains(self, commit, wanted):
        while commit in self.commits:
            if commit == wanted:
                return True
            commit = self.commits[commit][1][0]
        return commit == wanted

    def report(self, conclusion="success", app=15368, skip=(), **changed):
        """Report the required checks on the group's commit."""
        self.checks[self.refs[GROUP]] = [
            {"name": n, "status": "completed", "conclusion": changed.get(n.split()[0], conclusion),
             "app": {"id": app}}
            for n in sorted(train.REQUIRED_CHECKS) if n not in skip
        ]


class GroupCase(TestCase):
    """Shared helpers."""

    def run_train(self, github, *argv, mode="true", size=""):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(sys, "path", [str(_ROOT / "scripts"), *sys.path]),
            patch.object(train, "_gh", github),
            patch.object(train, "time"),
            patch.object(train, "datetime", base._Clock),
            patch.dict("os.environ", {
                "GH_REPO": "o/r", "MERGE_TRAIN_GROUP": mode, "MERGE_TRAIN_GROUP_SIZE": size,
                "GITHUB_STEP_SUMMARY": str(Path(tmp) / "summary")}),
        ):
            code = train.main(["merge_train.py", *argv])
            summary = Path(tmp) / "summary"
            self.summary = summary.read_text() if summary.exists() else ""
        return code

    def started(self, *numbers, **kwargs):
        github = FakeGitHub([green(n) for n in numbers], **kwargs)
        self.assertEqual(self.run_train(github), 0)
        self.assertIn(GROUP, github.refs)
        return github

    def members(self, github):
        found, commit = [], github.refs[GROUP]
        while commit in github.commits:
            message, parents = github.commits[commit]
            found.insert(0, int(message.split("#")[1].split()[0]))
            commit = parents[0]
        return found


class SwitchTests(GroupCase):
    """Off means off, and a dry run writes nothing."""

    def test_off_by_default(self):
        for mode in ("", "false", "TRUE", "1"):
            with self.subTest(mode=mode):
                github = FakeGitHub([green(1), green(2)])
                self.run_train(github, mode=mode)
                self.assertEqual(github.updated, [1, 2])
                self.assertEqual(set(github.refs), {"latest"})

    def test_dry_run_mode_reports_and_leaves_the_train_working(self):
        github = FakeGitHub([green(1), green(2)])
        self.assertEqual(self.run_train(github, mode="dry-run"), 0)
        self.assertIn("would test #1 + #2 together", self.summary)
        self.assertEqual(github.updated, [1, 2])
        self.assertEqual(set(github.refs), {"latest"})

    def test_dry_run_flag_shows_what_a_real_run_would_do(self):
        github = FakeGitHub([green(1), green(2)])
        self.run_train(github, "--dry-run")
        self.assertIn("would test #1 + #2 together", self.summary)
        self.assertNotIn("would update", self.summary)
        self.assertEqual(github.writes, [])

    def test_dry_run_flag_writes_nothing_even_for_a_green_group(self):
        github = self.started(1, 2)
        github.report()
        github.writes.clear()
        self.run_train(github, "--dry-run")
        self.assertIn("would land group #1 + #2", self.summary)
        self.assertEqual(github.writes, [])


class StartTests(GroupCase):
    """Which pull requests are tested together."""

    def test_builds_one_merge_per_pr_and_refreshes_nothing(self):
        github = self.started(1, 2, 3, 4)
        self.assertEqual(self.members(github), [1, 2, 3])
        self.assertEqual(github.updated, [])
        self.assertNotIn(BUILD, github.refs)
        self.assertEqual(github.refs["latest"], LATEST)
        message, parents = github.commits[github.refs[GROUP]]
        self.assertTrue(message.startswith("Merge pull request #3 from o/branch-3\n\nTitle 3\n"))
        self.assertEqual(parents[1], sha(3))

    def test_only_pull_request_branches_are_touched_never_a_new_pr(self):
        github = self.started(1, 2)
        self.assertFalse([p for _, p in github.writes if p.startswith(("pulls", "issues"))])

    def test_size_is_bounded(self):
        for value, expected in (("2", 2), ("99", 4), ("junk", 3)):
            with self.subTest(value=value):
                github = FakeGitHub([green(n) for n in range(1, 7)])
                self.run_train(github, size=value)
                self.assertEqual(len(self.members(github)), expected)

    def test_waits_until_nothing_is_in_flight(self):
        github = FakeGitHub([green(1), green(2)], behind=0)
        self.run_train(github)
        self.assertNotIn(GROUP, github.refs)

    def test_conflicting_pr_is_left_out_and_the_next_takes_its_place(self):
        github = self.started(1, 2, 3, 4, conflicts=[sha(2)])
        self.assertEqual(self.members(github), [1, 3, 4])

    def test_too_few_that_merge_leaves_no_branch_and_the_train_carries_on(self):
        github = FakeGitHub([green(1), green(2)], conflicts=[sha(2)])
        self.run_train(github)
        self.assertEqual(set(github.refs), {"latest"})
        self.assertEqual(github.updated, [1, 2])

    def test_one_migration_per_group(self):
        path = "src/app/migrations/0200_x.py"
        github = self.started(1, 2, 3, files={sha(1): [path], sha(2): [path]})
        self.assertEqual(self.members(github), [1, 3])

    def test_ui_changes_can_share_a_group(self):
        path = "frontend/a.tsx"
        github = self.started(1, 2, files={sha(1): [path], sha(2): [path]})
        self.assertEqual(self.members(github), [1, 2])

    def test_prs_that_must_go_alone(self):
        alone = {
            "fork": (green(2, fork=True), {}),
            "red": (green(2, checks=red()), {}),
            "workflow": (green(2), {sha(2): [".github/workflows/lint.yml"]}),
            "train": (green(2), {sha(2): ["scripts/merge_train.py"]}),
            "long diff": (green(2), {sha(2): ["x.py"] * 300}),
            "draft": (green(2, draft=True), {}),
            "unapproved": (green(2, enabled=None), {}),
        }
        for name, (made, files) in alone.items():
            with self.subTest(name):
                github = FakeGitHub([green(1), made, green(3)], files=files)
                self.run_train(github)
                self.assertEqual(self.members(github), [1, 3])

    def test_unfinished_checks_do_not_keep_a_pr_out(self):
        """On 2026-12-24 healthy PRs waited together five times and none was green."""
        half = [*base.passed()[:1], *base.running()[1:]]
        for name, checks in {"running": base.running(), "half": half, "none": []}.items():
            with self.subTest(name):
                github = FakeGitHub([green(n, checks=checks) for n in (1, 2, 3)])
                self.run_train(github)
                self.assertEqual(self.members(github), [1, 2, 3])

    def test_first_in_the_queue_is_never_passed_over(self):
        prs = [green(1, enabled="2026-10-04T01:00:00Z"), green(2), green(3)]
        github = FakeGitHub(prs, files={sha(1): [".github/workflows/lint.yml"]})
        self.run_train(github)
        self.assertNotIn(GROUP, github.refs)
        self.assertIn(1, github.updated)


class LandTests(GroupCase):
    """latest moves only to a commit whose checks all passed."""

    def assert_not_landed(self, github, *, kept):
        self.assertEqual(github.refs["latest"], LATEST)
        self.assertEqual(GROUP in github.refs, kept)

    def test_green_group_lands_as_the_tested_commit(self):
        github = self.started(1, 2)
        github.report()
        tested = github.refs[GROUP]
        self.assertEqual(self.run_train(github), 0)
        self.assertEqual(github.refs, {"latest": tested})
        self.assertEqual(github.updated, [])

    def test_running_or_incomplete_checks_hold_everything(self):
        reports = {
            "none": lambda _: None,
            "one missing": lambda g: g.report(skip=["migration-order"]),
            "another app": lambda g: g.report(app=1),
            "one queued": lambda g: (
                g.report(), g.checks[g.refs[GROUP]][0].update(status="queued", conclusion=None)),
        }
        for name, report in reports.items():
            with self.subTest(name):
                github = self.started(1, 2)
                report(github)
                self.assertEqual(self.run_train(github), 0)
                self.assert_not_landed(github, kept=True)
                self.assertEqual(github.updated, [])

    def test_anything_but_success_drops_the_group_and_goes_one_at_a_time(self):
        for conclusion in ("failure", "cancelled", "skipped", "neutral", "timed_out"):
            with self.subTest(conclusion):
                github = self.started(1, 2)
                github.report(lint=conclusion)
                self.assertEqual(self.run_train(github), 0)
                self.assert_not_landed(github, kept=False)
                self.assertEqual(github.updated, [1, 2])

    def test_a_failed_group_is_not_tried_again(self):
        github = self.started(1, 2)
        github.report(conclusion="failure")
        self.run_train(github)
        self.run_train(github)
        self.assertEqual(set(github.refs), {"latest", FAILED})

    def test_after_a_failed_group_a_pr_has_to_pass_alone_first(self):
        github = self.started(1, 2)
        github.report(test="failure")
        self.run_train(github)
        for checks, grouped in ((base.running(), False), (base.passed(), True)):
            with self.subTest(grouped=grouped):
                github.prs = [
                    green(n, head=sha(n + 10), checks=checks) for n in (1, 2)
                ]
                self.run_train(github)
                self.assertEqual(GROUP in github.refs, grouped)

    def test_a_second_failure_replaces_the_first(self):
        github = self.started(1, 2)
        github.refs[FAILED] = "e" * 40
        github.report(conclusion="failure")
        tip = github.refs[GROUP]
        self.run_train(github)
        self.assertEqual(github.refs[FAILED], tip)

    def test_green_group_is_dropped_when_something_changed(self):
        changes = {
            "latest moved": lambda g: g.refs.update(latest="b" * 40),
            "new commit": lambda g: g.prs[0].update(headRefOid=sha(99)),
            "approval withdrawn": lambda g: g.prs[0].update(autoMergeRequest=None),
            "back to draft": lambda g: g.prs[0].update(isDraft=True),
            "closed": lambda g: g.prs.pop(0),
        }
        for name, change in changes.items():
            with self.subTest(name):
                github = self.started(1, 2)
                github.report()
                change(github)
                before = github.refs["latest"]
                self.run_train(github)
                self.assertEqual(github.refs["latest"], before)
                self.assertNotIn(GROUP, github.refs)
                self.assertNotIn(FAILED, github.refs)

    def test_a_merge_that_overtakes_the_landing_wins(self):
        github = self.started(1, 2)
        github.report()
        real = github.route

        def overtaken(method, path, fields, args):
            if method == "PATCH":
                github.refs["latest"] = "b" * 40
            return real(method, path, fields, args)

        github.route = overtaken
        self.run_train(github)
        self.assertEqual(github.refs, {"latest": "b" * 40})

    def test_a_branch_the_train_did_not_build_never_lands(self):
        """Someone pushes an extra, untrusted commit on top of the group."""
        github = self.started(1, 2)
        extra = "c" * 40
        github.commits[extra] = ("Sneaked in", [github.refs[GROUP]])
        github.refs[GROUP] = extra
        github.report()
        self.run_train(github)
        self.assert_not_landed(github, kept=False)

    def test_a_member_line_must_name_the_merged_commit(self):
        github = self.started(1, 2)
        message, parents = github.commits[github.refs[GROUP]]
        github.commits[github.refs[GROUP]] = (message, [parents[0], "d" * 40])
        github.report()
        self.run_train(github)
        self.assert_not_landed(github, kept=False)

    def test_checks_that_never_start_or_finish_drop_the_group(self):
        for age, report in ((timedelta(minutes=31), False), (timedelta(hours=3), True)):
            with self.subTest(age=age):
                github = self.started(1, 2)
                if report:
                    github.report(skip=["lint"])
                github.committed = base.NOW - age
                self.run_train(github)
                self.assert_not_landed(github, kept=False)

    def test_an_api_error_changes_nothing_and_turns_the_run_red(self):
        github = self.started(1, 2)
        github.report()
        github.writes.clear()
        github.fail_reads = True
        self.assertEqual(self.run_train(github), 1)
        self.assertEqual((github.writes, github.updated), ([], []))


class WorkflowTests(TestCase):
    """Every required check runs on the group branch, under its exact name."""

    @staticmethod
    def load(name):
        path = _ROOT / ".github" / "workflows" / f"{name}.yml"
        return yaml.safe_load(path.read_text(encoding="utf-8"))

    def test_required_workflows_run_on_a_push_to_the_group(self):
        for name in ("app-tests", "lint", "migration-order"):
            push = self.load(name)[True]["push"]
            self.assertIn(GROUP, push["branches"], name)
            self.assertNotIn("paths", push, name)

    def test_migration_order_checks_the_group_against_latest(self):
        workflow = self.load("migration-order")
        job = workflow["jobs"]["migration-order"]
        self.assertIn(f"github.ref == 'refs/heads/{GROUP}'", job["if"])
        self.assertIn("|| github.sha", job["steps"][0]["with"]["ref"])
        for step in job["steps"][1:3]:
            self.assertIn("|| 'latest'", step["env"]["BASE_REF"])
        recheck = workflow["jobs"]["recheck-open-pull-requests"]
        self.assertEqual(recheck["if"], "github.ref == 'refs/heads/latest'")

    def test_the_train_wakes_when_a_group_check_finishes(self):
        job = self.load("merge-train")["jobs"]["merge-train"]
        self.assertIn(f"github.event.workflow_run.head_branch == '{GROUP}'", job["if"])
        env = job["steps"][-1]["env"]
        self.assertIn(f"head_branch != '{GROUP}'", env["CI_HEAD"])
        self.assertEqual(env["MERGE_TRAIN_GROUP"], "${{ vars.MERGE_TRAIN_GROUP }}")
