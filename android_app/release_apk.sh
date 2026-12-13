#!/bin/bash
# The XeFM Pocket APK a release attaches: bash android_app/release_apk.sh <out.apk>
# `make android-apk` and `make release-android-apk` run it. Given <out.aab>
# it makes the bundle Google Play takes instead (`build.sh bundle`,
# `make android-aab`), from the same released code and key.
#
# What it adds to `build.sh release` / `build.sh bundle`:
#   - PuiKit from PyPI, not the ../puikit checkout: the wheel of the version
#     the active Python imports, unpacked into build/release-puikit/. An
#     editable checkout may carry unreleased changes; the wheel is the
#     released code, fonts included, and leaves out the desktop binaries
#     (puikit/_bin/) a checkout keeps.
#   - A signed APK or nothing: without keystore.properties build.sh makes an
#     unsigned one, which Android will not install, so this stops instead.
#   - The signature is checked with apksigner and the certificate's digest
#     printed, so a release signed with the wrong key shows here.
# The version comes from xefm/__init__.py (build.gradle.kts).
set -euo pipefail

OUT="${1:?usage: release_apk.sh <out.apk|out.aab>}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"

KEYS="${POCKET_KEYSTORE_PROPERTIES:-$HERE/keystore.properties}"
[ -f "$KEYS" ] || {
    echo "ERROR: no signing key: $KEYS is missing (android_app/README.md, \"Release builds and signing\")." >&2
    exit 1
}

PUIKIT_VERSION="$(cd "$ROOT" && python3 -c 'import puikit; print(puikit.__version__)')"
WHEEL_DIR="$HERE/build/release-puikit/wheel"
PUIKIT_ROOT="$HERE/build/release-puikit/src"
rm -rf "$WHEEL_DIR" "$PUIKIT_ROOT"
mkdir -p "$WHEEL_DIR" "$PUIKIT_ROOT"
echo "PuiKit $PUIKIT_VERSION from PyPI..."
python3 -m pip download --quiet --no-deps --only-binary :all: \
    --dest "$WHEEL_DIR" "puikit==$PUIKIT_VERSION"
python3 -m zipfile -e "$WHEEL_DIR"/puikit-"$PUIKIT_VERSION"-*.whl "$PUIKIT_ROOT"
# build.sh's notices take PuiKit's license from beside the package, which the
# wheel keeps in its .dist-info.
cp "$PUIKIT_ROOT/puikit-$PUIKIT_VERSION.dist-info/licenses/LICENSE" "$PUIKIT_ROOT/LICENSE"

case "$OUT" in
    *.aab)
        PUIKIT_SRC="$PUIKIT_ROOT/puikit" bash "$HERE/build.sh" bundle
        BUILT="$HERE/build/outputs/bundle/release/XeFMPocket-release.aab"
        [ -f "$BUILT" ] || { echo "ERROR: no bundle at $BUILT" >&2; exit 1; }
        # An unsigned bundle has no certificate to print: keytool fails.
        echo "Signature:"
        keytool -printcert -jarfile "$BUILT" | grep -E '^[[:space:]]*(Owner|SHA256):' || {
            echo "ERROR: $BUILT is not signed" >&2; exit 1; }
        ;;
    *)
        PUIKIT_SRC="$PUIKIT_ROOT/puikit" bash "$HERE/build.sh" release
        BUILT="$HERE/build/outputs/apk/release/XeFMPocket-release.apk"
        [ -f "$BUILT" ] || { echo "ERROR: no signed APK at $BUILT" >&2; exit 1; }
        BUILD_TOOLS="$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)"
        echo "Signature:"
        "$BUILD_TOOLS/apksigner" verify --print-certs "$BUILT" | grep -E 'Signer #1 certificate (DN|SHA-256)'
        ;;
esac

mkdir -p "$(dirname "$OUT")"
cp "$BUILT" "$OUT"
echo "Wrote $OUT ($(du -h "$OUT" | cut -f1), PuiKit $PUIKIT_VERSION)"
