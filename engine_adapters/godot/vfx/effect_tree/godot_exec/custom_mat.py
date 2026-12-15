# -*- coding: utf-8 -*-
"""Custom materials: `carriers[].appearance.params.custom_material` (also read from `appearance.custom_material`).

Port of the UE extended executor (engine/ue_render_agent/agent_ext.py: CUSTOM_MAT_HLSL, build_custom_material,
CARD_CUSTOM_HLSL, card_custom_pix). On with VFX_CUSTOM_MATERIAL=1 (`run_trees.py --preset extended`).

  meshes / strips   the material replaces the appearance technique chain. One material per element.
  billboards        the card keeps its shape, motion, life and envelope; only the final colour and opacity change.

The tree's `hlsl` runs in a function of its own, `_cm(...)`, so its variables cannot collide with the shader's.
It reads uv, TreeTime, env, m, Fres (cards also a, col, idx, prog) and writes em / op. hlsl.py turns it into Godot
shading language; text it cannot read, or a texture that is missing, leaves the element on its default material and
is recorded as a degradation. A shader that still fails to compile in the engine shows up in the report's
shader_errors (run_trees.py copies those to `degraded` when the tree has custom materials).

`refraction` (UE: lighting = distortion): the opaque scene behind the surface is read with a screen offset; other
translucent effects behind it stay where they are (UE shifts those too), and on a closed shape the back layer's share
of the offset is approximated. Not ported from UE: refraction on a lit material and the approximate lighting of lit
cards.
"""
import os
import re

from . import hlsl
from . import materials_ue as U
from . import preset
from .common import deg, ue_same

FLAT_PRIMS = ("disc", "disk", "ring")
READ = {"blend", "lighting", "emissive", "emissive_intensity", "opacity", "mask", "scroll", "fresnel", "base_color",
        "roughness", "metallic", "textures", "scalars", "vectors", "hlsl", "disc_edge", "push_cm", "refraction"}
NOT_PORTED = {}
_NAME = re.compile(r"[A-Za-z_]\w*\Z")
_TAKEN = {"uv", "TreeTime", "env", "m", "Fres", "em", "op", "a", "col", "idx", "prog", "MaskTex", "t_el", "k_emit",
          "billboard", "ue_zero_n", "UV", "COLOR", "ALPHA", "ALBEDO", "NORMAL", "VIEW", "TIME", "PI", "TAU", "E"}


class CustomError(ValueError):
    pass


def spec_of(el):
    """The element's custom material dict, or None. Records why when the tree has one that is not used."""
    cm = el.app.get("custom_material")
    if not isinstance(cm, dict):
        cm = el.ap.get("custom_material")
    if not isinstance(cm, dict):
        return None
    if not preset.CUSTOM_MATERIAL:
        _once(el, "custom_material is ignored: it needs --preset extended (as in UE, where the seed and holdout presets "
                  "do not read it either)", same=True)
        return None
    return cm


def _once(el, msg, same=False):
    seen = el.rep.setdefault("custom_material_notes", [])
    if [el.eid, msg] in seen:
        return
    seen.append([el.eid, msg])
    (ue_same if same else deg)(el, msg)


def _hex(c, default=(1.0, 1.0, 1.0)):
    try:
        s = str(c).lstrip("#")
        return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except Exception:  # noqa: BLE001
        return default


def _f(x):
    return repr(round(float(x), 6))


def _v3(v):
    return "vec3(%s, %s, %s)" % (_f(v[0]), _f(v[1]), _f(v[2]))


# UE push_cm: world position offset = the world vertex normal x push_cm (a mesh UE builds without normals does not move)
_PUSH = ("\tvec3 cm_nw = MODEL_NORMAL_MATRIX * NORMAL;\n\tfloat cm_n2 = dot(cm_nw, cm_nw);\n"
         "\tif (ue_zero_n < 0.5 && cm_n2 > 1e-12) VERTEX += inverse(mat3(MODEL_MATRIX)) * (cm_nw * inversesqrt(cm_n2) * %s);\n")


