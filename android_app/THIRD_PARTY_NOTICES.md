# XeFM Pocket — what the app bundles, and under which licenses

The Android app ships more than XeFM's Python: a Python runtime, native
programs built here, fonts and the Python packages XeFM uses. This lists each,
with its license and where its license text comes from, so a release can carry
the notices. None is GPL (CLAUDE.md, "New dependencies").

Check this list against the APK before a release: a new dependency, or a
version that changed its license, has to be added here.

| Component | Version | License | License text |
|---|---|---|---|
| XeFM | this repository | MIT | `LICENSE` |
| PuiKit | the release XeFM requires | MIT | PuiKit's `LICENSE` |
| CPython (via Chaquopy) | 3.13 | PSF-2.0 | the Python distribution's `LICENSE` |
| Chaquopy runtime | 17.2 | MIT | chaquo.com/chaquopy/license |
| Kotlin standard library | 2.4 | Apache-2.0 | kotlinlang.org |
| libghostty-vt | 1.0.1 (`build_libghostty.sh`) | MIT | `tools/licenses/libghostty/` (with simdutf, Highway, Wuffs, which it includes statically) |
| OpenSSH: `ssh`, `ssh-keygen`, `sftp` | 10.6p2 (`build_openssh.sh`, `openssh-android.patch`) | BSD-style (several authors) | the source's `LICENCE` |
| Material Icons (round), the control panel's icons | as fetched by `tools/fetch_control_panel_icons.py` | Apache-2.0 | `xefm/assets/control_panel/LICENSE.txt` |
| Noto Sans / Noto Sans Mono / Noto Sans CJK | as in PuiKit's `fonts/` | SIL OFL 1.1 | PuiKit's font licenses |
| pygments | 2.x | BSD-2-Clause | its distribution |
| watchdog | 7.1.1 | Apache-2.0 | its distribution |
| Pillow | Chaquopy's wheel | MIT-CMU (HPND) | its distribution |
| libarchive-c | 5.x | CC0-1.0 | its distribution (libarchive itself is not bundled) |
| pymigemo | 0.0.1 | BSD | its distribution |
| doc-files | ≥ 0.2.0 | MIT | its distribution |
| similar-files | ≥ 0.6.0 | MIT | its distribution |

Notes:

- OpenSSH is built without OpenSSL and without zlib, so neither is bundled.
- The test server (`sshd`, `sshd-session`, `sshd-auth`, `sftp-server`) is
  never put into the app; `run_test_sshd.sh` pushes it to the emulator only.
- The fonts' licenses require the license text to travel with them; the
  others require the copyright notice and license in the documentation or the
  app. An in-app "Licenses" page (or a file in the APK's assets) is the place;
  that is a release task, not done yet.
