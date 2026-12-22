#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

audit_input="$(mktemp)"
trap 'rm -f "$audit_input"' EXIT

uv export --locked --all-groups --all-extras --no-emit-local -o "$audit_input" >/dev/null
# Audit runtime and development/test groups from the pinned graph.
# uv exported the complete pinned dependency graph; do not resolve it again.
# GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940): Pillow ImageMath divide/modulo crash on a crafted TIFF.
# Pillow 13.0.0 is the newest release and has no fix. Floppy never calls ImageMath, so the
# flaw is not reachable. Approved 2026-12-21; remove this skip once a fixed Pillow ships.
uv run --no-sync pip-audit -r "$audit_input" --no-deps --disable-pip --ignore-vuln GHSA-rr9w-vmjp-9cg9
