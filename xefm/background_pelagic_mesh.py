"""Pelagic's jellyfish and marine snow as geometry (XeFM Pocket experiment).

The volume scene (:mod:`xefm.background_pelagic`) finds every jellyfish per
pixel: a 30-step march through each bell and a ray-to-segment test against
every tentacle joint, for every pixel inside a bounding sphere - half of the
scene's cost on a handheld GPU. Here the same closed forms of time place
geometry instead, and only the pixels a jellyfish covers are shaded:

- the **bell** is its ellipsoid down to the margin, a grid of triangles
  shaded as the thin shell it is - its density integrated across the shell
  along the view (more where the view grazes it), the radial canals and the
  iridescent tint per fragment;
- the **gonads** are one quad in the bell's plane at their height, the four
  rings drawn in it;
- the **margin**, the **tentacles** and the **oral arms** are camera-facing
  ribbons along the same polylines (the tentacles' finer: twelve joints), their
  Gaussian profiles widened to a pixel and dimmed to match when thinner, so a
  far strand does not shimmer;
- the **marine snow** is one billboard per grid cell around the camera.

GLSL ES only (PuiKit's geometry passes, ``Pass.vertex``, are @preview and run
on the GL backends), appended to the scene's own GLSL.
"""

from __future__ import annotations

BELL_U = 32
BELL_V = 10
TENTACLES = 22
ARMS = 4
SEGMENTS = 12
RIM_SEGMENTS = 32
SNOW_GRID = 24

