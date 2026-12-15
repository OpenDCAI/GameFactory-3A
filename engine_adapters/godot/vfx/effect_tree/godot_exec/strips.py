# -*- coding: utf-8 -*-
"""Ribbons, beams and lightning (kind particle_strip, carrier strip), with the same semantics as the UE executor."""
import math
import os

from . import strips_geom as G
from . import strips_mat as M
from . import ext
from . import preset
from . import relations
from .common import Part, add_tick, deg, env_fields, ue_same

_MERGED = ("velocity_direction", "force", "turbulence", "gather_scatter")
_KEYED = _MERGED + ("transform_curve", "orbit", "projectile_arc", "tumble", "drag")
_TC_KEYS = ("spin", "spin_axis", "pulse", "grow", "swing", "drift", "drift_decay",
            "spin_turns", "spin_duration", "spin_delay", "spin_ease", "drift_accel")


def _ext_on(m, names):
    return preset.AGENT_EXT and m.get("technique") in names


def _vec_arr(pts):
    return "PackedVector3Array([" + ", ".join("Vector3(%.4f, %.4f, %.4f)" % p for p in pts) + "])"


def _mesh_lines(el, name, m, need_normals):
    vs = [G.ue_to_godot(p) for p in m["v"]]
    L = [f"\tvar {name}a := []", f"\t{name}a.resize(Mesh.ARRAY_MAX)",
         f"\t{name}a[Mesh.ARRAY_VERTEX] = {_vec_arr(vs)}",
         f"\t{name}a[Mesh.ARRAY_TEX_UV] = PackedVector2Array([" + ", ".join("Vector2(%.4f, %.4f)" % uv for uv in m["uv"]) + "])",
         f"\t{name}a[Mesh.ARRAY_INDEX] = PackedInt32Array([" + ", ".join("%d, %d, %d" % (a, c, b) for a, b, c in m["tri"]) + "])"]
    if need_normals:
        L.append(f"\t{name}a[Mesh.ARRAY_NORMAL] = {_vec_arr([G.ue_to_godot((n[0] * 100, n[1] * 100, n[2] * 100)) for n in G.normals(m)])}")
    L += [f"\tvar {name} := ArrayMesh.new()", f"\t{name}.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, {name}a)"]
    return L


class _Build:
    def __init__(self, el):
        self.el = el
        self.lines = []
        self.nodes = []
        self.k = 0

    def instance(self, mesh_dict, mat, parent, pos_ue=(0.0, 0.0, 0.0), need_normals=False, rot_ue=None):
        n = f"{self.el.n}g{self.k}"
        self.k += 1
        self.lines += _mesh_lines(self.el, n + "m", mesh_dict, need_normals)
        gp = G.ue_to_godot(pos_ue)
        self.lines += [f"\tvar {n} := MeshInstance3D.new()", f"\t{n}.mesh = {n}m", f"\t{n}.material_override = {mat}",
                       f"\t{n}.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF",
                       f"\t{n}.position = Vector3(%.4f, %.4f, %.4f)" % gp]
        if rot_ue is not None:
            self.lines.append(f"\t{n}.basis = {_ue_basis(*rot_ue)}")
        self.lines.append(f"\t{parent}.add_child({n})")
        self.nodes.append(n)
        return n


def _ue_basis(roll, pitch, yaw):
    return (f"Basis(Vector3.UP, {-math.radians(yaw):.6f}) * Basis(Vector3(0, 0, 1), {math.radians(pitch):.6f}) * "
            f"Basis(Vector3(1, 0, 0), {-math.radians(roll):.6f})")


