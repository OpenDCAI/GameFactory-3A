# -*- coding: utf-8 -*-
"""materials 的 UE 对齐层(纯 Python,不出 GDScript):贴图库解析、LUT 生成、technique_params 移植。

对齐对象:executor_ue/engine/ue_render/tree_compile_b.py(开关同 UE,见 preset.py)。
下面的行号指开发时对照的同功能副本,在 tree_compile_b.py 里按函数名找:
  technique_params 1549 / write_gradient_lut 1722 / write_rainbow_lut 1746 / _flip 1776 / flip_grid 1791 / _flip_pick 1798 /
  _bank 1831 / resolve_flip_ref 1851 / resolve_texture_ref 1864 / make_mic 1910 / make_points_mic 1327 / 卡片分支 4811–5000 /
  单件网格 4586 / 网格粒子 5201 / card_look 1309 / _tex_edge 1318 / _tex_content 1109。
"""
import colorsys
import hashlib
import json
import os

from . import preset
from .common import f

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _find_vfx_edit():
    """统一用 common.VFX_EDIT(环境变量 VFX_EDIT_ROOT,否则本包旁边的 executor_ue)。"""
    from .common import VFX_EDIT as _V
    return _V


REPO_ROOT = _find_vfx_edit()                                          # UE: REPO_ROOT = 数据根(含 data/ 的目录)
LUT_DIR = os.path.join(REPO_ROOT, "data", "tex3b", "luts")
NOISE_DIR = os.path.join(REPO_ROOT, "data", "tex3b", "shape_noise")
BANK_MANIFEST = os.path.join(REPO_ROOT, "data", "kb", "texture_bank.json")
BANK_ROOT = os.path.join(REPO_ROOT, "data", "tex3b")
FLIP_MANIFEST = os.path.join(REPO_ROOT, "data", "kb", "flipbook_atlas_bank.json")

# UE bench 出片的执行器开关(ue_render.EXEC_ENV + DSYN_ENV,ours 终版 executor_flags = dsyn)
EXEC_V2 = True
CARD_ENV_END = preset.CARD_ENV_END
PARTICLE_LOOK = preset.PARTICLE_LOOK
ALPHA_CARD_LIFT = 4.0
TEX_LICENSE_PUBLIC = os.environ.get("GODOT_EXEC_TEX_LICENSE", "all") == "public"   # 默认 all 同 UE;public = 只用 cc0 / self 许可的贴图=1 → UE 用全库贴图(ue_render 弹掉 VFX_TEX_BANK_LICENSE);对拍公开库口径的格子设 public

FLAT_PRIMS = {"disc", "disk", "ring"}
CURVE_MODES = {"ease_out": 0, "constant": 1, "linear_up": 2, "linear_down": 3, "ease_in": 4, "pulse": 5, "flicker": 6}
LIT_KINDS = ("lit", "smoke_lit", "six_way", "wet_lit", "subsurface")
N_FRAMES, FPS = 90, 30

DEFAULTS = {
    "P0": (0.15, -0.35, 0.08), "P1": (0.0, 0.12, 0.30), "P2": (0.0, 3.0, 0.02),
    "P3": (0.35, 1.5, 1.8), "P4": (0.0, 3.0, 0.0), "P5": (0.0, 0.0, 0.0), "P6": (0.0, 0.0, 0.0), "P7": (0.0, 0.0, 0.0),
    "Intensity": 5.0, "FresnelExp": 3.0, "FresnelGain": 0.0, "CapKill": 0.0, "TexColor": 0.0,
}
OPAQUE_DEFAULTS = dict(DEFAULTS, P0=(0.0, 0.0, 0.0), P1=(0.0, 0.0, 0.02), P3=(0.0, 1.5, 1.0), SolidLit=0.0)

LOOK_PROFILE = {"smoke": (1.00, 0.15, 0.70, 1.25, 0.20), "fire": (0.06, 0.12, 0.85, 1.00, 0.00),
                "explosion": (1.00, 0.15, 0.70, 1.30, 0.10)}
