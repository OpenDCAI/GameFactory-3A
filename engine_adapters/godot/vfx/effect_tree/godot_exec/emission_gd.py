# -*- coding: utf-8 -*-
"""Godot code for emission: analytic particle process shaders (cards, point-cloud shapes, mesh particles, Niagara
stand-ins), per-particle data textures and per-frame hooks for single meshes.

All motion is a closed-form function of time, as in UE, so a tree renders the same frames on every run.
"""
import json
import math
import struct

from . import emission_ue as U

PW_MAX = 4096


def pack(fields, n):
    pw = max(1, min(n, PW_MAX))
    pb = (n + pw - 1) // pw
    buf = bytearray()
    for fld in fields:
        rows = [(0.0, 0.0, 0.0, 0.0)] * (pw * pb)
        rows[:n] = fld
        for v in rows:
            buf += struct.pack("<4e", *(max(-6.0e4, min(6.0e4, float(x))) for x in v))
    return pw, pb, bytes(buf).hex()


def _f(x):
    x = float(x)
    if not math.isfinite(x):
        x = 0.0
    return repr(round(x, 6)) if abs(x) < 1e7 else "%.1f" % x


def _v3(v):
    return "vec3(%s, %s, %s)" % (_f(v[0]), _f(v[1]), _f(v[2]))


_LUT_FIRE = None


def lut_fire():
    global _LUT_FIRE
    if _LUT_FIRE is None:
        try:
            from PIL import Image
            im = Image.open(U.os.path.join(U.VFX_EDIT, "data", "tex3b", "luts", "lut_fire.png")).convert("RGB")
            w = im.size[0]
            _LUT_FIRE = [im.getpixel((min(w - 1, int(round(t * (w - 1)))), 0)) for t in (0.0, 0.25, 0.5, 0.75, 1.0)]
        except Exception:                                        # noqa: BLE001
            _LUT_FIRE = [(40, 8, 2), (160, 40, 8), (255, 120, 30), (255, 200, 90), (255, 250, 220)]
    return _LUT_FIRE


def lut5(lut):
    if lut is None:
        return lut_fire()
    a, m, b = lut
    mix = lambda p, q, k: tuple(p[i] + (q[i] - p[i]) * k for i in range(3))
    return [a, mix(a, m, 0.5), m, mix(m, b, 0.5), b]


HEAD = """shader_type particles;
render_mode disable_velocity, disable_force, keep_data;
uniform sampler2D pdata : filter_nearest, repeat_disable;
uniform float tt = 0.0;
const int PW = %(pw)d;
const int PB = %(pb)d;
vec4 fd(int i, int f) { return texelFetch(pdata, ivec2(i %% PW, f * PB + i / PW), 0); }
vec3 g3(vec3 u) { return vec3(u.x, u.z, u.y) * 0.01; }
float sstep(float e0, float e1, float x) { return e1 <= e0 ? step(e0 + 1e-6, x) : smoothstep(e0, e1, x); }
"""

TAIL = """
void start() { mat4 T; vec4 C; vec4 CU; vec3 V; calc(int(INDEX), T, C, CU, V); TRANSFORM = T; COLOR = C; CUSTOM = CU; VELOCITY = V; }
void process() { mat4 T; vec4 C; vec4 CU; vec3 V; calc(int(INDEX), T, C, CU, V); TRANSFORM = T; COLOR = C; CUSTOM = CU; VELOCITY = V; ACTIVE = true; }
"""

