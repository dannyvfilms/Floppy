"""Check screenshot worktree placement from main and linked checkouts."""

import tempfile
import unittest
from pathlib import Path

from scripts.pr_screenshots import run, shared_trees_root


class ScreenshotWorktreeTests(unittest.TestCase):
    def test_shared_root_from_main_and_linked_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            app = workspace / "app"
            app.mkdir()
            trees = workspace / "trees"
            trees.mkdir()
            run(["git", "init", "--quiet"], cwd=app)
            run(
                [
                    "git",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.com",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "--quiet",
                    "--allow-empty",
                    "-m",
                    "Initial",
                ],
                cwd=app,
            )
            linked = trees / "linked"
            run(["git", "worktree", "add", "--detach", str(linked), "HEAD"], cwd=app)
            self.assertEqual(shared_trees_root(app), trees)
            self.assertEqual(shared_trees_root(linked), trees)
