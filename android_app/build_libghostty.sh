#!/bin/bash
# Build libghostty-vt for Android (the embedded terminal's emulation core).
# Ghostty publishes no Android binary, but Android is a tier-1 target of its
# build, so this builds the release source tarball with Zig and the NDK.
#   bash android_app/build_libghostty.sh [abi ...]     (default: arm64-v8a)
# Output: $ANDROID_DEV_ROOT/ghostty/jniLibs/<abi>/libghostty-vt.so (stripped),
# ready to copy into an app's src/main/jniLibs/. PuiKit loads it by its bare
# name on Android (dlopen searches the app's own library path).
#
# Installs, under $ANDROID_DEV_ROOT: Zig (zig/), the NDK (sdk/ndk/), and the
# sources (ghostty/). The version matches PuiKit's LIBGHOSTTY_VERSION and
# xefm's tools/fetch_libghostty.py; the build is offline (--system deps).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

VERSION="1.0.1"
SRC_SHA256="333dfce97641ef9b536bb9e08907ad86abaaada50e8f7417b70d9284adef37aa"
DEPS_SHA256="91a4e10960a52bf5bf4b15aa2a2cddaff8a89d6cd903d3055bda4fd17de3356d"
ZIG_VERSION="0.17.0"   # build.zig.zon's minimum_zig_version
ZIG_SHA256="b607e9b9234790a008116ae5bdb71c6243b84b9fb42a53a9e70fde41c06c536a"
NDK="29.0.14206865"    # r29, what Ghostty's CI builds Android with

ABIS=("$@")
[ ${#ABIS[@]} -gt 0 ] || ABIS=(arm64-v8a)

WORK="$ANDROID_DEV_ROOT/ghostty"
ZIG="$ANDROID_DEV_ROOT/zig/zig"
mkdir -p "$WORK" "$ANDROID_DEV_ROOT/downloads"

fetch() {  # fetch <url> <file> <sha256>
    [ -f "$2" ] || curl -fL -o "$2" "$1"
    echo "$3  $2" | shasum -a 256 -c - > /dev/null || { echo "checksum mismatch: $2" >&2; rm -f "$2"; exit 1; }
}

# 1. Zig
if [ "$("$ZIG" version 2>/dev/null)" != "$ZIG_VERSION" ]; then
    echo "== Zig $ZIG_VERSION"
    cd "$ANDROID_DEV_ROOT/downloads"
    fetch "https://ziglang.org/download/$ZIG_VERSION/zig-aarch64-macos-$ZIG_VERSION.tar.xz" \
        "zig-$ZIG_VERSION.tar.xz" "$ZIG_SHA256"
    rm -rf "$ANDROID_DEV_ROOT/zig"; mkdir -p "$ANDROID_DEV_ROOT/zig"
    tar -xJf "zig-$ZIG_VERSION.tar.xz" -C "$ANDROID_DEV_ROOT/zig" --strip-components 1
fi

# 2. NDK
if [ ! -d "$ANDROID_HOME/ndk/$NDK" ]; then
    echo "== NDK $NDK"
    set +o pipefail  # `yes` dies of SIGPIPE when sdkmanager stops reading
    yes | sdkmanager "ndk;$NDK" > /dev/null
    set -o pipefail
fi
NDK_HOME="$ANDROID_HOME/ndk/$NDK"
STRIP="$NDK_HOME/toolchains/llvm/prebuilt/darwin-x86_64/bin/llvm-strip"

# 3. Sources
cd "$WORK"
B="https://release.files.ghostty.org/libghostty-vt/$VERSION"
fetch "$B/libghostty-vt-$VERSION.tar.gz" "libghostty-vt-$VERSION.tar.gz" "$SRC_SHA256"
fetch "$B/libghostty-vt-$VERSION-deps.tar.gz" "libghostty-vt-$VERSION-deps.tar.gz" "$DEPS_SHA256"
if [ ! -d "src/libghostty-vt-$VERSION-deps" ]; then
    rm -rf src; mkdir src
    tar -xzf "libghostty-vt-$VERSION.tar.gz" -C src
    tar -xzf "libghostty-vt-$VERSION-deps.tar.gz" -C src
fi

# 4. Build each ABI
for abi in "${ABIS[@]}"; do
    case "$abi" in
        arm64-v8a) triple=aarch64-linux-android ;;
        x86_64) triple=x86_64-linux-android ;;
        armeabi-v7a) triple=arm-linux-androideabi ;;
        *) echo "unknown ABI: $abi" >&2; exit 1 ;;
    esac
    echo "== libghostty-vt $VERSION for $abi"
    (cd "src/libghostty-vt-$VERSION" &&
        ANDROID_NDK_HOME="$NDK_HOME" ZIG_GLOBAL_CACHE_DIR="$WORK/cache" \
        "$ZIG" build --prefix "$WORK/out/$triple" --system "../libghostty-vt-$VERSION-deps" \
            -Demit-lib-vt -Dtarget="$triple" -Doptimize=ReleaseFast -Dcpu=baseline)
    mkdir -p "$WORK/jniLibs/$abi"
    "$STRIP" -o "$WORK/jniLibs/$abi/libghostty-vt.so" "$WORK/out/$triple/lib/libghostty-vt.so.$VERSION"
    ls -l "$WORK/jniLibs/$abi/libghostty-vt.so"
done
