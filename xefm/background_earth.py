"""The Earth background scene: the planet from orbit, lit by a physically based
atmosphere and filmed through a choice of lenses.

Every other scene in ``xefm.background_shaders`` is procedural motion anchored on
the theme's ``ink``. This one is a picture: real surface, cloud and relief maps
(``xefm/assets/earth``, from NASA — see ``SOURCES.md`` there), single-scattering
Rayleigh and Mie air, three parallax cloud shells, a sun that reddens and shrinks
as it slides behind the limb, a star field, and a slow camera moving between
composed shots. It is physically coloured, so it **ignores** ``ink``; the theme's
``backdrop`` is still what it is mixed over (by the lens pass) and what it fades
to. The night side carries no city lights, by design.

**Textures and a lens.** It samples three textures (``Shader.textures``: day,
clouds, relief) and it returns *linear HDR* — the sun is thousands of times
brighter than the ground — which the lens passes of ``xefm.background_lens``
tone-map, grade and mix over the backdrop. The lens is part of the scene, not an
option: without it the HDR would clip. Which look is a theme choice
(:data:`LENSES`).

**Hundreds of scenes, chosen at random.** A scene is a shot (:data:`SHOTS`), one
of ``VARIANTS`` compositions of it (variant 0 is the shot as composed; the others
move the longitude, latitude, altitude, tilt, sun, lens length, framing and roll
by fixed amounts drawn from a hash, the low orbits turning the horizon any way
round), and a lens look — 13 x 12 x 10 = 1,560. Each ``SHOT_SECONDS`` slot of the
clock hashes, with PuiKit's ``seed`` uniform, to one of them:
``xefm_slot_hash(slot, seed)`` modulo the number of looks is the look (the lens
passes take it the same way), and the rest picks the shot and variant. PuiKit draws a new seed when the background is set and once each time
the user comes back to it after it parked, so XeFM opens on a random scene and
dips into a fresh one on a return (``seed_prev``/``seed_mix``).

**Everything moves as a function of ``time``** (and the seeds). The backend
advances a shader without XeFM's involvement, so there is no per-frame CPU state:
the camera follows one path through all the scenes (``path_at``). Each scene
drifts steadily while it holds — round the planet no faster, low down, than the
ground can cross the view without racing. Where the next scene is close enough
to reach without moving faster than a calm limit on every axis (``GENTLE_*``),
the move flows out of that drift and into the next scene's, a monotone cubic
through the scenes' entry and exit poses, while the lens blends the looks over
it; anywhere else the move **dips** — the picture fades out with the scene still
drifting, cuts in the dark (where the lens changes look too), and fades in on
the next one already moving. Nothing on screen — the camera, the sun's angle,
the roll — ever moves faster than a scene's own drift or that limit.
The sun's dip behind the limb in the ``rise`` shot and the earth's spin are
closed-form in ``time`` too. Per-theme options (which shot, which looks, cloud
height, exposure) are constants baked into the source when the theme is applied
(:func:`earth_shader`).

What is the same for every pixel is worked out once a frame, in small passes
ahead of the scene pass, and read back: the camera (a closed form of time and
the seeds, never handed in as uniforms, so "a scene is a shader" stays true),
the atmosphere's scattering over view directions, and -- once, at the start --
the Milky Way and the sun's transmittance through the air. Each block says why
in the source. This was the handheld version first (XeFM Pocket); it looks the
same and costs less on every GPU (#1138).

**One source.** The scene is GLSL alone; PuiKit translates it for Metal and
Direct3D (``xefm.background_lens``, "One source"). The web backend binds
neither textures nor passes, and PuiKit draws the plain backdrop there.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from puikit.background import Pass, ShaderTexture, Target

from .background_lens import Look, lens_shader

#: The textures, in the scene pass's slot order — day (sRGB colour), clouds
#: (grey coverage in red), relief (slope east/north in red/green, ocean mask in
#: blue). See ``tools/make_earth_textures.py``.
ASSET_DIR = Path(__file__).resolve().parent / "assets" / "earth"
TEXTURES = (
    ShaderTexture(str(ASSET_DIR / "day.jpg"), srgb=True, name="day"),
    ShaderTexture(str(ASSET_DIR / "clouds.jpg"), name="clouds"),
    ShaderTexture(str(ASSET_DIR / "relief.jpg"), name="relief"),
)

#: Shot names. ``auto`` (or ``None``) picks one at random per scene; a name
#: holds that one shot. The first ten are scenes of one slot, in the order of
#: the shader's shot arrays; the rest are scripted scenes of two slots
#: (:data:`LONG_SHOTS`), a pair of columns each.
SHOTS = ("day", "dawn", "crescent", "leo", "terminator", "glint", "rise", "polar",
         "horizon", "ocean", "approach", "departure", "sunrise")
REGULAR_SHOTS = 10
LONG_SHOTS = len(SHOTS) - REGULAR_SHOTS
VARIANTS = 12          # compositions per shot, as in the shader

#: The table column each shot name starts at (a two-slot scene's first half).
SHOT_COLUMNS = {name: i if i < REGULAR_SHOTS else REGULAR_SHOTS + 2 * (i - REGULAR_SHOTS)
                for i, name in enumerate(SHOTS)}


def scene_at(slot: int, seed: float, lens_count: int, shot: int = -1) -> "tuple[int, int]":
    """What the shader's ``scene_of`` returns: the table column and the variant
    a slot shows (for tests and documentation — the GPU is what draws)."""
    from .background_lens import slot_hash

    def pick(k, alone):
        h = slot_hash(k, seed) // lens_count
        n = REGULAR_SHOTS + (0 if alone else LONG_SHOTS)
        j = h % n
        col = j if j < REGULAR_SHOTS else REGULAR_SHOTS + 2 * (j - REGULAR_SHOTS)
        return col, (h // n) % VARIANTS

    def first_half(col):
        return col >= REGULAR_SHOTS and (col - REGULAR_SHOTS) % 2 == 0

    odd = slot % 2 == 1
    if shot >= 0:
        return (shot + 1 if first_half(shot) and odd else shot), 0
    if odd:
        col, var = pick(slot - 1, False)
        if first_half(col):
            return col + 1, var
        return pick(slot, True)
    return pick(slot, False)

#: Lens looks, by the name a theme's ``lens`` option uses. Pure data
#: (``background_lens.Look``); the thresholds are tuned to this scene's radiance
#: (exposure 1).
#:
#: None of them narrows the view: no vignette, no letterbox bars, no eyepiece
#: mask, no rounded tube corners and no fisheye (whose barrel pulls the corners
#: off the frame). The picture sits behind the panes and should reach every
#: edge of them. There is no grey monochrome either — a grey Earth reads as the
#: Moon — so the one-colour look is a split tone (``duotone``: navy shadows,
#: cream lights), ``bleach`` mutes the colour under a hard contrast, and
#: ``vivid`` goes the other way, pushing the colour up. Tinting the whole
#: picture one colour was tried and dropped (2026-12-10): ``cyanotype`` (all
#: Prussian blue) and ``night-vision`` (all green, at 2.4x gain) flattened the
#: clouds into the oceans; those names now open the two looks that replaced
#: them (:data:`LENS_ALIASES`).
LENSES: "dict[str, Look]" = {
    "clean": Look(vignette=0.0),
    "aberration": Look(aberration=0.018, vignette=0.0, bloom=0.45),
    "duotone": Look(saturation=0.0, mono_tint=(0.75, 0.88, 1.08), contrast=1.35,
                    shadow_tint=(0.55, 0.75, 1.3), highlight_tint=(1.2, 1.08, 0.88),
                    grain=0.2, vignette=0.0, bloom=0.4),
    "vivid": Look(saturation=1.65, contrast=1.12, bloom=0.4, vignette=0.0,
                  shadow_tint=(0.92, 0.98, 1.1)),
    "film": Look(halation=0.9, grain=0.32, vignette=0.0, saturation=0.88, contrast=1.08,
                 bloom=0.45, aberration=0.002, shadow_tint=(0.86, 0.97, 1.08),
                 highlight_tint=(1.08, 1.0, 0.88)),
    "anamorphic": Look(streak=1.0, bloom=0.5, aberration=0.003, ghosts=0.3,
                       vignette=0.0, threshold=1.2),
    "flare": Look(ghosts=1.0, bloom=0.65, aberration=0.004, vignette=0.0, threshold=1.2),
    "crt": Look(scanlines=1.0, aberration=0.004, bloom=0.7, saturation=1.1, grain=0.2,
                vignette=0.0, contrast=1.1, threshold=1.0),
    "infrared": Look(color_matrix=(0.1, 1.3, -0.5, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0),
                     saturation=1.15, contrast=1.1, bloom=0.4, grain=0.15, vignette=0.0),
    "bleach": Look(saturation=0.45, contrast=1.3, highlight_tint=(1.05, 1.02, 0.96),
                   grain=0.2, vignette=0.0, bloom=0.4),
}

#: Names of looks that were replaced, and the look each now opens, so a theme
#: that names one keeps working. Not in the ``"auto"`` cycle.
LENS_ALIASES = {"cyanotype": "duotone", "night-vision": "bleach"}

#: The defaults a theme gets for the options it does not name. ``"auto"`` lets
#: every look come up, one per scene.
DEFAULT_LENS = "auto"
DEFAULT_CLOUDS = 3.0
DEFAULT_EXPOSURE = 1.0
#: The ceiling of the picture, as a fraction of white: file names sit on it, so
#: by default no pixel of it is brighter than 35% of white, whatever the shot and
#: the look (``Look.level``).
DEFAULT_BRIGHTNESS = 0.35

#: How long each scene holds on the scene clock (speed applied), and how much of
#: that is the move into the next (a flight or a dip). Baked into the shader and
#: handed to the lens, so the camera and the look change together.
SHOT_SECONDS = 49.0
TRANSITION = 18.0

#: The header :func:`earth_shader` prepends — the per-theme options as constants.
_OPTIONS = """
// --- per-theme options (baked by xefm.background_earth.earth_shader) ---------
const int   SHOT     = {shot};     // -1 picks at random; else one shot
const float CLOUD_H  = {clouds};   // cloud height exaggeration (1 = real ~14 km)
const float EXPOSURE = {exposure};
const int   LENS_COUNT = {lens_count};   // looks in the lens cycle (1 = fixed)
const float SHOT_SECONDS = {period};     // how long each scene holds
const float TRANSITION   = {transition}; // the move to the next, within those
"""

#: What the passes read, by name: the three maps, then the targets of the
#: passes ahead of the scene pass. For a ``Shader`` (PuiKit's pass form) the
#: name's ``puikit_s<N>_`` is its input slot.
_INPUTS = ("day", "clouds", "relief", "xmcam", "xmati", "xmatt", "xmmw", "xmtr")
EARTH_INPUTS_SHADER = "".join(f"uniform sampler2D puikit_s{i}_{n};\n"
                              for i, n in enumerate(_INPUTS))
#: ... and for a render graph: binding N + 1 (0 is the pass block).
EARTH_INPUTS_GRAPH = "".join(f"layout(set = 0, binding = {i + 1}) uniform sampler2D "
                             f"puikit_s{i}_{n};\n" for i, n in enumerate(_INPUTS))

#: The per-theme options in a render graph: parameters (``shot``, ``clouds``,
#: ``exposure``) in a block at binding 11, so the source is the same whatever
#: a theme sets; the look count is the lens table's.
_OPTIONS_GRAPH = """
// --- per-theme options (xefm.background_earth.earth_graph's parameters) ------
layout(std140, set = 0, binding = 11) uniform EarthOptions {{
    int   SHOT;       // -1 picks at random; else one shot
    float CLOUD_H;    // cloud height exaggeration (1 = real ~14 km)
    float EXPOSURE;
}};
#define LENS_COUNT LENS_LOOK_COUNT
const float SHOT_SECONDS = {period};     // how long each scene holds
const float TRANSITION   = {transition}; // the move to the next, within those
"""

EARTH_BODY = """
// --- tunables ---------------------------------------------------------------
const float PI          = 3.14159265;
const float RE          = 6360.0;     // ground radius, km
const float RA          = 6420.0;     // top of the atmosphere, km
const float HR          = 7.994;      // Rayleigh scale height, km
const float HM          = 1.2;        // Mie scale height, km
const float BM          = 0.021;      // Mie scattering, 1/km
const float MIE_G       = 0.76;       // Mie anisotropy
const float AUREOLE_G   = 0.985;      // the very forward lobe that hugs the sun
const float SUN_I       = 22.0;       // sun irradiance, scene units
const float SUN_R       = 0.0065;     // drawn sun radius, rad (~1.5x true)
const float TILT        = 0.4091;     // axial tilt, rad
const float SPIN        = 0.0025;     // earth rotation, rad/s
const float CLOUD_DRIFT = 0.0009;     // cloud map drift, u per second
const float RELIEF      = 0.35;       // strength of the relief map
const int   VIEW_STEPS  = 14;         // atmosphere samples along the view ray
const int   SHOT_COUNT  = 16;         // table columns (below)
const int   REGULAR_SHOTS = 10;       // one-slot scenes, then the two-slot ones
const int   LONG_SHOTS  = 3;
const int   VARIANTS    = 12;         // compositions per shot; 0 is the shot as composed
// How far a variant may move from its shot: degrees, radians, a fraction. The
// altitude, tilt and roll ranges are per shot (the SHOT_*J arrays below): a low
// orbit can turn the horizon any way round, a full disc only leans a little.
const float JIT_LON     = 25.0;
const float JIT_LAT     = 8.0;
const float JIT_YAW     = 0.15;
const float JIT_SPITCH  = 0.06;
const float JIT_FOCAL   = 0.1;
const float JIT_OFF     = 0.04;
const float JIT_PHI     = 0.5;
// The move every scene makes while it holds, per second of the scene clock --
// each scene takes a speed between half and all of these. Its direction follows
// the way the camera is travelling, from the scene before toward the scene after,
// so that the move into a scene, the move within it and the move out of it run
// the same way wherever they can; where they cannot, the path turns smoothly
// (see path_at). Several at once, so the motion shows whatever the shot holds --
// a lit disc turns, a dark one drifts across the frame, grows and rolls.
const float MOVE_LON    = 0.6;        // degrees round the planet
const float MOVE_LAT    = 0.2;        // degrees
const float MOVE_ALT    = 0.012;      // log of the altitude: in and out
const float MOVE_PAN    = 0.0044;     // the planet across the frame, view heights
const float MOVE_ZOOM   = 0.006;      // log of the lens length
const float MOVE_YAW    = 0.003;      // the sun round the view, radians
const float MOVE_ROLL   = 0.006;      // the camera turning about its axis, radians
// Low over the planet the same turn round it sweeps the ground past many times
// faster than it turns a whole disc, so the drift round the planet (longitude
// and latitude) slows with the altitude below GROUND_REF earth radii: the
// ground never crosses the view faster than it does from there.
const float GROUND_REF  = 0.9;
// The fastest the camera may travel from one scene to the next, on average over
// the move, per second. A move under every one of these is flown; any other
// dips -- the picture fades out, cuts while dark and fades in, each scene
// carrying on with its own drift meanwhile (see path_at) -- rather than whip
// the planet or the sun round. GENTLE_GROUND is the ground's angular speed
// under the camera, rad/s, at the lower of the two altitudes.
const float GENTLE_GROUND = 0.03;
const float GENTLE_ALT    = 0.04;     // log of the altitude
const float GENTLE_PITCH  = 0.012;    // tilt from nadir, rad
const float GENTLE_PAN    = 0.01;     // the planet across the frame, view heights
const float GENTLE_ZOOM   = 0.02;     // log of the lens length
const float GENTLE_SUN    = 0.012;    // the sun round the view (yaw, pitch), rad
const float GENTLE_LIMB   = 0.005;    // into or out of the limb framing
const float GENTLE_ROLL   = 0.015;    // rad; the limb angle too, where it is framed
// The dip, in the middle of the move's TRANSITION: dark for DIP_DARK seconds
// either side of the cut, fading over DIP_FADE seconds before and after that
// (scene clock), and stopping down DIP_STOPS stops as it fades so the sun goes
// as the ground does. A reseed dips the same way, in seed_mix rather than
// seconds (it eases 0 to 1 over six seconds of wall time).
const float DIP_DARK    = 0.25;
const float DIP_FADE    = 2.0;
const float RESEED_DARK = 0.03;
const float RESEED_FADE = 0.3;
const float DIP_STOPS   = 4.0;
const float LIMB_PHI    = 0.55;       // where on the limb the sun meets it, rad
const float LIMB_AMP    = 0.026;      // how far it swings across the limb, rad
const float LIMB_PERIOD = 48.0;       // one dip and emergence, s
const float LIMB_AT_X   = 0.1;        // where that point sits on screen
const float LIMB_AT_Y   = 0.05;

