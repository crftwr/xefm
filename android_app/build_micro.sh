#!/bin/bash
# Build micro (https://micro-editor.github.io, MIT) for Android: the text
# editor XeFM Pocket opens files in, in a terminal session of its own.
#   bash android_app/build_micro.sh [abi ...]          (default: arm64-v8a x86_64)
# Android ships no text editor and no terminal one. micro has no modes (Ctrl-S
# saves, Ctrl-Q quits), takes taps as mouse clicks, and carries its own
# terminfo, so nothing else ships with it.
#
# Output: $ANDROID_DEV_ROOT/micro/bin/<abi>/micro - the app ships it in jniLibs
# as libmicro.so (the one place an app may exec from) and links it onto PATH
# as micro, like the OpenSSH programs (build_openssh.sh).
# Fetches a pinned Go into $ANDROID_DEV_ROOT/go; links with the NDK's clang
# (build_libghostty.sh installs it).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

VERSION="2.0.15"
SHA256="612c775321c268c8f9e1767505ff378bca9b9ab66f5c41b69ecb2464ecf15084"
GO_VERSION="1.27.4"
GO_SHA256_ARM64="91a44a2b8a716600ad94a4f143e156116620db8828086a6e3602291be9bd0bb4"
GO_SHA256_AMD64="2b799377704ef12db39bd254995d5c348c9cc8d86562ca817724390e56c38f43"
NDK="29.0.14206865"
API=29   # the app's minSdk

TC="$ANDROID_HOME/ndk/$NDK/toolchains/llvm/prebuilt/darwin-x86_64/bin"
[ -x "$TC/clang" ] || { echo "NDK $NDK missing: run android_app/build_libghostty.sh first" >&2; exit 1; }
ABIS=("$@")
[ ${#ABIS[@]} -gt 0 ] || ABIS=(arm64-v8a x86_64)

# Go, self-contained like the rest of the toolchain.
GOROOT="$ANDROID_DEV_ROOT/go"
if [ "$("$GOROOT/bin/go" env GOVERSION 2>/dev/null || true)" != "go$GO_VERSION" ]; then
    case "$(uname -m)" in
        arm64) go_arch=arm64; go_sha="$GO_SHA256_ARM64" ;;
        *) go_arch=amd64; go_sha="$GO_SHA256_AMD64" ;;
    esac
    go_tar="$ANDROID_DEV_ROOT/downloads/go$GO_VERSION.darwin-$go_arch.tar.gz"
    mkdir -p "$ANDROID_DEV_ROOT/downloads"
    [ -f "$go_tar" ] || curl -fL -o "$go_tar" "https://go.dev/dl/$(basename "$go_tar")"
    echo "$go_sha  $go_tar" | shasum -a 256 -c - > /dev/null || { echo "checksum mismatch: $go_tar" >&2; rm -f "$go_tar"; exit 1; }
    rm -rf "$GOROOT"
    tar -xzf "$go_tar" -C "$ANDROID_DEV_ROOT"
fi
export GOROOT PATH="$GOROOT/bin:$PATH"
export GOPATH="$ANDROID_DEV_ROOT/go-path" GOCACHE="$ANDROID_DEV_ROOT/go-cache"
export GOTOOLCHAIN=local GOFLAGS=-mod=readonly

WORK="$ANDROID_DEV_ROOT/micro"
mkdir -p "$WORK"
cd "$WORK"
TARBALL="micro-$VERSION.tar.gz"
[ -f "$TARBALL" ] || curl -fL -o "$TARBALL" "https://github.com/zyedidia/micro/archive/refs/tags/v$VERSION.tar.gz"
echo "$SHA256  $TARBALL" | shasum -a 256 -c - > /dev/null || { echo "checksum mismatch: $TARBALL" >&2; rm -f "$TARBALL"; exit 1; }
rm -rf src && mkdir src
tar -xzf "$TARBALL" -C src
cd "src/micro-$VERSION"
# The runtime files (syntax, colorschemes, help) are embedded from Go source
# that micro generates; its go.sum pins every dependency.
go generate ./runtime

for abi in "${ABIS[@]}"; do
    case "$abi" in
        arm64-v8a) goarch=arm64; triple=aarch64-linux-android ;;
        x86_64) goarch=amd64; triple=x86_64-linux-android ;;
        *) echo "unknown ABI: $abi" >&2; exit 1 ;;
    esac
    echo "== micro $VERSION for $abi"
    mkdir -p "$WORK/bin/$abi"
    CGO_ENABLED=1 GOOS=android GOARCH="$goarch" CC="$TC/$triple$API-clang" \
        go build -trimpath -o "$WORK/bin/$abi/micro" \
        -ldflags "-s -w -X github.com/zyedidia/micro/v2/internal/util.Version=$VERSION -X github.com/zyedidia/micro/v2/internal/util.CommitHash=v$VERSION" \
        ./cmd/micro
    ls -l "$WORK/bin/$abi/micro"
done
