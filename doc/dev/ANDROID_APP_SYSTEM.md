# XeFM Pocket (Android) — System Design

Status: **Phase 0 (feasibility spike)**, started 2026-11-29. Discussion:
crftwr/xefm#1059. Based on PuiKit 1.36.0 and XeFM 1.18.0. What is marked as a
proposal is not decided until the spike confirms it.

XeFM Pocket is XeFM on Android, aimed first at dual-screen handhelds with a
built-in gamepad (AYN Thor, Retroid Pocket Duo): the top screen displays, the
bottom screen operates. XeFM and PuiKit run on CPython on Android; PuiKit gets
an Android backend. This document covers the development environment, the
backend, and what XeFM itself will meet on Android.

---

## 1. Development environment

Everything lives under one directory, `$ANDROID_DEV_ROOT` (default
`~/android-dev/`), set up by [`android_app/`](../../android_app/):

| Script | Does |
|---|---|
| `source android_app/env.sh` | Sets `JAVA_HOME`, `ANDROID_HOME`, `ANDROID_USER_HOME`, `ANDROID_AVD_HOME`, `GRADLE_USER_HOME`, `POCKET_BUILD_PYTHON` and `PATH` to point inside `$ANDROID_DEV_ROOT` |
| `bash android_app/install_toolchain.sh` | Installs JDK 17 (Temurin tarball), the command-line tools, SDK platform + build-tools + emulator + arm64 system image (API 36), Gradle, and a python-build-standalone 3.13. Accepts the SDK licenses. Safe to re-run |
| `bash android_app/make_avd.sh` | Creates the `pocket-dual` AVD: 1920x1080 top display, 1240x1080 secondary display (AYN Thor-ish) |
| `bash android_app/run_emulator.sh` | Boots it and waits for `sys.boot_completed` |
| `bash android_app/screenshot.sh <name>` | Captures both displays to `temp/android_shots/` |
| `bash android_app/test_banner.sh [text\|off]` | Debug builds: an amber edge and a notice ("Automated test running - do not touch") over every window, so whoever holds the device leaves it alone while a script or an agent taps it; `off` takes it away |

Show the notice before driving a real device with `adb shell input` and clear
it after. It is the `dev.xefm.pocket.TEST_BANNER` broadcast (`--es text`),
which `MainActivity` registers only when the app is debuggable; each
`PocketView` draws it over its frame on the UI layer, so it follows the view
to whichever window holds it. Clear it before a screenshot that has to match
pixels: it covers the bottom centre and the edge.

