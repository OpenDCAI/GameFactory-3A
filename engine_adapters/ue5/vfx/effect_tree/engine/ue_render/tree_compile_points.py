# -*- coding: utf-8 -*-
"""tree_compile_points.py —— B 档编译器的采样形态零件(A6 原型)。

三样东西:
  1. 资产读取:Unity .vf 标量场(SDF)与 .pcache 点缓存 → 点坐标
  2. 点云网格:每个点一个退化四边形(4 顶点同位),材质里按相机展开成圆点;
     UV1 存 (点序号归一, 高度归一) 给材质做逐点延迟与按高度上色
  3. 贝塞尔条带网格:能量流用

不含 main(),被 tree_compile_b.py import。只依赖 unreal + 标准库。
"""

import math
import random
import struct

import unreal


# ---------------------------------------------------------------------------
# 资产读取
# ---------------------------------------------------------------------------
def load_vf_scalar(path):
    """Unity VectorField .vf:VF_F + 3x uint16 尺寸 + float32 体素(x 最快)。"""
    with open(path, "rb") as f:
        magic = f.read(4)
        if magic != b"VF_F":
            raise RuntimeError(f"not a scalar .vf (magic={magic!r}): {path}")
        nx, ny, nz = struct.unpack("<HHH", f.read(6))
        data = f.read(nx * ny * nz * 4)
    vals = struct.unpack(f"<{nx * ny * nz}f", data)
    return nx, ny, nz, vals


def sdf_surface_points(path, box_size=4.0, shell=0.06, max_points=24000, seed=7):
    """取 |sdf| < shell 的体素中心当表面点,坐标落在以原点为中心、边长 box_size 的盒里。
    返回 ([(x, y, z), ...] 米、Unity 局部 Y-up, (nx, ny, nz, 总表面点数))。"""
    nx, ny, nz, vals = load_vf_scalar(path)
    pts = []
    for k in range(nz):
        for j in range(ny):
            base = (k * ny + j) * nx
            for i in range(nx):
                if abs(vals[base + i]) < shell:
                    pts.append(((i + 0.5) / nx - 0.5, (j + 0.5) / ny - 0.5, (k + 0.5) / nz - 0.5))
    total = len(pts)
    rnd = random.Random(seed)
    if len(pts) > max_points:
        pts = rnd.sample(pts, max_points)
    return [(x * box_size, y * box_size, z * box_size) for x, y, z in pts], (nx, ny, nz, total)


def load_pcache(path, max_points=20000, seed=7):
    """Unity .pcache ascii:header 到 end_header,之后每行是各 property 的值。"""
    pts = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        props = []
        for line in f:
            s = line.strip()
            if s.startswith("property"):
                props.append(s.split()[-1])
            if s == "end_header":
                break
        ix = props.index("position.x") if "position.x" in props else 0
        for line in f:
            parts = line.split()
            if len(parts) < ix + 3:
                continue
            try:
                pts.append((float(parts[ix]), float(parts[ix + 1]), float(parts[ix + 2])))
            except ValueError:
                continue
    rnd = random.Random(seed)
    if len(pts) > max_points:
        pts = rnd.sample(pts, max_points)
    return pts


def unity_to_ue_cm(p, scale_cm=100.0):
    """Unity (x 右, y 上, z 前) → UE (x 前, y 右, z 上)。取 UE.x = -Unity.z,
    让 Unity 的 -Z 方向朝 UE 的 +X,正对 front 相机。"""
    x, y, z = p
    return unreal.Vector(-z * scale_cm, x * scale_cm, y * scale_cm)


def rotate_y_deg(p, deg):
    a = math.radians(deg)
    x, y, z = p
    return (x * math.cos(a) + z * math.sin(a), y, -x * math.sin(a) + z * math.cos(a))


