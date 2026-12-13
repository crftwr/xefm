#!/bin/bash
# Copy a test/demo file set (demo_files.py: text, images, audio, video,
# archives, two trees to compare, ...) to a device's Documents/XeFM-Demo:
#   bash android_app/push_demo_files.sh [dest dir]
#   ANDROID_SERIAL=<serial> make android-demo-files
# The set is built once into temp/pocket_demo/XeFM-Demo (REBUILD=1 builds it
# again). Without a dest it goes to the SD card's Documents/ when the device
# has one, else to the internal Documents/ of the user the app runs as
# (POCKET_USER, default the current user - a Fire tablet's profile is not 0).
# adb's shell cannot write a secondary user's storage, so for one of those
# the set goes into the app's home (~/XeFM-Demo) through run-as instead.
# An XeFM-Demo already there is replaced.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"

SRC="$ROOT/temp/pocket_demo/XeFM-Demo"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY=python3

if [ ! -d "$SRC" ] || [ -n "${REBUILD:-}" ]; then
    echo "Building the demo files in $SRC..."
    (cd "$ROOT" && "$PY" android_app/demo_files.py "$SRC") || exit 1
fi

if [ -z "${ANDROID_SERIAL:-}" ]; then
    devices=$(adb devices | awk -F'\t' 'NR > 1 && $2 == "device" { print $1 }')
    count=$(printf '%s' "$devices" | grep -c .)
    if [ "$count" -eq 0 ]; then
        echo "no device attached (adb devices lists none ready)" >&2
        exit 1
    elif [ "$count" -gt 1 ]; then
        echo "more than one device attached - set ANDROID_SERIAL to one of:" >&2
        printf '%s\n' "$devices" | while read -r d; do
            echo "  $d  ($(adb -s "$d" shell getprop ro.product.model 2>/dev/null < /dev/null | tr -d '\r'))" >&2
        done
        exit 1
    fi
    export ANDROID_SERIAL="$devices"
fi

DEST="${1:-}"
if [ -z "$DEST" ]; then
    # A removable volume shows in /storage as XXXX-XXXX.
    sd=$(adb shell ls /storage 2>/dev/null | tr -d '\r' | grep -E '^[0-9A-F]{4}-[0-9A-F]{4}$' | head -1)
    if [ -n "$sd" ]; then
        DEST="/storage/$sd/Documents"
    else
        user="${POCKET_USER:-$(adb shell am get-current-user | tr -d '\r')}"
        DEST="/storage/emulated/$user/Documents"
    fi
fi

model=$(adb shell getprop ro.product.model 2>/dev/null | tr -d '\r')
PKG="${POCKET_PACKAGE:-dev.xefm.pocket.debug}"

if [ -z "${1:-}" ] && ! adb shell "mkdir -p '$DEST'" 2>/dev/null; then
    user="${POCKET_USER:-$(adb shell am get-current-user | tr -d '\r')}"
    echo "$DEST is out of adb's reach: copying to $PKG's home (~/XeFM-Demo, user $user) on $ANDROID_SERIAL ($model)..."
    tarball="$(mktemp -d)/XeFM-Demo.tar"
    (cd "$(dirname "$SRC")" && COPYFILE_DISABLE=1 tar cf "$tarball" XeFM-Demo) || exit 1
    adb push "$tarball" /data/local/tmp/XeFM-Demo.tar | tail -1 || exit 1
    rm -rf "$(dirname "$tarball")"
    adb shell "chmod 644 /data/local/tmp/XeFM-Demo.tar && run-as $PKG --user $user sh -c \
        'cd files && rm -rf XeFM-Demo && tar xf /data/local/tmp/XeFM-Demo.tar && echo done: \$(find XeFM-Demo -type f | wc -l) files'; \
        rm -f /data/local/tmp/XeFM-Demo.tar"
    exit 0
fi
echo "Copying the demo files to $DEST/XeFM-Demo on $ANDROID_SERIAL ($model)..."
adb shell "mkdir -p '$DEST' && rm -rf '$DEST/XeFM-Demo'" || exit 1
adb push "$SRC" "$DEST/" | tail -1 || exit 1
# adb push skips empty folders.
(cd "$SRC" && find . -type d -empty) | while read -r d; do
    adb shell "mkdir -p '$DEST/XeFM-Demo/${d#./}'" < /dev/null
done
# Let the media store index the pictures, music and videos.
adb shell am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE \
    -d "file://$DEST/XeFM-Demo" > /dev/null
echo "done: $(adb shell "find '$DEST/XeFM-Demo' -type f | wc -l" | tr -d '\r ') files"