# ------------------------------------------------------------------------------------------------------------
# ------------------------------------------------------------------------------------------------------------
def _motion_tick(el, motion, base_ue, root):
    spin = pulse = 0.0
    spin_axis = "yaw"
    grow = swing = drift = orbit = None
    drift_decay = 0.0
    for m in motion:
        tn, p = m.get("technique"), (m.get("params") or {})
        if tn == "orbit":
            orbit = p
        elif tn == "transform_curve":
            spin = float(p.get("spin", 0.0) or 0.0)
            spin_axis = str(p.get("spin_axis", "yaw"))
            pulse = float(p.get("pulse", 0.0) or 0.0)
            grow, swing, drift = p.get("grow"), p.get("swing"), p.get("drift")
            drift_decay = float(p.get("drift_decay", 0.0) or 0.0)
            for kk in p:
                if kk not in ("spin", "spin_axis", "pulse", "grow", "swing", "drift", "drift_decay"):
                    deg(el, f"transform_curve.{kk} 不生效(与 UE 同口径:add_transform_keys 不读)")
        elif tn == "projectile_arc":
            deg(el, "projectile_arc 未实现到条带(UE 条带分支同样不带抛物轨迹)")
        elif tn not in ("reveal_progress",):
            deg(el, f"运动 {tn} 不生效(与 UE 同口径:add_transform_keys 不读,条带分支不处理)")
    if spin == 0.0 and pulse == 0.0 and grow is None and swing is None and drift is None and orbit is None:
        return None, []
    fn = f"{el.n}_tick"
    bx, by, bz = base_ue
    C = [f"func {fn}(e: Dictionary, t: float, _delta: float) -> void:",
         "\tvar sd := " + f"{spin:.6f} * 360.0 * t / 3.0",
         "\tvar roll := 0.0", "\tvar pitch := 0.0", "\tvar yaw := 0.0"]
    C.append({"roll": "\troll += sd", "pitch": "\tpitch += sd"}.get(spin_axis, "\tyaw += sd"))
    if swing:
        dg, per = float(swing.get("deg", 30.0)), max(float(swing.get("period", 1.2)), 0.05)
        ax = swing.get("axis", "yaw")
        C.append(f"\t{ {'roll': 'roll', 'pitch': 'pitch'}.get(ax, 'yaw') } += {dg:.5f} * sin(TAU * t / {per:.5f})")
    C.append(f"\tvar s := 1.0 + {pulse:.5f} * sin(t * TAU / 1.5)")
    if grow:
        g0, g1 = float(grow.get("from", 0.2)), float(grow.get("to", 1.0))
        gd, gdl = max(float(grow.get("duration", 1.5)), 1e-3), float(grow.get("delay", 0.0))
        C.append(f"\tvar gk := clampf((t - {gdl:.5f}) / {gd:.5f}, 0.0, 1.0)")
        if grow.get("ease") == "out":
            C.append("\tgk = 1.0 - pow(1.0 - gk, 2.6)")
        C.append(f"\ts *= {g0:.5f} + ({g1 - g0:.5f}) * gk")
    C += [f"\tvar lx := {bx:.4f}", f"\tvar ly := {by:.4f}", f"\tvar lz := {bz:.4f}"]
    if orbit is not None:
        c = orbit.get("center", [0.0, 0.0, 0.0])
        cc = G.unity_to_ue_cm(c)
        vertical = orbit.get("plane", "xz") == "xy"
        odx, ody = (by - cc[1], bz - cc[2]) if vertical else (bx - cc[0], by - cc[1])
        ocx, ocy = (cc[1], cc[2]) if vertical else (cc[0], cc[1])
        w = (2.0 * math.pi / max(float(orbit.get("period", 1.5)), 0.05)) * (-1.0 if orbit.get("clockwise") else 1.0)
        r, a0 = math.hypot(odx, ody), math.atan2(ody, odx)
        bob, inward = float(orbit.get("bob", 0.0)) * 100.0, float(orbit.get("inward", 0.0)) * 100.0
        C += [f"\tvar oa := {a0:.6f} + {w:.6f} * t", f"\tvar rr := maxf(4.0, {r:.4f} - {inward:.4f} * t)"]
        if orbit.get("face_radial"):
            C.append(f"\tyaw += rad_to_deg({w:.6f} * t)")
        if vertical:
            C += [f"\tly = {ocx:.4f} + rr * cos(oa)", f"\tlz = {ocy:.4f} + rr * sin(oa)"]
        else:
            C += [f"\tlx = {ocx:.4f} + rr * cos(oa)", f"\tly = {ocy:.4f} + rr * sin(oa)", f"\tlz = {bz:.4f} + {bob:.4f} * sin(2.0 * oa)"]
    if drift:
        dv = G.unity_to_ue_cm(drift, 100.0)
        fac = "t" if drift_decay <= 0.0 else f"(1.0 - exp(-{drift_decay:.5f} * t)) / {drift_decay:.5f}"
        C += [f"\tvar fac := {fac}", f"\tlx += {dv[0]:.4f} * fac", f"\tly += {dv[1]:.4f} * fac", f"\tlz += {dv[2]:.4f} * fac"]
    C += ["\tvar b := Basis(Vector3.UP, deg_to_rad(-yaw)) * Basis(Vector3(0, 0, 1), deg_to_rad(pitch)) * Basis(Vector3(1, 0, 0), deg_to_rad(-roll))",
          "\t(e.node as Node3D).transform = Transform3D(b * Basis.from_scale(Vector3(s, s, s)), Vector3(lx, lz, ly) / 100.0)", ""]
    return fn, ["\n".join(C)]


