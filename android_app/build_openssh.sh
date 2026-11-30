#!/bin/bash
# Build OpenSSH for Android: the ssh client XeFM's SFTP panes and SSH
# terminals run, plus a server for testing on the emulator.
#   bash android_app/build_openssh.sh [abi ...]          (default: arm64-v8a)
# XeFM speaks SFTP through `ssh <host> -s sftp` (doc/dev/SSH_SYSTEM.md), so on
# Android it needs an ssh binary; Android has none. Built without OpenSSL
# (ed25519, curve25519, chacha20-poly1305 / AES-GCM: what current servers
# offer) and without zlib, patched for bionic (openssh-android.patch).
#
# Output in $ANDROID_DEV_ROOT/openssh/bin/<abi>/:
#   ssh, ssh-keygen, sftp      - the app ships these in jniLibs as
#                                lib<name>.so (the one place an app may exec
#                                from) and links them onto PATH by name
#   sshd, sshd-session, sshd-auth, sftp-server
#                              - a test server; see run_test_sshd.sh
# Needs the NDK (build_libghostty.sh installs it).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

VERSION="10.6p2"
SHA256="9ae44872090cf2f06b3cf9ff147e7f16f309671340763ed2f99248398ae29d5b"
NDK="29.0.14206865"
API=29   # the app's minSdk

WORK="$ANDROID_DEV_ROOT/openssh"
TC="$ANDROID_HOME/ndk/$NDK/toolchains/llvm/prebuilt/darwin-x86_64/bin"
[ -x "$TC/clang" ] || { echo "NDK $NDK missing: run android_app/build_libghostty.sh first" >&2; exit 1; }
ABIS=("$@")
[ ${#ABIS[@]} -gt 0 ] || ABIS=(arm64-v8a)
mkdir -p "$WORK"
cd "$WORK"

TARBALL="openssh-$VERSION.tar.gz"
[ -f "$TARBALL" ] || curl -fL -o "$TARBALL" "https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/$TARBALL"
echo "$SHA256  $TARBALL" | shasum -a 256 -c - > /dev/null || { echo "checksum mismatch: $TARBALL" >&2; rm -f "$TARBALL"; exit 1; }

for abi in "${ABIS[@]}"; do
    case "$abi" in
        arm64-v8a) triple=aarch64-linux-android ;;
        x86_64) triple=x86_64-linux-android ;;
        *) echo "unknown ABI: $abi" >&2; exit 1 ;;
    esac
    echo "== OpenSSH $VERSION for $abi"
    cd "$WORK"
    rm -rf src && mkdir src
    tar -xzf "$TARBALL" -C src
    cd "src/openssh-$VERSION"
    patch -p1 -s < "$HERE/openssh-android.patch"

    # bionic's bzero is an inline macro, which configure's link test misses;
    # clang has the sentinel attribute, which configure only assumes on OpenBSD;
    # Android has no mail spool, which only sshd's session code names.
    export CC="$TC/$triple$API-clang" AR="$TC/llvm-ar" RANLIB="$TC/llvm-ranlib"
    export CPPFLAGS='-DHAVE_ATTRIBUTE__SENTINEL__ -D_PATH_MAILDIR=\"/var/mail\"'
    ac_cv_func_bzero=yes ./configure --host="$triple" \
        --without-openssl --without-zlib --without-shadow --disable-strip \
        --disable-lastlog --disable-utmp --disable-utmpx --disable-wtmp --disable-wtmpx \
        --disable-pututline --disable-pututxline \
        --with-privsep-path=/data/local/tmp/ssh-empty > ../configure.log
    PROGRAMS=(ssh ssh-keygen sftp sshd sshd-session sshd-auth sftp-server)
    make -j8 "${PROGRAMS[@]}" > ../make.log
    for p in "${PROGRAMS[@]}"; do
        mkdir -p "$WORK/bin/$abi"
        "$TC/llvm-strip" -o "$WORK/bin/$abi/$p" "$p"
    done
    ls -l "$WORK/bin/$abi"
done