CARD_BODY = """
vec3 s2l(vec3 c) { return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c)); }
vec3 l2s(vec3 c) { return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), c)); }
vec3 lutc0(float x) {
\tx = clamp(x, 0.0, 1.0) * 4.0;
\tvec3 L0 = %(l0)s; vec3 L1 = %(l1)s; vec3 L2 = %(l2)s; vec3 L3 = %(l3)s; vec3 L4 = %(l4)s;
\tvec3 c = x < 1.0 ? mix(L0, L1, x) : x < 2.0 ? mix(L1, L2, x - 1.0) : x < 3.0 ? mix(L2, L3, x - 2.0) : mix(L3, L4, x - 3.0);
\t// UE samples the 256-texel band with wrap addressing: within half a texel of an end the other end comes in
\t// (half and half at exactly 0 or 1, where a card at the top of its group sits)
\tfloat we = clamp(max(0.5 - x * 64.0, x * 64.0 - 255.5), 0.0, 0.5);
\treturn l2s(mix(s2l(c), s2l(x < 2.0 ? L4 : L0), we));   // the texture filter blends decoded (linear) texels
}
vec3 lutc(float x) { return s2l(lutc0(x)); }
void calc(int i, out mat4 T, out vec4 C, out vec4 CU, out vec3 V) {
\tvec4 d0 = fd(i, 0);
\tvec3 W = d0.xyz;
\tfloat idx = d0.w;
\tfloat hgt = fd(i, 1).x;
\tfloat TT = tt;
\tconst float Start = %(start)s; const float Dur = %(dur)s; const float Spread = %(spread)s;
\tconst float Jitter = %(jitter)s; const float Settle = %(settle)s;
\tconst float Rise = %(rise)s; const float Period = %(period)s; const float Wander = %(wander)s;
\tconst float Sc = %(scatter)s;
\tconst vec3 GatherFrom = %(gather)s;
\tconst vec3 OrbitCenter = %(orbc)s;
\tconst vec3 P9 = %(p9)s;
\tconst float Grav = %(grav)s; const float Drag = %(drag)s; const float OrbW = %(orbw)s;
\tconst float Tum = %(tum)s; const float PulseA = %(pulse)s; const float GrowFrom = %(gfrom)s;
\tconst float Radial = %(radial)s; const float GrowDur = %(gdur)s; const float SideSp = %(side)s;
\tconst float GrowDelay = %(gdelay)s; const float GrowTo = %(gto)s; const float Trail = %(trail)s;
\tconst float RotRand = %(rot_rand)s; const float SizeJit = %(size_jit)s; const float CScale = %(cscale)s;
\tconst float LifeG0 = %(lg0)s; const float LifeG1 = %(lg1)s; const float RotRate = %(rot_rate)s;
\tconst vec3 P18 = %(spawn_j)s;
\tconst vec3 P19 = %(flow)s;
\tconst float FadeB = %(fade_bottom)s;
\tconst float CM = %(curve)s; const float Tot = %(tot)s; const float EnvEnd = %(env_end)s;
\tconst vec3 PIVOT = %(pivot)s;
\tconst vec3 P22 = %(x22)s; const vec3 P25 = %(x25)s; const vec3 P26 = %(x26)s; const vec3 P28 = %(x28)s; const vec3 P29 = %(x29)s; const vec3 P30 = %(x30)s;
\tconst vec3 SP[16] = { %(xsp)s };
\tfloat Per = max(Period, 0.01);
\tfloat delay = fract(idx * 7.31 + fract(idx * 113.7)) * Spread;
\tfloat t = clamp((TT - Start - delay) / max(Dur, 1e-3), 0.0, 1.0);
\tfloat ease = 1.0 - pow(1.0 - t, 3.0);
\tvec3 fromOff = GatherFrom - W;
\tfloat gS = mix(1.0, clamp(P29.z, 0.0, 1.0), step(1e-4, P29.z));   // gather_scatter.strength < 1: only this share of the way
\tvec3 off = fromOff * mix(1.0 - ease, ease, Sc) * gS;
\tvec3 jit = vec3(sin(TT * 3.1 + idx * 61.0), sin(TT * 2.7 + idx * 37.0), sin(TT * 3.7 + idx * 17.0)) * Jitter * (Settle + (1.0 - Settle) * (1.0 - ease));
\tfloat prog = fract(TT / Per + idx);
\tvec3 rise = vec3(sin(idx * 40.0 + TT * 0.8), cos(idx * 23.0 + TT * 0.7), 0.0) * Wander * prog + vec3(0.0, 0.0, 1.0) * Rise * prog * Per;
\trise *= step(0.001, abs(Rise));
\tfloat sz = mix(0.35 + 0.65 * ease, 1.0 - 0.5 * ease, Sc);
\tvec3 rel = W - OrbitCenter;
\tfloat age = prog * Per;
\tfloat fdr = mix(age, (1.0 - exp(-Drag * age)) / max(Drag, 1e-3), step(1e-4, Drag));
\tfloat h1 = fract(idx * 91.7) - 0.5; float h2 = fract(idx * 57.3) - 0.5;
\tvec3 v = P9 + vec3(h1, h2, 0.0) * 2.0 * SideSp + normalize(rel + vec3(1e-3, 0.0, 0.0)) * Radial;
\tvec3 mv = v * fdr + vec3(0.0, 0.0, 1.0) * 0.5 * Grav * age * age;
\tfloat ang = OrbW * (TT - Trail * age);
\tvec3 orbOff = vec3(rel.x * cos(ang) - rel.y * sin(ang) - rel.x, rel.x * sin(ang) + rel.y * cos(ang) - rel.y, 0.0);
\tfloat gk = clamp((TT - GrowDelay) / max(GrowDur, 1e-3), 0.0, 1.0);
\tfloat gsc = mix(1.0, mix(GrowFrom, GrowTo, gk), step(1e-4, GrowDur));
\tvec3 growOff = rel * (gsc - 1.0);
\tfloat pmul = 1.0 + PulseA * sin(TT * 6.2831853 / 1.5);
\tfloat ta = (Tum * TT + idx * 6.2831853) * step(1e-4, abs(Tum));
\tta += (fract(idx * 29.7) - 0.5) * 6.2831853 * RotRand + h1 * 2.0 * RotRate * age;
\tfloat lookS = CScale * (1.0 + SizeJit * (fract(idx * 173.3) * 2.0 - 1.0)) * mix(1.0, mix(LifeG0, LifeG1, pow(prog, 0.6)), step(0.001, abs(Rise)));
\tfloat lifeOn = step(0.001, abs(Rise));
\tfloat cyc = floor(TT / Per + idx);
\tvec3 hj = fract(sin(vec3(idx * 127.1 + cyc * 311.7, idx * 269.5 + cyc * 183.3, idx * 419.2 + cyc * 371.9)) * 43758.5453) * 2.0 - 1.0;
\tvec3 spawnJ = hj * P18 * lifeOn;
\tvec3 fpos = (W + spawnJ) * P19.y;
\tvec3 flow = vec3(sin(fpos.z * 1.7 + fpos.y + TT * 0.9), cos(fpos.x * 1.3 + fpos.z * 0.6 + TT * 0.7), 0.35 * sin(fpos.y * 1.1 + fpos.x * 0.8 + TT * 1.1)) * P19.x * min(age, 1.2) * lifeOn;
\tvec2 relh = (W.xy + spawnJ.xy) - OrbitCenter.xy;
\tvec3 taper = vec3(-relh * P19.z * clamp(prog, 0.0, 1.0), 0.0) * lifeOn;
\tvec3 velW = v + vec3(0.0, 0.0, Rise * step(0.001, abs(Rise)) + Grav * age);
\t// extended preset (agent_ext.py points_hlsl_ax); every block is off when its parameters are zero
\t// projectile_arc (P25 start, UE cm; P26 = seconds, arc height cm, per-card stagger s)
\tfloat arcOn = step(1e-4, P26.x);
\tfloat fa = clamp((TT - Start - fract(idx * 3.7) * P26.z) / max(P26.x, 1e-3), 0.0, 1.0);
\tvec3 arcOff = arcOn * ((P25 - OrbitCenter) * (1.0 - fa) + vec3(0.0, 0.0, 1.0) * P26.y * 4.0 * fa * (1.0 - fa));
\t// flow_along_spline (P28 = on, path lengths per second, once; P29 = start s, per-card stagger s; SP = the path as 16
\t// points at equal arc length, UE cm); body_length (P30 = share of the path, head start)
\tfloat spOn = step(0.5, P28.x);
\tfloat spBd = 1e20; float spU0 = 0.0; vec3 spQ0 = W;
\tfor (int spk = 0; spk < 15; spk++) {
\t\tvec3 spA = SP[spk]; vec3 spAB = SP[spk + 1] - spA;
\t\tfloat spH = clamp(dot(W - spA, spAB) / max(dot(spAB, spAB), 1e-4), 0.0, 1.0);
\t\tvec3 spQ = spA + spAB * spH;
\t\tfloat spD = dot(W - spQ, W - spQ);
\t\tif (spD < spBd) { spBd = spD; spU0 = (float(spk) + spH) / 15.0; spQ0 = spQ; }
\t}
\tfloat spU = spU0 + P28.y * max(TT - P29.x - fract(idx * 5.3) * P29.y, 0.0);
\tfloat bodyOn = step(1e-4, P30.x);
\tspU = mix(spU, P30.y + P28.y * max(TT - P29.x, 0.0) - idx * P30.x, bodyOn);
\tfloat spUw = mix(mix(fract(spU), min(spU, 1.0), step(0.5, P28.z)), clamp(spU, 0.0, 1.0), bodyOn);
\tfloat spS = spUw * 15.0; float spI = clamp(floor(spS), 0.0, 14.0);
\tvec3 spPos = mix(SP[int(spI)], SP[int(spI) + 1], clamp(spS - spI, 0.0, 1.0));
\tvec3 spOff = spOn * (spPos - spQ0);
\tfloat spFade = mix(smoothstep(0.0, 0.04, spUw) * (1.0 - smoothstep(0.96, 1.0, spUw)), step(spU, 1.0), step(0.5, P28.z));
\tspFade = mix(spFade, step(0.0, spU) * step(spU, 1.0), bodyOn);
\tsz *= mix(1.0, spFade, spOn);
\tvec3 P = g3(W + arcOff + spOff + off + jit + rise + mv + orbOff + growOff + spawnJ + flow + taper) - PIVOT;
\tfloat s = max(sz * pmul * gsc * lookS, 0.0);
\t
\tfloat pulse = 0.85 + 0.15 * sin(TT * 4.0 + idx * 12.0);
\tfloat life = mix(1.0, smoothstep(0.0, 0.12, prog) * (1.0 - smoothstep(0.55, 1.0, prog)), lifeOn);
\tfloat fadeBottom = sstep(0.0, FadeB, hgt);
\tvec3 col = lutc(mix(hgt, prog, lifeOn));
\tfloat a = mix(ease, 1.0 - 0.9 * ease, Sc) * fadeBottom * life;
\tfloat tc = clamp((TT - Start) / max(Tot, 1e-3), 0.0, 1.0);
\tfloat inW = step(0.0, TT - Start) * step(TT - Start, Tot);
\tfloat eE = smoothstep(0.0, 0.10, tc) * (1.0 - smoothstep(0.80, 1.0, tc));
\tfloat cf = 1.0;
\tcf = mix(cf, inW * (1.0 - smoothstep(0.97, 1.0, tc)), step(0.5, CM) * step(CM, 1.5));
\tcf = mix(cf, tc * inW * (1.0 - smoothstep(0.94, 1.0, tc)), step(1.5, CM) * step(CM, 2.5));
\tcf = mix(cf, (1.0 - tc) * smoothstep(0.0, 0.03, tc), step(2.5, CM) * step(CM, 3.5));
\tcf = mix(cf, tc * tc * inW * (1.0 - smoothstep(0.94, 1.0, tc)), step(3.5, CM) * step(CM, 4.5));
\tcf = mix(cf, eE * (0.3 + 0.7 * (0.5 + 0.5 * sin(TT * 6.2831853 * 2.0))), step(4.5, CM) * step(CM, 5.5));
\tcf = mix(cf, eE * mix(0.2, 1.0, step(0.4, fract(floor(TT * 12.0) * 0.61803398875 + 0.17))), step(5.5, CM));
\tcf = mix(cf, step(0.0, TT - Start) * (1.0 - smoothstep(0.85, 1.0, tc)), step(CM, 0.5) * step(0.5, EnvEnd));
\ta *= cf;
\t// flicker (P22.x per second, P22.y amount); the per-pixel extensions are in the card material
\tfloat flk = fract(sin(floor(TT * max(P22.x, 0.01) + idx * 7.0) * 12.9898 + idx * 78.233) * 43758.5453);
\ta *= mix(1.0, step(0.35, flk) * (0.6 + 0.4 * flk), clamp(P22.y, 0.0, 1.0));
\tT = mat4(vec4(s, 0.0, 0.0, 0.0), vec4(0.0, s, 0.0, 0.0), vec4(0.0, 0.0, s, 0.0), vec4(P, 1.0));
\tC = vec4(col * pulse, clamp(a, 0.0, 1.0));
\tCU = vec4(ta, prog, idx, age);
\tV = g3(velW);
}
"""


