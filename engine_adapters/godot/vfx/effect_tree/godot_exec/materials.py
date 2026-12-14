# -*- coding: utf-8 -*-
"""Appearance and materials: the UE master materials' parameters and field semantics as Godot shaders."""
import hashlib
import re
import json
import os

from . import custom_mat
from . import materials_ue as U
from . import preset
from .common import Part, deg, f, ue_same

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VFX_EDIT = U.REPO_ROOT
BANK_JSON = U.BANK_MANIFEST
TEX_ROOT = U.BANK_ROOT

K_EMIT = float(os.environ.get("GODOT_EXEC_K_EMIT", "1.0"))
K_CARD = float(os.environ.get("GODOT_EXEC_K_CARD", "1.0"))
# Imported meshes (fbx: / mesh: assets). K_MESH[kind] scales the emission (ALBEDO of unlit, EMISSION of lit),
# KA_MESH[kind] the final opacity of translucent meshes. Both are 1.0: an earlier fit lowered them to 0.3 / 0.5 because
# imported meshes read too white, but the cause was their normals (the mesh-bank FBX store all-zero normals, the
# stand-in GLB none), which turned the Fresnel rim on over whole faces. geometry_convert.py now rebuilds such normals
# as UE does, and at 1.0 the bank-mesh trees match the dataset videos in brightness and covered area.
REAL_MESH_PREFIX = ("fbx:", "mesh:")
K_MESH = {k: float(os.environ.get(f"GODOT_EXEC_K_MESH_{k.upper()}", v)) for k, v in
          {"unlit": "1.0", "lit": "1.0", "solid_unlit": "1.0", "solid_lit": "1.0"}.items()}
KA_MESH = {k: float(os.environ.get(f"GODOT_EXEC_KA_MESH_{k.upper()}", v)) for k, v in {"unlit": "1.0", "lit": "1.0"}.items()}


def is_real_mesh(prim, branch="single"):
    return branch != "strip" and str(prim or "").startswith(REAL_MESH_PREFIX)


READ_KEYS = {
    "uv_scroll": {"scroll", "noise_scale"}, "dissolve": {"amount", "softness", "texture"}, "distortion": {"strength"},
    "polar_sweep": {"mode"}, "posterize": {"steps"}, "color_ramp": {"lut", "color", "color_to"},
    "fresnel": {"power", "intensity", "color", "color_to"}, "noise_mask": {"texture", "as_color", "sphere_cutout_radius_m"},
    "flicker": {"rate"}, "wetness": {"smoothness", "rim"}, "flipbook": {"layout", "fps"},
}


# keys the extended preset reads in addition (meshes and strips)
READ_KEYS_EXT = {"polar_sweep": {"duration", "rate", "amount", "scroll", "texture"}, "uv_scroll": {"tile", "offset"},
                 "noise_mask": {"tile", "offset"}, "flipbook": {"texture"}, "iridescent": {"power", "intensity"}}


def resolve_bank(el, ref):
    notes = []
    p = U.resolve_texture_ref(ref, _seed(el), notes)
    for m in notes:
        deg(el, m)
    return p


def stage_texture(path, lib_dir):
    from PIL import Image
    tid = "tb_" + hashlib.md5(path.encode("utf-8")).hexdigest()[:12]
    dst = os.path.join(lib_dir, "textures", tid + ".png")
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        g = Image.open(path).convert("L")
        Image.merge("RGBA", (g, g, g, g)).save(dst)
    return tid


def mask_texture_id(el):
    t = el.techs.get("noise_mask") or {}
    if not t.get("texture"):
        return None
    p = resolve_bank(el, t["texture"])
    return stage_rgba(p, el.lib) if p else None


def unhandled_techniques(el):
    for tn in el.techs:
        if tn not in U.MAPPED:
            deg(el, f"外观技法 {tn} UE 母材质也未映射(UE 同样记降级),不生效")


_STAGED = {}


def stage_rgba(path, lib_dir):
    r = stage_tex(path, lib_dir)
    return r[0] if r else None


def stage_tex(path, lib_dir, grey_rgb=False):
    # grey_rgb: a custom material's own code may read any channel of its textures; UE returns the grey value in r, g
    # and b there (checked with the xm_chan test tree), so those textures are staged as (L, L, L, 255).
    if not path or not os.path.exists(path):
        return None
    key = (path, lib_dir, grey_rgb)
    if key in _STAGED:
        return _STAGED[key]
    from PIL import Image
    data = open(path, "rb").read()
    im = Image.open(path)
    gray = im.mode in ("L", "I;16", "I", "1", "P") and not (im.mode == "P" and "transparency" in im.info)
    if im.mode == "P":
        gray = gray and all(len(set(c)) == 1 for c in zip(*[iter(im.getpalette() or [0, 0, 0])] * 3))
    tid = (("mw_" if grey_rgb else "mg_") if gray else "mc_") + hashlib.md5(data).hexdigest()[:14]
    dst = os.path.join(lib_dir, "textures", tid + ".png")
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if gray:
            g = im.convert("L")
            z = g if grey_rgb else Image.new("L", g.size, 0)
            Image.merge("RGBA", (g, z, z, Image.new("L", g.size, 255))).save(dst + ".tmp.png")
        else:
            im.convert("RGBA").save(dst + ".tmp.png")
        os.replace(dst + ".tmp.png", dst)
    _STAGED[key] = (tid, True)
    return _STAGED[key]


def stage_lut(spec, lib_dir):
    from PIL import Image
    if spec[0] == "file":
        p = U.lut_abs(spec[1])
        if p is None:
            return None
        return stage_rgba(p, lib_dir)
    row = U.rainbow_row() if spec[0] == "rainbow" else U.gradient_row(spec[1], spec[2], spec[3])
    raw = bytes(v for px in row for v in px)
    tid = "ml_" + hashlib.md5(raw).hexdigest()[:14]
    dst = os.path.join(lib_dir, "textures", tid + ".png")
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        Image.frombytes("RGB", (256, 1), raw).convert("RGBA").save(dst + ".tmp.png")
        os.replace(dst + ".tmp.png", dst)
    return tid


def _seed(el, suffix=""):
    tag = el.tree.get("_ue_effect_id")
    if not tag:
        fmt = os.environ.get("GODOT_EXEC_UE_EFFECT_ID", "")
        tag = fmt.format(iid=str((el.item or {}).get("id", ""))) if fmt else (el.tree.get("effect_id") or "x")
    return f"{tag}/MIC_{el.eid}{suffix}"


def _note(el, msg):
    ue_same(el, msg)


def _extra_keys(el, allowed_techs):
    for t in el.app.get("techniques") or []:
        tn, tp = t.get("technique"), t.get("params") or {}
        if tn in allowed_techs:
            extra = sorted(set(tp) - READ_KEYS.get(tn, set()) - (READ_KEYS_EXT.get(tn, set()) if preset.AGENT_EXT else set()))
            if extra:
                _note(el, f"{tn} 的 {extra} UE 也不读(与 UE 同不生效)")


