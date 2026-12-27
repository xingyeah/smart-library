#!/usr/bin/env bash
# Builds app/libs/tunnel.aar from this folder. Needs Go 1.27.4+, JDK 17+ and ANDROID_HOME with an NDK.
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

readonly MIN_ANDROID_API=26
readonly OUTPUT=../app/libs/tunnel.aar
# Phones with Android 15 can use 16 KB memory pages; NDK 23 aligns to 4 KB unless told otherwise
readonly PAGE_SIZE_FLAGS="-linkmode=external -extldflags=-Wl,-z,max-page-size=16384"

: "${ANDROID_HOME:?set ANDROID_HOME to the Android SDK}"
if [ -z "${ANDROID_NDK_HOME:-}" ]; then
  ANDROID_NDK_HOME="$(find "$ANDROID_HOME/ndk" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -n 1)"
  export ANDROID_NDK_HOME
fi
[ -d "$ANDROID_NDK_HOME" ] || { echo "ERROR: no NDK under $ANDROID_HOME/ndk" >&2; exit 1; }

# gomobile looks for gobind on PATH
tools_dir="$(mktemp -d)"
trap 'rm -rf "$tools_dir"' EXIT
go build -o "$tools_dir" golang.org/x/mobile/cmd/gomobile golang.org/x/mobile/cmd/gobind

# Without this the admin console shows the node's version as ERR-BuildInfo
tailscale_version="$(go list -m -f '{{.Version}}' tailscale.com)"
tailscale_version="${tailscale_version#v}"
version_flags="-X tailscale.com/version.shortStamp=$tailscale_version -X tailscale.com/version.longStamp=$tailscale_version-library"

mkdir -p "$(dirname "$OUTPUT")"
PATH="$tools_dir:$PATH" gomobile bind -target=android/arm64 -androidapi "$MIN_ANDROID_API" \
  -javapkg=local.library -trimpath -ldflags="-s -w $PAGE_SIZE_FLAGS $version_flags" -o "$OUTPUT" .
ls -l "$OUTPUT"