def card_shader(spec, pivot_g):
    pts = spec["pts"]
    n = len(pts)
    if spec["mode"] == "pcache":
        hs = spec["hs"]
    else:
        zs = [p[2] for p in pts]
        z0, zr = min(zs), max(max(zs) - min(zs), 1.0)
        z0 -= spec.get("z_lower", 0.0)
        hs = [(p[2] - z0) / zr for p in pts]
    f0 = [(p[0], p[1], p[2], U._hash_idx(p)) for p in pts]
    f1 = [(h, 0.0, 0.0, 0.0) for h in hs]
    pw, pb, b64 = pack([f0, f1], n)
    L = lut5(spec.get("lut"))
    ax = spec.get("ax") or {}
    zero = (0.0, 0.0, 0.0)
    sub = {k: _f(spec[k]) for k in ("start", "dur", "spread", "jitter", "settle", "rise", "period", "wander", "scatter",
                                     "grav", "drag", "orbw", "tum", "pulse", "gfrom", "radial", "gdur", "side", "gdelay", "gto", "trail",
                                     "rot_rand", "size_jit", "cscale", "lg0", "lg1", "rot_rate", "fade_bottom", "curve", "tot", "env_end")}
    sub.update({"gather": _v3(spec["gather"]), "orbc": _v3(spec["orbc"]), "p9": _v3(spec["P9"]), "spawn_j": _v3(spec["spawn_j"]),
                "flow": _v3(spec["flow"]), "pivot": _v3(pivot_g), "pw": pw, "pb": pb})
    sub.update({"x%d" % k: _v3(ax.get("P%d" % k, zero)) for k in (22, 25, 26, 28, 29, 30)})
    sub["xsp"] = ", ".join(_v3(ax.get("F%d" % k, zero)) for k in range(16))
    for j in range(5):
        sub[f"l{j}"] = _v3([c / 255.0 for c in L[j]])
    code = HEAD % sub + CARD_BODY % sub + TAIL
    if spec.get("lut_file"):                     # a colour band from a file (iridescent): 17 samples instead of 5
        code = _lut_from_file(code, spec["lut_file"])
    return code, (pw, pb * 2, b64), n