# Soft particles (UE DepthFade 14 cm, extended preset): cards and translucent meshes fade out in front of the opaque scene.
_SOFT_DECL = "uniform sampler2D soft_depth_tex : hint_depth_texture, filter_nearest, repeat_disable;\n"
_SOFT_CODE = ("\t{\n\t\tfloat sd_z = texture(soft_depth_tex, SCREEN_UV).r;\n"
              "\t\tvec4 sd_v = INV_PROJECTION_MATRIX * vec4(SCREEN_UV * 2.0 - 1.0, sd_z, 1.0);\n"
              "\t\tALPHA *= clamp((-sd_v.z / sd_v.w + VERTEX.z) / 0.14, 0.0, 1.0);\n\t}\n")


def soft_particles(code, after):
    """Insert the depth fade after the last occurrence of the line `after` (the shader's final ALPHA assignment)."""
    if not preset.AGENT_EXT:
        return code
    i = code.rindex(after) + len(after)
    code = code[:i] + _SOFT_CODE + code[i:]
    j = code.index(";\n", code.index("render_mode")) + 2
    return code[:j] + _SOFT_DECL + code[j:]


# Extended preset (agent_ext.mesh_hlsl_ax): polar sweep in time (P8 = mode 1 angular / 2 radial / 3 rotating, seconds or turns
# per second, amount), texture tiling and offset (P9 = tile u, tile v, offset u; P10 = offset v, reversed U). With the default
# values the shader is the base one.
_AX_DECL = "uniform vec3 P8 = vec3(0.0);\nuniform vec3 P9 = vec3(1.0, 1.0, 0.0);\nuniform vec3 P10 = vec3(0.0);\n"
_AX_UV = "vec2 uv = UV * vec2(P9.x, P9.y) + vec2(P9.z, P10.x); uv.x = mix(uv.x, 1.0 - uv.x, P10.y);\n"
# UE's height envelope pow(saturate(1 - v), HeightPow) leaves nothing where a tiled or offset v reaches 1 (also with
# HeightPow = 0, where its pow(0, 0) is not a number), so only the first row of a V tiling shows.
_AX_HM = "hm_cart *= (abs(P9.y - 1.0) + abs(P10.x) > 0.0 && v >= 1.0) ? 0.0 : 1.0;\n"
_AX_SWEEP = ("float swM = P8.x;\n",
             "float swT = clamp((TreeTime - Start) / max(P8.y, 1e-3), 0.0, 1.0);\n",
             "alpha *= mix(1.0, 1.0 - smoothstep(swT * 1.04 - 0.04, swT * 1.04, pol.y), step(0.5, swM) * step(swM, 1.5));\n",
             "alpha *= mix(1.0, 1.0 - smoothstep(swT * 1.08 - 0.08, swT * 1.08, pol.x), step(1.5, swM) * step(swM, 2.5));\n",
             "alpha *= mix(1.0, mix(1.0, 0.25 + 0.75 * fract(pol.y - TreeTime * P8.y), clamp(P8.z, 0.0, 1.0)), step(2.5, swM));\n")


def mesh_ax(code, ind):
    """The mesh / strip master of the extended preset; ind = the indentation of the shader body."""
    if not preset.AGENT_EXT:
        return code
    uv, col = ind + "vec2 uv = UV;\n", ind + "vec3 col = texture(lut_tex, vec2(lutU, 0.5)).rgb;\n"
    assert code.count(uv) == 1 and code.count(col) == 1
    code = code.replace(uv, ind + _AX_UV).replace(col, "".join(ind + l for l in _AX_SWEEP) + col)
    hm = ind + "float hm = mix(hm_cart, hm_ring, Polar);\n"
    assert code.count(hm) == 1
    code = code.replace(hm, ind + _AX_HM + hm)
    j = code.index("void fragment()")
    return code[:j] + _AX_DECL + code[j:]


def ax_lines(setter, params):
    """P8 .. P10 of a material on the extended master (technique_params marks it with _ax)."""
    if not (preset.AGENT_EXT and params.get("_ax")):
        return []
    return [setter(k, params[k]) for k in ("P8", "P9", "P10") if params.get(k)]


