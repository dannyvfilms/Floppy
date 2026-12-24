"""Pull requests must not hold runners for work that cannot matter.

Every job shares one small pool of runners, so a run nobody needs delays the
ones a merge is waiting for. These tests hold the workflows to that, and to the
limits that keep it safe: nothing on latest or in the publish gate is cancelled
or skipped by it, and a required check is never skipped.

Run: .venv/bin/python -m unittest scripts/tests/test_ci_runner_use.py
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load(name: str) -> dict:
    """Parse a workflow. PyYAML reads the "on" key as True."""
    path = ROOT / ".github" / "workflows" / f"{name}.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


class RunnerUseTests(unittest.TestCase):
    def test_a_newer_push_cancels_only_pull_request_runs(self):
        for name in ("app-tests", "lint"):
            with self.subTest(workflow=name):
                self.assertEqual(
                    load(name)["concurrency"],
                    {
                        "group": f"{name}-${{{{ github.event_name == 'pull_request' "
                        "&& github.ref || github.run_id }}",
                        "cancel-in-progress": True,
                    },
                )

    def test_a_cancelled_run_ends_without_waiting_for_a_runner(self):
        # A run in the same concurrency group stays pending until the cancelled
        # one ends, and a job with always() still queues for a runner.
        for workflow in ("app-tests", "lint"):
            for name, job in load(workflow)["jobs"].items():
                with self.subTest(workflow=workflow, job=name):
                    self.assertNotIn("always()", str(job.get("if", "")))
        self.assertEqual(load("app-tests")["jobs"]["test"]["if"], "${{ !cancelled() }}")

    def test_long_jobs_wait_for_the_quick_checks(self):
        jobs = load("app-tests")["jobs"]
        for name in ("test_shards", "oauth_postgres", "migration_replays", "upgrade"):
            with self.subTest(job=name):
                self.assertIn("quick_checks", jobs[name]["needs"])
                self.assertIn("needs.quick_checks.result == 'success'", jobs[name]["if"])
        # Skipped shards must not read as a pass.
        self.assertIn("quick_checks", jobs["test"]["needs"])
        (step,) = [s for s in jobs["test"]["steps"] if s.get("id") == "jobs"]
        self.assertIn('"$QUICK_RESULT" != success', step["run"])

    def test_required_checks_always_start_and_always_run(self):
        for name in ("lint", "migration-order", "app-tests"):
            with self.subTest(workflow=name):
                trigger = load(name)[True]["pull_request"] or {}
                self.assertNotIn("paths", trigger)
                self.assertNotIn("paths-ignore", trigger)
        self.assertNotIn("if", load("lint")["jobs"]["lint"])
        self.assertIn("edited", load("lint")[True]["pull_request"]["types"])

    def test_code_scanning_covers_latest_and_other_repositories(self):
        # Not head.repo.fork: this repository is a fork, so that is always true.
        self.assertEqual(
            load("codeql")["jobs"]["analyze"]["if"],
            "github.event_name != 'pull_request' || "
            "github.event.pull_request.head.repo.full_name != github.repository",
        )

    def test_coverage_does_not_hold_runners_on_every_push(self):
        triggers = load("coverage")[True]
        self.assertNotIn("push", triggers)
        self.assertIn("schedule", triggers)

    def test_the_publish_gate_keeps_every_optional_check(self):
        docker = load("docker-image")
        self.assertNotIn("paths", docker[True]["push"])
        self.assertNotIn("if", docker["jobs"]["test"])
        output = " ".join(
            load("app-tests")["jobs"]["docs_scope"]["outputs"]["upgrade"].split()
        )
        self.assertEqual(
            output,
            "${{ (github.event_name == 'pull_request' && "
            "steps.upgrade.outputs.upgrade == 'skip') && 'skip' || 'run' }}",
        )


class ChangedPathTests(unittest.TestCase):
    """The two steps that decide from a pull request's files, on real merges."""

    def decide(self, workflow, job, step_id, path):
        """Merge a branch that changes only ``path`` and run the step on it."""
        (step,) = [s for s in load(workflow)["jobs"][job]["steps"] if s.get("id") == step_id]
        with tempfile.TemporaryDirectory() as scratch:
            repo = Path(scratch) / "repo"
            repo.mkdir()
            output = Path(scratch) / "output"

            def git(*args):
                subprocess.run(  # noqa: S603
                    ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],  # noqa: S607
                    cwd=repo, check=True, capture_output=True, timeout=30,
                )

            git("init", "-q", "-b", "base")
            git("commit", "-q", "--allow-empty", "-m", "c")
            git("checkout", "-q", "-b", "pr")
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text("x\n", encoding="utf-8")
            git("add", "-A")
            git("commit", "-q", "-m", "c")
            git("checkout", "-q", "base")
            git("merge", "-q", "--no-ff", "-m", "m", "pr")
            subprocess.run(  # noqa: S603
                ["bash", "-c", step["run"]],  # noqa: S607
                cwd=repo, check=True, capture_output=True, timeout=30,
                env={**os.environ, "GITHUB_OUTPUT": str(output),
                     "GITHUB_EVENT_NAME": "pull_request"},
            )
            return output.read_text(encoding="utf-8").strip().split("=")[1]

    def test_upgrade_replay_runs_for_what_an_upgrade_reads(self):
        cases = {
            "src/app/migrations/0001_initial.py": "run",
            "src/app/migration_operations.py": "run",
            "src/app/mixins.py": "run",
            "src/integrations/oauth_models.py": "run",
            "src/app/models/item.py": "run",
            "src/users/models.py": "run",
            "src/app/tests/test_reliable_sync_migration.py": "run",
            "src/app/tests/migrations/__init__.py": "run",
            "src/config/settings.py": "run",
            "uv.lock": "run",
            "src/app/views.py": "skip",
            "src/templates/base.html": "skip",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(
                    self.decide("app-tests", "docs_scope", "upgrade", path), expected
                )

    def test_audits_run_for_dependency_changes(self):
        cases = {
            "uv.lock": "true",
            "expo/package-lock.json": "true",
            ".github/npm-audit-exceptions.json": "true",
            "src/app/views.py": "false",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(
                    self.decide("lint", "lint", "dependencies", path), expected
                )


if __name__ == "__main__":
    unittest.main()
