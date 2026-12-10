#!/bin/bash
# Build XeFM Pocket: bash android_app/build.sh [debug|release|bundle]
#   debug, release -> android_app/build/outputs/apk/<variant>/ (an APK)
#   bundle         -> android_app/build/outputs/bundle/release/ (the AAB
#                     Google Play takes)
# release and bundle are signed with the key keystore.properties names
# (build.gradle.kts, README.md); without one they come out unsigned.
# Stages into android_app/build/ what the Gradle build reads, then runs it:
#   build/stage/jniLibs/  libghostty-vt, the OpenSSH programs, micro and
#                    libarchive (stage_native.sh; its licenses go to
#                    build/stage/libarchive-licenses/ for the notices)
#   build/stage/python/   xefm (this tree) and puikit (PUIKIT_SRC, default: the
#                    puikit the active Python imports - the editable
#                    ../puikit checkout of `make install-puikit`), plus
#                    PuiKit's demo_catalog when its examples/ are there,
#                    and xefm/THIRD_PARTY_NOTICES.txt (the About box's link)
# Needs install_toolchain.sh, build_libghostty.sh and build_openssh.sh first;
# libarchive is downloaded (a pinned xefm-bin-deps release asset).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"

VARIANT="${1:-debug}"
case "$VARIANT" in
    debug) TASK=assembleDebug ;;
    release) TASK=assembleRelease ;;
    bundle) VARIANT=release; TASK=bundleRelease ;;
    *) echo "usage: build.sh [debug|release|bundle]" >&2; exit 2 ;;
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
rsync -a "${EXCLUDES[@]}" --exclude assets/shaders/ "$ROOT/xefm/" "$PY/xefm/"
# The graph background scenes (Earth) precompiled, GL ES only: the device has
# no shader tools. Made here with the PuiKit that ships, never committed.
PYTHONPATH="$(dirname "$PUIKIT_SRC"):$ROOT" python3 "$ROOT/tools/make_shader_bundle.py" \
    --targets essl --out "$PY/xefm/assets/shaders/bundle.zip" \
    || { echo "shader bundle not made: brew install glslang spirv-cross" >&2; exit 1; }
rsync -a "${EXCLUDES[@]}" "$PUIKIT_SRC/" "$PY/puikit/"
CATALOG="$(dirname "$PUIKIT_SRC")/examples/demo_catalog"
[ -d "$CATALOG" ] && rsync -a "${EXCLUDES[@]}" "$CATALOG/" "$PY/demo_catalog/"
echo "python: xefm, puikit ($PUIKIT_SRC)$([ -d "$CATALOG" ] && echo ', demo_catalog')"

cd "$HERE"
# The notices reproduce every bundled component's license: the Python packages
# Chaquopy's pip installs (their .dist-info, so pip runs first) and everything
# else by its license file (THIRD_PARTY_NOTICES.md lists what the app bundles).
# Inside the xefm package, the one place on the device Chaquopy extracts
# files to (extractPackages) - XeFMApp._third_party_notices looks there.
CAP="$(tr '[:lower:]' '[:upper:]' <<<"${VARIANT:0:1}")${VARIANT:1}"
./gradlew "install${CAP}PythonRequirements" --console=plain -q
PUIKIT_ROOT="$(dirname "$PUIKIT_SRC")"
LICENSES="$ROOT/tools/licenses/android"
NOTICES_EXTRAS=(
    --extra "XeFM (MIT License)=$ROOT/LICENSE"
    --extra "PuiKit (MIT License)=$PUIKIT_ROOT/LICENSE"
    --extra "Python 3.13 interpreter and standard library, via Chaquopy (Python Software Foundation License Agreement)=$ANDROID_DEV_ROOT/python313/lib/python3.13/LICENSE.txt"
    --extra "Chaquopy runtime (MIT License)=$LICENSES/chaquopy-LICENSE.txt"
    --extra "Kotlin standard library (Apache License 2.0)=$LICENSES/kotlin-LICENSE.txt"
    --extra "AndroidX Window, Core, Annotation, Collection, Lifecycle and kotlinx.coroutines (Apache License 2.0)=$LICENSES/androidx-LICENSE.txt"
    --extra "OpenSSL, in Python's ssl and hashlib (Apache License 2.0)=$LICENSES/openssl-LICENSE.txt"
    --extra "libffi, in Python's ctypes (MIT License)=$LICENSES/libffi-LICENSE.txt"
    --extra "liblzma (XZ Utils), in Python's lzma (0BSD)=$LICENSES/xz-COPYING.txt"
    --extra "libbzip2, in Python's bz2 (bzip2 License)=$LICENSES/bzip2-LICENSE.txt"
    --extra "SQLite, in Python's sqlite3 (public domain)=$LICENSES/sqlite-NOTICE.txt"
    --extra "OpenSSH 10.6p2: ssh, sftp, ssh-keygen (BSD-style licenses)=$ANDROID_DEV_ROOT/openssh/pristine/openssh-10.6p2/LICENCE"
    --extra "micro 2.0.15, the text editor (MIT License)=$ANDROID_DEV_ROOT/micro/src/micro-2.0.15/LICENSE"
    --extra "micro's Go libraries, linked into it (their licenses)=$ANDROID_DEV_ROOT/micro/src/micro-2.0.15/LICENSE-THIRD-PARTY"
    --extra "Go runtime and standard library, linked into micro (BSD 3-Clause License)=$ANDROID_DEV_ROOT/go/LICENSE"
    --extra "libarchive, for .7z .rar .iso .cab .cpio .rpm (BSD 2-Clause License)=$BUILD/stage/libarchive-licenses/libarchive-COPYING.txt"
    --extra "zlib, linked into libarchive (zlib License)=$BUILD/stage/libarchive-licenses/zlib-LICENSE.txt"
    --extra "libbzip2, linked into libarchive (bzip2 License)=$BUILD/stage/libarchive-licenses/bzip2-LICENSE.txt"
    --extra "liblzma (XZ Utils), linked into libarchive (0BSD)=$BUILD/stage/libarchive-licenses/xz-COPYING.0BSD.txt"
    --extra "Zstandard, linked into libarchive (BSD 3-Clause License, of its BSD/GPLv2 dual license)=$BUILD/stage/libarchive-licenses/zstd-LICENSE.txt"
    --extra "Material Icons, the control panel's icons (Apache License 2.0)=$ROOT/xefm/assets/control_panel/LICENSE.txt"
    --extra "Noto Sans and Noto Sans Mono, PuiKit's fonts (SIL Open Font License 1.1)=$PUIKIT_SRC/fonts/OFL.txt"
    --extra "Noto Sans CJK, PuiKit's fonts (SIL Open Font License 1.1)=$PUIKIT_SRC/fonts/OFL-CJK.txt"
)
while IFS= read -r line; do
    NOTICES_EXTRAS+=(--extra "$line")
done < <(python3 "$ROOT/tools/fetch_libghostty.py" --print-notices)
SCANS=()
for d in "$BUILD/python/pip/$VARIANT"/*/; do SCANS+=(--scan "$d"); done
python3 "$ROOT/tools/generate_third_party_notices.py" --title "XeFM (Android)" \
    "${SCANS[@]}" "${NOTICES_EXTRAS[@]}" --output "$PY/xefm/THIRD_PARTY_NOTICES.txt"
./gradlew "$TASK" --console=plain -q
if [ "$TASK" = bundleRelease ]; then
    ls "$BUILD/outputs/bundle/release/"*.aab
else
    ls "$BUILD/outputs/apk/$VARIANT/"*.apk
fi
