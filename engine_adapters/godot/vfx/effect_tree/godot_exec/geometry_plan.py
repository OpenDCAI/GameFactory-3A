# -*- coding: utf-8 -*-
"""geometry 辅助:把一个 mesh 载体元素按 UE place_element 的分支逐条复刻成「网格 + N 件实例」的摆放计划(纯 Python)。

对齐 tree_compile_agent.place_element(EXEC_V2 + dsyn 开关,AGENT_EXT / AGENT2 / AGENT4 / ASSET_SLOT 全关 = ours 终版成片的编译口径):
  · VAT 包(4444)        → 11-08 起 make_plan(vat_real=True) 只给摆放(loc / yaw / s / 运动 / 窗口),网格与顶点动画材质由 vat.py 出;
                           包源文件取不到时才退回静态代理网格 + 降级
  · 生成道具(4554)      → ctx.mesh(<道具 id>),scale = 最长边米数,ground 落地,keep_asset_material
  · single_placement(4586)→ resolve_mesh + 朝向 / 缩放 / scale_xyz / height / periodic_burst 复制 / BURST_V3 窗口
  · ring_stack(5133)     → torus 环堆(逐环随机朝向 / 转速)
  · 网格粒子(5201)       → 按发射数在拓扑上摆 N 件(同一随机种子、同一取数顺序,位置 / 朝向 / 缩放逐件与 UE 相同),
                            逐件运动(orbit / projectile_arc / tumble / velocity_direction+drag → drift)与生命窗口
随机数:与 UE 一样用 Python random.Random(seed),取数顺序逐行照抄,所以逐件结果与 UE 相同。
"""
import math
import random

from . import geometry_prims as GP
from . import preset
from . import relations
from . import geometry_xform as X
from .common import deg, f

PRIMITIVE_ALIAS = {
    "arc_ribbon": "arc", "arc": "arc", "crescent": "arc", "star": "star", "funnel": "funnel",
    "torus": "torus", "ring_mesh": "torus", "hoop": "hoop", "thin_ring": "hoop",
    "facing_plane": "facing_quad", "facing_disc": "facing_quad", "facing_quad": "facing_quad",
    "disc": "plane", "disk": "plane", "ring": "plane", "quad": "plane", "plane": "plane",
    "hemisphere": "sphere", "sphere": "sphere", "ball": "sphere",
    "box": "cube", "cube": "cube", "cylinder": "cylinder", "cone": "cone",
    "beam": "cylinder", "pillar": "cylinder", "column": "cylinder",
    "asset_mesh": "sphere",
}
FLAT_PRIMS = {"disc", "disk", "ring"}
ORIENT_FORWARD = ("outward", "inward", "velocity", "path", "camera", "world_up", "fixed")
ORIENT_UP = ("world_up", "radial", "camera", "path", "fixed")
ORIENT_PIVOT = ("center", "base", "tip")
FACING_FWD = {"velocity_aligned": "velocity", "camera_plane": "camera", "camera_position": "camera"}
TOPO_EXTRA = ("line", "spline_trajectory", "sequential", "stroke_set", "bundle", "ring_stack", "torus",
              "mesh_surface", "skinned_surface", "signed_distance_field", "depth_buffer", "point_cache_form")
TOPO_APPROX = {"mesh_surface": "近似:人台尺寸胶囊表面", "skinned_surface": "近似:人台尺寸胶囊表面",
               "signed_distance_field": "场类拓扑未实现,退成球内", "depth_buffer": "场类拓扑未实现,退成球内",
               "point_cache_form": "网格粒子上无点云资产,退成球内"}
MP_TOPOS = ("sphere", "hemisphere", "arc_circle", "cone", "torus", "box", "sequential", "cylinder") + TOPO_EXTRA
REVEAL_WINDOW_MODES = ("dissolve", "disappear", "vanish", "burst", "decay", "fade")
N_SECONDS = 3.0
VAT_RADIUS = {"goo_vat_local": 60.0, "goo_vat_metaball": 60.0, "lava_flow_vat": 180.0,
              "official_gooball_vat": 85.0}       # = UE ASSET_BANK radius_cm(goo_vat_local 没写,UE 取缺省 60);11-08 补 official(原先漏了,被当成库里没有)


class Plan:
    def __init__(self):
        self.mesh = None          # ("prim", 名, kw) / ("lib", id) / None(不出图)
        self.mat_prim = "sphere"  # 交给 materials.mesh_material 的 prim 名
        self.inst = []            # [{loc, rot, scl, mot, win, envwin}]
        self.keep_asset_mat = False
        self.made = ""


# ----------------------------------------------------------------------------- 朝向
def facing_to_orientation(el, cp):
    fb = (el.car.get("bindings") or {}).get("facing")
    if not fb or (cp or {}).get("orientation"):
        return cp
    if fb in FACING_FWD:
        cp = dict(cp)
        cp["orientation"] = {"forward": FACING_FWD[fb]}
    else:
        deg(el, f"bindings.facing={fb} 未实现,按旧朝向(与 UE 同)")
    return cp


