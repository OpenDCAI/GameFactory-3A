# -*- coding: utf-8 -*-
"""Strip material: the UE master material M_VFX_Tree as a Godot spatial shader, with the same technique
parameters.
"""
import hashlib
import json
import os

from . import custom_mat
from . import preset
from .common import VFX_EDIT, deg

HERE = os.path.dirname(os.path.abspath(__file__))
NOISE_DIR = os.path.join(VFX_EDIT, "data", "tex3b", "shape_noise")
LUT_DIR = os.path.join(VFX_EDIT, "data", "tex3b", "luts")

DEFAULTS = {
    "P0": (0.15, -0.35, 0.08), "P1": (0.0, 0.12, 0.30), "P2": (0.0, 3.0, 0.02),
    "P3": (0.35, 1.5, 1.8), "P4": (0.0, 3.0, 0.0), "P5": (0.0, 0.0, 0.0), "P6": (0.0, 0.0, 0.0), "P7": (0.0, 0.0, 0.0),
    "Intensity": 5.0, "FresnelExp": 3.0, "FresnelGain": 0.0, "CapKill": 0.0, "TexColor": 0.0,
}
CURVE_MODES = {"ease_out": 0, "constant": 1, "linear_up": 2, "linear_down": 3, "ease_in": 4, "pulse": 5, "flicker": 6}
LIT = ("lit", "smoke_lit", "six_way", "wet_lit", "subsurface")
FPS, N_FRAMES = 30, 90
GODOT_GAIN = 0.70
UE_FRAME_SHIFT = 0
TIME_OFFSET = -UE_FRAME_SHIFT / 30.0


def _hex_rgb(h):
    h = str(h).lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


READ_KEYS = {"uv_scroll": {"scroll", "noise_scale"}, "dissolve": {"amount", "softness", "texture"}, "distortion": {"strength"},
             "polar_sweep": {"mode"}, "posterize": {"steps"}, "color_ramp": {"lut", "color", "color_to"},
             "fresnel": {"power", "intensity"}, "noise_mask": {"texture", "as_color"}, "flicker": {"rate"},
             "wetness": {"smoothness", "rim"}, "flipbook": {"layout", "fps"}}
READ_APP = {"intensity", "color", "color_to", "lut", "structure"}
_READ_EXT = {"polar_sweep": {"duration", "rate", "amount", "scroll", "texture"}, "uv_scroll": {"tile", "offset"},
             "noise_mask": {"tile", "offset"}, "flipbook": {"texture"}}      # read in addition under the extended preset
REPORT_UE_SAME = True


def audit_unread(el):
    if not REPORT_UE_SAME:
        return
    for tech in (el.app.get("techniques") or []):
        name, tp = tech.get("technique"), tech.get("params") or {}
        if name in READ_KEYS:
            for k in tp:
                if k not in READ_KEYS[name] and not str(k).startswith("sphere_cutout") and not (preset.AGENT_EXT and k in _READ_EXT.get(name, ())):
                    deg(el, f"{name}.{k} 不生效(与 UE 同口径:technique_params 不读)")
    for k in el.ap:
        if k not in READ_APP and not (k == "custom_material" and preset.CUSTOM_MATERIAL):
            deg(el, f"appearance.params.{k} 不生效(与 UE 同口径:technique_params 不读)")
    for k in el.cp:
        deg(el, f"carrier.params.{k} 不生效(与 UE 同口径:条带分支不读)")
    r = el.rate or {}
    if (r.get("technique") == "burst" and int(float(r.get("count", 1) or 1)) > 1) or r.get("technique") not in ("burst", None):
        deg(el, f"spawn.rates({r.get('technique')} {r.get('count', r.get('per_second', ''))})不生效(与 UE 同口径:条带按拓扑建网格,数量由 bolts / strips / 层数决定)")


def _AX():
    from . import ext
    return ext.ax()


