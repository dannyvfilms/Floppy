"""Release issue recovery must only close reports resolved by a verified build."""

import contextlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from scripts import release_issue_recovery as recovery

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40
RUN = "https://github.com/dannyvfilms/Floppy/actions/runs/123"

# The manually closed report #2642, as returned by GitHub.
ISSUE_2642 = {
    "number": 2642,
    "state": "closed",
    "title": "[BUG] Container image publication failed for release v26.12.24",
    "user": {"login": "github-actions[bot]"},
}

FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
state = Path(os.environ["GH_STATE"])
if args[:2] == ["issue", "list"]:
    print(os.environ.get("EXISTING", ""))
elif args[:2] == ["issue", "create"]:
    issue = {"title": args[args.index("--title") + 1], "body": args[args.index("--body") + 1],
             "labels": [{"name": "bug"}]}
    state.write_text(json.dumps(issue))
    print("https://github.com/dannyvfilms/Floppy/issues/2642")
elif args[:2] == ["issue", "view"]:
    print(state.read_text())
elif args[:2] == ["issue", "edit"]:
    issue = {"title": args[args.index("--title") + 1], "body": args[args.index("--body") + 1],
             "labels": [{"name": "bug"}, {"name": "server"}], "repaired": True}
    state.write_text(json.dumps(issue))
else:
    sys.exit(1)
