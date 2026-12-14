# -*- coding: utf-8 -*-
"""VAT 流体。对齐 UE tree_compile_b.place_element 的 VAT 分支与 resolve_asset(ASSET_BANK / fluid: / airblob:);
下面的行号指开发时对照的同功能副本。资产文件在数据根下:

  fluid:<id>   data/tex3b/vat/fluid_bank/fluid_mesh.json(256×128 共享地面网格)+ <id>/field.png(64 帧场图集:R 高度 / G 温度 /
               B,A 流速)+ <id>/meta.json;材质 = UE 母材质 M_VFX_FluidVat(vat_shaders.FLUID 逐行移植),
               实例参数照 place_element 4458–4490 的 MIC(风格 data/kb/fluid_styles.json,树 color / color_to / crust 覆盖)。
               网格在 Godot 里用 PlaneMesh(2.0 × 3.6 m,128 × 256 顶点)重建:顶点与 fluid_mesh.json 同一规则网格,
               UV 在着色器里按 json 的同一公式由顶点位置算出(帧内 1 px 边)。
  airblob:<id> data/tex3b/vat_air/<id>/{mesh.json, pos.png, nrm.png, meta.json};材质 = UE 母材质
               M_VFX_AirBlob / M_VFX_AirBlobLit(vat_shaders.AIR),实例参数照 4491–4530(data/kb/airblob_styles.json)。
               网格按烘焙顶点序写成舞台素材库 GLB(vat_*.glb,只新增),顶点号同 UE 的 128×128 块编码进 UV0。
  goo_vat_local / goo_vat_metaball / official_gooball_vat
               data/tex3b/vat*/goo_mesh.json + goo_vat_pos.png + goo_vat_meta.json;材质 = build_vat_goo_and_prom.py 的
               M_VFX_GooVat 及受光的 metaball 母材质(形变量 → LUT)。

摆放同 UE:actor 在元素位置、yaw = carrier.yaw_deg、缩放 s = max(0.3, scale·100 / 包半径 cm)(geometry_plan.make_plan 的 VAT 分支给出);
空中流体团 / 果冻的单次包络 → spawn 窗口(CARD_ENV_END,地面流体不加);其余运动(非 vat_baked)照 add_transform_keys 由 geo_tick 驱动。
"""
import hashlib
import json
import os
import struct

from . import geometry as G
from . import geometry_xform as X
from . import vat_shaders as VS
from .common import VFX_EDIT, Part, deg, f, hexrgb, ue_same

TEX3B = os.path.join(VFX_EDIT, "data", "tex3b")
FLUID_BANK = os.path.join(TEX3B, "vat", "fluid_bank")
AIR_BANK = os.path.join(TEX3B, "vat_air")
CRACKS_PNG = os.path.join(TEX3B, "vat", "lava_cracks.png")
GOO_LUT_PNG = os.path.join(TEX3B, "luts", "lut_poison.png")      # = UE T_M_VFX_Goo_lut 的源文件(build_tree_instances.py:338)
KB = os.path.join(VFX_EDIT, "data", "kb")
GOO_PACKS = {   # ref → (目录, 受光?)。constants of the UE masters: goo_vat_local is the translucent unlit M_VFX_GooVat,
    # the metaball and official packs use the masked subsurface master (lit, opaque, casts shadows)
    "goo_vat_local": (os.path.join(TEX3B, "vat"), False),
    "goo_vat_metaball": (os.path.join(TEX3B, "vat_metaball"), True),
    "official_gooball_vat": (os.path.join(TEX3B, "vat_official"), True),
}
GOO_LUT_GAIN = {"goo_vat_local": 6.0, "goo_vat_metaball": 1.6, "official_gooball_vat": 1.6}
GOO_RADIUS = {"goo_vat_local": 60.0, "goo_vat_metaball": 60.0, "official_gooball_vat": 85.0}
UE_DEFAULT_MASK_CLIP = 0.3333