# UE refraction (RM_2D_OFFSET, agent_ext.REFRACT_HLSL): the scene behind the surface is read at a screen offset = a lens term
# along the view-space normal plus a slow ripple. UE draws both faces of the surface into one offset buffer and shifts
# the picture once by the sum. Here the opaque scene comes from the screen texture, and the surface adds the difference
# between the shifted and the unshifted read (premultiplied blend), so whatever else is drawn behind it stays. To shift
# once, a closed shape draws its front faces only and adds the back layer's share itself: a second ripple, and no lens
# term (the two faces' normals mirror each other across the view axis, so their lens terms cancel). A flat sheet is one
# layer and keeps both terms. A shape UE builds without normals (ue_zero_n) does not refract in UE: the offset is zero.
REFR_SIGN = (1.0, -1.0)            # UE view space (x right, y up) -> SCREEN_UV (x right, y down)
REFR_SCALE = 0.4                   # UE's offset as a share of the picture; sign and scale measured on UE renders (ext_suite xr2_refract)
_REFR_MODE = "unshaded, %s, depth_draw_never, blend_premul_alpha"
_REFR_DECL = "uniform sampler2D cm_screen : hint_screen_texture, filter_linear, repeat_disable;"
_REFR_W = ("vec2(sin(%(v)s * 23.0 + cm_time * 3.1) + sin(%(u)s * 17.0 - cm_time * 2.3), "
           "cos(%(u)s * 19.0 + cm_time * 2.7) + sin(%(v)s * 13.0 + cm_time * 1.9))")
_REFR = ("\tfloat cm_ramp = (0.012 + 0.03 * %(s)s) * " + "%.2f" % REFR_SCALE + ";\n"
         "\tvec3 cm_nv = normalize(NORMAL);\n"
         "\tvec2 cm_rw = %(w)s;\n"
         "\tvec2 cm_roff = (-cm_nv.xy * (0.5 + 1.5 * cm_fres) * %(lens)s + cm_rw * 0.25) * cm_ramp * vec2(" + "%.1f, %.1f" % REFR_SIGN + ")"
         " * (1.0 - step(0.5, ue_zero_n));\n")
_REFR_OUT = ("\tvec3 cm_bg0 = textureLod(cm_screen, SCREEN_UV, 0.0).rgb;\n"
             "\tvec3 cm_bg1 = textureLod(cm_screen, clamp(SCREEN_UV + cm_roff, vec2(0.0), vec2(1.0)), 0.0).rgb;\n"
             "\tfloat cm_ro = %s;\n"
             "\tALBEDO = cm_em * k_emit * cm_ro + (cm_bg1 - cm_bg0) * (1.0 - cm_ro);\n\tALPHA = cm_ro;")
_REFR_SHEETS = {"plane", "disc", "disk", "ring", "quad", "facing_plane", "facing_disc", "facing_quad", "arc", "arc_ribbon", "crescent", "star"}


def _refr_code(el, prim, strip, strength):
    """(render mode, fragment code before the material code, output code) of the refraction on this shape."""
    sheet = strip or str(prim).lower() in _REFR_SHEETS
    w = _REFR_W % {"u": "UV.x", "v": "UV.y"}
    if not sheet:
        w += " + " + _REFR_W % {"u": "(1.0 - UV.x)", "v": "UV.y"}
    # the tint of a closed shape: UE blends the back layer, then the front one
    return (_REFR_MODE % ("cull_disabled" if sheet else "cull_back"),
            _REFR % {"s": _f(strength), "w": w, "lens": "1.0" if sheet else "0.0"},
            _REFR_OUT % ("cm_op" if sheet else "1.0 - (1.0 - cm_op) * (1.0 - cm_op)"))


def _refr(cm):
    """custom_material.refraction as UE reads it: a strength >= 0, or None."""
    r = cm.get("refraction")
    if r is None or r is False:
        return None
    try:
        r = float(r)
    except (TypeError, ValueError):
        return None
    return r if r >= 0.0 else None


def _push(cm):
    try:
        d = float(cm.get("push_cm") or 0.0)
    except (TypeError, ValueError):
        d = 0.0
    return _PUSH % _f(d / 100.0) if d else ""


def _seed(el, name):
    """UE seeds the custom textures with f"{effect_id}/{element id}/custom_{name}"."""
    tag = el.tree.get("_ue_effect_id")
    if not tag:
        fmt = os.environ.get("GODOT_EXEC_UE_EFFECT_ID", "")
        tag = fmt.format(iid=str((el.item or {}).get("id", ""))) if fmt else (el.tree.get("effect_id") or "x")
    sh = (el.raw.get("_ext") or {}).get("shell") or {}
    if name == "mask" and sh.get("mask_seed"):          # a surface-effect shell: UE seeds its mask with .../overlay_mask
        return f"{tag}/{el.eid}/{sh['mask_seed']}"
    return f"{tag}/{el.eid}/custom_{name}"


