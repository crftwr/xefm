#!/bin/bash
# Put the native programs and libraries an app ships into its jniLibs:
#   bash android_app/stage_native.sh <jniLibs dir> [abi ...]   (default: arm64-v8a x86_64)
# build.sh passes android_app/build/stage/jniLibs. <jniLibs dir>/<abi>/ gets
#   libghostty-vt.so                      (build_libghostty.sh)
#   libssh.so, libssh-keygen.so, libsftp.so  (build_openssh.sh: programs
#                                          named as libraries, so Android
#                                          extracts them where an app may
#                                          exec; the launcher links them onto
#                                          PATH as ssh, ssh-keygen, sftp)
#   libmicro.so                           (build_micro.sh: the text editor,
#                                          on PATH as micro; left out with a
#                                          note when not built)
#   libarchive.so                         (a release asset of
#                                          crftwr/xefm-bin-deps, pinned below:
#                                          .7z .rar .iso .cab .cpio .rpm; the
#                                          launcher points LIBARCHIVE at it)
# An ABI whose files are not built yet is skipped with a note.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

OUT="${1:?usage: stage_native.sh <jniLibs dir> [abi ...]}"
shift
ABIS=("$@")
[ ${#ABIS[@]} -gt 0 ] || ABIS=(arm64-v8a x86_64)

# libarchive comes from crftwr/xefm-bin-deps, not from a build script here: it
# statically links zlib, bzip2, liblzma and libzstd, and that repository exists
# so a CVE in one of them is answered by re-releasing there (as for the Windows
# archive.dll, doc/dev/WINDOWS_APP_BUILD_SYSTEM.md Step 4b). Pinned by release
# tag and SHA-256 per ABI; bump the tag and the hashes together.
LIBARCHIVE_VERSION="3.8.9"
LIBARCHIVE_TAG="libarchive-3.8.9-4"
libarchive_sha256() {
    case "$1" in
        arm64-v8a) echo 59211f44f4e48fe41554c8484790c3d1608b7d9d519e9999ec0e52b874e391e1 ;;
        x86_64) echo ea5894a824e636641a6b19cf9ccacae1088d59d6d26f661794ee8abdd5043b88 ;;
    esac
}
LIBARCHIVE_CACHE="$ANDROID_DEV_ROOT/libarchive"

# fetch_libarchive <abi>: the extracted asset's directory (bin/libarchive.so,
# licenses/), downloaded once into $LIBARCHIVE_CACHE and checked against its pin
# every time, cached or not.
fetch_libarchive() {
    local abi="$1" pkg="libarchive-$LIBARCHIVE_VERSION-android-$1"
    local zip="$LIBARCHIVE_CACHE/$pkg.zip" want have
    want="$(libarchive_sha256 "$abi")"
    mkdir -p "$LIBARCHIVE_CACHE"
    if [ ! -f "$zip" ]; then
        curl -fsSL -o "$zip.part" \
            "https://github.com/crftwr/xefm-bin-deps/releases/download/$LIBARCHIVE_TAG/$pkg.zip" \
            && mv "$zip.part" "$zip" || { rm -f "$zip.part"; echo "$abi: could not download $pkg.zip" >&2; return 1; }
    fi
    have="$(shasum -a 256 "$zip" | cut -d' ' -f1)"
    if [ "$have" != "$want" ]; then
        rm -f "$zip"
        echo "$abi: SHA-256 mismatch for $pkg.zip (expected $want, got $have)" >&2
        return 1
    fi
    rm -rf "${LIBARCHIVE_CACHE:?}/$pkg"
    unzip -q "$zip" -d "$LIBARCHIVE_CACHE"
    echo "$LIBARCHIVE_CACHE/$pkg"
}

for abi in "${ABIS[@]}"; do
    ghostty="$ANDROID_DEV_ROOT/ghostty/jniLibs/$abi/libghostty-vt.so"
    ssh="$ANDROID_DEV_ROOT/openssh/bin/$abi"
    if [ ! -f "$ghostty" ] || [ ! -x "$ssh/ssh" ]; then
        echo "skipping $abi: run build_libghostty.sh $abi and build_openssh.sh $abi first" >&2
        continue
    fi
    dest="$OUT/$abi"
    mkdir -p "$dest"
    cp "$ghostty" "$dest/libghostty-vt.so"
    for p in ssh ssh-keygen sftp; do
        cp "$ssh/$p" "$dest/lib$p.so"
    done
    micro="$ANDROID_DEV_ROOT/micro/bin/$abi/micro"
    if [ -x "$micro" ]; then
        cp "$micro" "$dest/libmicro.so"
    else
        rm -f "$dest/libmicro.so"
        echo "$abi: no text editor - run build_micro.sh $abi to bundle micro" >&2
    fi
    # A missing libarchive fails the build rather than shipping an XeFM whose
    # .7z support is quietly absent (XeFM offers only what the library loads).
    archive="$(fetch_libarchive "$abi")" || exit 1
    cp "$archive/bin/libarchive.so" "$dest/libarchive.so"
    # Its licenses (the same for every ABI) beside jniLibs, for build.sh's notices.
    rm -rf "$OUT/../libarchive-licenses"
    cp -R "$archive/licenses" "$OUT/../libarchive-licenses"
    echo "$abi: $(ls "$dest" | tr '\n' ' ')"
done
