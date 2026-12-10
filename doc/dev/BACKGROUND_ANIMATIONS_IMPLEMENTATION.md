# Background Animations Implementation

How XeFM's animated backgrounds are defined, registered and drawn, and what to do
to add one. End-user documentation is in
[COLOR_SCHEMES_FEATURE.md](../COLOR_SCHEMES_FEATURE.md) (Background animations section).

## One renderer

Every scene XeFM offers is a fragment shader, evaluated per pixel on the GPU. There
used to be two kinds — a CPU path in Python that returned
line segments for the backend to stroke, and this one — and the CPU path was retired
because it lost on every axis that mattered:

| | Segment scenes (removed) | Shader scenes |
|---|---|---|
| Written as | Python returning line segments | GLSL fragment source |
| Cost | ~1.4µs per segment | independent of what it draws |
| Repaints the UI to animate | yes, every frame | no |
| Colour | one per scene | full RGBA per pixel |

The third row is the one that decided it. A segment scene was drawn *inside* the
UI's render pass, so advancing it repainted the whole file manager 60 times a second
regardless of how little the scene itself drew — measured at 0.5ms of scene against
8.1ms of triggered repaint. A shader owns a layer behind the UI, which the backend
advances without marking the view dirty. Idle, that took the wave from ~52% of a core
to ~4%.

The removed code is in git history if you ever need it. Don't reintroduce it.

## Where the pieces live

| Concern | Location |
|---------|----------|
| Every scene | `xefm/background_shaders.py` (XeFM) |
| Registry | `SHADER_KINDS` in that module (render graphs); `LEGACY_KINDS` (the `Shader`s they were written as) |
| Building a graph | `xefm/background_graph.py` |
| Descriptor | `Scene` in `puikit.background` (PuiKit) |
| Theme → descriptor resolution | `_resolve_background` in `xefm/app.py` |
| Push to the backend on theme switch | `XeFMApp._apply_background` in `xefm/app.py` |
| Translating GLSL to MSL and HLSL | `puikit/_glsl_dialects.py` (PuiKit) |
| Compiling and drawing (macOS) | `puikit/backends/_metal.py` (PuiKit) |
| Compiling and drawing (Windows) | `puikit/backends/_d3d_shader.py` (PuiKit) |
| Compositing the GPU layer | `MacOSBackend._sync_shader_layer` (PuiKit) |

The split is deliberate: **PuiKit owns how a scene is drawn, XeFM owns what the scenes
are.** PuiKit ships only reference scenes that exercise its own paths; every
production scene is XeFM's, so adding one touches `xefm/background_shaders.py` and
nothing else.

## The shader contract

A scene is a single fragment function named `puikit_bg_fragment`, in GLSL ES 3.00.
PuiKit prepends its prelude — the uniforms and a `main` — so app source is only that
function and cannot break the pipeline:

```glsl
vec4 puikit_bg_fragment(vec2 pos)    // pos: the pixel, top-left origin
```

