# -*- coding: utf-8 -*-
"""Translate an effect tree (schema 4.3) into a Godot 4.7 GDScript (extends Node3D, func build(ctx)): element
dispatch, camera, lights and the per-frame loop.
"""
import os

from . import emission, ext, gen_cards, geometry, geometry_plan, materials, relations, screen, sixway, stage_props, strips, vat
from . import decal
from . import preset
from .common import El, col, env_fields, f, hexrgb, u2g, v3

UE_DEFAULT_CAM = {"distance": 4.2, "height": 2.3, "target": [0.0, 0.8, 0.0]}
# Frames by which this executor would lead the UE video without compensation: UE video frame n shows the sequence at
# n / 30 s, and _process adds one frame before it evaluates. Checked frame by frame against the dataset videos (seed
# preset) and against the extended renderer (tools: a clock-probe tree).
UE_FRAME_LEAD = int(os.environ.get("GODOT_EXEC_FRAME_LEAD", "1"))

ENV_FN = ["func _env(e: Dictionary, tt: float) -> float:",
          "\tvar x := tt - float(e.start)",
          "\tif x < 0.0:", "\t\treturn 0.0",
          "\tvar per := float(e.app) + float(e.hold) + float(e.diss)",
          "\tif bool(e.loop) and float(e.cycle) > 0.0 and per > 0.0:", "\t\tx = fmod(x, max(per, float(e.cycle)))",
          "\tif x < float(e.app):", "\t\treturn x / max(float(e.app), 0.001)",
          "\tx -= float(e.app)",
          "\tif x < float(e.hold):", "\t\treturn 1.0",
          "\tx -= float(e.hold)",
          "\tif x < float(e.diss):", "\t\treturn 1.0 - x / max(float(e.diss), 0.001)",
          "\treturn 0.0", ""]

# The clock advances by exactly one frame per call: the delta the movie writer reports is not 1/30 s during the first
# frames (0.75, 1.0, 1.25, ... of a frame), which left every later frame a quarter of a frame late.
PROCESS_FN = ["func _process(_delta: float) -> void:",
              "\tvar delta := 1.0 / 30.0",
              "\tt += delta",
              "\tfor e in els:",
              "\t\tfor m in e.get('mats', []):",
              "\t\t\t(m as ShaderMaterial).set_shader_parameter('t_el', t - float(e.start))",
              "\t\tif e.type == 'light':",
              "\t\t\t(e.node as OmniLight3D).light_energy = float(e.base) * _env(e, t)",
              "\t\tfor fn in e.get('ticks', []):",
              "\t\t\tcall(String(fn), e, t, delta)"]


def camera_of(tree):
    c = dict(UE_DEFAULT_CAM)
    got = False
    for p in tree.get("parameters", []) or []:
        nm, val = p.get("name"), p.get("value")
        try:
            if nm == "camera_distance_m":
                c["distance"] = float(val); got = True
            elif nm == "camera_height_m":
                c["height"] = float(val); got = True
            elif nm == "camera_target_m":
                c["target"] = u2g(val); got = True
        except (TypeError, ValueError):
            pass
    t = c["target"]
    return [t[0] + c["distance"], c["height"], t[2]], t, got


def _ue_light_rgb(hx):
    """UE sets the light colour as LinearColor(r/255, g/255, b/255), i.e. the hex value taken as linear; Godot decodes
    light_color from sRGB, so encode it once here to land on the same linear colour."""
    def enc(c):
        return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1.0 / 2.4) - 0.055
    return tuple(enc(c) for c in hexrgb(hx))


