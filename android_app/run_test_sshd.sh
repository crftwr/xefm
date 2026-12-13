#!/bin/bash
# Start a test SSH server inside the emulator and point the app at it, so SFTP
# panes and SSH terminals can be tried without a server elsewhere.
#   bash android_app/run_test_sshd.sh [app package]   (default dev.xefm.pocket.debug,
#   the debug build; dev.xefm.pocket for a release build)
# The server runs as adb's shell user on 127.0.0.1:2222 from /data/local/tmp/ssh
# (build_openssh.sh builds it). The app gets an ed25519 key, if it has none,
# and a host alias in its ~/.ssh/config:
#   ssh://pocket-test/data/local/tmp     in a pane
#   ssh pocket-test                      in XeFM's terminal
# Run again after an emulator restart; it replaces a running server.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

APP="${1:-dev.xefm.pocket.debug}"
ABI="$(adb shell getprop ro.product.cpu.abi | tr -d '\r')"
BIN="$ANDROID_DEV_ROOT/openssh/bin/$ABI"
D=/data/local/tmp/ssh
[ -x "$BIN/sshd" ] || { echo "no server binaries: run android_app/build_openssh.sh $ABI first" >&2; exit 1; }

# 1. The server
adb shell "[ -f $D/sshd.pid ] && kill \$(cat $D/sshd.pid) 2>/dev/null; mkdir -p $D /data/local/tmp/ssh-empty"
for p in sshd sshd-session sshd-auth sftp-server ssh-keygen; do
    adb push "$BIN/$p" "$D/$p" > /dev/null
done
adb shell "cd $D && chmod 755 sshd sshd-session sshd-auth sftp-server ssh-keygen && { [ -f hostkey ] || ./ssh-keygen -q -t ed25519 -N '' -f hostkey; } && chmod 600 hostkey"
adb shell "cat > $D/sshd_config" <<EOF
Port 2222
ListenAddress 127.0.0.1
HostKey $D/hostkey
PidFile $D/sshd.pid
AuthorizedKeysFile $D/authorized_keys
StrictModes no
PasswordAuthentication no
KbdInteractiveAuthentication no
Subsystem sftp $D/sftp-server
SshdSessionPath $D/sshd-session
SshdAuthPath $D/sshd-auth
EOF

# 2. The app's key and host alias (its HOME is files/; ssh is files/bin/ssh,
#    which the launcher links on start - so start the app once before this)
HOME_DIR="/data/user/0/$APP/files"
adb shell "run-as $APP sh -c 'mkdir -p files/.ssh && chmod 700 files/.ssh && [ -f files/.ssh/id_ed25519 ] || HOME=$HOME_DIR files/bin/ssh-keygen -q -t ed25519 -N \"\" -f files/.ssh/id_ed25519'"
adb shell "run-as $APP cat files/.ssh/id_ed25519.pub" | adb shell "cat > $D/authorized_keys"
adb shell "run-as $APP sh -c 'cat > files/.ssh/config && chmod 600 files/.ssh/config'" <<EOF
Host pocket-test
    HostName 127.0.0.1
    Port 2222
    User shell
    StrictHostKeyChecking accept-new
EOF

# 3. Start it and check from the app's side
adb shell "$D/sshd -f $D/sshd_config -E $D/sshd.log"
sleep 1
adb shell "run-as $APP sh -c 'HOME=$HOME_DIR files/bin/ssh -o BatchMode=yes pocket-test echo test sshd: ok'"
