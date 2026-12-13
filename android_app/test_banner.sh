#!/bin/bash
# Show or clear the "automated test" notice over every XeFM Pocket window, on
# the device adb talks to (ANDROID_SERIAL picks one). Debug builds only:
#   bash android_app/test_banner.sh                  # the default notice
#   bash android_app/test_banner.sh "Test: swap"     # a notice of your own
#   bash android_app/test_banner.sh off              # take it away
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

TEXT="${1:-Automated test running - do not touch}"
[ "$TEXT" = "off" ] && TEXT=""
adb shell am broadcast -a dev.xefm.pocket.TEST_BANNER -p dev.xefm.pocket.debug --es text "\"$TEXT\"" > /dev/null
