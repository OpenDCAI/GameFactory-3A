# -*- coding: utf-8 -*-
"""Ground decals of the extended preset (carrier topology `decal`).

UE places a DecalActor 30 cm above the element's position, pointing down, with a deferred-decal material:
emissive = mask.r x colour x intensity x envelope, opacity = mask.r x envelope x opacity; the mask turns with
rotation / rot_speed and grows from expand_from while the element appears. The decal lands on whatever opaque
surface lies inside its box: the ground, props, the character's feet.

Here the same box is a mesh drawn after the opaque scene: its shader rebuilds the position of the surface behind
each pixel from the depth buffer, takes that position in the box's own axes as the decal UV and adds the light.
"""
import json
import os

from . import ext
from . import geometry
from . import materials
from . import materials_ue as U
from . import relations
from .common import deg, env_fields, hexrgb

# calibrated on the UE render of the decal test tree (tools/ext_suite xd_decal): UE adds emissive x opacity
GAIN = 0.8

SHADER = r'''shader_type spatial;
render_mode unshaded, blend_add, cull_front, depth_test_disabled, depth_draw_never, shadows_disabled, fog_disabled;
uniform sampler2D depth_tex : hint_depth_texture, filter_nearest, repeat_disable;
uniform sampler2D mask_tex : filter_linear_mipmap, repeat_enable;
uniform float mask_srgb = 1.0;
uniform vec3 box = vec3(0.6, 0.5, 0.5);        // half size of the box in its own axes (m): projection depth, U, V
uniform vec3 tint = vec3(1.0, 0.6, 0.2);
uniform float Start = 0.0; uniform float A = 0.1; uniform float C = 0.1; uniform float S = 2.0; uniform float D = 0.5;
uniform float Rot = 0.0; uniform float RotSpeed = 0.0; uniform float Expand = 1.0;
uniform float Intensity = 2.0; uniform float Opacity = 1.0; uniform float Gain = 1.0;
uniform float t_el = 0.0;                      // seconds since the element's start
void fragment() {
	float z = texture(depth_tex, SCREEN_UV).r;
	vec4 vp = INV_PROJECTION_MATRIX * vec4(SCREEN_UV * 2.0 - 1.0, z, 1.0);
	vec3 wp = (INV_VIEW_MATRIX * vec4(vp.xyz / vp.w, 1.0)).xyz;
	vec3 os = (inverse(MODEL_MATRIX) * vec4(wp, 1.0)).xyz / box;
	float inbox = step(abs(os.x), 1.0) * step(abs(os.y), 1.0) * step(abs(os.z), 1.0);
	vec2 duv = vec2(%(u)s, %(v)s) * 0.5 + 0.5;
	float t = t_el + Start;
	float env = 0.0;
	float a1 = Start + A;
	float a2 = Start + A + C + S;
	float a3 = Start + A + C + S + D;
	if (t >= Start && t < a1) env = clamp((t - Start) / max(A, 1e-3), 0.0, 1.0);
	else if (t >= a1 && t < a2) env = 1.0;
	else if (t >= a2 && t < a3) env = clamp(1.0 - (t - a2) / max(D, 1e-3), 0.0, 1.0);
	float grow = mix(Expand, 1.0, smoothstep(Start, Start + max(A, 1e-3), t));
	float ang = radians(Rot + RotSpeed * max(t - Start, 0.0));
	vec2 p = (duv - 0.5) / max(grow, 1e-3);
	vec2 q = vec2(p.x * cos(ang) - p.y * sin(ang), p.x * sin(ang) + p.y * cos(ang)) + 0.5;
	float inside = step(0.0, q.x) * step(q.x, 1.0) * step(0.0, q.y) * step(q.y, 1.0);
	float m = texture(mask_tex, q).r;
	m = mix(m, mix(m / 12.92, pow((m + 0.055) / 1.055, 2.4), step(0.04045, m)), mask_srgb);
	float k = m * env * inside * inbox;
	ALBEDO = k * tint * Intensity * Gain;
	ALPHA = clamp(k * Opacity, 0.0, 1.0);
}
'''
# the decal UV in the box's own axes; UE: DecalUVs = (decal z, decal y) * 0.5 + 0.5, and the box's Godot axes are
# (UE x, UE z, UE y) (geometry_runtime.geo_basis)
UV_AXES = {"u": "os.y", "v": "os.z"}


def wants(el):
    from . import preset
    return preset.AGENT_EXT and el.topo_car == "decal"


