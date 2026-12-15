# -*- coding: utf-8 -*-
"""Features of the extended preset.

normalize_tree() rewrites a tree before any engine compiles it; the other functions are called by
tree_compile_agent.py: splines through any number of control points, several spawn rates, real mesh surfaces,
mesh orientation, custom materials, card fill-in, asset slots, ground decals and effects on the character's
surface.
"""
import json
import math
import os

AGENT2 = os.environ.get("VFX_AGENT_EXT2", "0") == "1"
AGENT3 = os.environ.get("VFX_AGENT_EXT3", "0") == "1"
SOFT_FADE_CM = 14.0
AGENT4 = os.environ.get("VFX_AGENT_EXT4", "0") == "1"
def ease_k(k, mode):
    k = max(0.0, min(1.0, float(k)))
    m = str(mode or "linear")
    if m == "ease_in":
        return k * k
    if m == "ease_out":
        return 1.0 - (1.0 - k) ** 2
    if m == "ease_in_out":
        return k * k * (3.0 - 2.0 * k)
    return k


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def catmull_rom(cps, n=160, alpha=0.5):
    pts = [tuple(float(x) for x in c) for c in cps]
    if len(pts) == 2:
        return [tuple(pts[0][i] + (pts[1][i] - pts[0][i]) * k / n for i in range(3)) for k in range(n + 1)]
    ext = [tuple(2 * pts[0][i] - pts[1][i] for i in range(3))] + pts + [tuple(2 * pts[-1][i] - pts[-2][i] for i in range(3))]
    dense = []
    per = max(8, n // (len(pts) - 1))
    for s in range(len(pts) - 1):
        p0, p1, p2, p3 = ext[s], ext[s + 1], ext[s + 2], ext[s + 3]
        t0 = 0.0
        t1 = t0 + max(_dist(p0, p1), 1e-6) ** alpha
        t2 = t1 + max(_dist(p1, p2), 1e-6) ** alpha
        t3 = t2 + max(_dist(p2, p3), 1e-6) ** alpha
        for k in range(per):
            t = t1 + (t2 - t1) * k / per

            def lerp(pa, pb, ta, tb):
                w = (t - ta) / (tb - ta) if tb != ta else 0.0
                return tuple(pa[i] + (pb[i] - pa[i]) * w for i in range(3))
            a1, a2, a3 = lerp(p0, p1, t0, t1), lerp(p1, p2, t1, t2), lerp(p2, p3, t2, t3)
            b1, b2 = lerp(a1, a2, t0, t2), lerp(a2, a3, t1, t3)
            dense.append(lerp(b1, b2, t1, t2))
    dense.append(pts[-1])
    acc = [0.0]
    for i in range(1, len(dense)):
        acc.append(acc[-1] + _dist(dense[i - 1], dense[i]))
    L = acc[-1] or 1.0
    out, j = [], 0
    for k in range(n + 1):
        s = L * k / n
        while j < len(acc) - 2 and acc[j + 1] < s:
            j += 1
        seg = acc[j + 1] - acc[j] or 1.0
        w = (s - acc[j]) / seg
        out.append(tuple(dense[j][i] + (dense[j + 1][i] - dense[j][i]) * w for i in range(3)))
    return out


def spline_point(cps, t, _cache={}):
    key = tuple(tuple(float(x) for x in c) for c in cps)
    poly = _cache.get(key)
    if poly is None:
        poly = _cache[key] = catmull_rom(cps, n=200)
    t = min(max(float(t), 0.0), 1.0)
    i = min(int(t * (len(poly) - 1)), len(poly) - 2)
    p, q = poly[i], poly[i + 1]
    return p, _sub(q, p)


def make_polyline_ribbon_mesh(unreal, tools, mesh_dir, name, pts_cm, width_cm=22.0, width_curve=None, u_repeat=1.0):
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    if mesh is None:
        raise RuntimeError(f"cannot create StaticMesh {path}")
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    P = [(c.x, c.y, c.z) if hasattr(c, "x") else tuple(c) for c in pts_cm]
    segs = len(P) - 1
    vids = []
    for i in range(segs + 1):
        t = i / segs
        p, p2 = P[i], P[min(i + 1, segs)] if i < segs else P[i]
        if i == segs:
            p2 = tuple(2 * P[i][k] - P[i - 1][k] for k in range(3))
        tan = [b - a for a, b in zip(p, p2)]
        ln = math.sqrt(sum(c * c for c in tan)) or 1.0
        tan = [c / ln for c in tan]
        view = (1.0, 0.0, 0.0)
        side = (tan[1] * view[2] - tan[2] * view[1], tan[2] * view[0] - tan[0] * view[2], tan[0] * view[1] - tan[1] * view[0])
        sl = math.sqrt(sum(c * c for c in side)) or 1.0
        side = [c / sl for c in side]
        w = width_cm * (width_curve(t) if width_curve else 1.0)
        for s in (-0.5, 0.5):
            vid = desc.create_vertex()
            desc.set_vertex_position(vid, unreal.Vector(p[0] + side[0] * w * s, p[1] + side[1] * w * s, p[2] + side[2] * w * s))
            vids.append(vid)
    for i in range(segs):
        u0, u1 = (i / segs) * u_repeat, ((i + 1) / segs) * u_repeat
        corners = [(vids[2 * i], u0, 0.0), (vids[2 * i + 1], u0, 1.0), (vids[2 * i + 3], u1, 1.0), (vids[2 * i + 2], u1, 0.0)]
        insts = []
        for vid, uu, vv in corners:
            vi = desc.create_vertex_instance(vid)
            desc.set_vertex_instance_uv(vi, unreal.Vector2D(uu, vv), 0)
            insts.append(vi)
        desc.create_triangle(pg, [insts[0], insts[1], insts[2]])
        desc.create_triangle(pg, [insts[0], insts[2], insts[3]])
    desc.set_polygon_group_material_slot_name(pg, "Slot0")
    mesh.build_from_static_mesh_descriptions([desc], False)
    mesh.set_editor_property("static_materials", [unreal.StaticMaterial()])
    unreal.EditorAssetLibrary.save_asset(path)
    return mesh


def split_multi_rate(tree):
    import copy
    t = copy.deepcopy(tree)
    out, notes = [], []
    for e in t.get("elements") or []:
        rates = ((e.get("spawn") or {}).get("rates")) or []
        if len(rates) <= 1:
            out.append(e)
            continue
        orig = copy.deepcopy(e)
        for k, r in enumerate(rates):
            sib = copy.deepcopy(orig)
            sib["spawn"] = dict(sib.get("spawn") or {}, rates=[{kk: vv for kk, vv in r.items() if kk != "at"}])
            if k:
                sib["id"] = f"{e.get('id', 'el')}__r{k}"
                sib.pop("relations", None)
            at = r.get("at")
            if at is not None:
                ph = sib.setdefault("phase", {})
                env = ph.setdefault("envelope", {})
                env["start"] = float(env.get("start", 0.0) or 0.0) + float(at)
            out.append(sib)
        notes.append(f"{e.get('id')}: {len(rates)} 条发射率拆成 {len(rates)} 个兄弟元素")
    t["elements"] = out
    return t, notes


TEX_CLASSES = {"glow_point", "flare_star", "spark_splash", "slash_arc", "magic_circle", "rune_glyph", "radial_burst",
               "swirl", "smoke_wisp", "streak_bar", "noise_tile", "pattern_deco", "object_shape", "ring_thin", "albedo_image"}
FLIP_CLASSES = {"smoke_puff", "fire_flame", "explosion", "spark_trail", "buff_magic", "dust_cloud", "ash"}
TEX_ALIAS = {
    "bank:cloud_noise": {"": "noise_tile#84", "smoke": "noise_tile#84", "cloud": "noise_tile#132", "wisp": "noise_tile#92",
                         "blotch": "noise_tile#67", "turbulence": "noise_tile#69", "water": "noise_tile#68",
                         "foam": "noise_tile#145", "caustic": "noise_tile#94", "cells": "noise_tile#91",
                         "grain": "noise_tile#113", "speckle": "noise_tile#87", "streak": "noise_tile#28",
                         "waterfall": "noise_tile#28", "grunge": "noise_tile#145"},
    "bank:ring_burst": {"": "glow_point#0", "ring": "glow_point#0", "crescent": "ring_thin#6", "bubble": "ring_thin#6",
                        "crosshair": "ring_thin#6", "radial": "glow_point#17", "disc": "glow_point#22",
                        "star": "flare_star#3", "flare": "flare_star#12"},
    "bank:energy_trail": {"": "streak_bar#10", "smoky": "smoke_wisp#38"},
    "bank:lightning_bolt": {"": "streak_bar#3", "horizontal": "spark_splash#17"},
    "bank:gradient_ramp": {"": "streak_bar#10", "horizontal": "noise_tile#99", "radial": "glow_point#22",
                           "cone": "streak_bar#13", "noisy": "noise_tile#84"},
    "bank:ground_decal": {"": "smoke_wisp#8", "crack": "glow_point#24", "crater": "smoke_wisp#14", "splat": "spark_splash#7"},
    "bank:sigil_aaa": {"": "magic_circle#1", "simple": "magic_circle#2"},
    "bank:debris_chunk": {"": "object_shape#11", "dust": "smoke_wisp#8", "bubble": "ring_thin#6", "foam": "noise_tile#145"},
    "bank:color_sprite": {"": "glow_point#22", "flare": "flare_star#12", "hole": "smoke_wisp#14", "cells": "noise_tile#91",
                          "liquid": "noise_tile#84", "slime": "noise_tile#84", "space": "noise_tile#84",
                          "lightning": "streak_bar#3"},
    "flip:smoke_explosion": {"": "smoke_puff", "burst": "explosion"},
    "flip:fire_loop": {"": "fire_flame", "smoke": "smoke_puff", "ground_smoke": "smoke_puff"},
    "flip:splash_burst": {"": "explosion", "ripple": "smoke_puff", "waterfall": "smoke_puff", "swirl": "smoke_puff"},
}
TEX_BY_USE = {"noise": "noise_tile#84", "shape": "glow_point#22", "flip": "smoke_puff"}
_TEX_REF = None


def _tex_use(path):
    if "custom_material" in path and "textures" in path:
        return "noise"
    return "noise" if any(t in path for t in ("uv_scroll", "distortion", "dissolve")) else "shape"


def substitute_textures(t, notes):
    import re
    global _TEX_REF
    if _TEX_REF is None:
        _TEX_REF = re.compile(r"^(bank|flip):([A-Za-z0-9_]+)(\{[^{}]*\})?(#\d+)?$")

    def sub(ref, path, eid):
        m = _TEX_REF.match(ref.strip())
        if not m:
            return ref
        kind, cls, attrs, idx = m.group(1), m.group(2), m.group(3) or "", m.group(4) or ""
        if cls in (TEX_CLASSES if kind == "bank" else FLIP_CLASSES):
            return ref
        kv = dict((k.strip(), v.strip()) for k, _, v in (a.partition(":") for a in attrs[1:-1].split(",")) if k.strip())
        table = TEX_ALIAS.get(f"{kind}:{cls}")
        if table is not None:
            key = next((kv[k] for k in ("form", "orient", "edge") if kv.get(k) in table), "")
            tgt, how = table[key], "换成相近的"
        else:
            tgt, how = TEX_BY_USE["flip" if kind == "flip" else _tex_use(path)], "按用途换成"
        new = f"{kind}:{tgt}" + ("" if "#" in tgt else idx)
        notes.append(f"LIMIT:{eid}:{ref} 不在贴图库里,{how} {new}")
        return new

    def walk(x, path, eid):
        if isinstance(x, dict):
            tech = x.get("technique")
            for k in list(x.keys()):
                v = x[k]
                if isinstance(v, str):
                    x[k] = sub(v, path + [k, str(tech or "")], eid)
                else:
                    walk(v, path + [k, str(tech or "")], eid)
        elif isinstance(x, list):
            for i, v in enumerate(x):
                if isinstance(v, str):
                    x[i] = sub(v, path, eid)
                else:
                    walk(v, path, eid)

    for e in t.get("elements") or []:
        if isinstance(e, dict):
            walk(e, [], str(e.get("id", "?")))


CLIP_S = 3.0
MESH_PARTICLE_CAP = 600
MESH_TOTAL_CAP = 2000


def _char_id(tree):
    for e in tree.get("elements") or []:
        if any(a.get("ref") == "human_dummy" and a.get("kind") == "mesh" for a in (e.get("assets") or [])) \
                and ((e.get("carriers") or [{}])[0].get("topology") == "mesh") \
                and ((((e.get("spawn") or {}).get("topology") or [{}])[0]).get("technique") in (None, "single_placement")):
            return e.get("id")
    return None


PIVOT_ALIAS = {"apex": "tip", "top": "tip", "end": "tip", "head": "tip", "bottom": "base", "root": "base", "foot": "base",
               "middle": "center", "centre": "center", "mid": "center"}
CHAR_ALIAS = ("human_dummy", "stage_character", "mannequin", "character", "sdf", "character_body", "body", "human", "player",
              "actor", "dummy", "character_mesh", "target_character")
LIT_ALIAS = ("simple_lit", "simple_lit_translucent", "specular_color", "translucent")


def distortion_material(app):
    techs = {t.get("technique"): (t.get("params") or {}) for t in (app.get("techniques") or [])}
    col = (app.get("params") or {}).get("color", "#ffffff")
    fz = techs.get("fresnel") or {}
    strength = float((techs.get("distortion") or {}).get("strength", 0.5) or 0.5)
    return {"blend": "alpha", "lighting": "unlit", "emissive": col, "emissive_intensity": 0.4,
            "opacity": float((app.get("params") or {}).get("opacity", 0.1) or 0.1),
            "fresnel": {"power": float(fz.get("power", 3.0)), "intensity": float(fz.get("intensity", 1.0)), "color": col},
            "refraction": min(max(strength, 0.0), 2.0)}


def normalize_tree(tree):
    import copy
    t, notes = split_multi_rate(tree)
    substitute_textures(t, notes)
    out = []
    for e in t.get("elements") or []:
        cars = e.get("carriers") or []
        if AGENT2 and cars and cars[0].get("topology") == "mesh" and any(
                m.get("technique") == "reveal_progress" and str((m.get("params") or {}).get("direction", "")) in ("reverse", "end_to_start")
                for m in (e.get("motion") or [])):
            cars[0].setdefault("appearance", {})["_reveal_reverse"] = True
            notes.append(f"{e.get('id')}: 平面显形方向反向(reveal_progress.direction=reverse)")
        if cars and cars[0].get("topology") == "sphere":
            cars[0]["topology"] = "mesh"
            cars[0]["params"] = dict(cars[0].get("params") or {}, primitive=(cars[0].get("params") or {}).get("primitive", "sphere"))
            notes.append(f"{e.get('id')}: 载体 sphere → mesh + primitive sphere")
        for c in cars:
            a = c.get("appearance") or {}
            _pp = a.get("params") or {}
            if isinstance(_pp.get("custom_material"), dict) and not isinstance(a.get("custom_material"), dict):
                a["custom_material"] = _pp.pop("custom_material")
            lt = a.get("lighting")
            if lt in LIT_ALIAS and c.get("topology") in ("mesh", "strip"):
                a["lighting"] = "lit"
                notes.append(f"{e.get('id')}: lighting {lt} → lit(受光材质)")
            elif lt == "distortion":
                if c.get("topology") in ("mesh", "strip") and not a.get("custom_material"):
                    a["custom_material"] = distortion_material(a)
                    notes.append(f"{e.get('id')}: lighting distortion → 自定义折射材质(背景透过它扭曲)")
                elif c.get("topology") == "billboard":
                    notes.append(f"LIMIT:{e.get('id')}:卡片不能折射背景(lighting=distortion 按自发光画);热浪 / 空气扭曲用画面层 heat_haze"
                                 f"(center、radius 圈出范围),透明的水球 / 玻璃用网格 + lighting distortion")
            elif (lt in LIT_ALIAS or lt == "lit") and c.get("topology") == "billboard" and not AGENT2:
                notes.append(f"LIMIT:{e.get('id')}:卡片不受光(lighting {lt} 按自发光画,颜色即所见);要受光的纸片 / 碎块 / 叶子用网格"
                             f"(primitive plane / cube,网格粒子也行)+ lighting lit")
            elif lt in ("volumetric", "decal_surface", "shader_graph"):
                notes.append(f"LIMIT:{e.get('id')}:lighting {lt} 不支持,按 unlit 画")
            if isinstance(a.get("custom_material"), dict) and c.get("topology") == "mesh" and                     str((c.get("params") or {}).get("primitive", "")).lower() in ("disc", "disk", "ring"):
                a["custom_material"].setdefault("disc_edge", True)
            b = c.get("bindings") or {}
            if b.get("facing") == "mesh_orientation":
                cp = c.setdefault("params", {})
                topo0 = ((((e.get("spawn") or {}).get("topology")) or [{}])[0]).get("technique")
                surf = topo0 in ("sphere", "hemisphere", "mesh_surface", "skinned_surface", "torus", "cylinder", "cone", "box")
                if not cp.get("orientation") and surf:
                    cp["orientation"] = {"forward": "outward"}
                c["bindings"] = {k: v for k, v in b.items() if k != "facing"}
                notes.append(f"{e.get('id')}: facing=mesh_orientation → " + ("orientation.forward=outward" if surf else "保持网格自身朝向"))
            o = (c.get("params") or {}).get("orientation")
            if isinstance(o, dict) and o.get("up") == "world":
                o["up"] = "world_up"
                notes.append(f"{e.get('id')}: orientation.up=world → world_up")
            if isinstance(o, dict) and o.get("pivot") in PIVOT_ALIAS:
                notes.append(f"{e.get('id')}: orientation.pivot={o['pivot']} → {PIVOT_ALIAS[o['pivot']]}")
                o["pivot"] = PIVOT_ALIAS[o["pivot"]]
        if e.get("kind") == "screen":
            for c in cars:
                for x in (c.get("appearance") or {}).get("techniques") or []:
                    p = x.get("params") or {}
                    for k, v in list(p.items()):
                        if "color" in k and isinstance(v, str) and v.strip().startswith("#"):
                            p[k] = [round(u, 4) for u in _hex(v)]
                            notes.append(f"{e.get('id')}: 画面层 {x.get('technique')}.{k}={v} → {p[k]}")
        for tp in ((e.get("spawn") or {}).get("topology")) or []:
            if tp.get("technique") == "skinned_surface":
                tp["technique"] = "mesh_surface"
                notes.append(f"{e.get('id')}: spawn skinned_surface → mesh_surface(贴人台网格表面)")
        rates = ((e.get("spawn") or {}).get("rates")) or []
        cnt = int(float((rates[0] if rates else {}).get("count", 0) or 0))
        if cars and cars[0].get("topology") == "mesh" and cnt > MESH_PARTICLE_CAP and len(rates) == 1:
            if cnt > MESH_TOTAL_CAP:
                notes.append(f"LIMIT:{e.get('id')}:网格粒子 {cnt} 个超过上限 {MESH_TOTAL_CAP}(每个都是一个网格实体),按 {MESH_TOTAL_CAP} 放;"
                             f"大量碎屑 / 粉尘请用卡片(billboard,上限 4000)")
                cnt = MESH_TOTAL_CAP
            k = math.ceil(cnt / MESH_PARTICLE_CAP)
            for j in range(k):
                sib = copy.deepcopy(e)
                sib["spawn"]["rates"] = [dict(rates[0], count=cnt // k + (1 if j < cnt % k else 0))]
                if j:
                    sib["id"] = f"{e.get('id')}__m{j}"
                    sib.pop("relations", None)
                out.append(sib)
            notes.append(f"{e.get('id')}: 网格粒子 {cnt} 个拆成 {k} 个兄弟元素(每个 ≤ {MESH_PARTICLE_CAP})")
            continue
        out.append(e)
    looped = []
    for e in out:
        env = ((e.get("phase") or {}).get("envelope") or {})
        cy = float(env.get("cycle", 0.0) or 0.0)
        st0 = float(env.get("start", 0.0) or 0.0)
        if cy > 0.05 and st0 + cy < CLIP_S - 0.05:
            n = min(8, int(math.ceil((CLIP_S - st0) / cy)))
            for k in range(n):
                sib = copy.deepcopy(e)
                sib.setdefault("phase", {}).setdefault("envelope", {})
                sib["phase"]["envelope"]["start"] = st0 + k * cy
                sib["phase"]["envelope"]["cycle"] = 0.0
                if k:
                    sib["id"] = f"{e.get('id')}__c{k}"
                    sib.pop("relations", None)
                looped.append(sib)
            notes.append(f"{e.get('id')}: 周期 {cy:g}s 循环,按周期复制成 {n} 份依次起播")
        else:
            looped.append(e)
    out = looped
    t["elements"] = out
    for e in out:
        if ((e.get("carriers") or [{}])[0]).get("topology") in ("billboard", "mesh") and \
                any(m.get("technique") == "flow_along_spline" for m in (e.get("motion") or [])) and flow_spec(e) is None:
            notes.append(f"LIMIT:{e.get('id')}:flow_along_spline 没有路径(motion.params.control_points 没给,spawn 也不是 spline_trajectory),"
                         f"没法沿路径跑;在 flow_along_spline 的 params 里写 control_points(≥2 个点,米),或 spawn 用 spline_trajectory")
    ids = {e.get("id") for e in out}
    for e in out:
        ct = next(((m.get("params") or {}) for m in (e.get("motion") or []) if m.get("technique") == "conform_to_target"), None)
        if ct is None:
            continue
        tgt = str(ct.get("target", "human_dummy"))
        is_char = tgt in CHAR_ALIAS or tgt.lower().startswith(("character", "body", "human", "mannequin", "player"))
        tgt_id = tgt if tgt in ids else (_char_id(t) if is_char else None)
        if tgt_id and tgt_id != e.get("id"):
            sp = e.setdefault("spawn", {})
            sp["topology"] = [{"technique": "mesh_surface", "params": {}}]
            t.setdefault("relations", []).append({"type": "conforms", "source": tgt_id, "target": e.get("id")})
            notes.append(f"{e.get('id')}: conform_to_target → 从 {tgt_id} 的网格表面出生")
        else:
            notes.append(f"LIMIT:{e.get('id')}:conform_to_target 的目标 {tgt} 不是人台或树里的网格元素,没法贴合(target 写人台 human_dummy 或树里某个 mesh 元素的 id)")
    char = _char_id(t)
    if char:
        have = {(r.get("type"), r.get("target")) for r in (t.get("relations") or [])}
        for e in out:
            topo = (((e.get("spawn") or {}).get("topology") or [{}])[0]).get("technique")
            if topo in ("mesh_surface", "skinned_surface") and e.get("id") != char and ("conforms", e.get("id")) not in have:
                t.setdefault("relations", []).append({"type": "conforms", "source": char, "target": e.get("id")})
                notes.append(f"{e.get('id')}: {topo} 连到人台 {char}(从真实网格表面采点)")
    return t, notes


def ue_to_unity_m(v, char_xz=(0.0, 0.0)):
    p = (v.y / 100.0, v.z / 100.0, -v.x / 100.0)
    dx, dz = p[0] - char_xz[0], p[2] - char_xz[1]
    n = math.sqrt(dx * dx + dz * dz) or 1.0
    return p, (dx / n, 0.0, dz / n)


# ---------------------------------------------------------------------------------------------------------------
#   {"blend": "additive|alpha|masked", "lighting": "unlit|lit", "emissive": "#rrggbb", "emissive_intensity": 2.0,
#    "fresnel": {"power": 3.0, "color": "#rrggbb", "intensity": 1.5}, "roughness": 0.4, "metallic": 0.0,
CUSTOM_MAT_HLSL = r"""
float t = saturate((TreeTime - %(start)f) / %(dur)f);
float env = smoothstep(0.0, %(ain)f, t) * (1.0 - smoothstep(1.0 - %(aout)f, 1.0, t)) * step(0.0, TreeTime - %(start)f);
float2 uv = UV + float2(%(su)f, %(sv)f) * TreeTime;
float m = %(has_mask)f > 0.5 ? Texture2DSample(MaskTex, MaskTexSampler, uv).r : 1.0;
float3 em = float3(%(er)f, %(eg)f, %(eb)f) * %(ei)f * m + float3(%(fr)f, %(fg)f, %(fb)f) * %(fi)f * Fres * m;
float op = saturate(%(op)f * lerp(m, 1.0, %(add)f) + %(fi)f * Fres * 0.5 * m);
float cut = lerp(1.0, 1.0 - smoothstep(0.42, 0.5, length(UV - 0.5)), %(disc)f);
{
%(user)s
}
em *= cut; op *= cut;
em *= lerp(1.0, saturate(op), %(add)f);
return float4(em * env, saturate(op) * env);
"""


def _hex(c, default=(1.0, 1.0, 1.0)):
    try:
        s = str(c).lstrip("#")
        return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except Exception:
        return default


def custom_material_code(spec, env, has_mask):
    start = float(env.get("start", 0.0) or 0.0)
    dur = sum(float(env.get(k, 0.0) or 0.0) for k in ("appearance", "climax", "sustain", "dissipation")) or 3.0
    ain = min(max((float(env.get("appearance", 0.0) or 0.0) + float(env.get("climax", 0.0) or 0.0)) / dur, 0.02), 0.5)
    aout = min(max(float(env.get("dissipation", 0.0) or 0.0) / dur, 0.02), 0.5)
    er, eg, eb = _hex(spec.get("emissive", "#ffffff"))
    fz = spec.get("fresnel") or {}
    fr, fg, fb = _hex(fz.get("color", spec.get("emissive", "#ffffff")))
    su, sv = (list(spec.get("scroll") or [0.0, 0.0]) + [0.0, 0.0])[:2]
    return CUSTOM_MAT_HLSL % dict(start=start, dur=max(dur, 1e-3), ain=ain, aout=aout, su=float(su), sv=float(sv),
                                  has_mask=1.0 if has_mask else 0.0, er=er, eg=eg, eb=eb,
                                  ei=float(spec.get("emissive_intensity", 2.0)), fr=fr, fg=fg, fb=fb,
                                  fi=float(fz.get("intensity", 0.0)) if fz else 0.0, op=float(spec.get("opacity", 1.0)),
                                  disc=1.0 if spec.get("disc_edge") else 0.0,
                                  add=1.0 if str(spec.get("blend", "additive")) == "additive" else 0.0,
                                  user=str(spec.get("hlsl") or ""))


CARD_CUSTOM_HLSL = r"""
float2 uv = frac(uvA + float2(%(su)f, %(sv)f) * TreeTime);
float m = shape;
float env = cf;
float Fres = pow(saturate(r * 2.0), %(fp)f);
float3 em = lerp(col, float3(%(er)f, %(eg)f, %(eb)f), %(has_em)f) * %(ei)f + float3(%(fr)f, %(fg)f, %(fb)f) * %(fi)f * Fres;
float op = saturate(%(op)f * a + %(fi)f * Fres * 0.5 * a);
{
%(user)s
}
return float4(em, saturate(op));"""


def card_custom_pix(pix_ax, spec):
    ret = "return float4(col * pulse, a);"
    if pix_ax.count(ret) != 1:
        raise RuntimeError("CUSTOM_CARD:点云像素段的返回行对不上")
    er, eg, eb = _hex(spec.get("emissive", "#ffffff"))
    fz = spec.get("fresnel") or {}
    fr, fg, fb = _hex(fz.get("color", spec.get("emissive", "#ffffff")))
    su, sv = (list(spec.get("scroll") or [0.0, 0.0]) + [0.0, 0.0])[:2]
    code = CARD_CUSTOM_HLSL % dict(su=float(su), sv=float(sv), er=er, eg=eg, eb=eb, has_em=1.0 if spec.get("emissive") else 0.0,
                                   ei=float(spec.get("emissive_intensity", 2.0)), fr=fr, fg=fg, fb=fb,
                                   fi=float(fz.get("intensity", 0.0)) if fz else 0.0,
                                   fp=max(float(fz.get("power", 3.0)) if fz else 3.0, 0.5),
                                   op=float(spec.get("opacity", 1.0)), user=str(spec.get("hlsl") or ""))
    return pix_ax.replace(ret, code)


def build_custom_material(unreal, tools, mpc, mat_dir, name, spec, env, mask_path, import_tex, extra_tex=None):
    mel = unreal.MaterialEditingLibrary
    path = f"{mat_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    mat = tools.create_asset(name, mat_dir, unreal.Material, unreal.MaterialFactoryNew())
    blend = str(spec.get("blend", "additive"))
    lit = str(spec.get("lighting", "unlit")) == "lit"
    mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_DEFAULT_LIT if lit else unreal.MaterialShadingModel.MSM_UNLIT)
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED if blend in ("masked", "opaque")
                            else unreal.BlendMode.BLEND_ADDITIVE if blend == "additive" else unreal.BlendMode.BLEND_TRANSLUCENT)
    if blend in ("masked", "opaque"):
        mat.set_editor_property("opacity_mask_clip_value", 0.33)
    mat.set_editor_property("two_sided", True)
    fz = spec.get("fresnel") or {}
    uv = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -1200, -300)
    clock = mel.create_material_expression(mat, unreal.MaterialExpressionCollectionParameter, -1200, -150)
    clock.set_editor_property("collection", mpc)
    clock.set_editor_property("parameter_name", "TreeTime")
    tex = mel.create_material_expression(mat, unreal.MaterialExpressionTextureObjectParameter, -1200, 0)
    tex.set_editor_property("parameter_name", "MaskTex")
    t_asset = import_tex(tools, mask_path) if mask_path else None
    if t_asset is None:
        t_asset = unreal.EditorAssetLibrary.load_asset("/Engine/EngineResources/WhiteSquareTexture")
    tex.set_editor_property("texture", t_asset)
    fres = mel.create_material_expression(mat, unreal.MaterialExpressionFresnel, -1200, 150)
    fexp = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -1400, 150)
    fexp.set_editor_property("r", float(fz.get("power", 3.0)) if fz else 3.0)
    mel.connect_material_expressions(fexp, "", fres, "ExponentIn")
    custom = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -800, 0)
    custom.set_editor_property("code", custom_material_code(spec, env, bool(mask_path)))
    custom.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT4)
    names = ["UV", "TreeTime", "MaskTex", "Fres"]
    nodes = [uv, clock, tex, fres]
    slot_note = []
    if AGENT2:
        yy = 300
        for tn, tp_ in (extra_tex or {}).items():
            ta = import_tex(tools, tp_)
            if ta is None:
                raise RuntimeError(f"custom_material.textures.{tn} 导入失败: {tp_}")
            e = mel.create_material_expression(mat, unreal.MaterialExpressionTextureObjectParameter, -1200, yy)
            yy += 110
            e.set_editor_property("parameter_name", str(tn))
            e.set_editor_property("texture", ta)
            names.append(str(tn))
            nodes.append(e)
        for sn, sv in (spec.get("scalars") or {}).items():
            e = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -1200, yy)
            yy += 110
            e.set_editor_property("parameter_name", str(sn))
            e.set_editor_property("default_value", float(sv))
            names.append(str(sn))
            nodes.append(e)
        for vn, vv in (spec.get("vectors") or {}).items():
            e = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -1200, yy)
            yy += 110
            r_, g_, b_ = _hex(vv) if isinstance(vv, str) else tuple(float(x) for x in (list(vv) + [0.0, 0.0, 0.0])[:3])
            e.set_editor_property("parameter_name", str(vn))
            e.set_editor_property("default_value", unreal.LinearColor(r_, g_, b_, 1.0))
            names.append(str(vn))
            nodes.append(e)
        if len(names) > 4:
            slot_note.append("参数槽 " + ",".join(names[4:]))
    ins = []
    for n in names:
        ci = unreal.CustomInput()
        ci.set_editor_property("input_name", n)
        ins.append(ci)
    custom.set_editor_property("inputs", ins)
    for e, n in zip(nodes, names):
        if not mel.connect_material_expressions(e, "", custom, n):
            raise RuntimeError(f"自定义材质输入 {n} 连接失败")
    rgb = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -500, -60)
    for ch, on in (("r", True), ("g", True), ("b", True), ("a", False)):
        rgb.set_editor_property(ch, on)
    mel.connect_material_expressions(custom, "", rgb, "")
    alpha = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -500, 80)
    for ch, on in (("r", False), ("g", False), ("b", False), ("a", True)):
        alpha.set_editor_property(ch, on)
    mel.connect_material_expressions(custom, "", alpha, "")
    mel.connect_material_property(rgb, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    if spec.get("push_cm"):
        _nw = mel.create_material_expression(mat, unreal.MaterialExpressionVertexNormalWS, -800, 620)
        _pk = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -800, 700)
        _pk.set_editor_property("r", float(spec["push_cm"]))
        _pm = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -600, 650)
        mel.connect_material_expressions(_nw, "", _pm, "A"); mel.connect_material_expressions(_pk, "", _pm, "B")
        mel.connect_material_property(_pm, "", unreal.MaterialProperty.MP_WORLD_POSITION_OFFSET)
    if blend in ("masked", "opaque"):
        mel.connect_material_property(alpha, "", unreal.MaterialProperty.MP_OPACITY_MASK)
    elif blend != "additive":
        mel.connect_material_property(alpha, "", unreal.MaterialProperty.MP_OPACITY)
    if lit:
        bc = mel.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -500, 220)
        r_, g_, b_ = _hex(spec.get("base_color", spec.get("emissive", "#808080")))
        bc.set_editor_property("constant", unreal.LinearColor(r_, g_, b_, 1.0))
        mel.connect_material_property(bc, "", unreal.MaterialProperty.MP_BASE_COLOR)
        for key, prop, dv in (("roughness", unreal.MaterialProperty.MP_ROUGHNESS, 0.5), ("metallic", unreal.MaterialProperty.MP_METALLIC, 0.0)):
            k = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -500, 340)
            k.set_editor_property("r", float(spec.get(key, dv)))
            mel.connect_material_property(k, "", prop)
    refr = spec.get("refraction")
    refr = None if refr is None or refr is False else float(refr)
    if refr is not None and refr >= 0.0 and blend not in ("masked", "opaque", "additive"):
        mode = getattr(unreal.RefractionMode, "RM_2D_OFFSET", None)
        if mode is None:
            raise RuntimeError("这版 UE 没有 RM_2D_OFFSET 折射模式")
        mat.set_editor_property("refraction_method", mode)
        rc = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -800, 420)
        rc.set_editor_property("code", REFRACT_HLSL % dict(s=refr))
        rc.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT2)
        nws = mel.create_material_expression(mat, unreal.MaterialExpressionPixelNormalWS, -1200, 420)
        nvw = mel.create_material_expression(mat, unreal.MaterialExpressionTransform, -1000, 420)
        nvw.set_editor_property("transform_source_type", unreal.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_WORLD)
        nvw.set_editor_property("transform_type", unreal.MaterialVectorCoordTransform.TRANSFORM_VIEW)
        mel.connect_material_expressions(nws, "", nvw, "")
        rins = []
        for n in ("UV", "TreeTime", "Fres", "NV"):
            ci = unreal.CustomInput()
            ci.set_editor_property("input_name", n)
            rins.append(ci)
        rc.set_editor_property("inputs", rins)
        for e, n in zip([uv, clock, fres, nvw], ("UV", "TreeTime", "Fres", "NV")):
            if not mel.connect_material_expressions(e, "", rc, n):
                raise RuntimeError(f"折射输入 {n} 连接失败")
        mel.connect_material_property(rc, "", unreal.MaterialProperty.MP_REFRACTION)
    mel.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset(path)
    return mat, (f"自定义材质 {name}:blend={blend} lighting={'lit' if lit else 'unlit'} 遮罩={'有' if mask_path else '无'}" + ("".join(" " + x for x in slot_note))
                 + (" +hlsl" if spec.get("hlsl") else "") + (f" +折射 {refr:g}" if refr is not None else ""))