def _slots(el, cm, with_mask=True):
    """Uniform declarations, GDScript texture assignments and the report entry of the textures / scalars / vectors."""
    from . import materials
    decl, sets, rep = [], [], {}
    mask = None
    if with_mask and cm.get("mask"):
        ref, fell = str(cm["mask"]), []
        mask = U.resolve_texture_ref(ref, _seed(el, "mask"), fell)
        # UE looks the mask up from the data root only: the stand-in of a class the bank does not have, and a bare file
        # name, are not found there, and the material then runs without a mask
        if mask is not None and (fell or (not ref.startswith(("bank:", "flip:")) and not os.path.isabs(ref)
                                          and not os.path.exists(os.path.join(U.REPO_ROOT, ref)))):
            mask = None
        if mask is None:
            _once(el, f"custom_material.mask {cm['mask']!r} was not found: the material runs without a mask (as in UE)", same=True)
    if mask:
        st = materials.stage_tex(mask, el.lib)
        sets.append(("MaskTex", st[0]))
        rep["mask"] = U.rel_repo(mask)
    seen = set()

    def name_ok(nm, what):
        nm = str(nm)
        if not _NAME.match(nm) or nm in _TAKEN or nm in seen or nm.startswith("_"):
            raise CustomError(f"custom_material.{what} name {nm!r} cannot be used")
        seen.add(nm)
        return nm

    for nm, ref in (cm.get("textures") or {}).items():
        nm = name_ok(nm, "textures")
        path = U.resolve_texture_ref(str(ref), _seed(el, nm))
        st = materials.stage_tex(path, el.lib, grey_rgb=True) if path else None
        if st is None:
            raise CustomError(f"custom_material.textures.{nm} was not found: {ref}")
        decl.append(f"uniform sampler2D {nm} : filter_linear_mipmap, repeat_enable;")
        sets.append((nm, st[0]))
        rep.setdefault("textures", {})[nm] = U.rel_repo(path)
    for nm, val in (cm.get("scalars") or {}).items():
        decl.append(f"uniform float {name_ok(nm, 'scalars')} = {_f(val)};")
    for nm, val in (cm.get("vectors") or {}).items():
        rgb = _hex(val) if isinstance(val, str) else tuple(float(x) for x in (list(val) + [0.0, 0.0, 0.0])[:3])
        decl.append(f"uniform vec3 {name_ok(nm, 'vectors')} = {_v3(rgb)};")
    return decl, sets, rep, bool(mask)


def _globals(code):
    """Names of the uniforms, varyings and functions a shader declares."""
    return set(re.findall(r"^\s*(?:uniform|varying|const)\s+\w+\s+(\w+)", code, re.M)) | \
        set(re.findall(r"^\s*(?:void|float|vec[234]|mat[234]|int|bool)\s+(\w+)\s*\(", code, re.M))


# UE's output stage drops invalid values: a NaN or infinite emissive adds nothing and a NaN opacity is 0. Without
# this one such pixel spreads through the glow.
_FIN = ("void _cm_fin(inout vec3 em, inout float op) {\n"
        "\tem = vec3((isnan(em.x) || isinf(em.x)) ? 0.0 : em.x, (isnan(em.y) || isinf(em.y)) ? 0.0 : em.y, "
        "(isnan(em.z) || isinf(em.z)) ? 0.0 : em.z);\n"
        "\top = isnan(op) ? 0.0 : op;\n}\n")


def _user(cm, card, taken=()):
    """The `_cm` function that holds the tree's code."""
    try:
        inputs = {"uv", "TreeTime", "env", "m", "Fres", "em", "op", "PI", "TAU", "E"} | ({"a", "col", "idx", "prog"} if card else set())
        body = hlsl.to_godot(cm.get("hlsl") or "", set(taken) | {"_cm", "_cm_fin"}, known=inputs)
    except hlsl.HlslError as e:
        raise CustomError(f"custom_material.hlsl could not be translated: {e}") from e
    extra = "float a, vec3 col, float idx, float prog, " if card else ""
    body = "\n".join("\t" + ln for ln in body.splitlines())
    return (f"void _cm(vec2 uv, float TreeTime, float env, float m, float Fres, {extra}inout vec3 em, inout float op) {{\n"
            f"{body}\n}}\n" + _FIN)


