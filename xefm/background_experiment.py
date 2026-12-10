"""A test device's overrides for the animated backgrounds (XeFM Pocket tuning).

``~/.xefm/background_experiment.json`` - on Android the app's home - maps a
scene type to what to change in its ``Shader`` fields before it is built::

    {"blocks": {"fields": {"pixel_density": 0.9, "adaptive_scale": false},
                "subs": {"MAX_CELLS  = 72": "MAX_CELLS  = 24"}}}

``subs`` replace text in every source dialect the scene carries; ``defines``
(``{"NAME": value}``) are put ahead of its GLSL (a render graph's scene is
rebuilt with them); ``fields`` are set over the
scene's own. Read each time a theme's background is resolved, so a restart
picks a change up without a build. Absent on every machine but a test device.
With no file, every platform draws the geometry versions that look like
their scenes (``DEFAULTS``), and XeFM Pocket each scene's handheld version
(``POCKET_DEFAULTS``) at ``POCKET_FRAME_RATE``; Earth's and Blocks' are the
scenes themselves, on every platform (#1138).
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from xefm.log_manager import getLogger

logger = getLogger("BgExperiment")

PATH = os.path.join("~", ".xefm", "background_experiment.json")

_SOURCES = ("source", "source_hlsl", "source_glsl")

#: What every platform but XeFM Pocket draws with no file: the starfield, the
#: hologram, the wave, Pelagic's jellyfish and Crystal's rock as geometry
#: (xefm.background_mobile, xefm.background_pelagic_mesh), which look like
#: the per-pixel scenes at a fraction of their cost - each object placed once
#: instead of every pixel searching every depth layer for it. A desktop window
#: may be wider than a handheld's screen, so they cover one up to 4:1. A scene
#: the file names takes the file's entry instead.
DEFAULTS: dict[str, dict] = {
    "starfield": {"variant": "mesh"},
    "hologram": {"variant": "mesh", "variant_options": {"aspect_max": 4.0}},
    "wave": {"variant": "mesh", "variant_options": {"aspect_max": 4.0}},
    # The jellyfish as meshes rather than searched for by every pixel, and the
    # shafts at an eighth of the size: 21 -> 3.7 ms at 1440 x 900 on a Retina
    # display (xefm.background_pelagic's MESH_TUNING).
    "pelagic": {"options": {"mesh": True}},
    # Crystal's rock as a mesh and its crystals shaded as the scene shades
    # them: 31 -> 8 ms at that size (xefm.background_mobile's "desktop").
    "crystal": {"variant": "desktop"},
}

#: What XeFM Pocket draws with no file: each scene's handheld version
#: (xefm.background_mobile), as measured on the Fire tablet - the geometry
#: versions sized for its screen, and the approximations that change the look.
POCKET_DEFAULTS: dict[str, dict] = {
    "starfield": {"variant": "mesh"},
    "hologram": {"variant": "mesh"},
    "wave": {"variant": "mesh"},
    # The bloom read once, not three times for its colour fringe: 40 -> 32 ms
    # at full scale on the Fire tablet, the largest single cut measured.
    "earth": {"defines": {"XEFM_LENS_MONO_BLOOM": 1}},
    "crystal": {"variant": "meshlite"},
    # The desktop's geometry version with its value noise baked (one fetch for
    # four hashes), as measured on the Fire tablet.
    "pelagic": {"options": {"mesh": True, "noise_tex": True}},
}

#: Every background's frame rate on XeFM Pocket: a third of the 90 Hz panels'
#: rate and a half of 60 Hz ones', so the frames come evenly, and with the
#: 60% budget a 20 ms share of each (the file's ``fields`` may set another).
POCKET_FRAME_RATE = 30.0


def _table() -> dict:
    path = os.path.expanduser(PATH)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning(f"Background experiment file unreadable, ignored: {path}: {e}")
        return {}
    return data if isinstance(data, dict) else {}


def apply(kind: str, fields: dict[str, Any], rebuild=None, *, options=None,
          pocket: bool | None = None, file: bool = True) -> dict[str, Any]:
    """``fields`` (a scene's Shader fields) with the device's overrides for
    ``kind`` applied, or ``fields`` itself when there are none. ``rebuild``
    (the scene's options builder, SCENE_OPTIONS, with the theme's options
    bound) takes the file's ``options`` (e.g. Earth's ``shot``) first, and a
    render graph's ``defines`` with them; ``options`` are the theme's, which
    a geometry version is built with too. ``pocket`` says which defaults
    apply (None: this device's), and ``file=False`` leaves the experiment
    file out - what the shader bundle is made from."""
    table = _table() if file else {}
    spec = table.get(kind)
    if pocket is None:
        pocket = sys.platform == "android"
    if spec is None:
        spec = (POCKET_DEFAULTS if pocket else DEFAULTS).get(kind)
    if not isinstance(spec, dict):
        return {**fields, "frame_rate": POCKET_FRAME_RATE} if pocket else fields
    out = dict(fields)
    if spec.get("options") and rebuild is not None:
        out = dict(rebuild(**spec["options"]))
    variant = spec.get("variant")
    if variant:
        from xefm.background_mobile import VARIANTS
        build = VARIANTS.get(kind, {}).get(variant)
        if build is None:
            logger.warning(f"Background experiment ({kind}): no variant {variant!r}")
        elif "graph" in out:
            out = _graph_variant(kind, out, build, spec, options or {})
        else:
            out = build(out, **(spec.get("variant_options") or {}))
            # The variant is its GLSL alone, as every scene is: Metal and
            # Direct3D run it translated.
            out["source"], out["source_hlsl"] = "", None
            skip = set(spec.get("skip_passes") or ())
            if skip and "passes" in out:
                out["passes"] = tuple(p for p in out["passes"] if p.entry not in skip)
    defines = spec.get("defines") or {}
    if defines and "graph" in out:
        # A render graph's source is built once, defines and all: rebuilt.
        if rebuild is None:
            logger.warning(f"Background experiment ({kind}): defines need the scene's builder")
        else:
            out = dict(rebuild(**(spec.get("options") or {}), defines=defines))
    elif defines and out.get("source_glsl"):
        out["source_glsl"] = ("".join(f"#define {k} {v}\n" for k, v in defines.items())
                              + out["source_glsl"])
    elif defines:
        logger.warning(f"Background experiment ({kind}): defines need a GLSL source")
    for old, new in (spec.get("subs") or {}).items():
        found = False
        for name in _SOURCES:
            text = out.get(name)
            if text and old in text:
                out[name] = text.replace(old, new)
                found = True
        if not found:
            logger.warning(f"Background experiment ({kind}): not in any source: {old!r}")
    if pocket:
        out["frame_rate"] = POCKET_FRAME_RATE
    out.update(spec.get("fields") or {})
    if kind in table:
        logger.info(f"Background experiment applied to {kind}")
    return out


def _graph_variant(kind: str, fields: dict, build, spec: dict, options: dict) -> dict:
    """A geometry version of a scene drawn as a render graph: the variant is
    written over the scene's passes (xefm.background_mobile), so it is built
    from them - with the theme's ``options`` where the scene takes any - and
    made a graph the same way (``graph_from_fields``)."""
    from xefm.background_graph import graph_from_fields
    from xefm.background_shaders import LEGACY_KINDS, LEGACY_OPTIONS
    legacy = LEGACY_OPTIONS.get(kind)
    base = legacy(**options) if options and legacy else LEGACY_KINDS[kind]
    import inspect
    # The theme's options the variant draws itself (Crystal's lens: brightness
    # and focus), beside the ones its scene's own source takes.
    takes = inspect.signature(build).parameters
    own = {k: v for k, v in options.items() if k in takes}
    passes = build(base, **{**own, **(spec.get("variant_options") or {})})
    skip = set(spec.get("skip_passes") or ())
    if skip:
        passes = {**passes, "passes": tuple(p for p in passes["passes"] if p.entry not in skip)}
    # What the variant changes of the scene's drawing (geotest's fixed scale).
    changed = {k: passes[k] for k in _SCENE_FIELDS if k in passes and passes[k] != base.get(k)}
    return {**fields, **changed, "graph": graph_from_fields(passes, kind)}


#: The scene fields a geometry version may set for itself.
_SCENE_FIELDS = ("resolution_scale", "pixel_density", "frame_rate", "idle", "depth",
                 "adaptive_scale")


def budget() -> float | None:
    """The background scene's GPU share from the file's ``_budget`` (e.g. 0.6),
    or None to keep the theme's."""
    value = _table().get("_budget")
    try:
        return min(1.0, max(0.01, float(value))) if value is not None else None
    except (TypeError, ValueError):
        return None
