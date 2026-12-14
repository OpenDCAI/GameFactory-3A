# -*- coding: utf-8 -*-
"""emission 模块的 Godot 端代码生成:解析式粒子 process shader(卡片 / 点云形 / 网格粒子 / Niagara 模板近似)、逐粒子数据贴图、
单件网格逐帧钩子。所有运动都是时间的闭式函数(与 UE 一样:UE 的卡片在 WPO 里按 TreeTime 算,网格实例是 Sequencer 关键帧),
不靠 Godot 的粒子模拟,所以同一棵树逐帧确定、与 UE 同一套采样点 / 相位。

粒子 shader 对外约定(给材质 / 网格模块):
  COLOR        = rgb:沿寿命 / 高度的 LUT 颜色 × UE 卡片的 0.85+0.15 sin 闪动;a:聚拢 / 寿命淡入淡出 / 卡片包络曲线(UE P14)
                 网格粒子:COLOR = (1,1,1,1),窗口外整件缩到 0。
  CUSTOM       = x:公告板旋转角(rad,StandardMaterial 的 BILLBOARD_PARTICLES 读它);y:寿命进度 0..1(卡片 prog;网格粒子 = 窗口内进度);
                 z:逐片哈希 idx(UE 同一公式;卡片材质的序列图错相用,11-08 合并前是 y 的副本);w:本实例本地秒(卡片 = 年龄 age;网格粒子 = t - 本实例窗口起点,周期复制体 / 顺次生成的材质起点用)。
  TRANSFORM    = 卡片:均匀缩放 = UE 卡片尺寸倍数(聚拢长大 × pulse × grow × PARTICLE_LOOK);网格粒子:UE 旋转 + 相对缩放(名义尺寸由网格模块的网格自带)。
  VELOCITY     = UE 卡片速度(FACING_V2 沿速度对齐用)。
"""
import json
import math
import struct

from . import emission_ue as U

PW_MAX = 4096


def pack(fields, n):
    """fields: [每粒子 vec4 列表] × NF → (宽, 每字段行数, base64)。"""
    pw = max(1, min(n, PW_MAX))
    pb = (n + pw - 1) // pw
    buf = bytearray()
    for fld in fields:
        rows = [(0.0, 0.0, 0.0, 0.0)] * (pw * pb)
        rows[:n] = fld
        for v in rows:
            buf += struct.pack("<4e", *(max(-6.0e4, min(6.0e4, float(x))) for x in v))   # 半精度(RGBAH):UE cm ±600 处精度 0.25 cm
    return pw, pb, bytes(buf).hex()                            # 十六进制:静态检查的禁用词正则不会在一长串 [0-9a-f] 里误报


def _f(x):
    x = float(x)
    if not math.isfinite(x):
        x = 0.0
    return repr(round(x, 6)) if abs(x) < 1e7 else "%.1f" % x


def _v3(v):
    return "vec3(%s, %s, %s)" % (_f(v[0]), _f(v[1]), _f(v[2]))


_LUT_FIRE = None


def lut_fire():
    """UE 卡片没写颜色时的默认 LUT(tex3b/luts/lut_fire.png),取 5 档。"""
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

# POINTS_WPO_HLSL + POINTS_PIX_HLSL(tree_compile_agent 779–906)逐行转写;空间仍是 UE cm / UE 轴(z 向上),最后 g3() 换到 Godot 米。
CARD_BODY = """
vec3 s2l(vec3 c) { return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c)); }
// UE 的 LUT 是 8 位 sRGB 贴图、按 sRGB 解码采样(材质模块 stage_lut 同口径);11-08 合并:这里同样解码,卡片材质直接用 COLOR
vec3 lutc0(float x) {
\tx = clamp(x, 0.0, 1.0) * 4.0;
\tvec3 L0 = %(l0)s; vec3 L1 = %(l1)s; vec3 L2 = %(l2)s; vec3 L3 = %(l3)s; vec3 L4 = %(l4)s;
\tif (x < 1.0) return mix(L0, L1, x);
\tif (x < 2.0) return mix(L1, L2, x - 1.0);
\tif (x < 3.0) return mix(L2, L3, x - 2.0);
\treturn mix(L3, L4, x - 3.0);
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
\tfloat Per = max(Period, 0.01);
\tfloat delay = fract(idx * 7.31 + fract(idx * 113.7)) * Spread;
\tfloat t = clamp((TT - Start - delay) / max(Dur, 1e-3), 0.0, 1.0);
\tfloat ease = 1.0 - pow(1.0 - t, 3.0);
\tvec3 fromOff = GatherFrom - W;
\tvec3 off = fromOff * mix(1.0 - ease, ease, Sc);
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
\tvec3 P = g3(W + off + jit + rise + mv + orbOff + growOff + spawnJ + flow + taper) - PIVOT;
\tfloat s = max(sz * pmul * gsc * lookS, 0.0);
\t// ---- 像素部分(POINTS_PIX_HLSL):不透明度 / 颜色(形状贴图归材质模块)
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
\tT = mat4(vec4(s, 0.0, 0.0, 0.0), vec4(0.0, s, 0.0, 0.0), vec4(0.0, 0.0, s, 0.0), vec4(P, 1.0));
\tC = vec4(col * pulse, clamp(a, 0.0, 1.0));
\tCU = vec4(ta, prog, idx, age);
\tV = g3(velW);
}
"""


