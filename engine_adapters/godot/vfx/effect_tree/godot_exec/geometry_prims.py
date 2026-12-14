# -*- coding: utf-8 -*-
"""geometry 辅助:网格图元(UE 同尺寸 / 同 UV 的程序化网格)与外部网格引用(fbx: / mesh: / 生成道具)解析。

图元一律先在 UE 局部 cm 里按 UE 的生成函数造(尺寸、轴心、UV 与 UE 一致),再换到 Godot 局部米(M/100,交换 y/z),
写成 GDScript 函数 geo_m_<名>() -> ArrayMesh(同一棵树里同一图元只写一份)。

对齐对象:
  sphere / cylinder / cone / cube / plane = /Engine/BasicShapes/*(100 cm 见方,轴心在包围盒中心;圆柱 / 圆锥沿 UE Z)
  arc        = tree_compile_agent.make_arc_mesh(半径 120、宽 42、-95°..95°、YZ 平面法线 +X,宽度向尖端收成 0)
  star       = tcp.make_star_mesh(5 角,外 50 内 20,YZ 平面)
  funnel     = tcp.make_funnel_mesh(高 100 顶半径 50,r = 50(0.12 + 0.88 h^1.7),twist 螺旋 UV)
  torus/hoop = tcp.make_torus_mesh(大半径 50,管半径 12 / 4,XY 平面)
  facing_quad= tcp.make_facing_quad_mesh(100 cm,YZ 平面法线 +X)
UV 约定:
  arc         U 沿弧长(0 = -95° 根部,1 = +95° 尖端),V 跨宽度(0 内缘,1 外缘)
  funnel      U 绕轴一圈 + twist·h,V 顶 0 底 1;torus / hoop U 绕大圆,V 绕管截面(外赤道 0 / 顶 0.25 / 内 0.5 / 底 0.75)
  sphere / cylinder / cone / cube 同 UE BasicShapes(见 _lon / _CUBE_UV 的说明)
  plane       U 沿 UE +X、V 沿 UE +Y(平放时 U 朝镜头,V 朝画面左;11-08 按 motion_005 竖直圆盘的贴图左右对拍定);facing_quad U 沿 UE +Y(画面左)、V 向下
  star        平面映射(与 tcp 同)
"""
import hashlib
import json
import math
import os
import re
import struct

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VFX_EDIT_ENV = os.environ.get("VFX_EDIT_ROOT")


def _repo_paths():
    """(data root, stage library folder)."""
    from .common import LIBRARY, VFX_EDIT
    return VFX_EDIT, LIBRARY


# ======================================================================= 图元生成(UE 局部 cm)
# UV layout of /Engine/BasicShapes (read from the exported meshes): around the axis, U starts at -Y and runs clockwise
# seen from +Z, i.e. U = frac((-90deg - longitude) / 360deg); V runs from the top (0) down. End caps map
# U = 0.5 + y / diameter, V = 0.5 - x / diameter. Effects that map textures in polar UV (polar_sweep) put the pole at
# UV (0.5, 0.5), so a different layout shows a different part of the pattern to the camera.
def _lon(j, segs, half=0.0):
    return -0.5 * math.pi - 2.0 * math.pi * (j + half) / segs


def _sphere(segs=32, rings=16, r=50.0):
    V, T = [], []
    for i in range(rings + 1):
        ph = math.pi * i / rings
        for j in range(segs + 1):
            th = _lon(j, segs)
            n = (math.sin(ph) * math.cos(th), math.sin(ph) * math.sin(th), math.cos(ph))
            V.append(((n[0] * r, n[1] * r, n[2] * r), n, (j / segs, i / rings)))
    for i in range(rings):
        for j in range(segs):
            a, b = i * (segs + 1) + j, i * (segs + 1) + j + 1
            c, d = a + segs + 1, b + segs + 1
            if i > 0:
                T.append((a, b, c))
            if i < rings - 1:
                T.append((b, d, c))
    return V, T


def _disc_cap(V, T, z, r, nz, segs):
    c0 = len(V)
    V.append(((0.0, 0.0, z), (0.0, 0.0, nz), (0.5, 0.5)))
    for j in range(segs + 1):
        th = 2.0 * math.pi * j / segs
        x, y = r * math.cos(th), r * math.sin(th)
        V.append(((x, y, z), (0.0, 0.0, nz), (0.5 + 0.5 * y / r, 0.5 - 0.5 * x / r)))
    for j in range(segs):
        T.append((c0, c0 + 1 + j, c0 + 2 + j))


