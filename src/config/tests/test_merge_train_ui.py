"""Tests for scripts/merge_train_ui.py with real Git repositories.

The base commit has committed bundles, as every branch from before 2026-12-24 does.
The pull request rebuilds them and latest deletes them.
"""

# ruff: noqa: S603, S607
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "merge_train_ui.py"
_spec = importlib.util.spec_from_file_location("merge_train_ui", _SCRIPT)
ui = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ui
_spec.loader.exec_module(ui)

GIT_ENV = {
    # No author or committer identity: the script under test must supply its own
    # (BOT), as it must on a fresh runner. Test-side commits pass one explicitly.
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    # A fresh runner has no identity at all. Require it even on older Git versions
    # that would otherwise prepare a --no-commit merge without one.
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "user.useConfigOnly",
    "GIT_CONFIG_VALUE_0": "true",
}


def fake_build(repo: Path) -> None:
    """Write bundles named after the hash of the frontend sources."""
    digest = hashlib.sha256()
    for path in sorted((repo / "frontend").rglob("*")):
        if path.is_file():
            digest.update(path.name.encode() + path.read_bytes())
    out = repo / "src" / "static" / "ui"
    out.mkdir(parents=True, exist_ok=True)
    tag = digest.hexdigest()[:8]
    (out / f"settings-islands-{tag}.js").write_text(f"bundle {tag}\n")
    (out / f"chunk-{tag}.js").write_text(f"chunk {tag}\n")
    (out / "markdown-islands.js").write_text(
        f"entry {tag}\n"
    )  # fixed name: both sides edit it