# ------------------------------------------------------------------------------------------------------------
def _envelope(el):
    return (el.raw.get("phase") or {}).get("envelope") or {}


def _lightning(el, B, root):
    import random as _r
    tp = el.tp
    rnd = _r.Random(9)
    n_bolts = int(tp.get("bolts", 5))
    pairs = []
    if el.topo_t == "line":
        a = tp.get("from", [-0.5, 1.0, 0.0])
        b = tp.get("to", [0.5, 1.5, 0.0])
        ts, fs = float(tp.get("to_spread", 0.0)), float(tp.get("from_spread", 0.0))
        for _k in range(n_bolts):
            aa = [float(a[i]) + fs * (2.0 * rnd.random() - 1.0) for i in range(3)]
            bb = [float(b[i]) + ts * (2.0 * rnd.random() - 1.0) for i in range(3)]
            if ts > 0 and tp.get("to_on_sphere"):
                d = [bb[i] - float(b[i]) for i in range(3)]
                nn = math.sqrt(sum(x * x for x in d)) or 1.0
                bb = [float(b[i]) + d[i] / nn * ts for i in range(3)]
            pairs.append((G.unity_to_ue_cm(aa), G.unity_to_ue_cm(bb)))
    else:
        pcs = [x for x in (el.raw.get("assets") or []) if x.get("kind") == "point_cache" and (x.get("meta") or {}).get("file")]
        if not pcs:
            deg(el, "mesh_surface 闪电缺 point_cache 资产(UE 同样记降级、不出这个元素)")
            return False
        meta = pcs[0]["meta"]
        path = _pcache_path(meta["file"])
        if path is None:
            deg(el, f"point_cache 文件 {meta['file']} 找不到(UE 同样记降级、不出这个元素)")
            return False
        if any(r.get("type") == "conforms" and r.get("target") == el.eid for r in (el.tree.get("relations") or [])):
            if (tp.get("_surface") or {}).get("pts"):
                pass                                   # extended preset: point pairs from the target's real surface, below
            elif preset.CONFORM:
                deg(el, "relations.conforms:UE 从人台真实网格采点对,Godot 仍用 point_cache 点集")
            else:
                ue_same(el, "relations.conforms 在数据集预设下 UE 也不绑定(用 point_cache 点集)")
        pts = G.load_pcache(path, max_points=4000)
        c0 = meta.get("center_m", [0.0, 0.0, 0.0])
        if (tp.get("_surface") or {}).get("pts"):       # world points of the target's surface; no centre offset (as UE)
            pts, c0 = [tuple(q) for q in tp["_surface"]["pts"]], [0.0, 0.0, 0.0]
        dmin, dmax = float(tp.get("pair_dist_min", 0.25)), float(tp.get("pair_dist_max", 0.7))
        tries = 0
        while len(pairs) < n_bolts and tries < 600:
            tries += 1
            p1 = pts[rnd.randrange(len(pts))]
            p2 = pts[rnd.randrange(len(pts))]
            dd = math.sqrt(sum((p1[i] - p2[i]) ** 2 for i in range(3)))
            if dmin <= dd <= dmax:
                pairs.append((G.unity_to_ue_cm([p1[i] + c0[i] for i in range(3)]), G.unity_to_ue_cm([p2[i] + c0[i] for i in range(3)])))
    params, st, lut, unm = M.technique_params(el, motion=el.raw.get("motion", []))
    params["P4"][2] = 0.0
    params["P3"][0] = 0.0
    if params["P5"][2] == 0.0:
        params["P5"][2] = 12.0
    for m in el.raw.get("motion") or []:
        if not _ext_on(m, _MERGED):
            deg(el, f"运动 {m.get('technique')} 不生效(与 UE 同口径:闪电分支 motion=[]、RevealMode 固定 0)")
    mb = M.MatBuilder(el, params, st, lut, unm)
    width = float(tp.get("width", 0.05)) * 100.0
    for k, (pa, pb) in enumerate(pairs):
        p2 = list(params["P2"])
        p2[2] = 0.17 * k
        mat = mb.make(k, {"P2": p2})
        mesh = G.lightning(pa, pb, width_cm=width, jag_frac=float(tp.get("jag", 0.22)), branches=int(tp.get("branches", 2)), seed=k * 7 + 3)
        B.pending.append((mesh, mat, (0.0, 0.0, 0.0), None))
    B.mb = mb
    return True