def card_shader(spec, pivot_g):
    """卡片 / 点云形卡片 → (shader 源码, 数据字段, 粒子数)。"""
    pts = spec["pts"]
    n = len(pts)
    if spec["mode"] == "pcache":
        hs = spec["hs"]
    else:
        zs = [p[2] for p in pts]
        z0, zr = min(zs), max(max(zs) - min(zs), 1.0)
        hs = [(p[2] - z0) / zr for p in pts]
    f0 = [(p[0], p[1], p[2], U._hash_idx(p)) for p in pts]
    f1 = [(h, 0.0, 0.0, 0.0) for h in hs]
    pw, pb, b64 = pack([f0, f1], n)
    L = lut5(spec.get("lut"))
    sub = {k: _f(spec[k]) for k in ("start", "dur", "spread", "jitter", "settle", "rise", "period", "wander", "scatter",
                                     "grav", "drag", "orbw", "tum", "pulse", "gfrom", "radial", "gdur", "side", "gdelay", "gto", "trail",
                                     "rot_rand", "size_jit", "cscale", "lg0", "lg1", "rot_rate", "fade_bottom", "curve", "tot", "env_end")}
    sub.update({"gather": _v3(spec["gather"]), "orbc": _v3(spec["orbc"]), "p9": _v3(spec["P9"]), "spawn_j": _v3(spec["spawn_j"]),
                "flow": _v3(spec["flow"]), "pivot": _v3(pivot_g), "pw": pw, "pb": pb})
    for j in range(5):
        sub[f"l{j}"] = _v3([c / 255.0 for c in L[j]])
    code = HEAD % sub + CARD_BODY % sub + TAIL
    return code, (pw, pb * 2, b64), n


# add_transform_keys(2441)逐帧变换,UE cm / UE 轴;逐实例数据:
#   f0 = 位置 xyz, w = 窗口起点 t0      f1 = (roll, pitch, yaw) 度, w = 自转轴(0 yaw / 1 roll / 2 pitch / 3 不转)
#   f2 = 缩放 xyz(UE 轴,相对), w = spin(圈 / 3 s)    f3 = drift cm/s xyz, w = drift_decay
#   f4 = (抛物线 delay 或 -1, 窗口终点 t1, grow 起点或 -1, 有无 drift)     f5 = (默认 pulse, 0, 0, 0)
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
\tvec3 P = vis > 0.5 ? g3(L) - PIVOT : vec3(0.0, -1.0e4, 0.0);     // 窗口外:移出画面(公告板材质不认缩放 0)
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
    """build() 里的行:解析式 process 材质 {n}pm 与逐粒子数据贴图。11-08 合并:core 直接把 {n}pm 挂到 GPUParticles3D.process_material,
    并按 amount = n、lifetime 1000 s、一次点火配置节点(不再有占位 ParticleProcessMaterial / set_deferred 的绕路)。"""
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
    """每帧把场景秒写进解析式粒子 shader(tt);第一帧点火(粒子常驻,出生 / 寿命循环 / 淡出都在 shader 里)。"""
    fn = f"{el.n}_emtick"
    src = [f"func {fn}(e: Dictionary, t: float, dl: float) -> void:",
           "\tif not bool(e.get('em_on', false)):",
           "\t\t(e.node as GPUParticles3D).emitting = true",
           "\t\te.em_on = true",
           "\t(e.pm as ShaderMaterial).set_shader_parameter('tt', t)"]
    return fn, "\n".join(src) + "\n"


def single_mesh_tick(el, it, em, prev_tick=None):
    """单件网格(core._single_mesh 的 MeshInstance3D)的 add_transform_keys 逐帧变换;基准 = 网格模块建好的 transform。"""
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
