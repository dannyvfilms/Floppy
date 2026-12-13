"""The attestation verifier must fail closed on missing, mismatched, empty or
wrong-predicate attestations (issue #1625).

Run: .venv/bin/python -m unittest scripts/tests/test_image_attestations.py
"""

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "verify_image_attestations", ROOT / "scripts" / "verify_image_attestations.py"
)
VERIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFIER)

SPDX = "https://spdx.dev/Document"
SLSA = "https://slsa.dev/provenance/v1"


def build_registry(archs=("amd64", "arm64")):
    images = {arch: f"sha256:image-{arch}" for arch in archs}
    index = {
        "manifests": [
            {"digest": digest, "platform": {"os": "linux", "architecture": arch}}
            for arch, digest in images.items()
        ]
        + [
            {
                "digest": f"sha256:attestation-{arch}",
                "annotations": {
                    "vnd.docker.reference.type": "attestation-manifest",
                    "vnd.docker.reference.digest": digest,
                },
            }
            for arch, digest in images.items()
        ]
    }
    manifests = {"sha256:index": index}
    blobs = {}
    for arch, digest in images.items():
        subject = digest.removeprefix("sha256:")
        layers = []
        for slug, kind in (("spdx", SPDX), ("slsa", SLSA)):
            layer_digest = f"sha256:blob-{slug}-{arch}"
            layers.append(
                {"digest": layer_digest, "annotations": {"in-toto.io/predicate-type": kind}}
            )
            blobs[layer_digest] = {"subject": [{"digest": {"sha256": subject}}], "predicate": {"x": 1}}
        manifests[f"sha256:attestation-{arch}"] = {"layers": layers}
    return manifests, blobs


class AttestationVerifierTests(unittest.TestCase):
    def verify(self, manifests, blobs):
        return VERIFIER.verify(
            lambda ref: manifests[ref], lambda ref: blobs[ref], "sha256:index"
        )

    def test_binds_both_platforms(self):
        manifests, blobs = build_registry()
        images = self.verify(manifests, blobs)
        self.assertEqual(
            sorted(platform["architecture"] for platform in images.values()),
            ["amd64", "arm64"],
        )

    def test_missing_attestation_fails(self):
        manifests, blobs = build_registry()
        manifests["sha256:index"]["manifests"].pop()
        with self.assertRaises(AssertionError):
            self.verify(manifests, blobs)

    def test_mismatched_subject_fails(self):
        manifests, blobs = build_registry()
        statement = next(iter(blobs.values()))
        statement["subject"] = [{"digest": {"sha256": "not-the-platform"}}]
        with self.assertRaises(AssertionError):
            self.verify(manifests, blobs)

    def test_empty_predicate_fails(self):
        manifests, blobs = build_registry()
        next(iter(blobs.values()))["predicate"] = {}
        with self.assertRaises(AssertionError):
            self.verify(manifests, blobs)

    def test_wrong_predicate_type_fails(self):
        manifests, blobs = build_registry()
        layers = manifests["sha256:attestation-amd64"]["layers"]
        layers[0]["annotations"]["in-toto.io/predicate-type"] = "https://example.test/unknown"
        with self.assertRaises(AssertionError):
            self.verify(manifests, blobs)


if __name__ == "__main__":
    unittest.main()