_MESH_SHADER = r'''shader_type spatial;
render_mode %(mode)s;
uniform sampler2D struct_tex : filter_linear_mipmap, repeat_enable;
uniform sampler2D noise_tex : filter_linear_mipmap, repeat_enable;
uniform sampler2D lut_tex : source_color, filter_linear, repeat_enable;
uniform float struct_srgb = 0.0;
uniform float noise_srgb = 0.0;
uniform vec3 P0 = vec3(0.0, 0.0, 0.08);
uniform vec3 P1 = vec3(0.0, 0.05, 0.30);
uniform vec3 P2 = vec3(0.0, 3.0, 0.02);
uniform vec3 P3 = vec3(0.35, 1.5, 1.8);
uniform vec3 P4 = vec3(0.0, 3.0, 0.0);
uniform vec3 P5 = vec3(0.0);
uniform vec3 P6 = vec3(0.0);
uniform vec3 P7 = vec3(0.0);
uniform float intensity = 5.0;
uniform float fresnel_exp = 3.0;
uniform float fresnel_gain = 0.0;
uniform float cap_kill = 0.0;
uniform float tex_color = 0.0;
uniform float k_emit = 1.0;
uniform float k_alpha = 1.0;  // opacity factor of translucent imported meshes (KA_MESH); 1 for primitives
uniform float ue_zero_n = 0.0;     // 1 = UE builds this mesh procedurally, without normals
uniform float fresnel_mask = 0.0;  // VFX_FRESNEL_MASK
uniform bool billboard = false;
uniform float env = 1.0;
uniform float t_el = 0.0;
varying float v_cap;
vec4 dec(vec4 c, float on) { return vec4(mix(c.rgb, mix(c.rgb / 12.92, pow((c.rgb + 0.055) / 1.055, vec3(2.4)), step(0.04045, c.rgb)), on), c.a); }
void vertex() {
	if (billboard) {
		mat4 mw = mat4(normalize(INV_VIEW_MATRIX[0]), normalize(INV_VIEW_MATRIX[1]), normalize(INV_VIEW_MATRIX[2]), MODEL_MATRIX[3]);
		MODELVIEW_MATRIX = VIEW_MATRIX * mw * mat4(vec4(length(MODEL_MATRIX[0].xyz), 0.0, 0.0, 0.0), vec4(0.0, length(MODEL_MATRIX[1].xyz), 0.0, 0.0), vec4(0.0, 0.0, length(MODEL_MATRIX[2].xyz), 0.0), vec4(0.0, 0.0, 0.0, 1.0));
		MODELVIEW_NORMAL_MATRIX = mat3(MODELVIEW_MATRIX);
	}
	v_cap = 1.0 - abs(normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz).y);
}
void fragment() {
	float TreeTime = t_el + P4.x;
	float ScrollU = P0.x; float ScrollV = P0.y; float Distort = P0.z;
	float Steps = P1.x; float EroAmt = P1.y; float EroSmooth = P1.z;
	float Polar = P2.x; float NzTile = P2.y; float LutShift = P2.z;
	float HeightPow = P3.x; float HeatGain = P3.y; float AlphaGain = P3.z;
	float Start = P4.x; float Dur = max(P4.y, 1e-3); float RevealMode = P4.z;
	float Total = max(P5.x, Dur); float FadeOut = P5.y;
	float FbCols = P6.x; float FbRows = P6.y; float FbFps = P6.z;
	float t = clamp((TreeTime - Start) / Dur, 0.0, 1.0);
	float envm = smoothstep(0.0, 0.10, t) * (1.0 - smoothstep(0.80, 1.0, t));
	float CurveMode = P7.x; float DiscEdge = P7.y;
	float inWin = step(0.0, TreeTime - Start) * step(TreeTime - Start, Dur);
	float envC = inWin * (1.0 - smoothstep(0.97, 1.0, t));
	float envU = t * inWin * (1.0 - smoothstep(0.94, 1.0, t));
	float envD = (1.0 - t) * smoothstep(0.0, 0.03, t);
	float envI = t * t * inWin * (1.0 - smoothstep(0.94, 1.0, t));
	float envP = envm * (0.3 + 0.7 * (0.5 + 0.5 * sin(TreeTime * 6.2831853 * 2.0)));
	float envF = envm * mix(0.2, 1.0, step(0.4, fract(floor(TreeTime * 12.0) * 0.61803398875 + 0.17)));
	envm = mix(envm, envC, step(0.5, CurveMode) * step(CurveMode, 1.5));
	envm = mix(envm, envU, step(1.5, CurveMode) * step(CurveMode, 2.5));
	envm = mix(envm, envD, step(2.5, CurveMode) * step(CurveMode, 3.5));
	envm = mix(envm, envI, step(3.5, CurveMode) * step(CurveMode, 4.5));
	envm = mix(envm, envP, step(4.5, CurveMode) * step(CurveMode, 5.5));
	envm = mix(envm, envF, step(5.5, CurveMode));
	vec2 uv = UV;
	vec2 cuv = uv - 0.5;
	vec2 pol = vec2(clamp(length(cuv) * 2.0, 0.0, 1.0), fract(0.5 + atan(cuv.y, cuv.x) / 6.2831853));
	vec2 buv = mix(uv, pol, Polar);
	float v = buv.y;
	vec2 suv = buv + vec2(ScrollU, ScrollV) * TreeTime;
	vec2 nuv = buv * NzTile + vec2(0.13, -0.07) * TreeTime;
	vec2 nz2 = dec(texture(noise_tex, nuv), noise_srgb).rg;
	vec2 d = (nz2 * 2.0 - 1.0) * Distort;
	float nzR = dec(texture(noise_tex, uv * NzTile), noise_srgb).r;
	vec4 st4 = dec(texture(struct_tex, suv + d), struct_srgb);
	float g = st4.r;
	float fbOn = step(0.5, FbCols);
	float fbN = max(FbCols * FbRows, 1.0);
	float fbT = max(TreeTime - Start, 0.0) * abs(FbFps);
	float fbF = mix(floor(fract(fbT / fbN) * fbN), min(floor(fbT), fbN - 1.0), step(FbFps, -0.001));
	vec2 fbCell = vec2(mod(fbF, max(FbCols, 1.0)), floor(fbF / max(FbCols, 1.0)));
	vec2 fbUV = (clamp(uv + d, 0.0, 1.0) + fbCell) / vec2(max(FbCols, 1.0), max(FbRows, 1.0));
	vec4 fb4 = dec(textureLod(struct_tex, fbUV, 0.0), struct_srgb);
	g = mix(g, fb4.r, fbOn);
	st4 = mix(st4, fb4, fbOn);
	g = mix(g, st4.a * (0.15 + 0.85 * nzR), tex_color);
	float hm_cart = HeightPow <= 0.0 ? 1.0 : pow(clamp(1.0 - v, 0.0, 1.0), HeightPow);
	float hm_ring = 1.0 - clamp(abs(pol.x - 0.70) / 0.30, 0.0, 1.0);
	float hm = mix(hm_cart, hm_ring, Polar);
	float field = g * hm;
	float q = floor(field * max(Steps, 1.0)) / max(Steps, 1.0);
	field = mix(field, q, step(1.0, Steps));
	float ero = EroAmt;
	ero = mix(ero, mix(1.0, EroAmt, t), step(0.5, RevealMode) * step(RevealMode, 1.5));
	ero = mix(ero, mix(EroAmt, 1.0, t), step(1.5, RevealMode) * step(RevealMode, 2.5));
	ero = mix(ero, mix(EroAmt, 1.0, t * t), step(4.5, RevealMode));
	%(alpha_line)s
	alpha *= mix(envm, 1.0, step(0.5, RevealMode));
	alpha *= mix(1.0, pow(clamp(1.0 - t, 0.0, 1.0), 1.35), step(4.5, RevealMode));
	float isSheet = step(3.5, RevealMode) * (1.0 - step(4.5, RevealMode));
	float isStream = step(2.5, RevealMode) * (1.0 - isSheet);
	float head = t * 1.15;
	alpha *= mix(1.0, (1.0 - smoothstep(head - 0.08, head, buv.x)) * (1.0 - pow(abs(buv.y * 2.0 - 1.0), 2.0)), isStream);
	float head4 = t + 0.02;
	alpha *= mix(1.0, (1.0 - smoothstep(head4 - 0.02, head4, buv.x)) * (1.0 - pow(abs(buv.y * 2.0 - 1.0), 18.0)), isSheet);
	float lutU = mix(clamp(field * HeatGain + LutShift, 0.0, 1.0), buv.x, isStream);
	float tt = TreeTime - Start;
	float tail = 1.0 - smoothstep(Total - max(FadeOut, 1e-3), Total, tt) * step(0.01, FadeOut);
	alpha *= mix(1.0, tail, step(0.5, RevealMode));
	float FlickerHz = P5.z;
	float fk = floor(TreeTime * FlickerHz) + LutShift * 29.0;
	float strobe = step(0.45, fract(fk * 0.61803398875));
	alpha *= mix(1.0, strobe, step(0.01, FlickerHz));
	alpha *= mix(1.0, 1.0 - smoothstep(0.40, 0.50, length(cuv)), step(0.5, DiscEdge));
	vec3 col = texture(lut_tex, vec2(lutU, 0.5)).rgb;
	col = mix(col, st4.rgb, tex_color);
	float edgeW = max(EroSmooth, 1e-4) * 2.0;
	float edge = tex_color * step(0.5, RevealMode) * clamp(1.0 - abs(field - ero) / edgeW, 0.0, 1.0) * step(0.02, ero);
	vec3 edgeCol = texture(lut_tex, vec2(0.95, 0.5)).rgb * 3.0;
	col = mix(col, edgeCol, edge);
	%(tail_line)s
	alpha = clamp(alpha, 0.0, 1.0);
	float tg = clamp((TreeTime - P4.x) / max(P4.y, 1e-3), 0.0, 1.0);
	float eg = smoothstep(0.0, 0.10, tg) * (1.0 - smoothstep(0.80, 1.0, tg));
	float gate = mix(eg, step(0.001, tg), step(0.5, P4.z));
	// UE builds the arc / star / funnel / torus / hoop / upright-quad meshes procedurally and writes no normals: on those
	// the Fresnel node reads 1 on every pixel and CapKill (1 - |vertex normal z|) stays 1
	float ndv = ue_zero_n > 0.5 ? 0.0 : clamp(abs(dot(normalize(NORMAL), normalize(VIEW))), 0.0, 1.0);
	float fm = (0.04 + 0.96 * pow(1.0 - ndv, fresnel_exp)) * fresnel_gain * gate;
	fm *= mix(1.0, alpha, fresnel_mask);
	vec3 add = col * intensity + fm * texture(lut_tex, vec2(0.9, 0.5)).rgb;
	float capk = mix(1.0, v_cap, cap_kill * (1.0 - ue_zero_n));
	%(out)s
}
'''

