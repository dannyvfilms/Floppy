"""Container scan exceptions stay reviewable (issue #1625).

An exception is only useful if it names the finding, says why it does not apply
and stops being valid. This checks every entry in .trivyignore.yaml, and that
the workflow still fails closed when the scanner or its database fails.

Run: .venv/bin/python -m unittest scripts/tests/test_container_scan_policy.py
"""

import datetime
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / ".trivyignore.yaml"
WORKFLOW = ROOT / ".github" / "workflows" / "docker-image.yml"


class TrivyExceptionTests(unittest.TestCase):
    def test_every_exception_has_a_reason_and_a_future_expiry(self):
        document = yaml.safe_load(POLICY.read_text(encoding="utf-8"))
        today = datetime.date.today()
        for entry in document.get("vulnerabilities") or []:
            with self.subTest(vulnerability=entry.get("id")):
                self.assertTrue(str(entry.get("id", "")).strip(), entry)
                self.assertTrue(str(entry.get("statement", "")).strip(), entry)
                expiry = datetime.date.fromisoformat(str(entry["expired_at"]))
                self.assertGreater(expiry, today, entry)


class ScanPolicyTests(unittest.TestCase):
    def setUp(self):
        self.jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]

    def test_scanner_is_pinned_by_digest(self):
        image = self.jobs["verify-image"]["env"]["TRIVY_IMAGE"]
        self.assertIn("@sha256:", image, image)
        self.assertIn("0.76.1", image)

    def test_bundled_image_is_verified_and_scanned(self):
        steps = {step.get("name"): step for step in self.jobs["verify-image"]["steps"]}
        attestations = steps["Verify attestation subjects match platform digests"]["run"]
        scan = steps["Scan distributed images"]["run"]
        self.assertIn('"$REGISTRY/$IMAGE_NAME" "$BUNDLED_DIGEST"', attestations)
        self.assertIn('"bundled $REGISTRY/$IMAGE_NAME $BUNDLED_DIGEST"', scan)
        self.assertNotIn("LEGACY_IMAGE_NAME $BUNDLED_DIGEST", scan)

    def test_scanner_outage_and_stale_database_fail_the_job(self):
        steps = {step.get("name"): step for step in self.jobs["verify-image"]["steps"]}
        scan = steps["Scan distributed images"]["run"]
        freshness = steps["Check scanner database freshness"]["run"]
        self.assertIn("--exit-code 1", scan)
        self.assertIn("scanner DB stale", freshness)

    def test_pull_request_jobs_cannot_write_packages(self):
        for name in ("build-pr", "bundled-pr"):
            with self.subTest(job=name):
                permissions = self.jobs[name]["permissions"]
                self.assertEqual(permissions, {"contents": "read"})
        self.assertEqual(self.jobs["build-pr"]["if"], "${{ github.event_name == 'pull_request' && needs.test.result == 'success' }}")

    def test_failure_report_covers_bundled_and_verification(self):
        job = self.jobs["report-release-failure"]
        self.assertIn("bundled", job["needs"])
        self.assertIn("verify-image", job["needs"])
        step = next(s for s in job["steps"] if s.get("name") == "Open an issue for the failed tag")
        self.assertIn("failed verification", step["run"])
        self.assertIn("publication failed", step["run"])


FAKE_DOCKER = """#!/bin/bash
if [ "$1" = buildx ]; then
  if [ "${MANIFESTS_EMPTY:-0}" = 1 ]; then
    echo '{"manifests":[]}'
    exit 0
  fi
  ref="${@: -1}"
  slug=$(echo "$ref" | tr '/@:' '-')
  printf '{"manifests":[{"digest":"sha256:%s-amd","platform":{"os":"linux","architecture":"amd64"}},{"digest":"sha256:%s-arm","platform":{"os":"linux","architecture":"arm64"}}]}' "$slug" "$slug"
  exit 0
fi
if [ "$1" = run ]; then
  echo "$*" >> "$DOCKER_LOG"
  exit "${SCAN_EXIT:-0}"
fi
exit 0
"""


class ScanStepTests(unittest.TestCase):
    """Run the workflow's scan step against a fake docker."""

    def run_scan(self, **overrides):
        step = next(
            s
            for s in yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["verify-image"]["steps"]
            if s.get("name") == "Scan distributed images"
        )
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        docker = root / "docker"
        docker.write_text(FAKE_DOCKER, encoding="utf-8")
        docker.chmod(0o755)
        log = root / "docker.log"
        env = {
            **os.environ,
            "PATH": f"{root}:{os.environ['PATH']}",
            "GITHUB_WORKSPACE": str(root),
            "DOCKER_LOG": str(log),
            "REGISTRY": "ghcr.io",
            "IMAGE_NAME": "dannyvfilms/floppy",
            "LEGACY_IMAGE_NAME": "dannyvfilms/yamtrack",
            "DIGEST": "standard",
            "BUNDLED_DIGEST": "bundled",
            "TRIVY_DB_REPOSITORY": "ghcr.io/aquasecurity/trivy-db",
            "TRIVY_IMAGE": "ghcr.io/aquasecurity/trivy:0.76.1@sha256:pinned",
            **overrides,
        }
        result = subprocess.run(  # noqa: S603 - executes the checked-in workflow step
            ["/bin/bash", "-c", step["run"]],
            env=env,
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        return result, log.read_text(encoding="utf-8") if log.exists() else ""

    def test_bundled_bytes_scan_under_floppy_only(self):
        result, log = self.run_scan()
        self.assertEqual(result.returncode, 0, result.stderr)
        bundled = [line for line in log.splitlines() if "bundled" in line]
        self.assertEqual(len(bundled), 2, log)
        for line in bundled:
            self.assertIn("@sha256:ghcr.io-dannyvfilms-floppy-bundled-", line)
            self.assertNotIn("yamtrack", line)
        self.assertEqual(len(log.splitlines()), 6, log)

    def test_vulnerable_fixture_fails_the_step(self):
        result, _ = self.run_scan(SCAN_EXIT="1")
        self.assertNotEqual(result.returncode, 0)

    def test_scanner_error_fails_the_step(self):
        result, _ = self.run_scan(SCAN_EXIT="2")
        self.assertNotEqual(result.returncode, 0)

    def test_unresolvable_index_fails_instead_of_scanning_nothing(self):
        result, log = self.run_scan(MANIFESTS_EMPTY="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(log, "")


if __name__ == "__main__":
    unittest.main()
