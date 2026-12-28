#!/usr/bin/env bash
set -euo pipefail

# Try App Groups first. Retry only when provisioning explicitly rejects them.
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root/expo"
export FLOPPY_IOS_SIGNING=personal
export FLOPPY_IOS_APP_GROUP="${FLOPPY_IOS_APP_GROUP:-enabled}"
log="$(mktemp "${TMPDIR:-/tmp}/floppy-ios-signing.XXXXXX")"
trap 'rm -f "$log"' EXIT

build() {
  npx expo prebuild --platform ios --no-install --no-clean || return $?
  # Personal Team profiles expire after 7 days. Expo lets Xcode create new ones
  # only when it picks the team itself, so clear the team saved by the last run.
  for project in ios/*.xcodeproj/project.pbxproj; do
    [[ -f "$project" ]] || continue
    sed -i.bak '/DEVELOPMENT_TEAM = /d' "$project" || return $?
    rm "$project.bak"
  done
  npx expo run:ios "$@" 2>&1 | tee "$log"
}

if build "$@"; then
  exit 0
else
  status=$?
fi
if [[ "$FLOPPY_IOS_APP_GROUP" == enabled ]] && grep -Eiq \
  "does not support the App Groups capability|doesn.t support the .*App Group|doesn.t include the .*com.apple.security.application-groups" "$log"; then
  echo "App Groups provisioning was rejected. Retrying with private app storage."
  export FLOPPY_IOS_APP_GROUP=disabled
  build "$@"
else
  exit "$status"
fi