LOOK_CLASS = {"smoke_wisp": "smoke", "smoke_puff": "smoke", "dust_cloud": "smoke", "ash": "smoke",
              "fire_flame": "fire", "explosion": "explosion"}

# UE 母材质(technique_params)映射了的外观技法;其余 UE 记 "appearance.technique X 未映射到 M_VFX_Tree"
MAPPED = {"uv_scroll", "dissolve", "distortion", "polar_sweep", "posterize", "color_ramp", "fresnel", "noise_mask",
          "flicker", "wetness", "flipbook"}
# 卡片(billboard)分支只读 noise_mask.texture / flipbook{layout,fps} / 各技法里的 color、color_to(tree_compile 4811–5000)
CARD_READS = {"noise_mask", "flipbook"}


# ---------------------------------------------------------------------------------------------- 贴图库
_BANK = None
_FLIP = None
_JSON = {}


def _bank():
    """UE _bank():按 cls 分组,bench 只留 license ∈ {self, cc0},类内按编号自然序。"""
    global _BANK
    if _BANK is None:
        by = {}
        try:
            for e in json.load(open(BANK_MANIFEST, encoding="utf-8")).get("entries", []):
                if TEX_LICENSE_PUBLIC and e.get("license") not in ("self", "cc0"):
                    continue
                by.setdefault(e["cls"], []).append(e)
            for v in by.values():
                v.sort(key=lambda x: int(x["id"].rsplit("_", 1)[1]))
        except (OSError, ValueError):
            pass
        _BANK = by
    return _BANK


def _flip():
    """UE _flip():序列图库不按许可过滤(原执行器 _flip 没有 only_pub)。"""
    global _FLIP
    if _FLIP is None:
        by = {}
        if os.path.exists(FLIP_MANIFEST):
            for e in json.load(open(FLIP_MANIFEST, encoding="utf-8"))["entries"]:
                by.setdefault(e["cls"], []).append(e)
            for v in by.values():
                v.sort(key=lambda x: int(x["id"].rsplit("_", 1)[1]))
        _FLIP = by
    return _FLIP


def _parse_ref(body):
    cls, _, idx_s = body.partition("#")
    cls = cls.strip()
    attrs = {}
    if "{" in cls and cls.endswith("}"):
        cls, _, a = cls.partition("{")
        cls = cls.strip()
        for kv in a[:-1].split(","):
            k, _, v = kv.partition(":")
            if k.strip() and v.strip():
                attrs[k.strip()] = v.strip()
    return cls, attrs, idx_s.strip()


def flip_pick(ref, seed_key="_"):
    """UE _flip_pick。"""
    cls, attrs, idx_s = _parse_ref(ref[5:])
    rows = _flip().get(cls) or []
    if not rows:
        return None
    pool = [r for r in rows if not r.get("pin_only")] or rows
    if attrs and not idx_s.isdigit():
        pool = [r for r in pool if all((r.get("attrs") or {}).get(k) == v for k, v in attrs.items())] or pool
    if idx_s.isdigit():
        return rows[int(idx_s) % len(rows)]
    h = hashlib.md5(f"{seed_key}|{cls}".encode("utf-8")).hexdigest()
    return pool[int(h, 16) % len(pool)]


def flip_grid(ref):
    """UE flip_grid:注意 UE 用种子 "_" 取网格(与实际贴图的种子不同),这里照抄。"""
    e = flip_pick(ref)
    return None if e is None else {"cols": e["cols"], "rows": e["rows"], "oneshot": bool(e.get("oneshot")),
                                   "fps_default": e.get("fps_default", 12)}


BANK_FALLBACK = {
    "ring_thin": "patterns/ring_thin.png", "magic_circle": "patterns/magic_circle.png",
    "rune_glyph": "patterns/hex_sigil.png", "swirl": "patterns/spiral.png",
    "radial_burst": "patterns/spokes.png", "smoke_wisp": "smoke_shape.png",
    "noise_tile": "patterns/aura.png", "streak_bar": "patterns/bar.png",
    "glow_point": "patterns/aura.png", "flare_star": "patterns/aura.png",
    "spark_splash": "patterns/dust_blob.png", "slash_arc": "patterns/ring_half.png",
    "pattern_deco": "patterns/grid.png", "object_shape": "patterns/leaf.png",
}