def _pcache_path(p):
    from .common import data_path
    return data_path(p)


def _helix(el, B, root):
    hx = el.tp.get("helix") or {}
    hc = el.tp.get("center", [0.0, 0.0, 0.0])
    for kk in hx:
        if kk not in ("radius", "height", "turns", "width", "segs", "taper"):
            deg(el, f"helix.{kk} 不生效(与 UE 同口径:make_helix_ribbon_mesh 不读)")
    mesh = G.helix(radius_cm=float(hx.get("radius", 0.4)) * 100.0, height_cm=float(hx.get("height", 1.8)) * 100.0,
                   turns=float(hx.get("turns", 2.5)), width_cm=float(hx.get("width", 0.1)) * 100.0,
                   segs=int(hx.get("segs", 160)), taper=float(hx.get("taper", 0.0)))
    params, st, lut, unm = M.technique_params(el, motion=el.raw.get("motion", []))
    params["P3"][0] = 0.0
    params["CapKill"] = 0.0
    mot = {m.get("technique"): (m.get("params") or {}) for m in el.raw.get("motion") or []}
    env = _envelope(el)
    if "reveal_progress" in mot:
        rv = mot["reveal_progress"].get("mode")
        params["P4"][2] = 2.0 if rv in ("dissolve", "disappear", "vanish") else 3.0
        rise = float(env.get("appearance", 0.0) or 0.0) + float(env.get("climax", 0.0) or 0.0)
        if rise > 0:
            params["P4"][1] = rise
    if params["P0"][0] == 0.0 and params["P0"][1] == 0.0:
        params["P0"][0] = -0.6
    mb = M.MatBuilder(el, params, st, lut, unm)
    B.pending.append((mesh, mb.make(0), G.unity_to_ue_cm(hc), None))
    B.mb = mb
    B.motion = list(el.raw.get("motion") or [])
    B.base = G.unity_to_ue_cm(hc)
    return True