# 自发光标定(11-08,按 UE 成片):Godot 的 EMISSION 与 UE Emissive 同为线性 HDR,但两边曝光 / 色调映射 / 辉光不同。
# 标定题与像素均值(画面中心 50% 区域,1.5 s / 2.5 s,UE vs Godot)见 RESID.md §1;系数只乘在最终自发光上,着色逻辑不动。
K_FLUID_EMIT = float(os.environ.get("GODOT_EXEC_K_FLUID_EMIT", "1.0"))
K_AIR_EMIT = float(os.environ.get("GODOT_EXEC_K_AIR_EMIT", "0.85"))   # status_006 / hit_011(岩浆团):1.0 时中心均值 Godot 比 UE 高 ~12%(舞台底子只高 ~5)
K_GOO_EMIT = float(os.environ.get("GODOT_EXEC_K_GOO_EMIT", "1.0"))


def vat_ref(el):
    """UE 4442–4445:mesh 载体 + (assets 里有 vat_bundle 或 motion 有 vat_baked) → VAT 分支;返回包 ref,不是 VAT 返回 None。"""
    if el.topo_car != "mesh":
        return None
    va = [a for a in (el.raw.get("assets") or []) if a.get("kind") == "vat_bundle"]
    if va or "vat_baked" in el.mot:
        return str(va[0].get("ref", "goo_vat_local") if va else "goo_vat_local")
    return None


def _lin(hx):
    """UE lin = (c / 255) ** 2.2(MIC 颜色参数)。"""
    return tuple(c ** 2.2 for c in hexrgb(hx))


def _v(v):
    return "Vector3(%.6f, %.6f, %.6f)" % (float(v[0]), float(v[1]), float(v[2]))


def _set(n, k, val):
    return f"\t{n}mat.set_shader_parameter('{k}', {val})"


# ------------------------------------------------------------------------------------------- 素材库(只新增)
def _stage_png(path, lib_dir, prefix, gray_to_rgb=False):
    """原值进舞台素材库(不做颜色空间转换;ctx.texture 读成 RGBA8)。灰度图展开成 (L, L, L, 255)。"""
    if not os.path.exists(path):
        return None
    data = open(path, "rb").read()
    tid = prefix + hashlib.md5(data).hexdigest()[:14]
    dst = os.path.join(lib_dir, "textures", tid + ".png")
    if not os.path.exists(dst):
        from PIL import Image
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        im = Image.open(path)
        if gray_to_rgb or im.mode in ("L", "I;16", "I"):
            g = im.convert("L")
            im = Image.merge("RGBA", (g, g, g, Image.new("L", g.size, 255)))
        elif im.mode != "RGBA":
            im = im.convert("RGBA")
        im.save(dst + ".tmp.png")
        os.replace(dst + ".tmp.png", dst)
    return tid


def _write_glb(dst, pos, nrm, uv, tris):
    """最小 glTF 2.0 二进制:单网格单图元,POSITION / NORMAL / TEXCOORD_0(float32)+ uint32 索引。"""
    def pack(fmt, rows):
        return b"".join(struct.pack(fmt, *r) for r in rows)
    bp, bn, bu = pack("<3f", pos), pack("<3f", nrm), pack("<2f", uv)
    bi = pack("<3I", tris)
    views, off, blobs = [], 0, []
    for b, tgt in ((bp, 34962), (bn, 34962), (bu, 34962), (bi, 34963)):
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b), "target": tgt})
        pad = (-len(b)) % 4
        blobs.append(b + b"\0" * pad)
        off += len(b) + pad
    mn = [min(p[i] for p in pos) for i in range(3)]
    mx = [max(p[i] for p in pos) for i in range(3)]
    gl = {"asset": {"version": "2.0", "generator": "godot_exec.vat"}, "scene": 0, "scenes": [{"nodes": [0]}],
          "nodes": [{"mesh": 0, "name": "vat"}],
          "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}, "indices": 3}]}],
          "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3", "min": mn, "max": mx},
                        {"bufferView": 1, "componentType": 5126, "count": len(nrm), "type": "VEC3"},
                        {"bufferView": 2, "componentType": 5126, "count": len(uv), "type": "VEC2"},
                        {"bufferView": 3, "componentType": 5125, "count": 3 * len(tris), "type": "SCALAR"}],
          "bufferViews": views, "buffers": [{"byteLength": off}]}
    js = json.dumps(gl).encode("utf-8")
    js += b" " * ((-len(js)) % 4)
    body = b"".join(blobs)
    out = struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(body))
    out += struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(body), 0x004E4942) + body
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    open(dst + ".tmp", "wb").write(out)
    os.replace(dst + ".tmp", dst)


