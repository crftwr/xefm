#!/bin/bash
# Boot the dual-screen AVD and wait until Android is up.
#   bash android_app/run_emulator.sh [extra emulator args]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"
NAME="${POCKET_AVD:-pocket-dual}"
LOG="$ANDROID_DEV_ROOT/emulator.log"

emulator -avd "$NAME" -no-snapshot -no-boot-anim "$@" > "$LOG" 2>&1 &
echo "emulator pid $!  (log: $LOG)"
adb wait-for-device
t0=$(date +%s)
until [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]; do sleep 2; done
echo "booted ($(( $(date +%s) - t0 ))s after adb came up)"
adb shell dumpsys display | grep -E 'mDisplayId=|DisplayDeviceInfo\{' | head -10
