# -*- coding: utf-8 -*-
"""Spawning (count, lifetime, topology) and motion, with the same semantics as the UE executor."""
import math

from . import emission_gd as G
from . import emission_ue as U
from . import ext
from . import preset
from .common import Part, add_tick, deg, f

HANDLED_MOTION = ("velocity_direction", "turbulence", "drag", "orbit", "transform_curve", "force", "projectile_arc", "tumble",
                  "gather_scatter", "reveal_progress")
MATERIAL_MOTIONS = ("reveal_progress",)
STRIP_MOTIONS = ("flow_along_spline",)


def _deg(el, msg):
    key = "_em_seen"
    seen = el.__dict__.setdefault(key, set())
    if msg not in seen:
        seen.add(msg)
        deg(el, msg)


def _ue_same(el, msg):
    _deg(el, "[UE同] " + msg)


def _rate(el):
    rates = (el.raw.get("spawn") or {}).get("rates") or []
    if len(rates) > 1:
        _ue_same(el, f"spawn.rates 有 {len(rates)} 条,UE 执行器只读第 1 条,Godot 同")
    return rates[0] if rates else {}


def _route(el):
    if el.topo_car == "light":
        return "light"
    if el.kind == "mesh" and el.rate.get("technique") == "burst" and int(f(el.rate, "count", 1)) == 1 and el.topo_t in ("single_placement", None):
        return "single"
    return "particles"


def _plan(el):
    if hasattr(el, "_em"):
        return el._em
    raw, tp = el.raw, el.tp or {}
    topo_t = el.topo_t or "single_placement"
    _rate(el)
    car = el.topo_car
    plan = {"kind": None, "degs": []}
    if car == "mesh":
        rt = el.rate.get("technique")
        if topo_t == "single_placement":
            if rt == "periodic_burst":
                inst, em, d = U.periodic_instances(raw, tp)
            else:
                inst, em, d = U.single_placement_instance(raw, tp)
                if int(f(el.rate, "count", 1)) != 1 or rt not in ("burst", None):
                    d = d + [f"[UE同] single_placement 网格的 rates({rt}, count={el.rate.get('count')})UE 只放一件"]
            d += U.elem_motion_degs(raw, single=True)
        elif topo_t == "ring_stack":
            inst, em, d = U.ring_stack_instances(raw, tp)
            d += U.elem_motion_degs(raw, single=True)
        else:
            inst, em, d = U.mesh_instances(raw, topo_t, tp)
            d += U.elem_motion_degs(raw, single=False)
        plan.update(kind="mesh", inst=inst, em=em)
        plan["degs"] += d
    elif car in ("billboard", "strip", None) or car not in ("mesh", "light"):
        if car not in ("billboard", "strip"):
            plan["degs"].append(f"载体 {car} 按 billboard 卡片发射(UE 该载体分支不同)")
        form_asset, _ = U.pcache_file(raw)
        if car == "billboard" and (topo_t == "point_cache_form" or form_asset is not None):
            spec, d = U.pcache_spec(raw)
            plan["degs"] += d
            if spec is None:
                plan.update(kind="none")
            else:
                plan.update(kind="card", spec=spec)
        else:
            reuse = (el.cp or {}).get("reuse") or (raw.get("params") or {}).get("reuse")
            if reuse == "library":
                plan["degs"].append("reuse=library:UE 从 v0 库检索 Niagara 系统,Godot 没有该库,按树生成卡片")
            spec, d = U.card_spec(raw, topo_t, tp)
            d = _exact_content_scale(el, spec, d)
            plan["degs"] += d
            if car == "billboard":
                ncls, _skip = U.niagara_class(raw, topo_t, tp)
                if ncls:
                    from . import emission_niagara as N
                    spec, nd = N.template_spec(el, spec, ncls, topo_t, tp)
                    plan["degs"] += nd
            plan.update(kind="card", spec=spec)
    el._em = plan
    return plan


def _exact_content_scale(el, spec, degs):
    approx = [x for x in degs if "没写序号" in x and "内容放大" in x]
    if not approx or not el.tree.get("_ue_effect_id"):
        return degs
    try:
        from . import materials as M
        tex = U.card_tex(el.raw)
        path = M.U.resolve_texture_ref(tex, M._seed(el), [])
        if path:
            spec["cscale"] = M.U.tex_content(path)
            return [x for x in degs if x not in approx]
    except Exception:                                            # noqa: BLE001
        pass
    return degs


def _build(el):
    p = _plan(el)
    if "code" not in p:
        if p["kind"] == "card" and p["spec"]["mode"] == "niagara":
            from . import emission_niagara as N
            p["code"], p["data"], p["n"] = N.build(el, p["spec"]["niagara"], f(el.cp, "size", 0.1) if el.topo_car == "billboard" else 0.1)
        elif p["kind"] == "card":
            p["code"], p["data"], p["n"] = G.card_shader(p["spec"], el.pos)
        elif p["kind"] == "mesh":
            p["code"], p["data"], p["n"] = G.mesh_shader(p["inst"], p["em"], el.pos)
        else:
            p["code"], p["data"], p["n"] = G.card_shader(_empty_spec(), el.pos)
    return p


