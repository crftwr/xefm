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
bash android_app/build_libghostty.sh    # the native parts, once (and after a version bump)
bash android_app/build_openssh.sh
bash android_app/build_micro.sh       # the text editor (fetches its own Go)
bash android_app/build.sh               # the APK: build/outputs/apk/debug/XeFMPocket-debug.apk
bash android_app/run_app.sh             # install it, start XeFM, print its log
make android-install                    # or only install it (ANDROID_SERIAL=... with several devices)
bash android_app/screenshot.sh first    # temp/android_shots/first-{top,bottom}.png
adb emu kill                            # stop the emulator
```

## Layout

Like the other platforms' directories, the app's own entry point lives here and
the Python it runs comes from the tree:

| Path | Holds |
|---|---|
| `src/main/java/dev/xefm/pocket/` | The Kotlin shell: `MainActivity` (windows, displays, input, intents), `PocketView` (replays PuiKit's frames on a Canvas), `PocketProvider` (shares files with other apps), `WorkService` (the foreground service while jobs run) |
| `src/main/python/pocket_main.py` | The Python entry point: registers the bridge, puts the bundled programs on `PATH` and runs `xefm.app.main()` (other `mode`s are development probes) |
| `src/main/AndroidManifest.xml` | Permissions, the activity, the provider and the service |
| `resources/wheels/` | Wheels Chaquopy's pip cannot get elsewhere (watchdog, retagged `py3-none-any`) |
| `build.gradle.kts`, `settings.gradle.kts`, `gradlew` | One Gradle project, this directory |
| `build/` | Not in git: `build.sh`'s staging (`stage/jniLibs`, `stage/python`) and Gradle's output |

`build.sh` stages `xefm/` from this tree and PuiKit from `PUIKIT_SRC` (default:
the `puikit` package the active `python3` imports, i.e. the editable `../puikit`
checkout of `make install-puikit`).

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
| `build_libghostty.sh [abi ...]` | Builds libghostty-vt (the terminal's VT core) for Android with Zig and the NDK, both installed under `$ANDROID_DEV_ROOT`; output `ghostty/jniLibs/<abi>/libghostty-vt.so` for `stage_native.sh` |
| `stage_native.sh <jniLibs dir> [abi ...]` | Copies the built libghostty-vt, OpenSSH programs and micro into `<jniLibs dir>/<abi>/` (`build.sh` passes `build/stage/jniLibs`), and downloads libarchive there - a pinned [xefm-bin-deps](https://github.com/crftwr/xefm-bin-deps) release asset, cached in `$ANDROID_DEV_ROOT/libarchive/` |
| `build.sh [debug\|release\|bundle]` | Stages the native parts and the Python packages into `build/stage/`, then runs Gradle; an APK lands in `build/outputs/apk/<variant>/`, `bundle`'s AAB (for Google Play) in `build/outputs/bundle/release/` |
| `run_app.sh [mode] [wait_s]` | Installs the debug APK on the running emulator or device, starts it (`mode` defaults to `xefm`; extra `am start` options in `AM_EXTRA`) and prints its log. The debug build is the app `dev.xefm.pocket.debug`, beside a release build's `dev.xefm.pocket` |
| `release_apk.sh <out.apk>` | The signed APK a release attaches, built with PuiKit from PyPI (below); `make android-apk` / `make release-android-apk` run it |
| `install_app.sh [debug\|release]` | Installs the built APK on the one attached device, or on `ANDROID_SERIAL`'s when several are (it lists them otherwise), without starting it; `make android-install` runs it |
| `push_demo_files.sh [dest]` | Copies a test/demo file set - text in several encodings, images, audio, video, archives, two trees to compare, many files, a 256 MB file, odd names - to `Documents/XeFM-Demo` on the SD card, or in the app user's internal storage without one (the app's home `~/XeFM-Demo` through `run-as` when that user's storage is out of adb's reach, as a Fire tablet's profile is); `demo_files.py` builds it once into `temp/pocket_demo/` (`REBUILD=1` again; needs Pillow and ffmpeg); `make android-demo-files` runs it |
| `build_openssh.sh [abi ...]` | Builds OpenSSH 10.6p2 for Android (arm64-v8a, x86_64) (no OpenSSL, `openssh-android.patch` for bionic): `ssh`, `ssh-keygen`, `sftp` for the app, and a test server; output `openssh/bin/` |
| `build_micro.sh [abi ...]` | Builds the micro text editor 2.0.15 (MIT) for Android with a pinned Go 1.27.4 fetched into `$ANDROID_DEV_ROOT/go` and the NDK's clang; output `micro/bin/<abi>/micro`, shipped as `libmicro.so` and linked onto PATH as `micro` |
| `run_test_sshd.sh [package]` | Starts that server in the emulator (adb's shell user, `127.0.0.1:2222`), gives the app a key and the host alias `pocket-test`: `ssh://pocket-test/data/local/tmp` in a pane, `ssh pocket-test` in the terminal |