def technique_params(el, motion=None, prim="strip"):
    car = el.car
    app = car.get("appearance") or {}
    params = {k: (list(v) if isinstance(v, tuple) else v) for k, v in DEFAULTS.items()}
    p0, p1, p2, p3, p4, p5, p6 = (list(DEFAULTS[k]) for k in ("P0", "P1", "P2", "P3", "P4", "P5", "P6"))
    p0[0] = p0[1] = 0.0
    p1[1] = 0.05
    struct, lut = "ink_shape.png", ("file", "lut_fire.png")
    unmapped = []
    irid = False
    for tech in app.get("techniques", []) or []:
        name = tech.get("technique")
        tp = tech.get("params") or {}
        if name == "uv_scroll":
            sc = tp.get("scroll", [0.15, -0.35])
            p0[0], p0[1] = float(sc[0]), float(sc[1])
            if "noise_scale" in tp:
                p2[1] = float(tp["noise_scale"])
        elif name == "dissolve":
            p1[1] = float(tp.get("amount", 0.30))
            p1[2] = float(tp.get("softness", 0.20))
            if tp.get("texture"):
                params["NoisePng"] = tp["texture"]
        elif name == "distortion":
            p0[2] = float(tp.get("strength", 0.10))
        elif name == "polar_sweep":
            if tp.get("mode") == "off":
                p2[0] = 0.0
                p3[0] = 0.0
            else:
                p2[0] = 1.0
                if preset.AGENT_EXT:                     # a duration or a rate = a sweep in time (P8 of the extended master)
                    sw = _AX().mesh_sweep_vec(tp, (el.raw.get("phase") or {}).get("envelope") or {})
                    if sw:
                        params["P8"] = list(sw)
                    if isinstance(tp.get("scroll"), list) and len(tp["scroll"]) == 2:
                        p0[0], p0[1] = float(tp["scroll"][0]), float(tp["scroll"][1])
                    if isinstance(tp.get("texture"), str) and struct == "ink_shape.png":
                        struct = tp["texture"]
        elif name == "posterize":
            p1[0] = float(tp.get("steps", 4))
        elif name == "color_ramp":
            if tp.get("lut"):
                lut = ("file", tp["lut"])
        elif name == "fresnel":
            params["FresnelExp"] = float(tp.get("power", 3.0))
            params["FresnelGain"] = float(tp.get("intensity", 1.0))
        elif name == "noise_mask":
            struct = tp.get("texture", struct)
            if tp.get("as_color"):
                params["TexColor"] = 1.0
                p3[0] = 0.0
            if "sphere_cutout_radius_m" in tp:
                unmapped.append("noise_mask.sphere_cutout(条带母材质无球形挖空)")
        elif name == "flicker":
            p5[2] = float(tp.get("rate", 10.0))
        elif name == "wetness":
            sm = float(tp.get("smoothness", 0.7))
            params["FresnelExp"] = 2.0 + 6.0 * max(0.0, min(1.0, sm))
            params["FresnelGain"] = max(float(params.get("FresnelGain", 0.0)), float(tp.get("rim", 0.35)))
        elif name == "flipbook":
            lay = str(tp.get("layout", "8x8")).lower().split("x")
            if len(lay) == 2 and lay[0].isdigit() and lay[1].isdigit():
                p6[0], p6[1] = float(lay[0]), float(lay[1])
            params["_fb_fps"] = float(tp.get("fps", 12.0))
            if preset.AGENT_EXT and tp.get("texture"):   # a texture written in the flipbook technique is the shape too
                struct = tp["texture"]
        elif name == "iridescent" and preset.AGENT_EXT:  # rainbow band + rim
            irid = True
            params["FresnelExp"] = float(tp.get("power", 2.5))
            params["FresnelGain"] = max(float(params.get("FresnelGain", 0.0)), float(tp.get("intensity", 1.2)))
        else:
            unmapped.append(name)
    colors = {}
    for tech in app.get("techniques", []) or []:
        tp = tech.get("params") or {}
        for k in ("color", "color_to"):
            if k in tp and k not in colors:
                colors[k] = tp[k]
    shared = app.get("params") or {}
    for k in ("color", "color_to"):
        if k in shared and k not in colors:
            colors[k] = shared[k]
    if "color" in colors:
        c0 = _hex_rgb(colors["color"])
        c1 = _hex_rgb(colors.get("color_to", colors["color"]))
        lut = ("grad", c0, c1)
    if "intensity" in shared:
        params["Intensity"] = float(shared["intensity"]) * 4.0
    if "lut" in shared:
        lut = ("file", shared["lut"])
    if irid:
        lut = ("file", _AX().IRID_LUT)
    if "structure" in shared:
        struct = shared["structure"]
    if isinstance(app.get("emissive"), dict):
        params["Intensity"] = float(app["emissive"].get("multiplier", 1.0)) * 4.0
    env = (el.raw.get("phase") or {}).get("envelope") or {}
    start = float(env.get("start", 0.0) or 0.0)
    total = sum(float(env.get(k, 0.0) or 0.0) for k in ("appearance", "climax", "sustain", "dissipation"))
    if total <= 0:
        total = N_FRAMES / FPS
    p4[0], p4[1] = start, total
    p5[0], p5[1] = total, float(env.get("dissipation", 0.0) or 0.0)
    for m in motion or []:
        if m.get("technique") == "reveal_progress":
            mode = (m.get("params") or {}).get("mode", "appear")
            p4[2] = 5.0 if mode in ("burst", "decay", "fade") else \
                2.0 if mode in ("dissolve", "disappear", "vanish") else \
                4.0 if mode in ("unroll", "sheet", "sweep") else 1.0
            if p4[2] != 5.0:
                rise = float(env.get("appearance", 0.0) or 0.0) + float(env.get("climax", 0.0) or 0.0)
                if rise > 0:
                    p4[1] = rise
    if isinstance(struct, str) and struct.startswith("flip:"):
        unmapped.append(f"贴图 {struct}(图集)")
    elif params.get("_fb_fps") is not None and p6[0] > 0:
        p6[2] = params["_fb_fps"]
    p7 = [float(CURVE_MODES.get(str(env.get("curve", "ease_out")), 0)), 0.0, 0.0]
    params.update({"P0": p0, "P1": p1, "P2": p2, "P3": p3, "P4": p4, "P5": p5, "P6": p6, "P7": p7})
    if preset.AGENT_EXT:                             # tile / offset -> P9 / P10; P8..P10 reach the shader only on the extended master
        params.update(_AX().mesh_tile_vecs(app))
        params["_ax"] = bool(_AX().wants_mesh_ax(app)) and not any(
            "sphere_cutout_radius_m" in (t.get("params") or {}) for t in app.get("techniques", []) or [])
    return params, struct, lut, unmapped


