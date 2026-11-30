#!/bin/bash
# Screenshot both displays of the running emulator.
#   bash android_app/screenshot.sh <name> [out_dir]
#   -> <out_dir>/<name>-top.png and <out_dir>/<name>-bottom.png (default out_dir: temp/android_shots)
# `adb screencap` cannot capture the emulator's secondary (virtual) display;
# the emulator console can, with --display 1.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"
NAME="${1:?usage: screenshot.sh <name> [out_dir]}"
OUT="${2:-$HERE/../temp/android_shots}"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
TMP="$(mktemp -d "$OUT/.tmp.XXXX")"
# The console names each file by the second it was taken: wait out the second
# between the two shots so the second does not overwrite the first.
adb emu screenrecord screenshot "$TMP" > /dev/null; sleep 1.1
mv "$TMP"/*.png "$OUT/$NAME-top.png"
adb emu screenrecord screenshot "$TMP" --display 1 > /dev/null; sleep 1.1
mv "$TMP"/*.png "$OUT/$NAME-bottom.png"
rmdir "$TMP"
echo "$OUT/$NAME-top.png"
echo "$OUT/$NAME-bottom.png"
