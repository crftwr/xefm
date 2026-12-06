# XeFM Pocket — what the app bundles, and under which licenses

The Android app ships more than XeFM's Python: a Python runtime, native
programs built here, fonts and the Python packages XeFM uses. This lists each,
with its license and where its license text comes from, so a release can carry
the notices. None is GPL (CLAUDE.md, "New dependencies").

Check this list against the APK before a release: a new dependency, or a
version that changed its license, has to be added here - and to `build.sh`'s
`NOTICES_EXTRAS` unless it is a Python package (those are read from Chaquopy's
pip output). `build.sh` turns them into `xefm/THIRD_PARTY_NOTICES.txt`, the
full license texts, which the About box links to; license texts kept here for
the runtime are in `tools/licenses/android/`.

| Component | Version | License | License text |
|---|---|---|---|
| XeFM | this repository | MIT | `LICENSE` |
| PuiKit | the release XeFM requires | MIT | PuiKit's `LICENSE` |
| CPython (via Chaquopy) | 3.13 | PSF-2.0 | the Python distribution's `LICENSE` |
| Chaquopy runtime | 17.2 | MIT | `tools/licenses/android/chaquopy-LICENSE.txt` |
| Kotlin standard library | 2.4 | Apache-2.0 | `tools/licenses/android/kotlin-LICENSE.txt` |
| AndroidX Window (with Core, Annotation, Collection, Lifecycle) and kotlinx.coroutines | window 1.3.0, coroutines 1.7.3 | Apache-2.0 | `tools/licenses/android/androidx-LICENSE.txt` |
| OpenSSL (`libssl`, `libcrypto`), in Chaquopy's Python | 3.x | Apache-2.0 | `tools/licenses/android/openssl-LICENSE.txt` |
| libffi, in Python's `_ctypes` | Chaquopy's | MIT | `tools/licenses/android/libffi-LICENSE.txt` |
| liblzma (XZ Utils), in Python's `_lzma` | Chaquopy's | 0BSD | `tools/licenses/android/xz-COPYING.txt` |
| libbzip2, in Python's `_bz2` | Chaquopy's | bzip2 License | `tools/licenses/android/bzip2-LICENSE.txt` |
| SQLite, in Python's `sqlite3` | Chaquopy's | public domain | `tools/licenses/android/sqlite-NOTICE.txt` |
| libghostty-vt | 1.0.1 (`build_libghostty.sh`) | MIT | `tools/licenses/libghostty/` (with simdutf, Highway, Wuffs, which it includes statically) |
| OpenSSH: `ssh`, `ssh-keygen`, `sftp` | 10.6p2 (`build_openssh.sh`, `openssh-android.patch`) | BSD-style (several authors) | the source's `LICENCE` |
| micro (the text editor) | 2.0.15 (`build_micro.sh`) | MIT | the source's `LICENSE` |
| micro's Go dependencies, linked into it | as pinned by micro's `go.sum` | MIT, Apache-2.0 (tcell, encoding, yaml.v2), BSD-3-Clause (golang.org/x/*), MPL-2.0 (gopher-luar) | each module's `LICENSE` |
| Go runtime and standard library, linked into micro | 1.27.4 | BSD-3-Clause | the Go distribution's `LICENSE` |
| libarchive | 3.8.9 (an xefm-bin-deps release asset, `stage_native.sh`) | BSD-2-Clause | the asset's `licenses/` |
| zlib, libbzip2, liblzma, Zstandard, linked into libarchive | as pinned by xefm-bin-deps' `sources.json` | zlib, bzip2 License, 0BSD, BSD-3-Clause (zstd is BSD/GPLv2 dual-licensed; it is used under BSD) | the asset's `licenses/` |
| Material Icons (round), the control panel's icons | as fetched by `tools/fetch_control_panel_icons.py` | Apache-2.0 | `xefm/assets/control_panel/LICENSE.txt` |
| Noto Sans / Noto Sans Mono / Noto Sans CJK | as in PuiKit's `fonts/` | SIL OFL 1.1 | PuiKit's font licenses |
| pygments | 2.x | BSD-2-Clause | its distribution |
| watchdog | 7.1.1 | Apache-2.0 | its distribution |
| Pillow | Chaquopy's wheel | MIT-CMU (HPND) | its distribution |
| libarchive-c | 5.x | CC0-1.0 | its distribution |
| pymigemo | 0.0.1 | BSD | its distribution |
| doc-files | ≥ 0.2.0 | MIT | its distribution |
| similar-files | ≥ 0.6.0 | MIT | its distribution |

Notes:

- OpenSSH is built without OpenSSL and without zlib, so neither is bundled.
- libarchive is built without a crypto or XML library; its compression
  libraries are its own static copies, separate from Python's.
- micro's dependencies, listed with `go list -deps` for GOOS=android: blang/semver,
  creack/pty, dustin/go-humanize, go-errors/errors, kballard/go-shellquote,
  lucasb-eyer/go-colorful, mattn/go-isatty, mattn/go-runewidth,
  micro-editor/json5, micro-editor/terminal, mitchellh/go-homedir,
  rivo/uniseg, sergi/go-diff, yuin/gopher-lua, zyedidia/clipper,
  zyedidia/glob (MIT); micro-editor/tcell, gdamore/encoding, gopkg.in/yaml.v2
  (Apache-2.0); golang.org/x/sys, x/term, x/text (BSD-3-Clause);
  layeh.com/gopher-luar (MPL-2.0, unmodified: its source is the module's).
- The test server (`sshd`, `sshd-session`, `sshd-auth`, `sftp-server`) is
  never put into the app; `run_test_sshd.sh` pushes it to the emulator only.
- The fonts' licenses require the license text to travel with them; the
  others require the copyright notice and license in the documentation or the
  app. An in-app "Licenses" page (or a file in the APK's assets) is the place;
  that is a release task, not done yet.