def _light(el):
    n = el.n
    raw = f(el.cp, "intensity", 3000.0)
    energy = max(0.8, min(raw / 2000.0, 4.0)) * 0.3          # cd as UE clamp(tree/2000, 0.8, 4); 0.3 is calibrated on the UE ground pool (inverse-square falloff)
    emission.light_notes(el)
    relations.record(el.eid, [relations.own_position(el.tp)])     # a light is one instance point (UE record_instances)
    L = [f"\tvar {n} := OmniLight3D.new()", f"\t{n}.position = {v3(el.pos)}", f"\t{n}.light_color = {col(_ue_light_rgb(el.ap.get('color')))}",
         f"\t{n}.omni_range = {f(el.cp, '_radius_cm', 220.0) / 100.0:.2f}", f"\t{n}.omni_attenuation = 2.0", f"\t{n}.shadow_enabled = false", f"\tctx.root.add_child({n})"]
    if preset.AGENT_EXT:                           # as UE: the element-level velocity / gravity / turbulence / gather-scatter move the light too
        loc = (el.pos[0] * 100.0, el.pos[2] * 100.0, el.pos[1] * 100.0)
        k = ext.ue_keys([], loc, 1.0, (0.0, 0.0, 0.0), None, None, ext.motion_ctx(el.raw))
        if k is not None:
            geometry._runtime(el)
            geometry._register_tick(el, f"{n}gd")
            L += [f"\tvar {n}gd := {{'nodes': [{n}], 'win': [Vector2(-1, -1)], 'scl': [Vector3(1, 1, 1)], 'mot': [{{}}], "
                  + geometry._keys_expr([{"keys": [v for key in k for v in key[:7]]}]) + "'mats': [], 'envs': [], 'placed': true, 'anim': true}"]
    return (L,
            f"{{'node': {n}, 'type': 'light', 'base': {energy:.4f}, {env_fields(el)}}}")


def _single_mesh(el):
    n = el.n
    g = geometry.single_mesh(el)
    m = materials.mesh_material(el, el.cp.get("primitive", "plane"))
    emission.mesh_notes(el)
    lines = g.lines + m.lines + [f"\t{n}.position = {v3(el.pos)}", f"\t{n}.material_override = {n}mat", f"\tctx.root.add_child({n})"]
    sh = (el.raw.get("_ext") or {}).get("shell") if preset.AGENT_EXT else None
    if sh:              # surface effect (ext.overlay_shells): the same piece once more, a little larger, with the same material
        lines += [f"\tvar {n}sh := MeshInstance3D.new()", f"\t{n}sh.mesh = {n}.mesh",
                  f"\t{n}sh.scale = Vector3.ONE * {float(sh.get('scale', 1.0)):.5f}", f"\t{n}sh.material_override = {n}mat", f"\t{n}.add_child({n}sh)"]
    return lines, f"{{'node': {n}, 'type': 'mesh', 'mats': [{n}mat], {env_fields(el)}}}"


def _vat(el):
    part = vat.build(el, geometry_plan.make_plan(el, vat_real=True))
    if part is None:
        return None
    emission.mesh_notes(el)
    return part.lines, part.entry


def _mesh_particles(el):
    n = el.n
    L = [f"\tvar {n} := Node3D.new()", f"\tctx.root.add_child({n})"]
    L += geometry.particle_mesh(el).lines
    emission.mesh_notes(el)
    return L, f"{{'node': {n}, 'type': 'meshset', {env_fields(el)}}}"


def _particles(el):
    n = el.n
    pm = emission.process_material(el)
    amount = int((pm.entry or {}).get("amount", 1))
    gm = geometry.particle_mesh(el)
    mp = materials.particle_material(el)
    L = [f"\tvar {n}piv := Node3D.new()", f"\t{n}piv.position = {v3(el.pos)}", f"\tctx.root.add_child({n}piv)",
         f"\tvar {n} := GPUParticles3D.new()", f"\t{n}.amount = {amount}",
         f"\t{n}.lifetime = 1000.0", f"\t{n}.one_shot = true", f"\t{n}.explosiveness = 1.0",
         f"\t{n}.fixed_fps = 0", f"\t{n}.interpolate = false", f"\t{n}.fract_delta = false",
         f"\t{n}.local_coords = true", f"\t{n}.emitting = false",
         f"\t{n}.visibility_aabb = AABB(Vector3(-4, -1, -4), Vector3(8, 6, 8))"]
    L += pm.lines + gm.lines + mp.lines
    L += [f"\t{n}q.material = {n}mat", f"\t{n}.draw_pass_1 = {n}q", f"\t{n}.process_material = {n}pm", f"\t{n}piv.add_child({n})"]
    return L, f"{{'node': {n}, 'pivot': {n}piv, 'type': 'particles', 'mat': {n}mat, 'mats': [{n}mat], {env_fields(el)}}}"