_OUT = {
    "unlit": "ALBEDO = add * k_emit;\n\tALPHA = clamp((alpha + fm * 0.6) * capk * k_alpha, 0.0, 1.0);",
    "lit": "ALBEDO = col;\n\tEMISSION = add * 0.15 * k_emit;\n\tROUGHNESS = 0.25;\n\tALPHA = clamp((alpha + fm * 0.6) * capk * k_alpha, 0.0, 1.0);",
    "solid_unlit": "ALBEDO = add * k_emit;\n\tALPHA = clamp(alpha * capk, 0.0, 1.0);\n\tALPHA_SCISSOR_THRESHOLD = 0.5;",
    "solid_lit": "ALBEDO = col;\n\tEMISSION = add * 0.15 * k_emit;\n\tSPECULAR = 0.5;\n\tROUGHNESS = 0.5;\n\tALPHA = clamp(alpha * capk, 0.0, 1.0);\n\tALPHA_SCISSOR_THRESHOLD = 0.5;",
}
_MODE = {
    ("unlit", "additive"): "unshaded, cull_disabled, depth_draw_never, blend_add",
    ("unlit", "alpha"): "unshaded, cull_disabled, depth_draw_never, blend_mix",
    ("lit", None): "cull_disabled, depth_draw_never, blend_mix",
    ("solid_unlit", None): "unshaded, cull_disabled, depth_draw_opaque",
    ("solid_lit", None): "cull_disabled, depth_draw_opaque",
}


# UE's translucent DefaultLit master keeps the default translucency lighting mode (TLM_VolumetricNonDirectional): the
# surface is lit without using its normal and gets no specular. The Unity port does the same (UeParityLighting.hlsl).
# Factors: Unity stage fit lit_sun / sun = 0.176, point lights x 0.5; times 0.65, how much brighter Godot's diffuse reads
# than UE's on the stage floor (FLOOR_LIN in stage.gd).
LIT_NONDIR_K = (float(os.environ.get("GODOT_EXEC_LIT_SUN_K", 0.176 * 0.65)),
                float(os.environ.get("GODOT_EXEC_LIT_POINT_K", 0.5 * 0.65)))
_NONDIR_LIGHT = """
void light() {
	DIFFUSE_LIGHT += LIGHT_COLOR * ATTENUATION * (LIGHT_IS_DIRECTIONAL ? %.4f : %.4f) / PI;
}
"""


def nondir_light():
    """light() for translucent lit shaders (meshes and strips)."""
    return _NONDIR_LIGHT % LIT_NONDIR_K


def mesh_shader_code(kind, blend):
    solid = kind.startswith("solid")
    mode = _MODE[(kind, blend if kind == "unlit" else None)]
    code = _MESH_SHADER % {
        "mode": mode,
        "alpha_line": ("float alpha = step(ero, field) * (1.0 - step(1.0, ero)) * AlphaGain;" if solid else
                       "float alpha = clamp((field - ero) / max(EroSmooth, 1e-4), 0.0, 1.0) * AlphaGain;"),
        "tail_line": ("alpha *= step(Start + 1e-6, TreeTime) * (1.0 - step(Start + Total, TreeTime));" if solid else
                      "alpha = max(alpha, edge * 0.9 * step(0.5, RevealMode) * tex_color);"),
        "out": _OUT[kind]}
    code = mesh_ax(code, "\t")
    if kind in ("unlit", "lit"):
        code = soft_particles(code, "capk * k_alpha, 0.0, 1.0);\n")
    return code + nondir_light() if kind == "lit" else code


