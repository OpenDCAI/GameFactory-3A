# -*- coding: utf-8 -*-
"""Six-way lit smoke cards (billboard element with a six_way_lightmap asset or lighting = six_way).

Port of the UE branch (tree_compile_b place_element, six-way card ring / volume) and of its master material
M_VFX_SixWay: one card per point, camera-facing, flipbook with per-card phase, slow UV tumble, lit from a
directional "torch" and a point "core" light through the six response channels (A.rgb = +x, -x, +y; B.rgb = -y, +z, -z).
Point placement uses the same random sequence as UE (Random(11)); positions are converted with common.u2g.
"""
import json
import math
import os
import random

from . import vat
from .common import Part, data_path, deg, env_fields, f, u2g

SHADER = r"""
shader_type spatial;
render_mode unshaded, blend_mix, cull_disabled, depth_draw_never, shadows_disabled;
uniform sampler2D tex_a : filter_linear_mipmap, repeat_disable;
uniform sampler2D tex_b : filter_linear_mipmap, repeat_disable;
uniform float t_el = 0.0;
uniform vec3 P4 = vec3(0.0, 3.0, 0.0);      // start s, duration s, dissipate at end
uniform vec3 P5 = vec3(1.2, 0.06, 0.35);    // card size m, drift m, tumble rad/s
uniform vec3 P6 = vec3(2.2, 1.0, 0.0);      // core light radius m, alpha gain
uniform vec3 P7 = vec3(8.0, 8.0, 18.0);     // flipbook cols, rows, fps
uniform vec3 torch_dir = vec3(0.0, -1.0, 0.15);
uniform vec3 torch_color = vec3(2.4, 1.1, 0.35);
uniform vec3 core_center = vec3(0.0, 1.6, 0.0);
uniform vec3 core_color = vec3(1.6, 2.6, 5.0);
uniform vec3 ambient_color = vec3(0.10, 0.11, 0.14);
uniform float k_emit = 1.0;
varying vec3 v_pt;
varying float v_idx;

float tree_time() { return t_el + P4.x; }

float card_idx(vec3 p) {
	// same hash as UE on UE centimetres * 0.01 = (x, z, y) in Godot metres
	return fract(sin(dot(vec3(p.x, p.z, p.y), vec3(12.9898, 78.233, 37.719))) * 43758.5453);
}

void vertex() {
	vec3 p = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	float idx = card_idx(p);
	float T = tree_time();
	float t = clamp((T - P4.x) / max(P4.y, 1e-3), 0.0, 1.0);
	float env = smoothstep(0.0, 0.15, t);
	float size = P5.x * (0.85 + 0.3 * idx) * env;
	vec3 jit_ue = vec3(sin(T * 0.7 + idx * 61.0), sin(T * 0.9 + idx * 37.0), sin(T * 0.6 + idx * 17.0)) * P5.y;
	vec3 jit = vec3(jit_ue.x, jit_ue.z, jit_ue.y);
	vec2 c = UV - 0.5;
	// UE: UV.y = 1 is the top of the card (the image appears upside down there too)
	vec3 right = INV_VIEW_MATRIX[0].xyz;
	vec3 up = INV_VIEW_MATRIX[1].xyz;
	vec3 w = p + jit + (right * c.x + up * c.y) * size;
	VERTEX = (inverse(MODEL_MATRIX) * vec4(w, 1.0)).xyz;
	v_pt = p;
	v_idx = idx;
}

void fragment() {
	float idx = v_idx;
	float T = tree_time();
	float t = clamp((T - P4.x) / max(P4.y, 1e-3), 0.0, 1.0);
	float env = smoothstep(0.0, 0.15, t) * (1.0 - smoothstep(0.85, 1.0, t) * P4.z);
	float ang = idx * 6.2831853 + T * P5.z * (idx - 0.5);
	vec2 uv = UV - 0.5;
	vec2 ruv = vec2(uv.x * cos(ang) - uv.y * sin(ang), uv.x * sin(ang) + uv.y * cos(ang)) + 0.5;
	float cols = P7.x; float rows = P7.y; float fps = P7.z;
	float frames = cols * rows;
	float fr = floor(fract(T * fps / frames + idx) * frames);
	vec2 cell = vec2(mod(fr, cols), floor(fr / cols));
	vec2 auv = (clamp(ruv, 0.0, 1.0) + cell) / vec2(cols, rows);
	vec4 A = texture(tex_a, auv);
	vec3 B = texture(tex_b, auv).rgb;
	vec3 R = INV_VIEW_MATRIX[0].xyz; vec3 U = INV_VIEW_MATRIX[1].xyz; vec3 F = INV_VIEW_MATRIX[2].xyz;
	vec3 Lt = normalize(torch_dir);
	vec3 lt = vec3(dot(Lt, R), dot(Lt, U), dot(Lt, F));
	vec3 Lc = normalize(core_center - v_pt);
	vec3 lc = vec3(dot(Lc, R), dot(Lc, U), dot(Lc, F));
	float sixT = max(0.0, lt.x) * A.r + max(0.0, -lt.x) * A.g + max(0.0, lt.y) * A.b + max(0.0, -lt.y) * B.r + max(0.0, lt.z) * B.g + max(0.0, -lt.z) * B.b;
	float sixC = max(0.0, lc.x) * A.r + max(0.0, -lc.x) * A.g + max(0.0, lc.y) * A.b + max(0.0, -lc.y) * B.r + max(0.0, lc.z) * B.g + max(0.0, -lc.z) * B.b;
	float amb = (A.r + A.g + A.b + B.r + B.g + B.b) / 6.0;
	float d = length(core_center - v_pt);
	float att = 1.0 / (1.0 + pow(d / max(P6.x, 0.01), 2.0));
	vec3 col = sixT * torch_color + sixC * core_color * att + amb * ambient_color;
	float disc = 1.0 - smoothstep(0.42, 0.5, length(UV - 0.5));
	ALBEDO = col * k_emit;
	ALPHA = clamp(A.a * disc * env * P6.y, 0.0, 1.0);
}
"""

