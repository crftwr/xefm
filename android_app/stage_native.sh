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
# An ABI whose files are not built yet is skipped with a note.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

OUT="${1:?usage: stage_native.sh <jniLibs dir> [abi ...]}"
shift
ABIS=("$@")
[ ${#ABIS[@]} -gt 0 ] || ABIS=(arm64-v8a x86_64)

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
    echo "$abi: $(ls "$dest" | tr '\n' ' ')"
done
