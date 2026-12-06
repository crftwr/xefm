#!/bin/bash
# Install the built APK on one device, without starting it:
#   bash android_app/install_app.sh [debug|release]
#   ANDROID_SERIAL=<serial> bash android_app/install_app.sh
# With more than one device attached (an emulator beside a tablet, two
# tablets over wireless debugging) ANDROID_SERIAL picks the one - a serial as
# `adb devices` lists it. `adb install -r` installs for every user on the
# device, a secondary user's profile included.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

VARIANT="${1:-debug}"
APK="$HERE/build/outputs/apk/$VARIANT/XeFMPocket-$VARIANT.apk"
[ -f "$APK" ] || { echo "no APK at $APK: run android_app/build.sh $VARIANT first" >&2; exit 1; }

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

model=$(adb shell getprop ro.product.model 2>/dev/null | tr -d '\r')
echo "Installing $(basename "$APK") on $ANDROID_SERIAL ($model)..."
adb install -r "$APK" | tail -1