MESH_GLSL = r"""
// ===== Pelagic geometry (xefm.background_pelagic_mesh) ======================
const int MESH_JELLY = %(count)d;
const int BELL_U = %(bell_u)d;
const int BELL_V = %(bell_v)d;
const int SEGS = %(segs)d;
const int RIM_SEGS = %(rim)d;
const int SNOW_N = %(snow)d;
#if defined(PUIKIT_VERTEX_STAGE)
out vec4 pv0; out vec4 pv1; out vec4 pv2; out vec4 pv3;
#elif defined(PUIKIT_MESH)
in vec4 pv0; in vec4 pv1; in vec4 pv2; in vec4 pv3;
#endif

#ifdef PUIKIT_VERTEX_STAGE
const vec4 PNOWHERE = vec4(0.0, 0.0, 2.0, 1.0);   // outside the clip volume

struct PView { vec3 ro; vec3 rt; vec3 up; vec3 fw; vec2 res; };
PView pview(float t) {
    Cam cm = camera(t);
    PView v;
    v.ro = cm.ro; v.fw = normalize(cm.ta - cm.ro);
    v.rt = normalize(cross(v.fw, vec3(0.0, 1.0, 0.0))); v.up = cross(v.rt, v.fw);
    v.res = pass_target.xy;
    return v;
}
// The scene's camera as a projection: uv = FOCAL * (x, y) / z, pos top-left.
vec4 pclip(PView v, vec3 p) {
    vec3 d = p - v.ro;
    return vec4(FOCAL * dot(d, v.rt) * v.res.y / v.res.x, -FOCAL * dot(d, v.up), 0.0, dot(d, v.fw));
}
float ppix(PView v, float z) { return 2.0 * max(z, 0.05) / (FOCAL * v.res.y); }

// Quad corner of a vertex in a list of quads: (along 0/1, side -1/1).
void pcorner(int vid, out int quad, out int along, out float side) {
    quad = vid / 6;
    int c = vid - quad * 6;
    along = (c == 1 || c == 4 || c == 5) ? 1 : 0;
    side = (c == 2 || c == 3 || c == 5) ? 1.0 : -1.0;
}

// A ribbon joint at P (neighbours Pm, Pp) offset sideways on screen. sigma is
// the profile's world width; below 0.6 px it is widened and ``energy`` dims
// it to match. The ribbon spans 2.2 widths each side.
vec4 pjoint(PView v, vec3 P, vec3 Pm, vec3 Pp, float side, float sigma, out float energy) {
    vec4 c = pclip(v, P);
    vec4 cm = pclip(v, Pm), cp = pclip(v, Pp);
    vec2 hres = v.res * 0.5;
    vec2 t = (cp.xy / max(cp.w, 0.05) - cm.xy / max(cm.w, 0.05)) * hres;
    vec2 n = normalize(vec2(-t.y, t.x) + vec2(1e-6, 0.0));
    float pix = ppix(v, c.w);
    float sig = max(sigma, 0.6 * pix);
    energy = sigma / sig;
    c.xy += n * side * (2.2 * sig / pix) / hres * c.w;
    return c;
}

float pfade(Jelly j, PView v) {
    return smoothstep(JELLY_HIDE * j.R, JELLY_SHOW * j.R, length(j.c - v.ro)) * opacity;
}

// --- bell ----------------------------------------------------------------------
vec4 pelagic_bell_vs(int vid, int iid) {
    if (iid >= MESH_JELLY || opacity <= 0.003) return PNOWHERE;
    float t = time + START;
    PView v = pview(t); Water W = water(t);
    Jelly j = jelly(iid, t);
    float fd = pfade(j, v);
    if (fd < 0.01) return PNOWHERE;
    vec4 S = bellShape(j.pc);
    int quad, along; float side;
    pcorner(vid, quad, along, side);
    int qu = quad - (quad / BELL_U) * BELL_U, qv = quad / BELL_U;
    float u = float(qu + along) / float(BELL_U);
    float w = float(qv + (side > 0.0 ? 1 : 0)) / float(BELL_V);
    float phi = w * acos(clamp(S.z / S.y, -1.0, 1.0));
    float th = 6.2831853 * u;
    vec3 q = vec3(S.x * sin(phi) * cos(th), S.y * cos(phi), S.x * sin(phi) * sin(th));
    vec3 P = j.c + j.R * (q.x * j.xv + q.y * j.u + q.z * j.zv);
    vec3 nl = vec3(q.x / (S.x * S.x), q.y / (S.y * S.y), q.z / (S.x * S.x));
    vec3 N = normalize(nl.x * j.xv + nl.y * j.u + nl.z * j.zv);
    vec3 rd = P - v.ro;
    float fw = 0.6 + 1.4 * pow(max(dot(normalize(rd), SUN_W), 0.0), 3.0);
    pv0 = vec4(q, fd);
    pv1 = vec4(N, j.pc);
    pv2 = vec4(rd, length(rd));
    pv3 = vec4(waterLight(P, t, W), fw);
    return pclip(v, P);
}
#endif

#ifdef PUIKIT_MESH
vec3 pemit(vec3 tint, vec3 li, float fw, float qy, Water W) {
    return tint * (li * 0.16 * fw + W.glow * 1.2) + vec3(0.5, 0.9, 1.0) * li * 0.05 * smoothstep(0.2, 0.5, qy);
}
vec3 pirid(vec3 q) {
    return 0.92 + 0.16 * sin(vec3(0.0, 2.1, 4.2) + q.y * 7.0 + length(q.xz) * 5.0);
}

vec4 pelagic_bell_fs(vec4 pos) {
    float t = time + START; Water W = water(t);
    vec3 q = pv0.xyz; float fd = pv0.w;
    vec4 S = bellShape(pv1.w);
    float cosv = abs(dot(normalize(pv1.xyz), normalize(pv2.xyz)));
    float up = smoothstep(S.z - 0.05, S.z + 0.03, q.y);
    float hgt = clamp((q.y - S.z) / max(S.y - S.z, 1e-3), 0.0, 1.0);
    float body = 0.35 * mix(0.08, 0.25, hgt);
    float canal = pow(abs(cos(atan(q.z, q.x) * 8.0)), 36.0);
    // The shell's density integrated across it along the view.
    float den = (0.10 + body * (1.0 + 1.4 * canal)) * up / max(cosv, 0.12);
    float a = 1.0 - exp(-2.2 * den);
    vec3 em = pemit(vec3(0.92, 0.97, 1.0) * pirid(q), pv3.xyz, pv3.w, q.y, W);
    vec3 atten = exp(-W.sig * pv2.w);
    return vec4(a * em * atten * fd * EXPOSURE, a * 0.55 * fd);
}
#endif

// --- bell as a volume: the scene's own march, only inside a quad round it --------
// The quad covers the bell's bounding sphere (the volume scene's own ``sph``)
// on screen; each of its pixels marches the bell exactly as the volume scene
// does (bellDens: shell, body, canals, margin and gonads), so it looks the
// same - the geometry only spares the pixels no bell covers.
#ifdef PUIKIT_VERTEX_STAGE
vec4 pelagic_bellv_vs(int vid, int iid) {
    if (iid >= MESH_JELLY || opacity <= 0.003) return PNOWHERE;
    float t = time + START;
    PView v = pview(t);
    Jelly j = jelly(iid, t);
    float fd = pfade(j, v);
    if (fd < 0.01) return PNOWHERE;
    vec3 cen = j.c + j.u * 0.12 * j.R;
    float r = 0.95 * j.R;
    vec3 d = cen - v.ro;
    float dist = length(d);
    if (dist <= r * 1.05) return PNOWHERE;
    vec3 f = d / dist;
    vec3 ax = normalize(cross(f, v.up)), ay = cross(ax, f);
    float hs = r * dist / sqrt(dist * dist - r * r) * 1.02;
    int quad, along; float side;
    pcorner(vid, quad, along, side);
    vec3 P = cen + (ax * (along == 1 ? 1.0 : -1.0) + ay * side) * hs;
    pv0 = vec4(float(iid), fd, 0.0, 0.0);
    return pclip(v, P);
}
#endif

#ifdef PUIKIT_MESH
vec4 pelagic_bellv_fs(vec4 pos) {
    float t = time + START; Water W = water(t);
    int i = int(pv0.x + 0.5); float fd = pv0.y;
    vec2 res = pass_target.xy;
    vec2 uv = vec2(2.0 * pos.x - res.x, res.y - 2.0 * pos.y) / res.y;
    Cam cm = camera(t);
    vec3 ro = cm.ro;
    vec3 fw = normalize(cm.ta - ro), rt = normalize(cross(fw, vec3(0.0, 1.0, 0.0))), up = cross(rt, fw);
    vec3 rd = normalize(uv.x * rt + uv.y * up + FOCAL * fw);
    float jit = h21(pos.xy);
    Jelly j = jelly(i, t);
    vec3 L = SUN_W;
    vec3 col = vec3(0.0); float T = 1.0;
    float R = j.R;
    vec4 S = bellShape(j.pc);
    vec2 bb = sph(ro, rd, j.c + j.u * 0.12 * R, 0.95 * R);
    if (bb.y <= 0.0) discard;
    float t0 = bb.x, t1 = bb.y;
    float dt = (t1 - t0) / float(BELL_STEPS);
    vec3 liB = waterLight(ro + rd * (0.5 * (t0 + t1)), t, W);
    float fw2 = 0.6 + 1.4 * pow(max(dot(rd, L), 0.0), 3.0);
    for (int k = 0; k < BELL_STEPS; k++) {
        float tt = t0 + (float(k) + jit) * dt;
        vec3 p = ro + rd * tt;
        vec3 dd0 = (p - j.c) / R, q = vec3(dot(dd0, j.xv), dot(dd0, j.u), dot(dd0, j.zv));
        vec2 dd = bellDens(q, S);
        float den = dd.x + dd.y * 1.6;
        if (den < 0.003) continue;
        vec3 tint = mix(vec3(0.92, 0.97, 1.0), vec3(0.92, 0.70, 1.0), dd.y / (den + 1e-3));
        tint *= 0.92 + 0.16 * sin(vec3(0.0, 2.1, 4.2) + q.y * 7.0 + length(q.xz) * 5.0);
        vec3 em = tint * (liB * 0.16 * fw2 + W.glow * 1.2)
                + vec3(0.5, 0.9, 1.0) * liB * 0.05 * smoothstep(0.2, 0.5, q.y);
        float a = 1.0 - exp(-den * dt / R * 2.2);
        col += T * a * em * exp(-W.sig * tt);
        T *= 1.0 - a * 0.55;
    }
    // Composited as the volume scene composites a jellyfish: dst * mix(1, T, fd) + col * fd
    // (into JELLY_TARGET, which the scene pass lays over its water before EXPOSURE).
    return vec4(col * fd, (1.0 - T) * fd);
}
#endif

vec4 pelagic_clear(vec4 pos) { return vec4(0.0); }

// --- gonads: the four rings, in one quad at their height ------------------------
#ifdef PUIKIT_VERTEX_STAGE
vec4 pelagic_gonad_vs(int vid, int iid) {
    if (iid >= MESH_JELLY || opacity <= 0.003) return PNOWHERE;
    float t = time + START;
    PView v = pview(t); Water W = water(t);
    Jelly j = jelly(iid, t);
    float fd = pfade(j, v);
    if (fd < 0.01) return PNOWHERE;
    vec4 S = bellShape(j.pc);
    int quad, along; float side;
    pcorner(vid, quad, along, side);
    vec2 l = vec2(along == 1 ? 1.0 : -1.0, side) * 0.6 * S.x;
    vec3 q = vec3(l.x, S.y * 0.42, l.y);
    vec3 P = j.c + j.R * (q.x * j.xv + q.y * j.u + q.z * j.zv);
    vec3 rd = P - v.ro;
    float fw = 0.6 + 1.4 * pow(max(dot(normalize(rd), SUN_W), 0.0), 3.0);
    pv0 = vec4(q, fd);
    pv1 = vec4(j.u, j.pc);
    pv2 = vec4(rd, length(rd));
    pv3 = vec4(waterLight(P, t, W), fw);
    return pclip(v, P);
}
#endif

#ifdef PUIKIT_MESH
vec4 pelagic_gonad_fs(vec4 pos) {
    float t = time + START; Water W = water(t);
    vec3 q = pv0.xyz; float fd = pv0.w;
    vec4 S = bellShape(pv1.w);
    float g = 0.0;
    for (int k = 0; k < 4; k++) {
        float ak = float(k) * 1.5708 + 0.785;
        vec2 cc = 0.34 * S.x * vec2(cos(ak), sin(ak));
        float d = abs(length(q.xz - cc) - 0.16 * S.x);
        g += exp(-sq(d / 0.04));
    }
    float cosu = abs(dot(normalize(pv1.xyz), normalize(pv2.xyz)));
    float den = 0.453 * g / max(cosu, 0.2);
    float a = 1.0 - exp(-2.2 * den);
    vec3 em = pemit(vec3(0.92, 0.70, 1.0) * pirid(q), pv3.xyz, pv3.w, q.y, W);
    vec3 atten = exp(-W.sig * pv2.w);
    return vec4(a * em * atten * fd * EXPOSURE, a * 0.55 * fd);
}
#endif

// --- the margin: a ribbon round the rim -------------------------------------------
#ifdef PUIKIT_VERTEX_STAGE
vec3 prim(Jelly j, vec4 S, float u) {
    float th = 6.2831853 * u;
    return j.c + j.R * (S.w * cos(th) * j.xv + S.z * j.u + S.w * sin(th) * j.zv);
}
vec4 pelagic_rim_vs(int vid, int iid) {
    if (iid >= MESH_JELLY || opacity <= 0.003) return PNOWHERE;
    float t = time + START;
    PView v = pview(t); Water W = water(t);
    Jelly j = jelly(iid, t);
    float fd = pfade(j, v);
    if (fd < 0.01) return PNOWHERE;
    vec4 S = bellShape(j.pc);
    int quad, along; float side;
    pcorner(vid, quad, along, side);
    float du = 1.0 / float(RIM_SEGS), u = float(quad + along) * du;
    vec3 P = prim(j, S, u);
    float energy;
    vec4 c = pjoint(v, P, prim(j, S, u - du), prim(j, S, u + du), side, 0.055 * j.R, energy);
    vec3 rd = P - v.ro;
    float fw = 0.6 + 1.4 * pow(max(dot(normalize(rd), SUN_W), 0.0), 3.0);
    pv0 = vec4(side, energy, S.z, fd);
    pv2 = vec4(rd, length(rd));
    pv3 = vec4(waterLight(P, t, W), fw);
    return c;
}
#endif

#ifdef PUIKIT_MESH
vec4 pelagic_rim_fs(vec4 pos) {
    float t = time + START; Water W = water(t);
    float x = pv0.x * 2.2;
    float den = 0.234 * exp(-x * x) * pv0.y;
    float a = 1.0 - exp(-2.2 * den);
    vec3 em = pemit(vec3(0.92, 0.97, 1.0), pv3.xyz, pv3.w, pv0.z, W);
    vec3 atten = exp(-W.sig * pv2.w);
    float fd = pv0.w;
    return vec4(a * em * atten * fd * EXPOSURE, a * 0.55 * fd);
}
#endif

// --- tentacles: ribbons along the swum path ---------------------------------------
#ifdef PUIKIT_VERTEX_STAGE
vec3 ptent(Jelly j, vec4 S, float fi, float th, float freq, float amp, float t, float fs) {
    vec3 rimC = j.u * S.z * j.R;
    vec3 rad = j.xv * cos(th) + j.zv * sin(th), tn = -j.xv * sin(th) + j.zv * cos(th);
    float spread = S.w * (1.0 - 0.30 * fs + 0.35 * (1.0 - j.pc) * fs);
    float wv = sin(fs * freq - t * 1.7 + j.sp + th * 2.0) * amp * fs;
    return trail(j, j.tl * fs, fi) + rimC + (rad * spread + tn * wv * 0.5 + rad * wv * 0.3) * j.R;
}
vec4 pelagic_tentacle_vs(int vid, int iid) {
    int ji = iid / 22, k = iid - ji * 22;
    if (ji >= MESH_JELLY || opacity <= 0.003) return PNOWHERE;
    float t = time + START;
    PView v = pview(t); Water W = water(t);
    Jelly j = jelly(ji, t);
    float fd = pfade(j, v);
    bool longs = j.tl > 2.0;
    int NT = longs ? 10 : 22;
    if (fd < 0.01 || k >= NT) return PNOWHERE;
    vec4 S = bellShape(j.pc);
    float fi = float(ji);
    float th = 6.2831 * (float(k) + 0.37 * j.seed) / float(NT);
    float freq = longs ? 7.5 : 5.5, amp = (longs ? 0.16 : 0.10) * j.tl, gain = longs ? 0.9 : 0.45;
    float wS = (longs ? 0.020 : 0.011) * j.R;
    int quad, along; float side;
    pcorner(vid, quad, along, side);
    float d = 1.0 / float(SEGS), fs = float(quad + along) * d;
    vec3 P = ptent(j, S, fi, th, freq, amp, t, fs);
    float energy;
    vec4 c = pjoint(v, P, ptent(j, S, fi, th, freq, amp, t, max(fs - d, 0.0)),
                    ptent(j, S, fi, th, freq, amp, t, min(fs + d, 1.0)), side,
                    wS + length(P - v.ro) * 0.0010, energy);   // the volume's width, as tuned
    pv0 = vec4(side, energy * (1.0 - 0.75 * fs) * gain * fd, 0.0, 0.0);
    pv1 = vec4(waterLight(P, t, W), length(P - v.ro));
    return c;
}
#endif

#ifdef PUIKIT_MESH
vec4 pelagic_tentacle_fs(vec4 pos) {
    float t = time + START; Water W = water(t);
    float x = pv0.x * 2.2;
    float g = exp(-x * x) * pv0.y;
    vec3 col = g * vec3(0.62, 0.86, 0.96) * (pv1.xyz * 0.035 + W.hi * 0.7) * exp(-W.sig * pv1.w);
    return vec4(col * EXPOSURE, 0.0);
}
#endif

// --- oral arms ----------------------------------------------------------------------
#ifdef PUIKIT_VERTEX_STAGE
vec3 parm(Jelly j, vec4 S, float fi, float th, float kf, float t, float fs) {
    vec3 rad = j.xv * cos(th) + j.zv * sin(th), tn = -j.xv * sin(th) + j.zv * cos(th);
    float wv = sin(fs * 6.0 - t * 1.3 + j.sp + kf * 1.9) * 0.30 * fs;
    return trail(j, j.al * fs, fi) + j.u * (S.z * 0.5) * j.R + (rad * (0.10 + 0.14 * fs) + tn * wv) * j.R;
}
vec4 pelagic_arm_vs(int vid, int iid) {
    int ji = iid / 4, k = iid - ji * 4;
    if (ji >= MESH_JELLY || opacity <= 0.003) return PNOWHERE;
    float t = time + START;
    PView v = pview(t); Water W = water(t);
    Jelly j = jelly(ji, t);
    float fd = pfade(j, v);
    if (fd < 0.01) return PNOWHERE;
    vec4 S = bellShape(j.pc);
    float fi = float(ji), kf = float(k), th = kf * 1.5708 + 0.3;
    int quad, along; float side;
    pcorner(vid, quad, along, side);
    float d = 1.0 / float(SEGS), fs = float(quad + along) * d;
    vec3 P = parm(j, S, fi, th, kf, t, fs);
    float energy;
    vec4 c = pjoint(v, P, parm(j, S, fi, th, kf, t, max(fs - d, 0.0)),
                    parm(j, S, fi, th, kf, t, min(fs + d, 1.0)), side,
                    0.048 * (1.0 - 0.6 * fs) * j.R + length(P - v.ro) * 0.0010, energy);
    pv0 = vec4(side, energy * fd, fs, kf);
    pv1 = vec4(waterLight(P, t, W), length(P - v.ro));
    return c;
}
#endif

#ifdef PUIKIT_MESH
vec4 pelagic_arm_fs(vec4 pos) {
    float t = time + START; Water W = water(t);
    float frill = 0.75 + 0.25 * sin(pv0.z * 6.0 * 18.0 + t * 1.2 + pv0.w);
    float x = pv0.x * 2.2 / frill;
    float a = min(exp(-x * x) * pv0.y, 1.0) * 0.38;
    vec3 col = a * vec3(0.80, 0.78, 0.98) * (pv1.xyz * 0.06 + W.hi * 1.1) * exp(-W.sig * pv1.w);
    return vec4(col * EXPOSURE, a * 0.4);
}
#endif

// --- marine snow: a billboard per occupied cell round the camera -------------------
#ifdef PUIKIT_VERTEX_STAGE
vec4 pelagic_snow_vs(int vid, int iid) {
    float t = time + START;
    PView v = pview(t); Water W = water(t);
    float CS = 1.6;
    int n2 = SNOW_N * SNOW_N;
    int iz = iid / n2, r = iid - iz * n2, iy = r / SNOW_N, ix = r - iy * SNOW_N;
    vec3 ip = floor(v.ro / CS) + vec3(float(ix), float(iy), float(iz)) - float(SNOW_N / 2);
    vec3 h = h33(ip + 17.0);
    if (h.x <= 0.55) return PNOWHERE;
    vec3 cpos = (ip + 0.15 + 0.7 * h + 0.12 * sin(t * vec3(0.31, 0.23, 0.27) + h * 40.0)
                 - vec3(0.0, fract(t * 0.004 * (1.0 + h.y)), 0.0)) * CS;
    if (cpos.y > SURF || cpos.y < FLOOR_Y) return PNOWHERE;
    vec4 c = pclip(v, cpos);
    float tt = length(cpos - v.ro);
    if (c.w < 0.05 || tt > 20.0) return PNOWHERE;
    float sz = 0.010 + 0.020 * h.z + tt * 0.0035 + abs(tt - 7.0) * 0.0025;
    float pix = ppix(v, c.w);
    float sig = max(sz, 0.6 * pix);
    float amp = (0.010 + 0.02 * h.y) / (sz * 30.0) * (sz / sig) * (sz / sig);
    int quad, along; float side;
    pcorner(vid, quad, along, side);
    vec2 corner = vec2(along == 1 ? 1.0 : -1.0, side);
    c.xy += corner * (2.2 * sig / pix) / (v.res * 0.5) * c.w;
    vec3 col = amp * vec3(0.7, 0.95, 1.0) * (W.hi * 6.0 + 0.15) * exp(-W.sig * tt)
             * smoothstep(20.0, 14.0, tt);
    pv0 = vec4(corner, 0.0, 0.0);
    pv1 = vec4(col, 0.0);
    return c;
}
#endif

#ifdef PUIKIT_MESH
vec4 pelagic_snow_fs(vec4 pos) {
    vec2 x = pv0.xy * 2.2;
    return vec4(pv1.rgb * exp(-dot(x, x)) * EXPOSURE, 0.0);
}
#endif
"""