def resolve_texture_ref(ref, seed_key, notes=None):
    """UE resolve_texture_ref / resolve_flip_ref:bank: / flip: / 裸名 → 绝对路径(找不到返回 None)。
    notes:list,UE 自己也会记的降级(类不存在 → 兜底图)追加进去。"""
    if not isinstance(ref, str) or not ref:
        return None
    if ref.startswith("flip:"):
        e = flip_pick(ref, seed_key)
        if e is None:
            if notes is not None:
                notes.append(f"flipbook 库没有 {ref},与 UE 同退回 smoke_shape.png")
            return _abs("smoke_shape.png")
        return os.path.join(BANK_ROOT, e["file"])
    if ref.startswith("bank:"):
        cls, attrs, idx_s = _parse_ref(ref[5:])
        rows = _bank().get(cls) or []
        if not rows:
            fb = BANK_FALLBACK.get(cls, "smoke_shape.png")
            if notes is not None:
                notes.append(f"纹理库里没有类 {cls},与 UE 同退回 {fb}")
            return _abs(fb)
        base = [r for r in rows if not r.get("pin_only")] or rows
        pool = base
        if attrs and not idx_s.isdigit():
            pool = [r for r in base if all((r.get("attrs") or {}).get(k) == v for k, v in attrs.items())] or base
        if idx_s.isdigit():
            e = rows[int(idx_s) % len(rows)]
        else:
            h = hashlib.md5(f"{seed_key}|{cls}".encode("utf-8")).hexdigest()
            e = pool[int(h, 16) % len(pool)]
        return os.path.join(BANK_ROOT, e["file"])
    return _abs(ref)


def _abs(name):
    """UE make_mic 的 StructTex 路径解析:绝对路径 / 数据根相对 / NOISE_DIR 内。"""
    if os.path.isabs(name):
        return name if os.path.exists(name) else None
    for p in (os.path.join(REPO_ROOT, name), os.path.join(NOISE_DIR, name)):
        if os.path.exists(p):
            return p
    return None


def lut_abs(name):
    if os.path.isabs(name):
        return name if os.path.exists(name) else None
    p = os.path.join(LUT_DIR, name)
    return p if os.path.exists(p) else None


def rel_repo(p):
    try:
        return os.path.relpath(p, REPO_ROOT).replace("\\", "/")
    except ValueError:
        return p.replace("\\", "/")


def _kb(name, key):
    if name not in _JSON:
        p = os.path.join(REPO_ROOT, "data", "kb", name)
        _JSON[name] = json.load(open(p, encoding="utf-8")).get(key, {}) if os.path.exists(p) else {}
    return _JSON[name]


def tex_edge(path):
    """UE _tex_edge:贴图外圈平均灰度(data/kb/texture_edge.json)。"""
    return float(_kb("texture_edge.json", "edge_mean").get(rel_repo(path) if path else "", 0.0))


def tex_content(path):
    """UE _tex_content:贴图内容放大倍数(data/kb/texture_content_scale.json)。"""
    return float(_kb("texture_content_scale.json", "scale").get(rel_repo(path) if path else "", 1.0))


def card_look(tex_ref):
    """UE card_look(PARTICLE_LOOK=1)。"""
    import re
    if not PARTICLE_LOOK or not isinstance(tex_ref, str):
        return None
    m = re.match(r"^(?:bank|flip):([a-z_0-9]+)", tex_ref)
    cls = m.group(1) if m else os.path.basename(os.path.dirname(tex_ref.replace(chr(92), "/")))
    return LOOK_CLASS.get(cls)