def resolve_orientation(el, cp):
    o = dict((cp or {}).get("orientation") or {})
    fwd = o.get("forward")
    if fwd is None:
        fwd = ("outward" if cp.get("orient_outward") else "inward" if cp.get("orient_inward") else
               "path" if cp.get("orient_to_path") else "camera" if cp.get("upright") else "fixed")
    up = o.get("up") or cp.get("orient_up") or "fixed"
    pivot = o.get("pivot") or cp.get("pivot") or "center"
    for name, val, vocab in (("forward", fwd, ORIENT_FORWARD), ("up", up, ORIENT_UP), ("pivot", pivot, ORIENT_PIVOT)):
        if val not in vocab:
            deg(el, f"orientation.{name} 未知词 {val},退到默认(与 UE 同)")
            fwd, up, pivot = (fwd if name != "forward" else "fixed"), (up if name != "up" else "fixed"), (pivot if name != "pivot" else "center")
    return {"forward": fwd, "up": up, "pivot": pivot,
            "roll_deg": float(o.get("roll_deg", cp.get("roll_deg", 0.0))),
            "yaw_jitter_deg": float(o.get("yaw_jitter_deg", cp.get("yaw_random_deg", 0.0))),
            "roll_jitter_deg": float(o.get("roll_jitter_deg", cp.get("roll_random_deg", 0.0))),
            "follow": bool(o.get("follow", True))}


# ----------------------------------------------------------------------------- 运动 → 逐件变换参数(add_transform_keys 的输入)
def motion_params(motion, base_loc):
    """motion 列表(UE 那份,含逐件改写)→ 运行时字典;没有变换运动返回 {}。base_loc:UE cm。"""
    spin = pulse = 0.0
    axis = "yaw"
    grow = swing = drift = orbit = arc = None
    decay = 0.0
    for m in motion:
        t = m.get("technique")
        p = m.get("params") or {}
        if t == "orbit":
            orbit = p
        if t == "transform_curve":
            spin = f(p, "spin")
            axis = str(p.get("spin_axis", "yaw"))
            pulse = f(p, "pulse")
            grow, swing, drift = p.get("grow"), p.get("swing"), p.get("drift")
            decay = f(p, "drift_decay")
        if t == "projectile_arc":
            arc = p
    if spin == 0.0 and pulse == 0.0 and arc is None and grow is None and swing is None and drift is None and orbit is None:
        return {}
    out = {}
    if spin:
        out["spin"], out["axis"] = spin, axis
    if pulse:
        out["pulse"] = pulse
    if isinstance(grow, dict):
        out["grow"] = {k: grow[k] for k in ("from", "to", "duration", "delay", "ease") if k in grow}
    if isinstance(swing, dict):
        out["swing"] = {k: swing[k] for k in ("deg", "period", "axis") if k in swing}
    if isinstance(drift, (list, tuple)) and len(drift) == 3:
        out["drift"] = X.u2ue_cm(drift, 100.0)
        out["decay"] = decay
    if orbit is not None:
        c = orbit.get("center", [0.0, 0.0, 0.0])
        cc = X.u2ue_cm(c)
        vertical = orbit.get("plane", "xz") == "xy"
        odx, ody = (base_loc[1] - cc[1], base_loc[2] - cc[2]) if vertical else (base_loc[0] - cc[0], base_loc[1] - cc[1])
        out["orbit"] = {"vertical": vertical, "cx": cc[1] if vertical else cc[0], "cy": cc[2] if vertical else cc[1],
                        "r": math.hypot(odx, ody), "a0": math.atan2(ody, odx),
                        "w": (2.0 * math.pi / max(f(orbit, "period", 1.5), 0.05)) * (-1.0 if orbit.get("clockwise") else 1.0),
                        "bob": f(orbit, "bob") * 100.0, "inward": f(orbit, "inward") * 100.0, "face": bool(orbit.get("face_radial"))}
    if arc is not None and arc.get("start") is not None:
        out["arc"] = {"start": X.u2ue_cm(arc["start"]), "flight": f(arc, "duration", 1.2), "lift": f(arc, "arc_height") * 100.0,
                      "delay": f(arc, "delay")}
    return out


def _env(el):
    return (el.raw.get("phase") or {}).get("envelope") or {}


def _tot(env):
    return sum(f(env, k) for k in ("appearance", "climax", "sustain", "dissipation"))


def _inst(loc, rot, scl, motion, win=None, envwin=None):
    """envwin = (Start, Dur):UE 逐 actor MIC 的 P4.x / P4.y(stagger / periodic_burst 时每件自己的材质时间轴);None = 用元素包络。"""
    return {"loc": tuple(loc), "rot": X.actor_readback(rot), "scl": tuple(scl), "mot": motion_params(motion, loc),
            "win": win, "envwin": envwin}