def _cylinder(caps=True, segs=32, r=50.0, h=100.0):
    V, T = [], []
    for zi, (z, v) in enumerate(((h / 2, 0.0), (-h / 2, 1.0))):
        for j in range(segs + 1):
            th = _lon(j, segs)
            V.append(((r * math.cos(th), r * math.sin(th), z), (math.cos(th), math.sin(th), 0.0), (j / segs, v)))
    for j in range(segs):
        a, b, c, d = j, j + 1, segs + 1 + j, segs + 2 + j
        T += [(a, b, c), (b, d, c)]
    if caps:
        _disc_cap(V, T, h / 2, r, 1.0, segs)
        _disc_cap(V, T, -h / 2, r, -1.0, segs)
    return V, T


def _cone(caps=True, segs=32, r=50.0, h=100.0):
    """UE BasicShapes cone: 24 segments with U shifted by one segment (-1/24), rings at 0.2 steps from the tip with
    V = 1.1 t - 0.1 (t = distance from the tip / height), the tip itself V = 0."""
    V, T = [], []
    k = math.sqrt(h * h + r * r)
    rows = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
    for ti, t in enumerate(rows):
        half = 0.5 if ti == 0 else 0.0                          # 尖(每段一份,UV 才能连续)
        v = 0.0 if ti == 0 else 1.1 * t - 0.1
        for j in range(segs + 1):
            th = _lon(j, segs, half)
            V.append(((r * t * math.cos(th), r * t * math.sin(th), h / 2 - h * t),
                      (h * math.cos(th) / k, h * math.sin(th) / k, r / k), ((j + half) / segs - 1.0 / 24.0, v)))
    for ti in range(len(rows) - 1):
        for j in range(segs):
            a = ti * (segs + 1) + j
            b, c = a + 1, a + segs + 1
            d = c + 1
            if ti == 0:
                T.append((a, d, c))
            else:
                T += [(a, b, c), (b, d, c)]
    if caps:
        _disc_cap(V, T, -h / 2, r, -1.0, segs)
    return V, T


# per face of /Engine/BasicShapes/Cube: (axis, sign) -> UV from the position (s = half size); U runs left to right
# seen from outside, V from the top down; the caps follow the UE asset
_CUBE_UV = {
    (0, 1.0): lambda p, s: ((s - p[1]) / (2 * s), (s - p[2]) / (2 * s)),
    (0, -1.0): lambda p, s: ((p[1] + s) / (2 * s), (s - p[2]) / (2 * s)),
    (1, 1.0): lambda p, s: ((p[0] + s) / (2 * s), (s - p[2]) / (2 * s)),
    (1, -1.0): lambda p, s: ((s - p[0]) / (2 * s), (s - p[2]) / (2 * s)),
    (2, 1.0): lambda p, s: ((p[0] + s) / (2 * s), (p[1] + s) / (2 * s)),
    (2, -1.0): lambda p, s: ((s - p[0]) / (2 * s), (p[1] + s) / (2 * s)),
}


def _cube(s=50.0):
    V, T = [], []
    for ax in range(3):
        for sg in (1.0, -1.0):
            n = [0.0, 0.0, 0.0]
            n[ax] = sg
            u_ax, v_ax = [(1, 2), (0, 2), (0, 1)][ax]
            base = len(V)
            for (a, b) in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                p = [0.0, 0.0, 0.0]
                p[ax] = sg * s
                p[u_ax] = a * s
                p[v_ax] = b * s
                V.append((tuple(p), tuple(n), _CUBE_UV[(ax, sg)](p, s)))
            T += [(base, base + 1, base + 2), (base, base + 2, base + 3)]
    return V, T


def _plane(s=50.0):
    V = [((x, y, 0.0), (0.0, 0.0, 1.0), ((x + s) / (2 * s), (y + s) / (2 * s))) for (x, y) in ((-s, -s), (s, -s), (s, s), (-s, s))]
    return V, [(0, 1, 2), (0, 2, 3)]


def _facing_quad(size=100.0):
    h = size * 0.5
    pts = ((-h, -h), (h, -h), (h, h), (-h, h))
    uvs = ((0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0))
    V = [((0.0, y, z), (1.0, 0.0, 0.0), uv) for (y, z), uv in zip(pts, uvs)]
    return V, [(0, 2, 1), (0, 3, 2)]


