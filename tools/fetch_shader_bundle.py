"""Put the graph background scenes' precompiled shaders (HLSL) into a Windows
package: windows_app/build.ps1's Step 4d. A Windows build machine has no
shader tools, so the bundle comes from where it was made:

1. ``--bundle <path>``, given; ``--bundle none`` builds without one (a
   development build: the scenes then need glslang and spirv-cross at run
   time, and draw the backdrop without them);
2. the checkout's own ``xefm/assets/shaders/bundle.zip`` (``make
   shader-bundle`` on a machine with the tools);
3. the GitHub Release of ``--version``: ``XeFM-<version>-shaders-hlsl.zip``,
   which ``make release-shader-bundle`` attaches on macOS, before the
   Windows session.

Whichever it is, it is checked against the scenes of the tree being packaged
(``--app``: the copied xefm and puikit) before it is written to ``--dest``:
a bundle that lacks a stage, or is of another format, stops the build rather
than ship a scene that never draws. What is written keeps HLSL alone, even
from a bundle made for every target: the package draws only with Direct3D.

    python tools/fetch_shader_bundle.py --version 1.19.0 --app <AppDir> \\
        --dest <AppDir>/xefm/assets/shaders/bundle.zip --cache <cache>
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import urllib.error
import urllib.request

RELEASE_URL = "https://github.com/crftwr/xefm/releases/download/v{v}/XeFM-{v}-shaders-hlsl.zip"
TARGETS = ("hlsl",)


def _download(url: str, path: str) -> "str | None":
    """``url`` saved at ``path``; the reason when it could not be."""
    tmp = path + ".tmp"
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
    except (urllib.error.URLError, OSError) as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        return str(e)
    os.replace(tmp, path)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--version", required=True)
    parser.add_argument("--app", required=True,
                        help="the folder holding the packaged xefm and puikit")
    parser.add_argument("--dest", required=True)
    parser.add_argument("--cache", required=True)
    parser.add_argument("--bundle", default="",
                        help="a bundle to use, or 'none' to build without one")
    parser.add_argument("--checkout", default="",
                        help="the checkout's own bundle, used when it is there")
    args = parser.parse_args()

    if args.bundle.lower() == "none":
        print("[WARNING] No shader bundle (--bundle none): the graph background "
              "scenes need glslang and spirv-cross at run time.")
        return 0
    source, origin = args.bundle, "given"
    if not source and args.checkout and os.path.exists(args.checkout):
        source, origin = args.checkout, "the checkout's"
    if not source:
        os.makedirs(args.cache, exist_ok=True)
        url = RELEASE_URL.format(v=args.version)
        source, origin = os.path.join(args.cache, os.path.basename(url)), url
        if not os.path.exists(source):
            print(f"[INFO] Downloading {url}")
            why = _download(url, source)
            if why is not None:
                print(f"[ERROR] No shader bundle: {url}: {why}\n"
                      "        Attach it on macOS first (make release-shader-bundle), "
                      "or pass -ShaderBundle <path>, or -ShaderBundle none for a "
                      "development build.", file=sys.stderr)
                return 1
    if not os.path.exists(source):
        print(f"[ERROR] No shader bundle at {source}", file=sys.stderr)
        return 1

    # The scenes of the tree being packaged, with the PuiKit that ships.
    sys.path.insert(0, args.app)
    from xefm.background_graph import missing_stages
    missing = missing_stages(source, TARGETS)
    if missing:
        if origin.startswith("http"):
            os.remove(source)              # a stale download is fetched again
        print(f"[ERROR] The shader bundle ({origin}) does not serve this tree:\n  "
              + "\n  ".join(missing[:20]), file=sys.stderr)
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(args.dest)), exist_ok=True)
    shutil.copyfile(source, args.dest)
    # A given or checkout bundle may hold every target (make shader-bundle):
    # rewritten in place to HLSL alone, the only one Direct3D asks for. Nothing
    # is compiled in this process, so merge reads back only the file's stages.
    from puikit import shaderc
    stages = shaderc.write_bundle(args.dest, merge=True, targets=TARGETS)
    print(f"[INFO] Shader bundle ({origin}): {stages} stages, "
          f"{os.path.getsize(args.dest) // 1024} KB, {', '.join(TARGETS)} only, "
          "every stage present")
    return 0


if __name__ == "__main__":
    sys.exit(main())
