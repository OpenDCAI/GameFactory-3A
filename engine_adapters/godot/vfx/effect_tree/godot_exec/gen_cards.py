# -*- coding: utf-8 -*-
"""Program cards (gen: assets): an element whose cards are placed by keys a piece of code computed (gen.py).

Port of the card_keys branch of the UE executor's place_element (tree_compile_agent.py) with VFX_ASSET_SLOT:
  one mesh per card: a quad that faces the front camera (plane) or a basic shape (sphere, cube, cone, cylinder);
  every card plays its own location / rotation / scale keys, linear between frames, no motion block;
  all cards share the element's material, built as for a plane (technique_params(prim="plane")); a custom material
  is the mesh custom material with the card variables: idx and life come per card (UE: one material instance per
  card for the first 256), prog = progress through life, col = color -> color_to over prog, a = the opacity so far.
The keys are sampled per frame by gen.bake() and read from a float32 file at build time.
"""
import copy
import hashlib
import os
import struct

from . import gen, geometry, geometry_prims as GP, preset
from .common import add_tick, deg, env_fields, ue_same

SHAPE_PRIM = {"plane": "facing_quad", "sphere": "sphere", "cube": "cube", "cone": "cone", "cylinder": "cylinder"}

RUNTIME = r'''func gen_apply(g: Dictionary, t: float) -> void:
	var nodes: Array = g.nodes
	var d: PackedFloat32Array = g.data
	var nf := int(g.nf)
	var fr := clampf(t * float(g.fps), 0.0, float(nf - 1))
	var f0 := int(floor(fr))
	var f1 := mini(f0 + 1, nf - 1)
	var u := fr - float(f0)
	for k in nodes.size():
		var nd := nodes[k] as Node3D
		var a := (k * nf + f0) * 9
		var b := (k * nf + f1) * 9
		var s := Vector3(lerpf(d[a + 6], d[b + 6], u), lerpf(d[a + 7], d[b + 7], u), lerpf(d[a + 8], d[b + 8], u))
		if absf(s.x * s.y * s.z) < 1e-10:
			nd.visible = false
			continue
		nd.visible = true
		nd.transform = Transform3D(geo_basis(lerpf(d[a + 3], d[b + 3], u), lerpf(d[a + 4], d[b + 4], u), lerpf(d[a + 5], d[b + 5], u), s),
			Vector3(lerpf(d[a], d[b], u), lerpf(d[a + 2], d[b + 2], u), lerpf(d[a + 1], d[b + 1], u)) / 100.0)


func gen_tick(e: Dictionary, t: float, delta: float) -> void:
	gen_apply(e.gen, t)
	geo_env(e.gen, t)
'''


def asset(el):
    """The element's prepared gen: asset, or None (also when the switch is off)."""
    return gen.asset_of(el.raw) if preset.ASSET_SLOT else None


def build(el):
    """(lines, entry) of a program-card element, or None when it has nothing to draw."""
    from . import materials
    a = asset(el)
    meta = a["meta"]
    if not os.path.exists(meta["file"]):
        deg(el, f"the program cards file is missing: {meta['file']}")
        return None
    b = gen.bake(meta["file"], float(meta.get("time_offset", 0.0) or 0.0), meta.get("groups"))
    cards = b["cards"]
    if not cards:
        deg(el, "the program cards asset holds no cards")
        return None
    raw = struct.pack("<%df" % len(b["data"]), *b["data"])
    path = os.path.join(el.lib, "gen", hashlib.md5(raw).hexdigest()[:16] + ".f32")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(raw)
    if el.mot:
        ue_same(el, "motion is not applied to program cards: the cards follow their keys (%s)" % ", ".join(sorted(el.mot)))
    n = el.n
    geometry._runtime(el)
    geometry._shared(el, "gen_runtime", RUNTIME)
    shapes = sorted({c["shape"] for c in cards})
    L = [f"\tvar {n} := Node3D.new()", f"\tctx.root.add_child({n})", f"\tvar {n}gms: Array = []"]
    for s in shapes:
        name, src = GP.prim_func(SHAPE_PRIM[s])
        geometry._shared(el, name, src)
        L.append(f"\t{n}gms.append({name}())")
    px = copy.copy(el)
    px.n, px.extra = n + "g", {}
    px.ue_zero_n = False
    px.gen_cards = True
    L += materials.mesh_material(px, "plane", branch="single").lines
    # the UE quad is built without normals (its Fresnel reads 1 everywhere), the basic shapes have them: the plane
    # cards get a copy of the material with ue_zero_n set
    L += [f"\tvar {n}gmatq: ShaderMaterial = {n}gmat.duplicate()", f"\t{n}gmatq.set_shader_parameter('ue_zero_n', 1.0)"]
    custom = (el.rep.get("materials") or {}).get(el.eid, {}).get("shader") == "custom"
    e = el.env
    ed = (f"{{'start': {e['start']:.4f}, 'app': {e['app']:.4f}, 'hold': {e['hold']:.4f}, 'diss': {e['diss']:.4f}, "
          f"'cycle': {e['cycle']:.4f}, 'loop': {str(e['loop']).lower()}}}")
    L += [f"\tvar {n}gd := {{'nodes': [], 'data': FileAccess.get_file_as_bytes({_gds(path)}).to_float32_array(), "
          f"'nf': {b['nf']}, 'fps': {b['fps']}, 'mats': [{n}gmat, {n}gmatq], 'envs': [{ed}, {ed}]}}",
          f"\tvar {n}gsh := PackedInt32Array([{', '.join(str(shapes.index(c['shape'])) for c in cards)}])"]
    if custom:
        own = [c for c in cards if c["own"]]
        L += [f"\tvar {n}gpar := PackedFloat32Array([{', '.join('%.5g, %.5g, %.5g' % (c['idx'], c['life'][0], c['life'][1]) for c in own)}])"]
    L += [f"\tfor k in {len(cards)}:",
          "\t\tvar mi := MeshInstance3D.new()",
          f"\t\tmi.mesh = {n}gms[{n}gsh[k]]",
          f"\t\tmi.material_override = {n}gmatq if {n}gsh[k] == {shapes.index('plane') if 'plane' in shapes else -1} else {n}gmat"]
    if custom:
        L += [f"\t\tif k * 3 < {n}gpar.size():",
              f"\t\t\tmi.set_instance_shader_parameter('cm_idx', {n}gpar[k * 3])",
              f"\t\t\tmi.set_instance_shader_parameter('cm_life0', {n}gpar[k * 3 + 1])",
              f"\t\t\tmi.set_instance_shader_parameter('cm_life1', {n}gpar[k * 3 + 2])"]
    L += ["\t\tctx.root.add_child(mi)", f"\t\t{n}gd.nodes.append(mi)", f"\tgen_apply({n}gd, 0.0)"]
    el.extra["gen"] = f"{n}gd"
    add_tick(el, "gen_tick")
    el.rep.setdefault("program_cards", {})[el.eid] = len(cards)
    return L, f"{{'node': {n}, 'type': 'meshset', {env_fields(el)}}}"


def _gds(s):
    return "'" + str(s).replace("\\", "/").replace("'", "\\'") + "'"