A debug build is its own app, `dev.xefm.pocket.debug`, labelled "XeFM
(debug)"; a release build is `dev.xefm.pocket`. A debug build is signed with
the machine's debug key and a release with the release key, and Android keeps
one signature per package name across every user on a device: when the two
shared a name, a debug build left on the device made the Release APK fail with
`INSTALL_FAILED_UPDATE_INCOMPATIBLE`, unseen when it sat in another user than
the one installing (a Fire tablet's profile). Apart, the two install side by
side, each with its own `~/.xefm`; the scripts above that address the app
(`run_app.sh`, `test_banner.sh`, `run_test_sshd.sh`, `push_demo_files.sh`)
default to the debug one, so `run-as` takes `dev.xefm.pocket.debug` too. The
Kotlin `namespace` stays `dev.xefm.pocket`, so the classes keep their names
(`dev.xefm.pocket.MainActivity`) and the test banner its broadcast action.

The app targets API 36 (Android 16), which Google Play requires of new apps
and updates since 2026-08-31; `POCKET_API` picks another level for the
toolchain and the AVD. Moving from 35 changed nothing the app does: it already
drew edge to edge (`setDecorFitsSystemWindows(false)`, the bars hidden), so
Android 16's end of the edge-to-edge opt-out leaves it as it was; Back already
went through `OnBackInvokedDispatcher`, so predictive back (on by default for
36) still reaches `sendBack`; the manifest asks for no orientation or
resizability that large screens would now ignore. Checked on an API 36 AVD
(2026-11-30): start, both screens, keys and the gamepad, control-panel taps,
Back, a shell session and `ssh -V`. Every native library in the APK has
16 KB-aligned segments (Play's page-size rule for targetSdk 35+); of the pip
packages' modules only `chaquopy-freetype`'s `libfreetype.so` is 4 KB-aligned,
and nothing loads it (Pillow's `ImageFont`, unused by XeFM and PuiKit). Right
after an emulator boots, the second display's launcher holds the focus, so
`adb shell input` keys go there until the app is launched or the top screen
is touched.

No Android Studio, no `sudo`, no Homebrew, no shell profile edits; removing the
environment is deleting that directory. About 8 GB once a build has filled the
Gradle cache. Two things still land outside it: the Android Gradle plugin
writes `~/.android/analytics.settings` (opted out) whatever the environment
says, and adb keeps using `~/.android/adbkey` if one is already there.

Why the host and not a VM: running the emulator inside a Tart VM was the first
idea, to leave the host untouched. Nested virtualization on Apple Silicon works
only for Linux guests, so the emulator would run inside a Linux VM with
software rendering. That would distort the startup and key-to-photon numbers the
spike is meant to measure, and the SDK's build tools (aapt2) ship officially
only for x86_64 Linux. A VM stays a candidate for CI.

The emulator's secondary display stands in for the bottom screen until the work
moves to real devices. The AVD is built on the `medium_tablet` profile: phone
profiles (pixel_7) draw an emulated camera punch hole the handhelds do not
have, and no overlay setting removes it. It appears as a `FLAG_PRESENTATION` display (id 2) only
once boot has completed. `adb screencap` cannot capture it; the emulator console
can (`adb emu screenrecord screenshot <dir> --display 1`), which is what
`screenshot.sh` uses.

### Python on the device: 3.13

Chaquopy (17.2) builds the app's Python. Its native-wheel index
(`chaquo.com/pypi-13.1`) has arm64 wheels only up to cp313 — pillow 11.0,
cryptography 42, numpy 1.26, bcrypt, pynacl — and PyPI ships no Android wheels
for these. SSH (cryptography) and the image viewer (pillow) need them, so the
device runs 3.13 even though XeFM builds on 3.15 elsewhere. Chaquopy needs a
build-time Python of the same minor version; that is the python-build-standalone
3.13 in `$ANDROID_DEV_ROOT/python313`, found through `POCKET_BUILD_PYTHON`.

---

## 2. The backend: the web backend's shape, with Kotlin as the client

PuiKit's web backend (`puikit/backends/web_backend.py`, PuiKit
`docs/web_backend.md`) already has the shape an Android backend needs:

- Python keeps a **display list** of base-unit ops per frame; `present()`
  serializes it to pixel ops (`fill`, `box`, `rrect`, `check`, `chevron`,
  `text`, `gtext`, `dim`, `shadow`, `sbar`, `img`, `clip`/`unclip`).
- The client (`client.js`) is a dumb **replayer** on a canvas plus an input
  reporter. It knows nothing about widgets or layout.
- **Text is measured in Python** (`_ttf.py` reads `hmtx`/`cmap` of the bundled
  Noto faces), and the client draws with the same font files with kerning and
  ligatures off, so Python's widths match the drawn ones to the pixel.

`AndroidBackend` (PuiKit branch `android-backend`,
`puikit/backends/android_backend.py`) is a `WebBackend` subclass with only the
transport replaced:

```
Python thread "puikit-ui"                       Android main thread
─────────────────────────                       ───────────────────
AndroidBackend                                   PocketView (custom View)
  display list → ops (JSON) ── bridge.onMessage ─▶  replay on android.graphics.Canvas
  event queue  ◀── deliver(json) ── py-input ◀──    onKeyDown / onTouchEvent / onSizeChanged
```

- **Transport.** Frames go out through `bridge.onMessage(json)`, a method of a
  JVM object the app hands in (Chaquopy makes it callable from Python). Input
  comes back through `AndroidBackend.deliver(json, window_id)` as the same
  messages `client.js` sends (`resize`, `key`, `mouse`), so the web backend's
  translation is reused. JSON for now; a binary format once its cost on a
  device is measured.
- **Coordinates are dp**, playing the role of CSS pixels: the View scales its
  canvas by the display density.
- **The Kotlin replayer** mirrors `client.js`: `drawRect` / `drawRoundRect` /
  `drawText` / `clipRect`. Fonts: the same Noto files, opened by path
  (Chaquopy's `extractPackages("puikit")`), with the CJK face chained as the
  first fallback through `Typeface.CustomFallbackBuilder` — the same order the
  Python side measures with. `Paint.fontFeatureSettings` turns kerning and
  ligatures off.
- **Frame pacing.** The View keeps only the latest frame and draws it on the
  next vsync (`postInvalidateOnAnimation`): burst output coalesces to one redraw
  per frame, and nothing is drawn while idle.
- **Threads.** `run_event_loop` runs on a dedicated Python thread. The main
  thread never calls into Python: input goes through a single-thread executor
  (`py-input`). It would otherwise wait for the GIL while Python renders — and
  deadlock while Python waits for the main thread to open a Presentation.
- **Capabilities.** `PROFILE_ANDROID` is the web profile with `touch`,
  `virtual_keyboard`, `gamepad` and `multi_window` on, and the WebGL-only axes
  (`background_shader`, `post_effects`), `ime`, `hover` and `pointer_shape`
  off for now.
- **Gamepad buttons** leave the View under their Android names (`a`, `l1`,
  ...); PuiKit turns them into positions (`SOUTH`, `L1-DPAD_LEFT`) and the
  `confirm` / `cancel` keys, and what the rest do is XeFM's keymap's business
  (§4).
- **Key-to-draw stamp.** A key message carries `KeyEvent.getEventTime()`; the
  next frame carries it back, and the View logs the time to its `onDraw`.

Worth doing before this leaves the prototype: factor the display-list →
pixel-op serializer out of `WebBackend` so both backends share it explicitly,
and move the Kotlin half into PuiKit (as `web/client.js` lives with the web
backend) — the Kotlin half *is* the backend.

---

## 3. Two screens = main window + secondary window

PuiKit already has `create_window()` → `WindowHandle`, bound with
`Panel(backend, window=handle)` (capability `multi_window`).

- **Top screen** = the backend's main window = the Activity's View on the
  default display.
- **Bottom screen** = an `AndroidWindowHandle`: the app's bridge places the
  surface (`bridge.openWindow(id, spec)`) and returns its bridge — an Android
  `Presentation` with its own `PocketView` on the secondary display, or a
  `PocketView` docked under the main one.
- The web backend keeps one surface's state in `_back` / `_canvas_px` /
  `_server` / `_pending_key_t`; `_window_scope` parks the active surface's copy
  and loads the target's, the main window included. Window events are queued as
  `(window, event)` pairs and handed to that window's `on_event`.

Building this exposed a PuiKit bug, fixed on the same branch:
`Panel.render` / `dispatch_event` entered `_window_scope` only for a Panel bound
to a secondary window, so a main-window Panel rendered from inside a secondary
window's handler (a bottom-screen button updating the top screen) drew into the
secondary window. The macOS and Windows backends route the same way and had the
same bug.

### Decided: the control-panel slot is `create_window`, with one Android option

The concept wants one logical "control panel" slot placed per environment:
the full bottom screen on a dual-screen device, a docked strip on a single
screen. By the PuiKit boundary (CLAUDE.md, "What belongs in the core") that
choice must not be an XeFM `if dual_screen:`; it is the backend's.

It stays inside the existing API: **no Android-specific call is added**.
XeFM asks for a secondary window with `create_window(width, height)` as on any
backend, and `AndroidBackend.create_window` takes one optional, Android-only
keyword, `display`, for the rare caller that needs to say more:

| `display` | Where the window goes |
|---|---|
| `None` (default) | the secondary (presentation) display when the device has one; otherwise docked along the bottom of the main screen, `height` base units tall |
| `"secondary"` | only a secondary display; `CapabilityNotSupported` without one |
| `"main"` | docked on the main screen even when a secondary display exists |

`width` is ignored (a window takes the full width of where it goes), and
`title` / `style` are accepted and ignored (no frame to apply them to). A
docked window shrinks the main window, which receives a `RESIZE` like any
resize. Further platform needs follow the same rule: an optional keyword on the
existing call, not a new call. Hiding the panel while a physical keyboard is
attached is the app's choice (it just does not open the window, or closes it).

### Which screen holds the panes

Android tells an app nothing about which screen is on top, and devices differ
(the default display is the top screen on some, the bottom on others). The
work is split the way window placement is everywhere else: the platform
places windows, the app decides where.

**PuiKit** (the mechanism):
- `Backend.device_screens()` -> `DeviceScreen`s, used or not: an `id`
  (Android: `"default"` for display 0, `"other"`), its size in dp, its
  physical size in inches, `main`, and `position` ("top" / "bottom") from the
  Android backend's `_SCREEN_POSITIONS` table, keyed by Build.MANUFACTURER and
  Build.MODEL - the device counterpart of telling a terminal emulator by its
  TERM_PROGRAM. Empty until a model is checked on the device itself.
- `WindowHandle.update_platform_options(...)`: a window's platform options
  after it is open, in the shape `create_window` takes them. The main window
  has a handle too, `Backend.main_window` (PuiKit deprecates the Backend's
  own `show_main_window` / `hide_main_window` / `is_main_window_visible` /
  `is_main_window_active` for it, to go in 2.0). Android: the main window takes
  `{"screen": id}` (the activity moves); a secondary window takes
  `{"display": ...}` and PuiKit opens its surface again where it now goes and
  closes the old one, keeping the handle, its Panel and `on_event`; the next
  render sends everything again and a RESIZE follows.

**XeFM** (the policy, `xefm/screen_layout.py`): both screens are always
used - the panes on one, the control panel on the other. The screen the panes
were swapped to is kept in the state database (`{"main": id}`); until then
they take the physically larger screen. `place_main` runs before the control
panel opens. **View > Swap Displays** (`swap_displays`, shown when
`device_screens()` lists two) saves the other screen (`device_screens()[1]`,
the one the main window is not on) and moves the panes there; the control
panel follows by itself. A swap needs no dialog, so nothing has to know which
screen is on top.

Choosing one screen - the panel docked and the other screen left to other
apps - was dropped before release: on a dual-screen handheld XeFM is the app
on both, and the control panel's own screen is what makes it usable there.

**Kotlin** (the platform side, `ScreenLayout.kt`) names the screens, reports
them in the `displays` message (`device`: manufacturer, model, screens), moves
the activity on `place_main`, and remembers the last placement so the next
start goes straight there instead of moving after the first frame.

**Moving the panes is no new activity.** The activity moves with
`ActivityOptions.setLaunchDisplayId` on its own (singleTask) intent. The
manifest's `configChanges` covers what a move changes (size, density, screen
layout, and uiMode, locale and the rest), so Android does not make the
activity again; `PocketView` reads the density on every use and reports a
resize. Before this, any such change - a dark-mode switch too - made a new
activity whose `onCreate` started a second XeFM in the same process.

**A window on the default display.** A `Presentation` cannot be shown on the
default display (`InvalidDisplayException`), so while the panes are on the
other screen a secondary window there rides in `SurfaceActivity`: its own
task, out of Recents, `FLAG_NOT_FOCUSABLE`. Coming up still moves the focused
display there, where nothing takes keys, so `onShown` has `MainActivity`
`moveTaskToFront` itself (`REORDER_TASKS`); after that a tap on the panel does
not take the keys away from the panes.

**The platform keyboard on the panel's screen.** It opens on the display that
holds the focus, which a Presentation cannot take, so while it is up the
panel's view moves into `ImeHostActivity` (a `SurfaceActivity`) on that screen
(`MainActivity.setSoftKeyboard`). Moving it flashed, as recorded on the
Retroid with `screenrecord` frame by frame: Android's new-task transition drew a
white frame, and a SurfaceView gets a new surface in its new window, blank
until it draws - the launcher showed through. So `ImeHostActivity` is
transparent with no starting window or animation (the `ImeHost` theme,
launched without `FLAG_ACTIVITY_NO_ANIMATION`), and each move hands over: the
window the view leaves gets a picture of it (`PocketView.snapshot`, the last
frame drawn into a bitmap) over the view, the view moves once that picture is
on screen (a frame-commit callback), and that window is hidden or closed
`HANDOVER_MS` later. `PixelCopy` of the view does not do for the picture: the
UI is drawn into a child layer, not the view's own surface.

**XeFM's control panel follows.** It moves (`ControlPanel._relocate`:
`update_platform_options`, then the whole panel or the keyboard alone) when the screens in use change
(`control_panel.touch_screens`, touch devices only) - the same two in the
other order after a move. One move is asked for at a time: before that, the
renders before it ran each reopened the window (five times on a move).

**Out of sight, both screens are Android's.** `onStop` hides the
Presentation and sends `SurfaceActivity` tasks back; `onStart` brings them
back and the focus to the panes.

Two PuiKit fixes came with the chooser: a message box on a Panel bound to a
secondary window was sized against the main window and centred in it
(`message_box._room`, `Panel._layer_rect` now use the bound window's size).

Fixed on the way: the Presentation's close callback was passed as a trailing
lambda, which Kotlin bound to `onResize` (its implicit `it` fits
`(Double) -> Unit`), so closing the panel never dismissed the Presentation.

---

### Foldables: the tabletop posture

`MainActivity` listens to Jetpack WindowManager (`WindowInfoTracker` through
the `window-java` callback adapter, registered in `onStart`, removed in
`onStop`; the app's only AndroidX use, so `android.useAndroidX` is on and the
notices list AndroidX and kotlinx.coroutines). A `FoldingFeature` that is
`HALF_OPENED` and `HORIZONTAL` is the tabletop posture: the display is reported
as two screens - the half above the fold, then the half below - so XeFM gives
the control panel a screen of its own (unfolded, `single_touch_screen` false),
and a docked window is laid out to fill the half below the fold whatever height
it asked for (`dockedHeight`); the panes keep the upright half. On any other
posture the screens are one again, and docked windows go back to the height
they asked for. A vertical fold half open (book posture) stays one screen: the
two panes already split at the fold.

Checked on a Pixel 9 Pro Fold AVD (API 36): `cmd device_state state 1` with the
screen turned to landscape put the panes above and the whole panel below the
fold; `state 2` brought back one screen with the folded panel row (since then
one screen keeps the menu bar at the top and docks the keyboard alone); `state 0`
moved the app to the outer display without a new activity.

### The status bar and the navigation bar

`immersive()` hides only the navigation bar (back on an edge swipe) and keeps
the status bar - the clock, notifications, signal, battery - as a browser
does, on one screen and on two alike (two screens once hid both; the clock
and battery were missed on a handheld, and the gesture handle covered the
bottom row). The window is still drawn
edge to edge (`setDecorFitsSystemWindows(false)`, `FLAG_FULLSCREEN` cleared,
a transparent status bar colour); `fitUnderStatusBar` pads the root by the
status bar's inset, so every window and layer starts under it, and the band
shows the root's colour. XeFM sets that colour to its menu bar's as seen
(`Backend.set_system_bar_color`, PuiKit 1.47, message `system_bar_color`):
`setSystemBarColor` fills the root with it and draws the icons dark over a
light one (luma above 150) through `APPEARANCE_LIGHT_STATUS_BARS`. A screen
coming or going re-runs `immersive()` and asks for the insets again
(`reportScreens`).

No room is kept for the navigation bar, on one screen or two. It stays
hidden, back for a while only on a swipe from its edge, and a margin kept for
it (once read with `getInsetsIgnoringVisibility`, the root and the bottom
screen's Presentation padded by it) was rows lost for good: the Retroid Pocket
Duo shows none on its bottom screen at all. Its own home handle is a white
pill on the left edge of each screen (SystemUI's `SecondaryHomeHandle<n>`
window, 55 px wide), drawn over every app; not XeFM's.

### The screen edge

A desktop window's frame keeps the content off the screen's edge; an Android
window is drawn edge to edge. So the outermost widgets grow inward
(`xefm/screen_edge.py`, `INSET` = 0.25 base heights): each that touches a
window edge keeps that much of its own surface along it - its fill reaches
the glass, its content does not, and no background shows in a gap. A window
is registered with how to read its size and whether its top counts (the
main window's does not: Android's status bar is over it; the control
panel's does on a screen of its own, not docked); a widget reads
`screen_edge.sides(ctx)` from its rectangle. Heights that must grow are
known by place rather than read: the status bar is always the lowest bar
(`StatusBar.measure`, `chrome_bands`), the pane footers are on two screens
(`_bottom_edge_room`), and the control panel puts a band of the menu bar's
colour over its bar (`_MenuBand`). The file list, the pane bars, the tab
strip, the log and the tasks, a terminal and the viewers take the side room.
Only on a touch backend (the `touch` capability); PuiKit knows nothing of it.

The band is the root's, not the scene's: padding moves the main window, and
its scene with it, under the bar. Drawing the scene under the icons instead
would need a safe-area inset in PuiKit's layout that every layer (a
full-window viewer, a session's screen) honours.

### Shader backgrounds and post effects

A theme's animated background (PuiKit `Shader`, capability `background_shader`)
and post effect (`post_effects`) run in `BackgroundView.kt`: a `GLSurfaceView`
(OpenGL ES 3) under the main window's `PocketView`, the size of the main window
(it and the view share a `FrameLayout`; docked windows are outside it).

- **Single-pass scenes** (Sci-Fi, Cyber, Shinagawa, the others in
  `background_shaders`): the GLSL ES 3.00 program PuiKit sends - the web
  backend's, `GLSL_PRELUDE` + `source_glsl` - with the web client's vertex
  shader and uniforms.
- **Picture scenes** (Earth, Blocks, Crystal, Pelagic: textures and passes):
  PuiKit sends the resolved graph (`kind: "graph"`) and `ShaderGraph.kt` runs it
  as Metal and Direct3D do - textures decoded off the GL thread (sRGB, mips,
  wrap modes), half-float targets where the GPU renders to them (8-bit
  otherwise, logged), the 3D target Crystal bakes written slice by slice,
  then the frame passes, the last into the surface (or the effect's input).
  The GLSL is each scene's own `source_glsl` (#1138), the one source every
  backend runs. `seed` / `seed_prev` / `seed_mix` follow PuiKit's
  `SceneSeed` (fresh on set, a new one blended in over 6 s when the app is used
  again after parking).
- **Render graph scenes** (PuiKit `Scene(graph=)`, layer 2, @preview): PuiKit
  sends the graph as data (`kind: "rgraph"`, PuiKit's `gpu/_wire.py`) and
  `RenderGraph.kt` runs it. It is a port of the web client's `makeRenderGraph`:
  pipelines already GLSL ES 3.00, uniform blocks packed per draw from built-ins
  and parameters, every pass into a texture, then a composite into the
  surface. Files (images, vertex buffers, raw images) arrive as paths and are
  read off the GL thread. `scene_params` messages set new parameter targets,
  eased here; while they ease the scene does not park. The app says it runs
  graphs with `"features": ["rgraph"]` in its resize message, which turns
  PuiKit's `scene_graph` capability on. Python on the device has no shader
  tools, so the stages come from a precompiled bundle (PuiKit's
  `shaderc.add_bundle`) that the app ships with its scenes.
- **Post effects**: the web client's CRT pass. The `PocketView` draws each frame
  into a bitmap (`capture`, three in turn) and shows nothing (it still takes the
  input); the background renders into an offscreen texture and the pass
  composites the two onto the surface, which is full size under an effect
  while the background alone renders small. `drop_shadow` is no composite: the
  `PocketView`'s text paint gets the macOS shadow (`textShadow`), so the
  picture themes, whose effect is only that, composite nothing. `bloom` is
  not drawn: a full-frame blur on every UI frame cost a Mali-G57 tablet
  ~70 ms of GPU (a scroll was shown ~115 ms late), and its LIGHTEN halo
  could hardly be seen (`PocketView.ColorEffect`).
- **Transparency**: with a background the `PocketView` clears to transparent
  (PuiKit's `has_wallpaper` drops the reveal panes' fills, as on the web).
- **Rest**: the desktop backends' rules - 15 s without input (any key, button or
  touch on any of the app's windows: `PocketView.onUserInput`), then a "freeze"
  scene coasts to a stop over 40 s and a "fade" scene dissolves (opacity x
  presence) at full speed; input ramps back over 15 s; reduced motion freezes;
  the effect's roll and flicker stop too. Parked, the Choreographer loop stops
  and only a UI change draws; `onStop` pauses the surface.
- **Cost**: the background renders at most 1.5 px/dp unless the scene names a
  `pixel_density`, and at most 60 fps unless it names a `frame_rate`.
- **Measuring**: a debug build logs `Perf` warnings every 3 s while anything
  draws (`Perf.kt`): the UI's frames a second and the time each took to
  record, the scene's frames a second and its GPU time (every tenth frame
  timed between `glFinish`es), its adaptive scale and surface size.
- **Testing**: `--ef bg_time T --ef bg_seed S` holds the scene at one frame,
  to compare with a Metal render of the same time and seed
  (`MetalBackground.render_to_texture`).

Checked on the API 36 emulator: every built-in background compiles and moves;
Earth, Blocks, Crystal and Pelagic at a held time and seed match the Metal
render of the same frame; Sci-Fi and Cyber show their glow over the UI, and the
cursor moves under it; Segment LCD and the picture themes draw the text shadow;
a scene and an effect both park after ~55 s idle (CPU 0%) and wake on a key;
switching themes at runtime turns the capture on and off.

## 4. Input

- **Gamepad: position first, then meaning.** Which letter sits where is not
  fixed (Xbox-style pads put A at the bottom, Nintendo-style on the right, and
  handhelds let the user swap them), so PuiKit's `puikit.gamepad` resolves a
  button in two table steps. The View sends only the Android name
  (`{"type": "gamepad", "button": "a"}`).
  1. *Layout*: face-button letter -> physical position (`south`, `east`,
     `west`, `north`; the rest are named for where they are). PuiKit's
     `DEFAULT_LAYOUT` (A at the bottom, Android's own assumption) unless
     XeFM's layout is `'a-right'` (`keymaps/gamepad.py`'s `LAYOUTS`).
  2. *Keys*: position, with the gamepad modifiers held -> key. The confirm
     position alone (south, or east with `set_gamepad(confirm="east")`) is
     `confirm` and the other of the two `cancel`, keys of their own that stand for
     `enter` and `escape` (PuiKit's `event.KEY_EQUIVALENTS`). PuiKit widgets
     and XeFM's dialogs test `event.means("escape")`, so they answer the pad
     with no binding; XeFM's key lookup (`config.KeyBindings`) tries a
     `CANCEL` binding first and falls back to the context's `ESCAPE` one, so
     the file list can bind `CANCEL` to `go_parent` while Escape keeps its
     meaning there (an open quick view still closes first, in
     `XeFMApp.on_event`). The D-pad becomes the arrows; any other
     combination arrives under its own name for XeFM's keymap
     (`L1-DPAD_LEFT`, `NORTH`).
  The backend holds a `GamepadMap`; `Backend.set_gamepad(modifiers=,
  layout=, confirm=)` puts another there, and `_apply_gamepad` calls it with
  `GAMEPAD_MODIFIERS` (any of L1, R1, L2, R2 and the stick clicks) and the
  layout and confirm button from `xefm/gamepad_setup.py`: `GAMEPAD_LAYOUT` /
  `GAMEPAD_CONFIRM` where config.py sets them, else the setup's saved
  answers (`gamepad.layout` / `gamepad.confirm` in the state database).
  The setup asks by pressing, since a printed letter says nothing reliable
  about the one reported (the Retroid's Controller Style swaps them): the
  first gamepad press with nothing settled (`hints["gamepad"]` set) opens
  it, ahead of every widget, and the bottom button's letter
  (`hints["gamepad_button"]`, else read back through the layout in force)
  gives the layout, then A or B the confirm button. "Later" waits for the
  next launch; **Tools > Advanced > Gamepad...** (`setup_gamepad`) asks
  again. `keymaps/gamepad.py`'s table, written for L1 / R1, has
  the buttons trade roles to match the modifiers - the first chosen takes
  L1's, the second R1's, a displaced button the role left free; PuiKit's
  paging (`default_keys`) goes with the first. The D-pad arrives as the
  arrow keys; a pad that reports it only as a hat axis is turned into D-pad
  key events by Android itself, because the View leaves joystick motion
  unconsumed. A trigger that reports only an axis (`AXIS_LTRIGGER` /
  `AXIS_RTRIGGER`, or `AXIS_BRAKE` / `AXIS_GAS`) is pressed past 0.5 and
  released under 0.3 (`PocketView.onGenericMotionEvent`), sent as the same
  `l2` / `r2` button; a trigger that has sent `KEYCODE_BUTTON_L2` once is
  left to its key events, so a pad that sends both is not pressed twice.
  The emulator cannot send trigger axes (`adb shell input` has no joystick
  axis), so that path waits for a real device. On the emulator, A opens a
  directory and B closes the Help dialog.
- **Touch.** The View turns each gesture into the mouse PuiKit understands,
  decided once the finger passes the touch slop: a tap is a left press and
  release (two quick taps are the app's double click), a long press a
  `context_menu` message that PuiKit turns into `EventType.CONTEXT_MENU`
  (#1155), a vertical drag wheel scrolling that follows the
  finger and ends in a fling, a horizontal drag a left drag (a tab dragged
  along the strip, a text selection).
- **Long press.** It used to be a right press and release, and nearly every
  widget acts on any click, so a press held on a button, a tab or a menu item
  clicked it, and one outside a dialog closed it. `CONTEXT_MENU` is a separate
  event that only a widget with a context menu handles (FilePane, as its right
  click; TerminalView, as its copy-or-paste); everywhere else it is dropped.
  The View no longer vibrates by itself: the Panel calls
  `Backend.touch_feedback()` when the event was handled, and the backend
  sends `haptic` back to that window's View. Only the main window sends it:
  on the control panel the press it cancels would stop a held key's repeat.
- **Focus.** The control panel opens with `WindowStyle(activates=False)`;
  the Android backend makes that Presentation `FLAG_NOT_FOCUSABLE`, so a tap on
  the bottom screen does not move key focus there and the gamepad keeps driving
  the panes. A key a non-activating window is sent anyway goes to the main
  window.
- **Text input.** XeFM's own keyboard (concept §7) is a widget drawn on the
  bottom screen and needs no IME. For the OS IME, `begin_text_input` → an
  `InputConnection` on the View; whether it can open on the Presentation
  display is the open risk, to be tested on real devices.

---

### Back

Android's Back (the button, the edge gesture, or a pad that sends it) arrives
as PuiKit's `back` key (`BrowserBack` in the bridge's key names). XeFM closes
what is on top with it, as Escape would - a dialog, a menu, a viewer, the
incremental search. On the file list and on a session's screen (a terminal, an
agent chat) there is nothing to close, so Back is left to the system: XeFM
calls `main_window.hide()`, which on Android sends the task to the back, and
keeps running (decided 2026-11-29; confirmed 2026-12-07 in #1155 over "Back
goes to the parent directory": the header path and the touch bar's parent
button do that). The app's
activity is `singleTask`, so the launcher brings back the running instance
instead of starting a second one.

**Quit** (the `quit` action, or XeFM dying) is the one way out: once
`xefm.app.main()` returns, the activity calls `finishAndRemoveTask()` and its
`onDestroy` ends the process. Android would otherwise keep the process cached,
and the next launch would run `main()` again in the same interpreter - the
modules, the `config.py` already loaded (`config_manager` does not read it
again) and every other module-level state of the last run still there - so a
deleted `config.py` was not written anew. Ending the process makes a launch
after Quit the fresh start a desktop restart is.

### A tap outside a dialog (#1155)

One rule, on every backend: a click outside a dialog cancels it when
cancelling loses nothing - the pickers (ChoiceDialog, SortDialog,
OptionsDialog, FilterListDialog, CompareSelectDialog), the input dialogs, the
text and tips dialogs, and PuiKit's MessageBox when it has one button. A
dialog whose answer acts stays: MessageBox with two buttons or more (Delete's
Yes/No), the ConflictDialog, the agent's QuestionDialog and the task progress
dialog. Escape and Back still cancel those that are dismissable.

### Tap height (#1155)

A finger needs a taller row than a line of text. PuiKit's
`Backend.tap_height` is that least height in base units - the Android
backend's `TAP_DP` (40 dp) over a base unit's dp height, so the same physical
size on every device and font size - and reaches widgets as
`ctx.tap_height` (0.0 off a touch screen and on a grid; PuiKit's
`docs/layout_system.md` 6.3). PuiKit's lists, menus and controls take it
themselves. XeFM's own surfaces read it through
`dialog_geometry.tap_height` / `tap_pitch`, which also accept a PuiKit that
predates it:

- `FilePane`: a row is `_pitch` tall with the text centred (`_text_dy`);
  `offset`, the viewport and `_viewport_rows` count rows, so the cursor,
  paging and the scrollbar keep working in rows. `scroll_by` takes base units
  (a drag) and turns them into rows; a wheel notch is one row.
- The sort, options and choice dialogs: `_row_pitch(vector, where)`. A box
  too tall for the screen lowers the pitch until it fits
  (`dialog_geometry.fit_pitch`), never under the pointer's pitch.
- The completion popups (`candidate_list`) and the filter list's two-column
  rows (`_ColumnRow`, text centred).
- The chrome: the window's tab strip and a pane's folder tabs
  (`tab_strip.tab_height`, `screen_strip.strip_height` /
  `chrome_bands(tap=)`), the header's path row (`_path_row_height`, its
  click band the whole row) and the pane footer, text centred.

**Two screens: the panes' screen stays dense.** There the control panel is
what a finger works and the panes are mostly looked at, so the control panel
sets `app.panel.tap_targets = self.single` in `_fit` (PuiKit's per-Panel
switch: `tap_height` reads 0.0 in that window) and back to True when it
closes. Docked on one screen, both windows are tapped and both keep it.

Not raised: the text field of the input and filter dialogs (focused already
when the dialog opens) and the agent question dialog (no agents on Android).

## 5. XeFM on Android: what it will meet

- **Dependencies.** pygments and boto3 are pure Python; pillow comes from
  Chaquopy's wheels. `libarchive-c` needs libarchive, which has no wheel:
  the app ships one (below). `watchdog` uses inotify,
  which should work for app-private storage and partly on shared storage
  (FUSE). `pymigemo`, `doc-files`, `similar-files`: to check.
- **`sys.platform == "android"`** on CPython 3.13+ (PEP 738), not `"linux"`.
  XeFM has 87 `sys.platform` / `platform.system()` branches and PuiKit 13. Most
  test darwin/win32 and fall to a POSIX `else`, which is right for Android; the
  ones that name `"linux"` explicitly (2 in XeFM, 1 in PuiKit) need a look.
- **SSH.** XeFM runs `ssh <host> -s sftp` and speaks SFTP over its stdio
  (`doc/dev/SSH_SYSTEM.md`); Android has no `ssh`. `android_app/build_openssh.sh`
  builds OpenSSH 10.6p2 with the NDK, without OpenSSL (ed25519, curve25519,
  chacha20-poly1305: what current servers offer) and with
  `openssh-android.patch` for bionic - chiefly, bionic gives the app's user
  `pw_dir` `/data`, so every passwd lookup is wrapped to use `$HOME`. The app
  ships `ssh`, `ssh-keygen` and `sftp` as `lib<name>.so` in `jniLibs`
  (`useLegacyPackaging`, so they are extracted to `nativeLibraryDir`, the one
  directory an app may execute from), and the launcher links them by name
  into `files/bin`, first on `PATH` - an app bundle's job, XeFM unchanged. The
  app needs the `INTERNET` permission. `run_test_sshd.sh` runs the same
  build's `sshd` inside the emulator for testing. The launcher appends one
  `Host *` block to the app's `~/.ssh/config` (once; the user may edit it):
  `ControlMaster auto` / `ControlPersist 10m` share one connection per host
  between the SFTP pane and every `ssh` in a terminal (XeFM's SFTP session
  becomes the master; a terminal's `ssh` then connects in ~30 ms), and
  `ServerAliveInterval 30` notices a dead link after sleep or a network
  change. The patch makes the master's socket a rename instead of a hard
  link, which SELinux refuses in an app's storage.
- **libarchive.** `.7z`, `.rar`, `.iso`, `.cab`, `.cpio` and `.rpm` go
  through libarchive (`doc/dev/ARCHIVE_SYSTEM.md`), and Android has none to
  find. The library is a release asset of
  [crftwr/xefm-bin-deps](https://github.com/crftwr/xefm-bin-deps)
  (`android/build-libarchive.sh` there), like the Windows `archive.dll`:
  one `libarchive.so` per ABI with zlib, bzip2, liblzma and libzstd linked in
  statically, so a CVE in one of them is answered by a release there, not
  here. It is built with the NDK for API 29 with bionic's iconv, without a
  crypto or XML library, and with 16 KB-aligned segments. `stage_native.sh`
  downloads it pinned by tag and SHA-256 per ABI (cached in
  `$ANDROID_DEV_ROOT/libarchive/`), puts it in `jniLibs` and its licenses in
  `build/stage/libarchive-licenses/` for the notices; a missing or
  mismatched download fails the build, since XeFM would otherwise just not
  offer the formats. The launcher sets `LIBARCHIVE` to the copy in
  `nativeLibraryDir` before XeFM starts - `libarchive-c` reads it once, at
  import. bionic's libc is the process's own and Python runs in `C.UTF-8`,
  so the Windows build's C-runtime trap (non-ASCII names dropped from
  `.iso`) cannot happen: non-ASCII names round-trip through 7z, iso and
  cpio on the emulator.
- **A text editor.** Android ships none, terminal or otherwise, and the
  default app for a text file is often a read-only viewer or nothing.
  `android_app/build_micro.sh` builds micro 2.0.15 (MIT; Go dependencies MIT,
  Apache-2.0, BSD-3-Clause and MPL-2.0 - `THIRD_PARTY_NOTICES.md`) with a
  pinned Go and the NDK's clang (`GOOS=android`, cgo), shipped as
  `libmicro.so` and linked onto `PATH` as `micro` like the OpenSSH programs.
  micro fits a touch device: no modes, Ctrl-S / Ctrl-Q, taps as clicks, its
  own terminfo. The config template's `TEXT_EDITOR = default_text_editor()`
  finds it like any installed program (no VS Code there, so the first
  terminal editor found), and Edit opens it in a terminal session - the
  same path as vim on the desktop, with no platform check
  (`doc/dev/RUNTIME_AXES_SYSTEM.md`). A built-in editor would replace it
  later.
- **python3, a program of its own.** Chaquopy's Python is
  `libpython3.13.so` loaded into the app's process; its `sys.executable` is
  Android's `app_process64`, and Android ships no python. But XeFM runs work
  that goes on in the background as a process of its own - a similar-files
  scan (`python -m similar_files`), a script in `PROGRAMS` - so that it holds
  neither the app's GIL nor its fate. `android_app/python/python_main.c` is
  that program: `Py_BytesMain` linked against the same libpython, built by
  `stage_native.sh` from Chaquopy's "target" package in Gradle's cache (the
  Python `build.gradle.kts` names), shipped as `libpython3exe.so` with
  RUNPATH `$ORIGIN` and linked onto PATH as `python3`.
  Its library is the APK's: Chaquopy keeps the standard library and the
  packages as zips (`assets/chaquopy/*.imy`) read by its own importer, and
  splits a package between the common zip (its Python) and the ABI's (its
  native modules - PIL). The launcher (`pocket_main._python_runtime`) unpacks
  `stdlib-common`, `stdlib-<abi>`, the bootstrap native modules and both
  `requirements` zips into `~/python/<build>/lib/python3.13`
  (`lib-dynload`, `site-packages`), named after the assets' hashes in
  `build.json`, so an update gets a fresh tree and the old one is removed.
  It runs on a thread of its own (a few seconds, once per install); the tree
  is renamed into place whole and `python3` waits for it to appear. XeFM's
  own packages are not copied: a `.pth` points at the ones Chaquopy extracts
  (`extractPackages`). `PYTHONHOME` names the tree, and `LD_LIBRARY_PATH` the
  libraries native modules need that Chaquopy loads by itself in the app's
  process: the interpreter's in `nativeLibraryDir` (`libssl_python.so`) and
  the packages' in `site-packages/chaquopy/lib` (Pillow's
  `libjpeg_chaquopy.so`). XeFM finds the program the generic way:
  `external_programs._resolve_xefm_python` takes `python3` from PATH when
  `sys.executable` is no python by name.
- **Platform checks.** XeFM names Android in two places only: the file
  monitor's inotify check (`file_monitor_observer`) and the shared-storage
  trash volume (`trash`).
  Everything else asks for the capability or the program: `os.getxattr`
  (tags), `/proc/self/fd` (file users), `xdg-open` before falling back to
  the backend's `open_url` (Open), `/bin/sh` before `/system/bin/sh`
  (subshell), and the backend's `touch`, `hardware_keyboard()` and
  `screen_frames()` for the control panel.
- **The platform's services.** PuiKit's existing `open_url`, clipboard and
  `post_notification` reach Android (an intent with the app's own
  `ContentProvider` for files, `ClipboardManager`, a notification channel);
  new `set_soft_keyboard()` shows the system IME on request (the control
  panel's あ key: kana-kanji conversion through Gboard and the like - its
  composition arrives as the web backend's preedit / commit messages), and
  `begin_background_work()` runs a foreground service while a job is under
  way, so a copy goes on with the app out of sight; it ends with a
  notification when the window is hidden. `hardware_keyboard()` and display
  changes arrive as RESIZEs.
- **Storage access.** A file manager on Android 11+ needs
  `MANAGE_EXTERNAL_STORAGE` ("All files access") to see shared storage with
  plain paths. Google Play allows it for file managers, after review. Without it
  XeFM sees only the app's private directories.
- **Terminal.** Works, with three small changes (2026-11-29):
  - *libghostty-vt.* Ghostty publishes no Android binary, but Android is a
    tier-1 target of its build: `android_app/build_libghostty.sh` builds the
    release source tarball offline with Zig 0.17 and NDK r29 (about a minute;
    2 MB stripped, needing only libc and libm). The app ships it in
    `jniLibs/<abi>/`. Android's `ctypes.util.find_library` looks only in
    `/system/lib64`, so PuiKit's loader also tries the bare name on Android,
    which `dlopen` resolves in the app's own linker namespace.
  - *pty.* Android's CPython has no `os.forkpty` (nor `os.openpty`), but has
    `posix_openpt` / `grantpt` / `unlockpt` / `ptsname` / `login_tty`; PuiKit's
    `_pty` builds forkpty from them when it is missing. The child is a session
    leader with the pty as its controlling terminal, so Ctrl-C and job control
    work.
  - *shell.* Android has no `/bin`; XeFM's default subshell there is
    `/system/bin/sh` (mksh, with toybox). Executing binaries from the app's
    writable directories is blocked for targetSdk >= 29 (W^X), so a local shell
    has what the system ships; SSH terminals are unaffected.

---

## 6. Phase 0 results (emulator, 2026-11-29)

On the `pocket-dual` AVD (API 35) on an Apple M5 host. Real-device numbers are
still to come; emulator numbers only show the order of magnitude.

- **Python + both displays.** A hello app draws on the Activity and on a
  Presentation on display 2. Python 3.13.16 on the device; pillow 11.0 and
  cryptography 42 (an ed25519 signature) work from Chaquopy's wheels.
- **PuiKit on Android.** PuiKit's demo catalog runs **unchanged** on
  `AndroidBackend`: labels, CJK text, emoji (system fallback), vector check
  boxes and radio buttons, list views.
- **Two windows.** A tap on a bottom-screen Button updates the top screen. With
  `display="main"` (or no secondary display) the same window docks under the
  main one.
- **XeFM itself** runs on the backend with no change to XeFM: the prototype's
  entry point replaces `xefm.app.create_backend` and calls `xefm.app.main()`.
  The keymap chooser, both panes, the log pane, the status bars, menus and the
  Markdown tip dialog all draw; keys work (~107 ops a frame, ~0.8 ms to
  serialize, 12-18 ms key-to-draw). XeFM's dependencies install from PyPI,
  except `watchdog`, whose pure-Python Linux build PyPI ships only as a
  manylinux x86_64 wheel; Chaquopy's pip takes binaries only, so the prototype
  installs that wheel retagged `py3-none-any`.
- **Text must be drawn unhinted.** The View scales its canvas by the density,
  so hinted text (advances rounded to whole pixels at the dp size) drifted from
  Python's widths - a space before a bold or code run vanished.
  `Paint.isLinearText` fixes it.
- **Numbers.**

  | Measure | Result |
  |---|---|
  | Cold start to first frame | 0.95-1.23 s |
  | of which `Python.start` | 0.27-0.41 s |
  | of which backend construction | 0.15-0.18 s |
  | Key-to-draw (adb-injected keys) | 8-37 ms, typically 12-17 ms |
  | Canvas replay of a frame | 0-2 ms |
  | Python serialization (~25 ops) | ~0.2 ms |

The app is `android_app/`, laid out like `macos_app/` and `windows_app/`: its
entry point in `src/` (the Kotlin shell and `pocket_main.py`), bundled files in
`resources/`, a single-project Gradle build that `build.sh` drives after
staging the native parts and the `xefm` / `puikit` packages into `build/stage/`
(`android_app/README.md`). Launched from the home screen it runs XeFM; the
launcher's other `mode`s are development probes.

- **XeFM by name.** The launcher registers its bridge
  (`android_backend.set_bridge`) and calls `xefm.app.main()` with
  `--backend android`; XeFM treats it as a windowed backend and counts it as
  desktop mode. The `"gui"` alias means the Android backend on Android.
- **Shared storage** lists with "All files access" (`MANAGE_EXTERNAL_STORAGE`).
  XeFM asks for it itself (#1155), not the activity: `xefm/android_storage.py`
  asks `Environment.isExternalStorageManager()` and opens
  `ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION` (a new task from the app's
  context) through Chaquopy's `java` bridge. Without it, `XeFMApp.run()` shows
  an explaining dialog (Open Settings / Not Now) at launch, an empty pane on a
  shared path says so (`FilePane.empty_notice`) and a tap on it brings the
  dialog back, and the app looks again every 2 s (`_STORAGE_RECHECK`: nothing
  reports the return from the setting) until it is given, then re-lists both
  panes. Android 10 has no such setting: the question answers None there.
- **Images.** The backend sends a file path per asset id (a `RasterImage` is
  encoded to a temporary file on a worker thread first); the View decodes on its
  own thread, downscaled to a 2048 px longest side. XeFM's image viewer shows a
  3000x2000 JPEG and zooms correctly.

The prototype runs full screen (immersive; the system bars return on an edge
swipe). Gaps: the IME, gamepad input beyond the D-pad, and the JSON transport's
cost against a binary one.

---

### Recording a demo

`adb shell screenrecord` records physical displays only; the emulator console
(`adb emu screenrecord start --display 1 ...`) reaches the secondary one. The
two run at once and start about 0.5 s apart (the device recorder's start-up),
which is lined up when the clips are stacked with ffmpeg. The 2026-11-29 demo
(gamepad, touch on both screens, the control panel, copy with confirmation,
the image viewer) was made this way from a scripted input sequence.

Seen while recording, and fixed: copying onto shared storage logged
"Transport endpoint is not connected". Android's FUSE mount answers xattr
calls with ENOTCONN; the tag carry-over after a copy read the source's xattr
tags and took that for an error (now "no tags", as ENOTSUP is), and
`shutil.copystat` re-raises it (metadata after a finished copy is now
best-effort, `file_operations.copy_metadata`).

The demo also showed the control panel's keyboard (then a page of its own): a
Rename brought it up by itself, the name was typed on it, and Enter returned
the panel to the page it was on.

## 7. Next steps

1. ~~XeFM's control panel~~ — done: `CONTROL_PANEL` (`'auto'` = touch +
   `multi_window`) opens it through `create_window()`; see
   [CONTROL_PANEL_IMPLEMENTATION.md](CONTROL_PANEL_IMPLEMENTATION.md). On the
   emulator it lands on the bottom screen and drives the panes by tap and
   swipe.
2. ~~`--backend android`, the `sys.platform` audit, storage permissions~~ —
   done.
3. ~~Images~~, ~~gamepad position/meaning layers~~, ~~XeFM bindings for the
   named positions~~ — done: `keymaps/gamepad.py`, added to every preset,
   with `GAMEPAD_MODIFIERS` and `GAMEPAD_LAYOUT` (§4). The mapping is still
   tentative until a real controller has been used with it (step 8).
4. ~~Terminal~~ — done: the control panel's Terminal button opens a session
   tab running mksh; the bottom screen turns into the keyboard by itself, and
   `top`, Ctrl-C and the tab title following the foreground program all work.
   SELECT goes back to the panes (and to the session again).
5. ~~SFTP / SSH~~ — done: an `ssh://` pane lists, and copies into, a server;
   `ssh host` works in the terminal. Unchanged XeFM; the ssh binary is the
   app's.
6. ~~Top screen and control panel~~ — done: the menu bar, log and tab strip
   move to the panel (the log on the Activity tab of the main window; the
   tabs were the panel's top row until they went back over the panes, where
   L1 / R1 step through them), the status line says where you are; one
   layout for every screen - the menu bar over the keyboard, an agent's question in the
   keyboard's place - with SSH on the Tools menu; Back; L1 / R1 taps;
   one-screen folding (now the keyboard alone, behind a button at the menu
   bar's right end) and the physical-keyboard hide; pressed feedback. See
   CONTROL_PANEL_IMPLEMENTATION.md.
7. ~~Android integration~~ — done: other apps (open / edit), clipboard,
   notifications, the system IME, a foreground service for jobs, shared SSH
   connections, arm64-v8a + x86_64 builds (`stage_native.sh`), the notices
   list (`android_app/THIRD_PARTY_NOTICES.md`).
8. Real devices (Thor / Pocket Duo): startup, key-to-photon, the gamepad's
   real layout and the triggers that report only an axis (the emulator cannot
   send them), the screens' real configuration.
9. Before a release: ~~translations~~, ~~the PuiKit floor~~ (1.38.0),
   ~~where the app project lives~~ (`android_app/`, beside `macos_app/` and
   `windows_app/`), ~~an in-app licenses page~~ (About's **Third-party
   notices**: `build.sh` generates `xefm/THIRD_PARTY_NOTICES.txt` with
   `tools/generate_third_party_notices.py` from Chaquopy's pip output and
   `tools/licenses/android/`; HELP_MENU_IMPLEMENTATION.md), signing (the
   build side is done: `build.sh bundle`, `keystore.properties`; the key is
   to make), ~~an app icon~~, Google Play review (all-files access;
   extensions) - see [ANDROID_PLAY_RELEASE_SYSTEM.md](ANDROID_PLAY_RELEASE_SYSTEM.md).
   The launcher icon is the desktop one (`tools/make_icons.py` writes
   `res/mipmap-*/ic_launcher.png`); an adaptive icon would fill a masking
   launcher's shape instead of sitting small inside it.

## Open questions

- Binary op format vs JSON, after measuring JSON on a device.
- AI agents: set aside (2026-11-30). Codex's static musl build runs on
  Android from `adb shell`, but an app with targetSdk >= 29 cannot execute a
  file it wrote (SELinux denies `app_data_file` execute, `linker64` included),
  so an agent CLI must ship in the APK: Codex alone is ~127 MB compressed per
  ABI and updates weekly. Running the agent on an SSH host instead needs the
  user to open SSH on their Mac, too high a bar for now.