REFRACT_HLSL = r"""
float amp = 0.012 + 0.03 * %(s)f;
float2 lens = -NV.xy * amp * (0.5 + 1.5 * Fres);
float2 w = float2(sin(UV.y * 23.0 + TreeTime * 3.1) + sin(UV.x * 17.0 - TreeTime * 2.3),
                  cos(UV.x * 19.0 + TreeTime * 2.7) + sin(UV.y * 13.0 + TreeTime * 1.9));
return lens + w * 0.25 * amp;
"""


# ---------------------------------------------------------------------------------------------------------------
_PIX_UV_OLD = "float2 fbUV = (saturate(UV0) + fbCell) / float2(FbCols, FbRows);"
_PIX_UV_NEW = """float2 uvA = saturate(UV0);
float scrollOn = step(1e-4, abs(P21.x) + abs(P21.y)) * step(FbCols * FbRows, 1.5);
uvA = lerp(uvA, frac(uvA + float2(P21.x, P21.y) * TreeTime), scrollOn);
uvA = saturate(uvA + P21.z * 0.12 * float2(sin(UV0.y * 17.0 + TreeTime * 3.1 + idx * 9.0), cos(UV0.x * 13.0 + TreeTime * 2.3 + idx * 5.0)));
float2 fbUV = (uvA + fbCell) / float2(FbCols, FbRows);"""
_PIX_A_OLD = "a *= cf * P20.x;"
_PIX_A_NEW = """a *= cf * P20.x;
float flk = frac(sin(floor(TreeTime * max(P22.x, 0.01) + idx * 7.0) * 12.9898 + idx * 78.233) * 43758.5453);
a *= lerp(1.0, step(0.35, flk) * (0.6 + 0.4 * flk), saturate(P22.y));
float2 nq = UV0 * 6.0 + idx * 17.0; float2 ni = floor(nq); float2 nf = frac(nq); nf = nf * nf * (3.0 - 2.0 * nf);
float n00 = frac(sin(dot(ni, float2(127.1, 311.7))) * 43758.5453);
float n10 = frac(sin(dot(ni + float2(1.0, 0.0), float2(127.1, 311.7))) * 43758.5453);
float n01 = frac(sin(dot(ni + float2(0.0, 1.0), float2(127.1, 311.7))) * 43758.5453);
float n11 = frac(sin(dot(ni + float2(1.0, 1.0), float2(127.1, 311.7))) * 43758.5453);
float nz = lerp(lerp(n00, n10, nf.x), lerp(n01, n11, nf.x), nf.y);
float lifeT = lerp(saturate((TreeTime - P4.x) / Tot), prog, rising);
float ero = saturate(P22.z) * lifeT;
a *= lerp(1.0, smoothstep(ero, ero + 0.08, nz), step(1e-4, P22.z));
float rvT = saturate((TreeTime - P4.x) / max(P23.z, 1e-3));
a *= lerp(1.0, smoothstep(1.0 - rvT, 1.0 - rvT + 0.1, nz), step(0.5, P23.y) * step(P23.y, 1.5));
float rvD = saturate((TreeTime - P4.x - P24.z) / max(P23.z, 1e-3));
a *= lerp(1.0, 1.0 - smoothstep(1.0 - rvD, 1.0 - rvD + 0.1, nz), step(1.5, P23.y));
float pAng = atan2(UV0.y - 0.5, UV0.x - 0.5) / 6.2831853 + 0.5;
float pT = saturate((TreeTime - P4.x) / max(P27.y, 1e-3));
float pm = P27.x;
a *= lerp(1.0, 1.0 - smoothstep(pT, pT + 0.04, pAng), step(0.5, pm) * step(pm, 1.5));
a *= lerp(1.0, 1.0 - smoothstep(pT, pT + 0.08, r * 2.0), step(1.5, pm) * step(pm, 2.5));
a *= lerp(1.0, lerp(1.0, 0.25 + 0.75 * frac(pAng - TreeTime * P27.y), saturate(P27.z)), step(2.5, pm));"""
_PIX_RET_OLD = "return float4(col * pulse, a);"
_PIX_RET_NEW = """
col = lerp(col, floor(col * max(P23.x, 2.0) + 0.5) / max(P23.x, 2.0), step(1.5, P23.x));
col += col * P24.x * pow(saturate(r * 2.0), max(P24.y, 0.5));
return float4(col * pulse, a);"""
_WPO_BODY_OLD1 = "float spUw = lerp(frac(spU), min(spU, 1.0), step(0.5, P28.z));"
_WPO_BODY_NEW1 = """float bodyOn = step(1e-4, P30.x);
spU = lerp(spU, P30.y + P28.y * max(TreeTime - P29.x, 0.0) - idx * P30.x, bodyOn);
float spUw = lerp(lerp(frac(spU), min(spU, 1.0), step(0.5, P28.z)), saturate(spU), bodyOn);"""
_WPO_BODY_OLD2 = "float spFade = lerp(smoothstep(0.0, 0.04, spUw) * (1.0 - smoothstep(0.96, 1.0, spUw)), step(spU, 1.0), step(0.5, P28.z));"
_WPO_BODY_NEW2 = _WPO_BODY_OLD2 + "\nspFade = lerp(spFade, step(0.0, spU) * step(spU, 1.0), bodyOn);"
_PIX_LIT = "col *= lerp(1.0, P31.y + (1.0 - P31.y) * (1.0 - uvA.y), P31.x);\n"
_WPO_RET_OLD = "return off + jit + rise + mv"
_WPO_RET_NEW = """
float arcOn = step(1e-4, P26.x);
float fa = saturate((TreeTime - P4.x - frac(idx * 3.7) * P26.z) / max(P26.x, 1e-3));
float3 arcOff = arcOn * ((P25 - OrbitCenter) * (1.0 - fa) + float3(0.0, 0.0, 1.0) * P26.y * 4.0 * fa * (1.0 - fa));
float3 spP[16] = {F0, F1, F2, F3, F4, F5, F6, F7, F8, F9, F10, F11, F12, F13, F14, F15};
float spOn = step(0.5, P28.x);
float spBd = 1e20; float spU0 = 0.0; float3 spQ0 = WorldPos;
for (int spk = 0; spk < 15; spk++) {
    float3 spA = spP[spk]; float3 spAB = spP[spk + 1] - spA;
    float spH = saturate(dot(WorldPos - spA, spAB) / max(dot(spAB, spAB), 1e-4));
    float3 spQ = spA + spAB * spH;
    float spD = dot(WorldPos - spQ, WorldPos - spQ);
    if (spD < spBd) { spBd = spD; spU0 = (spk + spH) / 15.0; spQ0 = spQ; }
}
float spU = spU0 + P28.y * max(TreeTime - P29.x - frac(idx * 5.3) * P29.y, 0.0);
float spUw = lerp(frac(spU), min(spU, 1.0), step(0.5, P28.z));
float spS = spUw * 15.0; float spI = clamp(floor(spS), 0.0, 14.0);
float3 spPos = lerp(spP[(int)spI], spP[(int)spI + 1], saturate(spS - spI));
float3 spOff = spOn * (spPos - spQ0);
float spFade = lerp(smoothstep(0.0, 0.04, spUw) * (1.0 - smoothstep(0.96, 1.0, spUw)), step(spU, 1.0), step(0.5, P28.z));
sz *= lerp(1.0, spFade, spOn);
return arcOff + spOff + off + jit + rise + mv"""
FLOW_K = 16
AX_WPO_INPUTS = ["P25", "P26", "P28", "P29"] + [f"F{k}" for k in range(FLOW_K)] + (["P30"] if AGENT2 else [])
AX_PIX_INPUTS = ["P21", "P22", "P23", "P24", "P27"] + (["P31"] if AGENT2 else [])


