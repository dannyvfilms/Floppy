"""The lint job compares a pull request with the commit it was merged into.

Run: .venv/bin/python -m unittest scripts/tests/test_lint_ui_base.py
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

LINT = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "lint.yml"
STEP = "Choose the UI comparison base"


def steps() -> list[dict]:
    """Return the lint job's steps."""
    return yaml.safe_load(LINT.read_text(encoding="utf-8"))["jobs"]["lint"]["steps"]


def git(repo: str, *args: str) -> str:
    """Run git in the scratch repository."""
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(
        ["git", "-C", repo, *identity, *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def commit(repo: str, name: str) -> str:
    """Commit one new file and return the commit."""
    Path(repo, name).write_text(name, encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-qm", name)
    return git(repo, "rev-parse", "HEAD")


class UiComparisonBaseTests(unittest.TestCase):
    """Run the workflow's own script against a scratch merge commit."""

    def chosen_base(self, repo: str, event: str) -> str:
        script = next(s["run"] for s in steps() if s.get("name") == STEP)
        env_file = Path(repo, "github_env")
        subprocess.run(
            ["bash", "-c", script],
            cwd=repo,
            check=True,
            capture_output=True,
            env={
                **os.environ,
                "GITHUB_EVENT_NAME": event,
                "GITHUB_ENV": str(env_file),
                "OTHER_BASE": "before-push",
            },
        )
        return env_file.read_text(encoding="utf-8").strip().split("=", 1)[1]

    def test_latest_moving_after_the_event_is_not_part_of_the_pull_request(self):
        with tempfile.TemporaryDirectory() as repo:
            git(repo, "init", "-q", "-b", "latest")
            event_base = commit(repo, "start")
            git(repo, "checkout", "-qb", "feature")
            commit(repo, "mine")
            git(repo, "checkout", "-q", "latest")
            current = commit(repo, "someone-elses")
            git(repo, "checkout", "-q", "--detach", "latest")
            git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature")

            base = self.chosen_base(repo, "pull_request")

            self.assertEqual(base, current)
            self.assertNotEqual(base, event_base)
            self.assertEqual(git(repo, "diff", "--name-only", base, "HEAD"), "mine")

    def test_other_events_keep_their_base(self):
        with tempfile.TemporaryDirectory() as repo:
            git(repo, "init", "-q")
            commit(repo, "start")

            self.assertEqual(self.chosen_base(repo, "push"), "before-push")

    def test_no_later_step_overrides_the_chosen_base(self):
        overriding = [
            s.get("name") for s in steps() if "UI_ARCH_BASE" in s.get("env", {})
        ]

        self.assertEqual(overriding, [])
