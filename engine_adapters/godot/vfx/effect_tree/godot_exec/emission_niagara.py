# -*- coding: utf-8 -*-
"""UE 成片里被换成 Epic Niagara 模板的烟 / 火 / 爆炸 / 火星卡片(NIAGARA_CARRIER,tree_compile_agent place_element 4826–4950,
make_niagara_system 1233–1300)在 Godot 的近似。

UE 不出卡片,而是放模板系统副本(NS_Chimney_Smoke / NS_Fire / NS_Explosion_Small(+ dirt / fiery 变体)/ NS_Spark_*),
只按树写用户参数(数量倍数、寿命倍数、精灵大小、颜色),actor 缩放 = 出生范围 / 模板原生宽度。模板自带的速度、重力、寿命、
尺寸曲线 Godot 拿不到,这里按 UE 成片观感(看帧标定)写成解析式粒子:
  smoke     :持续冒出、边升边变大变淡的一股烟(warmup 4 s → 开场就是满的一股)
  explosion :0.5 s 的火球闪光 + 向外翻滚、慢慢摊开淡去的烟团(dirt_* = 土色尘团、无明火;fiery = 火点多 + 黑烟)
  fire      :往上窜、边升边缩的火苗(成片里没有被换的火,保留实现)
  spark     :喷出后受重力下落的火星(spray 持续;burst / white_streak 一次;impact_violet 紫色循环冲击)
尺寸 / 数量 / 寿命 / 起始时刻的换算与 UE 同(scale、rate k、life f、spawn window = 包络 start),形态曲线是近似,统一记一条降级。
"""
import math
import random

from . import emission_gd as G
from . import emission_ue as U

NATIVE = {"smoke": 1.0, "fire": 0.65, "explosion": 4.0, "spark": 1.0}
VAR_NATIVE = {("smoke", "billow"): 1.7, ("smoke", "dark"): 1.45, ("smoke", "ground_dust"): 2.0,
              ("explosion", "dirt_small"): 4.7, ("explosion", "dirt_medium"): 5.9, ("explosion", "fiery"): 3.4}
WARMUP = {"smoke": 4.0, "fire": 1.0, "explosion": 0.0, "spark": 0.5}
REF_COUNT = {"smoke": 60.0, "fire": 40.0, "spark": 40.0}


def _params(raw, cls, topo_t, tp, spec):
    car = (raw.get("carriers") or [{}])[0]
    cp = car.get("params") or {}
    var = cp.get("niagara_variant")
    rate = ((raw.get("spawn") or {}).get("rates") or [{}])[0]
    mo = U.motions(raw)
    vd = mo.get("velocity_direction") or {}
    radius = U.fl(tp, "radius", 0.3)
    sz = U.fl(cp, "size", 0.3)
    life = U.fl(rate, "lifetime", 1.0) or 1.0
    count = len(spec["pts"])
    ext = 2.0 * radius + sz
    if cls == "explosion":
        ext += U.fl(vd, "radial") * 0.5
    native = VAR_NATIVE.get((cls, var), NATIVE[cls])
    scale = 1.0 if cls == "spark" else max(0.05, ext / native)
    W = scale * native                                        # 可见宽(m)
    k = max(0.35, min(count / REF_COUNT.get(cls, 40.0), 3.0)) if cls in REF_COUNT else 1.0
    pos = tp.get("position") or tp.get("center") or [0.0, 1.0, 0.0]
    env = U.env_of(raw)
    t0 = U.fl(env, "start")
    reach = max(U.fl(vd, kk) for kk in ("up", "down", "speed")) * life
    color = (car.get("appearance") or {}).get("params", {}).get("color")
    inten = U.fl((car.get("appearance") or {}).get("params", {}) or {}, "intensity", 1.0)
    return {"cls": cls, "var": var, "scale": scale, "W": W, "k": k, "life": life, "size": sz, "pos": pos,
            "start": t0 if t0 > 0.03 else 0.0, "reach": reach, "color": U.hex_rgb(color or "#ffffff"), "inten": inten}