The uniforms are `resolution` (pixels), `time` (seconds, **already scaled by the
theme's speed**), `opacity`, `pixel_scale`, and the theme's `ink`/`backdrop` as RGBA.
Two obligations:

- **Derive all motion from `time`.** Never read a clock of your own — `speed=0` must
  freeze the scene, and idle parking (below) depends on time being the app's to
  control. There is a test for it.
- **Anchor colour on `ink`** so the scene stays in the palette's family. A scene is
  free to push it around — the wave sweeps a gradient between two versions of it,
  most scenes pale toward white at their brightest points — but not to ignore it.

A source that fails to compile draws nothing and logs the compiler error, so a typo
costs a blank background rather than a crash.

## One source, every backend

Shader source is the one genuinely backend-specific part of a background: macOS
compiles Metal Shading Language, Windows HLSL, Android and the web GLSL ES. Each
scene is one GLSL source - `<SCENE>_GLSL` for the motion scenes, the picture
modules' bodies through `xefm/background_lens.py`'s `lens_shader` - registered with
an empty `source` and no `source_hlsl`: the GL ES backends compile it as it is, and
PuiKit translates
it for Metal and Direct3D (PuiKit's `docs/backgrounds.md` 3.6). The GLSL keeps to
the translations' few rules - no matrices, array constructors only in declarations,
loop hints spelled `PUIKIT_LOOP` - and a scene that breaks one draws nothing there,
which `test_every_scene_has_a_program_for_metal_and_direct3d` catches on any
machine.

Until #1138 every scene shipped an MSL, an HLSL and a GLSL copy of the same maths,
the HLSL kept in step by hand and by a test comparing the tunables, the GLSL
regenerated from the MSL by a tool. Translated, each scene draws byte-for-byte what
its MSL drew on Metal and what its HLSL drew on Direct3D (the hologram differs in a
few hash-boundary pixels, its `fmod` spelled out in GLSL), at the same GPU cost.

The pictures (Earth, Blocks, Crystal, Pelagic) and their lens followed. Their GLSL
was made from their HLSL with the comments kept (the lens's from its MSL, which
had them); comments aside, it is exactly the GLSL the GL ES backends ran before,
so Metal and Direct3D now run what Android did. Earth's and Blocks' handheld
versions (`xefm/background_mobile.py`, built by text substitution over that GLSL)
became the scenes themselves: their per-frame passes are in `earth_shader` and
`blocks_shader`, their code in `EARTH_BODY` and `BLOCKS_BODY`. On Metal the
pictures draw what their MSL drew (Crystal within a few levels in a few dozen
pixels a frame, float rounding).

Since PuiKit 1.51.0 draws geometry passes on Metal and Direct3D 11 too, the
starfield, the hologram and the wave are drawn as geometry on every platform, not
only on XeFM Pocket. Their geometry versions in `xefm/background_mobile.py` place
each star, panel or dot once instead of having every pixel search every depth layer
for it, and they look like the per-pixel scenes. `xefm.background_experiment`
picks them: `DEFAULTS` on desktop, `POCKET_DEFAULTS` on Android, unless a test
device's file names the scene. A desktop window can be far wider than a handheld's
screen, so on desktop the hologram's and the wave's geometry is sized for windows up
to 4:1 (`aspect_max`). Pocket keeps its own sizes (2:1 and 2.2:1), and its 30 fps.
The versions that change the look (Crystal's `meshlite`, Earth's single-read bloom)
stay on Pocket. On an M-series Mac, wall time per frame including the readback:

| Scene | Size | Per-pixel | Geometry |
|---|---|---|---|
| starfield | 1280x800 | 2.6 ms | 1.9 ms |
| starfield | 2400x600 | 3.4 ms | 2.3 ms |
| hologram | 1280x800 | 3.8 ms | 3.6 ms |
| hologram | 2400x600 | 5.5 ms | 4.9 ms |
| wave | 1280x800 | 5.3 ms | 2.6 ms |
| wave | 2400x600 | 7.2 ms | 3.2 ms |

Pelagic and Crystal followed, each from its Pocket version brought back to the
desktop look where that version's shortcuts showed at a desktop window's size.
Pelagic draws its geometry version everywhere (`DEFAULTS["pelagic"]`,
[PELAGIC_IMPLEMENTATION.md](PELAGIC_IMPLEMENTATION.md)); Crystal draws its
`desktop` version, Pocket `meshlite`
([BLOCKS_CRYSTAL_IMPLEMENTATION.md](BLOCKS_CRYSTAL_IMPLEMENTATION.md#a-render-graph-route-a)).
Steady state at 1440x900 on a Retina display (2880x1800), wall time a frame with
the GPU waited for:

| Scene | Per-pixel | Desktop version |
|---|---|---|
| Pelagic | 21 ms | 3.7 ms |
| Crystal | 31 ms | 8-9 ms |

Two things to know when comparing frames or timings of these. Crystal's
geometry versions refresh their shadow maps an eighth a frame, so one frame
drawn cold has most of its shadow missing - draw a dozen at 24 frames a second
first. And on Apple silicon a frame drawn right after a pause (a pipeline
build, a second's sleep) runs up to a third faster for a few dozen frames,
which once made a graph look 25% faster than the `Shader` it equals: time
frames back to back, after a warm-up.

## Every scene a render graph (route A)

Every scene is drawn as a PuiKit `Scene(graph=)`: a `RenderGraph`, data that
Metal, Direct3D 11, WebGL2 and Android GL ES run from one GLSL source with no
per-frame Python. `SHADER_KINDS` holds the graphs; the `Shader` each scene was
written as is kept in `LEGACY_KINDS`, because the geometry versions in
`xefm/background_mobile.py` are written over a `Shader`'s passes and because the
tests hold every graph to it. How a picture becomes a graph is in
[EARTH_THEME_IMPLEMENTATION.md](EARTH_THEME_IMPLEMENTATION.md#a-render-graph-route-a-earth-first);
what is common to all of them lives in `xefm/background_graph.py`:

- **A line scene** (one `puikit_bg_fragment`) is `picture_graph()`: one pass
  to the screen. Its `rgb = mix(backdrop.rgb, rgb, a); return vec4(rgb, 1.0);`
  ending becomes `return xefm_premul(rgb, a);`, since a graph's screen output
  is premultiplied and PuiKit mixes it over the backdrop.
- **The theme's colours.** A graph has no `ink` uniform. Every scene that
  follows the theme declares `ink` and `backdrop` parameters (`vec4`, 0..1
  sRGB values) in the `XefmTheme` block at binding 10, and
  `_resolve_background` fills them (`theme_params`). Earth and Pelagic draw in
  their own colours and declare neither.
- **A geometry version** (the starfield, the hologram and the wave on every
  platform, Crystal's `meshlite` and Pelagic's meshes on XeFM Pocket) is the
  variant's passes made a graph by `graph_from_fields()`: a pass becomes a
  step, a target a graph target with its own depth target, and a `points` pass
  becomes six vertices a point (`XEFM_QUAD_POINTS`), since Direct3D 11 has no
  point size. `background_experiment.apply` builds it from the `Shader` with
  the theme's options (`LEGACY_OPTIONS`).
- **One source for two writers.** The bodies shared with the `Shader` branch
  on `XEFM_GRAPH` where a graph differs: how a pass reads its inputs
  (`textureSize` instead of `pass_inputs`), the lens glue, the premultiplied
  output.
- **Samplers share slots.** Metal and GL ES stop at 16 sampler units, so a
  `puikit_s<N>_*` sampler takes binding `1 + N` whatever its name; PuiKit's
  reflection keeps, at a shared binding, only the sampler the entry reads.

`bundled_graphs()` lists every graph a platform draws with no experiment file,
the desktop's and XeFM Pocket's each once, and `tools/make_shader_bundle.py`
compiles them for the machines with no shader tools.
`test/test_background_graph_parity.py` draws each scene and each default
geometry version both ways on Metal and holds them within 3/255 (1% of the
pixels may differ more, sparkles on a sample's edge); in practice they match
within 1. Also checked on 2026-12-09:

- **WebGL2** (headless Chrome, ANGLE on Metal): every bundled graph matches
  Metal within 2/255. Under SwiftShader (the harness's default, a CPU
  rasterizer) a few scenes differ in scattered pixels, its float maths not
  the port's.
- **Direct3D 11** in the Windows VM, from the bundle: the graphs match the
  `Shader` there within 1, except the datastream, whose graph matches Metal
  exactly where the `Shader`'s runtime translation strays by a few hundred
  pixels, and Crystal, whose fxc ray march strays from Metal about as far
  either way.
- **The Android emulator**, from the bundle, XeFM Pocket's defaults: every
  scene draws; the pictures hold their 30 fps at 4-6 ms of GPU, the line
  scenes 2-8 ms.

## The per-pixel inversion

A CPU scene walks its objects and draws them. A shader is asked, for one pixel at a
time, "what covers you?" — so every scene needs a way to answer that without visiting
everything. The recurring device is a **grid**: an object's identity (position,
phase, brightness) is hashed from its cell index, so a pixel can compute which cells
could possibly reach it and consult only those. Hashing the index rather than calling
anything time-varying is also what keeps an object's identity fixed across frames.

Each scene applies it differently, and the interesting part is always "which cells
could reach this pixel":

- **rain** — columns. A streak is vertical and confined to its column, so a pixel
  checks its own and two neighbours, whatever the window size.
- **wave** — particle cells across depth layers, three per layer.
- **starfield** — a star at plane position `s` and depth `z` lands at `s/z`, so the
  pixel runs that backwards: at an assumed depth, `s = n * z` names the cell exactly.
  Depth is sampled in layers, and the streak's span works out to under one cell for
  any on-screen pixel, so two lookups per layer bracket it.
- **constellation** — a 5x5 block of nodes, the span bounded by the cell-to-link
  ratio (see below).
- **grid** — no grid of objects at all; it inverts the *camera* instead and meets the
  corridor analytically.

## Registration and resolution

```python
SHADER_KINDS = {"starfield": {**_glsl(_with_points(STARFIELD_GLSL)), "idle": "fade"}, ...}
```

The keys here are the fields that belong to the *scene* rather than the theme — the
source, `resolution_scale`, and `idle` (see [What it parks
as](#what-it-parks-as-shaderidle)). A theme can override `speed`, `opacity` and
`color`; it cannot override these.

The dict is splatted straight into `Shader(...)`, so a stray key is a `TypeError` at
theme-apply time — there is a test that constructs every entry. From there:

1. A theme names `animation='starfield'` (or a params dict).
2. `_resolve_background` finds the name in `SHADER_KINDS` and builds a `Shader`,
   filling `ink` from the theme foreground and `backdrop` from the theme background.
   `_ANIM_DEFAULTS` supplies XeFM's tuning (`speed=0.6, opacity=0.6`);
   `_ANIM_DEFAULT_KIND` is used when a theme says `animation=True` without a type.
3. The descriptor rides in `theme.extras['background']`.
4. `XeFMApp._apply_background` pushes it on every theme switch, so switching away
   clears it.

A name **not** in `SHADER_KINDS` resolves to `None` — a plain solid background. There
is nowhere else for it to go: a scene *is* a shader, and puikit no longer carries a
second background kind. So a config typo costs the scene, not startup.

A backend without the `background_shader` capability (the TUI, or a desktop backend
with no usable shader path) inherits a no-op, so none of this branches on the backend.

## Adding a scene

1. Write `<SCENE>_GLSL` in `xefm/background_shaders.py`.
2. Add it to `SHADER_KINDS` as `**_glsl(...)`, with `resolution_scale` (and
   `pixel_density`) if the scene can afford it and an `idle` mode — `"fade"` unless
   the scene is composed to be looked at when still. Wrap the source in
   `_with_points` and size things in Retina pixels (see [Retina pixels](#retina-pixels)).
3. Add a row to the table in `doc/COLOR_SCHEMES_FEATURE.md` (Background animations section) and to the theme
   comment block in `xefm/_config.py`.
4. Update the expected set in `test/test_background_shaders.py`. The generic suites
   pick the scene up from `SHADER_KINDS` automatically, so compilation, drawing,
   animating, freezing at `speed=0`, following the ink, staying a backdrop,
   vanishing at zero fade and translating for Metal and Direct3D all come for free. A scene that means to
   `"freeze"` has to relax `test_every_scene_dissolves_when_idle`, which asserts the
   current answer (all seven fade) rather than a rule.

### Verifying the look

The tests check invariants, not aesthetics, and XeFM's TUI cannot be launched
non-interactively. To actually see a frame, rasterize it headlessly:

```bash
PYTHONPATH=. python tools/render_background_animations.py
PYTHONPATH=. python tools/render_background_animations.py --kind starfield --time 12 --size 1600x1000
```

It writes a PNG per scene (into `temp/` by default) against the theme that scene
ships with, and reports what share of the frame each one lights.

**This is worth doing, every time.** Every serious defect in this module's history was
invisible to the test suite and obvious in a render:

- The **starfield** originally spawned stars at depth 1, where the plane projects to
  exactly the view bounds — so the field began already covering the window instead of
  streaming out of a vanishing point. Fixed by spawning at `Z_FAR = 2.6`.
- The **constellation**, when first ported to a shader, sized its grid cell to exactly
  the link radius. On a regular grid that puts every neighbour at almost exactly the
  link distance, where the distance falloff sends the edge to zero alpha — it rendered
  as bare dots with no links at all, and every test passed.
- The **grid tunnel** called `grid_line()` inside both arms of a ternary, making its
  `fwidth` conditional. Derivatives are undefined under non-uniform control flow, and
  the corridor corners — the one place neighbouring pixels disagree about which wall
  they hit — came out as dashed lines.

## Scene notes

### The grid tunnel inverts the camera

The other scenes compute screen coordinates from object positions. `grid` runs the
whole projection backwards: each pixel recovers its own view ray, meets the corridor
analytically — the corridor is a box around the camera, so exactly one of the four
walls is hit — and asks the grid at that point how far the nearest line is. No
geometry is generated at all.

- The camera sways on four slow sines whose rates are mutually incommensurate
  (periods ~27s, ~34s, ~43s, ~53s), so the motion never comes back into phase and
  never reads as a loop. Amplitudes stay well inside the corridor so it cannot clip a
  wall.
- The corridor's half-width is derived from the view aspect so that **at depth 1 its
  cross-section maps exactly onto the viewport**.
- Line width is filtered by the screen-space derivative, which is the real gain over
  the segment version: a rail stays a crisp constant width all the way to the
  vanishing point instead of aliasing into a dotted crawl, and where the grid finally
  packs tighter than a pixel it fades out rather than boiling into a wash.

### The constellation is a reinterpretation, not a translation

Its identity is global nearest-neighbour topology — which pairs are linked depends on
where every node is — and that is exactly what a shader, asked about one pixel at a
time, cannot survey. So the field is rebuilt on a grid, one node per cell, and two
ratios carry the whole scene:

- **Cell size to link radius** (`LINK_CELLS`, 1.4). Too large and everything links to
  everything; equal to 1 and the net renders as bare dots, for the reason above. It
  also bounds the search: an edge reaches at most 1.4 cells, so both endpoints of any
  edge crossing a pixel lie inside the 5x5 block around it.
- **Falloff measured against the cell spacing**, not the link radius. The CPU scene
  scattered nodes at random, so plenty of pairs sat well inside the radius; on a grid
  every neighbour is about one cell away, and a falloff over the full radius collapses
  them all to the same near-zero alpha.

A node **orbits inside its own cell** — a circle at constant angular speed — because a
node that wandered out of its cell could not be found by index. That also answers the
objection the original CPU scene raised against sinusoidal paths (a sine dwells at its
turning points and piles nodes up): a circle traversed at constant speed has no
turning points and is uniform in time. What is gone is a node crossing the whole
window over half a minute.

## Idle parking

An animated background is the only thing in XeFM that keeps an idle app redrawing
indefinitely, so PuiKit stops it when nobody is watching. Lives in `MacOSBackend` (and
its Windows twin), so neither XeFM nor any scene has to opt in.

- `_bg_user_active` is the one definition of "being used": the window holds focus
  **and** input was recent (`_BG_IDLE_TIMEOUT`, 15s). Both ramps below key off it.
- `_bg_target` asks for full rate while the app is being used, otherwise zero.
- `_background_tick` eases `_bg_rate` toward that target — `_BG_RAMP_DOWN` (40s)
  falling, `_BG_RAMP_UP` (15s) rising — through `_smoothstep`, so the *change in
  speed* is gradual at both ends. Measured: at most **0.17%** change in speed per
  frame, below the threshold at which the eye reads the ramp itself as motion.
  Stopping dead would be as noticeable as the animation.
- Those spans are long deliberately, and trade against the battery goal: it is ~55s
  from last input to parked. Parking is deferred, not skipped.
- At zero the tick returns `False`, unregistering itself, which lets
  `_ensure_animation_timer` drop the frame timer to the 10Hz idle rate — where the
  actual power saving comes from. The last frame drawn stays on screen; the shader's
  layer keeps its drawable.
- `_dispatch` calls `_ensure_background_ticker` on every input.

**The clock is the subtle part.** `_bg_clock` counts *animated* time — it advances by
`dt × eased_rate`, never wall clock. So a background parked for ten minutes resumes
exactly where it stopped rather than teleporting ten minutes into the scene. `dt` is
clamped to 0.25s so a stalled main thread resumes by continuing rather than lurching.
This is why a scene must take its motion from the `time` uniform and nothing else.

`_smoothstep` and `_approach` are module-level pure functions specifically so the ramp
is exactly testable, and `tests/test_background_idle.py` drives the whole park/resume
lifecycle against a fake clock — no window, no waiting.

### What it parks *as*: `Shader.idle`

Stopping is only half the question; the other half is what is left on screen, and that
is the scene's call, declared per entry in `SHADER_KINDS`:

| `idle` | Rest state | For |
|--------|-----------|-----|
| `"freeze"` (puikit default) | holds the last frame | a scene whose frames are composed images |
| `"fade"` | dissolves to the theme background | a scene that *is* motion |

**Every XeFM scene says `"fade"`.** They are all pure motion — rain only falls, stars
only stream, the corridor is only flown down — so a frozen frame is not a picture of
anything, just wherever the objects were when the ramp ran out, held indefinitely. It
reads as a hang, not a rest state. Fading resolves to a colour the palette already
contains. A future scene composed to be looked at still (a skyline, a horizon) should
say `"freeze"`, which is why this is a per-scene field and not a global.

The mechanics are one more ramp beside the rate:

- `_bg_fade` eases toward `_bg_fade_target` over the same spans the rate uses.
- **A dissolving scene does not also decelerate.** `_bg_dissolves` picks between two
  rate rules: a freezing scene rides the coast-down ramp, because the ramp is how it
  *arrives* at the frame it will hold; a dissolving scene holds `_bg_rate = 1.0` and
  simply goes. Slowing it as well puts a visible deceleration on screen for the whole
  40s of the fade — which is exactly the "it has stopped" reading the fade exists to
  avoid. Once `_bg_fade` reaches 0 the rate drops outright rather than coasting:
  nothing is left on screen to witness the change, and a 40s coast on an invisible
  scene is pure battery. Resume is the same asymmetry in reverse — the rate snaps back
  to full at zero opacity, where it cannot be seen, and only the fade-in reads.
- The eased fade multiplies the descriptor's `opacity` on its way into the uniform
  (`_metal._uniforms`, `_d3d_shader._write_uniforms`). Nothing in the shaders changes:
  every scene already ends on `mix(backdrop, rgb, coverage * opacity)`, so a fade of 0
  *is* the bare backdrop. `test_every_shader_vanishes_at_zero_fade` holds every scene
  to that — a scene that added its colour instead of mixing over the backdrop would
  park on a visible ghost.
- The tick now renders **before** it decides to park, because the frame left on screen
  has to be the settled one. Parking a frame early would strand a fading scene at
  whatever it was one frame short of gone. For the same reason a *withheld* final
  frame (the compositor can refuse a drawable while occluded or mid-resize) is
  retried rather than parked on — bounded by `_BG_PARK_RETRIES`, since a window that
  can never present must not hold the frame timer open on the strength of one lost
  frame.
- **Reduced motion does not fade**, however a scene is marked. It is not idleness —
  the user is still there — and a slow dissolve is exactly the motion the setting asks
  to be rid of, so its rest state stays the still frame. That divergence is the whole
  reason `_bg_fade` is a separate variable rather than a reuse of `_bg_rate`.
- The web backend runs the scene from `requestAnimationFrame` with no idle logic of
  its own, so nothing there parks and nothing there fades; `idle` is inert on web.

To see a stage of the dissolve without waiting out the real 55s, render one:

```bash
PYTHONPATH=. python tools/render_background_animations.py --kind rain --fade 0.3
```

## Compositing

A `CALayer` draws its sublayers *above* its own contents, so the GPU layer cannot live
inside the UI view — it has to be a sibling behind it. `open()` puts the UI view inside
a container, and `_sync_shader_layer` inserts a `CAMetalLayer` at index 0 of the
container's layer.

When a shader is active the render pass clears the UI view to **transparent** (with
`NSCompositingOperationCopy` — source-over would leave the previous frame), so the
layer behind shows through. The layer is created lazily, so an app that never sets a
shader creates no Metal objects.

`_render_into_view` deliberately does *not* dispatch on `Shader`: the only thing the UI
pass owes a shader is that transparent clear. That is what keeps animating the
background off the UI's repaint path.

## Cost

Per-pixel, so the tunables that matter are the per-pixel loop and the resolution:

- Keep the inner loop **transcendental-free** where you can. The usual
  `fract(sin(n) * 43758.0)` hash and a gaussian `exp()` splat together cost more than
  the wave's surface itself; it uses an arithmetic hash and a squared clamped
  polynomial instead. Where a `pow` is unavoidable, guard it behind the test that
  decides whether the pixel is even on the feature (see the constellation's edge loop).
- Prune before you evaluate. The constellation rejects a cell on its *bounds* before
  computing the node inside it, so the corners of its 5x5 block cost nothing.
- `Shader.resolution_scale` renders below native and lets the compositor scale up.
  Only the wave uses it (`0.5`): it is diffuse grain, indistinguishable at a quarter
  of the pixels. Every other scene is thin bright lines, where halving the scale trades
  away exactly the crispness that is the point of drawing them.
- The wave also sets `pixel_density` 1.0: half scale *is* one render pixel per
  point on Retina, and the density keeps that on a standard display, where half of
  its pixels turned the fine sparkles into soft blobs. It costs a standard display
  what it costs Retina, per point.

## Retina pixels

The full-resolution scenes were tuned on a Retina display, in its pixels: a
13-pixel row, a 1.3-pixel streak, 260 pixels a second. On a standard display
those came out twice as large and twice as fast. Each of them now works in
**Retina pixels**: `_with_points` prepends `#define XEFM_RP`, the render pixels
per Retina pixel (PuiKit's `pixel_scale / 2`; `1.0` on a PuiKit without it), and
the scene divides `pos` and `resolution` by it. On Retina it is 1 and the scene
computes exactly what it did — the renders match the old ones pixel for pixel.

A stroke cannot be thinner than a render pixel, so widths are kept as a
*footprint* (core plus its one-pixel antialiased edge) in Retina pixels: where
that falls under two render pixels the core shrinks, and under one the stroke
dims instead of breaking up (`stroke()` in the hologram, the same arithmetic
inline elsewhere; a dot's light goes with its area, so its ratio is squared).
Measured as light per point, a standard display now draws 92–112% of what Retina
does, where it drew up to twice as much before.

When writing a scene: size things in Retina pixels and work in `pos / XEFM_RP`;
keep antialiasing widths in render pixels (`1.0 / XEFM_RP` in those units).

Measure with `tools/render_background_animations.py` plus a timing loop over
`MetalBackground.render_to_texture`, or in the real app with `PUIKIT_BG_PROFILE=1`.

## Tuning notes

These sit behind a working file manager, so every scene is tuned to stay a backdrop: a
star crosses in roughly eight seconds, a constellation node orbits in about half a
minute, and nothing approaches full brightness. `speed=1.0` is the tuned look; themes
typically ask for `0.6`. `test_every_shader_stays_a_backdrop` enforces the floor of
this — the theme background must remain the dominant colour of the frame.

Each scene's tunables are constants at the top of its source with comments explaining
what breaks at the extremes — notably the starfield's `Z_NEAR`, which must stay well
above zero because the perspective divide would otherwise fling a star to infinity.