# ----------------------------------------------------------------------------- 网格解析
def lib_mesh(el, rel):
    """仓库相对网格路径 → ("lib", id, UE 局部 cm 包围盒角点);GLB 不在库里返回 None 并记降级。"""
    lid = GP.lib_id_for(rel)
    pts = GP.lib_bounds_ue(lid)
    if pts is None and rel.replace("\\", "/").startswith(GP.GEN_PREFIX):
        # 库里没有 <ref>.glb 时,geometry_convert 把生成道具复制成 gx_<ref>.glb(与单件生成道具那条路同)
        lid = "gx_" + lid
        pts = GP.lib_bounds_ue(lid)
    if pts is None:
        deg(el, f"网格 {rel} 没有转换出舞台库 GLB({lid}.glb,run_trees.py 先跑 godot_exec/geometry_convert.py),退成 sphere")
        return None
    return ("lib", lid, pts)


def resolve_mesh(el, prim, caps=True, twist=0.0):
    """已经过别名表的 prim(或 fbx:路径)→ (mesh 描述, UE 局部包围点)。对齐 tree_compile_agent.resolve_mesh。"""
    if isinstance(prim, str) and prim.startswith("fbx:"):
        r = lib_mesh(el, prim[4:])
        if r is not None:
            return ("lib", r[1]), r[2]
        prim = "sphere"
    kw = {}
    if prim in ("cylinder", "cone"):
        kw["caps"] = caps
    if prim == "funnel":
        kw["twist"] = twist
    if prim not in GP.GENERATORS:
        prim = "sphere"
    return ("prim", prim, kw), GP.prim_bounds_ue(prim, **kw)


def deref_mesh(el, prim_raw):
    """`mesh:` 闭词表 → `fbx:<路径>`(解不出 → sphere 并降级),与 UE MESHREF_PATCH 同。"""
    if isinstance(prim_raw, str) and prim_raw.startswith("mesh:"):
        rel, why = GP.resolve_mesh_ref(prim_raw, f"{el.item.get('id') or el.tree.get('effect_id') or '?'}/{el.eid}")
        if rel is None:
            deg(el, why + "(与 UE 同,退成 sphere)")
            return "sphere"
        return "fbx:" + rel
    return prim_raw


# ----------------------------------------------------------------------------- 主入口
UE_ZERO_NORMAL_PRIMS = ("facing_quad", "arc", "star", "funnel", "torus", "hoop")   # built procedurally in UE, no normals


def make_plan(el, vat_real=False):
    P = _make_plan(el, vat_real)
    m = P.mesh
    el.ue_zero_n = bool(m and m[0] == "prim" and m[1] in UE_ZERO_NORMAL_PRIMS)     # read by materials.mesh_material
    return P


