"""Fetch puikit-resvg into an application bundle.

PuiKit decodes SVG images with resvg (``puikit/_resvg.py``): on Windows,
Direct2D's own SVG support draws no ``<text>``, so a README's buttons and
badges would come out blank, and without the library an SVG is shown as its
alt text. The desktop bundles ship the library inside their copy of PuiKit, at
``puikit/_bin/``, where ``puikit._resvg`` looks for it first.

The library is puikit-resvg from crftwr/puikit-bin-deps' GitHub Release,
pinned by tag and SHA-256 per asset - the same pins as PuiKit's own
``scripts/fetch_resvg.py``, which is not part of the wheel the bundles copy:

- ``macos``: ``libpuikit-resvg.dylib``, universal, macOS 14.0+. The app build
  thins and signs it with the rest of the bundle's Mach-O files.
- ``windows-x64`` / ``windows-arm64``: ``puikit-resvg.dll``, which imports only
  Windows' own DLLs (its C runtime is linked statically).

Each asset carries the license texts of resvg and every Rust crate linked into
it, all permissive; :func:`fetch` joins them into one file beside the
download, which ``--print-notices`` names for the bundle's notices.

    python tools/fetch_resvg.py --target macos --dest XeFM.app/.../puikit/_bin
    python tools/fetch_resvg.py --target macos --print-notices
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import importlib.util
import os
import sys
import tempfile
import urllib.request
import zipfile

#: puikit-bin-deps' release. Moving it means new hashes in PINS, copied from
#: PuiKit's scripts/fetch_resvg.py, and a look at the licenses it adds.
TAG = "puikit-resvg-0.51.0-1"
RESVG_VERSION = "0.51.0"
URL = "https://github.com/crftwr/puikit-bin-deps/releases/download/{tag}/{tag}-{target}.zip"

#: target -> (SHA-256 of ``<TAG>-<target>.zip``, the library's file name)
PINS = {
    "macos": ("7503ebd4fa0263640e475d23a7534b19ce8e7590057081235e92d99c450324b4",
              "libpuikit-resvg.dylib"),
    "windows-x64": ("b4cf6f0cc101fee91e84a84a4b02e0bbd02e8ef4ad1ca54a53e5e60a557fc7e6",
                    "puikit-resvg.dll"),
    "windows-arm64": ("906578c903c50e8ffbc91ff260ed0fdca7bd8bd516f5b90218eed0dd4216f7f6",
                      "puikit-resvg.dll"),
}

#: The asset name of each target (the macOS build is universal).
ASSET_TARGET = {"macos": "macos-universal", "windows-x64": "windows-x64",
                "windows-arm64": "windows-arm64"}

NOTICE_NAME = (f"resvg {RESVG_VERSION} and the Rust crates compiled into puikit-resvg "
               "(MIT, Apache-2.0 and other permissive licenses)")


def require_puikit_resvg() -> None:
    """Refuse when the PuiKit this Python would bundle has no ``_resvg`` -
    one older than 1.56.0, which would never look for the library."""
    spec = importlib.util.find_spec("puikit")
    if spec is None or not spec.submodule_search_locations:
        raise SystemExit("PuiKit is not importable here; the bundle copies the installed one.")
    path = os.path.join(list(spec.submodule_search_locations)[0], "_resvg.py")
    if not os.path.exists(path):
        raise SystemExit(f"{path} is missing: this PuiKit predates resvg (1.56.0) "
                         "and would not load the library.")


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def asset_name(target: str) -> str:
    return f"{TAG}-{ASSET_TARGET[target]}.zip"


def download(target: str, cache: str) -> str:
    """The asset in ``cache``, downloaded if absent or not matching its pin."""
    expected = PINS[target][0]
    os.makedirs(cache, exist_ok=True)
    path = os.path.join(cache, asset_name(target))
    if os.path.exists(path) and sha256(path) != expected:
        print(f"cached {os.path.basename(path)} has the wrong hash; downloading again",
              file=sys.stderr)
        os.remove(path)
    if not os.path.exists(path):
        url = URL.format(tag=TAG, target=ASSET_TARGET[target])
        # stderr: --print-notices' stdout is read as the notice line.
        print(f"fetching {url}", file=sys.stderr)
        req = urllib.request.Request(url, headers={"User-Agent": "fetch-resvg"})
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


def notice_path(target: str, cache: str) -> str:
    return os.path.join(cache, f"{TAG}-{ASSET_TARGET[target]}-LICENSES.txt")


def write_notice(zf: zipfile.ZipFile, out: str) -> None:
    """Every license text in the asset's licenses/, joined: the index first,
    then each crate's files under a heading."""
    names = sorted(n for n in zf.namelist() if "/licenses/" in n and not n.endswith("/"))
    index = [n for n in names if n.endswith("/licenses/INDEX.txt")]
    if not index or len(names) < 2:
        raise SystemExit("the asset carries no license texts")
    parts = [zf.read(index[0]).decode("utf-8").rstrip() + "\n"]
    for name in names:
        if name in index:
            continue
        crate_file = name.split("/licenses/", 1)[1]
        text = zf.read(name).decode("utf-8", errors="replace").rstrip()
        parts.append(f"\n{'=' * 72}\n{crate_file}\n{'=' * 72}\n\n{text}\n")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("".join(parts))


