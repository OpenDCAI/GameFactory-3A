# -*- coding: utf-8 -*-
"""外观 / 材质模块(11-08 补到与 UE 同一套字段语义)。

对齐对象:executor_ue/engine/ue_render/tree_compile_b.py(开关同 UE,见 preset.py)。
下面的行号指开发时对照的同功能副本,在 tree_compile_b.py 里按函数名找:
  * 网格 / 条带材质 = 母材质 M_VFX_Tree(HLSL 179–286、OPAQUE_HLSL 303、build_master 510 的 Fresnel / 包络门 / CapKill / lit / masked 接线)
    + technique_params(1549)+ make_mic(1910)。逐行移植成 Godot spatial shader(MESH_SHADER),参数名 P0..P7 与 UE 相同。
  * 公告板卡片 = 点云母材质(POINTS_WPO_HLSL 779 / POINTS_PIX_HLSL 852)+ make_points_mic(1327)+ 卡片分支(4811–5000)。
    公告板、逐片随机朝向 / 大小、寿命内变大在顶点着色器里做;形状 / 序列图 / LUT / 包络曲线在片元里(CARD_SHADER)。
  * 贴图:resolve_texture_ref / resolve_flip_ref / _flip_pick / flip_grid(1776–1910)原样移植(含 md5 种子、类内自然序、
    属性过滤、cc0/self 许可过滤),所以 `bank:<类>{属性}` 不写序号时也和 UE 挑到同一张。
  * 颜色:write_gradient_lut / write_rainbow_lut(1722 / 1746)同公式生成 256×1 LUT。
运行时:core 每帧写 env / t_el;本模块的着色器只读 t_el(TreeTime = t_el + start),包络按 UE 母材质自己算(P4 / P7 / P14),
  不用 core 的分段线性包络(UE 网格 / 卡片都不吃 phase.trigger=loop 的 cycle,也不按 appearance / dissipation 比例分段)。
降级:UE 自己也不生效的写法(卡片上的 dissolve / uv_scroll …、技法里 UE 不读的键)记到 rep["ue_same_ignored"](不算本执行器的降级);
  UE 生效而 Godot 做不到 / 近似的,deg() 记降级。
"""
import hashlib
import json
import os

from . import materials_ue as U
from . import preset
from .common import Part, deg, f, ue_same

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VFX_EDIT = U.REPO_ROOT
BANK_JSON = U.BANK_MANIFEST
TEX_ROOT = U.BANK_ROOT

K_EMIT = float(os.environ.get("GODOT_EXEC_K_EMIT", "1.0"))          # UE 自发光 → Godot ALBEDO 的总亮度系数(对着 UE 成片标定)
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
    """导入的真网格(fbx: / mesh: 资产);条带不算(strips_mat 自己标定),程序化图元不算(见上方说明)。"""
    return branch != "strip" and str(prim or "").startswith(REAL_MESH_PREFIX)


# UE 各技法真正读的键(technique_params / 卡片分支);树里写了别的键 → ue_same_ignored
READ_KEYS = {
    "uv_scroll": {"scroll", "noise_scale"}, "dissolve": {"amount", "softness", "texture"}, "distortion": {"strength"},
    "polar_sweep": {"mode"}, "posterize": {"steps"}, "color_ramp": {"lut", "color", "color_to"},
    "fresnel": {"power", "intensity", "color", "color_to"}, "noise_mask": {"texture", "as_color", "sphere_cutout_radius_m"},
    "flicker": {"rate"}, "wetness": {"smoothness", "rim"}, "flipbook": {"layout", "fps"},
}


# ------------------------------------------------------------------------------------------- 兼容旧接口
def resolve_bank(el, ref):
    """旧接口:贴图引用 → 绝对路径(与 UE 同种子)。"""
    notes = []
    p = U.resolve_texture_ref(ref, _seed(el), notes)
    for m in notes:
        deg(el, m)
    return p