def _motion_degs(el, handled_here):
    if (getattr(el, "_em", None) or {}).get("spec", {}).get("mode") == "pcache":
        return                                                    # pcache_spec already accounted for every motion block
    try:
        from . import materials as M
        mat_handled = set(getattr(M, "HANDLED_MOTION", ()) or ())
    except Exception:                                            # noqa: BLE001
        mat_handled = set()
    for mn in el.mot:
        if mn in handled_here:
            continue
        if mn in MATERIAL_MOTIONS and mn in mat_handled:
            continue
        if mn in MATERIAL_MOTIONS:
            _deg(el, f"运动 {mn} 未实现,不生效(归材质模块)")
        elif mn in STRIP_MOTIONS and el.topo_car == "strip":
            continue
        elif mn == "vat_baked":
            _deg(el, "运动 vat_baked(流体顶点动画 VAT)未实现:UE 读 VAT 包(位置 / 法线贴图逐帧驱动顶点),Godot 需要把 VAT 贴图进素材库并写顶点 shader,本轮不做,网格静止")
        else:
            _deg(el, f"运动 {mn} 未实现,不生效")


def process_material(el):
    p = _plan(el)
    for d in p["degs"]:
        if el.topo_car == "strip" and ("运动" in d or "transform_curve" in d):
            continue
        _deg(el, d)
    p = _build(el)
    code, data, n = p["code"], p["data"], p["n"]
    L = G.particle_lines(el, code, data, n)
    el.extra["pm"] = f"{el.n}pm"
    _motion_degs(el, set(HANDLED_MOTION) | set(((getattr(el, "_em", None) or {}).get("spec") or {}).get("ax_used") or ()))
    if not el.__dict__.get("_em_ticked"):
        fn, src = G.particle_tick(el)
        el.funcs.append(src)
        add_tick(el, fn)
        el._em_ticked = True
    return Part(L, {"amount": max(n, 1)})


def mesh_notes(el):
    from .geometry import HANDLED_MESH_MOTION
    _rate(el)
    topo_t = el.topo_t or "single_placement"
    rt = el.rate.get("technique")
    single = topo_t in ("single_placement", "ring_stack")
    if topo_t == "single_placement" and rt != "periodic_burst" and (int(f(el.rate, "count", 1)) != 1 or rt not in ("burst", None)):
        _ue_same(el, f"single_placement 网格的 rates({rt}, count={el.rate.get('count')})UE 只放一件")
    ext_used = set(ext.ax().ax_used_noncard(el.raw)) if preset.AGENT_EXT else None      # motions the extended preset gives meshes
    for x in U.elem_motion_degs(el.raw, single=single, ext_used=ext_used):
        _deg(el, x)
    ext_used = ext_used or set()
    for mn in el.mot:
        if mn in HANDLED_MESH_MOTION or mn in MATERIAL_MOTIONS or mn in ext_used:
            continue
        if single:
            continue
        if mn in ("force", "turbulence", "gather_scatter", "flow_along_spline"):
            _ue_same(el, f"运动 {mn} 在网格粒子上 UE 不生效(MESH_PARTICLE_V2 只读 orbit / transform_curve / projectile_arc / tumble / "
                         f"velocity / drag),Godot 同样忽略")
        else:
            _deg(el, f"运动 {mn} 未实现,不生效")


def light_notes(el):
    mot = [m for m in el.mot if not (preset.AGENT_EXT and m in ("velocity_direction", "force", "turbulence", "gather_scatter"))]
    if mot:
        _ue_same(el, f"灯的运动 {sorted(mot)}:UE 的 PointLight 不吃运动块(只按包络打亮度键),Godot 同样不动、不脉动")


def _empty_spec():
    s = {"mode": "card", "pts": [(0.0, 0.0, -6.0e4)], "start": 6.0e4}
    for k in ("dur", "spread", "jitter", "settle", "rise", "wander", "scatter", "grav", "drag", "orbw", "tum", "pulse", "gfrom", "radial",
              "gdur", "side", "gdelay", "gto", "trail", "rot_rand", "size_jit", "cscale", "lg0", "lg1", "rot_rate", "fade_bottom", "curve", "tot", "env_end"):
        s[k] = 0.0
    s.update({"period": 1.0, "gather": (0, 0, -6.0e4), "orbc": (0, 0, 0), "P9": (0, 0, 0), "spawn_j": (0, 0, 0), "flow": (0, 0, 0), "lut": None})
    return s