def _make_plan(el, vat_real=False):
    """vat_real=True:VAT 包按真资产摆放(vat.build 出顶点动画网格,缩放 = UE 的 s,不乘代理系数、不记降级);
    False:旧的静态代理(vat.build 取不到包源文件时的退路)。"""
    P = Plan()
    cp = el.cp
    tp = el.tp or {}
    topo_t = el.topo_t or "single_placement"
    if topo_t in TOPO_APPROX:
        deg(el, f"spawn.topology={topo_t} {TOPO_APPROX[topo_t]}(与 UE 同)")
    pos = tp.get("position") or tp.get("center") or [0.0, 1.0, 0.0]
    loc = X.u2ue_cm(pos)
    scale = f(cp, "scale", 0.5)
    env = _env(el)
    motion = el.raw.get("motion") or []
    assets = el.raw.get("assets") or []

    # ---- VAT 包 ----
    vat = [a for a in assets if a.get("kind") == "vat_bundle"]
    if vat or any(m.get("technique") == "vat_baked" for m in motion):
        ref = vat[0].get("ref", "goo_vat_local") if vat else "goo_vat_local"
        if ref.startswith("fluid:"):
            rad, prox = 180.0, "fluid_sheet"
        elif ref.startswith("airblob:"):
            rad, prox = 50.0, "sphere"
        elif ref in VAT_RADIUS:
            rad, prox = VAT_RADIUS[ref], ("fluid_sheet" if ref == "lava_flow_vat" else "sphere")
        else:
            deg(el, f"vat_bundle {ref} 在本地资产库里没有,也没有替身(与 UE 同,不出图)")
            return P
        s = max(0.3, scale * 100.0 / rad)
        k = 1.0 if vat_real else (rad / 50.0 if prox == "sphere" else 1.0)                     # 代理球 r=50 cm,按包的半径放大
        win = None
        st, tot = f(env, "start"), _tot(env)
        if preset.CARD_ENV_END and not ref.startswith("fluid:") and f(env, "cycle") <= 0.0 and tot > 0.0 and (st > 0.03 or st + tot < N_SECONDS - 0.05):
            win = (st, st + tot)
        P.mesh, P.mat_prim = ("prim", prox, {}), "sphere"
        P.inst = [_inst(loc, (0.0, 0.0, f(cp, "yaw_deg")), (s * k, s * k, s * k), [m for m in motion if m.get("technique") != "vat_baked"], win)]
        if vat_real:
            P.vat_ref, P.made = ref, f"vat-mesh({ref})"
            return P
        P.made = f"vat-proxy({ref})"
        deg(el, f"VAT 包 {ref} 未实现(Godot 侧没有该烘焙网格与顶点动画 / 流体材质),用静态代理{'贴地薄片(场范围 2.0×3.6 m 的 0.6 倍)' if prox == 'fluid_sheet' else '球'}"
                f"按 UE 同尺寸、同位置、同 yaw 顶替")
        return P

    # ---- 生成道具 ----
    gen = [a for a in assets if a.get("kind") in ("mesh", "generated_mesh")]
    if topo_t == "single_placement" and gen:
        ref = str(gen[0].get("ref"))
        lid = ref if GP.glb_bounds(ref) is not None else ("gx_" + ref if GP.glb_bounds("gx_" + ref) is not None else None)
        if lid is None:
            deg(el, f"生成道具 {ref} 不在舞台素材库,退回基元 mesh(与 UE 道具不可用时同)")
        else:
            lo, hi = GP.glb_bounds(lid)
            ext_ue = [(hi[0] - lo[0]) * 50.0, (hi[2] - lo[2]) * 50.0, (hi[1] - lo[1]) * 50.0]     # UE 半长 cm
            longest = 2.0 * max(max(ext_ue), 1e-3)
            s = f(cp, "scale", scale) * 100.0 / longest
            place = list(loc)
            if cp.get("ground", False):
                bmin_z = lo[1] * 100.0                                                       # UE 包围盒底(cm)
                place[2] = loc[2] - bmin_z * s
            P.mesh, P.mat_prim = ("lib", lid), "mesh"
            P.keep_asset_mat = bool(((el.app.get("params") or {}).get("keep_asset_material", True)))
            P.inst = [_inst(place, (f(cp, "roll_deg"), f(cp, "pitch_deg"), f(cp, "yaw_deg")), (s, s, s), motion)]
            P.made = f"gen-mesh({lid})"
            return P

    # ---- 单件 ----
    if topo_t == "single_placement":
        relations.record(el.eid, [relations.own_position(tp)])        # one instance point, also for periodic_burst (as in UE)
        prim_raw = deref_mesh(el, cp.get("primitive", "sphere"))
        is_fbx = isinstance(prim_raw, str) and prim_raw.startswith("fbx:")
        prim = prim_raw if is_fbx else PRIMITIVE_ALIAS.get(prim_raw)
        if prim is None:
            deg(el, f"基元 {prim_raw} 没有别名映射,退成 sphere(与 UE 同)")
            prim = "sphere"
        mesh, pts = resolve_mesh(el, prim, caps=False, twist=f(cp, "twist"))           # 单件圆柱 / 圆锥 / 漏斗 UE 设 CapKill=1:不建端盖
        if mesh[0] == "prim" and is_fbx:
            prim = "sphere"
        rot = (f(cp, "roll_deg"), f(cp, "pitch_deg"), f(cp, "yaw_deg"))
        upright = cp.get("upright") or resolve_orientation(el, cp)["forward"] == "camera" or \
            (prim == "plane" and prim_raw not in FLAT_PRIMS and loc[2] > 40.0)
        if prim == "plane" and upright:
            mesh, pts = ("prim", "facing_quad", {}), GP.prim_bounds_ue("facing_quad")
        s = scale * 2.0 if prim == "arc" else scale * 100.0 / 50.0
        if mesh[0] == "lib":
            s = scale * 100.0 / (2.0 * X.mesh_frame(pts)["half_len"])
        if prim in ("cylinder", "cone", "funnel") and cp.get("height") is not None:
            scl = (scale * 2.0, scale * 2.0, f(cp, "height", scale * 4.0))
        else:
            scl = (s, s, s)
            sx = cp.get("scale_xyz")
            if isinstance(sx, list) and len(sx) == 3:
                scl = (s * float(sx[2]), s * float(sx[0]), s * float(sx[1]))      # Unity x 右 / y 上 / z 前 → UE y / z / x
        P.mesh, P.mat_prim = mesh, prim_raw
        rate0 = el.rate or {}
        st0 = f(env, "start")
        if rate0.get("technique") == "periodic_burst":
            period = 1.0 / max(f(rate0, "per_second", 1.0), 1e-3)
            reps = int(rate0.get("count", max(1, int(3.0 / max(period, 0.1)))))
            life_p = f(rate0, "lifetime", period)
            for k in range(reps):
                mm = []
                for m in motion:
                    m2 = dict(m, params=dict(m.get("params") or {}))
                    if m2.get("technique") == "transform_curve" and m2["params"].get("grow"):
                        g = dict(m2["params"]["grow"])
                        g["delay"] = st0 + k * period
                        m2["params"]["grow"] = g
                    mm.append(m2)
                P.inst.append(_inst(loc, rot, scl, mm, (st0 + k * period, st0 + k * period + life_p), (st0 + k * period, life_p)))
            P.made = f"mesh periodic x{reps}"
            return P
        win = None
        modes = [(m.get("params") or {}).get("mode") for m in motion if m.get("technique") == "reveal_progress"]
        if st0 > 0.0 and any(md in REVEAL_WINDOW_MODES for md in modes):
            tot = _tot(env)
            win = (st0, st0 + (tot if tot > 0 else 9.0) + 0.1)
        P.inst = [_inst(loc, rot, scl, motion, win)]
        P.made = "mesh"
        return P

    # ---- ring_stack:torus 环堆 ----
    if topo_t == "ring_stack":
        n_ring = max(1, int(f(tp, "rings", 24)))
        height = f(tp, "height", 3.8)
        r_b, r_t, ppow = f(tp, "radius_bottom", 0.25), f(tp, "radius_top", 1.8), f(tp, "profile_pow", 1.4)
        center = tp.get("center", [0.0, 0.0, 0.0])
        overlap, tilt = f(tp, "overlap", 1.4), f(tp, "tilt_deg", 5.0)
        spin_jit = f(tp, "spin_jitter", 0.35)
        rnd = random.Random(int(f(tp, "seed", 11)))
        base_spin = 0.0
        for m in motion:
            if m.get("technique") == "transform_curve":
                base_spin = f(m.get("params"), "spin")
        step_m = height / max(n_ring - 1, 1)
        tile_jit, ero_top = f(tp, "tile_jitter", 0.5), tp.get("erosion_top")
        P.ring_mat = []
        for i in range(n_ring):
            h = i / max(n_ring - 1, 1)
            r_m = r_b + (r_t - r_b) * (h ** ppow)
            # 逐环材质(UE 5175–5181,同序取数):P2.y 平铺 × (1 + tile_jitter·(2r−1))、P2.z LutShift + 0.06r、
            # P1.y 侵蚀 = base→erosion_top 随高度插值 + 0.04·(2r−1),夹到 [0, 0.95](11-08 合并补;原先各环共用一份材质)
            r1, r2, r3 = rnd.random(), rnd.random(), rnd.random()
            P.ring_mat.append({"tile_k": 1.0 + tile_jit * (2.0 * r1 - 1.0), "lut_add": 0.06 * r2, "h": h,
                               "ero_top": None if ero_top is None else float(ero_top), "ero_j": 0.04 * (2.0 * r3 - 1.0)})
            loc_i = X.u2ue_cm((float(center[0]), float(center[1]) + h * height, float(center[2])))
            rot_i = (tilt * (2.0 * rnd.random() - 1.0), tilt * (2.0 * rnd.random() - 1.0), 360.0 * rnd.random())
            sxy = r_m * 100.0 / 50.0
            sz = overlap * step_m * 100.0 / 24.0 if n_ring > 1 else sxy * 0.3
            mm = [dict(m, params=dict(m.get("params") or {})) for m in motion]
            for m in mm:
                if m.get("technique") == "transform_curve":
                    m["params"]["spin"] = base_spin * (1.0 + spin_jit * (2.0 * rnd.random() - 1.0))
            P.inst.append(_inst(loc_i, rot_i, (sxy, sxy, sz), mm))
        P.mesh, P.mat_prim = ("prim", "torus", {}), "funnel"
        P.made = f"ring-stack x{n_ring}"
        return P

    # ---- 网格粒子 ----
    if topo_t in MP_TOPOS:
        return _mesh_particles(el, P, topo_t, tp, env, motion)

    deg(el, f"载体 mesh / 拓扑 {topo_t} UE 执行器不处理(不出图),Godot 同样不出图")
    return P


