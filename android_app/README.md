# XeFM Pocket (Android) — development environment

Scripts for building and running XeFM Pocket, XeFM on Android, during its
feasibility spike (crftwr/xefm#1059). It is the Android counterpart of
[`../macos_app/`](../macos_app/) and [`../windows_app/`](../windows_app/). Full
design: [`../doc/dev/ANDROID_APP_SYSTEM.md`](../doc/dev/ANDROID_APP_SYSTEM.md).

Everything installs under one directory, `$ANDROID_DEV_ROOT` (default
`~/android-dev/`): no Android Studio, no `sudo`, no Homebrew, no shell profile
edits. Delete the directory to remove it all. macOS on Apple Silicon only for
now.

## Quick start

```bash
# from the project root
bash android_app/install_toolchain.sh   # JDK, SDK, emulator, Gradle, build Python (~6 GB)
bash android_app/make_avd.sh            # the dual-display AVD "pocket-dual"
bash android_app/run_emulator.sh        # boot it and wait until Android is up

source android_app/env.sh               # adb, emulator, gradle on PATH for this shell
adb devices
bash android_app/screenshot.sh first    # temp/android_shots/first-{top,bottom}.png
adb emu kill                            # stop the emulator
```

`install_toolchain.sh` accepts the Android SDK licenses on your behalf
(`sdkmanager --licenses`); read them first if you have not.

## Scripts

| Script | Does |
|---|---|
| `env.sh` | Sourced, not run: points `JAVA_HOME`, `ANDROID_HOME`, `ANDROID_USER_HOME`, `ANDROID_AVD_HOME`, `GRADLE_USER_HOME` and `PATH` into `$ANDROID_DEV_ROOT`, and sets `POCKET_BUILD_PYTHON` for Chaquopy |
| `install_toolchain.sh` | Installs or completes the environment; safe to re-run |
| `make_avd.sh` | Creates (or recreates) the `pocket-dual` AVD: a 1920x1080 top display and a 1240x1080 secondary display |
| `run_emulator.sh` | Boots the AVD in the background (log: `$ANDROID_DEV_ROOT/emulator.log`) and waits for boot to complete |
| `screenshot.sh <name> [dir]` | Captures both displays; `adb screencap` cannot reach the secondary one |
| `build_libghostty.sh [abi ...]` | Builds libghostty-vt (the terminal's VT core) for Android with Zig and the NDK, both installed under `$ANDROID_DEV_ROOT`; output `ghostty/jniLibs/<abi>/libghostty-vt.so` for an app's `src/main/jniLibs/` |
| `stage_native.sh <app module> [abi ...]` | Copies the built libghostty-vt and OpenSSH programs into the app's `src/main/jniLibs/<abi>/` |
| `build_openssh.sh [abi ...]` | Builds OpenSSH 10.6p2 for Android (arm64-v8a, x86_64) (no OpenSSL, `openssh-android.patch` for bionic): `ssh`, `ssh-keygen`, `sftp` for the app, and a test server; output `openssh/bin/` |
| `run_test_sshd.sh [package]` | Starts that server in the emulator (adb's shell user, `127.0.0.1:2222`), gives the app a key and the host alias `pocket-test`: `ssh://pocket-test/data/local/tmp` in a pane, `ssh pocket-test` in the terminal |

Versions are pinned at the top of each script and can be overridden from the
environment: `POCKET_API` (35), `POCKET_BUILD_TOOLS`, `POCKET_GRADLE`,
`POCKET_PBS_TAG` / `POCKET_PBS_PY` (python-build-standalone), `POCKET_AVD`.

The emulator opens a window on the desktop and keeps the CPU and GPU busy while
it runs; stop it with `adb emu kill` when you are done.

What the app bundles and under which licenses: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