# ---------------------------------------------------------------------------
# 点云网格
# ---------------------------------------------------------------------------
def make_point_cloud_mesh(tools, mesh_dir, name, points_cm, heights_norm=None):
    """每点 4 个顶点同位,UV0 = 角(0/1),UV1 = (index/N, height)。材质里展开成圆点。"""
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    if mesh is None:
        raise RuntimeError(f"cannot create StaticMesh {path}")
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    n = len(points_cm)
    corners = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    for idx, p in enumerate(points_cm):
        h = heights_norm[idx] if heights_norm is not None else 0.5
        vids = []
        for _ in corners:
            vid = desc.create_vertex()
            desc.set_vertex_position(vid, p)
            vids.append(vid)
        insts = []
        for vid, (u, v) in zip(vids, corners):
            vi = desc.create_vertex_instance(vid)
            desc.set_vertex_instance_uv(vi, unreal.Vector2D(u, v), 0)
            insts.append(vi)
        desc.create_triangle(pg, [insts[0], insts[1], insts[2]])
        desc.create_triangle(pg, [insts[0], insts[2], insts[3]])
    desc.set_polygon_group_material_slot_name(pg, "Slot0")
    mesh.build_from_static_mesh_descriptions([desc], False)
    mesh.set_editor_property("static_materials", [unreal.StaticMaterial()])
    unreal.EditorAssetLibrary.save_asset(path)
    return mesh, n


# ---------------------------------------------------------------------------
# 贝塞尔条带
# ---------------------------------------------------------------------------
def cubic_bezier(p0, p1, p2, p3, t):
    u = 1.0 - t
    return tuple(u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d
                 for a, b, c, d in zip(p0, p1, p2, p3))


def _jag_polyline(pts, jag, seed=0, depth=4):
    """折线抖动:每段做中点位移细分(深度 depth),幅度 = jag × 段长,逐级乘 0.55;在垂直视线 +X 的
    YZ 平面内抖(off 沿段的法向,off2 沿竖直 z)。调用方给的 pts 要是粗采样(约 8 段),否则幅度按短段长算会只剩毫米级。"""
    if jag <= 0:
        return list(pts)
    rnd = random.Random(seed)
    out = [tuple(pts[0])]
    for a, b in zip(pts, pts[1:]):
        def sub(p0, p1, level, amp):
            if level == 0:
                return [p0]
            mid = [(p0[i] + p1[i]) * 0.5 for i in range(3)]
            d = [p1[i] - p0[i] for i in range(3)]
            ln = math.sqrt(sum(c * c for c in d)) or 1.0
            # perpendicular direction in YZ plane, with a second in-plane component
            side = (0.0, -d[2] / ln, d[1] / ln)
            off = (rnd.random() - 0.5) * 2.0 * amp * ln
            off2 = (rnd.random() - 0.5) * 1.2 * amp * ln
            mid = (mid[0], mid[1] + side[1] * off, mid[2] + side[2] * off + off2)
            return sub(p0, tuple(mid), level - 1, amp * 0.55) + sub(tuple(mid), p1, level - 1, amp * 0.55)
        out.extend(sub(tuple(a), tuple(b), depth, jag))
        out.append(tuple(b))
    return out


def make_bezier_ribbon_mesh(tools, mesh_dir, name, ctrl_cm, width_cm=22.0, segs=96,
                            width_curve=None, u_repeat=1.0, jag=0.0, jag_seed=0):
    """沿三次贝塞尔建条带,U 沿长度 0..1,V 跨宽度。ctrl_cm 是 4 个 unreal.Vector(局部厘米)。
    宽度方向 = 切线 x 视线(+X),让条带尽量正对 front 相机。"""
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    if mesh is None:
        raise RuntimeError(f"cannot create StaticMesh {path}")
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    P = [(c.x, c.y, c.z) for c in ctrl_cm]
    jagged = None
    if jag > 0:
        coarse = 8                                   # 粗采样 8 段 × 2^4 细分 = 128 段
        sampled = [cubic_bezier(*P, i / coarse) for i in range(coarse + 1)]
        jagged = _jag_polyline(sampled, jag, jag_seed, depth=4)
        segs = len(jagged) - 1
    vids = []
    for i in range(segs + 1):
        t = i / segs
        p = jagged[i] if jagged is not None else cubic_bezier(*P, t)
        p2 = (jagged[min(i + 1, segs)] if jagged is not None else cubic_bezier(*P, min(1.0, t + 1e-3)))
        tan = [b - a for a, b in zip(p, p2)]
        ln = math.sqrt(sum(c * c for c in tan)) or 1.0
        tan = [c / ln for c in tan]
        view = (1.0, 0.0, 0.0)
        side = (tan[1] * view[2] - tan[2] * view[1], tan[2] * view[0] - tan[0] * view[2],
                tan[0] * view[1] - tan[1] * view[0])
        sl = math.sqrt(sum(c * c for c in side)) or 1.0
        side = [c / sl for c in side]
        w = width_cm * (width_curve(t) if width_curve else 1.0)
        for s in (-0.5, 0.5):
            vid = desc.create_vertex()
            desc.set_vertex_position(vid, unreal.Vector(p[0] + side[0] * w * s,
                                                        p[1] + side[1] * w * s,
                                                        p[2] + side[2] * w * s))
            vids.append(vid)
    for i in range(segs):
        u0, u1 = (i / segs) * u_repeat, ((i + 1) / segs) * u_repeat
        corners = [(vids[2 * i], u0, 0.0), (vids[2 * i + 1], u0, 1.0),
                   (vids[2 * i + 3], u1, 1.0), (vids[2 * i + 2], u1, 0.0)]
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


