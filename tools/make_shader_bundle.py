"""Write xefm/assets/shaders/bundle.zip: the background scenes drawn as a PuiKit
render graph (Earth first), compiled for every target, so a machine with no
glslang / SPIRV-Cross - XeFM Pocket on Android, a packaged Windows app - still
runs them. The app loads it at startup (xefm.background_graph.load_bundle).

    PYTHONPATH=. python tools/make_shader_bundle.py     # or: make shader-bundle
    ... --targets essl --out <stage>/xefm/assets/shaders/bundle.zip   # one platform

A package that runs on one platform keeps only its target (an Android APK:
essl; the macOS app: msl; a Windows package: hlsl); the wheel keeps them all.

Every variant a platform draws goes in: each graph scene as SHADER_KINDS has
it, and as background_experiment's POCKET_DEFAULTS rebuild it (Earth's
XEFM_LENS_MONO_BLOOM). A theme's options are data in the graph, never source,
so one bundle serves every theme. Made by the builds that ship it (make build,
android_app/build.sh, macos_app/build.sh), never committed; test_background_graph.py fails while
a bundle present lacks a stage the scenes ask for.
"""

from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Record what is compiled; written below with merge=False (the path is unused).
os.environ["PUIKIT_SHADER_BUNDLE_RECORD"] = os.path.join(ROOT, "temp", "unused-shaders.zip")

from puikit import shaderc  # noqa: E402
from puikit.gpu import graph as g  # noqa: E402

from xefm import background_graph  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--targets", default=",".join(shaderc.TARGETS),
                        help=f"comma-separated, of {', '.join(shaderc.TARGETS)} (default: all)")
    parser.add_argument("--out", default=background_graph.BUNDLE,
                        help="the bundle to write (default: the package's)")
    args = parser.parse_args()
    if shaderc.missing() is not None:
        sys.exit(shaderc.missing())
    shaderc._bundled.clear()                 # compile, not read back
    shaderc._compile.cache_clear()
    shaderc._recorded.clear()
    n = 0
    for kind, graph in background_graph.bundled_graphs():
        n += g.compile_stages(graph)
        print(f"{kind}: {len(graph.pipelines)} pipelines")
    os.environ.pop("PUIKIT_SHADER_BUNDLE_RECORD")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    targets = tuple(t.strip() for t in args.targets.split(",") if t.strip())
    written = shaderc.write_bundle(args.out, merge=False, targets=targets)
    size = os.path.getsize(args.out)
    print(f"{args.out}: {written} stages ({n} asked) for {', '.join(targets)}, "
          f"{size // 1024} KB")


if __name__ == "__main__":
    main()
