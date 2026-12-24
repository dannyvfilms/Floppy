#!/usr/bin/env python3
# ruff: noqa: T201, EM101, EM102, TRY003, TRY301, S603, S607
"""Take the old committed UI bundles out of a pull request branch.

The React bundles under src/static/ui/ used to be committed. latest no longer has
them, so a pull request that still carries some conflicts with it. For an approved
one (see merge_train.py) this merges latest into the branch and drops that
directory: nothing is lost, because the bundles are built from source.

Only conflicts inside src/static/ui/ are resolved; any other one stays manual. The
result is one merge commit (parents: PR head, latest), pushed without force, so
GitHub refuses it if the branch moved and newer work is never overwritten. No pull
request code is run. The ordinary required checks then run on the pushed commit.

This can be deleted, with its job and variable, once no open pull request has files
under src/static/ui/.

Usage: merge_train_ui.py publish     (PLAN, GH_REPO, GH_TOKEN in the environment)
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

GENERATED = "src/static/ui"
SHA = re.compile(r"^[0-9a-f]{40}$")
BRANCH = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
SAFE_GIT = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
BOT = [
    "-c",
    "user.name=floppy-merge-train",
    "-c",
    "user.email=merge-train@users.noreply.github.com",
]


class RefreshError(Exception):
    """The refresh cannot or must not go ahead; the message says what to do."""


def git(repo: Path, *args: str, check: bool = True, env: dict | None = None) -> str:
    """Run git without hooks; with check=False return the exit code, a newline, then stdout and stderr."""
    result = subprocess.run(
        ["git", *SAFE_GIT, *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})},
    )
    if check and result.returncode:
        raise RefreshError(f"git {args[0]} failed: {result.stderr.strip()[:300]}")
    if check:
        return result.stdout
    return f"{result.returncode}\n{result.stdout}\n{result.stderr}"


def _in_generated(path: str) -> bool:
    return path == GENERATED or path.startswith(GENERATED + "/")


def merge_heads(repo: Path, head: str, base: str) -> None:
    """Merge base into head without committing, leaving out the generated directory.

    Only conflicts entirely inside src/static/ui/ are tolerated; any other unmerged
    path (including deleted or renamed ones) aborts. No ours/theirs strategy is
    used, so every source change that merged cleanly is kept. The generated
    directory is dropped from the index and the working tree.
    """
    for sha in (head, base):
        if not SHA.match(sha) or git(repo, "cat-file", "-t", sha).strip() != "commit":
            raise RefreshError(f"{sha[:12]} is not a commit in the checkout")
    git(repo, "checkout", "-q", "--detach", head)
    status = git(
        repo,
        *BOT,
        "merge",
        "--no-commit",
        "--no-ff",
        base,
        check=False,
        env={"GIT_MERGE_AUTOEDIT": "no"},
    )
    if int(status.split("\n", 1)[0]):
        unmerged = {
            path
            for path in git(repo, "ls-files", "-u", "-z").split("\0")
            for path in [path.split("\t", 1)[-1]]
            if path
        }
        if not unmerged:
            raise RefreshError(f"merge failed without a conflict list: {status[:400]}")
        outside = sorted(p for p in unmerged if not _in_generated(p))
        if outside:
            shown = ", ".join(outside[:5])
            raise RefreshError(
                f"conflicts outside {GENERATED}/ need a manual merge ({len(outside)}: {shown})"
            )
    git(repo, "rm", "-r", "-q", "-f", "--ignore-unmatch", "--", GENERATED)


def _gh_json(*args: str) -> dict:
    """Run gh and parse its JSON output."""
    result = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if result.returncode:
        raise RefreshError(f"GitHub request failed: {result.stderr.strip()[:200]}")
    return json.loads(result.stdout or "{}")


def check_current(repo_name: str, entry: dict) -> None:
    """Fail unless the PR is still eligible and both SHAs are still current."""
    owner = repo_name.split("/", 1)[0]
    pull = _gh_json("api", f"repos/{repo_name}/pulls/{entry['number']}")
    problems = []
    if pull.get("state") != "open" or pull.get("draft") or not pull.get("auto_merge"):
        problems.append("it is no longer an open, non-draft PR with auto-merge on")
    if pull["head"]["sha"] != entry["head"]:
        problems.append("its branch has new commits")
    if (pull["head"].get("repo") or {}).get("full_name") != repo_name:
        problems.append("it comes from a fork")
    if (pull.get("user") or {}).get("login") != owner:
        problems.append("it is not owner-authored")
    if pull["head"]["ref"] != entry["branch"]:
        problems.append("its branch name changed")
    if pull["base"]["ref"] != "latest":
        problems.append("it no longer targets latest")
    latest = _gh_json("api", f"repos/{repo_name}/git/ref/heads/latest")["object"]["sha"]
    if latest != entry["base"]:
        problems.append("latest moved")
    if problems:
        raise StaleError("; ".join(problems))


class StaleError(RefreshError):
    """The plan is out of date. Not a failure: the next run plans again."""


def _auth_env(token: str) -> dict:
    """Git config (via environment, not argv) that authenticates fetch and push."""
    header = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    print(f"::add-mask::{header}")
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {header}",
    }


def publish_one(
    repo_name: str,
    token: str,
    entry: dict,
    push_env: dict | None = None,
    remote_url: str = "",
) -> str:
    """Publish one refresh; return a summary line. Raises RefreshError or Stale."""
    check_current(repo_name, entry)
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        env = push_env if push_env is not None else _auth_env(token)
        url = remote_url or f"https://github.com/{repo_name}.git"
        git(repo, "init", "-q")
        git(repo, "remote", "add", "origin", url)
        git(
            repo,
            "fetch",
            "-q",
            "--no-tags",
            "origin",
            entry["head"],
            entry["base"],
            env=env,
        )
        if git(repo, "ls-tree", entry["base"], "--", GENERATED).strip():
            raise RefreshError(f"latest has committed files under {GENERATED}/ again")
        merge_heads(repo, entry["head"], entry["base"])
        message = (
            f"Merge latest into {entry['branch']} and drop built UI bundles\n\n"
            f"{GENERATED}/ is built from source and no longer committed."
        )
        git(repo, *BOT, "-c", "commit.gpgsign=false", "commit", "-q", "-m", message)
        if (
            git(repo, "rev-parse", "HEAD^1").strip() != entry["head"]
            or git(repo, "rev-parse", "HEAD^2").strip() != entry["base"]
        ):
            raise RefreshError("merge commit parents are not the PR head and latest")
        new = git(repo, "rev-parse", "HEAD").strip()
        check_current(repo_name, entry)  # last look before the push
        # Plain push: refused unless the commit fast-forwards the branch, so a
        # push that landed meanwhile is never overwritten.
        git(
            repo, "push", "-q", "origin", f"{new}:refs/heads/{entry['branch']}", env=env
        )
    return f"#{entry['number']} refreshed: merged latest and dropped the built UI bundles in {new[:12]}"


def _finish_comment(repo_name: str, entry: dict, body: str | None = None) -> None:
    """Update or remove only the status for this attempt, never a newer one."""
    comment_id = entry.get("started_comment")
    if not str(comment_id).isdigit():
        return
    endpoint = f"repos/{repo_name}/issues/comments/{comment_id}"
    marker = f"<!-- merge-train-ui-v2:{entry['head']}:{entry['base']}:started -->"
    try:
        if marker not in (_gh_json("api", endpoint).get("body") or ""):
            return
        if body is None:
            _gh_json("api", "-X", "DELETE", endpoint)
        else:
            _gh_json("api", "-X", "PATCH", endpoint, "-f", f"body={body}")
    except (RefreshError, ValueError):
        print(f"::warning::Could not update merge train status for #{entry['number']}")


def publish(plan: list[dict], repo_name: str, token: str) -> tuple[list[str], bool]:
    """Publish every planned refresh independently; return (summary lines, any failed)."""
    lines, failed = [], False
    for entry in plan:
        number = entry.get("number")
        try:
            if not (
                isinstance(number, int)
                and SHA.match(entry.get("head", ""))
                and SHA.match(entry.get("base", ""))
                and BRANCH.match(entry.get("branch", ""))
            ):
                raise RefreshError("malformed refresh plan entry")
            lines.append(publish_one(repo_name, token, entry))
            _finish_comment(repo_name, entry)
        except StaleError as error:
            lines.append(
                f"#{number} not refreshed ({error}); the next run plans it again"
            )
            _finish_comment(repo_name, entry)
        except (RefreshError, KeyError, ValueError) as error:
            failed = True
            reason = str(error)
            lines.append(f"#{number} skipped: UI bundle cleanup failed: {reason}")
            if (
                isinstance(number, int)
                and SHA.match(entry.get("head", ""))
                and SHA.match(entry.get("base", ""))
            ):
                _finish_comment(
                    repo_name,
                    entry,
                    f"<!-- merge-train-ui-v2:{entry['head']}:{entry['base']}:failed -->\n"
                    f"The merge train could not take the built UI bundles out of this branch: {reason}\n\n"
                    f"Merge latest yourself, run `git rm -r --cached {GENERATED}` if that "
                    "directory still has files in Git, and push.",
                )
    return lines, failed


def main(argv: list[str]) -> int:
    """Clean every planned branch."""
    if argv[1:] != ["publish"]:
        print("usage: merge_train_ui.py publish", file=sys.stderr)
        return 2
    lines, failed = publish(
        json.loads(os.environ["PLAN"]), os.environ["GH_REPO"], os.environ["GH_TOKEN"]
    )
    for line in lines:
        print(f"::warning::{line}" if "skipped" in line else line)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and lines:
        with Path(summary).open("a", encoding="utf-8") as handle:
            handle.write(
                "### Merge train UI refresh\n"
                + "\n".join(f"- {x}" for x in lines)
                + "\n"
            )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