def points_hlsl_ax(wpo, pix):
    for old, s in ((_WPO_RET_OLD, wpo),):
        if s.count(old) != 1:
            raise RuntimeError("AGENT_EXT 卡片着色器:WPO 返回行对不上")
    for old in (_PIX_UV_OLD, _PIX_A_OLD, _PIX_RET_OLD):
        if pix.count(old) != 1:
            raise RuntimeError(f"AGENT_EXT 卡片着色器:像素段对不上 {old[:40]}")
    _off_old = "float3 off = fromOff * lerp(1.0 - ease, ease, Sc);"
    assert _off_old in wpo, "点云母材质的聚拢位移行变了,扩展要跟着改"
    wpo = wpo.replace(_off_old, "float gS = lerp(1.0, saturate(P29.z), step(1e-4, P29.z));\n"
                                "float3 off = fromOff * lerp(1.0 - ease, ease, Sc) * gS;")
    wpo2 = wpo.replace(_WPO_RET_OLD, _WPO_RET_NEW)
    pix2 = pix.replace(_PIX_UV_OLD, _PIX_UV_NEW).replace(_PIX_A_OLD, _PIX_A_NEW).replace(_PIX_RET_OLD, _PIX_RET_NEW)
    if AGENT2:
        for old in (_WPO_BODY_OLD1, _WPO_BODY_OLD2):
            if wpo2.count(old) != 1:
                raise RuntimeError(f"agent2 身体沿路径:WPO 对不上 {old[:40]}")
        wpo2 = wpo2.replace(_WPO_BODY_OLD1, _WPO_BODY_NEW1).replace(_WPO_BODY_OLD2, _WPO_BODY_NEW2)
        if pix2.count(_PIX_RET_OLD) != 1:
            raise RuntimeError("agent2 卡片近似受光:像素段返回行对不上")
        pix2 = pix2.replace(_PIX_RET_OLD, _PIX_LIT + _PIX_RET_OLD)
    return wpo2, points_pix_rgba(pix2)