# ---------------------------------------------------------------------------------------------- LUT
def hex_rgb255(h):
    h = str(h or "#FFFFFF").lstrip("#")               # UE _hex_rgb 只取前 6 位(#RRGGBBAA 的 AA 被忽略)
    try:
        int(h[:6], 16)
    except ValueError:
        h = "FFFFFF"
    if len(h) < 6:
        h = "FFFFFF"
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def gradient_row(c0, c1, c_mid=None):
    """UE write_gradient_lut 的 256 个像素(整数截断同 UE)。"""
    row = []
    for i in range(256):
        t = i / 255
        if c_mid is not None:
            a, b, tt = (c0, c_mid, t * 2) if t < 0.5 else (c_mid, c1, (t - 0.5) * 2)
        else:
            a, b, tt = c0, c1, t
        row.append(tuple(int(a[k] + (b[k] - a[k]) * tt) for k in range(3)))
    return row


def rainbow_row():
    """UE write_rainbow_lut。"""
    out = []
    for i in range(256):
        r, g, b = colorsys.hsv_to_rgb(i / 256, 0.85, 1.0)
        out.append((int(r * 255), int(g * 255), int(b * 255)))
    return out


# ---------------------------------------------------------------------------------------------- 颜色
def tree_colors(app):
    """UE:先按技法顺序取各技法 params 里的 color / color_to,再补 appearance.params 的。"""
    colors = {}
    for tech in app.get("techniques", []) or []:
        tp = tech.get("params") or {}
        for k in ("color", "color_to"):
            if k in tp and k not in colors:
                colors[k] = tp[k]
    shared = app.get("params") or {}
    for k in ("color", "color_to"):
        if k in shared and k not in colors:
            colors[k] = shared[k]
    return colors