def _arc(radius=120.0, width=42.0, a0_deg=-95.0, a1_deg=95.0, segs=72):
    V, T = [], []
    a0, a1 = math.radians(a0_deg), math.radians(a1_deg)
    for i in range(segs + 1):
        u = i / segs
        ang = a0 + (a1 - a0) * u
        half = 0.5 * width * pow(max(1.0 - u, 0.0), 0.45)
        for vv, r in ((0.0, radius - half), (1.0, radius + half)):
            V.append(((0.0, r * math.cos(ang), r * math.sin(ang)), (1.0, 0.0, 0.0), (u, vv)))
    for i in range(segs):
        T += [(2 * i, 2 * i + 1, 2 * i + 3), (2 * i, 2 * i + 3, 2 * i + 2)]
    return V, T


def _star(points=5, r_out=50.0, r_in=20.0):
    V = [((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.5, 0.5))]
    for k in range(points * 2):
        ang = math.pi / 2 + k * math.pi / points
        rr = r_out if k % 2 == 0 else r_in
        V.append(((0.0, math.cos(ang) * rr, math.sin(ang) * rr), (1.0, 0.0, 0.0),
                  (0.5 + 0.5 * math.cos(ang) * rr / r_out, 0.5 - 0.5 * math.sin(ang) * rr / r_out)))
    n = points * 2
    return V, [(0, 1 + k, 1 + (k + 1) % n) for k in range(n)]


def _funnel(twist=0.0, segs=40, rows=24, profile_pow=1.7, r_bottom_frac=0.12):
    V, T = [], []
    for i in range(rows + 1):
        h = i / rows
        r = 50.0 * (r_bottom_frac + (1.0 - r_bottom_frac) * (h ** profile_pow))
        drdz = 50.0 * (1.0 - r_bottom_frac) * profile_pow * (h ** (profile_pow - 1.0) if h > 0 else 0.0) / 100.0
        for j in range(segs + 1):
            a = 2.0 * math.pi * j / segs
            nl = math.sqrt(1.0 + drdz * drdz)
            V.append(((math.cos(a) * r, math.sin(a) * r, (h - 0.5) * 100.0),
                      (math.cos(a) / nl, math.sin(a) / nl, -drdz / nl), (j / segs + twist * h, 1.0 - h)))
    for i in range(rows):
        for j in range(segs):
            v00, v01 = i * (segs + 1) + j, i * (segs + 1) + j + 1
            v10, v11 = v00 + segs + 1, v01 + segs + 1
            T += [(v00, v01, v11), (v00, v11, v10)]
    return V, T


def _torus(major=50.0, minor=12.0, segs=48, sides=12):
    V, T = [], []
    for j in range(segs + 1):
        a = 2.0 * math.pi * j / segs
        ca, sa = math.cos(a), math.sin(a)
        for k in range(sides + 1):
            b = 2.0 * math.pi * k / sides
            rr = major + minor * math.cos(b)
            V.append(((ca * rr, sa * rr, minor * math.sin(b)), (ca * math.cos(b), sa * math.cos(b), math.sin(b)), (j / segs, k / sides)))
    for j in range(segs):
        for k in range(sides):
            v00, v01 = j * (sides + 1) + k, j * (sides + 1) + k + 1
            v10, v11 = v00 + sides + 1, v01 + sides + 1
            T += [(v00, v10, v11), (v00, v11, v01)]
    return V, T


def _fluid_sheet(k=0.6):
    """VAT 流体包的静态代理:UE SM_FluidVat 的场范围 200(UE X)× 360(UE Y)cm;流体只铺开场的一部分,
    按 fluid_021 / figure_053 的 UE 成片取场范围的 0.6 倍,贴地薄片(抬 2 cm 免得与地面 z-fighting)。"""
    hx, hy = 100.0 * k, 180.0 * k
    V = [((x, y, 2.0), (0.0, 0.0, 1.0), ((x + hx) / (2 * hx), (y + hy) / (2 * hy))) for (x, y) in
         ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))]
    return V, [(0, 1, 2), (0, 2, 3)]