def _stream(el, B, root):
    tp = el.tp
    cps_u = [tuple(float(x) for x in c) for c in tp["control_points"]]
    cps = [G.unity_to_ue_cm(c) for c in cps_u]
    poly = None
    if preset.AGENT_EXT and len(cps) >= 2 and len(cps) != 4:
        poly = [G.unity_to_ue_cm(p) for p in G.catmull_rom(cps_u, n=120)]
    elif len(cps) != 4:
        deg(el, f"spline_trajectory 需要 4 个控制点,给了 {len(cps)}(与 UE 同口径:不出这个元素)")
        return False
    width = float(tp.get("width", 0.25)) * 100.0
    u_repeat = float(tp.get("u_repeat", 1.0))
    jag = float(tp.get("jag", 0.0))
    jag_seed = int(tp.get("jag_seed", 0))
    motions = {m.get("technique"): (m.get("params") or {}) for m in el.raw.get("motion") or []}
    unroll = motions.get("reveal_progress", {}).get("mode") in ("unroll", "sheet", "sweep")
    has_reveal = "reveal_progress" in motions
    if preset.AGENT_EXT and str((motions.get("reveal_progress") or {}).get("direction", "")) in ("reverse", "end_to_start"):
        cps = cps[::-1]                              # control points reversed = U reversed: the reveal sweeps from the other end
        if poly is not None:
            poly = poly[::-1]
    wc = (lambda t: 1.0) if unroll else (lambda t: 0.55 + 0.9 * t)
    if poly is not None:
        mesh = G.polyline_ribbon(poly, width_cm=width, width_curve=wc, u_repeat=u_repeat)
    else:
        mesh = G.bezier_ribbon(cps, width_cm=width, segs=120, width_curve=wc, u_repeat=u_repeat, jag=jag, jag_seed=jag_seed)
    params, st, lut, unm = M.technique_params(el, motion=el.raw.get("motion", []))
    env = _envelope(el)
    params["P4"][2] = 4.0 if unroll else (3.0 if has_reveal else 0.0)
    rise = float(env.get("appearance", 0.0) or 0.0) + float(env.get("climax", 0.0) or 0.0)
    if rise > 0 and has_reveal:
        params["P4"][1] = rise
    params["P3"][0] = 0.0
    if params["P0"][0] == 0.0 and params["P0"][1] == 0.0 and not unroll:
        params["P0"][0] = -0.9
    if "flow_along_spline" in motions and not unroll:
        if preset.AGENT_EXT:
            params["P0"][0] = -float(motions["flow_along_spline"].get("speed", 0.9) or 0.9)
        else:
            deg(el, "flow_along_spline.speed 不生效(与 UE 同口径:条带流动 = 贴图沿 U 滚动,速度取 uv_scroll / 默认 -0.9)")
    if not unroll:
        params["P1"][1] = min(params["P1"][1], 0.12)
    mb = M.MatBuilder(el, params, st, lut, unm)
    mat = mb.make(0)
    B.pending.append((mesh, mat, (0.0, 0.0, 0.0), None))
    if not unroll and int(tp.get("layers", 2)) >= 2:
        if poly is not None:
            mesh2 = G.polyline_ribbon(poly, width_cm=width * 0.45, width_curve=lambda t: 0.6 + 0.6 * t, u_repeat=u_repeat)
        else:
            mesh2 = G.bezier_ribbon(cps, width_cm=width * 0.45, segs=120, width_curve=lambda t: 0.6 + 0.6 * t,
                                    u_repeat=u_repeat, jag=jag, jag_seed=jag_seed + 1)
        B.pending.append((mesh2, mat, (0.0, 0.0, 0.0), None))
    B.mb = mb
    other = [m for m in el.raw.get("motion") or [] if m.get("technique") not in ("reveal_progress", "flow_along_spline")]
    if preset.AGENT_EXT:                             # as UE: every motion but the reveal goes to the track; the ribbon turns about its own centre
        pp = poly if poly is not None else cps
        B.motion = [m for m in el.raw.get("motion") or [] if m.get("technique") != "reveal_progress"]
        B.pivot = tuple(sum(q[i] for q in pp) / len(pp) for i in range(3))
    else:
        for m in other:
            deg(el, f"运动 {m.get('technique')} 不生效(与 UE 同口径:贝塞尔条带分支 motion=[])")
    return True