def master_kind(el):
    app = el.car.get("appearance") or {}
    if app.get("lighting", "unlit") in LIT:
        return "lit"
    return "additive" if app.get("blend", "additive") == "additive" else "alpha"


# ------------------------------------------------------------------------------------------------------------
# ------------------------------------------------------------------------------------------------------------
def _resolve_struct(el, ref):
    if not ref:
        return None
    if isinstance(ref, str) and ref.startswith("bank:"):
        from . import materials
        return materials.resolve_bank(el, ref)
    if os.path.isabs(ref) and os.path.exists(ref):
        return ref
    for base in (VFX_EDIT, NOISE_DIR):
        p = os.path.join(base, ref)
        if os.path.exists(p):
            return p
    deg(el, f"贴图 {ref!r} 找不到,用默认 ink_shape.png")
    return os.path.join(NOISE_DIR, "ink_shape.png")


def stage_rgba(path, lib_dir):
    from PIL import Image
    tid = "sx_" + hashlib.md5(os.path.abspath(path).encode("utf-8")).hexdigest()[:12]
    dst = os.path.join(lib_dir, "textures", tid + ".png")
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        Image.open(path).convert("RGBA").save(dst)
    return tid


def lut_bytes(el, spec):
    if spec[0] == "raw":
        return [c for px in spec[1] for c in px]
    if spec[0] == "grad":
        c0, c_mid, c1 = (0, 0, 0), spec[1], spec[2]
        out = []
        for i in range(256):
            t = i / 255
            a, b, tt = (c0, c_mid, t * 2) if t < 0.5 else (c_mid, c1, (t - 0.5) * 2)
            out += [int(a[k] + (b[k] - a[k]) * tt) for k in range(3)]
        return out
    name = spec[1]
    p = name if os.path.isabs(name) else os.path.join(LUT_DIR, name)
    if not os.path.exists(p):
        deg(el, f"LUT {name!r} 找不到,用 lut_fire.png")
        p = os.path.join(LUT_DIR, "lut_fire.png")
    from PIL import Image
    im = Image.open(p).convert("RGB").resize((256, 1), Image.BILINEAR)
    return [c for px in im.getdata() for c in px]