_CARD_SHADER = r'''shader_type spatial;
render_mode unshaded, cull_disabled, depth_draw_never, %(blend)s;
uniform sampler2D struct_tex : filter_linear_mipmap, repeat_enable;
uniform sampler2D lut_tex : source_color, filter_linear, repeat_enable;
uniform float struct_srgb = 0.0;
uniform float use_tex = 0.0;
uniform vec3 P4 = vec3(0.0, 0.3, 0.3);
uniform vec3 P8 = vec3(0.0);
uniform vec3 P14 = vec3(0.0, 3.0, 1.0);
uniform vec3 P16 = vec3(0.0, 0.0, 1.0);
uniform vec3 P17 = vec3(1.0, 1.0, 0.0);
uniform float rising = 0.0;
uniform float pulse_a = 0.0;
uniform float vel_on = 0.0;             // UE P15.x:carrier.bindings.facing = velocity_aligned
uniform vec3 vel_w = vec3(0.0);
uniform float grav = 0.0;
uniform float period = 1.0;
uniform float zmin = 0.0;
uniform float zrange = 0.01;
uniform float intensity = 3.0;
uniform float k_emit = 1.0;
uniform float col_srgb = 0.0;
uniform bool billboard = true;
// extended preset (agent_ext.py points_hlsl_ax): the per-pixel card extensions; all zero = the base card
uniform float ax_on = 0.0;
uniform float ax_delay = 0.0;           // gather_scatter.delay: UE moves the card's P4.x (in P4 here too) later by it
uniform vec3 X21 = vec3(0.0);           // uv_scroll u, v (UV per second); distortion
uniform vec3 X22 = vec3(0.0);           // z: dissolve amount (flicker is per card, in the particle shader)
uniform vec3 X23 = vec3(0.0);           // posterize steps; reveal mode (1 appear, 2 dissipate), seconds
uniform vec3 X24 = vec3(0.0);           // rim gain, power; seconds before dissipating starts
uniform vec3 X27 = vec3(0.0);           // polar_sweep mode (1 angular, 2 radial, 3 rotating), seconds or turns per second, amount
uniform vec3 X31 = vec3(0.0);           // approximate lighting on, ambient share
uniform float env = 1.0;
uniform float t_el = 0.0;
varying float v_idx;
varying float v_prog;
void vertex() {
	float idx = INSTANCE_CUSTOM.z;
	float prog = clamp(INSTANCE_CUSTOM.y, 0.0, 1.0);
	v_idx = idx; v_prog = prog;
	float s = 1.0;
	if (billboard) {
		float ang = INSTANCE_CUSTOM.x;
		vec3 back = normalize(INV_VIEW_MATRIX[2].xyz);
		vec3 velW = vel_w + vec3(0.0, grav * prog * period, 0.0);
		vec3 vs = velW - dot(velW, back) * back;
		float spd = length(vs);
		float von = vel_on * step(0.01, spd);
		vec3 ax = normalize(mix(normalize(INV_VIEW_MATRIX[1].xyz), vs / max(spd, 1e-4), von));
		vec3 px = normalize(cross(ax, back));
		float strL = 1.0 + von * 2.0 * spd;
		mat4 mw = mat4(vec4(px, 0.0), vec4(ax, 0.0), vec4(back, 0.0), MODEL_MATRIX[3]);
		mw = mw * mat4(vec4(cos(ang), -sin(ang), 0.0, 0.0), vec4(sin(ang), cos(ang), 0.0, 0.0), vec4(0.0, 0.0, 1.0, 0.0), vec4(0.0, 0.0, 0.0, 1.0));
		MODELVIEW_MATRIX = VIEW_MATRIX * mw * mat4(vec4(length(MODEL_MATRIX[0].xyz) * s, 0.0, 0.0, 0.0), vec4(0.0, length(MODEL_MATRIX[1].xyz) * s * strL, 0.0, 0.0), vec4(0.0, 0.0, length(MODEL_MATRIX[2].xyz), 0.0), vec4(0.0, 0.0, 0.0, 1.0));
		MODELVIEW_NORMAL_MATRIX = mat3(MODELVIEW_MATRIX);
	} else {
		VERTEX *= s;
	}
}
void fragment() {
	float TreeTime = t_el + P4.x - ax_delay;
	vec2 uv0 = vec2(UV.x, 1.0 - UV.y);
	float r = length(uv0 - 0.5);
	float disc = 1.0 - smoothstep(0.30, 0.5, r);
	float FbCols = max(P8.x, 1.0); float FbRows = max(P8.y, 1.0); float FbFps = P8.z;
	float fbN = FbCols * FbRows;
	float fbOnce = step(FbFps, -0.001);
	float fbT = max(TreeTime - P4.x, 0.0) * abs(FbFps) / fbN + v_idx * (1.0 - fbOnce);
	float fbLin = max(TreeTime - P4.x, 0.0) * abs(FbFps) / fbN;
	float fbF = floor(mix(mix(fract(fbT), v_prog, rising), clamp(fbLin, 0.0, 1.0), fbOnce) * fbN);
	fbF = min(fbF, fbN - 1.0);
	float fbAlive = mix(1.0, 1.0 - step(1.0, fbLin), fbOnce);
	vec2 fbCell = vec2(mod(fbF, FbCols), floor(fbF / FbCols));
	vec2 uvA = clamp(uv0, 0.0, 1.0);
	if (ax_on > 0.5) {
		float scrollOn = step(1e-4, abs(X21.x) + abs(X21.y)) * step(FbCols * FbRows, 1.5);
		uvA = mix(uvA, fract(uvA + X21.xy * TreeTime), scrollOn);
		uvA = clamp(uvA + X21.z * 0.12 * vec2(sin(uv0.y * 17.0 + TreeTime * 3.1 + v_idx * 9.0), cos(uv0.x * 13.0 + TreeTime * 2.3 + v_idx * 5.0)), 0.0, 1.0);
	}
	vec2 fbUV = (uvA + fbCell) / vec2(FbCols, FbRows);
	vec3 tx = textureLod(struct_tex, fbUV, 0.0).rgb;
	float texA = mix(tx.r, mix(tx.r / 12.92, pow((tx.r + 0.055) / 1.055, 2.4), step(0.04045, tx.r)), struct_srgb);
	float useT = clamp(use_tex, 0.0, 1.0);
	float edgeFix = step(1.5, use_tex);
	float vig = 1.0 - smoothstep(0.28, 0.5, r);
	float shape = mix(disc, texA * mix(1.0, vig, edgeFix), useT);
	vec3 col = mix(COLOR.rgb, mix(COLOR.rgb / 12.92, pow((COLOR.rgb + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), COLOR.rgb)), col_srgb);
	float a = shape * COLOR.a * mix(1.0, fbAlive, useT);
	col *= mix(1.0, mix(0.35 + 0.65 * texA, 0.72 + 0.28 * texA, step(0.001, P16.x)), edgeFix);
	if (ax_on > 0.5) {
		float St = P4.x;
		float Tot = max(P14.y, 1e-3);
		vec2 nq = uv0 * 6.0 + v_idx * 17.0; vec2 ni = floor(nq); vec2 nf = fract(nq); nf = nf * nf * (3.0 - 2.0 * nf);
		float n00 = fract(sin(dot(ni, vec2(127.1, 311.7))) * 43758.5453);
		float n10 = fract(sin(dot(ni + vec2(1.0, 0.0), vec2(127.1, 311.7))) * 43758.5453);
		float n01 = fract(sin(dot(ni + vec2(0.0, 1.0), vec2(127.1, 311.7))) * 43758.5453);
		float n11 = fract(sin(dot(ni + vec2(1.0, 1.0), vec2(127.1, 311.7))) * 43758.5453);
		float nz = mix(mix(n00, n10, nf.x), mix(n01, n11, nf.x), nf.y);
		float lifeT = mix(clamp((TreeTime - St) / Tot, 0.0, 1.0), v_prog, rising);
		float ero = clamp(X22.z, 0.0, 1.0) * lifeT;
		a *= mix(1.0, smoothstep(ero, ero + 0.08, nz), step(1e-4, X22.z));
		float rvT = clamp((TreeTime - St) / max(X23.z, 1e-3), 0.0, 1.0);
		a *= mix(1.0, smoothstep(1.0 - rvT, 1.0 - rvT + 0.1, nz), step(0.5, X23.y) * step(X23.y, 1.5));
		float rvD = clamp((TreeTime - St - X24.z) / max(X23.z, 1e-3), 0.0, 1.0);
		a *= mix(1.0, 1.0 - smoothstep(1.0 - rvD, 1.0 - rvD + 0.1, nz), step(1.5, X23.y));
		float pAng = atan(uv0.y - 0.5, uv0.x - 0.5) / 6.2831853 + 0.5;
		float pT = clamp((TreeTime - St) / max(X27.y, 1e-3), 0.0, 1.0);
		float pm = X27.x;
		a *= mix(1.0, 1.0 - smoothstep(pT, pT + 0.04, pAng), step(0.5, pm) * step(pm, 1.5));
		a *= mix(1.0, 1.0 - smoothstep(pT, pT + 0.08, r * 2.0), step(1.5, pm) * step(pm, 2.5));
		a *= mix(1.0, mix(1.0, 0.25 + 0.75 * fract(pAng - TreeTime * X27.y), clamp(X27.z, 0.0, 1.0)), step(2.5, pm));
		float ax_pulse = 0.85 + 0.15 * sin(TreeTime * 4.0 + v_idx * 12.0);   // the particle shader put it in COLOR; UE multiplies it last
		col /= ax_pulse;
		col = mix(col, floor(col * max(X23.x, 2.0) + 0.5) / max(X23.x, 2.0), step(1.5, X23.x));
		col += col * X24.x * pow(clamp(r * 2.0, 0.0, 1.0), max(X24.y, 0.5));
		col *= mix(1.0, X31.y + (1.0 - X31.y) * (1.0 - uvA.y), X31.x);
		col *= ax_pulse;
	}
	ALBEDO = col * intensity * k_emit;
	ALPHA = clamp(a, 0.0, 1.0);
}
'''