def fetch(target: str, dest: str, cache: str) -> str:
    """Put the pinned library in ``dest`` and its joined licenses in
    ``cache``; return the library's path."""
    zpath = download(target, cache)
    lib_name = PINS[target][1]
    os.makedirs(dest, exist_ok=True)
    out = os.path.join(dest, lib_name)
    with zipfile.ZipFile(zpath) as zf:
        members = [n for n in zf.namelist() if n.endswith("/" + lib_name)]
        if len(members) != 1:
            raise SystemExit(f"{zpath} has no single {lib_name}")
        with zf.open(members[0]) as src, open(out, "wb") as dst:
            dst.write(src.read())
        write_notice(zf, notice_path(target, cache))
    return out


def loadable_here(target: str) -> bool:
    if target == "macos":
        return sys.platform == "darwin"
    if sys.platform != "win32":
        return False
    import sysconfig
    return sysconfig.get_platform() == {"windows-x64": "win-amd64",
                                        "windows-arm64": "win-arm64"}[target]


def check(path: str) -> None:
    """Load the library and look for what puikit._resvg calls."""
    try:
        lib = ctypes.CDLL(path)
    except OSError as exc:
        raise SystemExit(f"{path} does not load: {exc}")
    for name in ("resvg_parse_tree_from_data", "resvg_render", "pkr_image_size"):
        if not hasattr(lib, name):
            raise SystemExit(f"{path} has no {name}: not puikit-resvg")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--target", choices=sorted(PINS), required=True)
    ap.add_argument("--dest", help="directory to put the library in")
    ap.add_argument("--cache", default=os.path.join(tempfile.gettempdir(), "xefm-resvg"),
                    help="where downloads and the joined licenses are kept")
    ap.add_argument("--print-notices", action="store_true",
                    help="print 'name=path' for the joined licenses (fetched with the "
                         "library into --cache) and exit")
    args = ap.parse_args(argv)
    if args.print_notices:
        path = notice_path(args.target, args.cache)
        if not os.path.exists(path):
            with zipfile.ZipFile(download(args.target, args.cache)) as zf:
                write_notice(zf, path)
        print(f"{NOTICE_NAME}={path}")
        return 0
    if not args.dest:
        ap.error("--dest is required")
    require_puikit_resvg()
    out = fetch(args.target, args.dest, args.cache)
    if loadable_here(args.target):
        check(out)
        print(f"installed {out} (loads)")
    else:
        print(f"installed {out} (another platform's; not loaded here)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
