# Earth theme — implementation

The **Earth** theme puts a real-time view of the planet from orbit behind the
file panes: textured surface and clouds, single-scattering atmosphere, a sun
that shrinks and reddens behind the limb, stars, a slow camera between composed
shots, and lens looks — paired at random into hundreds of scenes. User-facing behaviour is in
[`doc/COLOR_SCHEMES_FEATURE.md`](../COLOR_SCHEMES_FEATURE.md#the-earth-scene).
It started from a WebGL2 prototype; this page records how it was brought into
the background pipeline and why.

| Where | What |
|---|---|
| `xefm/background_earth.py` | The scene (GLSL), its per-frame passes, shot table, lens presets, `earth_scene()` / `earth_graph()` (drawn) and `earth_shader()` (the reference it is checked against) |
| `xefm/background_graph.py` | The render graph a scene's fullscreen steps become: the shared pass block, one pipeline per entry, `build()` |
| `xefm/background_lens.py` | The lens passes and `Look` — see [BACKGROUND_LENS_SYSTEM.md](BACKGROUND_LENS_SYSTEM.md) |
| `xefm/background_shaders.py` | `SHADER_KINDS["earth"]` (`Scene` fields, `is_graph`) and the `SCENE_OPTIONS` registry |
| `xefm/app.py` | `_resolve_background` (scene options), the `Earth` theme spec |
| `xefm/assets/earth/` | `day.jpg`, `clouds.jpg`, `relief.jpg`, `SOURCES.md` |
| `tools/make_earth_textures.py` | Downloads the NASA sources and builds the three maps |
| PuiKit `puikit/background.py` | `ShaderTexture`, `Target`, `Pass`, the seed uniforms |
| PuiKit `backends/_bg_textures.py`, `_bg_graph.py` | Off-thread texture decode; the pass graph |
| PuiKit `backends/_metal.py`, `_d3d_shader.py` | Texture upload, targets and passes per backend |

## What PuiKit gained

Additions to `Shader`, all appended with defaults that reproduce the old
behaviour (PuiKit's additive recipe). PuiKit's `docs/backgrounds.md` §3.1–3.2
is the reference; in short:

- **`textures: tuple[ShaderTexture, ...]`** — bound by position, texture *i*
  with its own sampler in slot *i* (`[[texture(i)]]`/`[[sampler(i)]]`,
  `t i`/`s i`). Per texture: `srgb`, `wrap_u`/`wrap_v`, `mipmaps`. Decoded by the
  OS decoder on a worker thread; until the upload the frame is the bare
  backdrop, and a failed load stays that way — the same outcome as a compile
  error. The web backend binds none and shows the backdrop. Passes name them
  (`ShaderTexture.name`): Earth's scene pass reads `day`, `clouds`, `relief`.
- **`seed`, `seed_prev`, `seed_mix` uniforms** — a whole number the backend
  draws when the background is set, and again once when the user comes back to
  a parked background (`backends/_bg_seed.py`), with the old one kept and an
  eased 0→1 mix over six seconds. A scene hashes `floor(time / period)` with the
  seed to pick what each period shows; the hash, `xefm_slot_hash`, is XeFM's.
- **`targets` and `passes`** — the scene as a sequence of draws through
  offscreen targets. The lens is XeFM's, built from them
  ([BACKGROUND_LENS_SYSTEM.md](BACKGROUND_LENS_SYSTEM.md)): the scene renders
  linear HDR into an RGBA16F target; a 6-level bloom pyramid, an optional
  streak, and one composite pass tone-map, grade, cap at `Look.level` (0.35 for
  Earth: no pixel above 35 % of white) and mix it over the backdrop by `opacity` ×
  idle fade.

### Why a separate lens, not `PostEffect`

`PostEffect` is confirmed whole-frame: macOS applies it as Core Image content
filters on the view that draws the UI, Windows as Direct2D effects over the
composed frame. Distortion, aberration and grain there would land on the file
names. A lens lives between the scene and the backdrop instead, so the two
compose — Earth uses a lens *and* the `drop_shadow` post effect — and the
existing `post_effect` theme key is untouched. Generalising `PostEffect` with a
target was rejected: its fields (`roll`, `drop_shadow`, the CI/D2D realization)
are about the output surface, and the lens's HDR contract with the scene has no
meaning there.

## Scenes: hundreds of them, chosen at random

A scene is a shot (13), a variant of it (12: variant 0 is the shot as
composed, the others move longitude, latitude, altitude, tilt, sun direction,
focal length, framing, the limb angle and the roll by fixed amounts hashed from
the shot and variant; the altitude, tilt and roll ranges are per shot, so the
low-orbit shots — `leo`, `horizon`, `ocean`, down to about 170 km — can turn the
horizon any way round) and a lens look (10) — 1,560 in all. The roll turns the
finished picture on the screen, after the sun and the limb framing are placed,
so a rolled scene is the same lit composition at a new angle. Each 49-second slot (31 s held, an 18 s move) hashes with the seed:
`h % LENS_COUNT` is the look, which the lens passes pick from the same hash;
`h / LENS_COUNT` picks shot and variant. So
the look and the camera change together without either side telling the other
anything per frame.

The seed is what makes it random across runs. PuiKit draws one on
`set_background`, so XeFM opens on a random scene. A background that parks owes
a new one, paid on the first tick at which the app is really in use again —
focused, recent input, not reduced motion. Paying it whenever the tick re-arms
was the first version and was wrong: a mouse crossing an unfocused window
re-arms the tick on every move, the tick parks again at once, and each of those
wakes cut to another scene. The change is not a bare cut either: it **dips**,
as a far move between scenes does (below). While `seed_mix` (eased in wall
time) is under a half the old seed's path shows, over a half the new one's,
and the picture fades out and back in around that middle; the lens switches
looks at the same dark moment (`XEFM_LENS_RESEED_WEIGHT`). The first version
blended the two seeds' poses by `seed_mix`, which swept from one arbitrary
composition to another in six seconds — the fastest motion the scene had.

### The camera path

The pose is twelve numbers (longitude, latitude, log altitude, tilt, frame
offset, log lens length, sun yaw and pitch, limb weight and angle, roll — log
altitude so the low orbits cannot dive in). Each scene contributes two knots:
it **enters** at its composition minus half its drift over the hold and
**leaves** at the composition plus half. The path is one monotone cubic
through all the knots (Hermite segments, tangents by the Fritsch–Butland
weighted harmonic mean of the neighbouring slopes, zero where they disagree):

- the hold is a slow, steady drift, and the move to the next scene starts from
  that drift and arrives at the next scene's — velocity is continuous at every
  knot (checked numerically: the mismatch falls with the finite-difference
  step);
- a component never turns back inside a segment (monotone); where the scene
  before and the scene after lie on opposite sides of this one, that component
  eases to a stop at the knot and turns, instead of flicking round;
- each scene's drift is pointed from the scene before toward the scene after,
  so the hold, the move in and the move out run the same way wherever they can.

**Flight or dip.** Flying every move was the previous design, and it was
too fast: two random scenes are typically half a planet and two radians of sun
apart, and covering that in 18 s swung the light across the disc at up to
~11°/s (sun yaw, 95th percentile of the move), rolled the frame at
~10°/s and changed altitude by a third every second. Now `gentle(x0, e1)`
checks the move's average speed over `TRANSITION` against a calm limit per
axis (`GENTLE_*`: ground angular speed under the camera at the lower altitude,
log altitude, tilt, pan, zoom, sun yaw and pitch, limb weight, roll and the
limb angle where it is framed). A move under all of them is flown as before.
Any other **dips**: the scene keeps drifting from its exit knot as the picture
fades out, the path cuts at the move's dark middle, and the next scene fades in
drifting into its entry knot. A knot next to a dip takes the scene's own drift
as its tangent, so the hold on either side of a dip is a straight drift and the
velocity is still continuous wherever the picture shows. The fade is short —
`DIP_FADE` = 2 s of scene clock either side of `DIP_DARK` = 0.25 s of dark
(the first cut faded over ~7 s each side and read as sluggish) — so the scene
holds at full brightness for the rest of the move. The fade stops the
exposure down as well as scaling it (`DIP_STOPS`) — a plain scale left the
sun burning through until the last moment — and the fragment returns black
without rendering in the dark. The lens changes look at that middle
(`XEFM_LENS_WEIGHT` → `earth_look_weight`, which reruns the gentle test for
the slot), not over the whole move, so a look never morphs on screen during a
dip.

Measured on a Python port of `path_at` over ~1,700 transitions: about 3 % are
flown; the fastest moments anywhere are now ground ~0.034 rad/s, sun
~0.015 rad/s, roll ~0.02 rad/s.

**Drift scales with altitude.** The drift round the planet was the same
0.3–0.6°/s at every altitude, which from a low orbit (0.03 earth radii up)
swept the ground past the camera at ~20°/s. Longitude and latitude drift are
now scaled by `min(1, altitude / GROUND_REF)`, so below 0.9 earth radii the
ground crosses the view at the rate it does from there (~0.7°/s).

Two earlier versions explain the design. Blending two moving poses with a
smoothstep left the transition ending at full deceleration straight into a
drift that could point the other way — a visible bounce. Slow sines for the
drift stopped at their turns and read as no motion on a dark disc; the drift is
linear in each hold, and includes a pan, a zoom and a roll so it shows whatever
the shot holds.

Each slot's evaluation needs the compositions of five scenes (k−2…k+2: the
knots of k−1…k+1 and the drift headings that place them), all a few dozen
operations per pixel, small beside the atmosphere.

### Two-slot scenes: `approach`, `departure` and `sunrise`

Most shots are a composition with a small random drift. Two are scripted
moves that need longer than a slot: `approach` falls from ~2 earth radii
above northern India into the clouds in low evening sun, then tilts up to the
horizon as the sun sets; `departure` climbs from ~250 km over Africa to ~7
earth radii, tilting from the horizon down to nadir and rolling ~40° as the
lit disc shrinks; `sunrise` holds a low-orbit horizon over the Pacific while
the sun climbs from 4° below the visible horizon to 10° above it (its yaw and
pitch both move, `SHOT_DYAW`/`SHOT_DSPITCH`). Each takes two slots (~100 s at `speed` 1), the hold of the
first, a flown move, and the hold of the second.

- **The table.** A two-slot scene is two columns at the end of the shot
  arrays, one per half (`SHOT_PART` 1 and 2; `REGULAR_SHOTS` one-slot columns
  come first). Each half is a straight run about its composition:
  `SHOT_DALT`/`SHOT_DPITCH`/`SHOT_DYAW`/`SHOT_DSPITCH`/`SHOT_DROLL` per second replace the
  random drift entirely (`SHOT_ROLL` is the composed roll), so the halves'
  knots line up. The numbers come from keyframes at scene times 0, 31, 49 and
  80 s (the two holds' ends): half A's composition is the midpoint of its
  first two, its drift their slope, and so on.
- **Picking.** A two-slot scene starts on an even slot and the odd slot after
  it is its second half; an odd slot whose own pick would start one re-picks
  among the one-slot shots (`pick(slot, seed, alone)`). The halves share the
  first column's variant hash (`family`), so their jitter is the same.
- **The join is always flown,** whatever the `GENTLE_*` limits say: the halves
  are designed to meet, and the Fritsch–Butland tangents ease the descent to
  a stop and the tilt in from rest across it.
- **One look for the scene.** The lens asks `XEFM_LENS_SLOT(k, seed)` which
  slot's look to show; a second half answers its first half's slot.
- `scene_at()` in Python mirrors `scene_of`, for the tests.

### The sun is set against the untilted camera

The sun used to be placed relative to the camera's view, tilt included, so
tilting the camera swung the light across the planet — a flown move between a
nadir shot and a horizon shot turned the sun with it, and the `approach` tilt
would have relit the ground as it rose. It is now placed against the camera
before its tilt (`-d`, `rt`, `upT`): yaw from the earth's centre toward the
right, pitch toward the horizon the camera tilts to. The one-slot shots'
`SHOT_YAW`/`SHOT_SPITCH` were converted so each composes exactly as before;
only a variant's tilt jitter no longer moves its sun.

### No telephoto on the limb

There were three more shots: `night` (the dark limb through a 2.5 lens,
airglow), `limb` (the day limb through a 5 lens from low orbit) and `eclipse`
(16 earth radii out, a 4.5 lens, the sun behind the disc). They were removed
on the user's call: watched from far off, the horizon through a long lens shows
nothing you can name, and it magnifies the simulation's limits — the shell
clouds, the few-pixel airglow line, the banding in the air — instead of hiding
them. Two of the three were also all night (below).

### Day and night on screen

Measured on a Python port of `composition` and `camera` (every pixel classed as
lit ground, night ground or space by the sun's elevation where its ray meets
the ground, twilight down to about −6° counting as lit; scenes drawn with
`scene_at` over 59 seeds × 120 slots, so the two-slot scenes and the variants
weigh as they do on screen). Earlier, `dawn`, `horizon` and `crescent` had
already been relit; still, **24 %** of the time showed less than 3 % lit ground
— `crescent` was a sliver (3 % of the frame), and `rise`, `night`, `eclipse`
and the first half of `sunrise` none at all.

With the telephoto shots gone and `crescent`'s sun turned further round
(`SHOT_YAW` 0.803 → 1.3, about half the disc lit), that is **11 %**: `rise`
and the first half of `sunrise`, both kept for what the dark shows. The mean
frame is now about 40 % lit ground, 14 % night ground and 46 % space. The
space is the full-disc shots (`day`, `crescent`, `polar`, the end of
`departure`) and the black above a low-orbit horizon, left as composed.

## Everything is a function of `time`

The backend advances a shader without XeFM, so the prototype's CPU-side
smoothing could not come along. The shot table is constant arrays in the
shader; the scene in view is the slot's hash (above), the camera follows the
path above, and the lens blends the two looks over each slot's last
`TRANSITION` seconds, the same seconds the camera travels (or, in a dip,
switches at its dark middle). The `rise` shot's limb oscillation, the in-scene
drift, the earth's spin, cloud drift and the hand-held "breath" are closed-form
in `time`.
The camera is computed once a frame, into a tiny target the scene pass reads
(see Performance, "Once a frame"); it stays a closed form of `time` and the
seeds, never a uniform handed in.

A per-frame uniform provider in PuiKit was the alternative. It would have
broken the "a scene is just a shader" model (and the parked/idle logic, which
only scales `time`) for no visual gain.

**Static options** (shot, cloud height, exposure, the number of looks, the
slot timing) are baked into the source as constants by `earth_shader()` when
the theme resolves, the looks among them (a table the lens passes read). The
render graph that is drawn now (below) feeds them as data instead. A
generic params uniform block was the alternative; baking keeps
PuiKit's uniform contract unchanged, lets the compiler fold a fixed shot, and
the recompile happens once per theme apply, where a compile happens anyway.
`SCENE_OPTIONS` maps a scene to its option keys and builder, so a second scene
with options is a registry entry, not a branch in `_resolve_background`.

## A render graph (route A, Earth first)

Earth is drawn as a PuiKit `Scene(graph=)`: a `RenderGraph`, data every GPU
backend runs (Metal, Direct3D 11, WebGL2, Android GL ES) from one GLSL source,
with no per-frame Python. It was the first of XeFM's themes moved off
`Shader`; every scene has followed in the same shape
([BACKGROUND_ANIMATIONS_IMPLEMENTATION.md](BACKGROUND_ANIMATIONS_IMPLEMENTATION.md#every-scene-a-render-graph-route-a)).
`is_graph()` tells a graph entry from a `Shader` one and `_resolve_background`
builds a `Scene` for a graph. A graph has no `ink` uniform: one that follows the theme's colours
declares `ink` / `backdrop` parameters, which `_resolve_background` fills
(`background_graph.theme_params`; Blocks does, Earth draws in its own).

- **Steps.** `background_graph.build()` turns the scene's fullscreen steps into
  passes: one pipeline per entry and target format, the entry chosen by a
  define (`XEFM_ENTRY`) over the same source, a fullscreen triangle as the
  vertex stage. Every pass gets the `XefmPass` block at binding 0 (the old
  pass uniforms: resolution, time, seeds, the target's size and slice,
  `pass_params`). The steps are `earth_shader`'s passes, in order: the two
  bakes (`when="once"`), the camera, the two atmosphere LUTs, the scene, then
  the lens chain (`background_lens.lens_graph`) ending on the screen.
- **Inputs at fixed bindings.** The maps and the frame targets sit at
  bindings 1-8 (`EARTH_INPUTS_GRAPH`), the lens's inputs at 13-15. PuiKit's
  reflection lists only what an entry point uses, so a pass binds just its
  own inputs even though every pass shares one source.
- **Options as data, not source.** A shader bundle (precompiled for Android
  and for Windows without the shader tools) needs a source that does not vary
  per theme. So `shot`, `clouds` and `exposure` are the graph's parameters, in
  the `EarthOptions` block at binding 11, and the looks (`lens`, `brightness`)
  are a uniform buffer, `LensLooks` at binding 12 (up to `LENS_MAX_LOOKS`
  looks). Only the lens choice changes the graph's shape (whether a streak
  pass exists); the source is the same for every theme.
- **The screen output is premultiplied.** The composite writes `col * a, a`;
  PuiKit mixes it over the backdrop by `opacity` and the idle fade.
- **XeFM Pocket's variant** (`XEFM_LENS_MONO_BLOOM`) is a define ahead of the
  source: `background_experiment.apply` rebuilds the graph with it
  (`earth_scene(defines=)`), a second fixed source for the bundle.

- **The precompiled bundle.** XeFM Pocket and the packaged macOS and Windows
  apps have no shader tools, so the graph's stages ship compiled:
  `tools/make_shader_bundle.py` (`make shader-bundle`) writes
  `xefm/assets/shaders/bundle.zip` - every graph scene, its Pocket variant,
  and the fallback pipelines a GL ES client builds when it cannot render to
  HDR targets - as PuiKit's bundle format, a zip of translated sources. It
  is made by the builds that ship it and never committed: `make build` (the
  wheel, every target), `android_app/build.sh` (ESSL only, `--targets essl`),
  `macos_app/build.sh` (MSL only, `--targets msl`), and for the Windows
  packages `make release-shader-bundle` (HLSL, attached to the GitHub Release,
  which `build.ps1` downloads). A package carries only the target its one
  backend draws with (each app is started with `--backend gui`): the macOS
  build makes its own and ignores the checkout's, and `fetch_shader_bundle.py`
  rewrites whichever bundle it takes to HLSL alone;
  `background_graph.load_bundle()` reads it before the first graph scene
  reaches a backend. `test_background_graph.py` checks it holds every stage
  when it is there.

`test_background_earth.GraphParity` renders the graph and `earth_shader()` on
Metal, default and non-default options, and holds them within 2/255.
`earth_shader()` stays, in `LEGACY_KINDS`, as that reference.

## Port notes (GLSL prototype → MSL → HLSL → GLSL)

The scene was ported to MSL and HLSL first and is GLSL again now (#1138): its
GLSL was made from the HLSL with the comments kept, and PuiKit translates it for
Metal and Direct3D. The notes below are from the first port; they still say
why the source looks as it does.

- `out vec3 trans` → `thread float3 &trans` (MSL) / `out float3` (HLSL).
- `mat3` rotations replaced by `rot_y`/`rot_x` on vectors — sidesteps
  column- vs row-major entirely.
- Textures: `texture()` → `sample(s, uv, level(l))` / `SampleLevel`. The level is
  **computed** from the pixel's footprint on the sphere (`lod_for`), not taken
  from derivatives: derivatives jump at the date-line seam and are illegal in
  HLSL loops.
- `pow(tex, 2.2)` dropped: the day map is an sRGB texture, decoded by the
  sampler.
- Reversed `smoothstep(hi, lo, x)` rewritten as `1 - smoothstep(lo, hi, x)`.
- HLSL: scalar `float3(x)` constructors spelled out; `lit` (an intrinsic) renamed
  `sunlit`; textures/samplers are globals.

`test_background_earth.py` checks the shot table and the baked options, and that
the scene pass's inputs are the slots its source names.

## Performance

Measured on an Apple M5 (10-core GPU) **on battery in Low Power Mode** — a worst
case — as sustained wall time per frame with the GPU kept busy:

| | 1440×900 | 2160×1350 |
|---|---|---|
| Earth, before tuning | 11–14 ms | 18–23 ms |
| Earth, shipped | 8–11 ms | 15–20 ms |
| lens chain alone (`clean`) | ~4 ms | ~7 ms |

Levers taken:

- **Analytic light depth.** The 6-step march toward the sun from every one of
  the 14 view samples was replaced by Schüler's Chapman-function approximation,
  with an explicit ground-shadow test. Visually indistinguishable.
- **Milky Way gated to its band.** Its two 5-octave fbm calls were a third of
  the frame on sky pixels; they now run only where the band is visible.
- **`resolution_scale` 0.5.** At 0.5 vs 0.75 upscaled to Retina, the surface is
  indistinguishable (the maps, not the render, limit detail); it halves the
  cost. A 1440×900-point window on a 2× display renders 1440×900. It is set as
  `pixel_density` 1.0 too, so a standard display renders the same one pixel per
  point instead of half that (Blocks likewise, 1.5; Crystal is left at its scale
  — at Retina's density it would take a standard display's GPU its whole frame).
- **`idle: "freeze"`.** Earth is a picture: when the app parks the animation it
  coasts to a stop and holds the shot, and nothing — scene or lens chain — is
  drawn while parked.

### Once a frame (#1138)

XeFM Pocket's handheld version became the scene: what is the same for every
pixel is computed in passes ahead of the scene pass (`earth_shader`'s
`_FRAME_PASSES`) and read back.

- **The camera** (`xm_camera`, a 10 x 1 target): shot picking, the spline
  through the poses and the dips were a third of the frame per pixel. Each float
  is stored as high and low half-float halves, so it keeps float precision.
- **The atmosphere** (`xm_atmo`, two 256 x 128 LUTs, in-scatter and
  transmittance over view directions): the camera is one point a frame, so the
  14-step march depends on the direction alone. The angle is split at the limb,
  denser toward it, so the planet's edge never blends across.
- **The Milky Way** (`xm_milky_bake`, once): its two fbm calls depend on the
  direction alone; baked into an equirectangular tile one column wider than its
  period, so the clamped fetch wraps without a seam.
- **The sun's transmittance** (`xm_trans_bake`, once): over height and the sun's
  angle above the horizon, so the ground's shadow stays a clean edge.

On Apple silicon 3.3 -> 2.0 ms at a 1440 x 900 Retina-sized window; in the
Windows VM (Direct3D 11) 12.8 -> 7.2 ms. It looks the same but for a thin line
along the limb. XeFM Pocket also reads the bloom once, without its colour fringe
(`XEFM_LENS_MONO_BLOOM`, `background_experiment.POCKET_DEFAULTS`).

Not taken (yet): fewer view samples, a reduced-rate bloom.

Measuring: render offscreen with `MetalBackground._encode`, commit 60 frames
back to back and divide wall time — per-buffer `GPUStartTime`/`GPUEndTime`
overlaps when pipelined, and a single frame measures the GPU waking up.

## Assets

NASA Earth Observatory imagery (no copyright restrictions; credit in
`xefm/assets/earth/SOURCES.md`), built by `tools/make_earth_textures.py`:

| File | Size | Bytes |
|---|---|---|
| `day.jpg` | 4096×2048 | ~0.9 MB |
| `clouds.jpg` | 4096×2048 | ~2.2 MB |
| `relief.jpg` | 2048×1024 | ~0.5 MB |

`relief.jpg` packs the slope (R east, G north; a tangent-space normal's x/y)
and the ocean mask (B), saved without chroma subsampling. Every map is RGB
because the OS decoders hand back 32-bit pixels only. They ship as package data
(`assets/*/*` in `pyproject.toml`); the macOS and Windows app builds copy the
whole `xefm/` tree. About 3.6 MB added to the wheel and app packages; GPU memory
with mips is about 100 MB.

## Legibility and palette

The scene ignores `ink` — it is physically coloured — and uses `backdrop` as
what the lens mixes it over. The theme keeps text readable with `opacity` 0.72
for surfaces, a `drop_shadow`, and the scene's brightness ceiling (`Look.level`
0.35, lowered from 0.5 on 2026-11-21): whatever the shot and the look, no background pixel is brighter than 35 % of
white, which a test asserts over the brightest shots and looks. That replaced an
earlier `opacity` 0.85 / `exposure` 0.85 trim, which still let the glint and the
gain of the old night-vision look through.

## The looks

The Earth looks never narrow the view: every one has `vignette` 0, and none
uses `letterbox`, `scope`, `curvature` or a strong `distortion` (a fisheye's
barrel pulls the corners off the frame, which `lens_in_frame` blacks out).
The picture is behind the panes and should reach every edge of them; those
`Look` fields stay in `background_lens` for other scenes. The grey `mono` look
was replaced: a grey Earth reads as the Moon. Its replacements, `cyanotype`
(all Prussian blue) and `night-vision` (all green, gain 2.4), were dropped
on 2026-12-10: tinting the whole picture one colour flattened the clouds into
the oceans and read as a flat disc. They became `duotone` (no saturation,
split toned: navy shadows, cream lights, contrast 1.35), which keeps the
blue print's idea with the range of a print, and `bleach` (saturation 0.45,
contrast 1.3, as bleach-bypass film). The old names open them
(`LENS_ALIASES`), so a theme naming one keeps working; they are not in the
`"auto"` cycle, which has the same ten looks as before. `vivid`
(saturation 1.65) takes the place of `fisheye`.

## Built in, not an extension

An extension cannot contribute a shader with textures today without either
passing PuiKit types through the public API (which the `user_api` firewall
forbids) or a new `@preview` contribution point for scenes plus assets. Shipping
it in the core needed neither; the cost is ~3.6 MB of package data.

## Open items

- Hand check in the desktop app on macOS and Windows: theme switch latency
  (textures decode off-thread), live resize, idle freeze, each lens.
- Windows GPU cost on a typical iGPU.
- The render graph checked so far (2026-12-09): Metal (pixel parity with the
  Shader), WebGL2 in Chrome on ANGLE/Metal (parity), XeFM Pocket in the
  emulator (from the bundle, 30 fps), Direct3D 11 in the Windows VM (from the
  bundle, no tools). Real handhelds not yet. The Windows packages take the
  bundle from the GitHub Release (WINDOWS_APP_BUILD_SYSTEM.md, Step 4d); the
  first real Windows build from it has not been run.
