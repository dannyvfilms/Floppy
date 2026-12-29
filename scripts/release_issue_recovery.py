# ruff: noqa: T201
"""Close publication reports after a verified release includes the failed tag."""

import argparse
import json
import os
import re
import subprocess

VERSION = r"v[0-9]+\.[0-9]+\.[0-9]+"
PUBLICATION_TITLE = re.compile(
    rf"\[BUG\] Container image publication failed for release ({VERSION})"
)


def release_ref(ref):
    """Accept only the release branch or a version tag."""
    return (
        ref == "refs/heads/release"
        or re.fullmatch(rf"refs/tags/{VERSION}", ref) is not None
    )


def failed_tag(issue):
    """Ignore human reports, pull requests, closed issues and verification failures."""
    if (
        issue.get("state") != "open"
        or "pull_request" in issue
        or (issue.get("user") or {}).get("login") != "github-actions[bot]"
    ):
        return None
    match = PUBLICATION_TITLE.fullmatch(issue.get("title") or "")
    return match.group(1) if match else None


def is_ancestor(tag, commit):
    """Check whether the failed tag is included in the release commit."""
    resolved = subprocess.run(  # noqa: S603 - tag is restricted by PUBLICATION_TITLE
        ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if resolved.returncode == 1:
        return False
    resolved.check_returncode()
    result = subprocess.run(  # noqa: S603 - commit is the workflow's checked-out SHA
        ["git", "merge-base", "--is-ancestor", resolved.stdout.strip(), commit],  # noqa: S607
        check=False,
    )
    if result.returncode == 1:
        return False
    result.check_returncode()
    return True


def recover(ref, commit, run_url, repo, dry_run=False):
    """Close eligible issues, or list them without changes in dry-run mode."""
    if not release_ref(ref):
        print(f"Skipping non-release ref {ref}")
        return
    if not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
        message = "A full commit SHA is required"
        raise ValueError(message)
    result = subprocess.run(  # noqa: S603 - arguments are passed without a shell
        [  # noqa: S607
            "gh",
            "api",
            "--paginate",
            "--slurp",
            f"repos/{repo}/issues?state=open&labels=bug&per_page=100",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    for page in json.loads(result.stdout):
        for issue in page:
            tag = failed_tag(issue)
            if not tag or not is_ancestor(tag, commit):
                continue
            number = issue["number"]
            print(f"{'Would close' if dry_run else 'Closing'} #{number} for {tag}")
            if not dry_run:
                comment = (
                    f"A release containing the commit for `{tag}` has passed publication and verification. "
                    f"See the [successful Docker Image build]({run_url}) for `{ref.removeprefix('refs/heads/').removeprefix('refs/tags/')}`."
                )
                subprocess.run(  # noqa: S603 - arguments are passed without a shell
                    [  # noqa: S607
                        "gh",
                        "issue",
                        "close",
                        str(number),
                        "--repo",
                        repo,
                        "--reason",
                        "completed",
                        "--comment",
                        comment,
                    ],
                    check=True,
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List eligible issues without closing them",
    )
    args = parser.parse_args()
    recover(
        os.environ["RELEASE_REF"],
        os.environ["RELEASE_SHA"],
        os.environ["RUN_URL"],
        os.environ["GH_REPO"],
        args.dry_run,
    )
