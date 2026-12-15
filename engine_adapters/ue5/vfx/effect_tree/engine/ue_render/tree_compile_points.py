# -*- coding: utf-8 -*-
"""Sampled shapes for the compilers: read Unity .vf signed distance fields and .pcache point caches, and build
point-cloud card meshes and Bezier ribbon meshes.
"""

import math
import random
import struct

import unreal


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
def load_vf_scalar(path):
    with open(path, "rb") as f:
        magic = f.read(4)
        if magic != b"VF_F":
            raise RuntimeError(f"not a scalar .vf (magic={magic!r}): {path}")
        nx, ny, nz = struct.unpack("<HHH", f.read(6))
        data = f.read(nx * ny * nz * 4)
    vals = struct.unpack(f"<{nx * ny * nz}f", data)
    return nx, ny, nz, vals


def sdf_surface_points(path, box_size=4.0, shell=0.06, max_points=24000, seed=7):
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
    x, y, z = p
    return unreal.Vector(-z * scale_cm, x * scale_cm, y * scale_cm)


def rotate_y_deg(p, deg):
    a = math.radians(deg)
    x, y, z = p
    return (x * math.cos(a) + z * math.sin(a), y, -x * math.sin(a) + z * math.cos(a))


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
def make_point_cloud_mesh(tools, mesh_dir, name, points_cm, heights_norm=None):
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
# ---------------------------------------------------------------------------
def cubic_bezier(p0, p1, p2, p3, t):
    u = 1.0 - t
    return tuple(u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d
                 for a, b, c, d in zip(p0, p1, p2, p3))


def _jag_polyline(pts, jag, seed=0, depth=4):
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
        coarse = 8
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
            side = (0.0, -d[2] / ln, d[1] / ln)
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
    if not mesh.get_editor_property("static_materials"):
        slot = unreal.StaticMaterial()
        slot.set_editor_property("material_slot_name", "Slot0")
        mesh.set_editor_property("static_materials", [slot])
    unreal.EditorAssetLibrary.save_asset(path)
    return mesh


def make_star_mesh(tools, mesh_dir, name, points=5, r_out=50.0, r_in=20.0):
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
    path = f"{mesh_dir}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    mesh = tools.create_asset(name, mesh_dir, unreal.StaticMesh, None)
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    grid = []
    for i in range(rows + 1):
        h = i / rows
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
            w0, w1 = 1.0 - i / rows, 1.0 - (i + 1) / rows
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
    for tri in ((0, 2, 1), (0, 3, 2)):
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