def _stage_vat_mesh(mesh_json, lib_dir):
    """烘焙网格(UE 局部 cm)→ 舞台素材库 GLB。Godot 局部 = (x, z, y) / 100;UV0 = UE 同款顶点号编码
    ((i // 128 + 0.5) / 128, (i % 128 + 0.5) / 128);法线按静止位面积加权(着色器另用法线 VAT / 屏幕导数,这里只占位)。"""
    data = open(mesh_json, "rb").read()
    lid = "vat_" + hashlib.md5(data).hexdigest()[:14]
    dst = os.path.join(lib_dir, "meshes", lid + ".glb")
    if os.path.exists(dst):
        return lid
    d = json.loads(data.decode("utf-8"))
    V = d["vertices"]
    P = [(p[0] / 100.0, p[2] / 100.0, p[1] / 100.0) for p in V]
    N = [[0.0, 0.0, 0.0] for _ in P]
    T = []
    for a, b, c in d["triangles"]:
        pa, pb, pc = P[a], P[b], P[c]
        e1 = [pb[i] - pa[i] for i in range(3)]
        e2 = [pc[i] - pa[i] for i in range(3)]
        cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
        for k in (a, b, c):
            for i in range(3):
                N[k][i] += cr[i]
        T.append((a, b, c))
    NN = []
    for i, nv in enumerate(N):
        l = (nv[0] ** 2 + nv[1] ** 2 + nv[2] ** 2) ** 0.5
        if l < 1e-12:
            p = P[i]
            l = max((p[0] ** 2 + p[1] ** 2 + p[2] ** 2) ** 0.5, 1e-9)
            nv = list(p)
        NN.append((nv[0] / l, nv[1] / l, nv[2] / l))
    UV = [((i // 128 + 0.5) / 128.0, (i % 128 + 0.5) / 128.0) for i in range(len(P))]
    _write_glb(dst, P, NN, UV, T)
    return lid


def _shader_lines(n, code):
    return [f"\tvar {n}s := Shader.new()", f"\t{n}s.code = {json.dumps(code, ensure_ascii=False)}",
            f"\tvar {n}mat := ShaderMaterial.new()", f"\t{n}mat.shader = {n}s"]


def _speed(el):
    return f(el.mot.get("vat_baked") or {}, "speed", 1.0)


# ------------------------------------------------------------------------------------------- 三类包
def _fluid(el, vid):
    d = os.path.join(FLUID_BANK, vid)
    if not os.path.exists(os.path.join(d, "meta.json")) or not os.path.exists(os.path.join(d, "field.png")):
        return None
    meta = json.load(open(os.path.join(d, "meta.json"), encoding="utf-8"))
    n = el.n
    styles = json.load(open(os.path.join(KB, "fluid_styles.json"), encoding="utf-8"))
    sn = str(el.ap.get("style") or "lava_river")
    if sn not in styles or sn.startswith("_"):
        ue_same(el, f"流体风格 {sn} 不在 data/kb/fluid_styles.json,退回 lava_river(UE 同样退回并记降级)")
        sn = "lava_river"
    st = styles[sn]
    sc = st["colors"]
    env = (el.raw.get("phase") or {}).get("envelope") or {}
    start = f(env, "start")
    fid = _stage_png(os.path.join(d, "field.png"), el.lib, "vf_")
    cid = _stage_png(CRACKS_PNG, el.lib, "vc_", gray_to_rgb=True)
    tw, th = meta["tile_px"]
    vals = {"P0": (start, float(meta["duration_s"]) / max(_speed(el), 0.05), float(meta["frames"])),
            "P1": (float(meta["tiles"]), float(meta["h_max_cm"]), float(meta["v_max_cm_s"])),
            "P2": (float(tw), float(th), 6.0 * f(el.ap, "intensity", 1.0)),
            "ST0": (float(st["id"]), 0.6, 0.0), "ST1": (float(st["rough"]), float(st["metal"]), float(st["spec"])),
            "ST2": (0.008, 1.4, float(st["relief"])),
            "MainC": _lin(el.ap.get("color", sc["main"])), "HotC": _lin(el.ap.get("color_to", sc["hot"])),
            "DeepC": _lin(sc["deep"]), "CrustC": _lin(el.ap.get("crust", sc["crust"]))}
    L = [f"\tvar {n}m := PlaneMesh.new()", f"\t{n}m.size = Vector2(2.0, 3.6)",          # SM_FluidVat:200 × 360 cm,128 × 256 顶点
         f"\t{n}m.subdivide_width = 126", f"\t{n}m.subdivide_depth = 254"]
    L += _shader_lines(n, VS.FLUID)
    L += [_set(n, "field", f"ctx.texture('{fid}')"), _set(n, "cracks", f"ctx.texture('{cid}')"),
          _set(n, "start", "%.5f" % start), _set(n, "k_emit", "%.4f" % K_FLUID_EMIT)]
    L += [_set(n, k, _v(v)) for k, v in vals.items()]
    el.rep.setdefault("vat", {})[el.eid] = {"pack": f"fluid:{vid}", "style": sn, "mesh": "PlaneMesh 2.0x3.6 m (= SM_FluidVat)",
                                            "field": os.path.relpath(os.path.join(d, "field.png"), VFX_EDIT).replace("\\", "/")}
    return L, f"{n}m", True


def _air(el, vid):
    d = os.path.join(AIR_BANK, vid)
    need = ("mesh.json", "pos.png", "nrm.png", "meta.json")
    if not all(os.path.exists(os.path.join(d, x)) for x in need):
        return None
    meta = json.load(open(os.path.join(d, "meta.json"), encoding="utf-8"))
    n = el.n
    styles = json.load(open(os.path.join(KB, "airblob_styles.json"), encoding="utf-8"))
    sn = str(el.ap.get("style") or "water")
    if sn not in styles or sn.startswith("_"):
        ue_same(el, f"空中流体风格 {sn} 不在 data/kb/airblob_styles.json,退回 water(UE 同样退回并记降级)")
        sn = "water"
    st = styles[sn]
    c = st["colors"]
    lit = bool(st.get("opaque"))
    nv = float(meta["num_vertices"])
    vals = {"MainC": _lin(el.ap.get("color", c["main"])), "HotC": _lin(el.ap.get("color_to", c["hot"])),
            "DeepC": _lin(c["deep"]), "CrustC": _lin(el.ap.get("crust", c["crust"])),
            "ST0": (float(st["sid"]), float(st["bump"]), float(st["env"])),
            "ST1": (float(st["rough"]), float(st["metal"]), float(st["spec"])),
            "ST2": (float(st["freq"]), float(st["flow"]), float(st["gain"]) * f(el.ap, "intensity", 1.0)),
            "SurfA": (float(st.get("opacity", 1.0)), float(st.get("rim_opacity", 0.0)), float(st.get("emis", 0.0))),
            "SurfC": (float(st.get("rim", 0.0)), float(st.get("fexp", 2.0)), 0.0),
            "OrbP": (f(el.ap, "fill", st.get("fill", 0.1)), float(st.get("wave", 1.0)), 0.0),
            "P0": ((1.0 / 3.0) * max(_speed(el), 0.05), float(meta["num_frames"]), 1.0),
            "Meta0": meta["offset_min"], "Meta1": meta["offset_span"], "Meta3": (nv, nv, 1.0)}
    mid = _stage_vat_mesh(os.path.join(d, "mesh.json"), el.lib)
    pid = _stage_png(os.path.join(d, "pos.png"), el.lib, "vp_")
    nid = _stage_png(os.path.join(d, "nrm.png"), el.lib, "vn_")
    cid = _stage_png(CRACKS_PNG, el.lib, "vc_", gray_to_rgb=True)
    L = _shader_lines(n, VS.air_shader(lit))
    L += [_set(n, "vat_pos", f"ctx.texture('{pid}')"), _set(n, "vat_nrm", f"ctx.texture('{nid}')"),
          _set(n, "cracks", f"ctx.texture('{cid}')"), _set(n, "k_emit", "%.4f" % K_AIR_EMIT)]
    L += [_set(n, k, _v(v)) for k, v in vals.items()]
    el.rep.setdefault("vat", {})[el.eid] = {"pack": f"airblob:{vid}", "style": sn, "lit": lit, "mesh": mid}
    return L, f"ctx.mesh('{mid}')", lit


def _goo(el, ref):
    d, lit = GOO_PACKS[ref]
    need = ("goo_mesh.json", "goo_vat_pos.png", "goo_vat_meta.json")
    if not all(os.path.exists(os.path.join(d, x)) for x in need):
        return None
    meta = json.load(open(os.path.join(d, "goo_vat_meta.json"), encoding="utf-8"))
    n = el.n
    nv = float(meta["num_vertices"])
    mid = _stage_vat_mesh(os.path.join(d, "goo_mesh.json"), el.lib)
    pid = _stage_png(os.path.join(d, "goo_vat_pos.png"), el.lib, "vp_")
    lid = _stage_png(GOO_LUT_PNG, el.lib, "vl_")
    L = _shader_lines(n, VS.goo_shader(lit))
    vals = {"P0": (float(meta.get("play_rate", 0.5)), float(meta["num_frames"]), 1.0), "Meta0": meta["offset_min"],
            "Meta1": meta["offset_span"], "Meta3": (nv, float(meta.get("cols_per_row", nv)), float(meta.get("rows_per_frame", 1)))}
    L += [_set(n, "vat_pos", f"ctx.texture('{pid}')"), _set(n, "has_nrm", "false"), _set(n, "lut_tex", f"ctx.texture('{lid}')"),
          _set(n, "radius_cm", "%.4f" % float(meta.get("radius", 60.0))), _set(n, "k_emit", "%.4f" % K_GOO_EMIT),
          _set(n, "lut_gain", "%.4f" % GOO_LUT_GAIN[ref]), _set(n, "opacity", "1.0" if lit else "0.82")]
    L += [_set(n, k, _v(v)) for k, v in vals.items()]
    # LUT:UE 的 T_M_VFX_Goo_lut 由 luts/lut_poison.png 导入,这里用同一张。
    deg(el, f"VAT 包 {ref}:顶点动画按 UE 同一烘焙播放,材质按 UE 母材质的常量移植"
            + (";受光部分用 Godot 自己的光照(UE 的天光 / 次表面透射没有逐项对齐)" if lit else "")
            + ";UE 材质读引擎实时时钟,循环相位不能逐帧复现"
            + (";位置 VAT 用 8 位 PNG(UE 用 EXR 原件),精度约 2 cm" if ref == "official_gooball_vat" else ""))
    el.rep.setdefault("vat", {})[el.eid] = {"pack": ref, "lit": lit, "mesh": mid}
    return L, f"ctx.mesh('{mid}')", lit


# ------------------------------------------------------------------------------------------- 入口
def build(el, plan):
    """core 在 mesh 载体元素且 vat_ref(el) 非空时调用。plan = geometry_plan.make_plan(el)(VAT 分支给出 loc / yaw / 缩放 / 运动 / 窗口)。
    返回 Part(lines, entry);做不出(包不在库里)时返回 None,由 core 退回 geometry 的静态代理并记降级。"""
    ref = getattr(plan, "vat_ref", None)
    if not plan.inst or not ref:
        return None
    if ref.startswith("fluid:"):
        got = _fluid(el, ref.split(":", 1)[1])
    elif ref.startswith("airblob:"):
        got = _air(el, ref.split(":", 1)[1])
    elif ref in GOO_PACKS:
        got = _goo(el, ref)
    else:
        got = None
    if got is None:
        return None
    L, mesh_expr, opaque = got
    n = el.n
    i0 = plan.inst[0]
    L += [f"\tvar {n} := MeshInstance3D.new()", f"\t{n}.mesh = {mesh_expr}",
          f"\t{n}.basis = {X.gd_basis(i0['rot'], i0['scl'])}", f"\t{n}.position = {_v(X.ue2g(i0['loc']))}",
          f"\t{n}.extra_cull_margin = 4.0", f"\t{n}.material_override = {n}mat"]
    if not opaque:
        L.append(f"\t{n}.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF")       # UE 半透明不投影
    L.append(f"\tctx.root.add_child({n})")
    if i0["mot"] or i0["win"]:
        G._runtime(el)
        dv = f"{n}gd"
        L += [f"\tvar {dv} := " + G._data(plan, f"[{n}]") + ", 'anim': true, 'drop_mat': false}"]
        G._register_tick(el, dv)
    el.rep.setdefault("geometry", []).append(f"{el.eid}: vat-mesh({ref})")
    from .common import env_fields
    return Part(L, f"{{'node': {n}, 'type': 'mesh', 'mats': [{n}mat], {env_fields(el)}}}")
