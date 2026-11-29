# Source this file (do not run it): sets up the self-contained Android dev env.
#   source android_app/env.sh
# Everything lives under $ANDROID_DEV_ROOT; deleting that directory removes it all.

export ANDROID_DEV_ROOT="${ANDROID_DEV_ROOT:-$HOME/android-dev}"

export JAVA_HOME="$ANDROID_DEV_ROOT/jdk/Contents/Home"
export ANDROID_HOME="$ANDROID_DEV_ROOT/sdk"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
# adb keys, emulator settings and AVDs (instead of ~/.android)
export ANDROID_USER_HOME="$ANDROID_DEV_ROOT/user"
export ANDROID_EMULATOR_HOME="$ANDROID_USER_HOME"
export ANDROID_AVD_HOME="$ANDROID_USER_HOME/avd"
# Gradle caches and wrapper downloads (instead of ~/.gradle)
export GRADLE_USER_HOME="$ANDROID_DEV_ROOT/gradle"

export PATH="$JAVA_HOME/bin:$ANDROID_DEV_ROOT/gradle-dist/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH"
# Build-time Python for Chaquopy (must match the app's Python minor version)
export POCKET_BUILD_PYTHON="$ANDROID_DEV_ROOT/python313/bin/python3.13"