def sample_topology_point(topo_t, tp, center, rnd, k, n):
    """tree_compile_agent.sample_topology_point(AGENT_EXT 关)逐行复刻。"""
    tp = tp or {}
    cx, cy, cz = (float(x) for x in (center or [0.0, 1.0, 0.0]))
    t = (k + rnd.random()) / max(n, 1)
    if topo_t == "line":
        a = tp.get("from") or [cx - 1.0, cy, cz]
        b = tp.get("to") or [cx + 1.0, cy, cz]
        p = tuple(float(a[i]) + (float(b[i]) - float(a[i])) * t + (rnd.random() - 0.5) * 0.03 for i in range(3))
        return p, tuple(float(b[i]) - float(a[i]) for i in range(3))
    if topo_t in ("spline_trajectory", "sequential"):
        cps = tp.get("control_points")
        if isinstance(cps, list) and len(cps) >= 4:
            cps = [tuple(float(x) for x in c) for c in cps[:4]]
            p = _bez(cps, t)
            q = _bez(cps, min(1.0, t + 0.01))
            return p, tuple(q[i] - p[i] for i in range(3))
        hx = tp.get("helix") or {}
        r = float(hx.get("radius", tp.get("radius", 0.5)))
        h = float(hx.get("height", 1.4))
        turns = float(hx.get("turns", 1.5))
        a = 2 * math.pi * turns * t
        return (cx + r * math.cos(a), cy + h * t, cz + r * math.sin(a)), (-math.sin(a), h / max(turns, 0.1), math.cos(a))
    if topo_t in ("stroke_set", "bundle"):
        ns = max(1, int(tp.get("strips", 5)))
        s_i = k % ns
        rs = random.Random(1000 + s_i)
        spread = float(tp.get("spread", tp.get("start_radius", 0.3)))
        a0 = 2 * math.pi * s_i / ns + rs.random() * 0.5
        start = (cx + spread * 0.3 * math.cos(a0), cy, cz + spread * 0.3 * math.sin(a0))
        dvec = (spread * math.cos(a0), 1.0, spread * math.sin(a0))
        L = float(tp.get("length", 1.2))
        nrm = math.sqrt(sum(x * x for x in dvec)) or 1.0
        u = rnd.random()
        return tuple(start[i] + dvec[i] / nrm * L * u for i in range(3)), dvec
    if topo_t == "ring_stack":
        rings = max(1, int(tp.get("rings", 4)))
        i = k % rings
        h = i / max(rings - 1, 1)
        rb = float(tp.get("radius_bottom", tp.get("radius", 0.6)))
        rt = float(tp.get("radius_top", rb * (1.0 - float(tp.get("taper", 0.0)))))
        r = rb + (rt - rb) * h
        a = 2 * math.pi * rnd.random()
        return (cx + r * math.cos(a), cy + float(tp.get("height", 1.0)) * h, cz + r * math.sin(a)), (math.cos(a), 0.0, math.sin(a))
    if topo_t == "torus":
        R = float(tp.get("radius", 0.8))
        tube = float(tp.get("tube", R * 0.15))
        th, ph = 2 * math.pi * rnd.random(), 2 * math.pi * rnd.random()
        rr = R + tube * math.cos(ph)
        return (cx + rr * math.cos(th), cy + tube * math.sin(ph), cz + rr * math.sin(th)), (math.cos(th), 0.0, math.sin(th))
    if topo_t in ("mesh_surface", "skinned_surface"):
        a = 2 * math.pi * rnd.random()
        y = 0.1 + 1.6 * rnd.random()
        r = 0.22 if y > 1.45 else 0.2
        return (r * math.cos(a), y, r * math.sin(a)), (math.cos(a), 0.0, math.sin(a))
    r = float(tp.get("radius", 0.5)) * rnd.random() ** (1.0 / 3.0)
    th, ph = 2 * math.pi * rnd.random(), math.acos(2 * rnd.random() - 1)
    d = (math.sin(ph) * math.cos(th), math.cos(ph), math.sin(ph) * math.sin(th))
    return (cx + r * d[0], cy + r * d[1], cz + r * d[2]), d