def _common(el, cm):
    for k in sorted(set(cm) - READ - set(NOT_PORTED)):
        _once(el, f"custom_material.{k} is not a field the executor reads (UE does not read it either)", same=True)
    for k, what in NOT_PORTED.items():
        if cm.get(k) not in (None, False):
            _once(el, f"custom_material.{k} ({what}) is not implemented in the Godot executor")
    fz = cm.get("fresnel") if isinstance(cm.get("fresnel"), dict) else {}
    su, sv = (list(cm.get("scroll") or [0.0, 0.0]) + [0.0, 0.0])[:2]
    return {"fz": fz, "su": float(su), "sv": float(sv), "em": _hex(cm.get("emissive", "#ffffff")),
            "ei": float(cm.get("emissive_intensity", 2.0)), "fc": _hex(fz.get("color", cm.get("emissive", "#ffffff"))),
            "fi": float(fz.get("intensity", 0.0)) if fz else 0.0, "fp": float(fz.get("power", 3.0)) if fz else 3.0,
            "op": float(cm.get("opacity", 1.0))}


# ------------------------------------------------------------------------------------------- meshes and strips
_MESH = r'''shader_type spatial;
render_mode %(mode)s;
// custom material of element %(eid)s (port of the UE custom material: CUSTOM_MAT_HLSL + build_custom_material)
uniform sampler2D MaskTex : filter_linear_mipmap, repeat_enable;
%(decl)s
uniform float k_emit = 1.0;
uniform float ue_zero_n = 0.0;     // 1 = UE builds this mesh without normals: its Fresnel node reads 1 everywhere
uniform bool billboard = false;
uniform float t_el = 0.0;          // seconds since the element's start; TreeTime = t_el + start
%(helpers)s
%(user)s
void vertex() {
	if (billboard) {
		mat4 mw = mat4(normalize(INV_VIEW_MATRIX[0]), normalize(INV_VIEW_MATRIX[1]), normalize(INV_VIEW_MATRIX[2]), MODEL_MATRIX[3]);
		MODELVIEW_MATRIX = VIEW_MATRIX * mw * mat4(vec4(length(MODEL_MATRIX[0].xyz), 0.0, 0.0, 0.0), vec4(0.0, length(MODEL_MATRIX[1].xyz), 0.0, 0.0), vec4(0.0, 0.0, length(MODEL_MATRIX[2].xyz), 0.0), vec4(0.0, 0.0, 0.0, 1.0));
		MODELVIEW_NORMAL_MATRIX = mat3(MODELVIEW_MATRIX);
	}
%(push)s}
void fragment() {
	float cm_time = t_el + %(start)s;
	float cm_t = clamp((cm_time - %(start)s) / %(dur)s, 0.0, 1.0);
	float cm_env = smoothstep(0.0, %(ain)s, cm_t) * (1.0 - smoothstep(1.0 - %(aout)s, 1.0, cm_t)) * step(0.0, cm_time - %(start)s);
	vec2 cm_uv = UV + vec2(%(su)s, %(sv)s) * cm_time;
	float cm_m = %(mask)s;
	float cm_ndv = ue_zero_n > 0.5 ? 0.0 : clamp(abs(dot(normalize(NORMAL), normalize(VIEW))), 0.0, 1.0);
	float cm_fres = 0.04 + 0.96 * pow(1.0 - cm_ndv, %(fp)s);
	vec3 cm_em = %(em)s * %(ei)s * cm_m + %(fc)s * %(fi)s * cm_fres * cm_m;
	float cm_op = clamp(%(op)s * mix(cm_m, 1.0, %(add)s) + %(fi)s * cm_fres * 0.5 * cm_m, 0.0, 1.0);
	float cm_cut = mix(1.0, 1.0 - smoothstep(0.42, 0.5, length(UV - 0.5)), %(disc)s);
%(refr)s	_cm(cm_uv, cm_time, cm_env, cm_m, cm_fres, cm_em, cm_op);
	_cm_fin(cm_em, cm_op);
	cm_em *= cm_cut; cm_op *= cm_cut;
	cm_op = clamp(cm_op, 0.0, 1.0) * cm_env;
	cm_em *= mix(cm_env, 1.0, %(add)s);          // additive: UE multiplies the emissive by opacity and envelope; here both sit in ALPHA
%(out)s
}
'''
# UE wiring: emissive = rgb; additive leaves the opacity pin open (the opacity is already in the emissive), alpha
# connects opacity, masked / opaque connect the opacity mask with clip value 0.33. Lit adds base colour, roughness, metallic.
# Additive here: blend_add adds ALBEDO x ALPHA, the same product, and Godot's fog on a transparent surface follows ALPHA
# (with ALPHA = 1 a surface that emits nothing would still show as a patch of fog).
_ALPHA = {"additive": "\tALPHA = cm_op;", "alpha": "\tALPHA = cm_op;", "solid": "\tALPHA = cm_op;\n\tALPHA_SCISSOR_THRESHOLD = 0.33;"}
_MODES = {(False, "additive"): "unshaded, cull_disabled, depth_draw_never, blend_add",
          (False, "alpha"): "unshaded, cull_disabled, depth_draw_never, blend_mix",
          (False, "solid"): "unshaded, cull_disabled, depth_draw_opaque",
          (True, "additive"): "cull_disabled, depth_draw_never, blend_add",
          (True, "alpha"): "cull_disabled, depth_draw_never, blend_mix",
          (True, "solid"): "cull_disabled, depth_draw_opaque"}