def _v3(v):
    return "Vector3(%.5f, %.5f, %.5f)" % (float(v[0]), float(v[1]), float(v[2]))


def _set(n, k, val):
    return f"\t{n}mat.set_shader_parameter('{k}', {val})"


_ADD_MODE = re.compile(r"(render_mode[^;\n]*\bblend_add)(?![^;\n]*fog_disabled)")


def _shader_lines(n, code):
    # UE: fog only dims an additive surface, it adds no fog colour to it. Godot adds fog colour x ALPHA, which shows
    # as a haze where many faint additive layers overlap.
    code = _ADD_MODE.sub(r"\1, fog_disabled", code, count=1)
    return [f"\tvar {n}s := Shader.new()", f"\t{n}s.code = {json.dumps(code, ensure_ascii=False)}",
            f"\tvar {n}mat := ShaderMaterial.new()", f"\t{n}mat.shader = {n}s"]


def mesh_kind(el):
    app = el.app
    lighting, blend = app.get("lighting", "unlit"), app.get("blend", "additive")
    if blend in ("opaque", "masked") and el.topo_car == "mesh":
        return ("solid_lit" if lighting in U.LIT_KINDS else "solid_unlit"), None
    if lighting in U.LIT_KINDS:
        return "lit", None
    return "unlit", ("additive" if blend == "additive" else "alpha")


def mesh_params(el, prim, branch="single"):
    env = (el.raw.get("phase") or {}).get("envelope") or {}
    prim_t = prim if branch == "single" else {"strip": "arc", "ring_stack": "funnel"}.get(branch, "sphere")
    params, st, lut, unmapped = U.technique_params(el.car, env, el.raw.get("motion", []), prim=prim_t)
    for u in unmapped:
        deg(el, f"外观技法 {u} UE 母材质也未映射(UE 同样记降级),不生效")
    alias = {"funnel": "funnel", "cylinder": "cylinder", "cone": "cone", "beam": "cylinder", "pillar": "cylinder", "column": "cylinder"}
    if branch == "single" and alias.get(str(prim)) in ("cylinder", "cone", "funnel"):
        params["CapKill"] = 1.0
        params["P3"][0] = 0.0
    elif branch == "mesh_particle":
        params["P3"][0] = 0.0
        is_fbx = isinstance(prim, str) and (prim.startswith("fbx:") or prim.startswith("mesh:"))
        if not _facing_quad(el, prim) and not is_fbx and not params.get("TexColor"):
            params["FresnelGain"] = max(params.get("FresnelGain", 0.0), 0.8)
    elif branch == "ring_stack":
        params["P3"][0] = 0.0
        params["CapKill"] = 0.0
        if el.cp.get("bands") is not None:
            params["P1"][0] = float(el.cp.get("bands"))
    elif branch == "strip":
        if params["P0"][0] == 0.0 and params["P0"][1] == 0.0:
            params["P0"][0] = 0.6
    return params, st, lut


def _facing_quad(el, prim):
    if str(prim) not in ("plane", "quad", "disc", "disk", "ring", "facing_plane", "facing_disc", "facing_quad"):
        return False
    if str(prim).startswith("facing_"):
        return True
    cp = el.cp
    fwd = (cp.get("orientation") or {}).get("forward") if isinstance(cp.get("orientation"), dict) else None
    facing = str((el.car.get("bindings") or {}).get("facing") or "")
    return bool(cp.get("upright")) or fwd == "camera" or facing in ("camera_plane", "camera_position")