def _bundle(el, B, root):
    import random as _r
    tp = el.tp
    n_str = int(tp.get("strips", 30))
    spread, length = float(tp.get("spread", 0.25)), float(tp.get("length", 1.6))
    center = tp.get("center", [0.0, 1.2, 0.0])
    width = float(tp.get("width", 0.035)) * 100.0
    for kk in tp:
        if kk not in ("strips", "spread", "length", "center", "width"):
            deg(el, f"bundle.{kk} 不生效(与 UE 同口径:条带束分支不读)")
    rnd = _r.Random(3)
    techs = [t.get("technique") for t in (el.app.get("techniques") or [])]
    params, st, lut, unm = M.technique_params(el, motion=el.raw.get("motion", []))
    params["P3"][0] = 0.0
    mot = {m.get("technique"): (m.get("params") or {}) for m in el.raw.get("motion") or []}
    rv = mot.get("reveal_progress", {}).get("mode")
    params["P4"][2] = 2.0 if rv in ("dissolve", "disappear", "vanish") else 3.0
    env = _envelope(el)
    rise = float(env.get("appearance", 0.0) or 0.0) + float(env.get("climax", 0.0) or 0.0)
    if rise > 0:
        params["P4"][1] = rise
    if params["P0"][0] == 0.0 and params["P0"][1] == 0.0:
        params["P0"][0] = 0.35
    if "iridescent" in techs:
        import colorsys
        rb = []
        for i in range(256):
            r, g, b = colorsys.hsv_to_rgb(i / 256, 0.85, 1.0)
            rb.append((int(r * 255), int(g * 255), int(b * 255)))
        lut = ("raw", rb)
        unm = [u for u in unm if u != "iridescent"]
    mb = M.MatBuilder(el, params, st, lut, unm)
    mats = []
    for g in range(4):
        p2 = list(params["P2"])
        p2[2] = 0.25 * g
        mats.append(mb.make(g, {"P2": p2}))
    base = [(-length * 0.5, -0.25, 0.0), (-length * 0.15, 0.35, 0.15), (length * 0.15, -0.35, -0.15), (length * 0.5, 0.25, 0.0)]
    for k in range(n_str):
        cps = []
        for j, (bx, by, bz) in enumerate(base):
            jit = spread * (0.4 + 0.6 * j / 3.0)
            cps.append(G.unity_to_ue_cm((center[0] + bx + (rnd.random() - 0.5) * jit, center[1] + by + (rnd.random() - 0.5) * jit,
                                         center[2] + bz + (rnd.random() - 0.5) * jit)))
        mesh = G.bezier_ribbon(cps, width_cm=width * (0.7 + 0.6 * rnd.random()), segs=48, width_curve=lambda t: 0.4 + 0.6 * math.sin(math.pi * t))
        B.pending.append((mesh, mats[k % 4], (0.0, 0.0, 0.0), None))
    B.mb = mb
    own = [m for m in el.raw.get("motion") or [] if m.get("technique") == "transform_curve"]
    B.motion = own or [{"technique": "transform_curve", "params": {"spin": 0.12}}]
    B.base = (0.0, 0.0, 0.0)
    for m in el.raw.get("motion") or []:
        if m.get("technique") not in ("transform_curve", "reveal_progress") and not _ext_on(m, _MERGED):
            deg(el, f"运动 {m.get('technique')} 不生效(与 UE 同口径:条带束只吃 transform_curve)")
    return True


def _arc_strips(el, B, root):
    tp = el.tp
    params, st, lut, unm = M.technique_params(el, motion=el.raw.get("motion", []), prim="arc")
    if params["P0"][0] == 0.0 and params["P0"][1] == 0.0:
        params["P0"][0] = 0.6
    mb = M.MatBuilder(el, params, st, lut, unm)
    mat = mb.make(0)
    count = int(tp.get("strips", 5 if el.topo_t == "bundle" else 3 if el.topo_t == "stroke_set" else 1))
    length = float(tp.get("length", 0.6))
    radius0 = float(tp.get("start_radius", tp.get("radius", 0.5)))
    mesh = G.arc(radius=radius0 * 100.0 * 0.9, width=max(6.0, length * 22.0), a0_deg=-70.0, a1_deg=70.0, segs=48)
    loc = G.unity_to_ue_cm(relations.own_position(el.tp))
    par = relations.points(el.raw, count)          # bound to a parent: one arc on each parent instance (UE 4421)
    if par is not None:
        par = par[:24]                             # as UE: a few dozen arcs are enough to read
        count = len(par)
    locs_m = []
    for k in range(count):
        yaw = 360.0 * k / max(count, 1) + 17.0 * k
        loc_k = loc
        if par is not None:
            loc_k = G.unity_to_ue_cm(par[k])
            locs_m.append(par[k])
        B.pending.append((mesh, mat, loc_k, (0.0, yaw, 25.0 * math.sin(k * 1.7))))
    relations.record(el.eid, locs_m or [relations.own_position(el.tp)])
    B.mb = mb
    B.motion = list(el.raw.get("motion") or [])
    B.base = B.pending[0][2] if B.pending else loc   # root = UE's main actor, the first arc
    if B.motion and count > 1 and not preset.AGENT_EXT:
        deg(el, "多条弧面共用一个运动轨:UE 只给主 actor 打变换键,Godot 整组一起动")
    return True


