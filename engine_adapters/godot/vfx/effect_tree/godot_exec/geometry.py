# -*- coding: utf-8 -*-
"""Mesh primitives and mesh placement, with the same semantics as the UE executor."""
import base64
import struct
import copy

from . import geometry_plan as GPL
from . import geometry_prims as GP
from . import geometry_runtime as GR
from . import geometry_xform as X
from .common import Part, add_tick, deg, f

FLAT = ("disc", "disk", "ring", "plane", "quad")
HANDLED_MESH_MOTION = ("transform_curve", "orbit", "projectile_arc", "tumble", "velocity_direction", "drag", "vat_baked")

_SHARED = {}


def _shared(el, name, src):
    key = id(el.rep)
    if key not in _SHARED:
        if len(_SHARED) > 16:
            _SHARED.clear()
        _SHARED[key] = (el.rep, set())
    done = _SHARED[key][1]
    if name not in done:
        done.add(name)
        el.funcs.append(src)


def _runtime(el):
    _shared(el, "geo_build", GP.GEO_BUILD)
    _shared(el, "geo_runtime", GR.RUNTIME)


def _mesh_expr(el, mesh):
    if mesh[0] == "lib":
        return f"ctx.mesh('{mesh[1]}')"
    _runtime(el)
    name, src = GP.prim_func(mesh[1], **mesh[2])
    _shared(el, name, src)
    return f"{name}()"


def _v3(v):
    return "Vector3(%.4f, %.4f, %.4f)" % (float(v[0]), float(v[1]), float(v[2]))