def card_ax_vecs(element, to_ue, start, center_unity):
    c = (element.get("carriers") or [{}])[0]
    techs = {t.get("technique"): (t.get("params") or {}) for t in ((c.get("appearance") or {}).get("techniques") or [])}
    mot = {m.get("technique"): (m.get("params") or {}) for m in (element.get("motion") or [])}
    env = (element.get("phase") or {}).get("envelope") or {}
    tot = sum(float(env.get(k, 0.0) or 0.0) for k in ("appearance", "climax", "sustain", "dissipation")) or 3.0
    v = {k: [0.0, 0.0, 0.0] for k in ["P21", "P22", "P23", "P24", "P25", "P26", "P27", "P28", "P29"] + [f"F{k}" for k in range(FLOW_K)]
         + (["P30", "P31"] if AGENT2 else [])}
    used = set()
    if AGENT2 and str(((c.get("appearance") or {}).get("lighting") or "")) in ("lit", "smoke_lit", "wet_lit", "subsurface"):
        v["P31"] = [1.0, 0.45, 0.0]
        used.add("lighting_approx")
    fs = flow_spec(element)
    if fs is not None:
        v["P28"] = [1.0, fs["speed_u"], 1.0 if fs["once"] else 0.0]
        v["P29"] = [fs["start"], fs["stagger"], 0.0]
        if AGENT2 and fs.get("body", 0.0) > 0.0:
            v["P30"] = [fs["body"], fs.get("head", 0.0), 0.0]
            used.add("flow_along_spline.body_length")
        for k, p in enumerate(fs["pts16_cm"]):
            v[f"F{k}"] = list(p)
        used.add("flow_along_spline")
    if "polar_sweep" in techs:
        ps = techs["polar_sweep"]
        mode = str(ps.get("mode", "angular" if "rate" not in ps else "rotate"))
        if mode != "off":
            if "rate" in ps or mode in ("rotate", "spin", "sweep_loop"):
                v["P27"] = [3.0, float(ps.get("rate", 1.0)), float(ps.get("amount", 0.8) or 0.8)]
            else:
                dur = float(ps.get("duration", (float(env.get("appearance", 0.3) or 0.3) + float(env.get("climax", 0.0) or 0.0)) or 0.5))
                v["P27"] = [2.0 if mode == "radial" else 1.0, dur, 1.0]
            used.add("polar_sweep")
    if "uv_scroll" in techs:
        sc = techs["uv_scroll"].get("scroll", [0.15, -0.35])
        v["P21"][0], v["P21"][1] = float(sc[0]), float(sc[1]); used.add("uv_scroll")
    if "distortion" in techs:
        v["P21"][2] = float(techs["distortion"].get("strength", 0.10)); used.add("distortion")
    if "flicker" in techs:
        v["P22"][0] = float(techs["flicker"].get("rate", 10.0)); v["P22"][1] = float(techs["flicker"].get("amount", 1.0)); used.add("flicker")
    if "dissolve" in techs:
        a0 = techs["dissolve"].get("amount")
        v["P22"][2] = 0.30 if a0 is None else max(0.0, float(a0)); used.add("dissolve")
    if "posterize" in techs:
        v["P23"][0] = float(techs["posterize"].get("steps", 4)); used.add("posterize")
    if "fresnel" in techs:
        v["P24"][0] = float(techs["fresnel"].get("intensity", 1.0)) * 2.0; v["P24"][1] = float(techs["fresnel"].get("power", 3.0)); used.add("fresnel")
    rv = mot.get("reveal_progress")
    if rv is not None:
        mode = str(rv.get("mode", "appear"))
        appear = mode in ("appear", "reveal", "unroll", "sweep", "grow")
        v["P23"][1] = 1.0 if appear else 2.0
        if appear:
            v["P23"][2] = float(rv.get("duration", (float(env.get("appearance", 0.3) or 0.3) + float(env.get("climax", 0.0) or 0.0))))
        else:
            hold = sum(float(env.get(k, 0.0) or 0.0) for k in ("appearance", "climax", "sustain"))
            dis = float(env.get("dissipation", 0.0) or 0.0)
            if hold <= 0 or hold >= tot:
                hold, dis = 0.6 * tot, 0.4 * tot
            v["P24"][2] = float(rv.get("delay", hold))
            v["P23"][2] = float(rv.get("duration", dis if dis > 0.05 else max(0.3, tot - hold)))
        used.add("reveal_progress")
    pa = mot.get("projectile_arc")
    if pa is not None and isinstance(pa.get("start"), list) and len(pa["start"]) == 3:
        s = to_ue(tuple(float(x) for x in pa["start"]))
        v["P25"] = [s.x, s.y, s.z]
        v["P26"] = [float(pa.get("duration", 1.0)), float(pa.get("arc_height", 0.3)) * 100.0, 0.25]
        used.add("projectile_arc")
    gather = None
    gs = mot.get("gather_scatter")
    if gs is not None:
        c_u = gs.get("center") if isinstance(gs.get("center"), list) and len(gs["center"]) == 3 else center_unity
        gather = (1.0 if str(gs.get("mode", "gather")) == "gather" else 0.0, c_u, float(gs.get("duration", 1.0)),
                  float(gs.get("delay", 0.0) or 0.0))
        st = gs.get("strength")
        if st is not None and 0.0 < float(st) < 1.0:
            v["P29"][2] = float(st)
        used.add("gather_scatter")
    return {k: tuple(x) for k, x in v.items()}, used, gather