def stage_texture(path, lib_dir):
    """旧接口(灰度 RGB = A),保留给别的模块用;本模块自己用 stage_rgba。"""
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
    """旧接口:现在所有 UE 映射的技法都实现了;只对 UE 也没映射的记降级。"""
    for tn in el.techs:
        if tn not in U.MAPPED:
            deg(el, f"外观技法 {tn} UE 母材质也未映射(UE 同样记降级),不生效")


# ------------------------------------------------------------------------------------------- 素材库
_STAGED = {}


def stage_rgba(path, lib_dir):
    """贴图进舞台素材库,返回 id(取不到 None)。见 stage_tex。"""
    r = stage_tex(path, lib_dir)
    return r[0] if r else None


def stage_tex(path, lib_dir):
    """贴图进舞台素材库,返回 (id, srgb)。
    UE 导入(import_tex_cached,默认设置):8 位灰度 PNG → G8 单通道,母材质 Custom 节点里 Texture2DSample 采样 = (灰度, 0, 0, 1);
    sRGB 勾着(默认),采样值是解码后的线性值 —— 11-08 对拍 circle_002 / post_005 / post_011:按原值采样时 Godot 的圆盘明显比 UE
    亮、满、缺少明暗层次,按 sRGB 解码后对上。所以灰度存成 (L, 0, 0, 255),彩色原样存,两者都在着色器里做 sRGB 解码。"""
    if not path or not os.path.exists(path):
        return None
    key = (path, lib_dir)
    if key in _STAGED:
        return _STAGED[key]
    from PIL import Image
    data = open(path, "rb").read()
    im = Image.open(path)
    gray = im.mode in ("L", "I;16", "I", "1", "P") and not (im.mode == "P" and "transparency" in im.info)
    if im.mode == "P":
        gray = gray and all(len(set(c)) == 1 for c in zip(*[iter(im.getpalette() or [0, 0, 0])] * 3))
    tid = ("mg_" if gray else "mc_") + hashlib.md5(data).hexdigest()[:14]
    dst = os.path.join(lib_dir, "textures", tid + ".png")
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if gray:
            g = im.convert("L")
            z = Image.new("L", g.size, 0)
            Image.merge("RGBA", (g, z, z, Image.new("L", g.size, 255))).save(dst + ".tmp.png")
        else:
            im.convert("RGBA").save(dst + ".tmp.png")
        os.replace(dst + ".tmp.png", dst)
    _STAGED[key] = (tid, True)
    return _STAGED[key]


def stage_lut(spec, lib_dir):
    """lut_spec → 素材库 id。("file", 名) / ("grad", c0, c1, c_mid) / ("rainbow",)。"""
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
    """UE 贴图种子 = f"{effect_id}/MIC_{eid}"。core.translate(…, ue_effect_id=) 把 UE 出片实际用的 effect_id 写进树副本的 _ue_effect_id(重渲某段 UE 视频、
    而那次的 effect_id 被改过时用),优先用它;环境变量 GODOT_EXEC_UE_EFFECT_ID(可含 {iid})只作兜底;最后才用树里的 effect_id。"""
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
            extra = sorted(set(tp) - READ_KEYS.get(tn, set()))
            if extra:
                _note(el, f"{tn} 的 {extra} UE 也不读(与 UE 同不生效)")


