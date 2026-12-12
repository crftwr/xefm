# Windows Application Bundle — Build System

This document describes the `windows_app/` build system that packages XeFM into a
self-contained Windows application folder (`XeFM.exe` + embedded CPython + all
dependencies), the direct counterpart of the macOS `macos_app/` bundle.

It is the design-and-implementation reference; the source of truth is the code
under `windows_app/`.

---

## Goals

- A double-clickable `XeFM.exe` that launches XeFM in the native **Windows GUI
  backend** (PuiKit's Direct2D/DirectWrite renderer), with no console window.
- **Self-contained**: no dependency on a system Python, on the developer's
  `.venv`, or on any pip-installed package on the target machine.
- **Hand-rolled and transparent**, mirroring the macOS approach — no PyInstaller
  / cx_Freeze magic. Every file that lands in the bundle is put there by an
  explicit, readable step.
- **Two architectures, x64 and arm64**, each a native bundle, both buildable
  from one machine of either kind (see [Architectures](#architectures)).
- **Free-threaded CPython** (GIL off), like the macOS app (see
  [The free-threaded runtime](#the-free-threaded-runtime)).

## Why this mirrors macOS so closely

The macOS bundle embeds a framework Python (`PythonT.framework`, free-threaded) and drives it from a small Obj-C
launcher (`macos_app/src/{main.m,XeFMAppDelegate.m}`) that:

1. initializes CPython with `PyConfig` (Python home = the embedded runtime),
2. points `sys.path` at the bundled XeFM source, PuiKit, and third-party packages,
3. sets `sys.argv = ["XeFM", "--backend", "gui"]`, and
4. imports the `xefm` module and calls `xefm.app.main()`.

The Windows launcher (`windows_app/src/launcher.c`) does the **same four things**
against the CPython **embeddable** distribution. Crucially, there is **nothing to
compile in XeFM or PuiKit**: PuiKit's Windows backend
(`puikit/backends/windows_backend.py`, `_win32_native.py`) is pure Python built
on `ctypes` + `numpy`, exactly as the macOS backend is pure PyObjC. The only
native code we build is the ~200-line launcher stub itself.

---

## Bundle layout

The build produces `windows_app/build/XeFM/` (x64) or
`windows_app/build/arm64/XeFM/` (arm64), a self-contained folder (this whole
folder is what gets zipped for distribution):

```
XeFM/                              <- bundle root = the .exe's directory (5 entries)
├── XeFM.exe                       compiled C launcher (this repo); static CRT, no DLL deps
├── LICENSE                       XeFM's own license
├── THIRD_PARTY_NOTICES.txt       aggregated license text for bundled components
├── runtime/                      the entire embedded CPython, kept out of the root
│   ├── python3XXt.dll            free-threaded CPython (delay-loaded by XeFM.exe)
│   ├── python3t.dll              stable-ABI forwarder
│   ├── python3XX.zip             zipped standard library (no "t" in its name)
│   ├── vcruntime140.dll, vcruntime140_1.dll   the CRT python3XXt.dll needs
│   ├── _ctypes.pyd, _ssl.pyd, ...             stdlib C extensions
│   ├── libffi-8.dll, libssl-3.dll, ...        their support DLLs
│   ├── python.exe, pythonw.exe                (usable standalone for debugging)
│   └── LICENSE.txt               embedded CPython's PSF license
├── app/                          XeFM's own code (mirror of macOS Resources/)
│   ├── xefm/app.py                    entry script (imported as the `xefm` module)
│   ├── xefm/_bin/archive.dll     libarchive, for .7z .rar .iso .cab .cpio .rpm
│   ├── xefm/assets/shaders/bundle.zip   the graph background scenes' shaders, as HLSL
│   ├── src/                      xefm_* business-logic modules
│   └── puikit/                   PuiKit toolkit (copied from the sibling repo)
│       └── _bin/ghostty-vt.dll   libghostty-vt, for XeFM's terminal
└── Lib/
    └── site-packages/            third-party deps: numpy, pygments, boto3, watchdog, ...
```

The app icon is compiled **into** `XeFM.exe` as a resource (`XeFM.rc`) and the
window icon loads from there, so no loose `XeFM.ico` ships in the bundle.

### Path resolution at runtime

The launcher computes `<root>` from `GetModuleFileNameW` (the directory
containing `XeFM.exe`) and configures CPython **explicitly** — it does *not* rely
on a `python3XX._pth` file — so the layout is unambiguous:

- `PyConfig.home = <root>`
- `PyConfig.module_search_paths` (with `module_search_paths_set = 1`):
  1. `<root>\runtime\python3XX.zip`  — standard library
  2. `<root>\runtime`                — stdlib C extensions (`*.pyd`) and their DLLs
  3. `<root>\Lib\site-packages`      — third-party deps
  4. `<root>\app`                    — the `xefm` package and `puikit`
- `PyConfig.site_import = 0`, `user_site_directory = 0` — fully deterministic
  path; no `site.py` global-path guessing, no user site-packages leaking in
  (the equivalent of the macOS bundle's `sitecustomize.py`).
- `PyConfig.write_bytecode = 0` — the install dir may be read-only
  (e.g. `Program Files`); the standard library and app code are pre-compiled at
  build time instead.

`sys.argv` is set to `["XeFM", "--backend", "gui"]` (via `PyConfig.argv` with
`parse_argv = 0`) so `xefm.app.main()`'s argparse selects the Windows GUI backend —
`create_backend("gui")` maps to `WindowsBackend` on `sys.platform == "win32"`.

---

## The launcher (`src/launcher.c`)

- **GUI subsystem** (`/SUBSYSTEM:WINDOWS`, `wWinMain` entry): no console window.
  Because there is no terminal, any failure *before* the UI is up is surfaced via
  `MessageBoxW`, not stderr:
  - CPython init failures are reported from the `PyStatus` error message in C.
  - Failures *after* init (import errors, exceptions from `xefm.app.main()`) are caught
    by a small Python bootstrap that formats the traceback and shows it in a
    message box (and writes `XeFM-error.log` next to the exe).
- **No import library shipped**: `Python.h` auto-links `python3XXt.lib` via
  `#pragma comment(lib, ...)`; the build only has to supply `/I<include>` and
  `/LIBPATH:<libs>` from a full CPython install of the target architecture (the
  venv's `sys.base_prefix`, or python.org's package when cross-compiling).
- **`/DPy_GIL_DISABLED=1`** on the compile line. On Windows one `pyconfig.h`
  serves the GIL and free-threaded builds alike, so nothing defines it for an
  embedder: without it the launcher would link `python3XX.lib`, assume the GIL
  build's object layout, and look for a `python3XX.dll` the runtime does not
  have. `launcher.c` derives the DLL's `t` suffix from the same macro.
- **Static CRT + delay-loaded interpreter** so the whole runtime can live in
  `runtime\` (see layout) with nothing beside the exe. `XeFM.exe` is built `/MT`
  (its only load-time deps are `kernel32`/`user32`), and `python3XXt.dll` is
  delay-loaded (`/DELAYLOAD:python3XXt.dll` + `delayimp.lib`). At startup, before
  the first Python call, the launcher `SetDefaultDllDirectories` +
  `AddDllDirectory(<root>\runtime)` and pre-loads `python3XXt.dll` by full path
  (turning a missing runtime into a clear message box instead of a delay-load
  crash); CPython's extension loader then resolves each `.pyd`'s sibling DLLs
  from `runtime\` via `LOAD_WITH_ALTERED_SEARCH_PATH`.
- **Manifest** (`resources/XeFM.manifest`): mirrors CPython 3.14's own
  `python.exe` manifest — `asInvoker`, the Vista→Win11 `supportedOS` GUIDs,
  `longPathAware`, and Common-Controls v6, plus **Per-Monitor-V2 `dpiAware`/
  `dpiAwareness`**. The WindowsBackend has a real DPI-scaling path (font sizes
  and the base unit scale by the monitor's `GetDpiForWindow`; `WM_DPICHANGED`
  rescales live), so declaring awareness lets text render at the display's true
  pixel density instead of being bitmap-stretched. The backend also calls
  `SetProcessDpiAwarenessContext` at startup, so plain `python -m xefm --backend
  gui` is DPI-aware too and the two still render **identically**; the manifest
  just fixes it at process start for the bundle.

---

## The embedded runtime — CPython "embeddable" package

`build.ps1` downloads python.org's free-threaded embeddable package for the
target architecture **at the exact version of the developer's `.venv`** and
extracts it into `runtime\`. The URL and its SHA-256 come from python.org's
`index-windows.json` — the index Python's install manager reads — rather than
from a spelled-out file name, which changed between 3.14 (`-embed-amd64.zip`)
and 3.15 (`-embeddable-amd64.zip`); package ids there are
`pythonembed-X.Yt-64` and `pythonembed-X.Yt-arm64`. A cached zip is re-hashed on
every build. This is the minimal, redistributable CPython: the DLL,
the zipped stdlib, and the stdlib C-extension `.pyd`s + their support DLLs
(`libffi`, `libssl`/`libcrypto`, etc.). `ctypes` (which the whole Windows backend
rides on) and its `libffi-8.dll` are included.

**Version lock:** compiled wheels (notably `numpy` and Pillow) are built for one
Python ABI (`cp3XXt`). The embeddable must be the same `X.Y` and the same
free-threaded build, so `build.ps1` derives the download version from the venv
interpreter and refuses a venv that is not free-threaded.

### The free-threaded runtime

The app ships CPython's free-threaded build, as the macOS app does, so XeFM's
worker threads (directory reads, copies, searches) run in parallel. What that
takes on Windows:

- **A free-threaded `.venv`.** `make venv` picks it (`py -X.Yt`); `build.ps1`
  stops with `py install X.Yt` instructions when the venv has the GIL.
- **The `t` names.** `python3XXt.dll`, `python3XXt.lib`, `python3t.dll`; the
  stdlib zip stays `python3XX.zip`.
- **`Py_GIL_DISABLED`** defined for the launcher (see above).
- **`cp3XXt` wheels.** Every compiled dependency must publish them. The
  collector asks pip for that ABI when it fetches wheels for another
  architecture, and the venv's own are free-threaded already.

A free-threaded interpreter turns the GIL back on when it imports an extension
module that does not declare free-threading support. About shows which happened
(`Python 3.15.2 x64 (free-threaded, GIL off)` vs `free-threaded build, GIL on`).

---

## Architectures

`build.ps1 -Arch x64` (the default) and `-Arch arm64` build separate bundles,
under `build\XeFM` and `build\arm64\XeFM`. Neither is emulated: the arm64
bundle's launcher, interpreter, numpy, Pillow and libarchive are all ARM64 code.

The `.venv` need not match the target. When it does not (`sysconfig.get_platform()`
— not `platform.machine()`, which says ARM64 inside an emulated x64 Python), the
build **cross-compiles**:

| What | Native | Cross |
|---|---|---|
| Headers + `python3XXt.lib` | venv's `sys.base_prefix` | python.org's full package for the target (`pythoncore-X.Yt-64` / `-arm64`), unpacked under `.cache\` |
| Compiler | `VsDevCmd -arch=<target>` | same; ARM64-hosted tools when the host is ARM64 and has them |
| Dependencies | copied from the venv | the venv's exact versions, installed from `cp3XXt` wheels for `win_amd64` / `win_arm64` |
| libarchive codec check | loads the DLL | finds the codec literals in the binary |

The venv decides *what* ships and at which versions either way; cross-compiling
only changes where the files come from. Environment markers are still read on
the build machine, which is why `requirements.txt` gates a binary dependency on
every architecture it has wheels for.


**Coverage note:** the 3.14 embeddable ships a broad stdlib C-extension set —
including `_ctypes.pyd` + `libffi-8.dll` (which the whole Windows backend rides
on), `_ssl`/`_hashlib` + `libssl`/`libcrypto`, and `_sqlite3.pyd` + `sqlite3.dll`.
It omits `_tkinter` (and Tcl/Tk); XeFM/PuiKit don't use it, so that's fine. If a
future dependency needs a module the embeddable leaves out, copy its `.pyd`
(+ any support DLL) from a full CPython install of the same version into the
bundle root.

---

## Dependency collection + license notices (shared with macOS)

The Windows build reuses the **shared, platform-agnostic** scripts rather than
maintaining Windows-specific copies:

- **`tools/collect_dependencies.py`** (platform-agnostic — its one PyObjC check
  self-skips off `darwin`; shared with `macos_app/build.sh`). It resolves the
  *runtime dependency closure* of `requirements.txt` from installed package
  metadata (not a blanket `site-packages` copy), honouring environment markers
  so `comtypes; sys_platform=="win32"` is collected and `pyobjc; darwin`
  is not. With `--target-platform` (a cross build) it installs those versions'
  wheels for the target instead of copying. `build.ps1` passes **`--include-deps-of puikit`** so PuiKit's own
  runtime deps — notably **`numpy`**, which the win32 Direct2D backend imports —
  are collected *without* copying PuiKit itself (its source is copied into
  `app\puikit` separately). Each distribution is copied file-for-file from its
  `RECORD`, so its `.dist-info` (and bundled license text) travels along; `numpy`
  brings its own `numpy.libs\` DLLs, registered via `os.add_dll_directory`.
- **`tools/generate_third_party_notices.py`** then aggregates a
  `THIRD_PARTY_NOTICES.txt` at the bundle root from every bundled distribution's
  `.dist-info` license text, plus three `--extra` non-distribution components:
  the embedded CPython (its `LICENSE.txt`), PuiKit (`MIT`), and the bundled Noto
  fonts (`SIL OFL 1.1`). It runs in strict mode — the build **fails** if any
  bundled distribution has no discoverable license, so an incomplete notice can
  never ship. This mirrors `macos_app/build.sh` exactly.

---

## The build script (`build.ps1`)

PowerShell orchestrator (invoked from the `Makefile` `windows-app` target or
directly). Steps:

1. **Locate the venv** (`.venv\Scripts\python.exe`); derive Python version,
   platform and build (it must be free-threaded), whether this is a cross build,
   and where `include/` + `libs/` come from.
2. **Locate the toolchain** — `cl.exe` + `rc.exe` for the target architecture.
   If no compiler for it is on `PATH`, find Visual Studio via `vswhere` and import
   `VsDevCmd.bat`'s environment. If neither MSVC nor the Windows SDK is present,
   fail with install instructions (`make windows-toolchain` installs both
   compilers; this is the Windows analog of the macOS build's Xcode Command Line
   Tools requirement).
3. **Fetch + extract** the matching free-threaded embeddable CPython into
   `<root>\runtime` (cached under `windows_app/.cache/`, verified by SHA-256).
4. **Assemble app code**: copy `xefm/` (as `app/xefm/`), the resolved `puikit/` package,
   and `LICENSE` into `app/`; `compileall` them.
4b. **Fetch libarchive** into `app\xefm\_bin\archive.dll` — see below.
5. **Collect dependencies** into `Lib\site-packages` via the shared
   `tools/collect_dependencies.py` (`--include-deps-of puikit`, plus
   `--target-platform` when cross-compiling), then
   **generate `THIRD_PARTY_NOTICES.txt`** at the bundle root via
   `tools/generate_third_party_notices.py`. See the section above.
6. **Generate resources**: `version_generated.h` (from `$VERSION` / xefm/__init__.py's
   `__version__`) and `XeFM.ico` (via `make_icon.py`); compile `XeFM.rc` → `XeFM.res`.
7. **Compile** `launcher.c` + `XeFM.res` → `XeFM.exe` (GUI subsystem).
8. **(optional)** `-Zip` → `build\XeFM-<version>-win-x64.zip` (or `-win-arm64`)
   for distribution.

### Step 4b: the bundled libarchive

XeFM reads `.7z`, `.rar`, `.iso`, `.cab`, `.cpio` and `.rpm` through libarchive,
via the pure-ctypes `libarchive-c` binding that Step 5 collects. That binding
carries no binary of its own: on macOS and Linux it finds a system library, and
Windows has none, so the bundle must carry one.

The DLL comes from a **release asset** of
[crftwr/xefm-bin-deps](https://github.com/crftwr/xefm-bin-deps), not from this
repository. It statically links zlib, bzip2, liblzma and libzstd, four libraries
with vulnerability cycles of their own; keeping them in a separate repository
means a CVE in any of them is answered by re-releasing there rather than by
cutting an XeFM release.

It is pinned by **release tag and SHA-256**, never "latest" — a Store submission
has to be reproducible, and a pin that moves when nobody is looking is not a pin.
There is one pin per architecture (`$LibarchivePins`, the
`libarchive-<version>-windows-x64` and `-arm64` assets); bumping one means
editing its tag and hash together.

It lands **inside the copied package**, at `app\xefm\_bin\archive.dll`, rather
than beside the exe. `xefm/archive_libarchive.py` finds it relative to its own
`__file__`, so it needs no knowledge of the bundle layout and the same lookup
would work from a wheel. The launcher is not involved.

The step then **loads the DLL and checks its codec list**, and fails the build if
`zlib`, `liblzma`, `bz2lib` or `libzstd` is missing. A cross build cannot load a
DLL of the other architecture, so it looks for the literals
`archive_version_details()` assembles its answer from instead. That check is not
belt-and-braces: XeFM's capability probe answers a missing codec by not offering
the format, so a truncated download or a wrongly configured library would
otherwise ship as a perfectly working XeFM with `.7z` quietly absent. The
licenses shipped in the asset are fed to Step 5b as `--extra` entries, since
none of those components has a `.dist-info` for the scanner to find.

### Step 4c: the bundled libghostty-vt

XeFM's terminal (discussion #900) is PuiKit's `TerminalView`, which runs on
libghostty-vt. `puikit._ghostty` looks for the library at `_bin\` inside the
puikit package, then on the system's library path, and nowhere else (no
per-user location, no environment variable). So the bundle puts it at `app\puikit\_bin\ghostty-vt.dll`;
without it the app has no terminal of its own, and the subshell and terminal
programs do not start there.

`tools/fetch_libghostty.py` does the work for both desktop builds. It takes the
DLL from Ghostty's **official release** (release.files.ghostty.org, the
`*-windows-gnu.zip` for each architecture), pinned by version and SHA-256 in its
`PINS` table, and caches the zip under `.cache\libghostty\`. A cached zip is
checked as strictly as a fresh one. When the host can load the DLL (same
architecture), it does, and looks up the calls PuiKit binds, so a truncated
download fails the build. A cross build cannot load it and says so. The DLL
imports only system DLLs and the UCRT, so it needs no redistributable.

The release zip carries Ghostty's MIT `LICENSE` but does not name what is
compiled into the library (simdutf, Wuffs). Those license texts are kept in
`tools/licenses/libghostty/` (its README says how they were found) and reach
Step 5b through `fetch_libghostty.py --print-notices`.

The version is PuiKit's to choose: `LIBGHOSTTY_VERSION` in `puikit/_ghostty.py`
is the release its binding is written for, and PuiKit refuses at load a library
that breaks upstream's compatibility promise for it (another major version, or
an older one). The tool reads that line from the PuiKit being bundled, without
importing it, and stops the build when it differs from its own `VERSION`. So a
PuiKit moved to a new release cannot ship with the old library. Bumping means
`VERSION` and new hashes in `PINS`, and looking at what is compiled in again.
After loading the DLL, the tool also checks that it reports exactly `VERSION`.

Linux needs none of this: XeFM runs in terminal mode there, and the terminal it
was started in runs the subshell.

### Step 4c2: the bundled puikit-resvg

PuiKit decodes SVG images with resvg (`puikit/_resvg.py`, PuiKit 1.56.0):
Direct2D's own SVG support draws no `<text>`, so a README's buttons and badges
would come out as blank shapes, and without the library an SVG shows as its alt
text. `puikit._resvg` looks in the same `_bin\` first, so the bundle puts
`puikit-resvg.dll` beside `ghostty-vt.dll`.

`tools/fetch_resvg.py` takes it from crftwr/puikit-bin-deps' GitHub Release,
pinned by tag and SHA-256 per architecture in `PINS` (the same pins as PuiKit's
`scripts/fetch_resvg.py`, which the wheel does not carry; a test checks they
match when `../puikit` is checked out), cached under `.cache\resvg\`. When the
host can load the DLL it does, and looks up the calls PuiKit makes. The DLL
links its C runtime statically and imports only Windows' own DLLs. The tool
stops the build when the bundled PuiKit has no `_resvg.py` (older than 1.56.0).

Each asset carries the license text of resvg and of every Rust crate linked into
it (all permissive; the asset's `licenses/INDEX.txt` names each one's SPDX
license). The tool joins them into one file in the cache, and
`--print-notices` hands it to Step 5b as one `--extra` entry. Bumping means a
new `TAG` and `PINS`, copied from PuiKit's script once its new release is out,
and a look at the crates the new asset lists.

### Step 4d: the precompiled shaders

Earth, and the background scenes moved after it, are PuiKit render graphs,
compiled from GLSL by glslang and SPIRV-Cross. A Windows machine has neither,
so the package carries the stages precompiled as Direct3D's HLSL
(`xefm/assets/shaders/bundle.zip`; the format is PuiKit's, see
[EARTH_THEME_IMPLEMENTATION.md](EARTH_THEME_IMPLEMENTATION.md#a-render-graph-route-a-earth-first)).
The bundle is never committed. `tools/fetch_shader_bundle.py` takes, in order:

1. `-ShaderBundle <path>` (`make windows-zip SHADER_BUNDLE=<path>`), or
   `-ShaderBundle none` for a development build without one - the scenes then
   need the tools at run time and draw the backdrop without them;
2. the checkout's own bundle, made with `make shader-bundle` where the tools are;
3. one compiled in the build, from this tree (`tools/make_shader_bundle.py
   --targets hlsl`). The compile takes puikit-shaderc, glslang and SPIRV-Cross
   as one DLL from crftwr/puikit-bin-deps: `tools/fetch_shaderc.py` fetches it
   into `.cache\shaders\shaderc\`, pinned by tag and SHA-256 (the same pins
   as PuiKit's `scripts/fetch_shaderc.py`), for this Python's architecture,
   and the compile finds it on `PATH`. It is not shipped: the package compiles
   nothing. Its target is the build machine's, not the package's, and the HLSL
   it writes is the same either way, so an arm64 package built from an x64
   venv takes the x64 DLL. Until 1.20.0 the release made this bundle on macOS
   and attached it to the GitHub Release (`make release-shader-bundle`);
   puikit-shaderc's Windows builds made that step unnecessary.

It checks the bundle against the scenes of the tree just copied, with the
PuiKit being bundled (`background_graph.missing_stages`): another format, or a
stage missing, stops the build - so a bundle made from other code, or with
another PuiKit, cannot ship. A compile that fails also stops it. The bundle that passes is written
with HLSL alone (`shaderc.write_bundle(..., targets=("hlsl",))`), so a
checkout's bundle made for every target does not carry Metal's and GL ES's
sources into the package.

### Usage

```powershell
# from the project root (or windows_app/)
powershell -ExecutionPolicy Bypass -File windows_app\build.ps1
powershell -ExecutionPolicy Bypass -File windows_app\build.ps1 -Version 1.0.0 -Zip
powershell -ExecutionPolicy Bypass -File windows_app\build.ps1 -Arch arm64 -Zip
powershell -ExecutionPolicy Bypass -File windows_app\build.ps1 -Clean

# or via make (not from Git Bash, where it stops); ARCH defaults to this
# machine's architecture, ARCH=x64 or ARCH=arm64 picks one:
make windows-app
make windows-zip ARCH=x64
make clean-windows
```

---

## Build requirements

- **Windows 10/11, x64 or ARM64**, PowerShell 5.1+.
- A **full free-threaded CPython** install backing the `.venv` (provides
  `Python.h` and `python3XXt.lib` under `sys.base_prefix`): `py install X.Yt`,
  then `make venv`. Either architecture builds both bundles.
- **MSVC Build Tools** (or Visual Studio) with the **Windows 10/11 SDK** and the
  compilers for both targets (`VC.Tools.x86.x64` and `VC.Tools.ARM64`):
  `make windows-toolchain` installs exactly those.
- Network access on first build (python.org's index and packages, the
  libarchive asset, and wheels when cross-compiling; cached afterward).

---

## Open items / future work

- **Code signing** — `signtool` pass over `XeFM.exe` (and the zip), gated on a
  cert like the macOS build's optional `CODESIGN_IDENTITY`.
- **Installer** — an Inno Setup / MSIX wrapper around the folder for a Start-menu
  entry and uninstaller (the folder itself is already xcopy-deployable).

## Build gotchas (found live standing this up)

- **`user32.lib`** — the launcher calls `MessageBoxW`; with `WIN32_LEAN_AND_MEAN`
  it isn't auto-linked, so `launcher.c` carries `#pragma comment(lib,"user32.lib")`.
  (`python3XX.lib` and `kernel32` link automatically.)
- **No `--` in the manifest's XML comments.** XML forbids a double-hyphen inside
  a comment, and Windows' SxS manifest parser enforces it strictly (a lenient XML
  parser does not): an offending comment makes the loader report *"side-by-side
  configuration is incorrect / Invalid Xml syntax on line 1"* and the app won't
  start. Validate a manifest without launching the GUI via `CreateActCtx`
  (`ACTCTX_FLAG_RESOURCE_NAME_VALID` + resource id 1 to check the embedded copy).
- **`/MANIFEST:NO`** on the link line so the linker doesn't embed a second
  `RT_MANIFEST` alongside the one from `XeFM.rc`.
- **A real app icon** — `make_icon.py` converts `macos_app/resources/XeFM.icns`
  when Pillow is available, else emits a placeholder; a hand-authored multi-size
  `XeFM.ico` can be dropped into `windows_app/resources/` to override.
