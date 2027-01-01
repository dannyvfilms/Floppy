"""Check that a published image index carries SBOM and provenance whose subjects
are its own platform digests. Usage: verify_image_attestations.py REPO DIGEST
(REPO like ghcr.io/owner/name). Optional GHCR_USER/GHCR_TOKEN for private reads.
Any missing or mismatched object raises, so a failure can never look clean.

This is subject-consistency checking, not signer verification: BuildKit's local
provenance carries no source revision, so the check binds the attached SBOM and
provenance to the immutable platform digests and requires both predicates to be
present and nonempty."""

import base64
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request

MANIFEST = ",".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
    ]
)


ATTEMPTS = 5
TIMEOUT_SECONDS = 60


def open_json(req):
    """Fetch JSON, retrying transient network failures (timeouts, resets).

    ghcr.io occasionally drops connections from CI runners; one dropped token
    request must not fail an otherwise verified release. Errors still raise
    once the attempts run out, so a failure can never look clean.
    """
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
                return json.load(resp)
        except (urllib.error.URLError, socket.timeout, ConnectionError) as err:
            if attempt == ATTEMPTS:
                raise
            print(f"attempt {attempt} failed ({err}); retrying", file=sys.stderr)
            time.sleep(2 ** attempt)


def verify(get_manifest, get_blob, digest):
    """Verify the attestations attached to index ``digest``.

    ``get_manifest(ref)`` returns a parsed image index or manifest and
    ``get_blob(digest)`` returns a parsed in-toto statement. Both are injected so
    the assertions can be exercised without a registry.
    """
    manifests = get_manifest(digest)["manifests"]
    images = {
        m["digest"]: m["platform"]
        for m in manifests
        if m.get("platform", {}).get("os") == "linux"
    }
    assert {p["architecture"] for p in images.values()} >= {"amd64", "arm64"}, images
    attest = {
        m["digest"]: m["annotations"]["vnd.docker.reference.digest"]
        for m in manifests
        if m.get("annotations", {}).get("vnd.docker.reference.type")
        == "attestation-manifest"
    }
    assert set(attest.values()) == set(images), (attest, images)
    for att_digest, subject in attest.items():
        kinds = set()
        for layer in get_manifest(att_digest)["layers"]:
            kind = layer["annotations"]["in-toto.io/predicate-type"]
            statement = get_blob(layer["digest"])
            subjects = {f"sha256:{s['digest']['sha256']}" for s in statement["subject"]}
            assert subject in subjects, (kind, subject, subjects)
            assert statement.get("predicate"), (kind, "empty predicate")
            kinds.add(kind)
        assert "https://spdx.dev/Document" in kinds, kinds
        assert "https://slsa.dev/provenance/v1" in kinds, kinds
    return images


def main(repo, digest):
    host, name = repo.split("/", 1)
    req = urllib.request.Request(
        f"https://{host}/token?scope=repository:{name}:pull"
    )
    if os.environ.get("GHCR_TOKEN"):
        cred = f"{os.environ.get('GHCR_USER', 'x')}:{os.environ['GHCR_TOKEN']}"
        req.add_header("Authorization", "Basic " + base64.b64encode(cred.encode()).decode())
    token = open_json(req)["token"]

    def get(kind, ref):
        r = urllib.request.Request(
            f"https://{host}/v2/{name}/{kind}/{ref}",
            headers={"Authorization": f"Bearer {token}", "Accept": MANIFEST},
        )
        return open_json(r)

    images = verify(lambda ref: get("manifests", ref), lambda ref: get("blobs", ref), digest)
    print(f"{repo}@{digest}: SBOM + provenance bind {sorted(images)}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
