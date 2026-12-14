# -*- coding: utf-8 -*-
"""strips 的几何:逐行移植 UE 的条带网格构造(纯 Python,UE 厘米坐标),再统一转成 Godot 米。
对齐对象:
  executor_ue/engine/ue_render/tree_compile_points.py  unity_to_ue_cm / cubic_bezier / _jag_polyline / make_bezier_ribbon_mesh /
                                                     make_lightning_mesh / make_helix_ribbon_mesh / load_pcache
  executor_ue/engine/ue_render/tree_compile_b.py       make_arc_mesh
  catmull_rom / make_polyline_ribbon_mesh 移植自 UE 执行器的 agent 扩展(不在本包里),只在 strips.AGENT_EXT = True 时用,默认关
随机数用同一种子的 random.Random,点位与 UE 逐点一致(闪电折线、mesh_surface 点对、条带束抖动)。
网格统一表示成 dict(v=[UE cm 三元组], uv=[(u, v)], tri=[索引三元组]);ue_to_godot 转成 Godot 米(Godot = (X_ue, Z_ue, Y_ue) / 100)。"""
import math
import random


def unity_to_ue_cm(p, scale_cm=100.0):
    x, y, z = (float(c) for c in p)
    return (-z * scale_cm, x * scale_cm, y * scale_cm)


def ue_to_godot(p):
    return (p[0] / 100.0, p[2] / 100.0, p[1] / 100.0)


def cubic_bezier(p0, p1, p2, p3, t):
    u = 1.0 - t
    return tuple(u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d for a, b, c, d in zip(p0, p1, p2, p3))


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
            side = (0.0, -d[2] / ln, d[1] / ln)
            off = (rnd.random() - 0.5) * 2.0 * amp * ln
            off2 = (rnd.random() - 0.5) * 1.2 * amp * ln
            mid = (mid[0], mid[1] + side[1] * off, mid[2] + side[2] * off + off2)
            return sub(p0, tuple(mid), level - 1, amp * 0.55) + sub(tuple(mid), p1, level - 1, amp * 0.55)
        out.extend(sub(tuple(a), tuple(b), depth, jag))
        out.append(tuple(b))
    return out


def _new():
    return {"v": [], "uv": [], "tri": []}


def _quad_strip(m, rows):
    """rows: [(left_vertex, right_vertex, u)];UE 的四边形:(r0.l,u0,0) (r0.r,u0,1) (r1.r,u1,1) (r1.l,u1,0)。"""
    for i in range(len(rows) - 1):
        (l0, r0, ua), (l1, r1, ub) = rows[i], rows[i + 1]
        b = len(m["v"])
        m["v"] += [l0, r0, r1, l1]
        m["uv"] += [(ua, 0.0), (ua, 1.0), (ub, 1.0), (ub, 0.0)]
        m["tri"] += [(b, b + 1, b + 2), (b, b + 2, b + 3)]


def bezier_ribbon(ctrl_cm, width_cm=22.0, segs=96, width_curve=None, u_repeat=1.0, jag=0.0, jag_seed=0):
    """= tree_compile_points.make_bezier_ribbon_mesh(宽度方向 = 切线 × 视线 +X)。"""
    P = [tuple(c) for c in ctrl_cm]
    jagged = None
    if jag > 0:
        coarse = 8
        sampled = [cubic_bezier(*P, i / coarse) for i in range(coarse + 1)]
        jagged = _jag_polyline(sampled, jag, jag_seed, depth=4)
        segs = len(jagged) - 1
    rows = []
    for i in range(segs + 1):
        t = i / segs
        p = jagged[i] if jagged is not None else cubic_bezier(*P, t)
        p2 = jagged[min(i + 1, segs)] if jagged is not None else cubic_bezier(*P, min(1.0, t + 1e-3))
        rows.append(_ribbon_row(p, p2, width_cm * (width_curve(t) if width_curve else 1.0)) + ((i / segs) * u_repeat,))
    m = _new()
    _quad_strip(m, rows)
    return m


def _ribbon_row(p, p2, w):
    tan = [b - a for a, b in zip(p, p2)]
    ln = math.sqrt(sum(c * c for c in tan)) or 1.0
    tan = [c / ln for c in tan]
    view = (1.0, 0.0, 0.0)
    side = (tan[1] * view[2] - tan[2] * view[1], tan[2] * view[0] - tan[0] * view[2], tan[0] * view[1] - tan[1] * view[0])
    sl = math.sqrt(sum(c * c for c in side)) or 1.0
    side = [c / sl for c in side]
    return (tuple(p[k] - side[k] * w * 0.5 for k in range(3)), tuple(p[k] + side[k] * w * 0.5 for k in range(3)))