def _blend(cm):
    b = str(cm.get("blend", "additive"))
    return "solid" if b in ("masked", "opaque") else "additive" if b == "additive" else "alpha"


_GEN_CALL = ("\tfloat cm_prog = clamp((cm_time - cm_life0) / max(cm_life1 - cm_life0, 1e-3), 0.0, 1.0);\n"
             "\t_cm(cm_uv, cm_time, cm_env, cm_m, cm_fres, cm_op, mix(%s, %s, cm_prog), cm_idx, cm_prog, cm_em, cm_op);\n")
_MESH_CALL = "\t_cm(cm_uv, cm_time, cm_env, cm_m, cm_fres, cm_em, cm_op);\n"


def mesh_code(el, cm, prim, strip=False, gen=False):
    """(shader source, texture assignments, report entry) of a mesh / strip custom material. Raises CustomError.
    gen: program cards. UE adds the card variables to the mesh material: idx, life0 and life1 are parameters of each
    card's material instance, and the code is preceded by `float prog = saturate((TreeTime - life0) / max(life1 -
    life0, 1e-3)); float3 col = lerp(col0.rgb, col1.rgb, prog); float a = op;` (col0 / col1 = color / color_to)."""
    from . import materials
    c = _common(el, cm)
    decl, sets, rep, has_mask = _slots(el, cm)
    env = (el.raw.get("phase") or {}).get("envelope") or {}
    g = lambda k: float(env.get(k, 0.0) or 0.0)
    dur = sum(g(k) for k in ("appearance", "climax", "sustain", "dissipation")) or 3.0
    ain = min(max((g("appearance") + g("climax")) / dur, 0.02), 0.5)
    aout = min(max(g("dissipation") / dur, 0.02), 0.5)
    blend, lit = _blend(cm), str(cm.get("lighting", "unlit")) == "lit"
    refr = _refr(cm)
    if refr is not None and blend != "alpha":         # UE: only an alpha-blended material refracts
        refr = None
    if refr is not None and lit:
        _once(el, "custom_material.refraction on a lit material is not implemented in the Godot executor")
        refr = None
    disc = cm.get("disc_edge")
    if disc is None:                                   # UE normalize_tree: disc and ring primitives are square sheets
        disc = (not strip) and str(prim).lower() in FLAT_PRIMS
    if lit:
        out = ("\tALBEDO = %s;\n\tROUGHNESS = %s;\n\tMETALLIC = %s;\n\tSPECULAR = 0.5;\n\tEMISSION = cm_em * k_emit;\n"
               % (_v3(_hex(cm.get("base_color", cm.get("emissive", "#808080")))), _f(cm.get("roughness", 0.5)), _f(cm.get("metallic", 0.0))))
    else:
        out = "\tALBEDO = cm_em * k_emit;\n"
    mode, alpha_out, refr_code = _MODES[(lit, blend)], _ALPHA[blend], ""
    if refr is not None:
        mode, refr_code, alpha_out = _refr_code(el, prim, strip, refr)
        out = ""
        if strip or getattr(el, "ue_zero_n", False):
            _once(el, "custom_material.refraction does not move the background on this shape: UE builds it without "
                      "normals and its refraction offset is undefined there (as in UE)", same=True)
        decl = decl + [_REFR_DECL]
    code = _MESH % {
        "mode": mode, "eid": re.sub(r"[^\w.-]", "_", str(el.eid)), "decl": "\n".join(decl),
        "helpers": hlsl.HELPERS, "user": _user(cm, gen, _globals(_MESH + hlsl.HELPERS) | {n.split()[2] for n in decl}), "start": _f(g("start")), "dur": _f(max(dur, 1e-3)),
        "ain": _f(ain), "aout": _f(aout), "su": _f(c["su"]), "sv": _f(c["sv"]),
        "mask": "_tx(MaskTex, cm_uv).r" if has_mask else "1.0", "fp": _f(c["fp"]), "em": _v3(c["em"]), "ei": _f(c["ei"]),
        "fc": _v3(c["fc"]), "fi": _f(c["fi"]), "op": _f(c["op"]), "add": "1.0" if blend == "additive" else "0.0",
        "disc": "1.0" if disc else "0.0", "out": out + alpha_out, "push": _push(cm), "refr": refr_code}
    if gen:
        if code.count(_MESH_CALL) != 1:
            raise CustomError("the mesh shader changed: program cards have to follow it")
        c0 = _hex(el.ap.get("color", "#ffffff"))
        code = code.replace(_MESH_CALL, _GEN_CALL % (_v3(c0), _v3(_hex(el.ap.get("color_to", el.ap.get("color", "#ffffff"))))))
        code = code.replace("uniform float k_emit = 1.0;\n", "uniform float k_emit = 1.0;\ninstance uniform float cm_idx = 0.0;\n"
                            "instance uniform float cm_life0 = 0.0;\ninstance uniform float cm_life1 = 3.0;\n", 1)
    if lit and blend == "additive":
        # UE leaves the opacity pin of an additive material open: the lit base colour is added at full strength for
        # the whole clip, and only the emissive carries opacity and envelope.
        code = code.replace("\tEMISSION = cm_em * k_emit;\n" + _ALPHA[blend], "\tEMISSION = cm_em * cm_op * k_emit;\n\tALPHA = 1.0;")
    if lit and blend != "solid":
        code += materials.nondir_light()               # UE translucent lit: lit without the normal, no specular
    rep.update({"shader": "custom", "blend": str(cm.get("blend", "additive")), "lighting": "lit" if lit else "unlit",
                "hlsl": bool(cm.get("hlsl"))})
    return code, sets, rep