# ---------------------------------------------------------------------------------------------------------------
EXT_MOTIONS = ("velocity_direction", "force", "turbulence", "gather_scatter", "tumble", "flow_along_spline", "drag")
IRID_LUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "luts", "lut_iridescent.png").replace("\\", "/")


def ax_used_noncard(element):
    car = ((element.get("carriers") or [{}])[0]).get("topology")
    if car not in ("mesh", "strip"):
        return []
    used = {m.get("technique") for m in (element.get("motion") or []) if m.get("technique") in EXT_MOTIONS}
    if car == "mesh" and flow_spec(element) is None:
        used.discard("flow_along_spline")
    if car == "mesh" and any(mesh_sweep_vec(t.get("params"), None) for c in (element.get("carriers") or [])
                             for t in ((c.get("appearance") or {}).get("techniques") or []) if t.get("technique") == "polar_sweep"):
        used.add("polar_sweep")
    if car == "strip":
        used |= {m.get("technique") for m in (element.get("motion") or [])
                 if m.get("technique") in ("transform_curve", "orbit", "projectile_arc")}
    if any(t.get("technique") == "iridescent" for c in (element.get("carriers") or [])
           for t in ((c.get("appearance") or {}).get("techniques") or [])):
        used.add("iridescent")
    return sorted(used)


