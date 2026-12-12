"""Fetch puikit-shaderc, the shader compiler library, for a build to use.

The Windows package carries the graph background scenes precompiled as
Direct3D's HLSL (``windows_app/build.ps1``'s Step 4d, through
``tools/fetch_shader_bundle.py``). Compiling them takes glslang and
SPIRV-Cross, which a Windows machine does not have; puikit-shaderc is the two
as one library, which ``puikit.shaderc`` loads from ``puikit/_bin/`` or from
the system's library path. The build puts it in a cache folder and puts that
folder on ``PATH`` for the compile alone: it is never shipped, since the
package draws from the bundle and compiles nothing.

The library is puikit-shaderc from crftwr/puikit-bin-deps' GitHub Release,
pinned by tag and SHA-256 per asset - the same pins as PuiKit's own
``scripts/fetch_shaderc.py``, which is not part of the wheel the build uses.
Its target is the machine's, not the package's: an arm64 package built by an
x64 Python compiles with the x64 library, and the bundle is the same.

    python tools/fetch_shaderc.py --dest <cache>/shaderc
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import sys
import sysconfig
import tempfile
import urllib.request
import zipfile

#: puikit-bin-deps' release. Moving it means new hashes in PINS, copied from
#: PuiKit's scripts/fetch_shaderc.py (its ABI must be the one the PuiKit that
#: ships speaks: puikit/shaderc/_lib.py's ABI).
TAG = "puikit-shaderc-vulkan-sdk-1.4.363.0-1"
URL = "https://github.com/crftwr/puikit-bin-deps/releases/download/{tag}/{tag}-{target}.zip"

#: target -> SHA-256 of ``<TAG>-<target>.zip``.
PINS = {
    "macos-universal": "f3757efd2a2a5a8c57bdd7cd535b9700524da61085846dcdb703225fb8e43d4f",
    "windows-x64": "249caba8a5ac1475d7856365117199d251582005df67c0149af5b1b335511b5b",
    "windows-arm64": "7731162717c114fe0819edf7a3ab8425df147b7225148a89c6e79b862794c7e4",
}


def host_target() -> "str | None":
    """The asset this Python can load: by its own platform, not the machine's
    (an x64 Python under emulation on arm64 loads the x64 library)."""
    if sys.platform == "darwin":
        return "macos-universal"
    if sys.platform == "win32":
        return {"win-amd64": "windows-x64", "win-arm64": "windows-arm64"}.get(
            sysconfig.get_platform())
    return None


def library_name(target: str) -> str:
    return "libpuikit-shaderc.dylib" if target.startswith("macos") else "puikit-shaderc.dll"


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(target: str, cache: str) -> str:
    """The asset in ``cache``, downloaded if absent or not matching its pin."""
    expected = PINS[target]
    os.makedirs(cache, exist_ok=True)
    path = os.path.join(cache, f"{TAG}-{target}.zip")
    if os.path.exists(path) and sha256(path) != expected:
        print(f"cached {os.path.basename(path)} has the wrong hash; downloading again")
        os.remove(path)
    if not os.path.exists(path):
        url = URL.format(tag=TAG, target=target)
        print(f"fetching {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "fetch-shaderc"})
        tmp = path + ".part"
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as out:
            while chunk := resp.read(1 << 20):
                out.write(chunk)
        got = sha256(tmp)
        if got != expected:
            os.remove(tmp)
            raise SystemExit(f"{url}: SHA-256 {got}, pinned {expected}")
        os.replace(tmp, path)
    return path


def fetch(dest: str, target: "str | None" = None) -> str:
    """Put the pinned library for ``target`` (this Python's, by default) in
    ``dest``; return its path. Downloads are kept in ``dest`` too."""
    target = target or host_target()
    if target is None:
        raise SystemExit("No prebuilt puikit-shaderc for this platform: install glslang "
                         "and spirv-cross instead.")
    zpath = download(target, dest)
    name = library_name(target)
    out = os.path.join(dest, name)
    with zipfile.ZipFile(zpath) as zf:
        payload = zf.read(f"{TAG}-{target}/{name}")
    if not (os.path.exists(out) and _same(out, payload)):
        with open(out + ".new", "wb") as f:
            f.write(payload)
        os.replace(out + ".new", out)
    return out


def _same(path: str, payload: bytes) -> bool:
    with open(path, "rb") as f:
        return f.read() == payload


def check(path: str) -> None:
    """Load the library and ask it for its ABI, as puikit.shaderc does."""
    try:
        ctypes.CDLL(path).pks_abi
    except (OSError, AttributeError) as exc:
        raise SystemExit(f"{path} does not load: {exc}")


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dest", default=os.path.join(tempfile.gettempdir(), "xefm-shaderc"),
                    help="the folder to put the library (and its download) in")
    args = ap.parse_args(argv)
    out = fetch(args.dest)
    check(out)
    print(f"installed {out} (loads)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