def mesh_material(el, prim, cm, billboard=False):
    """Part for a mesh element (defines {n}mat), or None when the material could not be built."""
    from . import materials
    from .common import Part
    n = el.n
    try:
        gen = bool(getattr(el, "gen_cards", False))
        code, sets, rep = mesh_code(el, cm, el.cp.get("primitive", "plane") if gen else prim, gen=gen)
    except CustomError as e:
        deg(el, f"{e}; the element keeps its default material")
        return None
    L = materials._shader_lines(n, code)
    for name, tid in sets:
        L.append(materials._set(n, name, f"ctx.texture('{tid}')"))
    L.append(materials._set(n, "k_emit", "%.5f" % materials.K_EMIT))
    if billboard:
        L.append(materials._set(n, "billboard", "true"))
    if getattr(el, "ue_zero_n", False):
        L.append(materials._set(n, "ue_zero_n", "1.0"))
    el.rep.setdefault("materials", {})[el.eid] = rep
    el.rep.setdefault("custom_materials", []).append(el.eid)
    return Part(L)


# ------------------------------------------------------------------------------------------- billboards
# Replaces the last two lines of the card shader's fragment (CARD_CUSTOM_HLSL replaces the return of the UE card
# pixel code). col there carries the 0.85 + 0.15 sin flicker the particle shader multiplies in; UE's custom output
# drops it, so it is divided out. env is the card envelope curve (UE cf), recomputed from P14 / P4.
CARD_TAIL = r'''	float cm_pulse = 0.85 + 0.15 * sin(TreeTime * 4.0 + v_idx * 12.0);
	vec3 cm_col = col / cm_pulse;
	float cm_CM = P14.x; float cm_Tot = max(P14.y, 1e-3);
	float cm_tc = clamp((TreeTime - P4.x) / cm_Tot, 0.0, 1.0);
	float cm_inW = step(0.0, TreeTime - P4.x) * step(TreeTime - P4.x, cm_Tot);
	float cm_eE = smoothstep(0.0, 0.10, cm_tc) * (1.0 - smoothstep(0.80, 1.0, cm_tc));
	float cm_cf = 1.0;
	cm_cf = mix(cm_cf, cm_inW * (1.0 - smoothstep(0.97, 1.0, cm_tc)), step(0.5, cm_CM) * step(cm_CM, 1.5));
	cm_cf = mix(cm_cf, cm_tc * cm_inW * (1.0 - smoothstep(0.94, 1.0, cm_tc)), step(1.5, cm_CM) * step(cm_CM, 2.5));
	cm_cf = mix(cm_cf, (1.0 - cm_tc) * smoothstep(0.0, 0.03, cm_tc), step(2.5, cm_CM) * step(cm_CM, 3.5));
	cm_cf = mix(cm_cf, cm_tc * cm_tc * cm_inW * (1.0 - smoothstep(0.94, 1.0, cm_tc)), step(3.5, cm_CM) * step(cm_CM, 4.5));
	cm_cf = mix(cm_cf, cm_eE * (0.3 + 0.7 * (0.5 + 0.5 * sin(TreeTime * 6.2831853 * 2.0))), step(4.5, cm_CM) * step(cm_CM, 5.5));
	cm_cf = mix(cm_cf, cm_eE * mix(0.2, 1.0, step(0.4, fract(floor(TreeTime * 12.0) * 0.61803398875 + 0.17))), step(5.5, cm_CM));
	cm_cf = mix(cm_cf, step(0.0, TreeTime - P4.x) * (1.0 - smoothstep(0.85, 1.0, cm_tc)), step(cm_CM, 0.5) * step(0.5, P14.z));
	vec2 cm_uv = fract(uvA + vec2(%(su)s, %(sv)s) * TreeTime);   // uvA: the card's uv after uv_scroll / distortion
	float cm_fres = pow(clamp(r * 2.0, 0.0, 1.0), %(fp)s);
	vec3 cm_em = mix(cm_col, %(em)s, %(has_em)s) * %(ei)s + %(fc)s * %(fi)s * cm_fres;
	float cm_op = clamp(%(op)s * a + %(fi)s * cm_fres * 0.5 * a, 0.0, 1.0);
	_cm(cm_uv, TreeTime, cm_cf, shape, cm_fres, a, cm_col, v_idx, v_prog, cm_em, cm_op);
	_cm_fin(cm_em, cm_op);
	ALBEDO = cm_em * k_emit;
	ALPHA = clamp(cm_op, 0.0, 1.0);
}
'''
_CARD_END = "\tALBEDO = col * intensity * k_emit;\n\tALPHA = clamp(a, 0.0, 1.0);\n}\n"