def mesh_material(el, prim, overrides=None, branch="single", billboard=False):
    cm = custom_mat.spec_of(el)
    if cm is not None:                             # custom material: replaces the technique chain (UE AGENT_EXT)
        part = custom_mat.mesh_material(el, prim, cm, billboard=billboard)
        if part is not None:
            return part
    n = el.n
    params, st_ref, lut = mesh_params(el, prim, branch)
    if callable(overrides):
        overrides(params)
    elif overrides:
        for k, v in overrides.items():
            params[k] = list(v) if isinstance(v, (list, tuple)) else v
    _extra_keys(el, set(READ_KEYS))
    kind, blend = mesh_kind(el)
    if el.app.get("lighting") in ("six_way", "smoke_lit", "subsurface", "wet_lit") and kind in ("lit", "solid_lit"):
        _note(el, f"lighting={el.app.get('lighting')} 在 UE 网格上也按普通 DefaultLit 出(与 UE 同)")
    if el.app.get("blend") == "alpha_composite":
        _note(el, "blend=alpha_composite UE 按 alpha 半透出(与 UE 同)")
    seed = _seed(el)
    notes = []
    st_path = U.resolve_texture_ref(st_ref, seed, notes)
    for m in notes:
        deg(el, m)
    L = _shader_lines(n, mesh_shader_code(kind, blend))
    st = stage_tex(st_path, el.lib)
    if st is None:
        deg(el, f"贴图 {st_ref!r} 取不到文件(UE 会编译失败),Godot 不加载形状贴图")
    else:
        L += [_set(n, "struct_tex", f"ctx.texture('{st[0]}')"), _set(n, "struct_srgb", "1.0" if st[1] else "0.0")]
    nz_ref = params.get("NoisePng")
    nz_path = U.resolve_texture_ref(nz_ref, seed + "/noise") if nz_ref else os.path.join(U.NOISE_DIR, "common_distort.png")
    nz = stage_tex(nz_path, el.lib)
    if nz:
        L += [_set(n, "noise_tex", f"ctx.texture('{nz[0]}')"), _set(n, "noise_srgb", "1.0" if nz[1] else "0.0")]
    lid = stage_lut(lut, el.lib)
    if lid is None:
        deg(el, f"LUT {lut[1]!r} 取不到文件,退回 lut_fire.png")
        lid = stage_lut(("file", "lut_fire.png"), el.lib)
    L.append(_set(n, "lut_tex", f"ctx.texture('{lid}')"))
    for k in ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7"):
        L.append(_set(n, k, _v3(params[k])))
    L += ax_lines(lambda k, v: _set(n, k, _v3(v)), params)
    L += [_set(n, "intensity", "%.5f" % params["Intensity"]), _set(n, "fresnel_exp", "%.5f" % params["FresnelExp"]),
          _set(n, "fresnel_gain", "%.5f" % params["FresnelGain"]), _set(n, "cap_kill", "%.5f" % params["CapKill"]),
          _set(n, "tex_color", "%.5f" % params["TexColor"])]
    real = is_real_mesh(prim, branch)
    L += [_set(n, "k_emit", "%.5f" % (K_MESH[kind] if real else K_EMIT))]
    if real and kind in KA_MESH and KA_MESH[kind] != 1.0:
        L.append(_set(n, "k_alpha", "%.5f" % KA_MESH[kind]))
    if billboard:
        L.append(_set(n, "billboard", "true"))
    if getattr(el, "ue_zero_n", False):            # set by geometry_plan.make_plan from the mesh it chose
        L.append(_set(n, "ue_zero_n", "1.0"))
    if preset.FRESNEL_MASK:
        L.append(_set(n, "fresnel_mask", "1.0"))
    nm = el.techs.get("noise_mask") or {}
    if "sphere_cutout_radius_m" in nm:
        deg(el, "noise_mask.sphere_cutout_radius_m(世界空间球形挖空)未实现,不生效")
    el.rep.setdefault("materials", {})[el.eid] = {"shader": "mesh", "kind": kind, "blend": blend, "struct": U.rel_repo(st_path) if st_path else None,
                                                   "lut": list(map(str, lut)), "P": {k: [round(float(x), 4) for x in params[k]] for k in ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7")},
                                                   "intensity": params["Intensity"]}
    return Part(L)


_WISPY = ("bank_flip/smoke_puff/smoke_puff_14.png", (8.0, 8.0, 12.0))
NIAGARA_FLIP = {("explosion", None): _WISPY, ("explosion", "dirt_small"): _WISPY, ("explosion", "dirt_medium"): _WISPY,
                ("explosion", "fiery"): _WISPY, ("smoke", None): _WISPY, ("smoke", "dark"): _WISPY,
                ("smoke", "billow"): _WISPY, ("smoke", "ground_dust"): _WISPY}


def _zrange(el):
    tp, tt = el.tp, el.topo_t or "single_placement"
    c = tp.get("center") or tp.get("position") or [0.0, 1.0, 0.0]
    cy = float(c[1]) if isinstance(c, list) and len(c) > 1 else 1.0
    r = f(tp, "radius", 0.3)
    if tt == "sphere":
        lo, hi = cy - r, cy + r
    elif tt == "hemisphere":
        lo, hi = cy, cy + r
    elif tt in ("arc_circle", "cylinder", "cone"):
        h = f(tp, "height", 0.1)
        lo, hi = cy - h / 2.0, cy + h / 2.0
    elif tt == "box":
        sz = tp.get("size") or [2.0, 0.2, 2.0]
        h = float(sz[1]) if isinstance(sz, list) and len(sz) > 1 else 0.2
        lo, hi = cy - h / 2.0, cy + h / 2.0
    elif tt == "line":
        a, b = tp.get("from") or [0, 0, 0], tp.get("to") or [1, 0, 0]
        lo, hi = min(float(a[1]), float(b[1])), max(float(a[1]), float(b[1]))
    else:
        lo, hi = cy - 0.03, cy + 0.03
    return lo, max(hi - lo, 0.01)


# What the extended card material reads on top of CARD_READS (agent_ext.card_ax_vecs), and the lighting it approximates.
CARD_EXT_READS = {"uv_scroll", "distortion", "flicker", "dissolve", "posterize", "fresnel", "polar_sweep", "iridescent"}
CARD_EXT_LIT = {"lit", "smoke_lit", "wet_lit", "subsurface"}


def card_material(el, billboard=True):
    n = el.n
    cp = U.card_params(el)
    is_card = el.topo_car == "billboard"
    if is_card:
        _extra_keys(el, U.CARD_READS)
    ext_on = is_card and preset.AGENT_EXT
    for tn in (el.techs if is_card else ()):
        if tn not in U.CARD_READS and not (ext_on and tn in CARD_EXT_READS):
            if tn == "color_ramp" and set(el.techs[tn]) <= {"color", "color_to"}:
                continue
            _note(el, f"卡片(billboard)上的外观技法 {tn} UE 卡片母材质不读(只取其中 color / color_to),与 UE 同不生效")
    if is_card and "reveal_progress" in el.mot and not ext_on:
        _note(el, "卡片上的 motion.reveal_progress:UE 卡片分支不读(只有网格 / 条带母材质吃),与 UE 同不生效")
    if is_card and el.app.get("lighting", "unlit") != "unlit" and not (ext_on and el.app.get("lighting") in CARD_EXT_LIT):
        _note(el, f"卡片 lighting={el.app.get('lighting')}:UE 卡片一律 unlit(与 UE 同)")
    if is_card and el.app.get("blend") in ("masked", "opaque", "alpha_composite"):
        _note(el, f"卡片 blend={el.app.get('blend')}:UE 按 alpha 半透卡片出(与 UE 同)")
    look = cp["look"]
    blend = "blend_mix" if cp["alpha_card"] else "blend_add"
    em_spec = (getattr(el, "_em", None) or {}).get("spec") or {}
    em_nia = em_spec.get("mode") == "niagara"
    nia = (em_spec.get("niagara") or {}).get("cls") if em_nia else None
    if em_nia:
        ncls = str((em_spec.get("niagara") or {}).get("cls") or nia or "")
        blend = "blend_add" if ncls in ("spark", "fire") else "blend_mix"
        cp = dict(cp, intensity=max(f(el.ap, "intensity", 1.0), 0.05))
        nia_flip = NIAGARA_FLIP.get((ncls, (em_spec.get("niagara") or {}).get("var")))
        if nia_flip:
            cp = dict(cp, intensity=1.0)
    code, cm_sets, cm_rep = _CARD_SHADER % {"blend": blend}, [], None
    cm = custom_mat.spec_of(el) if is_card else None
    if cm is not None and em_nia:
        deg(el, "custom_material is not used: this card element is drawn as a look-alike of an engine particle system, "
                "and custom materials only go on plain cards (as in UE)")
        cm = None
    if cm is not None:                             # custom material: only the final colour / opacity change (UE CUSTOM_CARD)
        try:
            code, cm_sets, blend, cm_rep = custom_mat.card_code(el, cm, _CARD_SHADER)
        except custom_mat.CustomError as e:
            deg(el, f"{e}; the element keeps its default material")
            cm = None
    if cm is not None and cm.get("mask"):
        if not cp["card_tex"]:
            cp = dict(cp, card_tex=cm["mask"])    # on a card the mask is the card shape
        else:
            deg(el, "the card already takes its shape from the noise_mask texture: custom_material.mask is not applied on top (as in UE)")
    if not em_nia:                                 # the engine-particle look-alikes keep their own materials (as in UE)
        # UE: the card master's opacity goes through DepthFade with or without a custom material
        code = soft_particles(code, "\tALPHA = clamp(cm_op, 0.0, 1.0);\n" if cm is not None else "\tALPHA = clamp(a, 0.0, 1.0);\n")
    L = _shader_lines(n, code)
    use_tex, tex_path = 0.0, None
    if cp["card_tex"]:
        notes = []
        tex_path = U.resolve_texture_ref(cp["card_tex"], _seed(el), notes)
        for m in notes:
            deg(el, m)
        st = stage_tex(tex_path, el.lib)
        if st:
            L += [_set(n, "struct_tex", f"ctx.texture('{st[0]}')"), _set(n, "struct_srgb", "1.0" if st[1] else "0.0")]
            use_tex = 2.0 if (U.tex_edge(tex_path) > 0.06 or look in U.LOOK_PROFILE) else 1.0
        else:
            deg(el, f"卡片贴图 {cp['card_tex']!r} 取不到文件,按默认软圆盘出")
    lid = stage_lut(cp["lut"], el.lib) or stage_lut(("file", "lut_fire.png"), el.lib)
    L.append(_set(n, "lut_tex", f"ctx.texture('{lid}')"))
    p16, p17 = (0.0, 0.0, 1.0), (1.0, 1.0, 0.0)
    if look in U.LOOK_PROFILE:
        rr, sj, g0, g1, rate = U.LOOK_PROFILE[look]
        p16, p17 = (rr, sj, U.tex_content(tex_path)), (g0, g1, rate)
    zmin, zr = _zrange(el)
    if em_nia:
        use_tex = 0.0
        L.append(_set(n, "col_srgb", "1.0"))
        fp = os.path.join(U.BANK_ROOT, nia_flip[0]) if nia_flip else None
        st = stage_tex(fp, el.lib) if fp else None
        if st:
            use_tex, tex_path = 2.0, fp
            L += [_set(n, "struct_tex", f"ctx.texture('{st[0]}')"), _set(n, "struct_srgb", "1.0" if st[1] else "0.0")]
            cp = dict(cp, p8=nia_flip[1], rising=True)
    ax_delay = 0.0
    if ext_on and not em_nia:                      # extended cards: the per-pixel parameters (the particle shader has the rest)
        ax = em_spec.get("ax") or {}
        ax_delay = float(em_spec.get("start", cp["start"])) - cp["start"]
        L += [_set(n, "ax_on", "1.0"), _set(n, "ax_delay", "%.5f" % ax_delay)]
        L += [_set(n, "X%d" % k, _v3(ax["P%d" % k])) for k in (21, 22, 23, 24, 27, 31) if any(ax.get("P%d" % k) or ())]
        if em_spec.get("ax_used"):
            el.rep.setdefault("card_ext", {})[el.eid] = em_spec["ax_used"]
    L += [_set(n, "use_tex", "%.1f" % use_tex), _set(n, "P4", _v3((cp["start"] + ax_delay, 0.3, cp["spread"]))),
          _set(n, "P8", _v3(cp["p8"])), _set(n, "P14", _v3(cp["P14"])), _set(n, "P16", _v3(p16)), _set(n, "P17", _v3(p17)),
          _set(n, "rising", "1.0" if cp["rising"] else "0.0"), _set(n, "period", "%.4f" % cp["lifetime"]),
          _set(n, "zmin", "%.4f" % zmin), _set(n, "zrange", "%.4f" % zr),
          _set(n, "intensity", "%.4f" % cp["intensity"]), _set(n, "k_emit", "%.4f" % K_CARD),
          _set(n, "pulse_a", "%.4f" % f(el.mot.get("transform_curve") or {}, "pulse"))]
    vd = el.mot.get("velocity_direction") or {}
    vu = [0.0, 0.0, 0.0]
    d = vd.get("direction")
    if isinstance(d, list) and len(d) == 3:
        vu = [float(d[i]) * f(vd, "speed", 1.0) for i in range(3)]
    vu[0] += f(vd, "wind")
    from .common import u2g
    vg = u2g(vu)
    vg[1] += cp["rise_cm_s"] / 100.0 if abs(cp["rise_cm_s"]) > 1.0 else 0.0
    gr = f(el.mot.get("force") or {}, "gravity") if "force" in el.mot else 0.0
    if str((el.car.get("bindings") or {}).get("facing") or "") == "velocity_aligned":
        L += [_set(n, "vel_on", "1.0"), _set(n, "vel_w", _v3(vg)), _set(n, "grav", "%.4f" % gr)]
    if not billboard:
        L.append(_set(n, "billboard", "false"))
    for name, tid in cm_sets:
        L.append(_set(n, name, f"ctx.texture('{tid}')"))
    if cm_rep is not None:
        el.rep.setdefault("custom_materials", []).append(el.eid)
    el.rep.setdefault("materials", {})[el.eid] = {"shader": "custom_card" if cm_rep else "card", "blend": blend, "tex": U.rel_repo(tex_path) if tex_path else None,
                                                   "use_tex": use_tex, "lut": list(map(str, cp["lut"])), "rising": cp["rising"],
                                                   "look": look, "p8": cp["p8"], "intensity": cp["intensity"], "niagara_in_ue": nia}
    return Part(L, {"mats": True})


def particle_material(el, geo_entry=None):
    ge = geo_entry or {}
    if el.topo_car == "mesh":
        orient = (el.cp.get("orientation") or {}).get("forward") if isinstance(el.cp.get("orientation"), dict) else None
        vel_al = bool(ge.get("velocity_aligned")) or orient == "velocity"
        prim = el.cp.get("primitive", "sphere")
        bb = _facing_quad(el, prim) and not vel_al
        return mesh_material(el, prim, branch="mesh_particle", billboard=bb)
    return card_material(el, billboard=True)