"""


class ReleaseReportStepTests(unittest.TestCase):
    def run_report(self, **overrides):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/docker-image.yml").read_text()
        )
        steps = workflow["jobs"]["report-release-failure"]["steps"]
        script = next(
            step["run"]
            for step in steps
            if step["name"] == "Open an issue for the failed tag"
        )
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        gh = root / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        state = root / "issue.json"
        env = {
            **os.environ,
            "PATH": f"{root}:{os.environ['PATH']}",
            "GH_STATE": str(state),
            "TAG": "v26.12.24",
            "BUILD_SHA": SHA,
            "RUN_URL": RUN,
            "BUILD_RESULT": "failure",
            "BUNDLED_RESULT": "skipped",
            "VERIFY_RESULT": "skipped",
            **overrides,
        }
        result = subprocess.run(  # noqa: S603 - executes the checked-in workflow step
            ["/bin/bash", "-c", script],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(state.read_text()) if state.exists() else None

    def test_publication_report_uses_form_and_repairs_labels(self):
        issue = self.run_report()
        self.assertEqual(issue["title"], ISSUE_2642["title"])
        self.assertTrue(issue["repaired"])
        for heading in (
            "What went wrong?",
            "How can we reproduce it?",
            "Where did this happen?",
            "Floppy version & commit",
            "Logs & diagnostics",
            "Diagnostics privacy acknowledgment",
        ):
            self.assertIn(f"### {heading}", issue["body"])
        self.assertIn("Server or installation", issue["body"])
        self.assertIn(SHA, issue["body"])
        self.assertIn(RUN, issue["body"])

    def test_verification_report_is_distinct_and_duplicates_are_skipped(self):
        issue = self.run_report(
            BUILD_RESULT="success", BUNDLED_RESULT="success", VERIFY_RESULT="failure"
        )
        self.assertIn("failed verification", issue["title"])
        self.assertIn("rollback", issue["body"])
        self.assertIsNone(self.run_report(EXISTING="42"))


class ReleaseRecoveryTests(unittest.TestCase):
    def test_only_release_refs_are_accepted(self):
        for ref in ("refs/heads/release", "refs/tags/v26.12.24"):
            self.assertTrue(recovery.release_ref(ref), ref)
        for ref in (
            "refs/heads/latest",
            "refs/tags/v26.12.24-rc1",
            "refs/pull/1/merge",
        ):
            self.assertFalse(recovery.release_ref(ref), ref)
        with patch.object(recovery.subprocess, "run") as run:
            recovery.recover("refs/tags/v26.12.24-rc1", SHA, RUN, "dannyvfilms/Floppy")
            run.assert_not_called()
        with self.assertRaises(ValueError):
            recovery.recover("refs/heads/release", "short", RUN, "dannyvfilms/Floppy")

    def test_only_open_bot_publication_reports_match(self):
        self.assertIsNone(recovery.failed_tag(ISSUE_2642))
        issue = {**ISSUE_2642, "state": "open"}
        self.assertEqual(recovery.failed_tag(issue), "v26.12.24")
        for changes in (
            {"user": {"login": "maintainer"}},
            {"pull_request": {}},
            {
                "title": "[BUG] Published container image failed verification for release v26.12.24"
            },
            {"title": issue["title"] + " (investigating)"},
        ):
            self.assertIsNone(recovery.failed_tag({**issue, **changes}), changes)

    def test_dry_run_and_close_link_the_successful_build(self):
        issue = {**ISSUE_2642, "state": "open"}
        pages = json.dumps([[ISSUE_2642], [issue]])
        response = subprocess.CompletedProcess([], 0, stdout=pages)
        with patch.object(recovery.subprocess, "run", return_value=response) as run:
            with patch.object(recovery, "is_ancestor", return_value=True):
                recovery.recover(
                    "refs/tags/v26.12.25", SHA, RUN, "dannyvfilms/Floppy", dry_run=True
                )
                self.assertEqual(run.call_count, 1)
                recovery.recover("refs/tags/v26.12.25", SHA, RUN, "dannyvfilms/Floppy")
        close = run.call_args.args[0]
        self.assertEqual(close[:4], ["gh", "issue", "close", "2642"])
        self.assertIn(RUN, close[-1])
        self.assertIn("v26.12.25", close[-1])
        self.assertIn("v26.12.24", close[-1])

    def test_unrelated_release_does_not_close(self):
        pages = json.dumps([[{**ISSUE_2642, "state": "open"}]])
        response = subprocess.CompletedProcess([], 0, stdout=pages)
        with patch.object(recovery.subprocess, "run", return_value=response) as run:
            with patch.object(recovery, "is_ancestor", return_value=False):
                recovery.recover("refs/heads/release", SHA, RUN, "dannyvfilms/Floppy")
        self.assertEqual(run.call_count, 1)

    def test_git_ancestry_including_annotated_and_missing_tags(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.chdir(directory):

            def git(*args):
                return subprocess.run(  # noqa: S603 - test creates an isolated git repository
                    [  # noqa: S607
                        "git",
                        "-c",
                        "user.name=Test",
                        "-c",
                        "user.email=test@example.com",
                        *args,
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()

            git("init", "-q")
            git("commit", "--allow-empty", "-qm", "failed build")
            first = git("rev-parse", "HEAD")
            git("tag", "-a", "v26.12.24", "-m", "failed")
            git("commit", "--allow-empty", "-qm", "fix")
            second = git("rev-parse", "HEAD")
            git("tag", "v26.12.25")
            self.assertTrue(recovery.is_ancestor("v26.12.24", first))
            self.assertTrue(recovery.is_ancestor("v26.12.24", second))
            self.assertFalse(recovery.is_ancestor("v26.12.25", first))
            self.assertFalse(recovery.is_ancestor("v26.12.23", second))

    def test_workflow_requires_all_release_gates(self):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/docker-image.yml").read_text()
        )
        job = workflow["jobs"]["recover-release-issues"]
        gates = {"test", "quality", "build", "bundled", "verify-image"}
        self.assertEqual(set(job["needs"]), gates)
        for gate in gates:
            self.assertIn(f"needs.{gate}.result == 'success'", job["if"])
        self.assertIn("refs/heads/release", job["if"])
        self.assertIn("refs/tags/v", job["if"])
        self.assertIn("!cancelled()", job["if"])
        self.assertEqual(job["permissions"], {"contents": "read", "issues": "write"})


if __name__ == "__main__":
    unittest.main()