# ------------------------------------------------------------------------------------------------------------
# ------------------------------------------------------------------------------------------------------------
SHADER = r'''shader_type spatial;
render_mode %(mode)s, cull_disabled, depth_draw_never, %(blend)s;
uniform sampler2D struct_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform sampler2D noise_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform sampler2D lut_tex : source_color, filter_linear, repeat_disable;
uniform vec3 P0; uniform vec3 P1; uniform vec3 P2; uniform vec3 P3; uniform vec3 P4; uniform vec3 P5; uniform vec3 P6; uniform vec3 P7;
uniform float Intensity = 5.0; uniform float FresnelExp = 3.0; uniform float FresnelGain = 0.0; uniform float CapKill = 0.0;
uniform float TexColor = 0.0;
uniform float FresnelMask = 0.0;
uniform float Gain = 1.0;
uniform float env = 1.0;
uniform float t_el = 0.0;
uniform float TimeOffset = 0.0;
void fragment() {
  float TreeTime = t_el + P4.x + TimeOffset;
  float ScrollU = P0.x; float ScrollV = P0.y; float Distort = P0.z;
  float Steps = P1.x; float EroAmt = P1.y; float EroSmooth = P1.z;
  float Polar = P2.x; float NzTile = P2.y; float LutShift = P2.z;
  float HeightPow = P3.x; float HeatGain = P3.y; float AlphaGain = P3.z;
  float Start = P4.x; float Dur = max(P4.y, 1e-3); float RevealMode = P4.z;
  float Total = max(P5.x, Dur); float FadeOut = P5.y;
  float FbCols = P6.x; float FbRows = P6.y; float FbFps = P6.z;
  float t = clamp((TreeTime - Start) / Dur, 0.0, 1.0);
  float envl = smoothstep(0.0, 0.10, t) * (1.0 - smoothstep(0.80, 1.0, t));
  float CurveMode = P7.x;
  float inWin = step(0.0, TreeTime - Start) * step(TreeTime - Start, Dur);
  float envC = inWin * (1.0 - smoothstep(0.97, 1.0, t));
  float envU = t * inWin * (1.0 - smoothstep(0.94, 1.0, t));
  float envD = (1.0 - t) * smoothstep(0.0, 0.03, t);
  float envI = t * t * inWin * (1.0 - smoothstep(0.94, 1.0, t));
  float envP = envl * (0.3 + 0.7 * (0.5 + 0.5 * sin(TreeTime * 6.2831853 * 2.0)));
  float envF = envl * mix(0.2, 1.0, step(0.4, fract(floor(TreeTime * 12.0) * 0.61803398875 + 0.17)));
  envl = mix(envl, envC, step(0.5, CurveMode) * step(CurveMode, 1.5));
  envl = mix(envl, envU, step(1.5, CurveMode) * step(CurveMode, 2.5));
  envl = mix(envl, envD, step(2.5, CurveMode) * step(CurveMode, 3.5));
  envl = mix(envl, envI, step(3.5, CurveMode) * step(CurveMode, 4.5));
  envl = mix(envl, envP, step(4.5, CurveMode) * step(CurveMode, 5.5));
  envl = mix(envl, envF, step(5.5, CurveMode));
  vec2 uv = UV;
  vec2 cuv = uv - 0.5;
  vec2 pol = vec2(clamp(length(cuv) * 2.0, 0.0, 1.0), fract(0.5 + atan(cuv.y, cuv.x) / 6.2831853));
  vec2 buv = mix(uv, pol, Polar);
  float v = buv.y;
  vec2 suv = buv + vec2(ScrollU, ScrollV) * TreeTime;
  vec2 nuv = buv * NzTile + vec2(0.13, -0.07) * TreeTime;
  vec2 nz2 = texture(noise_tex, nuv).rg;
  vec2 d = (nz2 * 2.0 - 1.0) * Distort;
  float nzR = texture(noise_tex, uv * NzTile).r;
  vec4 st4 = texture(struct_tex, suv + d);
  float g = st4.r;
  float fbOn = step(0.5, FbCols);
  float fbN = max(FbCols * FbRows, 1.0);
  float fbT = max(TreeTime - Start, 0.0) * abs(FbFps);
  float fbF = mix(floor(fract(fbT / fbN) * fbN), min(floor(fbT), fbN - 1.0), step(FbFps, -0.001));
  vec2 fbCell = vec2(mod(fbF, max(FbCols, 1.0)), floor(fbF / max(FbCols, 1.0)));
  vec2 fbUV = (clamp(uv + d, 0.0, 1.0) + fbCell) / vec2(max(FbCols, 1.0), max(FbRows, 1.0));
  vec4 fb4 = texture(struct_tex, fbUV);
  g = mix(g, fb4.r, fbOn);
  st4 = mix(st4, fb4, fbOn);
  g = mix(g, st4.a * (0.15 + 0.85 * nzR), TexColor);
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
  float alpha = clamp((field - ero) / max(EroSmooth, 1e-4), 0.0, 1.0) * AlphaGain;
  alpha *= mix(envl, 1.0, step(0.5, RevealMode));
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
  vec3 col = texture(lut_tex, vec2(lutU, 0.5)).rgb;
  col = mix(col, st4.rgb, TexColor);
  float edgeW = max(EroSmooth, 1e-4) * 2.0;
  float edge = TexColor * step(0.5, RevealMode) * clamp(1.0 - abs(field - ero) / edgeW, 0.0, 1.0) * step(0.02, ero);
  vec3 edgeCol = texture(lut_tex, vec2(0.95, 0.5)).rgb * 3.0;
  col = mix(col, edgeCol, edge);
  alpha = max(alpha, edge * 0.9 * step(0.5, RevealMode) * TexColor);
  alpha = clamp(alpha, 0.0, 1.0);
  // ---- build_master: rgb x Intensity + Fresnel rim, gated by the envelope ----
  // UE builds every strip mesh procedurally and writes no normals, so its Fresnel node reads 1 on every pixel and
  // CapKill (1 - |vertex normal z|) stays 1: FresnelExp and CapKill have no effect on strips.
  // The rim covers the whole strip (its 0.6 opacity also lets the strip colour through where the field is eroded);
  // VFX_FRESNEL_MASK=1 limits it to the field alpha (off in the dataset presets).
  float gate = mix(smoothstep(0.0, 0.10, t) * (1.0 - smoothstep(0.80, 1.0, t)), step(0.001, t), step(0.5, P4.z));
  float fmul = FresnelGain * gate;
  float fmask = mix(1.0, alpha, FresnelMask);
  vec3 fcol = texture(lut_tex, vec2(0.9, 0.5)).rgb;
  vec3 emi = col * Intensity + fmul * fcol * fmask;
  float a2 = alpha + fmul * 0.6 * fmask;
%(out)s
}
'''
OUT = {
    "additive": "  ALBEDO = emi * Gain;\n  ALPHA = clamp(a2, 0.0, 1.0);",
    "alpha": "  ALBEDO = emi * Gain;\n  ALPHA = clamp(a2, 0.0, 1.0);",
    "lit": "  ALBEDO = col;\n  EMISSION = emi * 0.15 * Gain;\n  ROUGHNESS = 0.25;\n  SPECULAR = 0.5;\n  ALPHA = clamp(a2, 0.0, 1.0);",
}