# ------------------------------------------------------------------------------------------- 着色器
_MESH_SHADER = r'''shader_type spatial;
render_mode %(mode)s;
// 移植自 UE M_VFX_Tree(tree_compile_agent.py HLSL / OPAQUE_HLSL / build_master);参数名与 UE 相同
uniform sampler2D struct_tex : filter_linear_mipmap, repeat_enable;   // 灰度存 (L,0,0,1)(UE G8);按 struct_srgb 做 sRGB 解码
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
uniform float env = 1.0;     // core 每帧写;UE 母材质自己按 P4 / P7 算包络,这里不用
uniform float t_el = 0.0;    // 元素本地秒;TreeTime = t_el + P4.x
varying float v_cap;
vec4 dec(vec4 c, float on) { return vec4(mix(c.rgb, mix(c.rgb / 12.92, pow((c.rgb + 0.055) / 1.055, vec3(2.4)), step(0.04045, c.rgb)), on), c.a); }
void vertex() {
	if (billboard) {
		mat4 mw = mat4(normalize(INV_VIEW_MATRIX[0]), normalize(INV_VIEW_MATRIX[1]), normalize(INV_VIEW_MATRIX[2]), MODEL_MATRIX[3]);
		MODELVIEW_MATRIX = VIEW_MATRIX * mw * mat4(vec4(length(MODEL_MATRIX[0].xyz), 0.0, 0.0, 0.0), vec4(0.0, length(MODEL_MATRIX[1].xyz), 0.0, 0.0), vec4(0.0, 0.0, length(MODEL_MATRIX[2].xyz), 0.0), vec4(0.0, 0.0, 0.0, 1.0));
		MODELVIEW_NORMAL_MATRIX = mat3(MODELVIEW_MATRIX);
	}
	v_cap = 1.0 - abs(normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz).y);   // UE CapKill:1 - |世界法线.z(UE 向上)|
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
	// build_master:包络门 × Fresnel 边光(颜色取 LUT u=0.9),边光也给 0.6 倍不透明度;CapKill 去端盖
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
    return code + nondir_light() if kind == "lit" else code


_CARD_SHADER = r'''shader_type spatial;
render_mode unshaded, cull_disabled, depth_draw_never, %(blend)s;
// 移植自 UE 点云卡片母材质(tree_compile_agent.py POINTS_WPO_HLSL / POINTS_PIX_HLSL;卡片分支 4811–5000)
uniform sampler2D struct_tex : filter_linear_mipmap, repeat_enable;   // 灰度存 (L,0,0,1)(UE G8);按 struct_srgb 做 sRGB 解码
uniform sampler2D lut_tex : source_color, filter_linear, repeat_enable;
uniform float struct_srgb = 0.0;
uniform float use_tex = 0.0;            // 0 = 默认软圆盘;1 = 贴图 .r;2 = 贴图 .r × 圆形软边 + 内部明暗压平
uniform vec3 P4 = vec3(0.0, 0.3, 0.3);  // Start, 出生淡入时长(UE 聚拢 0.3 s), 逐片延迟散布(= envelope.appearance)
uniform vec3 P8 = vec3(0.0);            // 序列图 cols / rows / fps(fps < 0 = 一次播完)
uniform vec3 P14 = vec3(0.0, 3.0, 1.0); // 包络曲线模式, 元素总时长, CARD_ENV_END
uniform vec3 P16 = vec3(0.0, 0.0, 1.0); // PARTICLE_LOOK:随机朝向幅度, 大小随机, 贴图内容放大
uniform vec3 P17 = vec3(1.0, 1.0, 0.0); // PARTICLE_LOOK:寿命内大小 起 / 止, 慢转 rad/s
uniform float rising = 0.0;             // UE P7.x != 0:寿命循环(淡入淡出、颜色沿寿命)
uniform float pulse_a = 0.0;
uniform float vel_on = 0.0;             // UE P15.x:carrier.bindings.facing = velocity_aligned
uniform vec3 vel_w = vec3(0.0);         // 树里的速度(Godot m/s):velocity_direction.direction·speed + wind + (up − down)
uniform float grav = 0.0;               // force.gravity(m/s²,沿 Y)            // UE P11.y:transform_curve.pulse → 卡片大小 × (1 + A·sin(2πT/1.5))
uniform float period = 1.0;             // 寿命 s
uniform float zmin = 0.0;               // 出生点云高度范围(Godot 米),非寿命循环时 LUT 按高度取色
uniform float zrange = 0.01;
uniform float intensity = 3.0;
uniform float k_emit = 1.0;
uniform float col_srgb = 0.0;          // 1 = 粒子 COLOR 是 sRGB 值(Niagara 模板近似的颜色),这里解码
uniform bool billboard = true;
uniform float env = 1.0;    // core 每帧写;UE 卡片自己按 P14 算包络,这里不用
uniform float t_el = 0.0;
// 11-08 合并:逐粒子的位置 / 大小(聚拢长大 × pulse × grow × PARTICLE_LOOK)/ 朝向(含 PARTICLE_LOOK 随机朝向与慢转)/
// 颜色(LUT 沿寿命或高度 × 0.85+0.15 闪动)/ 不透明度(聚拢 × 寿命淡入淡出 × fade_bottom × P14 包络)全由发射模块的解析式粒子 shader
// 按 UE POINTS_WPO / POINTS_PIX 算好,经 TRANSFORM / COLOR / INSTANCE_CUSTOM(x 旋转, y 寿命进度, z 逐片哈希 idx, w 年龄)传进来;
// 这里只做形状贴图 / 序列图 / 公告板(含 FACING_V2 沿速度拉长)/ 强度 / 混合,不再重复乘(原先两边各算一遍会叠两次)。
varying float v_idx;
varying float v_prog;
void vertex() {
	float idx = INSTANCE_CUSTOM.z;
	float prog = clamp(INSTANCE_CUSTOM.y, 0.0, 1.0);
	v_idx = idx; v_prog = prog;
	float s = 1.0;
	if (billboard) {
		float ang = INSTANCE_CUSTOM.x;
		// FACING_V2(UE P15):velocity_aligned 时卡片仍正对相机,但竖轴转到速度在屏幕上的方向,并按 1 + 2·速度(m/s) 拉长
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
	float TreeTime = t_el + P4.x;
	vec2 uv0 = vec2(UV.x, 1.0 - UV.y);   // UE 卡片 UV0.y = 1 在上(make_point_cloud_mesh),贴图上下与 Godot 四边形相反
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
	vec2 fbUV = (clamp(uv0, 0.0, 1.0) + fbCell) / vec2(FbCols, FbRows);
	vec3 tx = textureLod(struct_tex, fbUV, 0.0).rgb;
	float texA = mix(tx.r, mix(tx.r / 12.92, pow((tx.r + 0.055) / 1.055, 2.4), step(0.04045, tx.r)), struct_srgb);
	float useT = clamp(use_tex, 0.0, 1.0);
	float edgeFix = step(1.5, use_tex);
	float vig = 1.0 - smoothstep(0.28, 0.5, r);
	float shape = mix(disc, texA * mix(1.0, vig, edgeFix), useT);
	vec3 col = mix(COLOR.rgb, mix(COLOR.rgb / 12.92, pow((COLOR.rgb + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), COLOR.rgb)), col_srgb);   // 发射模块:UE LUT 颜色 × 闪动
	float a = shape * COLOR.a * mix(1.0, fbAlive, useT);
	col *= mix(1.0, mix(0.35 + 0.65 * texA, 0.72 + 0.28 * texA, step(0.001, P16.x)), edgeFix);
	ALBEDO = col * intensity * k_emit;
	ALPHA = clamp(a, 0.0, 1.0);
}
'''


# ------------------------------------------------------------------------------------------- GDScript 片段
def _v3(v):
    return "Vector3(%.5f, %.5f, %.5f)" % (float(v[0]), float(v[1]), float(v[2]))


def _set(n, k, val):
    return f"\t{n}mat.set_shader_parameter('{k}', {val})"


def _shader_lines(n, code):
    return [f"\tvar {n}s := Shader.new()", f"\t{n}s.code = {json.dumps(code, ensure_ascii=False)}",
            f"\tvar {n}mat := ShaderMaterial.new()", f"\t{n}mat.shader = {n}s"]


def mesh_kind(el):
    """UE pick_master:masked / opaque 网格 → solid(SolidLit = 受光);lit 系 → DefaultLit 半透;其余 additive / alpha。"""
    app = el.app
    lighting, blend = app.get("lighting", "unlit"), app.get("blend", "additive")
    if blend in ("opaque", "masked") and el.topo_car == "mesh":
        return ("solid_lit" if lighting in U.LIT_KINDS else "solid_unlit"), None
    if lighting in U.LIT_KINDS:
        return "lit", None
    return "unlit", ("additive" if blend == "additive" else "alpha")


def mesh_params(el, prim, branch="single"):
    """UE technique_params + 各分支的参数改写。branch:single(单件网格)/ mesh_particle(网格粒子)/ strip(条带默认)。
    返回 (params, struct_ref, lut_spec)。条带 / 闪电 / 样条等更细的分支改写由调用方经 overrides 传入。"""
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
    elif branch == "ring_stack":                       # UE ring_stack 分支(5133):prim=funnel、P3.x = 0、CapKill = 0、bands → P1.x(11-08 合并补)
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
    """网格 / 条带的 ShaderMaterial(UE M_VFX_Tree 移植)。返回 Part(lines 里定义 {n}mat),entry=None;core 把 {n}mat 加进 mats。
    overrides:dict {参数名: 值} 或 callable(params) → 在 UE 分支改写之后再套(条带 / 闪电 / 样条等分支用)。"""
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


# ------------------------------------------------------------------------------------------- 卡片
# Niagara 模板近似用的精灵序列图(11-08 残差):(类, 变体) → (贴图库相对路径, P8 = (cols, rows, fps));翻页按粒子寿命(rising)。
# 选图依据:UE 模板(NS_Explosion_Small / NS_Chimney_Smoke)的烟团在成片里是边缘丝状、内部有明暗的软团(hit_001 / burst_031 /
# combo_025 / orb_002 / burst_005),贴图库 smoke_puff_14(wispy_smoke_01_8x8,cc0,dense / soft / round)最接近;
# 原先的默认软圆盘边缘太整齐、像一团棉花。火 / 火星仍按软圆盘(加法)。
_WISPY = ("bank_flip/smoke_puff/smoke_puff_14.png", (8.0, 8.0, 12.0))
NIAGARA_FLIP = {("explosion", None): _WISPY, ("explosion", "dirt_small"): _WISPY, ("explosion", "dirt_medium"): _WISPY,
                ("explosion", "fiery"): _WISPY, ("smoke", None): _WISPY, ("smoke", "dark"): _WISPY,
                ("smoke", "billow"): _WISPY, ("smoke", "ground_dust"): _WISPY}
# 11-08:原先这里另有一份 UE NIAGARA_CARRIER 判定(_niagara_replaced,照 UE 4826–4870 抄的第二份),与发射模块
# emission_ue.niagara_class 重复;486 棵逐元素核过两份结果一致(见 RESID.md §4),删掉这份,只用发射模块的判定结果。


def _zrange(el):
    """UE 卡片点云的高度范围(zmin / zrange,用于非寿命循环卡片按高度查 LUT)。按出生拓扑估算(Godot 米)。"""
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


def card_material(el, billboard=True):
    n = el.n
    cp = U.card_params(el)
    is_card = el.topo_car == "billboard"          # strip 回退成粒子时也走这里,但 UE 的条带吃网格母材质,不记"卡片不读"
    if is_card:
        _extra_keys(el, U.CARD_READS)
    for tn in (el.techs if is_card else ()):
        if tn not in U.CARD_READS:
            if tn == "color_ramp" and set(el.techs[tn]) <= {"color", "color_to"}:
                continue
            _note(el, f"卡片(billboard)上的外观技法 {tn} UE 卡片母材质不读(只取其中 color / color_to),与 UE 同不生效")
    if is_card and "reveal_progress" in el.mot:
        _note(el, "卡片上的 motion.reveal_progress:UE 卡片分支不读(只有网格 / 条带母材质吃),与 UE 同不生效")
    if is_card and el.app.get("lighting", "unlit") != "unlit":
        _note(el, f"卡片 lighting={el.app.get('lighting')}:UE 卡片一律 unlit(与 UE 同)")
    if is_card and el.app.get("blend") in ("masked", "opaque", "alpha_composite"):
        _note(el, f"卡片 blend={el.app.get('blend')}:UE 按 alpha 半透卡片出(与 UE 同)")
    look = cp["look"]
    # Niagara 模板替换:判定只有发射模块一份(emission_ue.niagara_class),降级也由它记;这里只读结果
    blend = "blend_mix" if cp["alpha_card"] else "blend_add"
    em_spec = (getattr(el, "_em", None) or {}).get("spec") or {}
    em_nia = em_spec.get("mode") == "niagara"
    nia = (em_spec.get("niagara") or {}).get("cls") if em_nia else None
    if em_nia:
        # 发射模块判定这里在 UE 成片里是 Niagara 模板系统:颜色 / 不透明度由它按成片标定(在 v1 卡片材质 = 树 intensity × 顶点色下标定),
        # 不再走 UE 卡片母材质的 intensity×3(×4) 与加法;烟 / 爆炸尘团按模板的半透明出,火 / 火星加法
        ncls = str((em_spec.get("niagara") or {}).get("cls") or nia or "")
        blend = "blend_add" if ncls in ("spark", "fire") else "blend_mix"
        cp = dict(cp, intensity=max(f(el.ap, "intensity", 1.0), 0.05))
        nia_flip = NIAGARA_FLIP.get((ncls, (em_spec.get("niagara") or {}).get("var")))
        if nia_flip:
            cp = dict(cp, intensity=1.0)            # 颜色已由发射模块按成片标定(树色 × 系数),不再乘树 intensity(见 emission_niagara 11-08 注释)
    L = _shader_lines(n, _CARD_SHADER % {"blend": blend})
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
        use_tex = 0.0                              # UE 模板系统用它自带的精灵,不用树的卡片贴图:按默认软圆盘出
        L.append(_set(n, "col_srgb", "1.0"))
        fp = os.path.join(U.BANK_ROOT, nia_flip[0]) if nia_flip else None
        st = stage_tex(fp, el.lib) if fp else None
        if st:                                     # 11-08:模板精灵的近似 = 贴图库序列图(按寿命翻页),见 NIAGARA_FLIP
            use_tex, tex_path = 2.0, fp
            L += [_set(n, "struct_tex", f"ctx.texture('{st[0]}')"), _set(n, "struct_srgb", "1.0" if st[1] else "0.0")]
            cp = dict(cp, p8=nia_flip[1], rising=True)
    L += [_set(n, "use_tex", "%.1f" % use_tex), _set(n, "P4", _v3((cp["start"], 0.3, cp["spread"]))),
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
    el.rep.setdefault("materials", {})[el.eid] = {"shader": "card", "blend": blend, "tex": U.rel_repo(tex_path) if tex_path else None,
                                                   "use_tex": use_tex, "lut": list(map(str, cp["lut"])), "rising": cp["rising"],
                                                   "look": look, "p8": cp["p8"], "intensity": cp["intensity"], "niagara_in_ue": nia}
    return Part(L, {"mats": True})


def particle_material(el, geo_entry=None):
    """粒子绘制材质(ShaderMaterial,entry 走 'mats')。billboard 载体 → 卡片着色器(公告板在着色器里做);
    mesh 载体 → 网格着色器(UE 网格粒子分支参数);strip 回退成粒子时按卡片出。
    geo_entry:geometry.particle_mesh 的 entry(有 velocity_aligned 时不在着色器里转公告板,交给 core 的 transform_align)。"""
    ge = geo_entry or {}
    if el.topo_car == "mesh":
        orient = (el.cp.get("orientation") or {}).get("forward") if isinstance(el.cp.get("orientation"), dict) else None
        vel_al = bool(ge.get("velocity_aligned")) or orient == "velocity"
        prim = el.cp.get("primitive", "sphere")
        bb = _facing_quad(el, prim) and not vel_al
        return mesh_material(el, prim, branch="mesh_particle", billboard=bb)
    return card_material(el, billboard=True)       # 卡片一律在着色器里正对相机(含 UE 的沿速度拉长),不依赖 core 的 billboard_mode / transform_align