def _lut_from_file(code, path, n=17):
    from PIL import Image
    im = Image.open(path).convert("RGB")
    w = im.size[0]
    cols = [im.getpixel((min(w - 1, int(round(k * (w - 1) / (n - 1)))), 0)) for k in range(n)]
    a, b = code.index("vec3 lutc0(float x) {"), code.index("vec3 lutc(float x)")
    fn = ("vec3 lutc0(float x) {\n\tconst vec3 LL[%d] = { %s };\n\tx = clamp(x, 0.0, 1.0) * %d.0;\n"
          "\tint i = int(min(floor(x), %d.0));\n\tvec3 c = mix(LL[i], LL[i + 1], x - float(i));\n"
          "\tfloat xs = x * %s;\n\tfloat we = clamp(max(0.5 - xs, xs - 255.5), 0.0, 0.5);\n"
          "\treturn l2s(mix(s2l(c), s2l(xs < 128.0 ? LL[%d] : LL[0]), we));\n}\n"
          % (n, ", ".join(_v3([c / 255.0 for c in col]) for col in cols), n - 1, n - 2, _f(256.0 / (n - 1)), n - 1))
    return code[:a] + fn + code[b:]


MESH_BODY = """
mat3 uer(float r, float p, float y) {
\tfloat sp = sin(radians(p)); float cp = cos(radians(p));
\tfloat sy = sin(radians(y)); float cy = cos(radians(y));
\tfloat sr = sin(radians(r)); float cr = cos(radians(r));
\tvec3 r0 = vec3(cp * cy, cp * sy, sp);
\tvec3 r1 = vec3(sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp);
\tvec3 r2 = vec3(-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp);
\treturn mat3(r0.xzy, r2.xzy, r1.xzy);
}
void calc(int i, out mat4 T, out vec4 C, out vec4 CU, out vec3 V) {
\tvec4 d0 = fd(i, 0); vec4 d1 = fd(i, 1); vec4 d2 = fd(i, 2); vec4 d3 = fd(i, 3); vec4 d4 = fd(i, 4); vec4 d5 = fd(i, 5);
\tfloat t = tt;
\tconst vec3 PIVOT = %(pivot)s;
\tconst float PULSE = %(pulse)s;
\tconst float HAS_GROW = %(has_grow)s; const float G0 = %(g0)s; const float G1 = %(g1)s; const float GDEL = %(gdel)s; const float GDUR = %(gdur)s; const float GOUT = %(gout)s;
\tconst float HAS_SW = %(has_sw)s; const float SWDEG = %(swdeg)s; const float SWPER = %(swper)s; const float SWAX = %(swax)s;
\tconst float HAS_ORB = %(has_orb)s; const vec3 OC = %(oc)s; const float OVERT = %(overt)s; const float OW = %(ow)s; const float OBOB = %(obob)s; const float OIN = %(oin)s; const float OFACE = %(oface)s;
\tconst float HAS_ARC = %(has_arc)s; const vec3 AST = %(ast)s; const float AFL = %(afl)s; const float ALIFT = %(alift)s;
\tvec3 base = d0.xyz;
\tfloat roll = d1.x; float pitch = d1.y; float yaw = d1.z;
\tfloat sd = d2.w * 360.0 * t / 3.0;
\tyaw += d1.w < 0.5 ? sd : 0.0;
\troll += (d1.w > 0.5 && d1.w < 1.5) ? sd : 0.0;
\tpitch += (d1.w > 1.5 && d1.w < 2.5) ? sd : 0.0;
\tif (HAS_SW > 0.5) {
\t\tfloat sw = SWDEG * sin(6.2831853 * t / max(SWPER, 0.05));
\t\troll += SWAX > 0.5 && SWAX < 1.5 ? sw : 0.0;
\t\tpitch += SWAX > 1.5 ? sw : 0.0;
\t\tyaw += SWAX < 0.5 ? sw : 0.0;
\t}
\tfloat s = 1.0 + (PULSE + d5.x) * sin(t * 6.2831853 / 1.5);
\tif (HAS_GROW > 0.5) {
\t\tfloat gd = d4.z >= 0.0 ? d4.z : GDEL;
\t\tfloat gk = clamp((t - gd) / max(GDUR, 1e-3), 0.0, 1.0);
\t\tif (GOUT > 0.5) gk = 1.0 - pow(1.0 - gk, 2.6);
\t\ts *= G0 + (G1 - G0) * gk;
\t}
\tvec3 L = base;
\tif (HAS_ORB > 0.5) {
\t\tvec2 od = OVERT > 0.5 ? vec2(base.y - OC.y, base.z - OC.z) : vec2(base.x - OC.x, base.y - OC.y);
\t\tvec2 oc = OVERT > 0.5 ? OC.yz : OC.xy;
\t\tfloat a = atan(od.y, od.x) + OW * t;
\t\tif (OFACE > 0.5) yaw += degrees(OW * t);
\t\tfloat rr = max(4.0, length(od) - OIN * t);
\t\tif (OVERT > 0.5) { L = vec3(base.x, oc.x + rr * cos(a), oc.y + rr * sin(a)); }
\t\telse { L = vec3(oc.x + rr * cos(a), oc.y + rr * sin(a), base.z + OBOB * sin(2.0 * a)); }
\t}
\tif (d4.w > 0.5) {
\t\tfloat fac = d3.w <= 0.0 ? t : (1.0 - exp(-d3.w * t)) / d3.w;
\t\tL += d3.xyz * fac;
\t}
\tif (HAS_ARC > 0.5) {
\t\tfloat k = clamp((t - max(d4.x, 0.0)) / max(AFL, 1e-3), 0.0, 1.0);
\t\tL = AST + (base - AST) * k + vec3(0.0, 0.0, ALIFT * 4.0 * k * (1.0 - k));
\t}
\tfloat f0 = floor(d0.w * 30.0 + 0.5); float f1 = min(90.0, floor(d4.y * 30.0 + 0.5));
\tfloat fr = t * 30.0;
\tfloat vis = step(f0, fr + 0.5) * step(fr + 0.5, f1);
\tmat3 B = uer(roll, pitch, yaw);
\tvec3 sc = vec3(d2.x, d2.z, d2.y) * s * vis;
\tvec3 P = vis > 0.5 ? g3(L) - PIVOT : vec3(0.0, -1.0e4, 0.0);
\tT = mat4(vec4(B[0] * sc.x, 0.0), vec4(B[1] * sc.y, 0.0), vec4(B[2] * sc.z, 0.0), vec4(P, 1.0));
\tC = vec4(1.0, 1.0, 1.0, vis);
\tfloat lt = t - d0.w;
\tfloat wl = max(d4.y - d0.w, 1e-3);
\tCU = vec4(0.0, clamp(lt / wl, 0.0, 1.0), clamp(lt / wl, 0.0, 1.0), lt);
\tV = vec3(0.0);
}
"""

