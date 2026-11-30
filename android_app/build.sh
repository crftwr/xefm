#!/bin/bash
# Build the XeFM Pocket APK: bash android_app/build.sh [debug|release]
#   -> android_app/build/outputs/apk/<variant>/
# Stages into android_app/build/ what the Gradle build reads, then runs it:
#   build/stage/jniLibs/  libghostty-vt and the OpenSSH programs (stage_native.sh)
#   build/stage/python/   xefm (this tree) and puikit (PUIKIT_SRC, default: the
#                    puikit the active Python imports - the editable
#                    ../puikit checkout of `make install-puikit`), plus
#                    PuiKit's demo_catalog when its examples/ are there
# Needs install_toolchain.sh, build_libghostty.sh and build_openssh.sh first.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"

VARIANT="${1:-debug}"
case "$VARIANT" in
    debug) TASK=assembleDebug ;;
    release) TASK=assembleRelease ;;
    *) echo "usage: build.sh [debug|release]" >&2; exit 2 ;;
esac

BUILD="$HERE/build"
mkdir -p "$BUILD"

bash "$HERE/stage_native.sh" "$BUILD/stage/jniLibs"

if [ -z "${PUIKIT_SRC:-}" ]; then
    PUIKIT_SRC="$(cd "$ROOT" && python3 -c 'import os, puikit; print(os.path.dirname(puikit.__file__))' 2>/dev/null)" || { echo "no puikit for this python3: set PUIKIT_SRC to a puikit package directory" >&2; exit 1; }
fi
[ -f "$PUIKIT_SRC/__init__.py" ] || { echo "PUIKIT_SRC is not a puikit package: $PUIKIT_SRC" >&2; exit 1; }

PY="$BUILD/stage/python"
rm -rf "$PY"
mkdir -p "$PY"
EXCLUDES=(--exclude __pycache__ --exclude '*.pyc')
rsync -a "${EXCLUDES[@]}" "$ROOT/xefm/" "$PY/xefm/"
rsync -a "${EXCLUDES[@]}" "$PUIKIT_SRC/" "$PY/puikit/"
CATALOG="$(dirname "$PUIKIT_SRC")/examples/demo_catalog"
[ -d "$CATALOG" ] && rsync -a "${EXCLUDES[@]}" "$CATALOG/" "$PY/demo_catalog/"
echo "python: xefm, puikit ($PUIKIT_SRC)$([ -d "$CATALOG" ] && echo ', demo_catalog')"

cd "$HERE"
./gradlew "$TASK" --console=plain -q
ls "$BUILD/outputs/apk/$VARIANT/"*.apk
