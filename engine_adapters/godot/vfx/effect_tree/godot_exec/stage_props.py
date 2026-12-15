# -*- coding: utf-8 -*-
"""Stage props of a render task (stage_props): grey target boxes and a second dummy. They belong to the stage,
not to the effect tree.
"""


CHAR_W_CM = 50.0
DUMMY_HEIGHT_CM = 175.0
PROP_GRAY_LIN = 0.18 * 0.65
PROP_ROUGH = 0.85
DUMMY_LIB_ID = "gx_human_dummy"


def prop_layout(props, has_char):
    W, H = CHAR_W_CM, DUMMY_HEIGHT_CM
    two_posts = "target_post_2" in props
    out = {}
    for p in props:
        if p == "target_wall":
            out[p] = ((-2 * W, 0.0, H / 2), (20.0, 5 * W, H))
        elif p == "target_box":
            out[p] = ((0.0, 2.5 * W if has_char else 0.0, 0.75 * W), (1.5 * W, 1.5 * W, 1.5 * W))
        elif p == "target_post":
            y = 1.5 * W if has_char else (-1.5 * W if two_posts else 0.0)
            out[p] = ((0.0, y, H / 2), (0.5 * W, 0.5 * W, H))
        elif p == "target_post_2":
            out[p] = ((0.0, 3 * W if has_char else 1.5 * W, H / 2), (0.5 * W, 0.5 * W, H))
        elif p == "target_dummy":
            out[p] = ((0.0, 2.5 * W, H / 2), (40.0, 50.0, H))
    return out


def _has_char(item):
    return bool(item.get("stage_char"))


def _g(v):
    return "Vector3(%.4f, %.4f, %.4f)" % (v[0] / 100.0, v[2] / 100.0, v[1] / 100.0)


def build(item, rep):
    props = list((item or {}).get("stage_props") or [])
    if not props:
        return []
    has_char = _has_char(item)
    lay = prop_layout(props, has_char)
    unknown = [p for p in props if p not in lay]
    rep["stage_props"] = {"props": props, "has_char": has_char, "unknown": unknown,
                          "layout_cm": {k: {"center": list(c), "size": list(s)} for k, (c, s) in lay.items()}}
    L = ["\t",
         "\tvar spmat := StandardMaterial3D.new()",
         f"\tspmat.albedo_color = Color({PROP_GRAY_LIN:.4f}, {PROP_GRAY_LIN:.4f}, {PROP_GRAY_LIN:.4f}).linear_to_srgb()",
         f"\tspmat.roughness = {PROP_ROUGH:.2f}"]
    for k, (name, (c, sz)) in enumerate(lay.items()):
        v = f"sp{k}"
        if name == "target_dummy":
            L += [f"\tvar {v}m: Mesh = ctx.mesh('{DUMMY_LIB_ID}')",
                  f"\tvar {v} := Node3D.new()", f"\t{v}.name = 'StageProp_{name}'",
                  f"\tctx.root.add_child({v})",
                  f"\t{v}.position = {_g((c[0], c[1], 0.0))}",
                  f"\t{v}.rotation_degrees = Vector3(0.0, 180.0, 0.0)",
                  f"\tif {v}m != null:",
                  f"\t\tvar {v}i := MeshInstance3D.new()", f"\t\t{v}i.mesh = {v}m",
                  f"\t\tvar {v}b: AABB = {v}m.get_aabb()",
                  f"\t\tvar {v}s := {DUMMY_HEIGHT_CM / 100.0:.4f} / maxf(maxf({v}b.size.x, {v}b.size.y), maxf({v}b.size.z, 0.001))",
                  f"\t\t{v}i.scale = Vector3({v}s, {v}s, {v}s)",
                  f"\t\tvar {v}c := {v}b.get_center()",
                  f"\t\t{v}i.position = Vector3(-{v}c.x * {v}s, -{v}b.position.y * {v}s, -{v}c.z * {v}s)",
                  f"\t\t{v}i.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON",
                  f"\t\t{v}.add_child({v}i)"]
        else:
            L += [f"\tvar {v}b := BoxMesh.new()", f"\t{v}b.size = {_g(sz)}", f"\t{v}b.material = spmat",
                  f"\tvar {v} := MeshInstance3D.new()", f"\t{v}.name = 'StageProp_{name}'", f"\t{v}.mesh = {v}b",
                  f"\t{v}.position = {_g(c)}", f"\t{v}.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON",
                  f"\tctx.root.add_child({v})"]
    return L