def make_lightning_mesh(tools, mesh_dir, name, a_cm, b_cm, width_cm=5.0, jag_frac=0.22,
                        depth=5, branches=2, seed=0):
    """折线闪电条带:a→b 中点位移细分(垂直于视线 +X 的平面内抖),带若干短分叉。
    与贝塞尔条带同一套四边形构造;U 沿主干长度。a_cm/b_cm 是 unreal.Vector。"""
    import random as _r
    rnd = _r.Random(seed)
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()

    def sub(p0, p1, level, amp):
        if level == 0:
            return [p0]
        mid = [(p0[i] + p1[i]) * 0.5 for i in range(3)]
        d = [p1[i] - p0[i] for i in range(3)]
        ln = math.sqrt(sum(c * c for c in d)) or 1.0
        # 垂直方向:段向 × 视线(+X),再混一点竖直抖
        side = (d[1] * 0.0 - d[2] * 0.0, d[2] * 1.0 - d[0] * 0.0, d[0] * 0.0 - d[1] * 1.0)
        sl = math.sqrt(sum(c * c for c in side)) or 1.0
        off = (rnd.random() - 0.5) * 2.0 * amp * ln
        off2 = (rnd.random() - 0.5) * 1.2 * amp * ln
        mid = [mid[0], mid[1] + side[1] / sl * off, mid[2] + side[2] / sl * off + off2]
        return sub(p0, mid, level - 1, amp * 0.55) + sub(mid, p1, level - 1, amp * 0.55)

    def ribbon(pts, w0, u0=0.0, u1=1.0):
        vids = []
        n = len(pts)
        for i, p in enumerate(pts):
            t = i / max(n - 1, 1)
            j = min(i, n - 2)
            d = [pts[j + 1][k] - pts[j][k] for k in range(3)]
            ln = math.sqrt(sum(c * c for c in d)) or 1.0
            side = (0.0, -d[2] / ln, d[1] / ln)         # 面向 +X 相机的宽度方向
            w = w0 * (0.55 + 0.9 * math.sin(math.pi * min(max(t, 0.04), 0.96)))
            row = []
            for sgn in (-0.5, 0.5):
                vid = desc.create_vertex()
                desc.set_vertex_position(vid, unreal.Vector(p[0], p[1] + side[1] * w * sgn, p[2] + side[2] * w * sgn))
                row.append(vid)
            vids.append((row, u0 + (u1 - u0) * t))
        for i in range(n - 1):
            (r0, ua), (r1, ub) = vids[i], vids[i + 1]
            corners = [(r0[0], ua, 0.0), (r0[1], ua, 1.0), (r1[1], ub, 1.0), (r1[0], ub, 0.0)]
            insts = []
            for vid, uu, vv in corners:
                vi = desc.create_vertex_instance(vid)
                desc.set_vertex_instance_uv(vi, unreal.Vector2D(uu, vv), 0)
                insts.append(vi)
            desc.create_triangle(pg, [insts[0], insts[1], insts[2]])
            desc.create_triangle(pg, [insts[0], insts[2], insts[3]])

    A = (a_cm.x, a_cm.y, a_cm.z)
    B = (b_cm.x, b_cm.y, b_cm.z)
    trunk = sub(A, B, depth, jag_frac) + [B]
    ribbon(trunk, width_cm)
    for _ in range(branches):
        i = rnd.randint(len(trunk) // 4, 3 * len(trunk) // 4)
        p0 = trunk[i]
        d = [(rnd.random() - 0.5), (rnd.random() - 0.5), (rnd.random() - 0.5) - 0.4]
        ln = math.sqrt(sum(c * c for c in d)) or 1.0
        reach = 0.35 * math.sqrt(sum((B[k] - A[k]) ** 2 for k in range(3)))
        p1 = [p0[k] + d[k] / ln * reach for k in range(3)]
        br = sub(tuple(p0), tuple(p1), max(depth - 2, 2), jag_frac) + [tuple(p1)]
        ribbon(br, width_cm * 0.45, u0=0.3, u1=1.0)
    desc.set_polygon_group_material_slot_name(pg, "Slot0")
    mesh.build_from_static_mesh_descriptions([desc], False)
    # 这里 build 出来的网格没有材质槽(其它 builder 会得到默认 MaterialSlot,这只没有,实测):
    # 0 个槽 → component.set_material(0, mic) 覆盖不了 → 整根闪电隐形。显式补一个。
    if not mesh.get_editor_property("static_materials"):
        slot = unreal.StaticMaterial()
        slot.set_editor_property("material_slot_name", "Slot0")
        mesh.set_editor_property("static_materials", [slot])
    unreal.EditorAssetLibrary.save_asset(path)     # 渲染是另一个进程:不存盘 = 序列引用空网格(实测隐形)
    return mesh


def make_star_mesh(tools, mesh_dir, name, points=5, r_out=50.0, r_in=20.0):
    """平面五角星(Y-Z 平面,面向 ±X 相机),中心扇形三角化,UV 平面映射。"""
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        return unreal.EditorAssetLibrary.load_asset(path)
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    ring = []
    for k in range(points * 2):
        ang = math.pi / 2 + k * math.pi / points
        rr = r_out if k % 2 == 0 else r_in
        vid = desc.create_vertex()
        desc.set_vertex_position(vid, unreal.Vector(0.0, math.cos(ang) * rr, math.sin(ang) * rr))
        ring.append((vid, 0.5 + 0.5 * math.cos(ang) * rr / r_out, 0.5 - 0.5 * math.sin(ang) * rr / r_out))
    cvid = desc.create_vertex()
    desc.set_vertex_position(cvid, unreal.Vector(0.0, 0.0, 0.0))
    n = len(ring)
    for k in range(n):
        (v0, u0, w0), (v1, u1, w1) = ring[k], ring[(k + 1) % n]
        insts = []
        for vid, uu, vv in ((cvid, 0.5, 0.5), (v0, u0, w0), (v1, u1, w1)):
            vi = desc.create_vertex_instance(vid)
            desc.set_vertex_instance_uv(vi, unreal.Vector2D(uu, vv), 0)
            insts.append(vi)
        desc.create_triangle(pg, insts)
    desc.set_polygon_group_material_slot_name(pg, "Slot0")
    mesh.build_from_static_mesh_descriptions([desc], False)
    if not mesh.get_editor_property("static_materials"):
        slot = unreal.StaticMaterial()
        slot.set_editor_property("material_slot_name", "Slot0")
        mesh.set_editor_property("static_materials", [slot])
    unreal.EditorAssetLibrary.save_asset(path)
    return mesh


def make_funnel_mesh(tools, mesh_dir, name, segs=40, rows=24, profile_pow=1.7, r_bottom_frac=0.12,
                     twist=0.0):
    """龙卷风漏斗:旋转面,上宽下窄(r = frac + (1-frac)*h^pow),单位高 100、顶半径 50。
    UV:u 绕轴一圈(ScrollU=角向滚动)+ twist·h 螺旋扭曲(panner 变成斜向流 = 风的螺旋条纹,
    惯例:直筒 UV 平移只会读成"锥在转"),v 顶 0 底 1(与引擎圆柱一致)。参数变了要重建,不缓存。"""
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    grid = []
    for i in range(rows + 1):
        h = i / rows                                  # 0 底 → 1 顶
        r = 50.0 * (r_bottom_frac + (1.0 - r_bottom_frac) * (h ** profile_pow))
        row = []
        for j in range(segs + 1):
            a = 2.0 * math.pi * j / segs
            vid = desc.create_vertex()
            desc.set_vertex_position(vid, unreal.Vector(math.cos(a) * r, math.sin(a) * r, (h - 0.5) * 100.0))
            row.append(vid)
        grid.append(row)
    for i in range(rows):
        for j in range(segs):
            v00, v01 = grid[i][j], grid[i][j + 1]
            v10, v11 = grid[i + 1][j], grid[i + 1][j + 1]
            tw0, tw1 = twist * (i / rows), twist * ((i + 1) / rows)
            u0, u1 = j / segs + tw0, (j + 1) / segs + tw0
            u0b, u1b = j / segs + tw1, (j + 1) / segs + tw1
            w0, w1 = 1.0 - i / rows, 1.0 - (i + 1) / rows      # 顶 v=0
            for tri in (((v00, u0, w0), (v01, u1, w0), (v11, u1b, w1)),
                        ((v00, u0, w0), (v11, u1b, w1), (v10, u0b, w1))):
                insts = []
                for vid, uu, vv in tri:
                    vi = desc.create_vertex_instance(vid)
                    desc.set_vertex_instance_uv(vi, unreal.Vector2D(uu, vv), 0)
                    insts.append(vi)
                desc.create_triangle(pg, insts)
    desc.set_polygon_group_material_slot_name(pg, "Slot0")
    mesh.build_from_static_mesh_descriptions([desc], False)
    if not mesh.get_editor_property("static_materials"):
        slot = unreal.StaticMaterial()
        slot.set_editor_property("material_slot_name", "Slot0")
        mesh.set_editor_property("static_materials", [slot])
    unreal.EditorAssetLibrary.save_asset(path)
    return mesh


def make_torus_mesh(tools, mesh_dir, name, major=50.0, minor=12.0, segs=48, sides=12):
    """环堆叠龙卷风的 torus 环:u 绕大圆一圈(ScrollU=角向滚动、NzTile=沿环 tiling),
    v 绕管截面一圈(外赤道 0 / 顶 0.25 / 内 0.5 / 底 0.75)。单位:大半径 50、管半径 12(管径 24);
    逐环由 actor 非均匀缩放定半径(XY)与管高(Z)。
    注意:同一棵树里多个 ring_stack 元素共用这一个网格 —— 必须"存在即复用",不能像 funnel 那样删了重建
    (删掉会让前面元素已 spawn 的 actor 引用悬空,整层环堆凭空消失;v4 首渲只剩地面环就是它)。几何改了就换 name 后缀。"""
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        cached = unreal.EditorAssetLibrary.load_asset(path)
        if cached is not None:
            return cached
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    grid = []
    for j in range(segs + 1):
        a = 2.0 * math.pi * j / segs
        ca, sa = math.cos(a), math.sin(a)
        row = []
        for k in range(sides + 1):
            b = 2.0 * math.pi * k / sides
            rr = major + minor * math.cos(b)
            vid = desc.create_vertex()
            desc.set_vertex_position(vid, unreal.Vector(ca * rr, sa * rr, minor * math.sin(b)))
            row.append(vid)
        grid.append(row)
    for j in range(segs):
        for k in range(sides):
            u0, u1 = j / segs, (j + 1) / segs
            w0, w1 = k / sides, (k + 1) / sides
            v00, v01 = grid[j][k], grid[j][k + 1]
            v10, v11 = grid[j + 1][k], grid[j + 1][k + 1]
            for tri in (((v00, u0, w0), (v10, u1, w0), (v11, u1, w1)),
                        ((v00, u0, w0), (v11, u1, w1), (v01, u0, w1))):
                insts = []
                for vid, uu, vv in tri:
                    vi = desc.create_vertex_instance(vid)
                    desc.set_vertex_instance_uv(vi, unreal.Vector2D(uu, vv), 0)
                    insts.append(vi)
                desc.create_triangle(pg, insts)
    desc.set_polygon_group_material_slot_name(pg, "Slot0")
    mesh.build_from_static_mesh_descriptions([desc], False)
    if not mesh.get_editor_property("static_materials"):
        slot = unreal.StaticMaterial()
        slot.set_editor_property("material_slot_name", "Slot0")
        mesh.set_editor_property("static_materials", [slot])
    unreal.EditorAssetLibrary.save_asset(path)
    return mesh


def make_helix_ribbon_mesh(tools, mesh_dir, name, radius_cm=40.0, height_cm=180.0, turns=2.5, width_cm=10.0,
                           segs=160, taper=0.0, z0_cm=0.0):
    """螺旋条带(Spiral Mesh / 螺旋光束):沿螺旋线建竖向带子,U 沿长度 0..1,V 跨宽度。
    带子宽度方向取竖直(Z),像一条绕柱盘旋的彩带,各方向都看得见。taper>0:半径随高度收窄。参数固定按名缓存。"""
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        cached = unreal.EditorAssetLibrary.load_asset(path)
        if cached is not None:
            return cached
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    rows = []
    for i in range(segs + 1):
        t = i / segs
        a = 2.0 * math.pi * turns * t
        r = radius_cm * (1.0 - taper * t)
        z = z0_cm + height_cm * t
        lo = desc.create_vertex(); hi = desc.create_vertex()
        desc.set_vertex_position(lo, unreal.Vector(math.cos(a) * r, math.sin(a) * r, z - width_cm * 0.5))
        desc.set_vertex_position(hi, unreal.Vector(math.cos(a) * r, math.sin(a) * r, z + width_cm * 0.5))
        rows.append((lo, hi, t))
    for i in range(segs):
        lo0, hi0, t0 = rows[i]; lo1, hi1, t1 = rows[i + 1]
        for tri in (((lo0, t0, 1.0), (lo1, t1, 1.0), (hi1, t1, 0.0)), ((lo0, t0, 1.0), (hi1, t1, 0.0), (hi0, t0, 0.0))):
            insts = []
            for vid, uu, vv in tri:
                vi = desc.create_vertex_instance(vid)
                desc.set_vertex_instance_uv(vi, unreal.Vector2D(uu, vv), 0)
                insts.append(vi)
            desc.create_triangle(pg, insts)
    desc.set_polygon_group_material_slot_name(pg, "Slot0")
    mesh.build_from_static_mesh_descriptions([desc], False)
    if not mesh.get_editor_property("static_materials"):
        slot = unreal.StaticMaterial()
        slot.set_editor_property("material_slot_name", "Slot0")
        mesh.set_editor_property("static_materials", [slot])
    unreal.EditorAssetLibrary.save_asset(path)
    return mesh


def make_facing_quad_mesh(tools, mesh_dir, name, size_cm=100.0):
    """YZ 平面、法线 +X(正对 front 相机)的四边形,UV (0,0)-(1,1)。用作 upright 平面基元:
    roll = 平面内旋转(UE Rotator 的 roll 是最内层,对法线朝 X 的面就是绕法线转)。参数固定,存在即复用。"""
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        cached = unreal.EditorAssetLibrary.load_asset(path)
        if cached is not None:
            return cached
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    h = size_cm * 0.5
    vs = []
    for (y, z) in ((-h, -h), (h, -h), (h, h), (-h, h)):
        vid = desc.create_vertex()
        desc.set_vertex_position(vid, unreal.Vector(0.0, y, z))
        vs.append(vid)
    uvs = [(0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)]
    for tri in ((0, 2, 1), (0, 3, 2)):      # v2:正面朝 +X(相机侧)
        insts = []
        for i in tri:
            vi = desc.create_vertex_instance(vs[i])
            desc.set_vertex_instance_uv(vi, unreal.Vector2D(uvs[i][0], uvs[i][1]), 0)
            insts.append(vi)
        desc.create_triangle(pg, insts)
    desc.set_polygon_group_material_slot_name(pg, "Slot0")
    mesh.build_from_static_mesh_descriptions([desc], False)
    if not mesh.get_editor_property("static_materials"):
        slot = unreal.StaticMaterial()
        slot.set_editor_property("material_slot_name", "Slot0")
        mesh.set_editor_property("static_materials", [slot])
    unreal.EditorAssetLibrary.save_asset(path)
    return mesh