def mesh_glsl(count: int) -> str:
    return MESH_GLSL % dict(count=int(count), bell_u=BELL_U, bell_v=BELL_V, segs=SEGMENTS,
                            rim=RIM_SEGMENTS, snow=SNOW_GRID)


JELLY_TARGET = "pjelly"

#: The scene pass's read of :data:`JELLY_TARGET` (slot filled in), and
#: where it composites it: over the water and shafts, as the volume scene
#: composites its jellyfish.
JELLY_FETCH = """
uniform sampler2D puikit_s{slot}_pjelly;
vec4 jellyFetch(vec2 pos, vec2 res) {{
#ifdef XEFM_GRAPH
    // A render graph's target is the size it reads, sampled clamped at its edges.
    return textureLod(puikit_s{slot}_pjelly, pos / res, float(0));
#else
    vec4 info = pass_inputs[{slot}];
    float s = info.w > 0.0 ? info.w : 1.0;
    vec2 h = 0.5 / max(info.xy, vec2(1.0, 1.0));
    return textureLod(puikit_s{slot}_pjelly, clamp(pos / res, h, 1.0 - h) * s, float(0));
#endif
}}
"""
JELLY_COMPOSITE = ("    col = col * jT + jc;\n",
                   "    col = col * jT + jc;\n"
                   "    { vec4 jl = jellyFetch(pos, res); col = col * (1.0 - jl.a) + jl.rgb; }\n")