def build(el):
    """(lines, entry) of a decal element, or None when its texture cannot be loaded (UE drops the element too)."""
    n, cp, ap = el.n, el.cp, el.ap
    tex_ref = (el.techs.get("noise_mask") or {}).get("texture") or (el.techs.get("dissolve") or {}).get("texture") or cp.get("texture") \
        or "bank:magic_circle"
    notes = []
    path = U.resolve_texture_ref(tex_ref, materials._seed(el).replace("/MIC_", "/", 1), notes)
    for m in notes:
        deg(el, m)
    st = materials.stage_tex(path, el.lib) if path else None
    if st is None:
        deg(el, f"decal texture {tex_ref!r} could not be loaded; the decal is not drawn")
        return None
    env = (el.raw.get("phase") or {}).get("envelope") or {}
    dur = {k: max(float(env.get(k, 0.0) or 0.0), 0.0) for k in ("appearance", "climax", "sustain", "dissipation")}
    if sum(dur.values()) <= 0.0:
        dur = {"appearance": 0.15, "climax": 0.2, "sustain": 1.8, "dissipation": 0.6}
    size_m = float(cp.get("size", cp.get("radius", 0.75) * 2.0 if cp.get("radius") is not None else 1.5) or 1.5)
    half = max(size_m * 100.0 / 2.0, 5.0)
    depth = max(60.0, half)
    rgb = list(hexrgb(ap.get("color", "#ffb060")))            # UE: LinearColor(r / 255, ...), no decoding
    scal = {"Start": float(env.get("start", 0.0) or 0.0), "A": max(dur["appearance"], 0.03), "C": dur["climax"], "S": dur["sustain"],
            "D": max(dur["dissipation"], 0.03), "Rot": float(cp.get("rotation", 0.0) or 0.0),
            "RotSpeed": float(cp.get("rot_speed", 0.0) or 0.0), "Expand": float(cp.get("expand_from", 1.0) or 1.0),
            "Intensity": float(ap.get("intensity", 2.0) or 2.0), "Opacity": float(cp.get("opacity", 1.0) or 1.0), "Gain": GAIN}
    # UE cm: Godot (x, y, z) = UE (x, z, y)
    loc = (el.pos[0] * 100.0, el.pos[2] * 100.0, max(el.pos[1] * 100.0, 0.0) + 30.0)
    rot = (0.0, -90.0, float(cp.get("yaw", 0.0) or 0.0))
    geometry._runtime(el)
    L = [f"\tvar {n}sh := Shader.new()", f"\t{n}sh.code = {json.dumps(SHADER % UV_AXES, ensure_ascii=False)}",
         f"\tvar {n}mat := ShaderMaterial.new()", f"\t{n}mat.shader = {n}sh", f"\t{n}mat.render_priority = -100",
         f"\t{n}mat.set_shader_parameter('mask_tex', ctx.texture('{st[0]}'))",
         f"\t{n}mat.set_shader_parameter('mask_srgb', {1.0 if st[1] else 0.0})",
         f"\t{n}mat.set_shader_parameter('box', Vector3({depth / 100.0:.5f}, {half / 100.0:.5f}, {half / 100.0:.5f}))",
         f"\t{n}mat.set_shader_parameter('tint', Vector3({rgb[0]:.5f}, {rgb[1]:.5f}, {rgb[2]:.5f}))"]
    L += [f"\t{n}mat.set_shader_parameter('{k}', {v:.5f})" for k, v in scal.items()]
    L += [f"\tvar {n}bm := BoxMesh.new()", f"\t{n}bm.size = Vector3({depth / 50.0:.5f}, {half / 50.0:.5f}, {half / 50.0:.5f})",
          f"\tvar {n} := MeshInstance3D.new()", f"\t{n}.mesh = {n}bm", f"\t{n}.material_override = {n}mat",
          f"\t{n}.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF", f"\t{n}.extra_cull_margin = 4.0",
          f"\t{n}.transform = Transform3D(geo_basis({rot[0]:.4f}, {rot[1]:.4f}, {rot[2]:.4f}, Vector3.ONE), "
          f"Vector3({loc[0] / 100.0:.5f}, {loc[2] / 100.0:.5f}, {loc[1] / 100.0:.5f}))",
          f"\tctx.root.add_child({n})"]
    motion = [m for m in el.raw.get("motion", []) or [] if m.get("technique") in ("transform_curve", "drift")]
    keys = ext.ue_keys(motion, loc, 1.0, rot, None, None, ext.motion_ctx(el.raw))
    if keys is not None:
        geometry._register_tick(el, f"{n}gd")
        L += [f"\tvar {n}gd := {{'nodes': [{n}], 'win': [Vector2(-1, -1)], 'scl': [Vector3(1, 1, 1)], 'mot': [{{}}], "
              + geometry._keys_expr([{"keys": [v for key in keys for v in key[:7]]}]) + "'mats': [], 'envs': [], 'placed': true, 'anim': true}",
              f"\tgeo_apply({n}gd, 0.0)"]
    relations.record(el.eid, [relations.own_position(el.tp)])
    el.rep.setdefault("decals", {})[el.eid] = {"texture": U.rel_repo(path), "size_m": size_m}
    return L, f"{{'node': {n}, 'type': 'mesh', 'mats': [{n}mat], {env_fields(el)}}}"