def shader_code(kind):
    code = SHADER % {"mode": "unshaded" if kind != "lit" else "diffuse_burley, specular_schlick_ggx",
                     "blend": "blend_add" if kind == "additive" else "blend_mix", "out": OUT[kind]}
    from . import materials
    code = materials.mesh_ax(code, "  ")
    code = materials.soft_particles(code, "  ALPHA = clamp(a2, 0.0, 1.0);\n")   # extended preset: the translucent master fades at opaque surfaces
    if kind == "lit":                                    # UE strips use the same translucent lit master (see materials.nondir_light)
        code += materials.nondir_light()
    return code


def _v3(v):
    return "Vector3(%.5f, %.5f, %.5f)" % (float(v[0]), float(v[1]), float(v[2]))


class MatBuilder:
    def __init__(self, el, params, struct_ref, lut_spec, unmapped):
        self.el, self.params = el, params
        self.kind = master_kind(el)
        self.lines = []
        self.mats = []
        n = el.n
        for u in unmapped:
            deg(el, f"appearance.technique {u} 未映射到条带母材质(UE 同样记 未映射到 M_VFX_Tree)")
        code, self.custom = shader_code(self.kind), None
        cm = custom_mat.spec_of(el)
        if cm is not None:                             # custom material: one material for every part of the strip (as in UE)
            try:
                code, self.custom, rep = custom_mat.mesh_code(el, cm, "strip", strip=True)
                el.rep.setdefault("materials", {})[el.eid] = rep
                el.rep.setdefault("custom_materials", []).append(el.eid)
            except custom_mat.CustomError as e:
                deg(el, f"{e}; the element keeps its default material")
        self.lines += [f"\tvar {n}sh := Shader.new()", f"\t{n}sh.code = {json.dumps(code, ensure_ascii=False)}"]
        sp = _resolve_struct(el, struct_ref) if struct_ref != "ink_shape.png" else os.path.join(NOISE_DIR, "ink_shape.png")
        if not sp or not os.path.exists(sp):
            sp = os.path.join(NOISE_DIR, "ink_shape.png")
        self.lines.append(f"\tvar {n}st: Texture2D = ctx.texture('{stage_rgba(sp, el.lib)}')")
        npng = params.get("NoisePng")
        npath = _resolve_struct(el, npng) if npng else os.path.join(NOISE_DIR, "common_distort.png")
        if not npath or not os.path.exists(npath):
            npath = os.path.join(NOISE_DIR, "common_distort.png")
        self.lines.append(f"\tvar {n}nz: Texture2D = ctx.texture('{stage_rgba(npath, el.lib)}')")
        lb = lut_bytes(el, lut_spec)
        self.lines += [f"\tvar {n}lut := ImageTexture.create_from_image(Image.create_from_data(256, 1, false, Image.FORMAT_RGB8, "
                       f"PackedByteArray([{', '.join(str(x) for x in lb)}])))"]

    def make(self, k, override=None):
        n = self.el.n
        p = dict(self.params)
        for kk, vv in (override or {}).items():
            p[kk] = vv
        m = f"{n}m{k}"
        if self.custom is not None:
            L = [f"\tvar {m} := ShaderMaterial.new()", f"\t{m}.shader = {n}sh"]
            L += [f"\t{m}.set_shader_parameter('{name}', ctx.texture('{tid}'))" for name, tid in self.custom]
            L.append(f"\t{m}.set_shader_parameter('ue_zero_n', 1.0)")    # UE strip meshes carry no normals
            self.lines += L
            self.mats.append(m)
            return m
        L = [f"\tvar {m} := ShaderMaterial.new()", f"\t{m}.shader = {n}sh",
             f"\t{m}.set_shader_parameter('struct_tex', {n}st)", f"\t{m}.set_shader_parameter('noise_tex', {n}nz)",
             f"\t{m}.set_shader_parameter('lut_tex', {n}lut)"]
        for pn in ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7"):
            L.append(f"\t{m}.set_shader_parameter('{pn}', {_v3(p[pn])})")
        from . import materials
        L += materials.ax_lines(lambda k, v: f"\t{m}.set_shader_parameter('{k}', {_v3(v)})", p)
        for pn in ("Intensity", "FresnelExp", "FresnelGain", "CapKill", "TexColor"):
            L.append(f"\t{m}.set_shader_parameter('{pn}', {float(p.get(pn, DEFAULTS[pn])):.5f})")
        if preset.FRESNEL_MASK:
            L.append(f"\t{m}.set_shader_parameter('FresnelMask', 1.0)")
        L.append(f"\t{m}.set_shader_parameter('Gain', {GODOT_GAIN:.4f})")
        L.append(f"\t{m}.set_shader_parameter('TimeOffset', {TIME_OFFSET:.5f})")
        self.lines += L
        self.mats.append(m)
        return m