def tumble_rot(ext, t, seed, has_drift):
    tb = ext.get("tumble")
    if tb is None or has_drift:
        return 0.0, 0.0
    rate = float(tb.get("rate", 0.7) or 0.0) * 360.0
    h1 = math.sin(seed * 3.7) * 43758.5453; h1 -= math.floor(h1)
    return rate * t * (0.6 + 0.4 * h1), rate * t * (0.4 + 0.4 * (1.0 - h1))


MERGE_EXT = ("velocity_direction", "force", "turbulence", "gather_scatter", "flow_along_spline")


def merge_ext(mot, ext):
    have = {m.get("technique") for m in (mot or [])}
    return list(mot or []) + [m for m in (ext or []) if m.get("technique") in MERGE_EXT and m.get("technique") not in have]


def ext_motion(motion):
    return {m.get("technique"): (m.get("params") or {}) for m in (motion or []) if m.get("technique") in EXT_MOTIONS}


def _u2ue(v):
    return (-v[2] * 100.0, v[0] * 100.0, v[1] * 100.0)


def motion_offset(ext, t, base, center, seed, has_drift):
    h1 = math.sin(seed * 12.9898) * 43758.5453; h1 -= math.floor(h1)
    h2 = math.sin(seed * 78.233) * 43758.5453; h2 -= math.floor(h2)
    out = [0.0, 0.0, 0.0]
    rx, ry = base[0] - center[0], base[1] - center[1]
    rn = math.hypot(rx, ry)
    outward = (rx / rn, ry / rn, 0.0) if rn > 1e-3 else (math.cos(h1 * 6.283), math.sin(h1 * 6.283), 0.0)
    vd = ext.get("velocity_direction")
    if vd is not None and not has_drift:
        d = vd.get("direction"); sp = float(vd.get("speed", 1.0) or 1.0)
        vu = [float(vd.get("wind", 0.0) or 0.0), float(vd.get("up", 0.0) or 0.0) - float(vd.get("down", 0.0) or 0.0), 0.0]
        if isinstance(d, list) and len(d) == 3:
            vu = [vu[i] + float(d[i]) * sp for i in range(3)]
        side = float(vd.get("side", 0.0) or 0.0)
        vu[0] += side * (2.0 * h1 - 1.0); vu[2] += side * (2.0 * h2 - 1.0)
        v = _u2ue(vu)
        rad = float(vd.get("radial", 0.0) or 0.0) * 100.0
        kd = float((ext.get("drag") or {}).get("strength", 0.0) or 0.0)
        fac = (1.0 - math.exp(-kd * t)) / kd if kd > 1e-4 else t
        for i in range(3):
            out[i] += (v[i] + outward[i] * rad) * fac
    fz = ext.get("force")
    if fz is not None:
        out[2] += 0.5 * float(fz.get("gravity", 0.0) or 0.0) * 100.0 * t * t
    tb = ext.get("turbulence")
    if tb is not None:
        a = float(tb.get("strength", 0.15) or 0.0) * 40.0
        out[0] += a * math.sin(2.3 * t + h1 * 6.283) * 0.6
        out[1] += a * math.sin(1.7 * t + h2 * 6.283)
        out[2] += a * 0.7 * math.sin(2.9 * t + (h1 + h2) * 3.14)
    gs = ext.get("gather_scatter")
    if gs is not None:
        dur = max(float(gs.get("duration", 1.0) or 1.0), 0.05)
        spread = float(gs.get("spread", 0.5) or 0.5) * 100.0
        k = min(max(t / dur, 0.0), 1.0)
        k = 1.0 - (1.0 - k) ** 3
        amt = spread * ((1.0 - k) if str(gs.get("mode", "gather")) == "gather" else k)
        for i in range(3):
            out[i] += outward[i] * amt
    fl = ext.get("flow_along_spline")
    if isinstance(fl, dict) and fl.get("pts_cm"):
        u0, q0 = _project(fl["pts_cm"], base)
        u = u0 + fl["speed_u"] * max(t - fl["start"] - h1 * fl["stagger"], 0.0)
        u = min(u, 1.0) if fl["once"] else u - math.floor(u)
        p = _poly_at(fl["pts_cm"], u)
        for i in range(3):
            out[i] += p[i] - q0[i]
    return out


# ---------------------------------------------------------------------------------------------------------------
def _bez4(c, t):
    u = 1.0 - t
    return tuple(u * u * u * c[0][i] + 3 * u * u * t * c[1][i] + 3 * u * t * t * c[2][i] + t * t * t * c[3][i] for i in range(3))


def _pts_ok(cps):
    return isinstance(cps, list) and len(cps) >= 2 and all(isinstance(c, (list, tuple)) and len(c) == 3 for c in cps)


def _resample(pts, n):
    acc = [0.0]
    for i in range(1, len(pts)):
        acc.append(acc[-1] + _dist(pts[i - 1], pts[i]))
    L = acc[-1]
    out, j = [], 0
    for k in range(n):
        s = L * k / (n - 1)
        while j < len(acc) - 2 and acc[j + 1] < s:
            j += 1
        seg = acc[j + 1] - acc[j] or 1.0
        w = (s - acc[j]) / seg
        out.append(tuple(pts[j][i] + (pts[j + 1][i] - pts[j][i]) * w for i in range(3)))
    return out, L


def flow_spec(element):
    mp = next(((m.get("params") or {}) for m in (element.get("motion") or []) if m.get("technique") == "flow_along_spline"), None)
    if mp is None:
        return None
    cps = next((mp[k] for k in ("control_points", "path", "points") if _pts_ok(mp.get(k))), None)
    bez = False
    if cps is None:
        tp = (((element.get("spawn") or {}).get("topology") or [{}])[0]) or {}
        if tp.get("technique") in ("spline_trajectory", "sequential") and _pts_ok((tp.get("params") or {}).get("control_points")):
            cps = tp["params"]["control_points"]
            bez = len(cps) == 4
    if cps is None:
        return None
    cps = [tuple(float(x) for x in c) for c in cps]
    dense = [_bez4(cps, k / 128.0) for k in range(129)] if bez else catmull_rom(cps, n=128)
    p64, L = _resample(dense, 64)
    p16, _ = _resample(dense, FLOW_K)
    if L < 1e-3:
        return None
    env = (element.get("phase") or {}).get("envelope") or {}
    dur = float(mp.get("duration", 0.0) or 0.0)
    speed_u = 1.0 / dur if dur > 0.05 else max(float(mp.get("speed", 1.0) or 1.0), 0.01) / L
    once = str(mp.get("mode", "")).lower() in ("once", "single", "oneshot", "one_shot", "one-shot")
    return {"pts_cm": [_u2ue(p) for p in p64], "pts16_cm": [_u2ue(p) for p in p16], "L_m": L, "speed_u": speed_u, "once": once,
            "start": float(env.get("start", 0.0) or 0.0) + float(mp.get("delay", 0.0) or 0.0),
            "stagger": float(mp.get("stagger", 0.0) or 0.0),
            "body": float(mp.get("body_length", 0.0) or 0.0), "head": float(mp.get("head_start", 0.0) or 0.0)}


def _project(pts, q, _cache={}):
    key = (id(pts), round(q[0], 2), round(q[1], 2), round(q[2], 2))
    if key in _cache:
        return _cache[key]
    best, bu, bq = 1e30, 0.0, tuple(q)
    n = len(pts) - 1
    for k in range(n):
        a, b = pts[k], pts[k + 1]
        ab = _sub(b, a)
        den = sum(x * x for x in ab) or 1e-6
        h = min(max(sum((q[i] - a[i]) * ab[i] for i in range(3)) / den, 0.0), 1.0)
        p = tuple(a[i] + ab[i] * h for i in range(3))
        d = sum((q[i] - p[i]) ** 2 for i in range(3))
        if d < best:
            best, bu, bq = d, (k + h) / n, p
    _cache[key] = (bu, bq)
    return bu, bq


def flow_fade(ext, t, base, seed):
    fl = ext.get("flow_along_spline")
    if not (isinstance(fl, dict) and fl.get("pts_cm")) or fl["once"]:
        return 1.0
    h1 = math.sin(seed * 12.9898) * 43758.5453; h1 -= math.floor(h1)
    u0, _ = _project(fl["pts_cm"], base)
    u = u0 + fl["speed_u"] * max(t - fl["start"] - h1 * fl["stagger"], 0.0)
    u -= math.floor(u)
    sm = lambda a, b, x: (lambda k: k * k * (3 - 2 * k))(min(max((x - a) / (b - a), 0.0), 1.0))
    return sm(0.0, 0.04, u) * (1.0 - sm(0.96, 1.0, u))


def _poly_at(pts, u):
    n = len(pts) - 1
    s = min(max(u, 0.0), 1.0) * n
    i = min(int(s), n - 1)
    w = s - i
    return tuple(pts[i][j] + (pts[i + 1][j] - pts[i][j]) * w for j in range(3))


