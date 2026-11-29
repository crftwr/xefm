#!/bin/bash
# Install a self-contained Android dev environment under $ANDROID_DEV_ROOT
# (default ~/android-dev). No sudo, no Homebrew, no shell profile edits.
#   bash android_app/install_toolchain.sh
# Running this accepts the Android SDK licenses (sdkmanager --licenses).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"

API="${POCKET_API:-35}"
BUILD_TOOLS="${POCKET_BUILD_TOOLS:-35.0.0}"
CMDLINE_TOOLS_ZIP="commandlinetools-mac-15641748_latest.zip"
JDK_URL="https://api.adoptium.net/v3/binary/latest/17/ga/mac/aarch64/jdk/hotspot/normal/eclipse"

mkdir -p "$ANDROID_DEV_ROOT/downloads" "$ANDROID_HOME" "$ANDROID_USER_HOME" "$ANDROID_AVD_HOME" "$GRADLE_USER_HOME"
cd "$ANDROID_DEV_ROOT/downloads"

# 1. JDK 17 (Temurin), unpacked from the tarball
if [ ! -x "$JAVA_HOME/bin/java" ]; then
    echo "== JDK 17"
    curl -fL -o jdk.tar.gz "$JDK_URL"
    rm -rf "$ANDROID_DEV_ROOT/jdk" jdk-x
    mkdir jdk-x
    tar -xzf jdk.tar.gz -C jdk-x
    mv jdk-x/*/ "$ANDROID_DEV_ROOT/jdk"
    rmdir jdk-x
fi
java -version

# 2. Android command-line tools, laid out as cmdline-tools/latest
if [ ! -x "$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" ]; then
    echo "== command-line tools"
    curl -fL -o cmdline-tools.zip "https://dl.google.com/android/repository/$CMDLINE_TOOLS_ZIP"
    rm -rf cmdline-tools "$ANDROID_HOME/cmdline-tools"
    unzip -q cmdline-tools.zip
    mkdir -p "$ANDROID_HOME/cmdline-tools"
    mv cmdline-tools "$ANDROID_HOME/cmdline-tools/latest"
fi

# 3. Licenses and SDK packages
echo "== licenses"
set +o pipefail  # `yes` dies of SIGPIPE when sdkmanager is done
yes | sdkmanager --licenses > /dev/null
set -o pipefail
echo "== SDK packages (API $API)"
sdkmanager --install \
    "platform-tools" \
    "emulator" \
    "platforms;android-$API" \
    "build-tools;$BUILD_TOOLS" \
    "system-images;android-$API;google_apis;arm64-v8a"

# 4. Gradle distribution (only to generate project wrappers; builds use ./gradlew)
GRADLE_VERSION="${POCKET_GRADLE:-8.14.3}"
if [ ! -x "$ANDROID_DEV_ROOT/gradle-dist/bin/gradle" ]; then
    echo "== Gradle $GRADLE_VERSION"
    curl -fL -o gradle.zip "https://services.gradle.org/distributions/gradle-$GRADLE_VERSION-bin.zip"
    rm -rf "gradle-$GRADLE_VERSION" "$ANDROID_DEV_ROOT/gradle-dist"
    unzip -q gradle.zip
    mv "gradle-$GRADLE_VERSION" "$ANDROID_DEV_ROOT/gradle-dist"
fi

# 5. Build-time Python matching the app's Python minor version (Chaquopy
#    compiles .pyc and resolves pip packages with it). python-build-standalone.
PBS_TAG="${POCKET_PBS_TAG:-20261124}"
PBS_PY="${POCKET_PBS_PY:-3.13.18}"
if [ ! -x "$ANDROID_DEV_ROOT/python313/bin/python3.13" ]; then
    echo "== build Python $PBS_PY"
    curl -fL -o python313.tar.gz \
        "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG/cpython-$PBS_PY+$PBS_TAG-aarch64-apple-darwin-install_only.tar.gz"
    rm -rf python "$ANDROID_DEV_ROOT/python313"
    tar -xzf python313.tar.gz
    mv python "$ANDROID_DEV_ROOT/python313"
fi
"$ANDROID_DEV_ROOT/python313/bin/python3.13" -V

echo "== installed"
sdkmanager --list_installed
du -sh "$ANDROID_DEV_ROOT"
