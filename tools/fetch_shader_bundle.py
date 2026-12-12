"""Put the graph background scenes' precompiled shaders (HLSL) into a Windows
package: windows_app/build.ps1's Step 4d. The package draws with Direct3D and
compiles nothing, so it carries every stage its scenes ask for. The bundle is,
in order:

1. ``--bundle <path>``, given; ``--bundle none`` builds without one (a
   development build: the scenes then need glslang and spirv-cross at run
   time, and draw the backdrop without them);
2. the checkout's own ``xefm/assets/shaders/bundle.zip`` (``make
   shader-bundle`` on a machine with the tools);
3. made here, from this tree (``tools/make_shader_bundle.py --targets hlsl``).
   A Windows machine has no glslang or SPIRV-Cross, so puikit-shaderc - the
   two as one library - is fetched into ``--cache`` (``tools/fetch_shaderc.py``)
   and put on ``PATH`` for that compile alone; it is not shipped.

Whichever it is, it is checked against the scenes of the tree being packaged
(``--app``: the copied xefm and puikit) before it is written to ``--dest``:
a bundle that lacks a stage, or is of another format, stops the build rather
than ship a scene that never draws. What is written keeps HLSL alone, even
from a bundle made for every target: the package draws only with Direct3D.

    python tools/fetch_shader_bundle.py --app <AppDir> \\
        --dest <AppDir>/xefm/assets/shaders/bundle.zip --cache <cache>
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TARGETS = ("hlsl",)


def _compile_here(cache: str) -> "tuple[str | None, str]":
    """Make the HLSL bundle from this checkout into ``cache``: (its path, or
    None, and why not)."""
    env = dict(os.environ)
    if sys.platform == "win32":
        sys.path.insert(0, HERE)
        import fetch_shaderc
        lib = fetch_shaderc.fetch(os.path.join(cache, "shaderc"))
        fetch_shaderc.check(lib)
        # puikit.shaderc looks on the system's library path after its _bin/.
        env["PATH"] = os.path.dirname(lib) + os.pathsep + env.get("PATH", "")
        print(f"[INFO] Compiling with {lib}")
    env["PYTHONPATH"] = ROOT + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    out = os.path.join(cache, "bundle-hlsl.zip")
    if os.path.exists(out):
        os.remove(out)
    r = subprocess.run([sys.executable, os.path.join(HERE, "make_shader_bundle.py"),
                        "--targets", ",".join(TARGETS), "--out", out], env=env)
    if r.returncode != 0 or not os.path.exists(out):
        return None, f"tools/make_shader_bundle.py exited {r.returncode}"
    return out, "made here"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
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
        made, origin = _compile_here(args.cache)
        if made is None:
            print(f"[ERROR] Could not compile the shaders: {origin}\n"
                  "        Pass -ShaderBundle <path> to a bundle made elsewhere (make "
                  "shader-bundle), or -ShaderBundle none for a development build.",
                  file=sys.stderr)
            return 1
        source = made
    if not os.path.exists(source):
        print(f"[ERROR] No shader bundle at {source}", file=sys.stderr)
        return 1

    # The scenes of the tree being packaged, with the PuiKit that ships.
    sys.path.insert(0, args.app)
    from xefm.background_graph import missing_stages
    missing = missing_stages(source, TARGETS)
    if missing:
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