# ---------------------------------------------------------------------------------------------------------------
_MESH_COL_OLD = "float3 col = Texture2DSample(LUTTex, LUTTexSampler, float2(lutU, 0.5)).rgb;"
_MESH_SWEEP = """
float swM = P8.x;
float swT = saturate((TreeTime - Start) / max(P8.y, 1e-3));
alpha *= lerp(1.0, 1.0 - smoothstep(swT * 1.04 - 0.04, swT * 1.04, pol.y), step(0.5, swM) * step(swM, 1.5));
alpha *= lerp(1.0, 1.0 - smoothstep(swT * 1.08 - 0.08, swT * 1.08, pol.x), step(1.5, swM) * step(swM, 2.5));
alpha *= lerp(1.0, lerp(1.0, 0.25 + 0.75 * frac(pol.y - TreeTime * P8.y), saturate(P8.z)), step(2.5, swM));
"""


def mesh_hlsl_ax(src):
    if src.count(_MESH_COL_OLD) != 1:
        raise RuntimeError("AGENT_EXT 网格着色器:颜色行对不上")
    out = src.replace(_MESH_COL_OLD, _MESH_SWEEP + _MESH_COL_OLD)
    if AGENT2 and out.count(_MESH_UV_OLD) == 1:
        out = out.replace(_MESH_UV_OLD, "float2 uv = UV * float2(P9.x, P9.y) + float2(P9.z, P10.x); uv.x = lerp(uv.x, 1.0 - uv.x, P10.y);")
    return out


_MESH_UV_OLD = "float2 uv = UV;"
MESH_AX2_INPUTS = ["P9", "P10"] if AGENT2 else []
MESH_AX2_DEFAULTS = {"P9": (1.0, 1.0, 0.0), "P10": (0.0, 0.0, 0.0)}


def mesh_tile_vecs(app):
    if not AGENT2:
        return {}
    tile = off = None
    for t in (app or {}).get("techniques") or []:
        tp = t.get("params") or {}
        if t.get("technique") in ("uv_scroll", "noise_mask"):
            tile = tp.get("tile", tile)
            off = tp.get("offset", off)
    rev = 1.0 if (app or {}).get("_reveal_reverse") else 0.0
    if tile is None and off is None and not rev:
        return {}
    tu, tv = (list(tile) + [1.0, 1.0])[:2] if tile is not None else (1.0, 1.0)
    ou, ov = (list(off) + [0.0, 0.0])[:2] if off is not None else (0.0, 0.0)
    return {"P9": (float(tu), float(tv), float(ou)), "P10": (float(ov), rev, 0.0)}


def mesh_sweep_vec(tp, env):
    tp = tp or {}
    mode = str(tp.get("mode", "")).lower()
    if mode == "off":
        return None
    if float(tp.get("rate", 0.0) or 0.0) != 0.0 or mode in ("rotate", "spin", "sweep_loop"):
        return (3.0, float(tp.get("rate", 1.0) or 1.0), float(tp.get("amount", 0.8) or 0.8))
    if float(tp.get("duration", 0.0) or 0.0) > 0.0:
        return (2.0 if mode == "radial" else 1.0, float(tp["duration"]), 1.0)
    return None


def wants_mesh_ax(appearance):
    if AGENT2 and (mesh_tile_vecs(appearance) or (appearance or {}).get("_reveal_reverse")):
        return True
    return any(t.get("technique") == "polar_sweep" and mesh_sweep_vec(t.get("params"), None)
               for t in ((appearance or {}).get("techniques") or []))


def pivot_fix(unreal, pivot, rot, rel_scale):
    v = unreal.Vector(pivot[0] * rel_scale, pivot[1] * rel_scale, pivot[2] * rel_scale)
    try:
        rv = rot.rotate_vector(v)
    except Exception:
        rv = unreal.MathLibrary.greater_greater_vector_rotator(v, rot)
    return (pivot[0] - rv.x, pivot[1] - rv.y, pivot[2] - rv.z)


def apply_material(unreal, item, mat):
    n = 0
    for a in [item.get("actor")] + list(item.get("extra_actors") or []):
        if a is None:
            continue
        for c in a.get_components_by_class(unreal.StaticMeshComponent):
            for i in range(max(1, c.get_num_materials())):
                c.set_material(i, mat)
                n += 1
    return n


# ---------------------------------------------------------------------------------------------------------------
ASSET_SLOT = os.environ.get("VFX_ASSET_SLOT", "0") == "1"
ASSET_TIME_MPCS = []
ASSET_CURVES = []


CARD_KEY_ORDER = ["Location.X", "Location.Y", "Location.Z", "Rotation.X", "Rotation.Y", "Rotation.Z", "Scale.X", "Scale.Y", "Scale.Z"]


def card_keys_asset(element):
    if not ASSET_SLOT:
        return None
    for a in element.get("assets") or []:
        meta = a.get("meta") or {}
        if a.get("kind") == "point_cache" and meta.get("format") == "card_keys":
            p = meta.get("file") or a.get("ref")
            if not p or not os.path.exists(p):
                return {"error": f"card_keys 资产文件不存在: {p}"}
            d = json.load(open(p, encoding="utf-8"))
            groups = meta.get("groups")
            cards = [c for c in d.get("cards") or [] if not groups or c.get("group") in groups]
            return {"fps": int(d.get("fps", 30)), "n_frames": int(d.get("n_frames", 90)), "cards": cards,
                    "offset_s": float(meta.get("time_offset", 0.0)), "path": p, "error": None,
                    "gen": bool(d.get("gen"))}
    return None


def add_card_keys(unreal, seq, binding, keys, fps, offset_s=0.0):
    tr = binding.add_track(unreal.MovieScene3DTransformTrack)
    sec = tr.add_section()
    shift = int(round(float(offset_s) * fps))
    fmax = max([int(k[0]) for ks in keys.values() for k in ks] + [0]) + shift
    sec.set_range(0, fmax + 2)
    chs = list(sec.get_all_channels())
    byname = {}
    for c in chs:
        n = str(c.get_name())
        byname.setdefault(n.split("_")[0], c)              # 'Location.X_1443' → 'Location.X'
    if not all(n in byname for n in CARD_KEY_ORDER):
        byname = dict(zip(CARD_KEY_ORDER, chs[:9]))
    tu = unreal.MovieSceneTimeUnit.DISPLAY_RATE
    n = 0
    for name, ks in keys.items():
        c = byname.get(str(name).split("_")[0])
        if c is None:
            continue
        for k in ks:
            f, v = int(k[0]) + shift, float(k[-1])
            if f < 0:
                continue
            try:
                c.add_key(unreal.FrameNumber(f), v, 0.0, tu, unreal.MovieSceneKeyInterpolation.LINEAR)
            except TypeError:
                kk = c.add_key(unreal.FrameNumber(f), v, 0.0, tu)
                try:
                    kk.set_interpolation_mode(unreal.RichCurveInterpMode.RCIM_LINEAR)
                except Exception:
                    pass
            n += 1
    return n


def is_slot_ref(a):
    return ASSET_SLOT and isinstance(a, dict) and (str(a.get("ref") or "").startswith("/Game/") or
                                                   (AGENT4 and a.get("kind") == "mesh" and str(a.get("ref") or "").startswith("fx:"))) and \
        a.get("kind") in ("mesh", "material")


def apply_asset_slot(unreal, item, element):
    notes, bad = [], []
    slots = [a for a in (element.get("assets") or []) if is_slot_ref(a)]
    actors = [a for a in [item.get("actor")] + list(item.get("extra_actors") or []) if a is not None]
    comps = [c for a in actors for c in a.get_components_by_class(unreal.StaticMeshComponent)]
    cp = ((element.get("carriers") or [{}])[0].get("params") or {})
    for a in [s for s in slots if s["kind"] == "mesh"][:1]:
        _ref = a["ref"]
        if str(_ref).startswith("fx:"):
            _fx_m = comps[0].get_editor_property("static_mesh") if comps else None
            if _fx_m is not None:
                _fx_e = _fx_m.get_bounds().box_extent
                _fx_s = float(cp.get("scale", 1.0)) * 100.0 / (2.0 * max(_fx_e.x, _fx_e.y, _fx_e.z, 1e-3))
                for _fx_a in actors:
                    _fx_a.set_actor_scale3d(unreal.Vector(_fx_s, _fx_s, _fx_s))
            bad.append(f"资产槽 {a['ref']}:fx: 网格库不在这个包里,用占位网格(最长边 = scale 米)")
            continue
        m = unreal.EditorAssetLibrary.load_asset(_ref)
        if not isinstance(m, unreal.StaticMesh):
            bad.append(f"资产槽 mesh 加载不到 StaticMesh: {_ref}")
            continue
        a = dict(a, ref=_ref)
        if not comps:
            bad.append(f"资产槽 mesh {a['ref']}:这个元素没有可换的网格组件")
            continue
        meta = a.get("meta") or {}
        ext = m.get_bounds().box_extent
        longest = 2.0 * max(ext.x, ext.y, ext.z, 1e-3)
        sc = float(cp.get("scale", 1.0))
        s = sc if meta.get("scale_mode") == "native" else sc * 100.0 / longest
        for c in comps:
            c.set_static_mesh(m)
        for act in actors:
            act.set_actor_scale3d(unreal.Vector(s, s, s))
        notes.append(f"资产槽:网格换成 {a['ref']}(缩放 {s:.3f})")
    for a in [s for s in slots if s["kind"] == "material"][:1]:
        mat = unreal.EditorAssetLibrary.load_asset(a["ref"])
        if not isinstance(mat, unreal.MaterialInterface):
            bad.append(f"资产槽 material 加载不到材质: {a['ref']}")
            continue
        n = apply_material(unreal, item, mat)
        if n == 0:
            bad.append(f"资产槽 material {a['ref']}:这个元素没有可换材质的网格(粒子系统不换)")
            continue
        meta = a.get("meta") or {}
        if meta.get("time_mpc"):
            key = (str(meta["time_mpc"]), str(meta.get("time_param", "T")),
                   float(meta.get("time_offset", 0.0)), float(meta.get("time_rate", 1.0)))
            if key not in ASSET_TIME_MPCS:
                ASSET_TIME_MPCS.append(key)
        for prm, ks in (meta.get("curves") or {}).items():
            ck = (str(meta.get("time_mpc") or meta.get("curve_mpc")), str(prm), [[float(t), float(v)] for t, v in ks])
            if ck[0] != "None" and ck not in ASSET_CURVES:
                ASSET_CURVES.append(ck)
        notes.append(f"资产槽:材质换成 {a['ref']}({n} 个槽)" +
                     (f",时间参数 {meta['time_mpc']}.{meta.get('time_param', 'T')} 跟树时钟" if meta.get("time_mpc") else ""))
    return notes, bad


