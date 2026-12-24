"""Documentation-only pull requests pass "test (3.12)" without the suite.

The check is required, so the workflow must start for every pull request and
decide inside what to run. These tests run the workflow's own scripts: only a
pull request that changes nothing but Markdown and docs/ may skip the suite,
and the roll-up accepts that only when the documentation checks passed.

Run: .venv/bin/python -m unittest scripts/tests/test_docs_only_pr.py
"""

import itertools
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load(
    (ROOT / ".github" / "workflows" / "app-tests.yml").read_text(encoding="utf-8")
)
JOBS = WORKFLOW["jobs"]
SUITE_JOBS = (
    "test_db_template",
    "discover",
    "test_shards",
    "oauth_postgres",
    "migration_replays",
    "migration_checks",
    "upgrade",
)


def step_script(job: str, key: str, value: str) -> str:
    """Return the script of the one step of ``job`` whose ``key`` has ``value``."""
    (step,) = [s for s in JOBS[job]["steps"] if value in str(s.get(key, ""))]
    return step["run"]


def run(command, **kwargs):
    """Run a command and return the finished process."""
    return subprocess.run(  # noqa: S603
        command, capture_output=True, text=True, check=False, timeout=30, **kwargs
    )


class ScopeScriptTests(unittest.TestCase):
    """The changed-files step, against real merge commits."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.repo = Path(scratch.name)
        self.git("init", "-q", "-b", "base")
        self.write("src/app.py", "code\n" * 20)
        self.write("README.md", "readme\n")
        self.commit()

    def git(self, *args):
        result = run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
            cwd=self.repo,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def write(self, path, text="x\n"):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "c")

    def docs_only(self) -> bool:
        """Run the step on whatever HEAD is."""
        output = self.repo.parent / f"{self.repo.name}.output"
        self.addCleanup(output.unlink, missing_ok=True)
        output.write_text("", encoding="utf-8")
        result = run(
            ["bash", "-c", step_script("docs_scope", "id", "scope")],
            cwd=self.repo,
            env={**os.environ, "GITHUB_OUTPUT": str(output)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return output.read_text(encoding="utf-8").strip() == "docs_only=true"

    def merged(self, change) -> bool:
        """Make ``change`` on a branch and decide on its merge into base."""
        self.git("checkout", "-q", "-b", "pr")
        change()
        self.commit()
        self.git("checkout", "-q", "base")
        self.git("merge", "-q", "--no-ff", "-m", "m", "pr")
        return self.docs_only()

    def test_markdown_and_docs_only(self):
        def change():
            self.write(".github/PULL_REQUEST_TEMPLATE.md")
            self.write("docs/brand/logo.svg")
            self.write("mcp_server/README.md")

        self.assertTrue(self.merged(change))

    def test_any_other_file_runs_the_suite(self):
        def change():
            self.write("README.md", "changed\n")
            self.write("src/templates/page.html")

        self.assertFalse(self.merged(change))

    def test_moving_code_into_docs_runs_the_suite(self):
        def change():
            self.write("docs/kept.md")
            self.git("mv", "src/app.py", "docs/app.py")

        self.assertFalse(self.merged(change))

    def test_an_empty_change_runs_the_suite(self):
        self.assertFalse(self.merged(lambda: None))

    def test_a_commit_that_is_not_a_merge_runs_the_suite(self):
        self.write("docs/a.md")
        self.commit()
        self.assertFalse(self.docs_only())


class WiringTests(unittest.TestCase):
    """What a documentation-only run skips, and what it cannot touch."""

    def test_the_workflow_starts_for_every_pull_request(self):
        # PyYAML reads the "on" key as True. A filter here means a required
        # check that is never reported.
        self.assertFalse(WORKFLOW[True]["pull_request"])

    def test_only_a_pull_request_can_be_documentation_only(self):
        output = " ".join(JOBS["docs_scope"]["outputs"]["docs_only"].split())
        self.assertEqual(
            output,
            "${{ (github.event_name == 'pull_request' && "
            "steps.scope.outputs.docs_only == 'true') && 'true' || 'false' }}",
        )

    def test_every_suite_job_runs_unless_the_pull_request_is_documentation(self):
        for name in SUITE_JOBS:
            with self.subTest(job=name):
                job = JOBS[name]
                self.assertIn("docs_scope", job["needs"])
                # !cancelled(): a failed scope job must not skip the suite.
                self.assertIn("!cancelled()", job["if"])
                self.assertIn("needs.docs_scope.outputs.docs_only != 'true'", job["if"])

    def test_a_new_job_is_classified(self):
        other = {
            "docs_scope",
            "quick_checks",
            "docs_checks",
            "reuse_decision",
            "baseline_note",
            "release_lint",
            "test",
        }
        self.assertEqual(set(JOBS), other | set(SUITE_JOBS))

    def test_tests_that_read_documents_run_on_documentation_only(self):
        script = step_script("docs_checks", "name", "Tests that read documentation")
        reads = re.compile(r'(?:ROOT|_ROOT)\s*/\s*"(?:docs[/"]|[\w.-]+\.md")')
        paths = itertools.chain(
            (ROOT / "src").rglob("test_*.py"), (ROOT / "scripts/tests").glob("test_*.py")
        )
        for path in paths:
            if not reads.search(path.read_text(encoding="utf-8")):
                continue
            relative = path.relative_to(ROOT).as_posix()
            if relative.startswith("src/"):
                wanted = relative[len("src/") : -len(".py")].replace("/", ".")
            else:
                wanted = relative
            with self.subTest(test=relative):
                self.assertIn(wanted, script)
        # Reads docs/agents/domain_model.md through app.domain_vocabulary.
        self.assertIn("app.tests.test_domain_vocabulary", script)


class RollUpTests(unittest.TestCase):
    """ "test (3.12)" on a documentation-only run."""

    def test_passes_only_when_the_documentation_checks_did(self):
        script = step_script("test", "id", "jobs")
        results = ("success", "failure", "skipped", "cancelled")
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / "output"
            for scope, docs, shards, migration in itertools.product(
                results, results, results, results
            ):
                env = {
                    "PATH": "/usr/bin:/bin",
                    "GITHUB_OUTPUT": str(output),
                    "DOCS_ONLY": "true",
                    "SCOPE_RESULT": scope,
                    "QUICK_RESULT": "success",
                    "DOCS_RESULT": docs,
                    "SHARD_RESULT": shards,
                    "MIGRATION_RESULT": migration,
                    "OAUTH_RESULT": "skipped",
                    "REPLAY_RESULT": "skipped",
                    "UPGRADE": "run",
                    "DECISION_RESULT": "success",
                    "DECISION": "run",
                    "DISCOVER_RESULT": "skipped",
                }
                passed = run(["bash", "-e", "-c", script], env=env).returncode == 0
                expected = scope == docs == "success" and (
                    shards == migration == "skipped"
                )
                self.assertEqual(passed, expected, env)


if __name__ == "__main__":
    unittest.main()