GENERATORS = {
    "sphere": lambda **k: _sphere(),
    "cylinder": lambda caps=True, **k: _cylinder(caps=caps),
    "cone": lambda caps=True, **k: _cone(caps=caps),
    "cube": lambda **k: _cube(),
    "plane": lambda **k: _plane(),
    "facing_quad": lambda **k: _facing_quad(),
    "arc": lambda **k: _arc(),
    "star": lambda **k: _star(),
    "funnel": lambda twist=0.0, **k: _funnel(twist=twist),
    "torus": lambda **k: _torus(),
    "hoop": lambda **k: _torus(minor=4.0, sides=8),
    "fluid_sheet": lambda **k: _fluid_sheet(),
}


def to_godot(V, T):
    """UE 局部 cm → Godot 局部 m(交换 y/z),并把三角形绕序统一成 Godot 正面(顺时针,法线朝外)。"""
    P = [(p[0] / 100.0, p[2] / 100.0, p[1] / 100.0) for p, _, _ in V]
    N = [(n[0], n[2], n[1]) for _, n, _ in V]
    UV = [uv for _, _, uv in V]
    out = []
    for a, b, c in T:
        pa, pb, pc = P[a], P[b], P[c]
        e1 = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
        e2 = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
        cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
        nn = tuple(N[a][i] + N[b][i] + N[c][i] for i in range(3))
        if cr[0] * nn[0] + cr[1] * nn[1] + cr[2] * nn[2] > 0:          # 逆时针 → 翻成顺时针
            b, c = c, b
        out.append((a, b, c))
    return P, N, UV, out


def _fmt(x):
    s = "%.4f" % x
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def prim_func(kind, **kw):
    """返回 (函数名, GDScript 源码)。函数无参,返回 ArrayMesh。"""
    key = kind + json.dumps(kw, sort_keys=True)
    name = f"geo_m_{kind}_{hashlib.md5(key.encode()).hexdigest()[:6]}"
    V, T = GENERATORS[kind](**kw)
    P, N, UV, TT = to_godot(V, T)
    flat = lambda rows: ", ".join(_fmt(x) for r in rows for x in r)
    src = (f"func {name}() -> ArrayMesh:\n"
           f"\tvar p := PackedFloat32Array([{flat(P)}])\n"
           f"\tvar nn := PackedFloat32Array([{flat(N)}])\n"
           f"\tvar uv := PackedFloat32Array([{flat(UV)}])\n"
           f"\tvar ix := PackedInt32Array([{', '.join(str(i) for t in TT for i in t)}])\n"
           f"\treturn geo_build(p, nn, uv, ix)\n")
    return name, src


def prim_bounds_ue(kind, **kw):
    V, _ = GENERATORS[kind](**kw)
    return [p for p, _, _ in V]


GEO_BUILD = '''func geo_build(p: PackedFloat32Array, nn: PackedFloat32Array, uv: PackedFloat32Array, ix: PackedInt32Array) -> ArrayMesh:
	var n := p.size() / 3
	var vv := PackedVector3Array()
	var vn := PackedVector3Array()
	var vt := PackedVector2Array()
	vv.resize(n)
	vn.resize(n)
	vt.resize(n)
	for i in n:
		vv[i] = Vector3(p[3 * i], p[3 * i + 1], p[3 * i + 2])
		vn[i] = Vector3(nn[3 * i], nn[3 * i + 1], nn[3 * i + 2])
		vt[i] = Vector2(uv[2 * i], uv[2 * i + 1])
	var arr := []
	arr.resize(Mesh.ARRAY_MAX)
	arr[Mesh.ARRAY_VERTEX] = vv
	arr[Mesh.ARRAY_NORMAL] = vn
	arr[Mesh.ARRAY_TEX_UV] = vt
	arr[Mesh.ARRAY_INDEX] = ix
	var am := ArrayMesh.new()
	am.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arr)
	return am
'''


# ======================================================================= 外部网格
_MESHBANK = None


def meshbank():
    """data/kb/mesh_bank.json 按类分组、类内按编号自然序(与 UE _meshbank 同)。"""
    global _MESHBANK
    if _MESHBANK is None:
        vfx, _ = _repo_paths()
        by = {}
        p = os.path.join(vfx, "data", "kb", "mesh_bank.json")
        if os.path.exists(p):
            for e in json.load(open(p, encoding="utf-8")).get("entries", []):
                by.setdefault(e["cls"], []).append(e)
            for v in by.values():
                v.sort(key=lambda x: int(x["id"].rsplit("_", 1)[1]))
        _MESHBANK = by
    return _MESHBANK