K_SIXWAY_EMIT = float(os.environ.get("GODOT_EXEC_K_SIXWAY_EMIT", "1.0"))


def wants(el):
    six = [a for a in el.raw.get("assets") or [] if a.get("kind") == "six_way_lightmap"]
    return el.topo_car == "billboard" and (bool(six) or el.app.get("lighting") == "six_way")


def _files(el):
    six = [a for a in el.raw.get("assets") or [] if a.get("kind") == "six_way_lightmap"]
    if not six:
        return None, None, "lighting=six_way 但没有 six_way_lightmap 资产(与 UE 同,不出图)"
    meta = six[0].get("meta") or {}
    folder = data_path(meta.get("folder"))
    members = six[0].get("members") or []
    files = [os.path.join(folder, m) for m in members] if folder else []
    low = [x.lower() for x in files]
    a = next((x for x, l in zip(files, low) if l.endswith(("_a.tga", "_a.png", "_p.tga", "_p.png"))), None)
    b = next((x for x, l in zip(files, low) if l.endswith(("_b.tga", "_b.png", "_n.tga", "_n.png"))), None)
    if len(files) == 1:
        a = b = files[0]
    if not a or not b or not os.path.exists(a) or not os.path.exists(b):
        return None, None, f"six_way 两张 lightmap 找不到: {meta.get('folder')} {members}"
    return (a, b), meta, None