class GitCase(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        patcher = patch.dict(os.environ, GIT_ENV)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.origin = self.root / "origin.git"
        subprocess.run(
            ["git", "init", "-q", "--bare", "-b", "latest", self.origin], check=True
        )
        self.seed = self.root / "seed"
        subprocess.run(
            ["git", "clone", "-q", self.origin, self.seed],
            check=True,
            capture_output=True,
        )
        self.git(self.seed, "checkout", "-q", "-b", "latest")
        self.write(self.seed, "frontend/a.js", "a1\n")
        self.write(self.seed, "frontend/b.js", "b1\n")
        self.write(self.seed, "src/app/views.py", "v1\n")
        fake_build(self.seed)
        self.git(self.seed, "add", "-A")
        self.git(self.seed, "commit", "-q", "-m", "base")
        self.git(self.seed, "push", "-q", "origin", "latest")
        self.base_commit = self.rev(self.seed)

    def git(self, repo, *args):
        return subprocess.run(
            [
                "git",
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.com",
                *args,
            ],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def rev(self, repo, ref="HEAD"):
        return self.git(repo, "rev-parse", ref).strip()

    def write(self, repo, path, text):
        target = Path(repo) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit_all(self, repo, message, rebuild=True):
        if rebuild:
            shutil.rmtree(Path(repo) / "src/static/ui", ignore_errors=True)
            fake_build(Path(repo))
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", message)
        return self.rev(repo)

    def make_branches(self, pr_edit, latest_edit):
        """Return (pr head, latest) after each side edits from the common base."""
        self.git(self.seed, "checkout", "-q", "-b", "pr", self.base_commit)
        pr_edit(self.seed)
        head = self.commit_all(self.seed, "pr")
        self.git(self.seed, "push", "-q", "origin", "pr")
        self.git(self.seed, "checkout", "-q", "latest")
        latest_edit(self.seed)
        shutil.rmtree(self.seed / "src/static/ui", ignore_errors=True)
        base = self.commit_all(self.seed, "latest", rebuild=False)
        self.git(self.seed, "push", "-q", "origin", "latest")
        return head, base

    def publish(self, head, base, check=None):
        entry = {"number": 1, "branch": "pr", "head": head, "base": base}
        with patch.object(ui, "check_current", check or (lambda *_: None)):
            return ui.publish_one("o/r", "t", entry, push_env={}, remote_url=str(self.origin))

    def pushed_tree(self, ref="pr"):
        return {
            p: self.git(self.origin, "show", f"{ref}:{p}")
            for p in self.git(self.origin, "ls-tree", "-r", "--name-only", ref).split()
        }


class PublishTests(GitCase):
    def setUp(self):
        super().setUp()
        self.head, self.base = self.make_branches(
            lambda r: self.write(r, "frontend/a.js", "a-pr\n"),
            lambda r: self.write(r, "frontend/b.js", "b-latest\n"),
        )

    def assert_refused(self, message, head, base):
        with self.assertRaisesRegex(ui.RefreshError, message):
            self.publish(head, base)
        self.assertEqual(self.rev(self.origin, "pr"), head)

    def test_the_branch_really_conflicts_before(self):
        merge = subprocess.run(
            ["git", "merge-tree", "--write-tree", self.head, self.base],
            cwd=self.origin,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(merge.returncode, 1, merge.stderr)
        self.assertIn("src/static/ui/", merge.stdout)

    def test_publishes_one_merge_commit_without_the_bundles(self):
        """The runner has no Git identity, so the script supplies its own."""
        self.assertNotIn("GIT_AUTHOR_NAME", os.environ)
        self.publish(self.head, self.base)
        self.assertEqual(
            self.git(self.origin, "rev-list", "--parents", "-n1", "pr").split()[1:],
            [self.head, self.base],
        )
        self.assertEqual(
            self.pushed_tree(),
            {"frontend/a.js": "a-pr\n", "frontend/b.js": "b-latest\n", "src/app/views.py": "v1\n"},
        )

    def test_only_the_pull_request_branch_is_touched(self):
        before = self.rev(self.origin, "latest")
        self.publish(self.head, self.base)
        self.assertEqual(self.rev(self.origin, "latest"), before)
        refs = self.git(self.origin, "for-each-ref", "--format=%(refname)").split()
        self.assertEqual(sorted(refs), ["refs/heads/latest", "refs/heads/pr"])

    def test_any_other_conflict_stays_manual(self):
        for path in ("frontend/a.js", "src/app/views.py", "src/app/migrations/0100_a.py"):
            with self.subTest(path):
                self.git(self.seed, "push", "-q", "origin", "--delete", "pr")
                self.git(self.seed, "branch", "-q", "-D", "pr")
                self.git(self.seed, "reset", "-q", "--hard", self.base_commit)
                self.git(self.seed, "push", "-q", "-f", "origin", "latest")
                head, base = self.make_branches(
                    lambda r, p=path: self.write(r, p, "pr\n"),
                    lambda r, p=path: self.write(r, p, "latest\n"),
                )
                self.assert_refused(f"conflicts outside src/static/ui/.*{path}", head, base)

    def test_bundles_that_came_back_to_latest_are_not_deleted(self):
        base = self.commit_all(self.seed, "bundles are back")
        self.git(self.seed, "push", "-q", "origin", "latest")
        self.assert_refused("committed files", self.head, base)

    def test_newer_agent_push_is_never_overwritten(self):
        self.git(self.seed, "checkout", "-q", "pr")
        self.write(self.seed, "frontend/new.js", "agent\n")
        newer = self.commit_all(self.seed, "agent push", rebuild=False)
        self.git(self.seed, "push", "-q", "origin", "pr")
        with self.assertRaises(ui.RefreshError):
            self.publish(self.head, self.base)
        self.assertEqual(self.rev(self.origin, "pr"), newer)

    def test_lost_eligibility_or_moved_latest_stops_before_any_push(self):
        def stale(*_):
            raise ui.StaleError("latest moved")

        with self.assertRaises(ui.StaleError):
            self.publish(self.head, self.base, check=stale)
        self.assertEqual(self.rev(self.origin, "pr"), self.head)

    def test_one_failed_pr_does_not_stop_the_others(self):
        plan = [
            {"number": 7, "branch": "x", "head": "a" * 40, "base": "b" * 40},
            {"number": 1, "branch": "pr", "head": self.head, "base": self.base},
        ]
        with (
            patch.object(ui, "check_current", lambda *_: None),
            patch.object(ui, "_auth_env", lambda _t: {}),
            patch.object(ui, "_finish_comment") as comment,
            patch.object(
                ui, "publish_one", side_effect=[ui.RefreshError("boom"), "#1 refreshed"]
            ),
        ):
            lines, failed = ui.publish(plan, "o/r", "t")
        self.assertTrue(failed)
        self.assertEqual(len(lines), 2)
        self.assertIn(
            f"merge-train-ui-v2:{'a' * 40}:{'b' * 40}:failed", comment.call_args_list[0].args[2]
        )

    def test_status_update_does_not_overwrite_a_newer_attempt(self):
        entry = {"number": 1, "head": "a" * 40, "base": "b" * 40, "started_comment": "42"}
        with patch.object(ui, "_gh_json", return_value={"body": "a newer status"}) as gh:
            ui._finish_comment("o/r", entry, "failed")
        self.assertEqual(gh.call_count, 1)