AXIS = {"yaw": 0.0, "roll": 1.0, "pitch": 2.0}


def mesh_shader(inst, em, pivot_g):
    n = len(inst)
    f0, f1, f2, f3, f4, f5 = [], [], [], [], [], []
    for it in inst:
        win = it.get("win") or (-6.0e4, 6.0e4)
        sx = it.get("scale_xyz") or (it["scale_rel"],) * 3
        f0.append((*it["pos"], win[0]))
        f1.append((*it["rot"], AXIS.get(it["spin_axis"], 3.0)))
        f2.append((sx[0], sx[1], sx[2], it["spin"]))
        dr = it.get("drift")
        f3.append((*(dr or (0.0, 0.0, 0.0)), it.get("drift_decay", 0.0)))
        f4.append((it["arc_delay"] if it.get("arc_delay") is not None else (em["arc"]["delay"] if em.get("arc") else -1.0),
                   win[1], it["grow_delay"] if it.get("grow_delay") is not None else -1.0, 1.0 if dr else 0.0))
        f5.append((it.get("pulse_default", 0.0), 0.0, 0.0, 0.0))
    pw, pb, b64 = pack([f0, f1, f2, f3, f4, f5], n)
    g, sw, o, a = em.get("grow"), em.get("swing"), em.get("orbit"), em.get("arc")
    sub = {"pw": pw, "pb": pb, "pivot": _v3(pivot_g), "pulse": _f(em.get("pulse", 0.0)),
           "has_grow": _f(1.0 if g else 0.0), "g0": _f(g["from"] if g else 1.0), "g1": _f(g["to"] if g else 1.0),
           "gdel": _f(g["delay"] if g else 0.0), "gdur": _f(g["dur"] if g else 1.0), "gout": _f(1.0 if (g and g["ease_out"]) else 0.0),
           "has_sw": _f(1.0 if sw else 0.0), "swdeg": _f(sw["deg"] if sw else 0.0), "swper": _f(sw["period"] if sw else 1.0),
           "swax": _f(AXIS.get(sw["axis"], 0.0) if sw else 0.0),
           "has_orb": _f(1.0 if o else 0.0), "oc": _v3(o["c"] if o else (0, 0, 0)), "overt": _f(1.0 if (o and o["vertical"]) else 0.0),
           "ow": _f(o["w"] if o else 0.0), "obob": _f(o["bob"] if o else 0.0), "oin": _f(o["inward"] if o else 0.0),
           "oface": _f(1.0 if (o and o["face"]) else 0.0),
           "has_arc": _f(1.0 if a else 0.0), "ast": _v3(a["start"] if a else (0, 0, 0)), "afl": _f(a["flight"] if a else 1.0),
           "alift": _f(a["lift"] if a else 0.0)}
    code = HEAD % sub + MESH_BODY % sub + TAIL
    return code, (pw, pb * 6, b64), n