def build(el):
    """Returns Part, or None when the textures are missing (a note is written, nothing is drawn, as in UE)."""
    got, meta, err = _files(el)
    if got is None:
        deg(el, err)
        return None
    tex_a, tex_b = got
    n = el.n
    tp = el.tp or {}
    topo_t = el.topo_t or "single_placement"
    count = int(f(el.rate, "count", 48) or 48)
    radius = f(tp, "radius", 1.4)
    center = [float(x) for x in (tp.get("center") or [0.0, 1.5, 0.0])]
    thick = f(tp, "thickness", 0.35)
    rnd = random.Random(11)
    pts = []
    for k in range(count):
        if topo_t in ("sphere", "hemisphere", "box"):
            u, v = rnd.random(), rnd.random()
            th, ph = 2 * math.pi * u, math.acos(2 * v - 1)
            rr = radius * rnd.random() ** (1.0 / 3.0)
            px = center[0] + rr * math.sin(ph) * math.cos(th)
            py = center[1] + (abs(rr * math.cos(ph)) if topo_t == "hemisphere" else rr * math.cos(ph))
            pz = center[2] + rr * math.sin(ph) * math.sin(th)
        else:
            a = 2.0 * math.pi * (k + rnd.random() * 0.6) / count
            rr = radius + (rnd.random() - 0.5) * thick
            px = center[0] + rr * math.cos(a)
            py = center[1] + rr * math.sin(a)
            pz = center[2] + (rnd.random() - 0.5) * thick * 0.6
        pts.append(u2g((px, py, pz)))
    env = (el.raw.get("phase") or {}).get("envelope") or {}
    start = f(env, "start")
    total = sum(f(env, k) for k in ("appearance", "climax", "sustain", "dissipation")) or 3.0
    size_m = f(el.cp, "size", 1.1)
    cols, rows = (int(x) for x in str(meta.get("flipbook", "8x8")).lower().split("x"))
    core = u2g(meta.get("core_light_m", center))
    torch = u2g(meta.get("torch_dir", [0.15, -1.0, 0.0]))
    tumble = f(el.mot.get("tumble"), "speed", 0.35)
    drift = f(el.mot.get("turbulence"), "strength", 0.06)
    ia = vat._stage_png(tex_a, el.lib, "sw_")
    ib = vat._stage_png(tex_b, el.lib, "sw_")
    vals = {"P4": (start, total, 0.0), "P5": (size_m, drift, tumble), "P6": (f(meta, "core_light_radius_m", 2.2), 1.0, 0.0),
            "P7": (float(cols), float(rows), f(meta, "fps", 18)), "torch_dir": torch,
            "torch_color": meta.get("torch_color", [2.4, 1.1, 0.35]), "core_center": core,
            "core_color": meta.get("core_color", [1.6, 2.6, 5.0]), "ambient_color": meta.get("ambient", [0.10, 0.11, 0.14])}
    verts = ", ".join("Vector3(%.5f, %.5f, %.5f)" % tuple(p) for p in pts)
    L = [f"\tvar {n}s := Shader.new()", f"\t{n}s.code = {json.dumps(SHADER)}",
         f"\tvar {n}mat := ShaderMaterial.new()", f"\t{n}mat.shader = {n}s",
         f"\t{n}mat.set_shader_parameter('tex_a', ctx.texture('{ia}'))",
         f"\t{n}mat.set_shader_parameter('tex_b', ctx.texture('{ib}'))",
         f"\t{n}mat.set_shader_parameter('k_emit', {K_SIXWAY_EMIT:.4f})"]
    for k, v in vals.items():
        L.append(f"\t{n}mat.set_shader_parameter('{k}', Vector3(%.5f, %.5f, %.5f))" % tuple(float(x) for x in v))
    L += [f"\tvar {n}pts := PackedVector3Array([{verts}])",
          f"\tvar {n}st := SurfaceTool.new()", f"\t{n}st.begin(Mesh.PRIMITIVE_TRIANGLES)",
          f"\tfor {n}p in {n}pts:",
          f"\t\tfor {n}c in [Vector2(0, 0), Vector2(1, 0), Vector2(1, 1), Vector2(0, 0), Vector2(1, 1), Vector2(0, 1)]:",
          f"\t\t\t{n}st.set_uv({n}c)", f"\t\t\t{n}st.add_vertex({n}p)",
          f"\tvar {n} := MeshInstance3D.new()", f"\t{n}.mesh = {n}st.commit()",
          f"\t{n}.custom_aabb = AABB(Vector3(-6, -2, -6), Vector3(12, 10, 12))",
          f"\t{n}.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF",
          f"\t{n}.material_override = {n}mat", f"\tctx.root.add_child({n})"]
    el.rep.setdefault("sixway", {})[el.eid] = {"cards": len(pts), "textures": [os.path.basename(tex_a), os.path.basename(tex_b)]}
    for mn in el.mot:
        if mn not in ("tumble", "turbulence"):
            deg(el, f"[UE同] 运动 {mn} 在六向光照烟卡片上 UE 不生效,Godot 同样忽略")
    entry = f"{{'node': {n}, 'type': 'mesh', 'mats': [{n}mat], {env_fields(el)}}}"
    return Part(L, entry)