def _bez(cps, t):
    a, b, c, d = cps[0], cps[1], cps[2], cps[3]
    u = 1.0 - t
    return tuple(u ** 3 * a[i] + 3 * u * u * t * b[i] + 3 * u * t * t * c[i] + t ** 3 * d[i] for i in range(3))


def _mesh_particles(el, P, topo_t, tp, env, motion):
    """MESH_PARTICLE_V2 逐行复刻(tree_compile_agent 5201–5438)。"""
    rate = el.rate or {}
    count = int(rate.get("count", 24))
    if count > 600:
        deg(el, f"spawn.rates count {count} 超出网格粒子上限,近似为 600(与 UE 同)")
        count = 600
    rad = f(tp, "radius", 0.4)
    center = tp.get("center", [0.0, 1.0, 0.0])
    cpp = facing_to_orientation(el, el.cp)
    drop_scale = f(cpp, "scale", 0.05)
    rnd = random.Random(int(f(tp, "seed", 23)))
    praw = deref_mesh(el, cpp.get("primitive", "sphere"))
    is_fbx = isinstance(praw, str) and praw.startswith("fbx:")
    prim = praw if is_fbx else PRIMITIVE_ALIAS.get(praw, "sphere")
    ORI = resolve_orientation(el, cpp)
    if prim == "plane" and ORI["forward"] == "camera":
        prim = "facing_quad"
    mesh, pts_b = resolve_mesh(el, prim, caps=True, twist=f(cpp, "twist"))
    mf = X.mesh_frame(pts_b) if mesh[0] == "lib" else None
    if is_fbx and mf is None:
        prim = "sphere"
    P.mesh, P.mat_prim = mesh, praw
    scale_xyz = cpp.get("scale_xyz")
    orient_up, pivot = ORI["up"], ORI["pivot"]
    yaw_rand, roll_rand = ORI["yaw_jitter_deg"], ORI["roll_jitter_deg"]
    upright = ORI["forward"] == "camera"
    orient_out, orient_in = ORI["forward"] == "outward", ORI["forward"] == "inward"
    orient_path = ORI["forward"] in ("path", "velocity")
    stagger, life = f(cpp, "stagger"), f(cpp, "life")
    start0 = f(env, "start")
    pts = []
    par = relations.points(el.raw, count)                   # bound to a parent: one piece on each parent instance (UE 4865)
    if par is not None:
        for q in par:
            pts.append((q, tuple(q[i] - float(center[i]) for i in range(3))))
    elif topo_t == "sequential":
        cps = tp.get("control_points") or [[-1.0, 1.0, 0.0], [-0.3, 1.4, 0.3], [0.3, 1.4, -0.3], [1.0, 1.0, 0.0]]
        cps = [tuple(float(x) for x in c) for c in cps]
        if len(cps) < 4:
            deg(el, "sequential 控制点不足 4 个,UE 取前 4 个会出错;按默认样条")
            cps = [(-1.0, 1.0, 0.0), (-0.3, 1.4, 0.3), (0.3, 1.4, -0.3), (1.0, 1.0, 0.0)]
        for k in range(count):
            t = k / max(count - 1, 1)
            p = _bez(cps, t)
            p2 = _bez(cps, min(1.0, t + 0.01))
            pts.append((p, tuple(p2[i] - p[i] for i in range(3))))
    else:
        for k in range(count):
            u, v = rnd.random(), rnd.random()
            if topo_t in ("sphere", "hemisphere"):
                th, ph = 2 * math.pi * u, math.acos(2 * v - 1)
                rr = rad * (0.9 + 0.5 * rnd.random())
                px = center[0] + rr * math.sin(ph) * math.cos(th)
                py = center[1] + rr * math.cos(ph) * (0.6 if topo_t == "hemisphere" else 1.0)
                pz = center[2] + rr * math.sin(ph) * math.sin(th)
                if topo_t == "hemisphere":
                    py = center[1] + abs(py - center[1])
                d = (px - center[0], py - center[1], pz - center[2])
            elif topo_t == "arc_circle":
                th = 2 * math.pi * u
                rr = rad * (0.9 + 0.5 * rnd.random())
                px, py, pz = center[0] + rr * math.cos(th), center[1], center[2] + rr * math.sin(th)
                d = (math.cos(th), 0.0, math.sin(th))
                if tp.get("plane", "xz") == "xy":
                    px, py, pz = center[0] + rr * math.cos(th), center[1] + rr * math.sin(th), center[2]
                    d = (math.cos(th), math.sin(th), 0.0)
            elif topo_t == "cone":
                hgt = f(tp, "height", rad)
                th = 2 * math.pi * u
                tt = 0.35 + 0.65 * v
                rr = rad * tt
                px, py, pz = center[0] + rr * math.cos(th), center[1] + hgt * tt, center[2] + rr * math.sin(th)
                d = (rr * math.cos(th), hgt * tt, rr * math.sin(th))
            elif topo_t == "torus":
                tube = f(tp, "tube", rad * 0.15)
                th, ph = 2 * math.pi * u, 2 * math.pi * v
                rr = rad + tube * math.cos(ph)
                px, py, pz = center[0] + rr * math.cos(th), center[1] + tube * math.sin(ph), center[2] + rr * math.sin(th)
                d = (math.cos(th), 0.0, math.sin(th))
            elif topo_t == "cylinder":
                th = 2 * math.pi * u
                rr = rad * math.sqrt(rnd.random())
                px, py, pz = center[0] + rr * math.cos(th), center[1] + (v - 0.5) * f(tp, "height", 0.4), center[2] + rr * math.sin(th)
                d = (math.cos(th), 0.0, math.sin(th))
            elif topo_t in TOPO_EXTRA:
                (px, py, pz), d = sample_topology_point(topo_t, tp, center, rnd, k, count)
            else:
                size = tp.get("size", [2.0, 1.0, 2.0])
                px = center[0] + (u - 0.5) * float(size[0])
                py = center[1] + (v - 0.5) * float(size[1])
                pz = center[2] + (rnd.random() - 0.5) * float(size[2])
                d = None
            pts.append(((px, py, pz), d))
    relations.record(el.eid, [p for p, _ in pts])
    tot_life = life if life > 0 else max(0.5, f(env, "appearance", 0.3) + f(env, "climax", 0.3) + f(env, "sustain", 1.0) + f(env, "dissipation", 0.3))
    inst = []
    for k, (p, d) in enumerate(pts):
        loc_k = X.u2ue_cm(p)
        if upright:
            rot_k = (roll_rand * (rnd.random() - 0.5), 0.0, 0.0)
            rot_k = (rot_k[0], 0.0, yaw_rand * (rnd.random() - 0.5))
        elif (orient_out or orient_in or orient_path) and d is not None:
            dv = X.u2ue_cm(d, 100.0)
            fwd = (-dv[0], -dv[1], -dv[2]) if orient_in else dv
            rot_k = X.make_rot_from_zx(fwd, (0.0, 0.0, 1.0)) if orient_up == "world_up" else X.make_rot_from_z(fwd)
        else:
            rot_k = (0.0, 0.0, yaw_rand * rnd.random())
        if mf is not None:
            rot_k = X.compose(mf["pre_rot"], rot_k)
        if ORI["roll_deg"]:
            rot_k = X.compose((ORI["roll_deg"], 0.0, 0.0), rot_k)
        jit_s = 0.6 + 0.8 * rnd.random()
        sc = drop_scale * jit_s * 100.0 / mf["half_len"] * 0.5 if mf is not None else drop_scale * jit_s * 100.0 / 50.0
        if pivot == "base" and d is not None and not orient_in:
            gap = (mf["base_gap"] if mf is not None else 50.0) * sc
            dvn = X.u2ue_cm(d, 100.0)
            nd = math.sqrt(sum(x * x for x in dvn)) or 1.0
            loc_k = tuple(loc_k[i] + dvn[i] / nd * gap for i in range(3))
        scl = (sc, sc, sc)
        if scale_xyz and mf is None:
            jit = 0.8 + 0.4 * rnd.random()
            scl = (float(scale_xyz[0]) * jit, float(scale_xyz[1]) * jit, float(scale_xyz[2]) * jit)
        win = (start0 + k * stagger, start0 + k * stagger + (life if life > 0 else 9.0)) if stagger > 0.0 else None
        inst.append([loc_k, rot_k, scl, win, (start0 + k * stagger, tot_life) if stagger > 0.0 else None])
    # 逐件运动(rnd2 = Random(29),取数顺序同 UE)
    mots = {m.get("technique"): (m.get("params") or {}) for m in motion}
    own = [m for m in motion if m.get("technique") in ("orbit", "transform_curve", "projectile_arc")]
    tumble, vel, drag = mots.get("tumble"), mots.get("velocity_direction"), mots.get("drag")
    rnd2 = random.Random(29)
    for k in range(len(inst)):
        mm, tc = [], None
        for m in own:
            m2 = dict(m, params=dict(m.get("params") or {}))
            if m2.get("technique") == "orbit" and (orient_out or orient_in) and ORI["follow"]:
                m2["params"]["face_radial"] = True
            if m2.get("technique") == "projectile_arc":
                stag = f(m2["params"], "stagger")
                m2["params"]["delay"] = f(m2["params"], "delay") + stag * rnd2.random()
            if m2.get("technique") == "transform_curve":
                tc = m2
            mm.append(m2)
        if tumble is not None or vel is not None:
            if tc is None:
                tc = {"technique": "transform_curve", "params": {}}
                mm.append(tc)
            if tumble is not None:
                rate_t = f(tumble, "rate", 0.6)
                tc["params"]["spin"] = rate_t * (0.5 + rnd2.random()) * (1 if rnd2.random() < 0.5 else -1)
                tc["params"]["spin_axis"] = tumble.get("axis") or rnd2.choice(["roll", "pitch", "yaw"])
            if vel is not None:
                up, dn, side = f(vel, "up"), f(vel, "down"), f(vel, "side")
                jx = side * (2.0 * rnd2.random() - 1.0) + f(vel, "wind") * (0.6 + 0.8 * rnd2.random())
                dr = [jx, (up - dn) * (0.7 + 0.6 * rnd2.random()), side * (2.0 * rnd2.random() - 1.0)]
                radial = f(vel, "radial")
                if radial != 0.0 and k < len(pts) and pts[k][1] is not None:
                    dvec = pts[k][1]
                    nrm = math.sqrt(sum(x * x for x in dvec)) or 1.0
                    jr = radial * (0.7 + 0.6 * rnd2.random())
                    dr = [dr[i] + dvec[i] / nrm * jr for i in range(3)]
                tc["params"]["drift"] = dr
                if drag is not None:
                    tc["params"]["drift_decay"] = f(drag, "strength", 0.8)
        if stagger > 0.0 and tc is not None and tc["params"].get("grow"):
            g = dict(tc["params"]["grow"])
            g["delay"] = start0 + k * stagger
            tc["params"]["grow"] = g
        if not mm and k == 0:                               # UE:第 0 件没有运动时给 pulse 0.25 的默认变换
            mm = [{"technique": "transform_curve", "params": {"pulse": 0.25}}]
        loc_k, rot_k, scl, win, ew = inst[k]
        P.inst.append(_inst(loc_k, rot_k, scl, mm, win, ew))
    if not any(i["win"] for i in P.inst) and start0 > 0.0:
        modes = [(m.get("params") or {}).get("mode") for m in motion if m.get("technique") == "reveal_progress"]
        if any(md in REVEAL_WINDOW_MODES for md in modes):
            tot = _tot(env)
            for i in P.inst:
                i["win"] = (start0, start0 + (tot if tot > 0 else 9.0) + 0.1)
    P.made = f"mesh-particles x{len(P.inst)}"
    return P