# ---------------------------------------------------------------------------------------------- technique_params
def technique_params(carrier, env, motion=None, prim="sphere"):
    """UE technique_params(1549)的逐行移植(EXEC_V2 开、AGENT_EXT 关)。
    返回 (params, struct_ref, lut_spec, unmapped);lut_spec = ("file", 名) 或 ("grad", c0, c1, c_mid) 或 ("rainbow",)。"""
    app = carrier.get("appearance", {}) or {}
    params = {k: list(v) if isinstance(v, tuple) else v for k, v in DEFAULTS.items()}
    p0, p1, p2, p3, p4, p5, p6 = (list(DEFAULTS[k]) for k in ("P0", "P1", "P2", "P3", "P4", "P5", "P6"))
    fb_fps = None
    p0[0] = p0[1] = 0.0
    p1[1] = 0.05
    solid = carrier.get("topology") == "mesh" and app.get("blend") in ("opaque", "masked")
    if solid:
        p0, p1, p3 = (list(OPAQUE_DEFAULTS[k]) for k in ("P0", "P1", "P3"))
        params["SolidLit"] = float(app.get("lighting", "unlit") in LIT_KINDS)
    struct_png, lut = "ink_shape.png", ("file", "lut_fire.png")
    unmapped = []
    for tech in app.get("techniques", []) or []:
        name = tech.get("technique")
        tp = tech.get("params") or {}
        if name == "uv_scroll":
            sc = tp.get("scroll", [0.15, -0.35])
            p0[0], p0[1] = float(sc[0]), float(sc[1])
            if "noise_scale" in tp:
                p2[1] = float(tp["noise_scale"])
        elif name == "dissolve":
            p1[1] = float(tp.get("amount", 0.30))
            p1[2] = float(tp.get("softness", 0.20))
            if tp.get("texture"):
                params["NoisePng"] = tp["texture"]
        elif name == "distortion":
            p0[2] = float(tp.get("strength", 0.10))
        elif name == "polar_sweep":
            if tp.get("mode") == "off":
                p2[0] = 0.0
                p3[0] = 0.0
            else:
                p2[0] = 1.0
        elif name == "posterize":
            p1[0] = float(tp.get("steps", 4))
        elif name == "color_ramp":
            if tp.get("lut"):
                lut = ("file", tp["lut"])
        elif name == "fresnel":
            params["FresnelExp"] = float(tp.get("power", 3.0))
            params["FresnelGain"] = float(tp.get("intensity", 1.0))
        elif name == "noise_mask":
            struct_png = tp.get("texture", struct_png)
            if tp.get("as_color"):
                params["TexColor"] = 1.0
                p3[0] = 0.0
        elif name == "flicker":
            p5[2] = float(tp.get("rate", 10.0))
        elif name == "wetness":
            sm = float(tp.get("smoothness", 0.7))
            params["FresnelExp"] = 2.0 + 6.0 * max(0.0, min(1.0, sm))
            params["FresnelGain"] = max(float(params.get("FresnelGain", 0.0)), float(tp.get("rim", 0.35)))
        elif name == "flipbook":
            lay = str(tp.get("layout", "8x8")).lower().split("x")
            if len(lay) == 2 and lay[0].isdigit() and lay[1].isdigit():
                p6[0], p6[1] = float(lay[0]), float(lay[1])
            fb_fps = float(tp.get("fps", 12.0))
        else:
            unmapped.append(name)
    colors = tree_colors(app)
    if "color" in colors:
        c0 = hex_rgb255(colors["color"])
        c1 = hex_rgb255(colors.get("color_to", colors["color"]))
        lut = ("grad", (0, 0, 0), c1, c0)                             # 黑 → color(中)→ color_to(右端)
    shared = app.get("params") or {}
    if "intensity" in shared:
        params["Intensity"] = float(shared["intensity"]) * 4.0
    if "lut" in shared:
        lut = ("file", shared["lut"])
    if "structure" in shared:
        struct_png = shared["structure"]
    if "emissive" in app and isinstance(app["emissive"], dict):
        params["Intensity"] = float(app["emissive"].get("multiplier", 1.0)) * 4.0
    env = env or {}
    start = float(env.get("start", 0.0))
    total = sum(float(env.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation"))
    if total <= 0:
        total = N_FRAMES / FPS
    p4[0], p4[1] = start, total
    p5[0], p5[1] = total, float(env.get("dissipation", 0.0))
    for m in motion or []:
        if m.get("technique") == "reveal_progress":
            mode = (m.get("params") or {}).get("mode", "appear")
            p4[2] = 5.0 if mode in ("burst", "decay", "fade") else \
                2.0 if mode in ("dissolve", "disappear", "vanish") else \
                4.0 if mode in ("unroll", "sheet", "sweep") else 1.0
            if p4[2] != 5.0:
                rise = float(env.get("appearance", 0.0)) + float(env.get("climax", 0.0))
                if rise > 0:
                    p4[1] = rise
    has_polar = any(t.get("technique") == "polar_sweep" for t in app.get("techniques", []) or [])
    if prim in FLAT_PRIMS and not has_polar:
        p2[0] = 1.0
    if isinstance(struct_png, str) and struct_png.startswith("flip:"):
        g = flip_grid(struct_png)
        if g:
            p6[0], p6[1] = float(g["cols"]), float(g["rows"])
            fps_ = fb_fps if fb_fps is not None else float(g.get("fps_default", 12.0))
            p6[2] = -abs(fps_) if g.get("oneshot") else abs(fps_)
    elif fb_fps is not None and p6[0] > 0:
        p6[2] = fb_fps
    if EXEC_V2 and solid:
        tn = {t.get("technique"): (t.get("params") or {}) for t in app.get("techniques", []) or []}
        if (tn.get("noise_mask") or {}).get("texture") and "dissolve" not in tn:
            p1[1] = 0.25
    p7 = [float(CURVE_MODES.get(str(env.get("curve", "ease_out")), 0)) if EXEC_V2 else 0.0, 0.0, 0.0]
    if EXEC_V2 and prim in FLAT_PRIMS and p2[0] < 0.5:
        p7[1] = 1.0
    params.update({"P0": p0, "P1": p1, "P2": p2, "P3": p3, "P4": p4, "P5": p5, "P6": p6, "P7": p7})
    return params, struct_png, lut, unmapped


def card_params(el):
    """UE 卡片分支(tree_compile 4811–5000,NIAGARA 替换之外的路径)里与外观相关的量。"""
    carrier, app = el.car, el.app
    env = (el.raw.get("phase") or {}).get("envelope") or {}
    motions = el.mot
    blend = app.get("blend")
    alpha_card = blend in ("alpha", "alpha_composite", "masked", "opaque")
    colors = tree_colors(app)
    if "color" in colors:
        c0 = hex_rgb255(colors["color"])
        c1 = hex_rgb255(colors.get("color_to", colors["color"]))
        if alpha_card:
            lut = ("grad", c1, c0, tuple((a + b) // 2 for a, b in zip(c0, c1)))
        else:
            lut = ("grad", c1, (int(c0[0] * 0.25), int(c0[1] * 0.25), int(c0[2] * 0.25)), c0)
    else:
        lut = ("file", "lut_fire.png")
    start = float(env.get("start", 0.0))
    lifetime = float(el.rate.get("lifetime", 1.2) or 1.2)
    vd = motions.get("velocity_direction", {}) or {}
    up, down = float(vd.get("up", 0.0) or 0.0), float(vd.get("down", 0.0) or 0.0)
    rise = (up - down) * 100.0
    # card_v2_params 里 used 的判定(只看是否有 velocity / force 生效)
    vel_used = False
    if "velocity_direction" in motions:
        d = vd.get("direction")
        sp_ = float(vd.get("speed", 1.0) or 0.0)
        vel = [float(d[i]) * sp_ for i in range(3)] if isinstance(d, list) and len(d) == 3 else [0.0, 0.0, 0.0]
        vel[0] += float(vd.get("wind", 0.0) or 0.0)
        vel_used = any(vel) or bool(float(vd.get("side", 0.0) or 0.0)) or bool(float(vd.get("radial", 0.0) or 0.0))
    force_used = "force" in motions and float((motions.get("force") or {}).get("gravity", 0.0) or 0.0) != 0.0
    if "velocity_direction" in motions and up == 0.0 and down == 0.0 and not vel_used:
        rise = 45.0
    if "force" in motions and rise == 0.0 and not force_used:
        rise = -float(motions["force"].get("gravity", -0.3)) * 60.0
    if (vel_used or force_used) and rise == 0.0:
        rise = 0.002
    intensity = float((app.get("params") or {}).get("intensity", 1.0)) * 3.0
    spread = float(env.get("appearance", 0.3))
    card_tex, p8, fb_fps = None, [0.0, 0.0, 0.0], None
    for t in app.get("techniques", []) or []:
        tp = t.get("params") or {}
        if t.get("technique") == "noise_mask" and tp.get("texture"):
            card_tex = tp["texture"]
        elif t.get("technique") == "flipbook":
            lay = str(tp.get("layout", "8x8")).lower().split("x")
            if len(lay) == 2 and lay[0].isdigit() and lay[1].isdigit():
                p8[0], p8[1] = float(lay[0]), float(lay[1])
            fb_fps = float(tp.get("fps", 12.0))
    if isinstance(card_tex, str) and card_tex.startswith("flip:"):
        g = flip_grid(card_tex)
        if g:
            p8[0], p8[1] = float(g["cols"]), float(g["rows"])
            fps_c = float(fb_fps if fb_fps is not None else g.get("fps_default", 12))
            p8[2] = -abs(fps_c) if g.get("oneshot") else abs(fps_c)
    elif fb_fps is not None and p8[0] > 0:
        p8[2] = fb_fps
    look = card_look(card_tex)
    if look and rise == 0.0 and p8[2] >= 0.0:
        rise = 0.002
    rising = abs(rise) >= 0.001                                         # 卡片像素着色器 rising = step(0.001, abs(P7.x))
    tot = sum(float(env.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation")) or 3.0
    curve = CURVE_MODES.get(str(env.get("curve", "")), 0)
    return {"lut": lut, "alpha_card": alpha_card, "intensity": intensity * (ALPHA_CARD_LIFT if alpha_card else 1.0),
            "start": start, "spread": spread, "lifetime": lifetime, "rising": rising, "rise_cm_s": rise,
            "card_tex": card_tex, "p8": p8, "look": look, "P14": (float(curve), tot, 1.0 if CARD_ENV_END else 0.0)}
