#!/bin/bash
# Install the built debug APK on the running emulator or device, start it and
# print its log:
#   bash android_app/run_app.sh [mode] [wait_s]
# mode is the launcher's: xefm (default), dual, catalog, ... (see
# src/main/python/pocket_main.py). Extra `am start` options in AM_EXTRA, e.g.
# AM_EXTRA="--ez no_keyboard true" to lay out as if no keyboard were attached.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

MODE="${1:-xefm}"
WAIT="${2:-8}"
PKG=dev.xefm.pocket.debug
APK="$HERE/build/outputs/apk/debug/XeFMPocket-debug.apk"
[ -f "$APK" ] || { echo "no APK: run android_app/build.sh first" >&2; exit 1; }

adb install -r "$APK" > /dev/null
adb shell am force-stop "$PKG"
adb logcat -c
# shellcheck disable=SC2086
adb shell am start -W -n "$PKG/dev.xefm.pocket.MainActivity" --es mode "$MODE" ${AM_EXTRA:-} | grep TotalTime
sleep "$WAIT"
adb logcat -d -s 'PocketMain:*' 'PocketView:*' 'AndroidRuntime:E' 'python.stderr:*' 'python.stdout:*' | grep -v beginning | cut -c33-