const vec3 BR = vec3(5.8e-3, 13.5e-3, 33.1e-3);   // Rayleigh, 1/km

// The textures and targets the passes read: EARTH_INPUTS_SHADER or
// EARTH_INPUTS_GRAPH, ahead of this body.




// The shots: what the camera looks down on (lon, lat, degrees), its distance in
// earth radii, its tilt from nadir toward the horizon, where the earth sits in
// frame, the lens, and the sun. The sun is set against the camera before its
// tilt (yaw 0 = behind the earth, PI = behind the camera, pitch toward the
// horizon the camera tilts to), so tilting never swings the light across the
// planet. horizon and ocean are low orbits too: night below with the morning
// lit toward the horizon, and the daylit ocean seen obliquely. There is no
// telephoto on the limb from far off: through a long lens the horizon shows
// nothing you can name, and the simulation's limits with it. The *J columns
// are the variants' ranges.
//
// The first REGULAR_SHOTS columns are scenes of one slot each, in the order of
// SHOTS in background_earth.py. The rest are LONG_SHOTS scenes of two slots, a
// column per half (SHOT_PART 1 and 2): scripted moves, each half a straight run
// of SHOT_D* per second about its composition (roll SHOT_ROLL), the two halves
// joined by a flown move. approach falls from high above northern India in
// low evening sun and tilts up to the Himalaya on the horizon as the sun sets;
// departure climbs from low over Africa, tilting down and turning as the whole
// lit disc comes into view; sunrise watches the horizon from low orbit over the
// Pacific as the sun comes up over it and the ground lights.
//   columns: day dawn crescent leo terminator glint rise polar horizon ocean
//            | approach x2, departure x2, sunrise x2
const float SHOT_LON[16] = float[16](20.0, 150.0, -40.0, 82.0, -68.0, -155.0, 120.0, 10.0, 100.0, -140.0, 85.0, 85.0, 30.0, 30.0, 140.0, 140.0);
const float SHOT_LAT[16] = float[16](5.0, 10.0, 0.0, 22.0, -18.0, 8.0, 5.0, 72.0, 10.0, -10.0, 25.0, 25.0, 0.0, 0.0, 20.0, 20.0);
const float SHOT_DIST[16] = float[16](3.1, 1.55, 3.3, 1.04, 1.9, 2.4, 3.0, 2.5, 1.03, 1.05, 1.6376, 1.045, 1.1003, 2.7333, 1.0414, 1.0462);
const float SHOT_PITCH[16] = float[16](0.0, 0.55, 0.0, 1.18, 0.2, 0.1, 0.0, 0.15, 1.3, 0.95, 0.0, 0.625, 0.75, 0.06, 1.25, 1.25);
const float SHOT_OFFX[16] = float[16](0.0, 0.05, 0.0, 0.0, -0.08, 0.12, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
const float SHOT_OFFY[16] = float[16](0.0, -0.05, 0.02, 0.0, 0.0, -0.04, 0.0, 0.05, 0.05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
const float SHOT_FOCAL[16] = float[16](1.25, 1.0, 1.15, 0.85, 1.1, 1.15, 1.6, 1.15, 0.9, 0.9, 1.0, 1.0, 1.0, 1.0, 1.1, 1.1);
const float SHOT_YAW[16] = float[16](2.55, 0.995, 1.3, 1.563, 1.574, 2.759, 0.3, 1.947, 1.382, 2.909, 1.7773, 1.535, 2.751, 2.751, 0.6116, 0.9798);
const float SHOT_SPITCH[16] = float[16](0.22, 0.968, 0.27, 0.908, 0.122, 0.187, 0.1, 0.298, 0.864, -0.427, 0.9, 0.9, 0.41, 0.41, 1.2113, 1.3146);
const float SHOT_LIMB[16] = float[16](0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
const float SHOT_ALTJ[16] = float[16](0.15, 0.2, 0.15, 0.45, 0.2, 0.15, 0.1, 0.15, 0.4, 0.4, 0.15, 0.15, 0.15, 0.15, 0.1, 0.1);
const float SHOT_PITCHJ[16] = float[16](0.06, 0.12, 0.06, 0.18, 0.1, 0.08, 0.0, 0.1, 0.12, 0.2, 0.05, 0.05, 0.05, 0.05, 0.04, 0.04);
const float SHOT_ROLLJ[16] = float[16](0.5, 0.6, 0.5, 3.1416, 0.6, 0.5, 0.4, 0.8, 3.1416, 3.1416, 0.5, 0.5, 0.8, 0.8, 0.4, 0.4);
const float SHOT_ROLL[16] = float[16](0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.125, 0.525, 0.031, 0.129);
const float SHOT_DALT[16] = float[16](0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -0.0742, -0.0129, 0.0581, 0.0581, 0.00226, 0.00226);
const float SHOT_DPITCH[16] = float[16](0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0306, -0.0258, -0.0039, 0.0, 0.0);
const float SHOT_DYAW[16] = float[16](0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -0.00494, -0.00494, 0.0, 0.0, 0.00521, 0.01015);
const float SHOT_DSPITCH[16] = float[16](0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.00245, 0.00168);
const float SHOT_DROLL[16] = float[16](0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0081, 0.0081, 0.002, 0.002);
const int SHOT_PART[16] = int[16](0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 1, 2, 1, 2);

// A camera pose as numbers that interpolate: a = (longitude, latitude, log of
// the altitude in earth radii, tilt from nadir), b = (frame offset x, y, log of
// the lens length, sun yaw), c = (sun pitch, limb weight, limb angle, roll).
struct Pose { vec4 a; vec4 b; vec4 c; };

struct Cam {
    vec3 ro; vec3 fw; vec3 rt; vec3 up; vec3 L; vec2 off; float focal; float roll;
    float fade;     // 1 whole, 0 dark: a dip between scenes or across a reseed
};

vec3 rot_y(float a, vec3 v) {
    float c = cos(a), s = sin(a);
    return vec3(c * v.x + s * v.z, v.y, -s * v.x + c * v.z);
}

vec3 rot_x(float a, vec3 v) {
    float c = cos(a), s = sin(a);
    return vec3(v.x, c * v.y - s * v.z, s * v.y + c * v.z);
}

// World space to the earth's own frame (the one the maps are in).
vec3 to_earth(vec3 v, float spin) {
    return rot_y(spin, rot_x(-TILT, v));
}

// The earth-fixed direction of a longitude/latitude, in the maps' convention.
vec3 earth_fixed(float lon, float lat) {
    float th = (lon + 180.0) / 360.0 * 2.0 * PI, ph = lat * PI / 180.0;
    return vec3(-cos(th) * cos(ph), sin(ph), sin(th) * cos(ph));
}

vec2 earth_uv(vec3 n) {
    return vec2(fract(atan(n.z, -n.x) / (2.0 * PI)), acos(clamp(n.y, -1.0, 1.0)) / PI);
}

// A fixed number in [0, 1) for a scene and a purpose: the same every frame and
// every launch, so a scene is a composition, not a dice roll per frame.
float scene_rand(int id, int n) {
    return float(xefm_slot_hash(id * 16 + n, 0.0) & 0xFFFFu) / 65536.0;
}

float scene_signed(int id, int n) {
    return scene_rand(id, n) * 2.0 - 1.0;
}

Pose pose_add(Pose p, Pose q, float k) {
    Pose r;
    r.a = p.a + q.a * k;
    r.b = p.b + q.b * k;
    r.c = p.c + q.c * k;
    return r;
}

float wrap_near(float v, float ref, float period) {
    return v + period * floor((ref - v) / period + 0.5);
}

// p with its angles (longitude, sun yaw, roll) taken the short way from ref.
Pose unwrap_to(Pose p, Pose ref) {
    p.a.x = wrap_near(p.a.x, ref.a.x, 360.0);
    p.b.w = wrap_near(p.b.w, ref.b.w, 2.0 * PI);
    p.c.w = wrap_near(p.c.w, ref.c.w, 2.0 * PI);
    return p;
}

// The shot a slot's hash picks, and its variant: any scene, or (alone) only
// the one-slot ones. A two-slot scene is picked by its first half.
ivec2 pick(int slot, float seed, bool alone) {
    uint h = xefm_slot_hash(slot, seed) / uint(LENS_COUNT);
    uint n = uint(REGULAR_SHOTS + (alone ? 0 : LONG_SHOTS));
    int j = int(h % n);
    int shot = j < REGULAR_SHOTS ? j : REGULAR_SHOTS + 2 * (j - REGULAR_SHOTS);
    return ivec2(shot, int((h / n) % uint(VARIANTS)));
}

// The shot and variant a slot shows. A two-slot scene starts on an even slot
// and takes the odd one after it; an odd slot whose own pick would start one
// picks again among the one-slot scenes.
ivec2 scene_of(int slot, float seed) {
    bool odd = (slot & 1) != 0;
    if (SHOT >= 0) return ivec2(SHOT_PART[max(SHOT, 0)] == 1 && odd ? SHOT + 1 : SHOT, 0);
    if (odd) {
        ivec2 first = pick(slot - 1, seed, false);
        if (SHOT_PART[first.x] == 1) return ivec2(first.x + 1, first.y);
        return pick(slot, seed, true);
    }
    return pick(slot, seed, false);
}

// The column a scene's variants and coins are drawn for: both halves of a
// two-slot scene share the first half's, so they compose as one.
int family(ivec2 sv) {
    return (SHOT_PART[sv.x] == 2 ? sv.x - 1 : sv.x) * VARIANTS + sv.y;
}

// Shot i in variant v, as composed: where the scene is at the middle of its hold.
Pose composition(ivec2 sv) {
    int i = sv.x, id = family(sv);
    Pose p;
    p.a = vec4(SHOT_LON[i], SHOT_LAT[i], log(SHOT_DIST[i] - 1.0), SHOT_PITCH[i]);
    p.b = vec4(SHOT_OFFX[i], SHOT_OFFY[i], log(SHOT_FOCAL[i]), SHOT_YAW[i]);
    p.c = vec4(SHOT_SPITCH[i], SHOT_LIMB[i], LIMB_PHI, SHOT_ROLL[i]);
    if (sv.y > 0) {
        p.a += vec4(JIT_LON * scene_signed(id, 0), JIT_LAT * scene_signed(id, 1),
                      SHOT_ALTJ[i] * scene_signed(id, 2), SHOT_PITCHJ[i] * scene_signed(id, 3));
        p.b += vec4(JIT_OFF * scene_signed(id, 4), JIT_OFF * scene_signed(id, 5),
                      JIT_FOCAL * scene_signed(id, 6), JIT_YAW * scene_signed(id, 7));
        p.c += vec4(JIT_SPITCH * scene_signed(id, 8), 0.0, JIT_PHI * scene_signed(id, 9),
                      SHOT_ROLLJ[i] * scene_signed(id, 10));
    }
    return p;
}

// +1 or -1 per component: the way from `before` to `after`, or the scene's own
// coin where they agree (a held shot, or a component the shots share).
vec4 heading(vec4 before, vec4 after, int id, int n) {
    vec4 d = after - before;
    vec4 coin = vec4(scene_signed(id, n), scene_signed(id, n + 1),
                         scene_signed(id, n + 2), scene_signed(id, n + 3));
    vec4 dir = sign(d) + (1.0 - abs(sign(d))) * sign(coin + 1e-6);
    return dir;
}

// How fast a scene (composed as c) moves while it holds, per second: its
// speeds, pointed the way the camera travels through it (from the scene before
// to the scene after), round the planet no faster than GROUND_REF allows. A
// half of a two-slot scene moves as scripted (SHOT_D*) and nothing else, so its
// halves meet.
Pose drift(ivec2 sv, Pose c, Pose before, Pose after) {
    int i = sv.x, id = family(sv);
    if (SHOT_PART[i] != 0) {
        Pose s;
        s.a = vec4(0.0, 0.0, SHOT_DALT[i], SHOT_DPITCH[i]);
        s.b = vec4(0.0, 0.0, 0.0, SHOT_DYAW[i]);
        s.c = vec4(SHOT_DSPITCH[i], 0.0, 0.0, SHOT_DROLL[i]);
        return s;
    }
    float g = min(1.0, exp(c.a.z) / GROUND_REF);
    vec4 ka = 0.5 + 0.5 * vec4(scene_rand(id, 11), scene_rand(id, 12), scene_rand(id, 13), 0.0);
    vec4 kb = 0.5 + 0.5 * vec4(scene_rand(id, 14), scene_rand(id, 15), scene_rand(id, 16),
                                   scene_rand(id, 17));
    float kc = 0.5 + 0.5 * scene_rand(id, 18);
    Pose d;
    d.a = vec4(MOVE_LON * g, MOVE_LAT * g, MOVE_ALT, 0.0) * ka
        * heading(before.a, after.a, id, 20);
    d.b = vec4(MOVE_PAN, MOVE_PAN * 0.6, MOVE_ZOOM, MOVE_YAW) * kb
        * heading(before.b, after.b, id, 24);
    d.c = vec4(0.0, 0.0, 0.0, MOVE_ROLL * kc) * heading(before.c, after.c, id, 28);
    return d;
}

// The tangent at a knot between a segment of slope s0 over dt0 and one of slope
// s1 over dt1: Fritsch-Butland's weighted harmonic mean, zero where the two
// slopes disagree. It keeps the path monotone between knots (no overshoot, so no
// back-and-forth), lets a slow hold meet a fast move at little more than the
// hold's own speed, and where a component has to turn back it slows to a stop
// and turns rather than flicking round.
vec4 knot_tangent(vec4 s0, float dt0, vec4 s1, float dt1) {
    vec4 a = s0 + (step(0.0, s0) * 2.0 - 1.0) * 1e-9;
    vec4 b = s1 + (step(0.0, s1) * 2.0 - 1.0) * 1e-9;
    vec4 m = 3.0 * (dt0 + dt1) / ((2.0 * dt1 + dt0) / a + (dt1 + 2.0 * dt0) / b);
    return m * step(1e-18, s0 * s1);
}

Pose pose_tangent(Pose s0, float dt0, Pose s1, float dt1) {
    Pose m;
    m.a = knot_tangent(s0.a, dt0, s1.a, dt1);
    m.b = knot_tangent(s0.b, dt0, s1.b, dt1);
    m.c = knot_tangent(s0.c, dt0, s1.c, dt1);
    return m;
}

// Cubic Hermite from p0 (tangent m0) to p1 (tangent m1) over dt, at u.
Pose hermite(Pose p0, Pose m0, Pose p1, Pose m1, float dt, float u) {
    float s = clamp(u / dt, 0.0, 1.0), s2 = s * s, s3 = s2 * s;
    float h00 = 2.0 * s3 - 3.0 * s2 + 1.0, h10 = s3 - 2.0 * s2 + s;
    float h01 = 3.0 * s2 - 2.0 * s3, h11 = s3 - s2;
    Pose r;
    r.a = p0.a * h00 + m0.a * (h10 * dt) + p1.a * h01 + m1.a * (h11 * dt);
    r.b = p0.b * h00 + m0.b * (h10 * dt) + p1.b * h01 + m1.b * (h11 * dt);
    r.c = p0.c * h00 + m0.c * (h10 * dt) + p1.c * h01 + m1.c * (h11 * dt);
    return r;
}

Pose pose_scale(Pose p, float k) {
    Pose r;
    r.a = p.a * k;
    r.b = p.b * k;
    r.c = p.c * k;
    return r;
}

Pose pose_slope(Pose from, Pose to, float dt) {
    return pose_scale(pose_add(to, from, -1.0), 1.0 / dt);
}

// Whether the move from x (one scene leaving) to e (the next entering) is slow
// enough to fly: its average speed over TRANSITION under every GENTLE_ limit.
bool gentle(Pose x, Pose e) {
    Pose v = pose_slope(x, e, TRANSITION);
    float h = min(exp(x.a.z), exp(e.a.z));
    float ground = length(v.a.xy) * (PI / 180.0) / h;
    float limb = max(abs(x.c.y), abs(e.c.y));
    return ground <= GENTLE_GROUND && abs(v.a.z) <= GENTLE_ALT && abs(v.a.w) <= GENTLE_PITCH
        && length(v.b.xy) <= GENTLE_PAN && abs(v.b.z) <= GENTLE_ZOOM
        && abs(v.b.w) <= GENTLE_SUN && abs(v.c.x) <= GENTLE_SUN
        && abs(v.c.y) <= GENTLE_LIMB && abs(v.c.z) * limb <= GENTLE_ROLL
        && abs(v.c.w) <= GENTLE_ROLL;
}

// How much of the picture shows at d from the dark middle of a dip.
float dip(float d, float dark, float fade) {
    return smoothstep(dark, dark + fade, d);
}

// The camera's path for one seed. Each slot k holds its scene for HOLD seconds
// and then moves to the next over TRANSITION. A scene contributes two knots: it
// enters at its composition minus half its drift over the hold and leaves at
// the composition plus half. Where the move between two scenes is gentle the
// path flies it, one smooth curve through the knots -- a monotone cubic, so the
// speed changes gradually everywhere and the direction never flicks: the hold
// drifts steadily, the move out of it starts from that drift and ends in the
// next scene's, which (headed the same way where it can be) carries straight
// on. Any other move dips: the scene drifts on as it fades out (fade), the cut
// falls in the dark, and the next scene fades in already drifting into its
// entry knot -- the camera never moves faster than a scene's own drift.
Pose path_at(float t, float seed, out float fade) {
    float hold = SHOT_SECONDS - TRANSITION;
    int k = int(floor(t / SHOT_SECONDS));
    float u = t - float(k) * SHOT_SECONDS;
    ivec2 s_2 = scene_of(k - 2, seed), s_1 = scene_of(k - 1, seed), s0 = scene_of(k, seed);
    ivec2 s1 = scene_of(k + 1, seed), s2 = scene_of(k + 2, seed);
    Pose c0 = composition(s0);
    Pose c_1 = unwrap_to(composition(s_1), c0);
    Pose c_2 = unwrap_to(composition(s_2), c_1);
    Pose c1 = unwrap_to(composition(s1), c0);
    Pose c2 = unwrap_to(composition(s2), c1);
    Pose d_1 = drift(s_1, c_1, c_2, c0), d0 = drift(s0, c0, c_1, c1);
    Pose d1 = drift(s1, c1, c0, c2);
    Pose x_1 = pose_add(c_1, d_1, 0.5 * hold);           // the scene before leaves here
    Pose e0 = pose_add(c0, d0, -0.5 * hold);             // this one enters
    Pose x0 = pose_add(c0, d0, 0.5 * hold);              // and leaves
    Pose e1 = pose_add(c1, d1, -0.5 * hold);             // the next one enters
    // The two halves of a two-slot scene are always flown into each other.
    bool fly_in = SHOT_PART[s0.x] == 2 || gentle(x_1, e0);
    bool fly_out = SHOT_PART[s0.x] == 1 || gentle(x0, e1);
    Pose s_in = pose_slope(x_1, e0, TRANSITION);
    Pose s_out = pose_slope(x0, e1, TRANSITION);
    // A knot next to a dip has the scene's own drift for its tangent.
    // (if/else, not ?: -- fxc rejects a conditional between structs)
    Pose m_e0 = d0, m_x0 = d0;
    if (fly_in) m_e0 = pose_tangent(s_in, TRANSITION, d0, hold);
    if (fly_out) m_x0 = pose_tangent(d0, hold, s_out, TRANSITION);
    fade = 1.0;
    if (u < hold) return hermite(e0, m_e0, x0, m_x0, hold, u);
    float w = u - hold;
    if (fly_out) {
        return hermite(x0, m_x0, e1, pose_tangent(s_out, TRANSITION, d1, hold), TRANSITION, w);
    }
    fade = dip(abs(w - 0.5 * TRANSITION), DIP_DARK, DIP_FADE);
    if (w < 0.5 * TRANSITION) return pose_add(x0, d0, w);   // not ?: (fxc: no struct conditionals)
    return pose_add(e1, d1, w - TRANSITION);
}

// Whether the move out of slot k is flown (see path_at), for the lens.
bool flies_out(int k, float seed) {
    float hold = SHOT_SECONDS - TRANSITION;
    ivec2 s_1 = scene_of(k - 1, seed), s0 = scene_of(k, seed);
    ivec2 s1 = scene_of(k + 1, seed), s2 = scene_of(k + 2, seed);
    Pose c0 = composition(s0);
    Pose c_1 = unwrap_to(composition(s_1), c0);
    Pose c1 = unwrap_to(composition(s1), c0);
    Pose c2 = unwrap_to(composition(s2), c1);
    if (SHOT_PART[s0.x] == 1) return true;
    Pose x0 = pose_add(c0, drift(s0, c0, c_1, c1), 0.5 * hold);
    Pose e1 = pose_add(c1, drift(s1, c1, c0, c2), -0.5 * hold);
    return gentle(x0, e1);
}

// The slot whose look the lens shows in slot k: a two-slot scene keeps the look
// its first half drew.
int earth_look_slot(int k, float seed) {
    return SHOT_PART[scene_of(k, seed).x] == 2 ? k - 1 : k;
}

// The lens's blend into the next look (xefm.background_lens): over a flown move
// as usual, at the dark middle of a dip -- and of a reseed, which dips too.
float earth_look_weight(int k, float seed, float x) {
    return flies_out(k, seed) ? x * x * (3.0 - 2.0 * x) : step(0.5, x);
}
#define XEFM_LENS_WEIGHT(k, seed, x) earth_look_weight(k, seed, x)
#define XEFM_LENS_RESEED_WEIGHT(m) step(0.5, m)
#define XEFM_LENS_SLOT(k, seed) earth_look_slot(k, seed)

// The whole camera and sun, from time and the seeds alone. Each SHOT_SECONDS slot
// hashes to a scene; the low part of the hash is the lens look the lens passes
// pick for the same slot (they take it modulo LENS_COUNT), and the rest picks
// the shot and its variant -- so every combination can come up. A new seed
// (each launch, each return from idle) means new scenes; a reseed dips as a
// move between scenes does -- the old seed's path fades out while seed_mix is
// below a half, the new one's fades in -- and the lens changes look in the dark.
Cam camera(float t, float aspect, float seed, float seed_prev, float seed_mix) {
    float fov = aspect < 0.8 ? 0.75 : 1.0;      // portrait: widen the lens
    float spin = SPIN * t;
    float fade;
    Pose P = path_at(t, seed_mix < 0.5 ? seed_prev : seed, fade);
    if (seed_mix < 1.0) fade *= dip(abs(seed_mix - 0.5), RESEED_DARK, RESEED_FADE);
    float dist = 1.0 + exp(P.a.z);
    // A gentle hand-held breathing on the tilt and the sun.
    float pitch = P.a.w + sin(t * 0.053) * 0.008;
    float yaw = P.b.w + sin(t * 0.07) * 0.01;
    float spitch = P.c.x;
    float limb = clamp(P.c.y, 0.0, 1.0);
    float phi = P.c.z;
    float roll = P.c.w;
    // The camera follows its spot round as the earth turns, so a shot holds its
    // framing; the spin shows in the stars and the drifting cloud instead.
    vec3 d = normalize(rot_x(TILT, rot_y(-spin, earth_fixed(P.a.x, clamp(P.a.y, -80.0, 80.0)))));

    Cam c;
    c.fade = fade;
    c.focal = exp(P.b.z) * fov;
    c.off = P.b.xy;
    if (limb > 0.0) {
        // Frame so the point of the limb the sun meets sits at LIMB_AT on screen.
        float r = tan(asin(1.0 / dist)) * c.focal;
        c.off += limb * vec2(cos(phi) * r - LIMB_AT_X, sin(phi) * r - LIMB_AT_Y);
    }
    c.ro = d * dist * RE;
    vec3 upT = vec3(0.0, 1.0, 0.0) - d * d.y;
    upT = dot(upT, upT) < 1e-8 ? vec3(0.0, 0.0, 1.0) : normalize(upT);
    c.fw = normalize(-d * cos(pitch) + upT * sin(pitch));
    c.rt = normalize(cross(c.fw, upT));
    c.up = cross(c.rt, c.fw);
    // The roll turns the finished picture on the screen (see the fragment), so the
    // sun keeps its place against the planet and the limb framing still holds.
    c.roll = roll;
    // The sun against the camera before its tilt (looking straight down, -d, with
    // upT above): the tilt turns the view, not the light.
    vec3 L = normalize(-d * (cos(spitch) * cos(yaw)) + c.rt * (cos(spitch) * sin(yaw))
                         + upT * sin(spitch));
    if (limb > 0.001) {
        // The sun sliding behind the limb and back out: its centre swings
        // +-LIMB_AMP about the edge, once per LIMB_PERIOD.
        float aE = asin(1.0 / dist);
        float th = aE + LIMB_AMP * sin(2.0 * PI * t / LIMB_PERIOD);
        vec3 side = c.rt * cos(phi) + c.up * sin(phi);
        vec3 L2 = normalize(c.fw * cos(th) + side * sin(th));
        L = normalize(mix(L, L2, limb));
    }
    c.L = L;
    return c;
}

vec2 ray_sphere(vec3 ro, vec3 rd, float r) {
    float b = dot(ro, rd), c = dot(ro, ro) - r * r, h = b * b - c;
    if (h < 0.0) return vec2(1e9, -1e9);
    h = sqrt(h);
    return vec2(-b - h, -b + h);
}

// Optical depth of one exponential layer (scale height H) from altitude h along a
// ray at cos(zenith) mu, out to infinity: Schueler's approximation of the Chapman
// function (GPU Pro 3). Closed form, so the sun's light reaches each view sample
// without a march of its own -- that inner march was most of the scene's cost.
float chapman(float h, float mu, float H) {
    float X = RE / H, hn = max(h, 0.0) / H;
    float c = sqrt(X + hn);
    if (mu >= 0.0) return H * c / (c * mu + 1.0) * exp(-hn);
    float x0 = sqrt(max(1.0 - mu * mu, 0.0)) * (X + hn);
    float c0 = sqrt(x0);
    return H * (2.0 * c0 * exp(X - x0) - c / (1.0 - c * mu) * exp(-hn));
}

// Optical depth (Rayleigh, Mie) from p toward the sun; x < 0 when the ground
// is in the way.
vec2 light_depth(vec3 p, vec3 L) {
    float r = length(p);
    float mu = dot(p, L) / r;
    // Below the horizon the ray meets the ground: no direct sun at all.
    if (mu < -sqrt(max(1.0 - (RE / r) * (RE / r), 0.0))) return vec2(-1.0, -1.0);
    float h = r - RE;
    return vec2(chapman(h, mu, HR), chapman(h, mu, HM));
}

// The sun's light through the air, sun_att(p, L) -- two Chapman optical depths
// and an exponential, asked by each cloud shell and the ground -- depends on the
// height and the sun's angle alone: a once pass (xm_trans_bake) bakes it over
// heights to 80 km and the angle measured up from the horizon (so the ground's
// shadow stays a clean edge, zero below it, never blended across), and sun_att
// reads it where the table covers the point.
vec3 xm_sun_att_calc(vec3 p, vec3 L) {
    vec2 d = light_depth(p, L);
    return d.x < 0.0 ? vec3(0.0, 0.0, 0.0) : exp(-(BR * d.x + BM * 1.1 * d.y));
}

const float XM_TR_H = 80.0;
float xm_horizon(float r) { return -sqrt(max(1.0 - (RE / r) * (RE / r), 0.0)); }
vec4 xm_trans_bake(vec4 pos) {
    vec2 uv = pos.xy / pass_target.xy;
    float r = RE + uv.y * XM_TR_H;
    float mh = xm_horizon(r);
    float mu = mh + uv.x * (1.0 - mh);
    vec3 L = vec3(sqrt(max(1.0 - mu * mu, 0.0)), mu, 0.0);
    return vec4(xm_sun_att_calc(vec3(0.0, r, 0.0), L), 1.0);
}
vec3 sun_att(vec3 p, vec3 L) {
    float r = length(p);
    float h = r - RE;
    if (h < 0.0 || h > XM_TR_H) return xm_sun_att_calc(p, L);
    float mu = dot(p, L) / r;
    float mh = xm_horizon(r);
    if (mu < mh) return vec3(0.0);
    return texture(puikit_s7_xmtr, vec2((mu - mh) / (1.0 - mh), h / XM_TR_H)).rgb;
}


// Single scattering along the view ray between t0 and t1.
vec3 scatter(vec3 ro, vec3 rd, float t0, float t1, vec3 L,
                             out vec3 trans) {
    float st = (t1 - t0) / float(VIEW_STEPS);
    vec3 sR = vec3(0.0, 0.0, 0.0), sM = vec3(0.0, 0.0, 0.0);
    float oR = 0.0, oM = 0.0;
    for (int i = 0; i < VIEW_STEPS; i++) {
        vec3 p = ro + rd * (t0 + (float(i) + 0.5) * st);
        float h = length(p) - RE;
        float dR = exp(-h / HR) * st, dM = exp(-h / HM) * st;
        oR += dR;
        oM += dM;
        vec2 l = light_depth(p, L);
        if (l.x < 0.0) continue;
        vec3 att = exp(-(BR * (oR + l.x) + BM * 1.1 * (oM + l.y)));
        sR += att * dR;
        sM += att * dM;
    }
    trans = exp(-(BR * oR + BM * 1.1 * oM));
    float mu = dot(rd, L);
    float pR = 3.0 / (16.0 * PI) * (1.0 + mu * mu);
    float g2 = MIE_G * MIE_G;
    float pM = 3.0 / (8.0 * PI) * ((1.0 - g2) * (1.0 + mu * mu))
             / ((2.0 + g2) * puikit_pow(1.0 + g2 - 2.0 * MIE_G * mu, 1.5));
    float ga2 = AUREOLE_G * AUREOLE_G;
    float pA = (1.0 - ga2) / (4.0 * PI * puikit_pow(1.0 + ga2 - 2.0 * AUREOLE_G * mu, 1.5));
    return SUN_I * 0.55 * (sR * BR * pR + sM * BM * (pM + 0.02 * pA));
}

float hash13(vec3 p) {
    p = fract(p * 0.1031);
    p += dot(p, p.zyx + 31.32);
    return fract((p.x + p.y) * p.z);
}

vec3 hash33(vec3 p) {
    p = fract(p * vec3(0.1031, 0.1030, 0.0973));
    p += dot(p, p.yxz + 33.33);
    return fract((p.xxy + p.yxx) * p.zyx);
}

float vnoise(vec3 x) {
    vec3 i = floor(x), f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(hash13(i), hash13(i + vec3(1, 0, 0)), f.x),
                   mix(hash13(i + vec3(0, 1, 0)), hash13(i + vec3(1, 1, 0)), f.x), f.y),
               mix(mix(hash13(i + vec3(0, 0, 1)), hash13(i + vec3(1, 0, 1)), f.x),
                   mix(hash13(i + vec3(0, 1, 1)), hash13(i + vec3(1, 1, 1)), f.x), f.y),
               f.z);
}

float fbm(vec3 p) {
    float a = 0.5, s = 0.0;
    for (int i = 0; i < 5; i++) {
        s += a * vnoise(p);
        p = p * 2.07 + 11.3;
        a *= 0.5;
    }
    return s;
}


// The Milky Way, baked: its two fbm calls (dust and lanes, five octaves of 3D
// value noise each) depend on the view direction alone and were a third of a
// starry shot's frame. A once pass bakes them into an equirectangular tile one
// column wider than its period (the last column repeats the first, so the
// clamped bilinear fetch wraps without a seam); the sky reads it.
vec4 xm_milky_bake(vec4 pos) {
    float W = pass_target.x - 1.0;
    float phi = floor(pos.x) / W * 2.0 * PI - PI;
    float th = pos.y / pass_target.y * PI;
    vec3 rd = vec3(sin(th) * cos(phi), cos(th), sin(th) * sin(phi));
    return vec4(fbm(rd * 6.0), fbm(rd * 13.0 + 4.0), 0.0, 1.0);
}
vec2 xm_milky(vec3 rd) {
    float W = 2048.0;
    float u = (atan(rd.z, rd.x) + PI) / (2.0 * PI);
    float v = acos(clamp(rd.y, -1.0, 1.0)) / PI;
    return texture(puikit_s6_xmmw, vec2((u * W + 0.5) / (W + 1.0), v)).rg;
}

vec3 star_layer(vec3 rd, float R, float pxAng, float density, float seed,
                                float t) {
    vec3 c = floor(rd * R);
    vec3 h = hash33(c + seed);
    if (h.x > density) return vec3(0.0, 0.0, 0.0);
    vec3 s = normalize(c + 0.25 + 0.5 * hash33(c + seed + 7.1));
    float ang = length(cross(rd, s));
    float mag = puikit_pow(hash13(c + seed + 3.3), 6.0);
    float r = pxAng * 0.65;
    float core = exp(-ang * ang / (r * r));
    vec3 tint = mix(vec3(1.0, 0.78, 0.58), vec3(0.66, 0.78, 1.0), h.y);
    float tw = 0.85 + 0.15 * sin(t * (1.0 + 3.0 * h.z) + h.y * 40.0);
    return tint * core * (0.03 + 1.6 * mag) * tw;
}

vec3 stars(vec3 rd, float pxAng, float t) {
    vec3 col = star_layer(rd, 60.0, pxAng, 0.2, 0.0, t)
               + star_layer(rd, 130.0, pxAng, 0.3, 19.7, t) * 0.5;
    // A faint Milky Way: a band of dust with darker lanes through it. The two
    // fbm calls are the dearest thing in the sky, so they run only inside the
    // band -- outside it they would be multiplied by next to nothing.
    vec3 gN = normalize(vec3(0.3, 0.85, -0.42));
    float b = dot(rd, gN), band = exp(-b * b * 28.0);
    if (band > 0.02) {
        vec2 mw = xm_milky(rd); float dust = mw.x, lanes = mw.y;
        col += vec3(0.55, 0.6, 0.75) * band * smoothstep(0.35, 0.8, dust) * 0.05
             * (1.0 - 0.7 * smoothstep(0.5, 0.75, lanes));
        col += star_layer(rd, 230.0, pxAng, 0.5 * band, 41.0, t) * 0.4;
    }
    return col;
}

// The mip level that matches a pixel's footprint on the sphere. Explicit rather
// than from screen derivatives: those jump at the map's date-line seam (u wraps
// from 1 to 0), which picks the smallest mip along a visible line.
float lod_for(float dist, float mu, float pxAng, float width) {
    float foot = dist * pxAng / sqrt(max(mu, 0.04));
    return max(log2(foot * width / (2.0 * PI * RE)), 0.0);
}

float cloud_cover(vec3 ne, float lod, float t) {
    return textureLod(puikit_s1_clouds, earth_uv(ne) + vec2(t * CLOUD_DRIFT, 0.0), float(lod)).r;
}

float tex_width(sampler2D map) {
    uint w, h;
    (w = uint(textureSize(map, 0).x), h = uint(textureSize(map, 0).y));
    return float(w);
}


// The camera, computed once a frame into a tiny target (xm_camera) instead of
// by every pixel: camera() is a closed form of time and the seeds alone, the
// same for every pixel, and it was a third of the frame (shot picking, a
// spline through the poses, the dips between scenes). Each float is stored as
// two halves, high and low, so the camera keeps its float precision through a
// half-float target; xm_cam() reads it back.
#define XM_CAM_TEXELS 10
// x cut to 11 significant bits - exactly a half, so the target stores it
// unrounded and x - xm_hi(x) carries the rest. Arithmetic, not
// packHalf2x16: a compiler may fold unpack(pack(x)) back to x, and the low
// half then comes out zero (the camera jittered by half-float steps).
float xm_hi(float x) {
    float m = abs(x);
    if (m < 6.2e-5) return 0.0;
    float sc = exp2(10.0 - floor(log2(m)));
    return sign(x) * floor(m * sc) / sc;
}
vec4 xm_camera(vec4 pos) {
    Cam c = camera(time, resolution.x / resolution.y, seed, seed_prev, seed_mix);
    float v[20];
    v[19] = 0.0;
    v[0] = c.ro.x;
    v[1] = c.ro.y;
    v[2] = c.ro.z;
    v[3] = c.fw.x;
    v[4] = c.fw.y;
    v[5] = c.fw.z;
    v[6] = c.rt.x;
    v[7] = c.rt.y;
    v[8] = c.rt.z;
    v[9] = c.up.x;
    v[10] = c.up.y;
    v[11] = c.up.z;
    v[12] = c.L.x;
    v[13] = c.L.y;
    v[14] = c.L.z;
    v[15] = c.off.x;
    v[16] = c.off.y;
    v[17] = c.focal;
    v[18] = c.roll;
    v[19] = c.fade;
    int k = int(pos.x);
    float a = v[2 * k], b = v[2 * k + 1];
    return vec4(xm_hi(a), a - xm_hi(a), xm_hi(b), b - xm_hi(b));
}
Cam xm_cam() {
    Cam c;
    float v[20];
    for (int k = 0; k < XM_CAM_TEXELS; k++) {
        vec4 q = texelFetch(puikit_s3_xmcam, ivec2(k, 0), 0);
        v[2 * k] = q.x + q.y;
        v[2 * k + 1] = q.z + q.w;
    }
    c.ro.x = v[0];
    c.ro.y = v[1];
    c.ro.z = v[2];
    c.fw.x = v[3];
    c.fw.y = v[4];
    c.fw.z = v[5];
    c.rt.x = v[6];
    c.rt.y = v[7];
    c.rt.z = v[8];
    c.up.x = v[9];
    c.up.y = v[10];
    c.up.z = v[11];
    c.L.x = v[12];
    c.L.y = v[13];
    c.L.z = v[14];
    c.off.x = v[15];
    c.off.y = v[16];
    c.focal = v[17];
    c.roll = v[18];
    c.fade = v[19];
    return c;
}


// The atmosphere as a per-frame LUT over view directions. The camera is one
// point a frame, so the single scattering along a ray -- the 14-step march, the
// dearest thing per pixel -- depends on its direction alone: two small passes
// march it for every direction (in-scatter, transmittance), and each pixel
// reads them. Directions are (azimuth about the down axis from the sun's side,
// 0..pi -- the sky is symmetric about the sun's plane; angle from straight
// down), the angle split at the limb into a ground half and a sky half, each
// denser toward the limb, so the edge of the planet never blends across and
// the thin bright air along it keeps its resolution.
void xm_atmo_frame(Cam cam, out vec3 down, out vec3 sp, out vec3 sw, out float aE) {
    down = -normalize(cam.ro);
    aE = asin(clamp(RE / length(cam.ro), 0.0, 1.0));
    vec3 l = cam.L - down * dot(cam.L, down);
    sp = dot(l, l) > 1e-10 ? normalize(l) : normalize(cross(down, abs(down.y) < 0.9 ? vec3(0.0, 1.0, 0.0) : vec3(1.0, 0.0, 0.0)));
    sw = cross(down, sp);
}
// One direction per texel: params.x 0 = in-scatter, 1 = transmittance.
vec4 xm_atmo(vec4 pos) {
    Cam cam = xm_cam();
    vec3 down, sp, sw; float aE;
    xm_atmo_frame(cam, down, sp, sw, aE);
    vec2 uv = pos.xy / pass_target.xy;
    float phi = uv.x * PI;
    float v = uv.y;
    float th = v < 0.5 ? aE * (1.0 - (1.0 - 2.0 * v) * (1.0 - 2.0 * v))
                       : aE + (PI - aE) * (2.0 * v - 1.0) * (2.0 * v - 1.0);
    vec3 rd = down * cos(th) + (sp * cos(phi) + sw * sin(phi)) * sin(th);
    vec3 ro = cam.ro;
    vec2 tE = ray_sphere(ro, rd, RE), tA = ray_sphere(ro, rd, RA);
    bool hitE = v < 0.5;
    vec3 trans = vec3(1.0), ins = vec3(0.0);
    float tEnd = hitE ? (tE.x > 0.0 && tE.x < 1e8 ? tE.x : max(-dot(ro, rd), 0.0)) : tA.y;
    if (tA.x < 1e8) ins = scatter(ro, rd, max(tA.x, 0.0), tEnd, cam.L, trans);
    return pass_params.x < 0.5 ? vec4(ins, 1.0) : vec4(trans, 1.0);
}
vec2 xm_atmo_uv(vec3 rd, Cam cam, bool hitE) {
    vec3 down, sp, sw; float aE;
    xm_atmo_frame(cam, down, sp, sw, aE);
    float th = acos(clamp(dot(rd, down), -1.0, 1.0));
    float phi = atan(abs(dot(rd, sw)), dot(rd, sp));
    float H = 128.0;
    float v = hitE ? min(0.5 * (1.0 - sqrt(max(1.0 - th / max(aE, 1e-4), 0.0))), 0.5 - 0.5 / H)
                   : max(0.5 + 0.5 * sqrt(max((th - aE) / (PI - aE), 0.0)), 0.5 + 0.5 / H);
    return vec2(phi / PI, v);
}

vec4 puikit_bg_fragment(vec4 pos) {
    float t = time;
    Cam cam = xm_cam();
    if (cam.fade <= 0.0) return vec4(0.0, 0.0, 0.0, 1.0);    // the dark of a dip
    // y up, as the shot table was composed; then turned by the roll, about the
    // middle of the screen, before the framing offset places the composition.
    vec2 uv0 = vec2(pos.x - 0.5 * resolution.x, 0.5 * resolution.y - pos.y)
               / resolution.y;
    float cr = cos(cam.roll), sr = sin(cam.roll);
    vec2 uv = vec2(cr * uv0.x - sr * uv0.y, sr * uv0.x + cr * uv0.y) + cam.off;
    vec3 ro = cam.ro, L = cam.L;
    vec3 rd = normalize(cam.fw * cam.focal + uv.x * cam.rt + uv.y * cam.up);
    float pxAng = 1.0 / (resolution.y * cam.focal);
    float spin = SPIN * t;
    vec3 Le = to_earth(L, spin);
    float dayW = tex_width(puikit_s0_day);
    float cloudW = tex_width(puikit_s1_clouds);
    float reliefW = tex_width(puikit_s2_relief);

    vec2 tE = ray_sphere(ro, rd, RE), tA = ray_sphere(ro, rd, RA);
    bool hitE = tE.x > 0.0 && tE.x < 1e8;
    vec3 trans = vec3(1.0, 1.0, 1.0), ins = vec3(0.0, 0.0, 0.0);
    if (tA.x < 1e8) { vec2 auv = xm_atmo_uv(rd, cam, hitE); ins = texture(puikit_s4_xmati, auv).rgb; trans = texture(puikit_s5_xmatt, auv).rgb; }

    // Clouds: three stacked shells, thicker cover reaching the higher ones. Each
    // is intersected on its own, so it shifts against the ground as the camera
    // moves -- that is the parallax.
    vec3 cC = vec3(0.0, 0.0, 0.0);
    float cA = 0.0;
    float hTop = 4.0 + 10.0 * CLOUD_H;
    for (int i = 2; i >= 0; i--) {
        float fi = float(i);
        float rc = RE + hTop * (0.55 + 0.225 * fi);
        float tc = ray_sphere(ro, rd, rc).x;
        if (tc <= 0.0 || tc > 1e8 || (hitE && tc > tE.x)) continue;
        vec3 pc = ro + rd * tc, nc = normalize(pc), ne = to_earth(nc, spin);
        float lod = lod_for(tc, abs(dot(nc, rd)), pxAng, cloudW);
        float c = cloud_cover(ne, lod, t);
        float th = 0.08 + 0.2 * fi;
        float d = smoothstep(th, th + 0.35, c);
        if (d <= 0.001) continue;
        // Self-shadow: how much cover sits toward the sun from here.
        float occ = cloud_cover(normalize(ne + Le * (0.003 + 0.002 * fi)),
                                lod, t);
        float ndl = dot(nc, L);
        vec3 sunlit = SUN_I * 0.085 * sun_att(pc * 1.0002, L) * smoothstep(-0.15, 0.55, ndl);
        vec3 col = sunlit * (0.62 + 0.19 * fi)
                   * (1.0 - 0.45 * smoothstep(0.3, 0.9, occ) * (1.0 - fi * 0.4));
        col += vec3(0.4, 0.55, 0.8) * 0.012;   // faint skylight keeps the shadowed side's form
        float a = d * 0.9;
        cC += (1.0 - cA) * a * col;
        cA += (1.0 - cA) * a;
    }

    vec3 base;
    if (hitE) {
        vec3 p = ro + rd * tE.x, n = normalize(p);
        vec3 ne = to_earth(n, spin);
        vec2 tuv = earth_uv(ne);
        float mu = max(dot(n, -rd), 0.0);
        vec3 alb = textureLod(puikit_s0_day, tuv, float(lod_for(tE.x, mu, pxAng, dayW))).rgb;
        vec4 rel = textureLod(puikit_s2_relief, tuv, float(lod_for(tE.x, mu, pxAng, reliefW)));
        float ocean = rel.b;
        vec3 E0 = cross(vec3(0.0, 1.0, 0.0), ne);
        vec3 E = dot(E0, E0) > 1e-8 ? normalize(E0) : vec3(1.0, 0.0, 0.0);
        vec3 Nn = cross(ne, E);
        vec2 nm = rel.rg * 2.0 - 1.0;
        vec3 ns = normalize(ne + RELIEF * (nm.x * E + nm.y * Nn));

        // Cloud shadow, cast along the true sun direction onto the ground.
        float tS = ray_sphere(p, L, RE + hTop * 0.775).y;
        float cs = smoothstep(0.1, 0.6, cloud_cover(to_earth(normalize(p + L * tS), spin),
                              lod_for(tE.x, mu, pxAng, cloudW), t));

        float ndl = dot(ne, Le);
        vec3 sun = SUN_I * 0.15 * sun_att(p * 1.0004, L);
        vec3 surf = alb * sun * max(dot(ns, Le), 0.0) * (1.0 - 0.6 * cs);
        vec3 ve = to_earth(-rd, spin), hv = normalize(Le + ve);
        float fres = 0.02 + 0.98 * puikit_pow(1.0 - max(dot(ne, ve), 0.0), 5.0);
        float nh = max(dot(ne, hv), 0.0);
        float spec = puikit_pow(nh, 260.0) * 2.2 + puikit_pow(nh, 24.0) * 0.05;
        surf += sun * ocean * (spec + fres * 0.08) * (1.0 - cs) * step(0.0, ndl);
        // The night side: no city lights, only the faintest moonlit trace of land.
        surf += alb * vec3(0.5, 0.62, 0.85) * 0.006 * (1.0 - smoothstep(-0.2, 0.05, ndl));
        base = surf;
    } else {
        float disk = smoothstep(cos(SUN_R * 1.12), cos(SUN_R * 0.88), dot(rd, L));
        base = stars(rd, pxAng, t) * 0.9 + vec3(1.0, 0.96, 0.9) * disk * 60.0;
    }
    vec3 col = (base * (1.0 - cA) + cC) * trans + ins;

    // Airglow: a thin green line ~95 km up, seen along the night-side limb.
    float tm = -dot(ro, rd);
    if (tm > 0.0 && (!hitE || tm < tE.x + 400.0)) {
        vec3 pm = ro + rd * tm;
        float hm = length(pm) - RE;
        float night = 1.0 - smoothstep(-0.25, 0.1, dot(normalize(pm), L));
        float g = (hm - 95.0) / 4.5;
        col += vec3(0.32, 1.0, 0.5) * exp(-g * g) * night * 0.035;
    }

    // --- the sun against the limb ---
    vec3 eC = -normalize(ro);
    float aE = asin(RE / length(ro));                  // the earth's angular radius
    float thS = acos(clamp(dot(L, eC), -1.0, 1.0));
    float dS = thS - aE;                               // sun centre above (+) / below (-) the limb
    // The visible share of the disk: a circular segment cut by a straight limb.
    float hh = clamp((dS + SUN_R) / (2.0 * SUN_R), 0.0, 1.0), xx = 1.0 - 2.0 * hh;
    float vis = (acos(xx) - xx * sqrt(max(1.0 - xx * xx, 0.0))) / PI;
    // What still shows comes in grazing, through the most air, so it reddens.
    vec3 perp = L - eC * dot(L, eC);
    perp = dot(perp, perp) > 1e-10 ? normalize(perp) : vec3(0.0, 1.0, 0.0);
    float aV = max(thS, aE + 0.0009);
    vec3 sunTv = sun_att(ro, eC * cos(aV) + perp * sin(aV));

    // Glare: brightness follows the visible share, and its radius shrinks with it.
    float muS = max(dot(rd, L), 0.0);
    float kC = 2200.0 / max(vis, 0.02), kW = 60.0 / max(sqrt(vis), 0.12);
    col += sunTv * vis * (vec3(1.0, 0.9, 0.78) * puikit_pow(muS, kC) * 3.0
                        + vec3(0.9, 0.85, 0.8) * puikit_pow(muS, kW) * 0.05);

    // Limb flare: as the sun touches the edge the air beside it lights up and
    // swells, fusing with the disk -- strongest along the limb, falling off away
    // from the sun.
    float q = dS / (5.0 * SUN_R);
    float prox = exp(-q * q);
    float angE = acos(clamp(dot(rd, eC), -1.0, 1.0));
    float dl = angE - aE;                              // pixel above (+) / inside (-) the limb
    float angS = acos(clamp(dot(rd, L), -1.0, 1.0));
    float band = exp(-abs(dl - 0.0012) / mix(0.0015, 0.004, prox));
    float swell = exp(-angS / (0.035 + 0.06 * prox)) * band * 2.4
                + exp(-angS / (SUN_R * (2.0 + 4.0 * prox))) * 0.6;
    vec3 flareCol = mix(vec3(1.0, 0.55, 0.25), vec3(1.0, 0.92, 0.8), vis);
    col += sunTv * flareCol * swell * prox * (0.25 + 0.75 * vis) * 1.6;

    // Linear HDR out: the lens tone-maps, grades and mixes over the backdrop. A
    // dip stops the exposure down as it fades, so the sun goes with the ground.
    float iris = cam.fade * exp2(DIP_STOPS * (cam.fade - 1.0));
    return vec4(max(col * (EXPOSURE * iris), 0.0), 1.0);
}
"""

#: The passes ahead of the scene pass, and their targets: the sun's
#: transmittance and the Milky Way, baked once; the camera and the atmosphere's
#: two LUTs, every frame. The scene pass reads them after the textures, at the
#: slots its source names (``puikit_s3_xmcam`` ... ``puikit_s7_xmtr``).
CAMERA_TEXELS = 10          # the camera's 19 floats, two a texel (high + low halves)
ATMO_SIZE = (256, 128)      # view directions: azimuth x angle from straight down
MILKY_SIZE = (2049, 1024)   # one column wider than its period (EARTH_BODY's W)
TRANS_SIZE = (256, 128)     # the sun's angle x height to 80 km
_FRAME_TARGETS = (
    Target("xmcam", size=(CAMERA_TEXELS, 1)),
    Target("xmati", size=ATMO_SIZE),
    Target("xmatt", size=ATMO_SIZE),
    Target("xmmw", size=MILKY_SIZE, format="rgba8"),
    Target("xmtr", size=TRANS_SIZE),
)
_FRAME_PASSES = (
    Pass("xm_trans_bake", "xmtr", once=True),
    Pass("xm_milky_bake", "xmmw", once=True),
    Pass("xm_camera", "xmcam"),
    Pass("xm_atmo", "xmati", inputs=("day", "clouds", "relief", "xmcam"), params=(0.0,)),
    Pass("xm_atmo", "xmatt", inputs=("day", "clouds", "relief", "xmcam"), params=(1.0,)),
)
_FRAME_INPUTS = ("xmcam", "xmati", "xmatt", "xmmw", "xmtr")

#: Fraction of native resolution the scene renders at. The atmosphere march is
#: the cost, and the scene is soft everywhere but the limb and the stars, which
#: 0.75 keeps crisp enough; see doc/dev/EARTH_THEME_IMPLEMENTATION.md for the
#: measurements behind it.
RESOLUTION_SCALE = 0.5

#: How finely it renders, in render pixels per point (PuiKit's
#: ``Shader.pixel_density``): what that fraction gives on a Retina display, kept
#: on a standard one too, where a fraction of *its* pixels would render the
#: scene twice as coarsely. ``RESOLUTION_SCALE`` above is the Retina reading.
PIXEL_DENSITY = 2 * RESOLUTION_SCALE

#: The option keys a theme's ``animation`` dict may carry for this scene.
OPTIONS = ("shot", "lens", "clouds", "exposure", "brightness")


def _lens_name(name: str) -> str:
    """A lens name as :data:`LENSES` keys it: trimmed, lower case, a replaced
    look's name (:data:`LENS_ALIASES`) as the look that replaced it."""
    name = name.strip().lower()
    return LENS_ALIASES.get(name, name)


def _one_lens(value) -> "Look | None":
    """One look: a preset name, a params dict (``preset`` names the base, the rest
    override it) or a ``Look``; ``None`` for anything else."""
    if isinstance(value, Look):
        return value
    if isinstance(value, str):
        return LENSES.get(_lens_name(value))
    if isinstance(value, dict):
        params = dict(value)
        base = LENSES.get(_lens_name(str(params.pop("preset", "clean"))), LENSES["clean"])
        try:
            return replace(base, **params)
        except TypeError:
            return base
    return None


def _resolve_lens(value) -> "tuple[Look, ...]":
    """A lens option as the looks the scene is filmed through: ``"auto"`` (or
    ``None``) cycles through every look, one per scene; a list cycles through
    those; a single look (see :func:`_one_lens`) holds it. Unknown names are
    dropped, and nothing usable left means the default — the scene cannot be
    shown without *some* lens."""
    if value is None or (isinstance(value, str) and value.strip().lower() == "auto"):
        looks = tuple(LENSES.values())
    elif isinstance(value, (list, tuple)):
        looks = tuple(l for l in map(_one_lens, value) if l is not None)
    else:
        one = _one_lens(value)
        looks = (one,) if one is not None else ()
    return looks or _resolve_lens(DEFAULT_LENS)


def _clamped(value, default: float, lo: float, hi: float) -> float:
    try:
        v = float(default if value is None else value)
    except (TypeError, ValueError):
        v = default
    return min(hi, max(lo, v))


def earth_looks(lens=None, brightness=None) -> "tuple[Look, ...]":
    """The looks a theme's ``lens`` and ``brightness`` options film the scene
    through (see :func:`_resolve_lens`), each under the brightness ceiling."""
    level = _clamped(brightness, DEFAULT_BRIGHTNESS, 0.0, 1.0)
    return tuple(replace(l, level=level) for l in _resolve_lens(lens))


def earth_shader(shot=None, lens=None, clouds=None, exposure=None,
                 brightness=None) -> dict:
    """The ``Shader`` fields for the Earth scene with a theme's options applied.

    ``shot``: a name from :data:`SHOTS` to hold one shot (as composed, still
    slowly moving; a two-slot scene plays over and over), or ``None``/``"auto"`` to pick a shot and variant at random for
    every scene. ``lens``: see :func:`_resolve_lens`. ``clouds``: cloud-height
    exaggeration, 0..8 (1 is real height; 3, the default, lets the parallax read
    from orbit). ``exposure``: 0.1..4, scales the light before the lens.
    ``brightness``: 0..1, the ceiling of the result after it (default 0.35). Bad
    values fall back to the defaults."""
    name = shot.strip().lower() if isinstance(shot, str) else None
    index = SHOT_COLUMNS.get(name, -1)
    looks = earth_looks(lens, brightness)
    options = dict(shot=index,
                   clouds=repr(_clamped(clouds, DEFAULT_CLOUDS, 0.0, 8.0)),
                   exposure=repr(_clamped(exposure, DEFAULT_EXPOSURE, 0.1, 4.0)),
                   lens_count=len(looks),
                   period=repr(SHOT_SECONDS), transition=repr(TRANSITION))
    return {
        **lens_shader(_OPTIONS.format(**options) + EARTH_INPUTS_SHADER + EARTH_BODY,
                      looks, period=SHOT_SECONDS, transition=TRANSITION,
                      scene_inputs=(*(t.name for t in TEXTURES), *_FRAME_INPUTS),
                      scene_targets=_FRAME_TARGETS, scene_once=_FRAME_PASSES),
        "textures": TEXTURES,
        "resolution_scale": RESOLUTION_SCALE,
        "pixel_density": PIXEL_DENSITY,
        "idle": "freeze",
    }


def earth_graph(shot=None, lens=None, clouds=None, exposure=None, brightness=None,
                defines=None):
    """The Earth scene with a theme's options applied, as a render graph
    (``Scene(graph=)``, every backend from one source): the passes of
    :func:`earth_shader`, each reading its inputs at the bindings
    :data:`EARTH_INPUTS_GRAPH` gives them. The options are those of
    :func:`earth_shader`; ``shot``, ``clouds`` and ``exposure`` are the
    graph's parameters, ``lens`` and ``brightness`` its look table, so the
    source - and a shader bundle of it - is the same for every theme.
    ``defines`` (``{"NAME": value}``) go ahead of the source: a fixed variant,
    such as XeFM Pocket's ``XEFM_LENS_MONO_BLOOM``."""
    from puikit.gpu import graph as g

    from .background_graph import HDR, HDR_FALLBACK, Step
    from .background_lens import lens_graph

    name = shot.strip().lower() if isinstance(shot, str) else None
    looks = earth_looks(lens, brightness)
    params = (g.Param("shot", "int", SHOT_COLUMNS.get(name, -1), min=-1,
                      max=max(SHOT_COLUMNS.values()) + 1),
              g.Param("clouds", "float", _clamped(clouds, DEFAULT_CLOUDS, 0.0, 8.0),
                      min=0.0, max=8.0),
              g.Param("exposure", "float", _clamped(exposure, DEFAULT_EXPOSURE, 0.1, 4.0),
                      min=0.1, max=4.0))
    options = g.Block({"SHOT": g.param("shot"), "CLOUD_H": g.param("clouds"),
                       "EXPOSURE": g.param("exposure")})
    binding = {n: i + 1 for i, n in enumerate(_INPUTS)}
    maps = ("day", "clouds", "relief")

    def hdr(n, size):
        return g.Target(n, format=HDR, size=size, fallback=HDR_FALLBACK)

    targets = (hdr("xmcam", (CAMERA_TEXELS, 1)), hdr("xmati", ATMO_SIZE),
               hdr("xmatt", ATMO_SIZE), g.Target("xmmw", size=MILKY_SIZE),
               hdr("xmtr", TRANS_SIZE))
    atmo_in = {binding[n]: n for n in (*maps, "xmcam")}
    steps = (Step("xm_trans_bake", "xmtr", when="once"),
             Step("xm_milky_bake", "xmmw", when="once"),
             Step("xm_camera", "xmcam"),
             Step("xm_atmo", "xmati", atmo_in, (0.0,)),
             Step("xm_atmo", "xmatt", atmo_in, (1.0,)))
    images = tuple(g.Image(t.name, path=t.path,
                           format="rgba8unorm-srgb" if t.srgb else "rgba8unorm",
                           mip_levels="full") for t in TEXTURES)
    head = "".join(f"#define {k} {v}\n" for k, v in (defines or {}).items())
    source = (head + _OPTIONS_GRAPH.format(period=repr(SHOT_SECONDS),
                                           transition=repr(TRANSITION))
              + EARTH_INPUTS_GRAPH + EARTH_BODY)
    return lens_graph(source, looks, period=SHOT_SECONDS, transition=TRANSITION,
                      scene_inputs={binding[n]: n for n in _INPUTS},
                      scene_targets=targets, scene_steps=steps, images=images,
                      label="Earth", params=params, shared={11: options})


def earth_scene(shot=None, lens=None, clouds=None, exposure=None, brightness=None,
                defines=None) -> dict:
    """The ``Scene`` fields for the Earth scene with a theme's options applied:
    :func:`earth_graph`'s render graph, drawn at the scale :func:`earth_shader`
    draws at and frozen when the app idles. ``defines`` as :func:`earth_graph`."""
    return {
        "graph": earth_graph(shot, lens, clouds, exposure, brightness, defines),
        "resolution_scale": RESOLUTION_SCALE,
        "pixel_density": PIXEL_DENSITY,
        "idle": "freeze",
    }