def _merge_entry(entry, el):
    if not entry:
        return entry
    extra = dict(el.extra)
    if el.ticks:
        extra["ticks"] = "[" + ", ".join(f"'{t}'" for t in el.ticks) + "]"
    if not extra:
        return entry
    return entry[:-1] + ", " + ", ".join(f"'{k}': {v}" for k, v in extra.items()) + "}"


def translate(tree, item, lib_dir, ue_effect_id=None):
    if ue_effect_id:
        tree = dict(tree, _ue_effect_id=ue_effect_id)
    rep = {"effect_id": tree.get("effect_id"), "ue_effect_id": tree.get("_ue_effect_id"), "engine": "godot 4.7",
           "executor": "godot_exec", "elements": [], "degradations": [], "ue_same_ignored": []}
    tree = relations.prepare(tree, rep)          # bound relations -> children (parent points, inherited orbit), as UE main()
    cam_pos, cam_tgt, cam_from_tree = camera_of(tree)
    rep["camera"] = {"position": cam_pos, "target": cam_tgt, "from_tree": cam_from_tree}
    B = [f"\tctx.camera.look_at_from_position({v3(cam_pos)}, {v3(cam_tgt)}, Vector3.UP)"]
    B += stage_props.build(item, rep)
    entries, screens, funcs = [], [], []
    elements = tree.get("elements") or []
    for k in relations.order(elements):          # parents first (UE order_by_relations); k keeps the node names stable
        raw = elements[k]
        el = El(k, raw, rep, lib_dir, item, tree)
        rep["elements"].append({"id": el.eid, "kind": el.kind, "carrier": el.topo_car, "spawn": [el.rate.get("technique"), el.topo_t],
                                "motion": sorted(el.mot), "appearance": sorted(el.techs)})
        if el.kind == "screen" or el.topo_car == "screen":
            screens.append(el)
            continue
        if decal.wants(el):                          # extended preset: a ground decal (UE place_element checks it first)
            part = decal.build(el)
            if part is None:
                continue
            lines, entry = part
        elif gen_cards.asset(el) is not None:        # UE place_element: the card_keys branch comes before every carrier
            part = gen_cards.build(el)
            if part is None:
                continue
            lines, entry = part
        elif el.topo_car == "light":
            lines, entry = _light(el)
        elif el.kind == "particle_strip" or el.topo_car == "strip":
            part = strips.build(el)
            lines, entry = part.lines, part.entry
            funcs += part.funcs
        elif sixway.wants(el):
            part = sixway.build(el)
            if part is None:
                continue
            lines, entry = part.lines, part.entry
        elif vat.vat_ref(el) and (vp := _vat(el)) is not None:
            lines, entry = vp
        elif el.topo_car == "mesh" and el.topo_t in ("single_placement", None) and el.rate.get("technique") != "periodic_burst":
            lines, entry = _single_mesh(el)
        elif el.topo_car == "mesh":
            lines, entry = _mesh_particles(el)
        else:
            lines, entry = _particles(el)
        B += lines
        entry = _merge_entry(entry, el)
        if entry:
            entries.append(entry)
        funcs += el.funcs
    sp = screen.build(screens)
    B += sp.lines
    funcs += sp.funcs
    if sp.entry:
        entries.append(sp.entry)
    B += [f"\tels.append({e})" for e in entries]
    L = (["extends Node3D", "", f"var t := {-UE_FRAME_LEAD / 30.0:.6f}",
          "var els: Array = []", ""] + ENV_FN + ["func build(ctx) -> void:"] + (B or ["\tpass"]) + [""] + PROCESS_FN + [""] + funcs)
    return "\n".join(L) + "\n", rep
