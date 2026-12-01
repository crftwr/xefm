#!/bin/bash
# Create an AVD shaped like a dual-screen handheld (AYN Thor-ish):
#   display 0 (top):    1920x1080, ~400 dpi, landscape
#   display 1 (bottom): 1240x1080, ~420 dpi
#   bash android_app/make_avd.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

API="${POCKET_API:-36}"
NAME="${POCKET_AVD:-pocket-dual}"
# A base profile without a camera cutout (phone profiles such as pixel_7 draw
# a punch hole the handhelds do not have); its size is overridden below.
DEVICE="${POCKET_DEVICE:-medium_tablet}"

echo no | avdmanager create avd --force -n "$NAME" \
    -k "system-images;android-$API;google_apis;arm64-v8a" -d "$DEVICE"

CFG="$ANDROID_AVD_HOME/$NAME.avd/config.ini"
python3 - "$CFG" <<'PY'
import sys
path = sys.argv[1]
want = {
    "hw.lcd.width": "1920", "hw.lcd.height": "1080", "hw.lcd.density": "400",
    "hw.initialOrientation": "landscape",
    "hw.display1.width": "1240", "hw.display1.height": "1080",
    "hw.display1.density": "420", "hw.display1.flag": "0",
    "hw.display1.xOffset": "-1", "hw.display1.yOffset": "-1",
    "hw.keyboard": "yes", "hw.gpu.enabled": "yes", "hw.gpu.mode": "host",
    "hw.ramSize": "4096", "skin.dynamic": "yes", "showDeviceFrame": "no",
}
lines = [l for l in open(path).read().splitlines()
         if l.split("=", 1)[0].strip() not in want and not l.startswith("skin.name") and not l.startswith("skin.path")]
lines += [f"{k}={v}" for k, v in want.items()]
open(path, "w").write("\n".join(lines) + "\n")
PY
echo "AVD $NAME at $ANDROID_AVD_HOME/$NAME.avd"