def _lit(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return "%.6g" % float(v)
    if isinstance(v, str):
        return "'" + v.replace("'", "") + "'"
    if isinstance(v, tuple) and len(v) == 3:
        return _v3(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_lit(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"'{k}': {_lit(x)}" for k, x in v.items()) + "}"
    return "null"


def _env_dict(el, ew=None):
    e = el.env
    if ew is None:
        return (f"{{'start': {e['start']:.4f}, 'app': {e['app']:.4f}, 'hold': {e['hold']:.4f}, 'diss': {e['diss']:.4f}, "
                f"'cycle': {e['cycle']:.4f}, 'loop': {str(e['loop']).lower()}}}")
    st, d = ew
    return f"{{'start': {st:.4f}, 'app': {0.1 * d:.4f}, 'hold': {0.7 * d:.4f}, 'diss': {0.2 * d:.4f}, 'cycle': 0.0, 'loop': false}}"


def _keys_expr(I):
    """Instances with a UE transform track: per-instance offset into one float array (7 values per key, 31 keys)."""
    if not any(i.get("keys") for i in I):
        return ""
    off, flat = [], []
    for i in I:
        if i.get("keys"):
            off.append(len(flat)); flat += i["keys"]
        else:
            off.append(-1)
    b64 = base64.b64encode(struct.pack("<%df" % len(flat), *flat)).decode("ascii")
    return ("'koff': PackedInt32Array([" + ", ".join(str(o) for o in off) + "]), "
            "'keys': Marshalls.base64_to_raw('" + b64 + "').to_float32_array(), ")


def _data(plan, nodes_expr):
    I = plan.inst
    return ("{'nodes': " + nodes_expr + ", 'loc': [" + ", ".join(_v3(i["loc"]) for i in I) + "], "
            "'rot': [" + ", ".join(_v3(i["rot"]) for i in I) + "], 'scl': [" + ", ".join(_v3(i["scl"]) for i in I) + "], "
            "'mot': [" + ", ".join(_lit(i["mot"]) for i in I) + "], "
            "'win': [" + ", ".join("Vector2(%.4f, %.4f)" % i["win"] if i["win"] else "Vector2(-1, -1)" for i in I) + "], "
            + _keys_expr(I) + "'mats': [], 'envs': [], 'placed': false")


def _register_tick(el, data_var):
    el.extra["geo"] = data_var
    add_tick(el, "geo_tick")


def single_mesh(el):
    n = el.n
    plan = GPL.make_plan(el)
    L = [f"\tvar {n} := MeshInstance3D.new()"]
    if not plan.inst:
        L += [f"\tvar {n}m: Mesh = null"]
        return Part(L)
    L += [f"\tvar {n}m: Mesh = {_mesh_expr(el, plan.mesh)}", f"\t{n}.mesh = {n}m"]
    i0 = plan.inst[0]
    L += [f"\t{n}.basis = {X.gd_basis(i0['rot'], i0['scl'])}"]
    anim = bool(i0["mot"]) or bool(i0.get("keys")) or bool(i0["win"]) or plan.keep_asset_mat or \
        any(abs(a - b) > 0.05 for a, b in zip(X.ue2g(i0["loc"]), el.pos))
    if anim:
        _runtime(el)
        dv = f"{n}gd"
        L += [f"\tvar {dv} := " + _data(plan, f"[{n}]") + f", 'anim': true, 'drop_mat': {str(plan.keep_asset_mat).lower()}}}"]
        _register_tick(el, dv)
    return Part(L)


def particle_mesh(el):
    n = el.n
    if el.topo_car == "billboard":
        size = f(el.cp, "size", 0.1)
        return Part([f"\tvar {n}q := QuadMesh.new()", f"\t{n}q.size = Vector2({size:.4f}, {size:.4f})"], {"billboard": True})
    if el.topo_car != "mesh":
        sxyz = el.cp.get("scale_xyz") or [el.cp.get("scale", 0.1)] * 3
        orient = (el.cp.get("orientation") or {}).get("forward")
        return Part([f"\tvar {n}q := QuadMesh.new()", f"\t{n}q.size = Vector2({float(sxyz[0]):.4f}, {float(sxyz[1]):.4f})"],
                    {"billboard": orient != "velocity", "velocity_aligned": orient == "velocity"})
    plan = GPL.make_plan(el)
    L = []
    if not plan.inst:
        return Part(L, {})
    _runtime(el)
    L += [f"\tvar {n}gm: Mesh = {_mesh_expr(el, plan.mesh)}"]
    nk = len(plan.inst)
    ews = [i["envwin"] for i in plan.inst]
    per_inst = any(ews)
    dv = f"{n}gd"
    L += [f"\tvar {dv} := " + _data(plan, "[]") + ", 'anim': true}"]
    if plan.keep_asset_mat:
        L += [f"\tvar {n}gms: Array = []"]
    else:
        from . import materials
        px = copy.copy(el)
        px.n, px.extra = n + "g", {}
        br = {"single_placement": "single", "ring_stack": "ring_stack"}.get(el.topo_t or "single_placement", "mesh_particle")
        mp = materials.mesh_material(px, plan.mat_prim, branch=br)
        L += mp.lines
        ring = getattr(plan, "ring_mat", None)
        if el.rep["materials"][el.eid].get("shader") == "custom":           # custom material: every piece shares it (as in UE)
            L += [f"\tvar {n}gms: Array = [{n}gmat]", f"\t{dv}.envs = [{_env_dict(el)}]"]
        elif ring:
            P = el.rep["materials"][el.eid]["P"]
            p1, p2 = P["P1"], P["P2"]
            L += [f"\tvar {n}gms: Array = []"]
            for k, r in enumerate(ring):
                ero = p1[1] if r["ero_top"] is None else p1[1] + (r["ero_top"] - p1[1]) * r["h"]
                ero = max(0.0, min(0.95, ero + r["ero_j"]))
                L += [f"\tvar {n}gm{k}: ShaderMaterial = {n}gmat.duplicate()",
                      f"\t{n}gm{k}.set_shader_parameter('P1', Vector3({p1[0]:.5f}, {ero:.5f}, {p1[2]:.5f}))",
                      f"\t{n}gm{k}.set_shader_parameter('P2', Vector3({p2[0]:.5f}, {p2[1] * r['tile_k']:.5f}, {p2[2] + r['lut_add']:.5f}))",
                      f"\t{n}gms.append({n}gm{k})"]
            L += [f"\t{dv}.envs = [" + ", ".join(_env_dict(el) for _ in ring) + "]"]
        elif per_inst:
            # UE gives every staggered / periodic piece its own MIC with P4.y = P5.x = the piece's life
            # (tree_compile_b 4316 / 4323 / 4938), so reveal sweeps and the tail fade run over the life, not the rise
            P = el.rep["materials"][el.eid]["P"]
            p4, p5 = P["P4"], P["P5"]
            L += [f"\tvar {n}gms: Array = []"]
            for k, w in enumerate(ews):
                L += [f"\tvar {n}gm{k}: ShaderMaterial = {n}gmat.duplicate()"]
                if w:
                    d = float(w[1])
                    L += [f"\t{n}gm{k}.set_shader_parameter('P4', Vector3({p4[0]:.5f}, {d:.5f}, {p4[2]:.5f}))",
                          f"\t{n}gm{k}.set_shader_parameter('P5', Vector3({d:.5f}, {p5[1]:.5f}, {p5[2]:.5f}))"]
                L += [f"\t{n}gms.append({n}gm{k})"]
            L += [f"\t{dv}.envs = [" + ", ".join(_env_dict(el, w) for w in ews) + "]"]
        else:
            L += [f"\tvar {n}gms: Array = [{n}gmat]", f"\t{dv}.envs = [{_env_dict(el)}]"]
        L += [f"\t{dv}.mats = {n}gms"]
    L += [f"\tfor k in {nk}:",
          f"\t\tvar mi := MeshInstance3D.new()",
          f"\t\tmi.mesh = {n}gm"]
    if not plan.keep_asset_mat:
        L += [f"\t\tmi.material_override = {n}gms[k % {n}gms.size()]"]
    L += [f"\t\tctx.root.add_child(mi)", f"\t\t{dv}.nodes.append(mi)",
          f"\tgeo_apply({dv}, 0.0)"]
    _register_tick(el, dv)
    if plan.made:
        el.rep.setdefault("geometry", []).append(f"{el.eid}: {plan.made}")
    return Part(L, {})
