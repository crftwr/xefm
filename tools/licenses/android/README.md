# License texts for the Android app's runtime

What XeFM Pocket's APK carries besides the Python packages (whose own
`.dist-info` license files the notices generator reads) and the components
already covered elsewhere in `tools/licenses/`. `android_app/build.sh` passes
each to `tools/generate_third_party_notices.py`; the list of what the app
bundles is `android_app/THIRD_PARTY_NOTICES.md`.

| File | Component | Source |
|---|---|---|
| `chaquopy-LICENSE.txt` | Chaquopy runtime | github.com/chaquo/chaquopy `LICENSE.txt` |
| `kotlin-LICENSE.txt` | Kotlin standard library | github.com/JetBrains/kotlin `license/LICENSE.txt` |
| `openssl-LICENSE.txt` | OpenSSL 3 (`libssl`, `libcrypto`, in Chaquopy's Python) | github.com/openssl/openssl `LICENSE.txt` |
| `libffi-LICENSE.txt` | libffi (in Python's `_ctypes`) | github.com/libffi/libffi `LICENSE` |
| `xz-COPYING.txt` | liblzma (in Python's `_lzma`) | github.com/tukaani-project/xz `COPYING` |
| `bzip2-LICENSE.txt` | libbzip2 (in Python's `_bz2`) | sourceware.org/git/bzip2.git `LICENSE` |
| `sqlite-NOTICE.txt` | SQLite (in Python's `sqlite3`) | public domain, sqlite.org/copyright.html |

Fetched 2026-11-30. Replace a file when its component changes license.