def bell_passes(inputs: tuple, count: int) -> tuple:
    """Clear :data:`JELLY_TARGET`, then march each bell into it inside its quad.
    Run ahead of the scene pass, which reads it."""
    from puikit.background import Pass
    return (Pass("pelagic_clear", JELLY_TARGET),
            Pass("pelagic_bellv_fs", JELLY_TARGET, inputs=inputs, vertex="pelagic_bellv_vs",
                 vertices=6, instances=max(0, int(count)), blend="over"))


def mesh_passes(inputs: tuple, count: int, snow: bool = True, bell: str = "volume") -> tuple:
    """The geometry passes, drawn over the scene target after the scene pass:
    snow (added), then per jellyfish the bell, gonads and margin (over), the
    oral arms (over) and the tentacles (added)."""
    from puikit.background import Pass
    n = max(0, int(count))
    passes = []
    if snow:
        passes.append(Pass("pelagic_snow_fs", "scene", inputs=inputs, vertex="pelagic_snow_vs",
                           vertices=6, instances=SNOW_GRID ** 3, blend="add"))
    if n and bell != "volume":   # "volume": bell_passes, ahead of the scene pass
        passes += [
            Pass("pelagic_bell_fs", "scene", inputs=inputs, vertex="pelagic_bell_vs",
                 vertices=BELL_U * BELL_V * 6, instances=n, blend="over"),
            Pass("pelagic_gonad_fs", "scene", inputs=inputs, vertex="pelagic_gonad_vs",
                 vertices=6, instances=n, blend="over"),
            Pass("pelagic_rim_fs", "scene", inputs=inputs, vertex="pelagic_rim_vs",
                 vertices=RIM_SEGMENTS * 6, instances=n, blend="over"),
        ]
    if n:
        passes += [
            Pass("pelagic_arm_fs", "scene", inputs=inputs, vertex="pelagic_arm_vs",
                 vertices=SEGMENTS * 6, instances=n * ARMS, blend="over"),
            Pass("pelagic_tentacle_fs", "scene", inputs=inputs, vertex="pelagic_tentacle_vs",
                 vertices=SEGMENTS * 6, instances=n * TENTACLES, blend="add"),
        ]
    return tuple(passes)