def card_code(el, cm, base_shader):
    """(shader source, texture assignments, blend, report entry) of a card custom material. base_shader is the
    card shader with its blend mode still open (`%(blend)s`). Raises CustomError."""
    c = _common(el, cm)
    decl, sets, rep, _ = _slots(el, cm, with_mask=False)
    blend = "blend_add" if str(cm.get("blend", "additive")) == "additive" else "blend_mix"
    code = base_shader % {"blend": blend}
    if code.count(_CARD_END) != 1 or code.count("void vertex() {") != 1:
        raise CustomError("the card shader changed: custom materials have to follow it")
    tail = CARD_TAIL % {"su": _f(c["su"]), "sv": _f(c["sv"]), "fp": _f(max(c["fp"], 0.5)), "em": _v3(c["em"]),
                        "has_em": "1.0" if cm.get("emissive") else "0.0", "ei": _f(c["ei"]), "fc": _v3(c["fc"]),
                        "fi": _f(c["fi"]), "op": _f(c["op"])}
    code = code.replace(_CARD_END, tail)
    code = re.sub(r"\n\s*uniform float env = 1\.0;[^\n]*", "", code, count=1)       # env is the card envelope in _cm
    head = "\n".join(decl) + "\n" + hlsl.HELPERS + _user(cm, True, _globals(code + hlsl.HELPERS) | {n.split()[2] for n in decl})
    code = code.replace("void vertex() {", head + "void vertex() {")
    rep.update({"shader": "custom_card", "blend": blend, "hlsl": bool(cm.get("hlsl"))})
    return code, sets, blend, rep
