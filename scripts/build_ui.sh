#!/usr/bin/env bash
# Build the React UI bundles into src/static/ui/, which Git ignores.
#
# Uses the Node.js on this computer when it is new enough. Otherwise uv fetches a
# pinned Node.js for the build alone and installs nothing on the system, so a
# source installation needs no Node.js package. Set UV to choose the uv binary.
# The Docker image has its own Node.js stage (Dockerfile) and does not use this.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

NODE_MIN_MAJOR=20
NODE_WHEEL="nodejs-wheel==22.20.0"  # listed in docs/architecture/build-inputs.md

build() {
  # Reinstall only when the lockfile changed since the last install.
  if [ ! -d node_modules ] || [ ! node_modules/.package-lock.json -nt package-lock.json ]; then
    npm ci --ignore-scripts --no-audit --no-fund
  fi
  node scripts/build_ui.mjs
}

if [ "${1:-}" = --with-current-node ]; then
  build
  exit
fi

major=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)
if [ "$major" -ge "$NODE_MIN_MAJOR" ] && command -v npm >/dev/null 2>&1; then
  build
  exit
fi

uv_bin="${UV:-$(command -v uv || true)}"
if [ -z "$uv_bin" ]; then
  echo "Building the UI needs Node.js $NODE_MIN_MAJOR or newer, or uv to fetch it." >&2
  exit 1
fi
echo "No Node.js $NODE_MIN_MAJOR or newer here; building with $NODE_WHEEL through uv."
exec "$uv_bin" tool run --from "$NODE_WHEEL" bash scripts/build_ui.sh --with-current-node