Versions are pinned at the top of each script and can be overridden from the
environment: `POCKET_API` (36), `POCKET_BUILD_TOOLS`, `POCKET_GRADLE`,
`POCKET_PBS_TAG` / `POCKET_PBS_PY` (python-build-standalone), `POCKET_AVD`.

The emulator opens a window on the desktop and keeps the CPU and GPU busy while
it runs; stop it with `adb emu kill` when you are done.

## Release builds and signing

`build.sh release` (an APK) and `build.sh bundle` (the AAB Google Play takes)
are signed with the key named in a properties file kept out of the
repository - `android_app/keystore.properties`, or the file
`POCKET_KEYSTORE_PROPERTIES` points at:

```properties
# storeFile: absolute, or relative to this file
storeFile=/Users/you/Keys/xefm-android.jks
storePassword=...
keyAlias=xefm
keyPassword=...
```

Without one they come out unsigned (`XeFMPocket-release-unsigned.apk`).
`keystore.properties`, `*.jks` and `*.keystore` are in `.gitignore`. Keep the
`.jks` outside the checkout, so that a `git clean -xdf` or a fresh clone
cannot take it with the build files; only `keystore.properties` sits here.
A properties file takes no comment after a value: put it on a line of its own.
Make the key with the JDK's `keytool` (after `source android_app/env.sh`):

```bash
keytool -genkeypair -keystore ~/Keys/xefm-android.jks -alias xefm \
    -keyalg RSA -keysize 4096 -validity 10000
```

The version is XeFM's own, `__version__` in `xefm/__init__.py`;
`build.gradle.kts` works versionCode out from it (`X.Y.Z` -> `XXYYZZSS`, the
pre-releases of a version below it), so every release is higher than the last,
as Android and Play require.

The key in `keystore.properties` is the app's for good: Android installs an
update only over an app signed with the same key. Keep a backup of the `.jks`
and its passwords outside this machine. When the app goes to Google Play, give
Play App Signing this same key (Play Console's "use an existing key"), so the
GitHub APK and the Play app update each other.

### The APK a release attaches

`make release-android-apk` (macOS, at the release tag, after
`make release-github`) runs `release_apk.sh`, which builds `build.sh release`
with the PuiKit wheel PyPI has for the version the venv imports - not the
`../puikit` checkout, which may hold unreleased changes - refuses to go on
without a signing key, prints the signing certificate's digest, and writes
`build/XeFM-<version>-android.apk`; the target then attaches it to the
GitHub Release. `make android-apk` builds the same file without publishing,
and `make android-aab` the same build as the AAB a Google Play upload takes
(`build/XeFM-<version>-android.aab`).
`doc/dev/RELEASE_SYSTEM.md` has its place in the pipeline.

What the app bundles and under which licenses: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
