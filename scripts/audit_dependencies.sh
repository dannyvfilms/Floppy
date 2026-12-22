#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

audit_input="$(mktemp)"
trap 'rm -f "$audit_input"' EXIT

uv export --locked --all-groups --all-extras --no-emit-local -o "$audit_input" >/dev/null
# Audit runtime and development/test groups from the pinned graph.
# uv exported the complete pinned dependency graph; do not resolve it again.
# CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9): a division by zero in Pillow's ImageMath
# crashes the process. No fixed release exists and Floppy never calls ImageMath.
# Remove this ignore when Pillow is updated past 13.0.0.
uv run --no-sync pip-audit -r "$audit_input" --no-deps --disable-pip \
  --ignore-vuln CVE-2026-137940