def particle_lines(el, code, data, n):
    nn = el.n
    pw, ph, b64 = data
    return [f"\tvar {nn}sh := Shader.new()",
            f"\t{nn}sh.code = {json.dumps(code)}",
            f"\tvar {nn}pm := ShaderMaterial.new()",
            f"\t{nn}pm.shader = {nn}sh",
            f"\tvar {nn}pimg := Image.create_from_data({pw}, {ph}, false, Image.FORMAT_RGBAH, \"{b64}\".hex_decode())",
            f"\t{nn}pm.set_shader_parameter('pdata', ImageTexture.create_from_image({nn}pimg))",
            f"\t{nn}pm.set_shader_parameter('tt', 0.0)"]


def particle_tick(el):
    fn = f"{el.n}_emtick"
    src = [f"func {fn}(e: Dictionary, t: float, dl: float) -> void:",
           "\tif not bool(e.get('em_on', false)):",
           "\t\t(e.node as GPUParticles3D).emitting = true",
           "\t\te.em_on = true",
           "\t(e.pm as ShaderMaterial).set_shader_parameter('tt', t)"]
    return fn, "\n".join(src) + "\n"


def single_mesh_tick(el, it, em, prev_tick=None):
    nn = el.n
    fn = f"{nn}_emtick"
    r0, p0, y0 = (float(x) for x in it["rot"])
    g, sw, o, a = em.get("grow"), em.get("swing"), em.get("orbit"), em.get("arc")
    win = it.get("win")
    dr = it.get("drift")
    S = [f"func {nn}_uer(r: float, p: float, y: float) -> Basis:",
         "\tvar sp := sin(deg_to_rad(p))", "\tvar cp := cos(deg_to_rad(p))",
         "\tvar sy := sin(deg_to_rad(y))", "\tvar cy := cos(deg_to_rad(y))",
         "\tvar sr := sin(deg_to_rad(r))", "\tvar cr := cos(deg_to_rad(r))",
         "\tvar r0 := Vector3(cp * cy, cp * sy, sp)",
         "\tvar r1 := Vector3(sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)",
         "\tvar r2 := Vector3(-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)",
         "\treturn Basis(Vector3(r0.x, r0.z, r0.y), Vector3(r2.x, r2.z, r2.y), Vector3(r1.x, r1.z, r1.y))",
         "",
         f"func {fn}(e: Dictionary, t: float, dl: float) -> void:",
         "\tvar nd := e.node as Node3D",
         "\tif not e.has('em_b0'):",
         "\t\te.em_b0 = nd.transform.basis",
         "\t\te.em_p0 = nd.position",
         "\tvar b0: Basis = e.em_b0",
         "\tvar p0: Vector3 = e.em_p0",
         f"\tvar roll := {r0!r}", f"\tvar pitch := {p0!r}", f"\tvar yaw := {y0!r}",
         f"\tvar sd := {float(it['spin'])!r} * 360.0 * t / 3.0"]
    ax = it.get("spin_axis", "yaw")
    if ax in ("yaw", "roll", "pitch") and it["spin"]:
        S.append(f"\t{ax} += sd")
    if sw:
        S.append(f"\t{ {'roll': 'roll', 'pitch': 'pitch'}.get(sw['axis'], 'yaw') } += {sw['deg']!r} * sin(TAU * t / {sw['period']!r})")
    S.append(f"\tvar s := 1.0 + {float(em.get('pulse', 0.0))!r} * sin(t * TAU / 1.5)")
    if g:
        S += [f"\tvar gk := clampf((t - {g['delay']!r}) / {g['dur']!r}, 0.0, 1.0)"]
        if g["ease_out"]:
            S.append("\tgk = 1.0 - pow(1.0 - gk, 2.6)")
        S.append(f"\ts *= {g['from']!r} + ({g['to']!r} - {g['from']!r}) * gk")
    S.append("\tvar L := Vector3(p0.x, p0.z, p0.y) * 100.0")
    if o:
        c = o["c"]
        if o["vertical"]:
            S += [f"\tvar od := Vector2(L.y - {c[1]!r}, L.z - {c[2]!r})", f"\tvar occ := Vector2({c[1]!r}, {c[2]!r})"]
        else:
            S += [f"\tvar od := Vector2(L.x - {c[0]!r}, L.y - {c[1]!r})", f"\tvar occ := Vector2({c[0]!r}, {c[1]!r})"]
        S += [f"\tvar oa := atan2(od.y, od.x) + {o['w']!r} * t",
              f"\tvar orr := maxf(4.0, od.length() - {o['inward']!r} * t)"]
        if o["face"]:
            S.append(f"\tyaw += rad_to_deg({o['w']!r} * t)")
        if o["vertical"]:
            S.append("\tL = Vector3(L.x, occ.x + orr * cos(oa), occ.y + orr * sin(oa))")
        else:
            S.append(f"\tL = Vector3(occ.x + orr * cos(oa), occ.y + orr * sin(oa), L.z + {o['bob']!r} * sin(2.0 * oa))")
    if dr:
        dk = float(it.get("drift_decay", 0.0))
        S.append(f"\tvar fac := t" if dk <= 0.0 else f"\tvar fac := (1.0 - exp(-{dk!r} * t)) / {dk!r}")
        S.append(f"\tL += Vector3({dr[0]!r}, {dr[1]!r}, {dr[2]!r}) * fac")
    if a:
        st = a["start"]
        d = it["arc_delay"] if it.get("arc_delay") is not None else a["delay"]
        S += [f"\tvar k := clampf((t - {float(d)!r}) / {a['flight']!r}, 0.0, 1.0)",
              f"\tvar ast := Vector3({st[0]!r}, {st[1]!r}, {st[2]!r})",
              "\tvar b := Vector3(p0.x, p0.z, p0.y) * 100.0",
              f"\tL = ast + (b - ast) * k + Vector3(0.0, 0.0, {a['lift']!r} * 4.0 * k * (1.0 - k))"]
    S += [f"\tvar R := {nn}_uer(roll, pitch, yaw) * {nn}_uer({r0!r}, {p0!r}, {y0!r}).inverse()",
          "\tnd.transform = Transform3D(R * (b0 * s), Vector3(L.x, L.z, L.y) * 0.01)"]
    if win:
        f0, f1 = int(round(win[0] * 30)), min(90, int(round(win[1] * 30)))
        S.append(f"\tvar fr := roundi(t * 30.0)")
        S.append(f"\tnd.visible = fr >= {f0} and fr < {f1}")
    if prev_tick:
        S.append(f"\tcall({prev_tick}, e, t, dl)")
    return fn, "\n".join(S) + "\n"