BODY = """
void calc(int i, out mat4 T, out vec4 C, out vec4 CU, out vec3 V) {
\tvec4 d0 = fd(i, 0); vec4 d1 = fd(i, 1);
\tconst vec3 SRC = %(src)s;
\tconst float START = %(start)s; const float W = %(W)s; const float LIFE = %(life)s; const float WARM = %(warm)s;
\tconst float NUM = %(num)s; const float SPR = %(spr)s; const float RISE = %(rise)s; const float SPD = %(spd)s; const float GRAV = %(grav)s;
\tconst vec3 CA = %(ca)s; const vec3 CB = %(cb)s; const vec3 CS = %(cs)s;
\tconst float MODE = %(mode)s; const float DRIFT = %(drift)s;   // 0 烟 / 火(持续)  1 爆炸(一次)  2 火星持续  3 火星一次
\tconst float SMOKE_A = %(smoke_a)s; const float HSPR = %(hspr)s; const float VSPR = %(vspr)s;
\tconst float FIRE_L = %(fire_l)s; const float FIRE_R = %(fire_r)s; const float FIRE_S = %(fire_s)s;
\tvec3 dir = d0.xyz; float r0 = d0.w; float r1 = d1.x; float r2 = d1.y; float r3 = d1.z; float typ = d1.w;
\tfloat tau = tt - START;
\tfloat on = step(0.0, tau);
\tvec3 p = SRC; float s = SPR; float a = 0.0; vec3 col = CA; vec3 vel = vec3(0.0);
\tfloat age; float L;
\tif (MODE < 0.5) {                                   // 持续:第 i 粒在 i/N × 寿命 出生,之后循环;warmup 秒预热
\t\tL = LIFE * (0.8 + 0.4 * r1);
\t\tfloat tl = tau + WARM - r0 * L;
\t\tage = mod(max(tl, 0.0), L);
\t\tfloat x = age / L;
\t\tfloat born = step(0.0, tl) * on;
\t\tvec2 disc = vec2(cos(6.2831853 * r2), sin(6.2831853 * r2)) * sqrt(r3) * 0.18 * W;
\t\tfloat wob = sin(tt * 1.3 + r0 * 20.0) * 0.06 * W * x;
\t\tp = SRC + vec3(disc.x + wob + dir.x * 0.25 * W * x, RISE * age, disc.y + dir.z * 0.25 * W * x - DRIFT * age);
\t\ts = SPR * (0.7 + 1.3 * x);
\t\tif (typ > 0.5) {                                 // 火苗:升得快、边升边缩
\t\t\ts = SPR * (1.0 - 0.7 * x);
\t\t\tcol = mix(CA, CB, x);
\t\t\ta = born * smoothstep(0.0, 0.1, x) * (1.0 - smoothstep(0.5, 1.0, x));
\t\t} else {
\t\t\tcol = mix(CS, CS * 0.85, x);
\t\t\ta = born * SMOKE_A * smoothstep(0.0, 0.18, x) * (1.0 - smoothstep(0.45, 1.0, x));
\t\t}
\t} else if (MODE < 1.5) {                            // 爆炸:火球闪光 + 翻滚摊开、慢慢上浮的尘 / 烟团(W 此处 = 成片标定的云团直径)
\t\tage = max(tau, 0.0);
\t\tif (typ > 0.5) {
\t\t\tL = FIRE_L * (0.8 + 0.4 * r1);
\t\t\tfloat x = clamp(age / L, 0.0, 1.0);
\t\t\tp = SRC + dir * FIRE_R * W * (1.0 - exp(-age * 9.0)) * (0.4 + 0.6 * r2) + vec3(0.0, 0.08 * W * x, 0.0);
\t\t\ts = FIRE_S * (0.55 + 0.7 * (1.0 - exp(-age * 7.0)));
\t\t\tcol = mix(CA, CB, x);
\t\t\ta = on * (1.0 - smoothstep(0.35, 1.0, x)) * step(age, L);
\t\t} else {
\t\t\tL = LIFE * (0.85 + 0.3 * r1);
\t\t\tfloat x = clamp(age / L, 0.0, 1.0);
\t\t\tvec3 hd = VSPR < 0.0 ? vec3(dir.x * HSPR, dir.y * -VSPR, dir.z * HSPR) : vec3(dir.x * HSPR, (abs(dir.y) * 0.45 + 0.08) * VSPR, dir.z * HSPR);   // VSPR < 0:上下对称摊开
\t\t\tp = SRC + hd * 0.5 * W * (1.0 - exp(-age * 2.6)) * (0.45 + 0.55 * r2) + vec3(0.0, RISE * age, -0.05 * age);
\t\t\ts = SPR * (0.6 + 0.7 * (1.0 - exp(-age * 1.4))) * (0.75 + 0.5 * r3);
\t\t\tcol = mix(CS * 1.1, CS * 0.85, x);
\t\t\ta = on * SMOKE_A * smoothstep(0.02, 0.3, age) * (1.0 - smoothstep(0.7, 1.0, x));
\t\t}
\t} else {                                            // 火星
\t\tL = LIFE * (0.6 + 0.6 * r1);
\t\tfloat tl = MODE < 2.5 ? tau + WARM - r0 * L : tau - r0 * 0.08;
\t\tage = MODE < 2.5 ? mod(max(tl, 0.0), L) : max(tl, 0.0);
\t\tfloat x = clamp(age / L, 0.0, 1.0);
\t\tfloat born = step(0.0, tl) * on * (MODE < 2.5 ? 1.0 : step(age, L));
\t\tvec3 v0 = normalize(vec3(dir.x * 0.55, 1.0, dir.z * 0.55)) * SPD * (0.6 + 0.7 * r2);
\t\tvel = v0 + vec3(0.0, GRAV * age, 0.0);
\t\tp = SRC + v0 * age + vec3(0.0, 0.5 * GRAV * age * age, 0.0);
\t\ts = SPR * (1.0 - 0.6 * x);
\t\tcol = mix(CA, CB, x);
\t\ta = born * (1.0 - smoothstep(0.6, 1.0, x));
\t}
\tvec3 P = a > 0.001 ? p : vec3(0.0, -1.0e4, 0.0);
\tT = mat4(vec4(s, 0.0, 0.0, 0.0), vec4(0.0, s, 0.0, 0.0), vec4(0.0, 0.0, s, 0.0), vec4(P, 1.0));
\tC = vec4(col, clamp(a, 0.0, 1.0));
\tCU = vec4(r0 * 6.2831853 + age * (r1 - 0.5) * 0.6, clamp(age / max(L, 1e-3), 0.0, 1.0), r0, age);
\tV = vel;
}
"""