def _ext_tracks(el, B):
    """Extended preset: the transform track UE writes for every strip actor (its own motion list plus the element-level
    velocity / gravity / turbulence / gather-scatter), played by the geometry runtime."""
    from . import geometry
    from . import geometry_xform as X
    for m in B.motion:
        tn, p = m.get("technique"), (m.get("params") or {})
        if tn == "transform_curve":
            for kk in p:
                if kk not in _TC_KEYS:
                    deg(el, f"transform_curve.{kk} 不生效(与 UE 同口径:add_transform_keys 不读)")
        elif tn not in _KEYED and tn not in ("reveal_progress", "flow_along_spline"):
            deg(el, f"运动 {tn} 不生效(与 UE 同口径:add_transform_keys 不读,条带分支不处理)")
    ctx = ext.motion_ctx(el.raw)
    I = []
    for _mesh, _mat, loc, rot in B.pending:
        k = ext.ue_keys(B.motion, loc, 1.0, X.actor_readback(rot or (0.0, 0.0, 0.0)), None, B.pivot, ctx)
        I.append({"keys": [v for key in k for v in key[:7]] if k is not None else None})
    if not any(i["keys"] for i in I):
        return []
    geometry._runtime(el)
    dv, n = f"{el.n}gd", len(I)
    geometry._register_tick(el, dv)
    return [f"\tvar {dv} := {{'nodes': [" + ", ".join(B.nodes) + "], 'win': [" + ", ".join(["Vector2(-1, -1)"] * n) + "], "
            "'scl': [" + ", ".join(["Vector3(1, 1, 1)"] * n) + "], 'mot': [" + ", ".join(["{}"] * n) + "], "
            + geometry._keys_expr(I) + "'mats': [], 'envs': [], 'placed': true, 'anim': true}",
            f"\tgeo_apply({dv}, 0.0)"]


def build(el):
    B = _Build(el)
    B.pending, B.mb, B.motion, B.base, B.pivot = [], None, [], (0.0, 0.0, 0.0), None
    root = f"{el.n}root"
    tt = el.topo_t
    M.audit_unread(el)
    if tt in ("line", "mesh_surface"):
        ok = _lightning(el, B, root)
    elif tt == "spline_trajectory" and el.tp.get("helix"):
        ok = _helix(el, B, root)
    elif tt == "spline_trajectory" and el.tp.get("control_points"):
        ok = _stream(el, B, root)
    elif tt == "bundle" and int(el.tp.get("strips", 0)) >= 8:
        ok = _bundle(el, B, root)
    else:
        ok = _arc_strips(el, B, root)
    if not ok:
        return Part([], None)
    if preset.AGENT_EXT:
        B.base = (0.0, 0.0, 0.0)                    # every actor carries its own track; the root stays at the origin
    lit = B.mb.kind == "lit" or float(B.mb.params.get("FresnelGain", 0.0)) > 0.0 or float(B.mb.params.get("CapKill", 0.0)) > 0.0
    L = list(B.mb.lines)
    L += [f"\tvar {root} := Node3D.new()", f"\t{root}.position = Vector3(%.4f, %.4f, %.4f)" % G.ue_to_godot(B.base),
          f"\tctx.root.add_child({root})"]
    for mesh, mat, loc, rot in B.pending:
        local = tuple(loc[i] - B.base[i] for i in range(3))
        B.instance(mesh, mat, root, local, need_normals=lit, rot_ue=rot)
    L += B.lines
    funcs, tick = [], None
    if preset.AGENT_EXT:
        L += _ext_tracks(el, B)
    elif B.motion:
        tick, funcs = _motion_tick(el, B.motion, B.base, root)
    mats = ", ".join(B.mb.mats)
    if tick:
        add_tick(el, tick)
    entry = f"{{'node': {root}, 'type': 'strip', 'mats': [{mats}], {env_fields(el)}}}"
    return Part(L, entry, funcs)