def resolve_mesh_ref(ref, seed_key):
    """`mesh:<类>{属性}[#序号]` → 仓库相对文件路径(与 UE resolve_mesh_ref 同);解不出返回 (None, 原因)。"""
    body = ref[5:]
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
    rows = meshbank().get(cls) or []
    if not rows:
        return None, f"网格库里没有类 {cls}"
    if idx_s.strip().isdigit():
        e = rows[int(idx_s) % len(rows)]
    else:
        pool = [r for r in rows if not r.get("pin_only") and r.get("license") != "tutorial"]
        if attrs:
            pool = [r for r in pool if all((r.get("attrs") or {}).get(k) == v for k, v in attrs.items())] or pool
        if not pool:
            return None, f"网格类 {cls} 没有可哈希取的条目(全是 pin_only)"
        e = pool[int(hashlib.md5(f"{seed_key}|{cls}".encode("utf-8")).hexdigest(), 16) % len(pool)]
    rel = e["file"] if e["file"].startswith("data/") else os.path.join("data", "tex3b", e["file"]).replace("\\", "/")
    return rel, None


GEN_PREFIX = "data/assets/gen_mesh/"


def lib_id_for(rel):
    """仓库相对网格路径 → 舞台素材库 id。生成道具(data/assets/gen_mesh/<ref>/model.glb)用库里原有 id;
    其余(FBX 等)用本模块转换出的 gx_ 前缀文件(tools/gx_convert_meshes.py 产出)。"""
    rel = rel.replace("\\", "/")
    if rel.startswith(GEN_PREFIX):
        return rel[len(GEN_PREFIX):].split("/")[0]
    stem = os.path.splitext(os.path.basename(rel))[0]
    parent = os.path.basename(os.path.dirname(rel))
    if parent == "meshes":                                   # tutorial_packs/<包>/meshes/<名>.fbx
        parent = os.path.basename(os.path.dirname(os.path.dirname(rel)))
        key = f"{parent}_{stem}"
    elif re.fullmatch(r"[a-z_]+_\d+", stem):                 # bank_mesh/<类>/<类>_NN.fbx
        key = stem
    else:
        key = f"{parent}_{stem}"
    return "gx_" + re.sub(r"[^A-Za-z0-9_]", "_", key).lower()


_BOUNDS = {}


def glb_bounds(lib_id):
    """读库里 <id>.glb 第一个带网格节点的网格(ctx.mesh 取的就是它)所有图元 POSITION 的 min/max(Godot 局部米)。
    返回 (lo, hi) 或 None(文件不在)。只解析 glTF JSON 块,不依赖第三方库。"""
    if lib_id in _BOUNDS:
        return _BOUNDS[lib_id]
    _, lib = _repo_paths()
    out = None
    p = os.path.join(lib or "", "meshes", lib_id + ".glb")
    if lib and os.path.exists(p):
        data = open(p, "rb").read()
        ln = struct.unpack_from("<I", data, 12)[0]
        js = json.loads(data[20:20 + ln].decode("utf-8"))
        mi = None
        def walk(ni):
            nd = js["nodes"][ni]
            if "mesh" in nd:
                return nd["mesh"]
            for c in nd.get("children", []):
                r = walk(c)
                if r is not None:
                    return r
            return None
        for root in (js.get("scenes") or [{}])[js.get("scene", 0)].get("nodes", []):
            mi = walk(root)
            if mi is not None:
                break
        if mi is None and js.get("meshes"):
            mi = 0
        lo, hi = [1e9] * 3, [-1e9] * 3
        for prim in js["meshes"][mi]["primitives"]:
            acc = js["accessors"][prim["attributes"]["POSITION"]]
            for i in range(3):
                lo[i] = min(lo[i], acc["min"][i])
                hi[i] = max(hi[i], acc["max"][i])
        out = (lo, hi)
    _BOUNDS[lib_id] = out
    return out


def lib_bounds_ue(lib_id):
    """库网格包围盒的 8 个角,换到 UE 局部 cm(UE = (x, z, y)_godot × 100;FBX / GLB 导入 UE 时就是这个轴向)。"""
    b = glb_bounds(lib_id)
    if b is None:
        return None
    lo, hi = b
    return [(x * 100.0, z * 100.0, y * 100.0) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