def polyline_ribbon(pts_cm, width_cm=22.0, width_curve=None, u_repeat=1.0):
    """= agent_ext.make_polyline_ribbon_mesh。"""
    P = [tuple(c) for c in pts_cm]
    segs = len(P) - 1
    rows = []
    for i in range(segs + 1):
        t = i / segs
        p = P[i]
        p2 = P[i + 1] if i < segs else tuple(2 * P[i][k] - P[i - 1][k] for k in range(3))
        rows.append(_ribbon_row(p, p2, width_cm * (width_curve(t) if width_curve else 1.0)) + ((i / segs) * u_repeat,))
    m = _new()
    _quad_strip(m, rows)
    return m


def _dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def catmull_rom(cps, n=160, alpha=0.5):
    """= agent_ext.catmull_rom(向心 Catmull-Rom,按弧长重采样 n+1 点)。"""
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


def lightning(a_cm, b_cm, width_cm=5.0, jag_frac=0.22, depth=5, branches=2, seed=0):
    """= tree_compile_points.make_lightning_mesh(中点位移折线 + 分叉,随机序列与 UE 一致)。"""
    rnd = random.Random(seed)
    m = _new()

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
        rows = []
        n = len(pts)
        for i, p in enumerate(pts):
            t = i / max(n - 1, 1)
            j = min(i, n - 2)
            d = [pts[j + 1][k] - pts[j][k] for k in range(3)]
            ln = math.sqrt(sum(c * c for c in d)) or 1.0
            side = (0.0, -d[2] / ln, d[1] / ln)
            w = w0 * (0.55 + 0.9 * math.sin(math.pi * min(max(t, 0.04), 0.96)))
            rows.append(((p[0], p[1] - side[1] * w * 0.5, p[2] - side[2] * w * 0.5),
                         (p[0], p[1] + side[1] * w * 0.5, p[2] + side[2] * w * 0.5), u0 + (u1 - u0) * t))
        _quad_strip(m, rows)

    A, B = tuple(a_cm), tuple(b_cm)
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
    return m


def helix(radius_cm=40.0, height_cm=180.0, turns=2.5, width_cm=10.0, segs=160, taper=0.0, z0_cm=0.0):
    """= tree_compile_points.make_helix_ribbon_mesh(竖向带子绕 Z 盘旋,U 沿长度,lo 端 V=1、hi 端 V=0;局部坐标,actor 在 center)。"""
    m = _new()
    rows = []
    for i in range(segs + 1):
        t = i / segs
        a = 2.0 * math.pi * turns * t
        r = radius_cm * (1.0 - taper * t)
        z = z0_cm + height_cm * t
        rows.append(((math.cos(a) * r, math.sin(a) * r, z - width_cm * 0.5), (math.cos(a) * r, math.sin(a) * r, z + width_cm * 0.5), t))
    for i in range(segs):
        (lo0, hi0, t0), (lo1, hi1, t1) = rows[i], rows[i + 1]
        b = len(m["v"])
        m["v"] += [lo0, lo1, hi1, hi0]
        m["uv"] += [(t0, 1.0), (t1, 1.0), (t1, 0.0), (t0, 0.0)]
        m["tri"] += [(b, b + 1, b + 2), (b, b + 2, b + 3)]
    return m


def arc(radius=120.0, width=42.0, a0_deg=-95.0, a1_deg=95.0, segs=72):
    """= tree_compile_agent.make_arc_mesh(月牙弧面,UE YZ 平面,法线 +X 正对相机;局部坐标)。"""
    a0, a1 = math.radians(a0_deg), math.radians(a1_deg)
    rows = []
    for i in range(segs + 1):
        u = i / segs
        ang = a0 + (a1 - a0) * u
        half = 0.5 * width * pow(max(1.0 - u, 0.0), 0.45)
        pa = (0.0, (radius - half) * math.cos(ang), (radius - half) * math.sin(ang))
        pb = (0.0, (radius + half) * math.cos(ang), (radius + half) * math.sin(ang))
        rows.append((pa, pb, u))
    m = _new()
    _quad_strip(m, rows)
    return m


def load_pcache(path, max_points=20000, seed=7):
    """= tree_compile_points.load_pcache(超过上限时同种子 random.sample,点集与 UE 一致)。"""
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


def merge(meshes):
    out = _new()
    for m in meshes:
        b = len(out["v"])
        out["v"] += m["v"]
        out["uv"] += m["uv"]
        out["tri"] += [(a + b, c + b, d + b) for a, c, d in m["tri"]]
    return out


def normals(m):
    """逐顶点面法线(UE 坐标,未归一化累加后归一);条带是单层面片,只给 lit / 菲涅尔用。"""
    acc = [[0.0, 0.0, 0.0] for _ in m["v"]]
    for a, b, c in m["tri"]:
        pa, pb, pc = m["v"][a], m["v"][b], m["v"][c]
        u = [pb[i] - pa[i] for i in range(3)]
        w = [pc[i] - pa[i] for i in range(3)]
        n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
        for k in (a, b, c):
            for i in range(3):
                acc[k][i] += n[i]
    out = []
    for n in acc:
        ln = math.sqrt(sum(x * x for x in n)) or 1.0
        out.append(tuple(x / ln for x in n))
    return out