def _lin(c):
    return tuple(x / 255.0 for x in c)


def build(el, prm, size_ref):
    """返回 (shader 源码, 数据, 粒子数)。size_ref = 网格模块给公告板的名义尺寸(m),粒子 TRANSFORM 缩放按它折算。"""
    cls, W, k = prm["cls"], prm["W"], prm["k"]
    rnd = random.Random(sum(map(ord, str(el.eid))) * 7 + 3)
    var = prm["var"]
    src = [a - b for a, b in zip(U.ue2g(U.ue(prm["pos"])), el.pos)]
    c = _lin(prm["color"])
    mx = max(c) or 1.0
    hot = tuple(x / mx for x in c)                                   # 火:颜色归一到最亮通道 = 1(UE color_mode hdr)
    tint = tuple(0.5 + (x - 0.5) * 0.6 for x in c)                   # 爆炸烟:往树的颜色偏一半(UE color_mode tint)
    mode, num, spr, rise, spd, grav, life, warm, smoke_a = 0.0, 40, 0.3 * W, 0.0, 0.0, 0.0, prm["life"], WARMUP[cls], 0.5
    ca, cb, cs = (1.0, 0.85, 0.5), (0.9, 0.25, 0.03), (0.55, 0.55, 0.55)
    n_fire = 0
    hspr, vspr = 1.0, 1.0
    fire_l, fire_r, fire_s, drift = 0.5, 0.1, 0.2, 0.0
    if cls == "smoke":
        f = max(0.12, min(prm["life"] / 3.0, 1.5))
        life = 3.0 * f
        num = int(max(10, min(80, round(5.0 * k * life * 3.0))))
        spr = max(1.0 * prm["size"] * min(1.0, 1.0 / max(prm["scale"], 0.05)), 0.2) * 1.7
        # 11-08 残差重标(r6 看帧,UE vs Godot):UE 的 Chimney 烟在成片里是淡、丝状、边升边往画面右侧(Godot -Z)飘的一缕
        #   (orb_002 黑烟 2 s 横飘约 1.2 m、只升到腰胸高;burst_002 / burst_016 / figure_050 几乎只剩一层淡雾),
        #   旧标定(0.9 m/s × 缩放上升、树色 × intensity、软圆盘)在 Godot 是一根实心的白 / 绿 / 黑柱子。
        #   → 上升减半、横飘 0.4 m/s × 缩放、颜色 = 树色 × 0.75(向灰收 20%)且不乘 intensity、换序列图烟团(materials.NIAGARA_FLIP)。
        rise = max(0.25, min(0.45 * prm["scale"], 0.6))
        drift = max(0.15, min(0.4 * prm["scale"], 0.6))
        g = (c[0] + c[1] + c[2]) / 3.0
        #   r7 → r8:不乘 intensity 后 burst_016(#D0E090,intensity 2.46)比 UE 暗灰 → 亮度乘 sqrt(clamp(intensity, 0.6, 2))
        ki = 0.75 * math.sqrt(max(0.6, min(prm.get("inten", 1.0), 2.0)))
        cs = tuple(min((0.8 * x + 0.2 * g) * ki, 1.0) for x in c) if var != "dark" else (0.18, 0.17, 0.16)
        smoke_a = 0.4
        if var == "ground_dust":
            rise = 0.06; spr *= 1.6; drift = 0.0
    elif cls == "fire":
        f = max(0.6, min(prm["reach"] / max(0.46 * prm["scale"], 1e-3), 3.0))
        life = 0.8 * f
        num = int(max(12, min(90, round(40 * k))))
        spr = 0.35 * W
        rise = 0.46 * prm["scale"] * f / max(life, 1e-3)
        ca, cb = (1.0, 0.9, 0.6), tuple(x * 0.8 for x in hot)
        n_fire = num
    elif cls == "explosion":
        mode = 1.0
        # 11-08 残差按成片重标(tools/cloud.py:与 t=0 空舞台差 > 25 的像素的 p5–p95 水平跨度 × 画面宽 3.6 m,2.0 s):
        #   UE hit_001 1.65 / burst_031 1.37 / burst_047 1.40 / combo_025 1.73 m,与 W 基本无关;旧下限 1.2 让小 W 的题云团只有 ~1.0 m
        #   (burst_031 Godot 0.26 画宽 vs UE 0.38)→ 下限提到 1.75。dirt_medium / fiery 系数保留(那几题旧标定已对上)。
        D = max(1.75, min(0.6 * W, 2.6)) * {"dirt_medium": 2.0, "fiery": 1.6}.get(var, 1.0)
        if var == "dirt_medium":                                     # r8:dirt 横向 ×1.35 之后 ×2.0 太大(burst_007 Godot 盖满画面,UE ~0.6 画宽)
            D = min(max(1.75, 0.6 * W) * 1.4, 2.6)
        W = D
        life = 4.0                                                   # 尘团留到片尾
        num = 40
        n_fire = 12 if not (var or "").startswith("dirt") else 6
        fire_l, fire_r, fire_s = 0.5, 0.22, 0.26 * D
        if var == "fiery":                                           # 满团火点 + 黑烟:火点小、活得久
            n_fire, fire_l, fire_r, fire_s = 40, 2.8, 0.5, 0.08 * D
            num = 60
        spr = 0.34 * D
        rise = 0.12
        ca, cb = (1.0, 0.95, 0.75), (1.0, 0.42, 0.08)
        cs = tint if not (var or "").startswith("dirt") else c
        if not var:
            # 11-08 残差重标(无变体的 NS_Explosion_Small,成片烟团色):UE 云团像素(扣掉 ~0.4 的背景混合)≈ 树色 × (0.84, 0.80, 0.70)
            #   (burst_031 #FFC0EA → UE 152,122,123;combo_025 #FFB5A0 → 145,107,88;hit_001 #FFDFA0 → 170,139,95)。旧的 tint(往灰拉一半)
            #   再乘树 intensity(1.4–2.4)使 Godot 云团发白(burst_031 Godot 185,171,184、combo_025 203,182,178)。卡片材质这类不再乘 intensity。
            # 第二轮(r3 → r4):Godot 仍比 UE 亮 ~10%、偏艳(burst_031 170,140,152 vs 152,122,123;burst_014 品红过饱和)→ 系数降到
            #   (0.78, 0.74, 0.58) 并向灰度收 20%;云团 UE 横向更宽、以源点为中心上下都有(r4 只往上摊时 hit_001 云团堆在墙顶、
            #   burst_031 堆在头顶,UE 是盖住墙心 / 胸口),横向 ×1.35、纵向改成上下对称 × 0.55(VSPR = -0.55)。
            g = (c[0] + c[1] + c[2]) / 3.0
            cs = tuple((0.8 * x + 0.2 * g) * k for x, k in zip(c, (0.78, 0.74, 0.58)))
            num, spr = 64, 0.42 * D                                  # 换成序列图烟团(materials 卡片 use_tex=2):贴图覆盖率 ~0.4,加量加大
            hspr, vspr = 1.35, -0.55
        if (var or "").startswith("dirt"):
            # 11-08:dirt 尘团 UE 成片是暗土色丝状(burst_005 / burst_032 #B89060 → 约 150,110,80),旧的 树色 × intensity 是亮桃色实心团
            g = (c[0] + c[1] + c[2]) / 3.0
            cs = tuple((0.8 * x + 0.2 * g) * k for x, k in zip(c, (0.78, 0.72, 0.62)))
            # r7 → r8:UE dirt 尘团贴地横向铺开约 1.6 m、较实(burst_005 / burst_032),Godot 换序列图后只剩 ~0.6 m 的淡团 → 加量、加大、横向 ×1.35
            num, spr, hspr = 64, 0.42 * D, 1.35
        if var == "fiery":
            cs = (0.16, 0.14, 0.13)
        smoke_a = 0.5 if var == "fiery" else 0.62 if not var else 0.72
    else:                                                            # spark
        mode = 2.0 if var in (None, "spray", "impact_violet") else 3.0
        size_k = max(1.5, min(prm["size"] / 0.03, 2.5))
        spd_k = max(1.3, min((prm["reach"] or 0.6) / 0.6, 2.5))
        life = max(0.8, min(prm["life"], 1.6))
        num = int(max(20, min(160, round(40 * k)))) if mode == 2.0 else 50
        spr = 0.012 * size_k
        spd = 1.1 * spd_k
        grav = -4.0
        ca, cb = (1.0, 0.8, 0.45), (1.0, 0.35, 0.05)
        if var == "impact_violet":
            ca, cb = (0.85, 0.6, 1.0), (0.55, 0.2, 1.0)
        if var == "white_streak":
            ca, cb = (1.0, 1.0, 1.0), (0.8, 0.85, 1.0)
            spr = 0.02
    f0, f1 = [], []
    for i in range(num):
        z = 2.0 * rnd.random() - 1.0
        th = 2.0 * math.pi * rnd.random()
        rr = math.sqrt(max(0.0, 1.0 - z * z))
        d = (rr * math.cos(th), z, rr * math.sin(th))
        typ = 1.0 if (i < n_fire) else 0.0
        if cls == "fire":
            typ = 1.0
        f0.append((d[0], d[1], d[2], (i + 0.5) / num if mode in (0.0, 2.0) else rnd.random()))
        f1.append((rnd.random(), rnd.random(), rnd.random(), typ))
    pw, pb, b64 = G.pack([f0, f1], num)
    sub = {"pw": pw, "pb": pb, "src": G._v3(src), "start": G._f(prm["start"]), "W": G._f(W), "life": G._f(life),
           "warm": G._f(warm), "num": G._f(num), "spr": G._f(spr / max(size_ref, 1e-3)), "rise": G._f(rise), "spd": G._f(spd),
           "grav": G._f(grav), "ca": G._v3(ca), "cb": G._v3(cb), "cs": G._v3(cs), "mode": G._f(mode), "smoke_a": G._f(smoke_a), "drift": G._f(drift), "hspr": G._f(hspr), "vspr": G._f(vspr),
           "fire_l": G._f(fire_l), "fire_r": G._f(fire_r), "fire_s": G._f(fire_s / max(size_ref, 1e-3))}
    code = G.HEAD % sub + BODY % sub + G.TAIL
    return code, (pw, pb * 2, b64), num


def template_spec(el, spec, cls, topo_t, tp):
    """把卡片 spec 换成模板近似:返回 (spec, 降级)。spec['mode'] = 'niagara',process_material 走 build()。"""
    prm = _params(el.raw, cls, topo_t, tp, spec)
    s = dict(spec)
    s["mode"] = "niagara"
    s["niagara"] = prm
    name = {"smoke": "NS_Chimney_Smoke", "fire": "NS_Fire", "explosion": "NS_Explosion_Small", "spark": "NS_Spark_Continuous"}[cls]
    if prm["var"]:
        name += f" / 变体 {prm['var']}"
    return s, [f"UE 成片此元素换成 Epic Niagara 模板 {name}(缩放 {prm['scale']:.2f},可见宽 {prm['W']:.2f} m);"
               f"Godot 没有该模板资产:按 UE 成片标定的近似(数量 / 寿命 / 尺寸 / 起始按 UE 的换算;云团跨度、颜色系数、上升 / 横飘速度对着成片像素标定,"
               f"{'精灵用贴图库 smoke_puff 序列图按寿命翻页' if cls in ('smoke', 'explosion') else '精灵为软圆盘'};模板自带的速度场、尺寸曲线与子发射器拿不到)"]