#      "meta": {"channels": "rgba", "cols": 8, "rows": 4, "fps": 16, "oneshot": false, "gain": 2.7, "opacity": 1.0}}
_PIX_TEX_OLD = "float texA = Texture2DSample(StructTex, StructTexSampler, fbUV).r;"
_PIX_TEX_NEW = """float4 texS = Texture2DSample(StructTex, StructTexSampler, fbUV);
float rgbaOn = step(0.5, P20.z);
float texA = lerp(texS.r, texS.a, rgbaOn);"""
_PIX_COL_OLD = "float3 col = Texture2DSample(LUTTex, LUTTexSampler, float2(lutU, 0.5)).rgb;"
_PIX_COL_NEW = _PIX_COL_OLD + "\ncol = lerp(col, texS.rgb, rgbaOn); pulse = lerp(pulse, 1.0, rgbaOn);"


def points_pix_rgba(pix):
    if not ASSET_SLOT:
        return pix
    for old in (_PIX_TEX_OLD, _PIX_COL_OLD):
        if pix.count(old) != 1:
            raise RuntimeError(f"ASSET_SLOT 卡片彩色图集:像素段对不上 {old[:40]}")
    return pix.replace(_PIX_TEX_OLD, _PIX_TEX_NEW).replace(_PIX_COL_OLD, _PIX_COL_NEW)


def card_rgba_asset(element, repo_root):
    if not ASSET_SLOT:
        return None
    for a in (element.get("assets") or []):
        if not isinstance(a, dict) or a.get("kind") not in ("flipbook", "texture"):
            continue
        meta = a.get("meta") or {}
        if str(meta.get("channels", "")).lower() != "rgba":
            continue
        ref = str(a.get("ref") or "")
        path = ref if os.path.isabs(ref) else os.path.join(repo_root, ref)
        if not os.path.isfile(path):
            continue
        cols, rows = (int(meta.get("cols", 1)), int(meta.get("rows", 1))) if a["kind"] == "flipbook" else (1, 1)
        fps = float(meta.get("fps", 12.0)) if cols * rows > 1 else 0.0
        return {"path": path, "ref": ref, "gain": float(meta.get("gain", 1.0)), "opacity": float(meta.get("opacity", 1.0)),
                "p8": [float(cols), float(rows), -abs(fps) if meta.get("oneshot") else abs(fps)]}
    return None


def add_asset_time_tracks(unreal, seq, n_frames, fps):
    notes, bad = [], []
    tick = seq.get_tick_resolution()
    disp = seq.get_display_rate()
    tpf = (tick.numerator / tick.denominator) / (disp.numerator / disp.denominator)
    for path, param, off, rate in ASSET_TIME_MPCS:
        mpc = unreal.EditorAssetLibrary.load_asset(path)
        if not isinstance(mpc, unreal.MaterialParameterCollection):
            bad.append(f"资产槽时间参数集加载不到: {path}")
            continue
        tr = seq.add_track(unreal.MovieSceneMaterialParameterCollectionTrack)
        tr.set_editor_property("mpc", mpc)
        sec = tr.add_section()
        sec.set_range(0, n_frames)
        sec.add_scalar_parameter_key(param, unreal.FrameNumber(0), off)
        sec.add_scalar_parameter_key(param, unreal.FrameNumber(int(round(n_frames * tpf))), off + rate * n_frames / fps)
        for ch in sec.get_all_channels():
            for k in ch.get_keys():
                k.set_interpolation_mode(unreal.RichCurveInterpMode.RCIM_LINEAR)
        notes.append(f"资产槽:{path}.{param} 打线性时钟(×{rate} + {off})")
    for path, param, ks in ASSET_CURVES:
        mpc = unreal.EditorAssetLibrary.load_asset(path)
        if not isinstance(mpc, unreal.MaterialParameterCollection):
            bad.append(f"资产槽曲线参数集加载不到: {path}")
            continue
        tr = seq.add_track(unreal.MovieSceneMaterialParameterCollectionTrack)
        tr.set_editor_property("mpc", mpc)
        sec = tr.add_section()
        sec.set_range(0, n_frames)
        for t, v in ks:
            sec.add_scalar_parameter_key(param, unreal.FrameNumber(int(round(t * fps * tpf))), v)
        for ch in sec.get_all_channels():
            for k in ch.get_keys():
                k.set_interpolation_mode(unreal.RichCurveInterpMode.RCIM_LINEAR)
        notes.append(f"资产槽:{path}.{param} 按树给的 {len(ks)} 个关键帧打曲线")
    return notes, bad


# ---------------------------------------------------------------------------------------------------------------
OVERLAYS = []
DECAL_HLSL = """
float t = TreeTime;
float env = 0.0;
float a1 = Start + A, a2 = Start + A + C + S, a3 = Start + A + C + S + D;
if (t >= Start && t < a1) env = saturate((t - Start) / max(A, 1e-3));
else if (t >= a1 && t < a2) env = 1.0;
else if (t >= a2 && t < a3) env = saturate(1.0 - (t - a2) / max(D, 1e-3));
float grow = lerp(Expand, 1.0, smoothstep(Start, Start + max(A, 1e-3), t));
float ang = radians(Rot + RotSpeed * max(t - Start, 0.0));
float2 p = (UV - 0.5) / max(grow, 1e-3);
float2 q = float2(p.x * cos(ang) - p.y * sin(ang), p.x * sin(ang) + p.y * cos(ang)) + 0.5;
float inside = step(0.0, q.x) * step(q.x, 1.0) * step(0.0, q.y) * step(q.y, 1.0);
return float4(q.x, q.y, env, inside);
"""


def build_decal_master(unreal, tools, mpc, mat_dir):
    name = "M_VFX_Decal_v1"
    path = f"{mat_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        return unreal.EditorAssetLibrary.load_asset(path)
    mel = unreal.MaterialEditingLibrary
    mat = tools.create_asset(name, mat_dir, unreal.Material, unreal.MaterialFactoryNew())
    mat.set_editor_property("material_domain", unreal.MaterialDomain.MD_DEFERRED_DECAL)
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    uv = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -1400, 0)
    tt = mel.create_material_expression(mat, unreal.MaterialExpressionCollectionParameter, -1400, 150)
    tt.set_editor_property("collection", mpc); tt.set_editor_property("parameter_name", "TreeTime")
    scal = {}
    for i, (nm, dv) in enumerate([("Start", 0.0), ("A", 0.1), ("C", 0.1), ("S", 2.0), ("D", 0.5), ("Rot", 0.0), ("RotSpeed", 0.0),
                                  ("Expand", 1.0), ("Intensity", 2.0), ("Opacity", 1.0)]):
        e = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -1400, 250 + 60 * i)
        e.set_editor_property("parameter_name", nm); e.set_editor_property("default_value", float(dv)); scal[nm] = e
    cu = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -1000, 100)
    cu.set_editor_property("code", DECAL_HLSL)
    cu.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT4)
    ins = []
    for nm in ["UV", "TreeTime", "Start", "A", "C", "S", "D", "Rot", "RotSpeed", "Expand"]:
        ci = unreal.CustomInput(); ci.set_editor_property("input_name", nm); ins.append(ci)
    cu.set_editor_property("inputs", ins)
    mel.connect_material_expressions(uv, "", cu, "UV")
    mel.connect_material_expressions(tt, "", cu, "TreeTime")
    for nm in ["Start", "A", "C", "S", "D", "Rot", "RotSpeed", "Expand"]:
        mel.connect_material_expressions(scal[nm], "", cu, nm)
    m_uv = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -700, 0)
    m_uv.set_editor_property("r", True); m_uv.set_editor_property("g", True); m_uv.set_editor_property("b", False); m_uv.set_editor_property("a", False)
    mel.connect_material_expressions(cu, "", m_uv, "")
    m_env = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -700, 120)
    m_env.set_editor_property("r", False); m_env.set_editor_property("g", False); m_env.set_editor_property("b", True); m_env.set_editor_property("a", False)
    mel.connect_material_expressions(cu, "", m_env, "")
    m_in = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -700, 240)
    m_in.set_editor_property("r", False); m_in.set_editor_property("g", False); m_in.set_editor_property("b", False); m_in.set_editor_property("a", True)
    mel.connect_material_expressions(cu, "", m_in, "")
    tex = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -500, 0)
    tex.set_editor_property("parameter_name", "Mask")
    mel.connect_material_expressions(m_uv, "", tex, "UVs")
    col = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -500, 300)
    col.set_editor_property("parameter_name", "Color"); col.set_editor_property("default_value", unreal.LinearColor(1.0, 0.6, 0.2, 1.0))
    a1 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -300, 60)     # mask.R * env
    mel.connect_material_expressions(tex, "R", a1, "A"); mel.connect_material_expressions(m_env, "", a1, "B")
    a2 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -200, 60)     # * inside
    mel.connect_material_expressions(a1, "", a2, "A"); mel.connect_material_expressions(m_in, "", a2, "B")
    e1 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -100, 200)    # * Color
    mel.connect_material_expressions(a2, "", e1, "A"); mel.connect_material_expressions(col, "", e1, "B")
    e2 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, 0, 200)       # * Intensity
    mel.connect_material_expressions(e1, "", e2, "A"); mel.connect_material_expressions(scal["Intensity"], "", e2, "B")
    mel.connect_material_property(e2, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    o1 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, 0, 400)       # alpha * Opacity
    mel.connect_material_expressions(a2, "", o1, "A"); mel.connect_material_expressions(scal["Opacity"], "", o1, "B")
    mel.connect_material_property(o1, "", unreal.MaterialProperty.MP_OPACITY)
    mel.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset(path)
    return mat
