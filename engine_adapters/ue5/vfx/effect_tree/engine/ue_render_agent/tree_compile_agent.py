# -*- coding: utf-8 -*-
"""tree_compile_b.py —— B 档编译器 v0:4.3 树 → UE 场景 + Level Sequence。

把四个 build 脚本(tree_instances / solar_fireball / vat_goo / slash_arc)收成一个
"给树、出场景"的入口。B 档走 **mesh + 材质实例 + 库粒子** 路径,不走 graph_scheme,
所以外观技法链在材质实例里直接可写,绕开执行器那 81 条"techniques 不能逐条设"。

每个元素按 载体 × 角色 × 签名 分派:

| 载体 | 处理 |
|---|---|
| mesh 主体 | 基元/程序化网格 + `M_VFX_Tree` 实例(技法链 → 参数) |
| billboard,签名落在 A 档库 | 检索库 Niagara 系统整包复用 |
| strip | 库 ribbon 系统整包复用(v0 不重配) |
| light | PointLight actor |
| 其它 / 资产型(VAT / pcache / six-way) | 记 degraded,不静默 |

**时钟**:`-game` 渲染开机就跑过几秒,材质里的绝对 Time 不能当包络驱动。
这里用一个 Material Parameter Collection `MPC_Tree.TreeTime`,由序列打 0→总秒数的键;
每个材质实例带 `Start`/`Dur`,自己算 `local_t = saturate((TreeTime-Start)/Dur)`。
reveal_progress、包络、以及任何"播一次"的东西全走这条时钟,MRQ 下逐帧确定。

**运动**:transform_curve 的 spin/pulse 打进序列的变换轨,同样逐帧确定。

产出除了资产,还有一份 `compile_report.json`:每个元素做成了什么、降级了什么。
静默降级是这条线的头号敌人,所以报告是必填产物。

用法(正斜杠;树路径经环境变量传,Git Bash 下要 MSYS_NO_PATHCONV=1):
  VFX_TREE=<tree.json> UnrealEditor-Cmd.exe <project>.uproject ^
      -ExecutePythonScript="<本文件>"
产出: /Game/VFXGenEngine/TreeB/<effect_id>/ 下的材质实例 + seq_tb_<effect_id>_c0
"""

import hashlib
import json
import math
import random
import re
import os
import sys

import unreal

# 扩展执行器:engine/ue_render/tree_compile_b.py 的副本(分出时的版本),加了一组按开关生效的扩展写法(见 README)。
# 同目录模块(template_swap_verify / tree_compile_points)用 engine/ue_render 下的,数据用包根目录下的 data/。
_ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ENGINE, "ue_render"))
from template_swap_verify import import_tex  # noqa: E402
import tree_compile_points as tcp  # noqa: E402

REPO_ROOT = os.path.abspath(os.path.join(_ENGINE, ".."))
# AGENT_EXT:扩展写法,只在 VFX_AGENT_EXT=1 时生效;关着时下面所有 AGENT_EXT 分支都不走
AGENT_EXT = os.environ.get("VFX_AGENT_EXT", "0") == "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_ext as AX  # noqa: E402
AX_SURF = {}                 # AGENT_EXT:当前元素从人台真实网格采到的表面点(Unity 米, 朝外方向)
LUT_DIR = os.path.join(REPO_ROOT, "data", "tex3b", "luts")
NOISE_DIR = os.path.join(REPO_ROOT, "data", "tex3b", "shape_noise")
GT_L2 = os.path.join(REPO_ROOT, "data", "gt", "l2")

ROOT = "/Game/VFXGenEngine/TreeB"
MAT_DIR = f"{ROOT}/Materials"
MESH_DIR = f"{ROOT}/Meshes"
SEQ_DIR = "/Game/VFXGenEngine/Sequences"
MPC_PATH = f"{MAT_DIR}/MPC_Tree"

FPS = 30
N_FRAMES = 90
CAM_DISTANCE_CM = 420.0
CAM_HEIGHT_CM = 230.0     # 抬高机位,地面环/法阵类才看得见(原 120 几乎贴地看)
LOOK_AT_CM = 80.0
WORLD_SCALE_CM = 100.0   # 树里的 1.0 = 1 m

PRIMITIVES = {
    "sphere": "/Engine/BasicShapes/Sphere",
    "cylinder": "/Engine/BasicShapes/Cylinder",
    "plane": "/Engine/BasicShapes/Plane",
    "cube": "/Engine/BasicShapes/Cube",
    "cone": "/Engine/BasicShapes/Cone",
}
# 树实例里出现过的基元别名(Unity 侧写法)→ v0 能建的东西
PRIMITIVE_ALIAS = {
    "arc_ribbon": "arc", "arc": "arc", "crescent": "arc", "star": "star", "funnel": "funnel",
    "torus": "torus", "ring_mesh": "torus", "hoop": "hoop", "thin_ring": "hoop",
    "facing_plane": "facing_quad", "facing_disc": "facing_quad", "facing_quad": "facing_quad",   # FACING_QUAD_PATCH
    "disc": "plane", "disk": "plane", "ring": "plane", "quad": "plane", "plane": "plane",
    "hemisphere": "sphere", "sphere": "sphere", "ball": "sphere",
    "box": "cube", "cube": "cube", "cylinder": "cylinder", "cone": "cone",
    "beam": "cylinder", "pillar": "cylinder", "column": "cylinder",
    "asset_mesh": "sphere",   # 没解析到具体资产时的兜底剪影;VAT 包另有专门分支
}
# 平放在地上的基元(法线朝上)
FLAT_PRIMS = {"disc", "disk", "ring"}

# A 档库:按结构签名检索 detail 元素时的候选(留一实验里签名等价率 82.9%)。
# 这里只放 v0 需要的几类,键 = (载体, 生成拓扑, 运动集合的显著项)。
LIBRARY = {
    ("billboard", "sphere", "turbulence"): "/Game/NiagaraExamples/FX_Sparks/NS_Spark_Continuous",
    ("billboard", "sphere", "force"): "/Game/NiagaraExamples/FX_Sparks/NS_Spark_Continuous",
    ("billboard", "arc_circle", "force"): "/Game/NiagaraExamples/FX_Sparks/NS_Spark_Burst",
    ("billboard", "arc_circle", "velocity_direction"): "/Game/NiagaraExamples/FX_Sparks/NS_Spark_Burst",
    ("billboard", "hemisphere", "force"): "/Game/NiagaraExamples/FX_Sparks/NS_Spark_Continuous",
    ("billboard", "single_placement", "transform_curve"): "/Game/NiagaraExamples/FX_Player/NS_Player_Buff_Looping",
    ("strip", "bundle", "flow_along_spline"): "/Game/NiagaraExamples/FX_Ribbons/NS_TeslaCoil",
    ("strip", "spline_trajectory", "flow_along_spline"): "/Game/NiagaraExamples/FX_Weapons/Trails/NS_SimpleRibbonTrail",
    ("strip", "single_placement", "tumble"): "/Game/NiagaraExamples/FX_Ribbons/NS_TeslaCoil",
    ("billboard", "sphere", "orbit"): "/Game/NiagaraExamples/FX_PickUp/NS_Pickup_Idle",
}
# 烟类:lighting 是 smoke_lit / six_way / lit 的 billboard 主体不该检索成火花
SMOKE_LIBRARY = {
    "sphere": "/Game/NiagaraExamples/FX_Smoke/NS_Smoke_Plume",
    "arc_circle": "/Game/NiagaraExamples/FX_Smoke/NS_Chimney_Smoke",
    "single_placement": "/Game/NiagaraExamples/FX_Smoke/NS_Smoke_Plume",
}

# ---------------------------------------------------------------------------
# 本地资产库:树里 `assets[]` 的 ref → 工程里实际存在的资产。
# vat_bundle 是复合包(mesh + 位置 VAT + 材质三件同一次烘焙),整包解析,不拆开换。
# 官方 GooBall 的 VAT 是 Unity 侧文件,UE 这边用我们自己烘的一份顶替,并在报告里写明替换。
# ---------------------------------------------------------------------------
ASSET_BANK = {
    "vat_bundle": {
        "goo_vat_local": {
            "mesh": "/Game/VFXGenEngine/Meshes/SM_GooVat",
            "material": "/Game/VFXGenEngine/Materials/M_VFX_GooVat",
            "note": "本地自烘 VAT(analysis/make_vat_goo.py,1107 顶点 x 64 帧,行波)",
        },
        "goo_vat_metaball": {
            "mesh": "/Game/VFXGenEngine/Meshes/SM_GooMetaball",
            "material": "/Game/VFXGenEngine/Materials/M_VFX_GooMetaball",
            "radius_cm": 60.0,
            "note": "本地自烘 metaball VAT(analysis/make_vat_metaball.py)——官方包解出来之前的替身",
        },
        "lava_flow_vat": {
            "mesh": "/Game/VFXGenEngine/Meshes/SM_LavaVat",
            "material": "/Game/VFXGenEngine/Materials/M_VFX_LavaVat",
            "radius_cm": 180.0,
            "note": "本地自烘岩浆流 VAT(analysis/make_vat_lava.py 薄层粘性流模拟 128x64 网格 x 64 帧,一次性按 TreeTime 推进;"
                    "engine/ue_render/build_vat_lava.py 建资产)",
        },
    },
}
ASSET_ALIAS = {
    # 树里的 ref → 库里的键(找不到原件时的替身,报告里标 substituted)。官方 goo 球的 VAT 不随包分发,用自烘的 metaball 顶替。
    "official_gooball_vat": ("vat_bundle", "goo_vat_metaball"),
}


def resolve_asset(kind, ref):
    """返回 (entry, substituted: bool) 或 (None, False)。"""
    bank = ASSET_BANK.get(kind, {})
    if ref in bank:
        return bank[ref], False
    if kind == "vat_bundle" and isinstance(ref, str) and ref.startswith("fluid:"):     # FLUID_BANK:地面流体 VAT 库
        vid = ref.split(":", 1)[1]
        return {"mesh": "/Game/VFXGenEngine/Meshes/SM_FluidVat", "material": f"/Game/VFXGenEngine/Fluids/MI_Fluid_{vid}",
                "radius_cm": 180.0, "fluid": vid,
                "note": f"地面流体 VAT 库 {vid}(analysis/make_vat_fluid.py 模拟,engine/ue_render/build_vat_fluid.py 建资产)"}, False
    if kind == "vat_bundle" and isinstance(ref, str) and ref.startswith("airblob:"):   # AIRBLOB:空中流体团 VAT 库
        vid = ref.split(":", 1)[1]
        return {"mesh": f"/Game/VFXGenEngine/AirFluids/SM_Air_{vid}", "material": f"/Game/VFXGenEngine/AirFluids/MI_Air_{vid}",
                "radius_cm": 50.0, "airblob": vid,
                "note": f"空中流体团 VAT 库 {vid}(analysis/make_vat_airblob.py 烘,engine/ue_render/build_vat_airblob.py 建资产)"}, False
    alias = ASSET_ALIAS.get(ref)
    if alias and alias[0] == kind and alias[1] in bank:
        return bank[alias[1]], True
    return None, False


# ---------------------------------------------------------------------------
# 母材质:M_VFX_Master 的技法链 + Fresnel + MPC 时钟。两个混合模式各一份。
# ---------------------------------------------------------------------------
HLSL = r"""
float ScrollU = P0.x; float ScrollV = P0.y; float Distort = P0.z;
float Steps   = P1.x; float EroAmt  = P1.y; float EroSmooth = P1.z;
float Polar   = P2.x; float NzTile  = P2.y; float LutShift  = P2.z;
float HeightPow = P3.x; float HeatGain = P3.y; float AlphaGain = P3.z;
float Start = P4.x; float Dur = max(P4.y, 1e-3); float RevealMode = P4.z;
float Total = max(P5.x, Dur); float FadeOut = P5.y;
float FbCols = P6.x; float FbRows = P6.y; float FbFps = P6.z;   // FLIPBOOK_PATCH:图集网格;fps<0 = 一次播完

// 本地时钟:0..1 的包络,由 MPC 时钟驱动,-game 下逐帧确定
float t = saturate((TreeTime - Start) / Dur);
// 包络:快起慢落(appearance 10% / climax 20% / sustain 50% / dissipation 20%)
float env = smoothstep(0.0, 0.10, t) * (1.0 - smoothstep(0.80, 1.0, t));
// CURVE_V2:phase.envelope.curve。P7.x = 0 ease_out(上面的默认,旧树逐像素不变)/ 1 constant / 2 linear_up /
// 3 linear_down / 4 ease_in / 5 pulse / 6 flicker
float CurveMode = P7.x;
float DiscEdge = P7.y;   // DISC_EDGE:1 = 方片按圆盘裁,软边 0.40..0.50
float inWin = step(0.0, TreeTime - Start) * step(TreeTime - Start, Dur);
float envC = inWin * (1.0 - smoothstep(0.97, 1.0, t));
float envU = t * inWin * (1.0 - smoothstep(0.94, 1.0, t));
float envD = (1.0 - t) * smoothstep(0.0, 0.03, t);
float envI = t * t * inWin * (1.0 - smoothstep(0.94, 1.0, t));
float envP = env * (0.3 + 0.7 * (0.5 + 0.5 * sin(TreeTime * 6.2831853 * 2.0)));
float envF = env * lerp(0.2, 1.0, step(0.4, frac(floor(TreeTime * 12.0) * 0.61803398875 + 0.17)));
env = lerp(env, envC, step(0.5, CurveMode) * step(CurveMode, 1.5));
env = lerp(env, envU, step(1.5, CurveMode) * step(CurveMode, 2.5));
env = lerp(env, envD, step(2.5, CurveMode) * step(CurveMode, 3.5));
env = lerp(env, envI, step(3.5, CurveMode) * step(CurveMode, 4.5));
env = lerp(env, envP, step(4.5, CurveMode) * step(CurveMode, 5.5));
env = lerp(env, envF, step(5.5, CurveMode));

float2 uv = UV;
float2 cuv = uv - 0.5;
float2 pol = float2(saturate(length(cuv) * 2.0),
                    frac(0.5 + atan2(cuv.y, cuv.x) / 6.2831853));
float2 buv = lerp(uv, pol, Polar);
float v = buv.y;

float2 suv = buv + float2(ScrollU, ScrollV) * TreeTime;
float2 nuv = buv * NzTile + float2(0.13, -0.07) * TreeTime;
float2 nz2 = Texture2DSample(NoiseTex, NoiseTexSampler, nuv).rg;
float2 d = (nz2 * 2.0 - 1.0) * Distort;
float nzR = Texture2DSample(NoiseTex, NoiseTexSampler, uv * NzTile).r;   // TRUTH2_PATCH:as_color 的溶解场
float4 st4 = Texture2DSample(StructTex, StructTexSampler, suv + d);   // TRUTH_PATCH:整张采,RGB 可当颜色
float g = st4.r;
// FLIPBOOK_PATCH:有图集时改为格内采样(格内 uv 不滚动,只受 distort),帧按 fps 推进
float fbOn = step(0.5, FbCols);
float fbN = max(FbCols * FbRows, 1.0);
float fbT = max(TreeTime - Start, 0.0) * abs(FbFps);
float fbF = lerp(floor(frac(fbT / fbN) * fbN), min(floor(fbT), fbN - 1.0), step(FbFps, -0.001));
float2 fbCell = float2(fmod(fbF, max(FbCols, 1.0)), floor(fbF / max(FbCols, 1.0)));
float2 fbUV = (saturate(uv + d) + fbCell) / float2(max(FbCols, 1.0), max(FbRows, 1.0));
float4 fb4 = Texture2DSample(StructTex, StructTexSampler, fbUV);
g = lerp(g, fb4.r, fbOn);
st4 = lerp(st4, fb4, fbOn);
g = lerp(g, st4.a * (0.15 + 0.85 * nzR), TexColor);   // TRUTH_PATCH/TRUTH2:贴图当颜色时 = A × 溶解噪声

// 直角:沿 V 的高度包络(底实顶散);极坐标:径向环带(角向不衰减,否则环被杀掉 3/4)
float hm_cart = pow(saturate(1.0 - v), HeightPow);
float hm_ring = 1.0 - saturate(abs(pol.x - 0.70) / 0.30);
float hm = lerp(hm_cart, hm_ring, Polar);
float field = g * hm;

float q = floor(field * max(Steps, 1.0)) / max(Steps, 1.0);
field = lerp(field, q, step(1.0, Steps));

// reveal:RevealMode=1 时侵蚀阈值随 t 从 1 扫到 EroAmt(展开),
//        RevealMode=2 时从 EroAmt 扫到 1(消散);0 = 静态阈值 × 包络
float ero = EroAmt;
ero = lerp(ero, lerp(1.0, EroAmt, t), step(0.5, RevealMode) * step(RevealMode, 1.5));
ero = lerp(ero, lerp(EroAmt, 1.0, t), step(1.5, RevealMode) * step(RevealMode, 2.5));
ero = lerp(ero, lerp(EroAmt, 1.0, t * t), step(4.5, RevealMode));   // BURST_V4:后半程剥边
float alpha = saturate((field - ero) / max(EroSmooth, 1e-4)) * AlphaGain;
alpha *= lerp(env, 1.0, step(0.5, RevealMode));   // reveal 模式自己管出入,不再乘包络
alpha *= lerp(1.0, pow(saturate(1.0 - t), 1.35), step(4.5, RevealMode));   // BURST_V4:能量从 t=0 衰减
// RevealMode 3 = 条带流:沿 U 从起点扫到终点显形,宽度方向软边,颜色按 U 查 LUT
float isSheet = step(3.5, RevealMode) * (1.0 - step(4.5, RevealMode));   // BURST_V4:mode5 不是纸幕
float isStream = step(2.5, RevealMode) * (1.0 - isSheet);
float head = t * 1.15;
alpha *= lerp(1.0, (1.0 - smoothstep(head - 0.08, head, buv.x)) * (1.0 - pow(abs(buv.y * 2.0 - 1.0), 2.0)), isStream);
// RevealMode 4 = 纸/幕布式展开:沿 U 硬边扫过,宽度方向不衰减,颜色仍按 field 查 LUT(纸的杂色)
// head = t + 软边宽:可见硬边恰好在 u = t,与同时长的 projectile_arc 道具(卷轴滚筒)逐帧对齐;
// 旧写法 t*1.03 让纸比杆快 3%,肉眼可见
float head4 = t + 0.02;
alpha *= lerp(1.0, (1.0 - smoothstep(head4 - 0.02, head4, buv.x)) * (1.0 - pow(abs(buv.y * 2.0 - 1.0), 18.0)), isSheet);
float lutU = lerp(saturate(field * HeatGain + LutShift), buv.x, isStream);
// reveal 模式(1..4)的尾部:按包络的 dissipation 在 Total 末端淡出(不然 reveal 完就永远亮着)
float tt = TreeTime - Start;
float tail = 1.0 - smoothstep(Total - max(FadeOut, 1e-3), Total, tt) * step(0.01, FadeOut);
alpha *= lerp(1.0, tail, step(0.5, RevealMode));

// flicker(闪电/电火花):P5.z 为重掷频率,每个间隔按哈希随机亮/灭;LutShift 兼作相位错开
// 注意:sin(大整数) 的 frac 哈希在 HLSL 里退化(实测长期 < 阈值,电弧永灭)——用黄金比例整数哈希
float FlickerHz = P5.z;
float fk = floor(TreeTime * FlickerHz) + LutShift * 29.0;
float strobe = step(0.45, frac(fk * 0.61803398875));
alpha *= lerp(1.0, strobe, step(0.01, FlickerHz));
alpha *= lerp(1.0, 1.0 - smoothstep(0.40, 0.50, length(cuv)), step(0.5, DiscEdge));
float3 col = Texture2DSample(LUTTex, LUTTexSampler, float2(lutU, 0.5)).rgb;
col = lerp(col, st4.rgb, TexColor);            // TRUTH_PATCH:贴图当颜色
// TRUTH2_PATCH:燃烧边缘 —— 溶解阈值附近一圈用 LUT 右端色发光(树的 color_to)
float edgeW = max(EroSmooth, 1e-4) * 2.0;
float edge = TexColor * step(0.5, RevealMode) * saturate(1.0 - abs(field - ero) / edgeW) * step(0.02, ero);
float3 edgeCol = Texture2DSample(LUTTex, LUTTexSampler, float2(0.95, 0.5)).rgb * 3.0;
col = lerp(col, edgeCol, edge);
alpha = max(alpha, edge * 0.9 * step(0.5, RevealMode) * TexColor);
return float4(col, saturate(alpha));
"""

CUSTOM_INPUTS = ["UV", "StructTex", "NoiseTex", "LUTTex", "P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7", "TreeTime", "TexColor"]   # FLIPBOOK_PATCH / TRUTH_PATCH

DEFAULTS = {
    "P0": (0.15, -0.35, 0.08), "P1": (0.0, 0.12, 0.30), "P2": (0.0, 3.0, 0.02),
    "P3": (0.35, 1.5, 1.8), "P4": (0.0, 3.0, 0.0),   # HeightPow 默认轻衰减;光束/圆柱置 0
    "P5": (0.0, 0.0, 0.0),                           # Total / FadeOut(reveal 模式的尾部淡出)
    "P6": (0.0, 0.0, 0.0),                           # FLIPBOOK_PATCH:图集 cols / rows / fps(0 = 不用图集)
    "P7": (0.0, 0.0, 0.0),                           # CURVE_V2:包络曲线模式(0 = ease_out 默认)
    "Intensity": 5.0, "FresnelExp": 3.0, "FresnelGain": 0.0, "CapKill": 0.0,
    "TexColor": 0.0,                                 # TRUTH_PATCH:1 = StructTex 的 RGB 当颜色、A 当不透明度
}

# Opt-in solid surface: keep the legacy shader/defaults byte-for-byte intact.
# Both tree spellings use UE Masked: amount=0 keeps a complete solid surface;
# positive dissolve thresholds cut StructTex into opaque islands.
OPAQUE_DEFAULTS = dict(DEFAULTS, P0=(0.0, 0.0, 0.0), P1=(0.0, 0.0, 0.02),
                       P3=(0.0, 1.5, 1.0), SolidLit=0.0)
OPAQUE_HLSL = HLSL.replace(
    "float alpha = saturate((field - ero) / max(EroSmooth, 1e-4)) * AlphaGain;",
    "float alpha = step(ero, field) * (1.0 - step(1.0, ero)) * AlphaGain;",
).replace(
    "alpha = max(alpha, edge * 0.9 * step(0.5, RevealMode) * TexColor);",
    "// Solid burn-edge emission must not fill clipped holes.",
).replace(
    "float hm_cart = pow(saturate(1.0 - v), HeightPow);",
    "float hm_cart = HeightPow <= 0.0 ? 1.0 : pow(saturate(1.0 - v), HeightPow);",
).replace(
    "return float4(col, saturate(alpha));",
    "alpha *= step(Start + 1e-6, TreeTime) * (1.0 - step(Start + Total, TreeTime));\n"
    "return float4(col, saturate(alpha));",
)

REPORT = {"effect_id": None, "elements": [], "degraded": [], "sequence": None}
_DEFAULT_TEX = {}

# ---------------------------------------------------------------------------
# RESOLVED_PATCH:编译器实际生效的常量逐 MIC / 逐 actor 记录,写进 compile_report(只加键,不改渲染)
# ---------------------------------------------------------------------------
RESOLVED_MICS = {}


TEX_CACHE_DIR = "/Game/VFXGenEngine/TexCache"
_TEX_CACHE = {}


def import_tex_cached(tools, src, name=None):
    """TEXCACHE_PATCH:按文件内容哈希导入一次、全局复用。旧做法每个 MIC 都按树名重导同一张图,
    重编时先删仍被加载的旧资产 → 文件被占用(Error 32)→ 每张重试 5 s,占编译时间 ~2/3。name 只留作兼容,不再使用。"""
    if not src or not os.path.isfile(src):
        return import_tex(tools, src, name) if name else None
    data = open(src, "rb").read()
    key = hashlib.md5(data).hexdigest()[:16]
    if key in _TEX_CACHE:
        return _TEX_CACHE[key]
    asset = f"{TEX_CACHE_DIR}/T_c_{key}"
    tex = unreal.EditorAssetLibrary.load_asset(asset) if unreal.EditorAssetLibrary.does_asset_exist(asset) else None
    if not isinstance(tex, unreal.Texture2D):
        task = unreal.AssetImportTask()
        task.set_editor_property("filename", src)
        task.set_editor_property("destination_path", TEX_CACHE_DIR)
        task.set_editor_property("destination_name", f"T_c_{key}")
        task.set_editor_property("automated", True)
        task.set_editor_property("save", True)
        task.set_editor_property("replace_existing", True)
        tools.import_asset_tasks([task])
        tex = unreal.EditorAssetLibrary.load_asset(asset)
        if isinstance(tex, unreal.Texture2D):
            tex.set_editor_property("never_stream", True)
            unreal.EditorAssetLibrary.save_asset(asset)
        else:
            tex = None
    _TEX_CACHE[key] = tex
    return tex


def _rel(p):
    try:
        return os.path.relpath(p, REPO_ROOT).replace("\\", "/")
    except ValueError:
        return p


def _decode_tree_params(params):
    P0, P1, P2, P3, P4, P5 = (params[k] for k in ("P0", "P1", "P2", "P3", "P4", "P5"))
    rev = {0: "static*envelope", 1: "appear(erosion 1->amount)", 2: "dissolve(erosion amount->1)",
           3: "stream(head sweeps U, LUT by U)", 4: "sheet(hard edge sweeps U)", 5: "burst(alpha decays from t=0)"}
    return {
        "scroll_uv_per_s": [P0[0], P0[1]], "distort": P0[2],
        "posterize_steps": P1[0], "erosion_amount": P1[1], "erosion_softness": P1[2],
        "polar_uv": bool(P2[0] >= 0.5), "noise_tile": P2[1], "lut_shift": P2[2],
        "height_pow": P3[0], "heat_gain": P3[1], "alpha_gain": P3[2],
        "clock_start_s": P4[0], "clock_dur_s": P4[1], "reveal_mode": rev.get(int(round(P4[2])), P4[2]),
        "total_s": P5[0], "fade_out_s": P5[1], "flicker_hz": P5[2],
        "emissive_multiplier": params.get("Intensity"), "tex_as_color": bool(params.get("TexColor")), "fresnel_exp": params.get("FresnelExp"),
        "fresnel_gain": params.get("FresnelGain"), "cap_kill": params.get("CapKill"),
        "alpha_formula": "saturate((field-ero)/softness)*alpha_gain*envelope (+0.6*fresnel) ; field = StructTex(uv+scroll*t+distort*noise)*heightmask",
        "color_formula": "LUT(saturate(field*heat_gain+lut_shift)).rgb * emissive_multiplier (+fresnel*LUT(0.9))",
    }


def _ue_to_unity_m(v):
    cols = [tcp.unity_to_ue_cm(e, 1.0) for e in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))]
    out = []
    for c in cols:
        out.append(round((v.x * c.x + v.y * c.y + v.z * c.z) / max(c.x * c.x + c.y * c.y + c.z * c.z, 1e-9) / 100.0, 4))
    return out


def _actor_info(a, mot):
    l = a.get_actor_location(); sc = a.get_actor_scale3d(); r = a.get_actor_rotation()
    info = {"loc_unity_m": _ue_to_unity_m(l), "loc_ue_cm": [round(l.x, 2), round(l.y, 2), round(l.z, 2)],
            "scale3d": [round(sc.x, 4), round(sc.y, 4), round(sc.z, 4)],
            "rot_deg_roll_pitch_yaw": [round(r.roll, 2), round(r.pitch, 2), round(r.yaw, 2)],
            "motion_effective": mot}
    comp = getattr(a, "static_mesh_component", None)
    if comp is not None:
        try:
            m = comp.static_mesh
            info["mesh"] = m.get_name() if m else None
            mat = comp.get_material(0)
            info["material"] = mat.get_name() if mat else None
            b = m.get_bounds().box_extent if m else None
            if b is not None:
                info["mesh_extent_cm"] = [round(b.x, 2), round(b.y, 2), round(b.z, 2)]
        except Exception:
            pass
    return info


def _scene_info():
    loc, rot = camera_transform()
    cols = [tcp.unity_to_ue_cm(e, 1.0) for e in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))]
    return {
        "camera": {"loc_ue_cm": [round(loc.x, 2), round(loc.y, 2), round(loc.z, 2)],
                   "rot_deg_roll_pitch_yaw": [round(rot.roll, 2), round(rot.pitch, 2), round(rot.yaw, 2)],
                   "target_ue_cm": list(CAMERA["target"]), "focal_mm": 28.0, "sensor_mm": [24.0, 24.0],
                   "exposure_lock_ev": 2.2, "resolution": [768, 768]},
        "clock": {"fps": FPS, "frames": N_FRAMES, "tree_time_s": [0.0, N_FRAMES / FPS], "interp": "linear"},
        "world_scale_cm_per_tree_unit": WORLD_SCALE_CM,
        "unity_to_ue_basis_columns": [[c.x, c.y, c.z] for c in cols],
        "master_defaults": {"tree": DEFAULTS, "points": POINTS_DEFAULTS, "sixway": SIXWAY_DEFAULTS},
        "master_hlsl_md5": hashlib.md5((HLSL + POINTS_WPO_HLSL + POINTS_PIX_HLSL).encode("utf-8")).hexdigest(),
    }


def default_texture(tools, pname, directory, png, asset_name):
    """默认贴图只导一次并缓存。import_tex 会先删同名旧资产再导 —— 建第二个母材质时
    重导默认贴图会把第一个母材质引用的贴图删掉,材质随即编译失败(实测坑)。"""
    if pname not in _DEFAULT_TEX:
        # 缓存只在本会话内有效。新会话里第一次建新母材质(改了 HLSL)时,旧母材质也引用着同名默认贴图,
        # 再 import 会 Force Delete 它,旧母材质当场编译失败(probe_particle_v3 报了 28 条)→ 资产已存在就直接用
        _cand = f"/Game/VFXGenEngine/SwapFX/{asset_name}"              # import_tex 的落点(template_swap_verify.DST)
        if unreal.EditorAssetLibrary.does_asset_exist(_cand):
            _DEFAULT_TEX[pname] = unreal.EditorAssetLibrary.load_asset(_cand)
            return _DEFAULT_TEX[pname]
        t = import_tex(tools, os.path.join(directory, png), asset_name)
        if t is None:
            raise RuntimeError(f"{pname} 默认贴图导入失败: {png}")
        _DEFAULT_TEX[pname] = t
    return _DEFAULT_TEX[pname]


def log(msg):
    unreal.log(f"[treeB] {msg}")


def _eff():
    """ASSETNS_PATCH:当前 effect 的短名,用来给**逐元素生成的**网格资产分命名空间。

    这些网格此前只按元素 id 命名并放在全局 MESH_DIR 下(SM_cards_sparks),
    而 compile_many 在同一个编辑器会话里连编多棵树 —— 后一棵只要有同名元素就覆盖前一棵的资产,
    先编译那棵的 Sequencer 按路径引用,渲染时就取到了别人的几何体(同类换同类,画面上看不出来)。
    共享常量网格(SM_torus_ring_v1 / SM_quad_yz_v2 / SM_imp_*)内容对所有树相同,仍然共享。
    """
    s = (REPORT.get("effect_id") or "x").replace("tree_", "")
    if len(s) <= 28:
        return s
    # 超长名截断会撞(ph2_billboard__appearance_emissive__none/multiply 都成 ..._appearance_em → 建网格失败);
    # 超过 28 字符时 = 前 19 字符 + 全名哈希 8 位。<= 28 的旧名不变,d0/D1 资产名与画面不受影响(已核:d0/D1 无撞名)
    return s[:19] + "_" + hashlib.md5(s.encode("utf-8")).hexdigest()[:8]


def degrade(element_id, what):
    REPORT["degraded"].append({"element": element_id, "what": what})
    unreal.log_warning(f"[treeB] DEGRADED {element_id}: {what}")


def replace_asset(path):
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)


# ---------------------------------------------------------------------------
# MPC 时钟
# ---------------------------------------------------------------------------
def ensure_mpc(tools):
    if unreal.EditorAssetLibrary.does_asset_exist(MPC_PATH):
        return unreal.EditorAssetLibrary.load_asset(MPC_PATH)
    mpc = tools.create_asset("MPC_Tree", MAT_DIR, unreal.MaterialParameterCollection,
                             unreal.MaterialParameterCollectionFactoryNew())
    p = unreal.CollectionScalarParameter()
    p.set_editor_property("parameter_name", "TreeTime")
    p.set_editor_property("default_value", 0.0)
    mpc.set_editor_property("scalar_parameters", [p])
    unreal.EditorAssetLibrary.save_asset(MPC_PATH)
    log("建 MPC_Tree.TreeTime")
    return mpc


# ---------------------------------------------------------------------------
# 母材质
# ---------------------------------------------------------------------------
def _depth_fade(mel, mat, src, x, y):
    """agent3:把不透明度源接进 DepthFade(软粒子)。输入引脚名在不同版本里叫 InOpacity / Opacity,接不上就报错(别静默退成全 1 → 方片)。"""
    df = mel.create_material_expression(mat, unreal.MaterialExpressionDepthFade, x, y)
    df.set_editor_property("fade_distance_default", AX.SOFT_FADE_CM)
    for pin in ("InOpacity", "Opacity", "Input"):
        if mel.connect_material_expressions(src, "", df, pin):
            return df
    raise RuntimeError("DepthFade 的不透明度输入接不上(InOpacity / Opacity 都失败)")


def build_master(tools, mpc, blend, spatial_cutout=False, ax=False):
    """blend in {additive, alpha, lit, opaque}. opaque is a separate Masked asset.
    lit = DefaultLit 半透:LUT 进 BaseColor、自发光压低,
    给烟/湿液这类需要受光的主体用,免得被渲成白墙。"""
    name = f"M_VFX_Tree_{blend}_" + hashlib.md5((HLSL + OPAQUE_HLSL).encode("utf-8")).hexdigest()[:8] + ("_df2" if AX.AGENT3 else "")   # 名带着色器哈希:改 HLSL 自动重建;agent3 软粒子版另起名
    if ax:                                              # AGENT_EXT:网格极坐标扫描(多一个 P8;原母材质不动)
        name = f"M_VFX_TreeAX_{blend}_" + hashlib.md5((AX.mesh_hlsl_ax(HLSL) + AX.mesh_hlsl_ax(OPAQUE_HLSL)).encode("utf-8")).hexdigest()[:8]
    if spatial_cutout:
        name += "_sphere_cutout_v1"
    if FRESNEL_MASK:
        name += "_fm"                                   # FRESNEL_MASK:边光乘遮罩的新母材质,旧名留给旧资产
    path = f"{MAT_DIR}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        return unreal.EditorAssetLibrary.load_asset(path)
    mat = tools.create_asset(name, MAT_DIR, unreal.Material, unreal.MaterialFactoryNew())
    solid = blend == "opaque"
    defaults = OPAQUE_DEFAULTS if solid else DEFAULTS
    lit = blend == "lit"
    mat.set_editor_property("shading_model",
                            unreal.MaterialShadingModel.MSM_DEFAULT_LIT if lit or solid
                            else unreal.MaterialShadingModel.MSM_UNLIT)
    mat.set_editor_property("blend_mode",
                            unreal.BlendMode.BLEND_MASKED if solid else
                            unreal.BlendMode.BLEND_ADDITIVE if blend == "additive"
                            else unreal.BlendMode.BLEND_TRANSLUCENT)
    if solid:
        mat.set_editor_property("opacity_mask_clip_value", 0.5)
    mat.set_editor_property("two_sided", True)
    mel = unreal.MaterialEditingLibrary

    uv = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -1300, -360)

    textures = {}

    def tex_obj(pname, directory, png, asset_name, y):
        e = mel.create_material_expression(
            mat, unreal.MaterialExpressionTextureObjectParameter, -1300, y)
        e.set_editor_property("parameter_name", pname)
        # New master owns its defaults: importing must not replace textures
        # referenced by already-existing additive/alpha/lit masters.
        t = (import_tex(tools, os.path.join(directory, png), asset_name + "_opaque")
             if solid else default_texture(tools, pname, directory, png, asset_name))
        if t is None:
            raise RuntimeError(f"{pname} default texture import failed: {png}")
        e.set_editor_property("texture", t)
        textures[pname] = t
        return e

    st = tex_obj("StructTex", NOISE_DIR, "ink_shape.png", "T_tb_struct_default", -220)
    nz = tex_obj("NoiseTex", NOISE_DIR, "common_distort.png", "T_tb_noise_default", -80)
    lut = tex_obj("LUTTex", LUT_DIR, "lut_fire.png", "T_tb_lut_default", 60)

    vecs = []
    for i, nm in enumerate(["P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7"] + (["P8"] + AX.MESH_AX2_INPUTS if ax else [])):      # FLIPBOOK_PATCH / CURVE_V2 / AGENT_EXT / agent2
        e = mel.create_material_expression(
            mat, unreal.MaterialExpressionVectorParameter, -1300, 200 + i * 110)
        e.set_editor_property("parameter_name", nm)
        v = defaults.get(nm, AX.MESH_AX2_DEFAULTS.get(nm, (0.0, 0.0, 0.0)))
        e.set_editor_property("default_value", unreal.LinearColor(v[0], v[1], v[2], 1.0))
        vecs.append(e)

    clock = mel.create_material_expression(
        mat, unreal.MaterialExpressionCollectionParameter, -1300, 780)
    clock.set_editor_property("collection", mpc)
    clock.set_editor_property("parameter_name", "TreeTime")
    texcol = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -1300, 880)   # TRUTH_PATCH
    texcol.set_editor_property("parameter_name", "TexColor")
    texcol.set_editor_property("default_value", 0.0)

    custom = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -700, 0)
    _code = OPAQUE_HLSL if solid else HLSL
    _cin = CUSTOM_INPUTS + (["P8"] + AX.MESH_AX2_INPUTS if ax else [])
    custom.set_editor_property("code", AX.mesh_hlsl_ax(_code) if ax else _code)
    custom.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT4)
    ins = []
    for n in _cin:
        ci = unreal.CustomInput()
        ci.set_editor_property("input_name", n)
        ins.append(ci)
    custom.set_editor_property("inputs", ins)
    for e, n in zip([uv, st, nz, lut] + vecs[:8] + [clock, texcol] + vecs[8:], _cin):   # TRUTH_PATCH / AGENT_EXT:P8 接在最后
        if not mel.connect_material_expressions(e, "", custom, n):
            raise RuntimeError(f"Custom 输入 {n} 连接失败")
    got = [str(c.get_editor_property("input_name"))
           for c in custom.get_editor_property("inputs")]
    if got != _cin:
        raise RuntimeError(f"Custom 输入顺序不符: {got}")

    # rgb → × Intensity → + Fresnel 边光(FresnelGain=0 时旁路)
    rgb = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -420, -60)
    rgb.set_editor_property("r", True); rgb.set_editor_property("g", True)
    rgb.set_editor_property("b", True); rgb.set_editor_property("a", False)
    mel.connect_material_expressions(custom, "", rgb, "")
    inten = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -420, 60)
    inten.set_editor_property("parameter_name", "Intensity")
    inten.set_editor_property("default_value", DEFAULTS["Intensity"])
    m1 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -240, 0)
    mel.connect_material_expressions(rgb, "", m1, "A")
    mel.connect_material_expressions(inten, "", m1, "B")

    # 包络门:菲涅尔边光也要跟时钟走,否则 Start 之前就漏光(灯神眼睛第 0 帧就亮)
    gate = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -900, 440)
    gate.set_editor_property("code", r"""
float t = saturate((TreeTime - P4.x) / max(P4.y, 1e-3));
float env = smoothstep(0.0, 0.10, t) * (1.0 - smoothstep(0.80, 1.0, t));
return lerp(env, step(0.5, t) * 0.0 + 1.0 * step(0.001, t), step(0.5, P4.z));
""")
    gate.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT1)
    gins = []
    for n in ("P4", "TreeTime"):
        ci = unreal.CustomInput(); ci.set_editor_property("input_name", n); gins.append(ci)
    gate.set_editor_property("inputs", gins)
    mel.connect_material_expressions(vecs[4], "", gate, "P4")
    mel.connect_material_expressions(clock, "", gate, "TreeTime")
    fres = mel.create_material_expression(mat, unreal.MaterialExpressionFresnel, -700, 520)
    fexp = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -900, 520)
    fexp.set_editor_property("parameter_name", "FresnelExp")
    fexp.set_editor_property("default_value", DEFAULTS["FresnelExp"])
    mel.connect_material_expressions(fexp, "", fres, "ExponentIn")
    fgain = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -700, 640)
    fgain.set_editor_property("parameter_name", "FresnelGain")
    fgain.set_editor_property("default_value", DEFAULTS["FresnelGain"])
    fmul0 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -560, 560)
    mel.connect_material_expressions(fres, "", fmul0, "A")
    mel.connect_material_expressions(fgain, "", fmul0, "B")
    fmul = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -460, 560)
    mel.connect_material_expressions(fmul0, "", fmul, "A")
    mel.connect_material_expressions(gate, "", fmul, "B")
    # 边光颜色取 LUT 右端(核心色):再采一次 LUT at u=0.9
    # 同名 "LUTTex":TextureObjectParameter 与 TextureSampleParameter2D 同为贴图参数,
    # 同名即同值,MIC 设一次两处都换
    fcol = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -700, 760)
    fcol.set_editor_property("parameter_name", "LUTTex")
    fcol.set_editor_property("texture", textures["LUTTex"])
    fuv = mel.create_material_expression(mat, unreal.MaterialExpressionConstant2Vector, -900, 780)
    fuv.set_editor_property("r", 0.9); fuv.set_editor_property("g", 0.5)
    mel.connect_material_expressions(fuv, "", fcol, "UVs")
    fmul2 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -360, 620)
    mel.connect_material_expressions(fmul, "", fmul2, "A")
    mel.connect_material_expressions(fcol, "RGB", fmul2, "B")
    if FRESNEL_MASK:                                    # 边光只在贴图遮罩内:加法混合时原来整张面片都被边光打亮 → 圆盘 / 平面露方板
        fa = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -360, 720)
        fa.set_editor_property("r", False); fa.set_editor_property("g", False)
        fa.set_editor_property("b", False); fa.set_editor_property("a", True)
        mel.connect_material_expressions(custom, "", fa, "")
        fmul3 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -240, 680)
        mel.connect_material_expressions(fmul2, "", fmul3, "A")
        mel.connect_material_expressions(fa, "", fmul3, "B")
        fmul2 = fmul3
    add = mel.create_material_expression(mat, unreal.MaterialExpressionAdd, -100, 100)
    mel.connect_material_expressions(m1, "", add, "A")
    mel.connect_material_expressions(fmul2, "", add, "B")
    if solid:
        # One masked master supports unlit emission and the legacy lit balance.
        lighting = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -240, -240)
        lighting.set_editor_property("parameter_name", "SolidLit")
        lighting.set_editor_property("default_value", 0.0)
        base = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, 0, -160)
        mel.connect_material_expressions(rgb, "", base, "A")
        mel.connect_material_expressions(lighting, "", base, "B")
        mel.connect_material_property(base, "", unreal.MaterialProperty.MP_BASE_COLOR)
        emission_scale = mel.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, 0, -260)
        emission_scale.set_editor_property("const_a", 1.0)
        emission_scale.set_editor_property("const_b", 0.15)
        mel.connect_material_expressions(lighting, "", emission_scale, "Alpha")
        emission = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, 180, 100)
        mel.connect_material_expressions(add, "", emission, "A")
        mel.connect_material_expressions(emission_scale, "", emission, "B")
        mel.connect_material_property(emission, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
        # Suppress specular for the unlit setting; retain it for lit surfaces.
        spec = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, 0, -360)
        spec.set_editor_property("const_b", 0.5)
        mel.connect_material_expressions(lighting, "", spec, "A")
        mel.connect_material_property(spec, "", unreal.MaterialProperty.MP_SPECULAR)
        rough = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, 0, -460)
        rough.set_editor_property("r", 0.5)
        mel.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    elif lit:
        mel.connect_material_property(rgb, "", unreal.MaterialProperty.MP_BASE_COLOR)
        dim = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, 40, 100)
        k = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -60, 180)
        k.set_editor_property("r", 0.15)
        mel.connect_material_expressions(add, "", dim, "A")
        mel.connect_material_expressions(k, "", dim, "B")
        mel.connect_material_property(dim, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
        rough = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -100, 220)
        rough.set_editor_property("parameter_name", "Roughness")
        rough.set_editor_property("default_value", 0.25)
        mel.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    else:
        mel.connect_material_property(add, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)

    # Opacity = a(+ fresnel 也贡献一点 alpha,让纯边光的壳可见)× 端盖遮罩
    amask = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -420, 260)
    amask.set_editor_property("r", False); amask.set_editor_property("g", False)
    amask.set_editor_property("b", False); amask.set_editor_property("a", True)
    mel.connect_material_expressions(custom, "", amask, "")
    fa = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -420, 400)
    mel.connect_material_expressions(fmul, "", fa, "A")
    half = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -560, 420)
    half.set_editor_property("r", 0.6)
    mel.connect_material_expressions(half, "", fa, "B")
    if FRESNEL_MASK:                                    # 边光给的 alpha 也只在遮罩内,否则 alpha 混合时方片四角半透可见
        fa2 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -340, 460)
        mel.connect_material_expressions(fa, "", fa2, "A")
        mel.connect_material_expressions(amask, "", fa2, "B")
        fa = fa2
    aadd = mel.create_material_expression(mat, unreal.MaterialExpressionAdd, -260, 320)
    mel.connect_material_expressions(amask, "", aadd, "A")
    mel.connect_material_expressions(fa, "", aadd, "B")

    nrm = mel.create_material_expression(mat, unreal.MaterialExpressionVertexNormalWS, -700, 900)
    msk = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -560, 900)
    msk.set_editor_property("r", False); msk.set_editor_property("g", False); msk.set_editor_property("b", True)
    mel.connect_material_expressions(nrm, "", msk, "")
    ab = mel.create_material_expression(mat, unreal.MaterialExpressionAbs, -440, 900)
    mel.connect_material_expressions(msk, "", ab, "")
    om = mel.create_material_expression(mat, unreal.MaterialExpressionOneMinus, -340, 900)
    mel.connect_material_expressions(ab, "", om, "")
    capk = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -440, 1020)
    capk.set_editor_property("parameter_name", "CapKill")
    capk.set_editor_property("default_value", DEFAULTS["CapKill"])
    one = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -340, 1000)
    one.set_editor_property("r", 1.0)
    lerp = mel.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -240, 940)
    mel.connect_material_expressions(one, "", lerp, "A")
    mel.connect_material_expressions(om, "", lerp, "B")
    mel.connect_material_expressions(capk, "", lerp, "Alpha")
    m2 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -100, 400)
    mel.connect_material_expressions(amask if solid else aadd, "", m2, "A")
    mel.connect_material_expressions(lerp, "", m2, "B")
    if spatial_cutout:
        # Smoke portal: world-space hole shared by every animated smoke card.
        wp = mel.create_material_expression(mat, unreal.MaterialExpressionWorldPosition, -700, 1200)
        center = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -700, 1350)
        center.set_editor_property("parameter_name", "CutoutCenter")
        radius = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -700, 1450)
        radius.set_editor_property("parameter_name", "CutoutRadius")
        soft = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -700, 1550)
        soft.set_editor_property("parameter_name", "CutoutSoftness")
        cut = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -400, 1300)
        cut.set_editor_property("code", "return smoothstep(Radius, Radius+max(Softness,0.001), length(Pos-Center.xyz));")
        cut.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT1)
        inputs=[]
        for nm in ("Pos", "Center", "Radius", "Softness"):
            ci=unreal.CustomInput();ci.set_editor_property("input_name",nm);inputs.append(ci)
        cut.set_editor_property("inputs",inputs)
        for node,nm in zip((wp,center,radius,soft),("Pos","Center","Radius","Softness")):
            assert mel.connect_material_expressions(node,"",cut,nm)
        clipped=mel.create_material_expression(mat,unreal.MaterialExpressionMultiply,0,1200)
        mel.connect_material_expressions(m2,"",clipped,"A")
        mel.connect_material_expressions(cut,"",clipped,"B")
        mel.connect_material_property(clipped,"",unreal.MaterialProperty.MP_OPACITY_MASK if solid else unreal.MaterialProperty.MP_OPACITY)
    elif AX.AGENT3 and not solid:                                           # agent3:软粒子——不透明度乘深度淡化,贴地 / 穿身不露硬边
        df = _depth_fade(mel, mat, m2, 0, 1200)
        mel.connect_material_property(df, "", unreal.MaterialProperty.MP_OPACITY)
    else:
        mel.connect_material_property(m2, "", unreal.MaterialProperty.MP_OPACITY_MASK if solid else unreal.MaterialProperty.MP_OPACITY)

    mel.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset(path)
    log(f"建母材质 {path}")
    return mat


# ---------------------------------------------------------------------------
# 点云母材质:退化四边形在顶点着色器里按相机展开成圆点;按时钟从 GatherFrom 聚拢到静止位;
# 抖动随聚拢完成而衰减;颜色按高度(UV1.y)查 LUT;圆点软边。
# ---------------------------------------------------------------------------
POINTS_WPO_HLSL = r"""
float2 c = UV0 - 0.5;
// 逐点身份:从静止位(WorldPos 排除偏移;四顶点同位)哈希出 0..1,不依赖第二套 UV
float idx = frac(sin(dot(WorldPos * 0.01, float3(12.9898, 78.233, 37.719))) * 43758.5453);
float Start = P4.x; float Dur = max(P4.y, 1e-3); float Spread = P4.z;
float Size = P5.x; float Jitter = P5.y; float Settle = P5.z;
float Rise = P7.x; float Period = max(P7.y, 0.01); float Wander = P7.z;
float delay = frac(idx * 7.31 + frac(idx * 113.7)) * Spread;
float t = saturate((TreeTime - Start - delay) / Dur);
float ease = 1.0 - pow(1.0 - t, 3.0);
float3 fromOff = GatherFrom - WorldPos;
// P4.w = 1:scatter(由形散开:位移随 ease 从 0 增到 fromOff);0:gather(从 GatherFrom 聚拢到形)
float Sc = step(0.5, Scatter);
float3 off = fromOff * lerp(1.0 - ease, ease, Sc);
float3 jit = float3(sin(TreeTime * 3.1 + idx * 61.0), sin(TreeTime * 2.7 + idx * 37.0),
                    sin(TreeTime * 3.7 + idx * 17.0)) * Jitter * (Settle + (1.0 - Settle) * (1.0 - ease));
// 上升/循环:Rise != 0 时每张卡按自己的相位在 Period 内从出生点升 Rise*Period,再从头来(粒子寿命)
float prog = frac(TreeTime / Period + idx);
float3 rise = float3(sin(idx * 40.0 + TreeTime * 0.8), cos(idx * 23.0 + TreeTime * 0.7), 0.0) * Wander * prog
            + float3(0.0, 0.0, 1.0) * Rise * prog * Period;
rise *= step(0.001, abs(Rise));
float sz = Size * lerp(0.35 + 0.65 * ease, 1.0 - 0.5 * ease, Sc);
float3 right = ResolvedView.ViewRight; float3 up = ResolvedView.ViewUp;
// CARD_MOTION_V2:卡片也吃运动块,语义与网格路径一致;参数全 0 时每项为 0,旧树逐像素不变
float3 rel = WorldPos - OrbitCenter;
float Grav = P10.x; float Drag = P10.y; float OrbW = P10.z;
float Tum = P11.x; float PulseA = P11.y; float GrowFrom = P11.z;
float Radial = P12.x; float GrowDur = P12.y; float SideSp = P12.z;
float GrowDelay = P13.x; float GrowTo = P13.y;
float age = prog * Period;
float fd = lerp(age, (1.0 - exp(-Drag * age)) / max(Drag, 1e-3), step(1e-4, Drag));
float h1 = frac(idx * 91.7) - 0.5; float h2 = frac(idx * 57.3) - 0.5;
float3 v = P9 + float3(h1, h2, 0.0) * 2.0 * SideSp + normalize(rel + float3(1e-3, 0.0, 0.0)) * Radial;
float3 mv = v * fd + float3(0.0, 0.0, 1.0) * 0.5 * Grav * age * age;
float ang = OrbW * (TreeTime - P13.z * age);   // P13.z = 1:父发射的拖尾,年龄为 a 的卡片停在父 a 秒前的位置
float3 orbOff = float3(rel.x * cos(ang) - rel.y * sin(ang) - rel.x, rel.x * sin(ang) + rel.y * cos(ang) - rel.y, 0.0);
float gk = saturate((TreeTime - GrowDelay) / max(GrowDur, 1e-3));
float gsc = lerp(1.0, lerp(GrowFrom, GrowTo, gk), step(1e-4, GrowDur));
float3 growOff = rel * (gsc - 1.0);
float pmul = 1.0 + PulseA * sin(TreeTime * 6.2831853 / 1.5);
float ta = (Tum * TreeTime + idx * 6.2831853) * step(1e-4, abs(Tum));
// PARTICLE_LOOK:官方烟 / 火发射器都有的三样 —— 逐片随机初始朝向(+ 慢转)、逐片大小随机、寿命内由小变大;P16.z = 贴图内容放大
float RotRand = P16.x; float SizeJit = P16.y; float CScale = max(P16.z, 1e-3);
float LifeG0 = P17.x; float LifeG1 = P17.y; float RotRate = P17.z;
ta += (frac(idx * 29.7) - 0.5) * 6.2831853 * RotRand + h1 * 2.0 * RotRate * age;
float lookS = CScale * (1.0 + SizeJit * (frac(idx * 173.3) * 2.0 - 1.0))
            * lerp(1.0, lerp(LifeG0, LifeG1, pow(prog, 0.6)), step(0.001, abs(Rise)));
// PARTICLE_SYSTEM:让分散的卡片读成一个粒子系统:
// ① 每一轮寿命重新随机出生点(P18 = 出生范围半径 cm:x / y 水平、z 竖直),不再每轮沿同一条路;
// ② 共享流场:按世界坐标 + 时间算的卷动场(P19.x 振幅 cm/s、P19.y 空间频率 1/cm),相邻的片一起卷,成团;
// ③ P19.z 收拢(>0,火往上向中轴收)/ 扩散(<0,烟往上散开)。P18 / P19 全 0 时与旧版逐像素一致。
float lifeOn = step(0.001, abs(Rise));
float cyc = floor(TreeTime / Period + idx);
float3 hj = frac(sin(float3(idx * 127.1 + cyc * 311.7, idx * 269.5 + cyc * 183.3, idx * 419.2 + cyc * 371.9)) * 43758.5453) * 2.0 - 1.0;
float3 spawnJ = hj * P18 * lifeOn;
float3 fpos = (WorldPos + spawnJ) * P19.y;
float3 flow = float3(sin(fpos.z * 1.7 + fpos.y + TreeTime * 0.9), cos(fpos.x * 1.3 + fpos.z * 0.6 + TreeTime * 0.7),
                     0.35 * sin(fpos.y * 1.1 + fpos.x * 0.8 + TreeTime * 1.1)) * P19.x * min(age, 1.2) * lifeOn;   // 位移封顶:静止的雾 / 尘不被推出画面
float2 relh = (WorldPos.xy + spawnJ.xy) - OrbitCenter.xy;
float3 taper = float3(-relh * P19.z * saturate(prog), 0.0) * lifeOn;
float2 c2 = float2(c.x * cos(ta) - c.y * sin(ta), c.x * sin(ta) + c.y * cos(ta));
// FACING_V2:P15.x = 1 沿速度拉长(火星 / 雨丝);0 = 对着相机(旧行为)。P15.y = 每 m/s 的拉伸倍数
float3 velW = v + float3(0.0, 0.0, Rise * step(0.001, abs(Rise)) + Grav * age);
float3 fwdV = normalize(cross(right, up));
float3 velS = velW - dot(velW, fwdV) * fwdV;
float spd = length(velS);
float velOn = step(0.5, P15.x) * step(1.0, spd);
float3 ax = lerp(up, velS / max(spd, 1e-3), velOn);
float3 px = lerp(right, normalize(cross(fwdV, ax)), velOn);
float strL = 1.0 + velOn * P15.y * spd * 0.01;
return off + jit + rise + mv + orbOff + growOff + spawnJ + flow + taper + (px * c2.x + ax * c2.y * strL) * sz * pmul * gsc * lookS;
"""

POINTS_PIX_HLSL = r"""
float idx = frac(sin(dot(WorldPos * 0.01, float3(12.9898, 78.233, 37.719))) * 43758.5453);
float h = saturate((WorldPos.z - P6.y) / max(P6.z, 1.0));
float Start = P4.x; float Dur = max(P4.y, 1e-3); float Spread = P4.z;
float delay = frac(idx * 7.31 + frac(idx * 113.7)) * Spread;
float t = saturate((TreeTime - Start - delay) / Dur);
float ease = 1.0 - pow(1.0 - t, 3.0);
float r = length(UV0 - 0.5);
float disc = 1.0 - smoothstep(0.30, 0.5, r);
float fadeBottom = smoothstep(0.0, P6.x, h);
// FLIPBOOK_PATCH:卡片贴图 / 图集。UseTex=1 时形状取图集 .r(精灵自带轮廓);有寿命循环时帧随寿命播完
float FbCols = max(P8.x, 1.0); float FbRows = max(P8.y, 1.0); float FbFps = P8.z;
float fbN = FbCols * FbRows;
float pulse = 0.85 + 0.15 * sin(TreeTime * 4.0 + idx * 12.0);
// 上升粒子:寿命内淡入淡出;颜色沿寿命查 LUT(出生=左端,消亡=右端)
float Rise = P7.x; float Period = max(P7.y, 0.01);
float prog = frac(TreeTime / Period + idx);
float rising = step(0.001, abs(Rise));
float life = lerp(1.0, smoothstep(0.0, 0.12, prog) * (1.0 - smoothstep(0.55, 1.0, prog)), rising);
float fbOnce = step(FbFps, -0.001);                      // TRUTH2_PATCH:fps<0 = 一次播完,不错相、不循环
float fbT = max(TreeTime - Start, 0.0) * abs(FbFps) / fbN + idx * (1.0 - fbOnce);
float fbLin = max(TreeTime - Start, 0.0) * abs(FbFps) / fbN;   // 0..1 = 一遍
float fbF = floor(lerp(lerp(frac(fbT), prog, rising), saturate(fbLin), fbOnce) * fbN);
fbF = min(fbF, fbN - 1.0);
float fbAlive = lerp(1.0, 1.0 - step(1.0, fbLin), fbOnce);      // 播完即灭
float2 fbCell = float2(fmod(fbF, FbCols), floor(fbF / FbCols));
float2 fbUV = (saturate(UV0) + fbCell) / float2(FbCols, FbRows);
float texA = Texture2DSample(StructTex, StructTexSampler, fbUV).r;
// TEXEDGE_PATCH:UseTex=2 = 贴图外圈不为零(平铺噪声类),乘圆形软边免得露方块,并按贴图明暗给内部层次;UseTex 0/1 与旧版逐像素相同
float useT = saturate(UseTex);
float edgeFix = step(1.5, UseTex);
float vig = 1.0 - smoothstep(max(0.28 - P20.y, 0.0), 0.5, r);   // CARD_MELT:软边往里收,片与片的交界看不出轮廓
float shape = lerp(disc, texA * lerp(1.0, vig, edgeFix), useT);
float lutU = lerp(h, prog, rising);
float3 col = Texture2DSample(LUTTex, LUTTexSampler, float2(lutU, 0.5)).rgb;
float Sc = step(0.5, Scatter);
float a = shape * lerp(ease, 1.0 - 0.9 * ease, Sc) * fadeBottom * life * lerp(1.0, fbAlive, useT);
// CURVE_V2:P14.x = 包络曲线模式(0 = 不加包络,旧行为),P14.y = 元素总时长 s;与网格母材质同一套曲线
float CM = P14.x; float Tot = max(P14.y, 1e-3);
float tc = saturate((TreeTime - P4.x) / Tot);
float inW = step(0.0, TreeTime - P4.x) * step(TreeTime - P4.x, Tot);
float eE = smoothstep(0.0, 0.10, tc) * (1.0 - smoothstep(0.80, 1.0, tc));
float cf = 1.0;
cf = lerp(cf, inW * (1.0 - smoothstep(0.97, 1.0, tc)), step(0.5, CM) * step(CM, 1.5));
cf = lerp(cf, tc * inW * (1.0 - smoothstep(0.94, 1.0, tc)), step(1.5, CM) * step(CM, 2.5));
cf = lerp(cf, (1.0 - tc) * smoothstep(0.0, 0.03, tc), step(2.5, CM) * step(CM, 3.5));
cf = lerp(cf, tc * tc * inW * (1.0 - smoothstep(0.94, 1.0, tc)), step(3.5, CM) * step(CM, 4.5));
cf = lerp(cf, eE * (0.3 + 0.7 * (0.5 + 0.5 * sin(TreeTime * 6.2831853 * 2.0))), step(4.5, CM) * step(CM, 5.5));
cf = lerp(cf, eE * lerp(0.2, 1.0, step(0.4, frac(floor(TreeTime * 12.0) * 0.61803398875 + 0.17))), step(5.5, CM));
// CARD_ENV_END:ease_out(CM=0)原来完全不加包络 → 树写 1.6 s 消失的卡片一直留到最后。P14.z=1 时 CM=0 也在包络末尾淡出
cf = lerp(cf, step(0.0, TreeTime - P4.x) * (1.0 - smoothstep(0.85, 1.0, tc)), step(CM, 0.5) * step(0.5, P14.z));
a *= cf * P20.x;                                                 // CARD_MELT:单片调淡,靠多片叠出浓度(模板烟火的做法)
// PARTICLE_LOOK:烟火卡片(P16.x > 0)内部明暗压平,相邻的片融成一整团,不再一团一团分开
col *= lerp(1.0, lerp(0.35 + 0.65 * texA, 0.72 + 0.28 * texA, step(0.001, P16.x)), edgeFix);
return float4(col * pulse, a);
"""

POINTS_DEFAULTS = {
    "P4": (0.0, 1.5, 0.8),      # Start, GatherDur, Spread(逐点延迟散布 s)
    "P5": (6.0, 3.0, 0.15),     # Size cm, Jitter cm, Settle(聚拢后残余抖动比例)
    "P6": (0.12, 0.0, 400.0),   # FadeBottom 高度阈, Zmin cm, Zrange cm(高度归一给 LUT 与底部淡出)
    "P7": (0.0, 1.0, 0.0),      # RiseSpeed cm/s(0=静止), 循环周期 s, 横向游走 cm
    "P8": (0.0, 0.0, 0.0),      # FLIPBOOK_PATCH:图集 cols / rows / fps
    "P16": (0.0, 0.0, 1.0),     # PARTICLE_LOOK:随机朝向幅度(1 = 整圈)、大小随机幅度、贴图内容放大倍数
    "P17": (1.0, 1.0, 0.0),     # PARTICLE_LOOK:寿命内大小 起 / 止 倍数、慢转 rad/s
    "P18": (0.0, 0.0, 0.0),     # PARTICLE_SYSTEM:每轮重新出生的范围半径 cm(x / y 水平,z 竖直)
    "P19": (0.0, 0.0, 0.0),     # PARTICLE_SYSTEM:共享流场振幅 cm/s、空间频率 1/cm、收拢(+)/ 扩散(−)
    "P20": (1.0, 0.0, 0.0),     # CARD_MELT:单片不透明度倍数、软边内收量(0 = 旧行为)
    "Intensity": 3.0,
}


def build_points_master(tools, mpc, blend="additive", ax=False, custom=None):
    _wpo_code, _pix_code = (AX.points_hlsl_ax(POINTS_WPO_HLSL, POINTS_PIX_HLSL) if ax else (POINTS_WPO_HLSL, AX.points_pix_rgba(POINTS_PIX_HLSL)))   # AGENT_EXT:卡片补齐版;ASSET_SLOT:彩色图集通道
    if custom is not None:                                                 # CUSTOM_CARD:卡片的自定义材质只换像素输出
        _pix_code = AX.card_custom_pix(_pix_code, custom)
    name = ("M_VFX_PointsCM_" if custom is not None else "M_VFX_PointsAX_" if ax else "M_VFX_Points_") + ("alpha_" if blend == "alpha" else "") + hashlib.md5((_wpo_code + _pix_code).encode("utf-8")).hexdigest()[:8] + ("_df2" if AX.AGENT3 else "")   # 母材质名带着色器哈希:改 HLSL 自动重建,旧名留给旧资产;agent3 软粒子版另起名
    path = f"{MAT_DIR}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        return unreal.EditorAssetLibrary.load_asset(path)
    mat = tools.create_asset(name, MAT_DIR, unreal.Material, unreal.MaterialFactoryNew())
    mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT if blend == "alpha" else unreal.BlendMode.BLEND_ADDITIVE)
    mat.set_editor_property("two_sided", True)
    mel = unreal.MaterialEditingLibrary

    uv0 = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -1400, -300)
    wpos = mel.create_material_expression(mat, unreal.MaterialExpressionWorldPosition, -1400, -100)
    wpos.set_editor_property("world_position_shader_offset",
                             unreal.WorldPositionIncludedOffsets.WPT_EXCLUDE_ALL_SHADER_OFFSETS)
    lut = mel.create_material_expression(mat, unreal.MaterialExpressionTextureObjectParameter, -1400, 0)
    lut.set_editor_property("parameter_name", "LUTTex")
    lut.set_editor_property("texture", default_texture(tools, "LUTTex", LUT_DIR, "lut_fire.png", "T_tb_lut_default"))
    stex = mel.create_material_expression(mat, unreal.MaterialExpressionTextureObjectParameter, -1400, -200)   # FLIPBOOK_PATCH
    stex.set_editor_property("parameter_name", "StructTex")
    stex.set_editor_property("texture", default_texture(tools, "StructTex", NOISE_DIR, "ink_shape.png", "T_tb_struct_default"))
    usetex = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -1400, 820)
    usetex.set_editor_property("parameter_name", "UseTex")
    usetex.set_editor_property("default_value", 0.0)
    vecs = {}
    for i, nm in enumerate(["P4", "P5", "P6", "P7", "P8", "GatherFrom", "P9", "P10", "P11", "P12", "P13", "OrbitCenter", "P14", "P15", "P16", "P17", "P18", "P19", "P20"]
                           + (AX.AX_PIX_INPUTS + AX.AX_WPO_INPUTS if ax else [])):   # CARD_MOTION_V2 / CURVE_V2 / FACING_V2 / PARTICLE_LOOK / PARTICLE_SYSTEM / AGENT_EXT
        e = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -1400, 120 + i * 110)
        e.set_editor_property("parameter_name", nm)
        v = POINTS_DEFAULTS.get(nm, (0.0, 0.0, 0.0))
        e.set_editor_property("default_value", unreal.LinearColor(v[0], v[1], v[2], 1.0))
        vecs[nm] = e
    clock = mel.create_material_expression(mat, unreal.MaterialExpressionCollectionParameter, -1400, 600)
    clock.set_editor_property("collection", mpc)
    clock.set_editor_property("parameter_name", "TreeTime")

    def custom(code, inputs, out_type, x, y):
        c = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, x, y)
        c.set_editor_property("code", code)
        c.set_editor_property("output_type", out_type)
        ins = []
        for n in inputs:
            ci = unreal.CustomInput()
            ci.set_editor_property("input_name", n)
            ins.append(ci)
        c.set_editor_property("inputs", ins)
        return c

    scat = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -1400, 720)
    scat.set_editor_property("parameter_name", "Scatter")      # 0 = gather(默认),1 = scatter(由形散开)
    scat.set_editor_property("default_value", 0.0)
    _wn = ["P4", "P5", "P7", "GatherFrom", "P9", "P10", "P11", "P12", "P13", "OrbitCenter", "P15", "P16", "P17", "P18", "P19"] + (AX.AX_WPO_INPUTS if ax else [])
    wpo = custom(_wpo_code, ["UV0", "WorldPos"] + _wn + ["TreeTime", "Scatter"],
                 unreal.CustomMaterialOutputType.CMOT_FLOAT3, -800, 400)
    for e, n in zip([uv0, wpos] + [vecs[k] for k in _wn] + [clock, scat],
                    ["UV0", "WorldPos"] + _wn + ["TreeTime", "Scatter"]):
        if not mel.connect_material_expressions(e, "", wpo, n):
            raise RuntimeError(f"points WPO input {n} failed")
    mel.connect_material_property(wpo, "", unreal.MaterialProperty.MP_WORLD_POSITION_OFFSET)

    _pn = ["UV0", "WorldPos", "LUTTex", "P4", "P6", "P7", "TreeTime", "Scatter", "StructTex", "P8", "UseTex", "P14", "P16", "P20"] + (AX.AX_PIX_INPUTS if ax else [])
    pix = custom(_pix_code, _pn,                    # FLIPBOOK_PATCH / CURVE_V2 / PARTICLE_LOOK / AGENT_EXT
                 unreal.CustomMaterialOutputType.CMOT_FLOAT4, -800, 0)
    for e, n in zip([uv0, wpos, lut, vecs["P4"], vecs["P6"], vecs["P7"], clock, scat, stex, vecs["P8"], usetex, vecs["P14"], vecs["P16"], vecs["P20"]]
                    + ([vecs[k] for k in AX.AX_PIX_INPUTS] if ax else []), _pn):
        if not mel.connect_material_expressions(e, "", pix, n):
            raise RuntimeError(f"points PIX input {n} failed")
    rgb = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -500, -40)
    rgb.set_editor_property("r", True); rgb.set_editor_property("g", True)
    rgb.set_editor_property("b", True); rgb.set_editor_property("a", False)
    mel.connect_material_expressions(pix, "", rgb, "")
    inten = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -500, 60)
    inten.set_editor_property("parameter_name", "Intensity")
    inten.set_editor_property("default_value", POINTS_DEFAULTS["Intensity"])
    m1 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -300, 0)
    mel.connect_material_expressions(rgb, "", m1, "A")
    mel.connect_material_expressions(inten, "", m1, "B")
    mel.connect_material_property(m1, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    am = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -500, 200)
    am.set_editor_property("r", False); am.set_editor_property("g", False)
    am.set_editor_property("b", False); am.set_editor_property("a", True)
    mel.connect_material_expressions(pix, "", am, "")
    if AX.AGENT3:                                                            # agent3:卡片软粒子(深度淡化),落地的火星 / 烟不再切出硬边
        df = _depth_fade(mel, mat, am, -300, 260)
        mel.connect_material_property(df, "", unreal.MaterialProperty.MP_OPACITY)
    else:
        mel.connect_material_property(am, "", unreal.MaterialProperty.MP_OPACITY)
    mel.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset(path)
    log(f"建点云母材质 {path}")
    return mat


# EXEC_V2 开关:开 = 树里写了但旧执行器静默忽略的字段一律生效 —— 卡片吃运动块、卡片 alpha 走半透明母材质、
# single_placement 网格的 scale_xyz(相对拉伸)。关 = 与旧版逐像素一致。受影响的 d0/D1 树开了之后必须重渲(清单见 docs)。
EXEC_V2 = os.environ.get("VFX_EXEC_V2", os.environ.get("VFX_CARD_V2", "0")) == "1"
CARD_V2 = EXEC_V2
ALPHA_CARD_LIFT = float(os.environ.get("VFX_ALPHA_CARD_LIFT", "4.0"))   # 看帧:4 倍最接近旧观感且保留遮挡
CARD_ENV_END = os.environ.get("VFX_CARD_ENV_END", "0") == "1"      # 开 = 卡片在包络结束后淡出
FRESNEL_MASK = os.environ.get("VFX_FRESNEL_MASK", "0") == "1"      # fresnel / wetness 边光乘遮罩 alpha(圆盘 / 平面加边光露方板 14–33%)
CURVE_MODES = {"ease_out": 0, "constant": 1, "linear_up": 2, "linear_down": 3, "ease_in": 4, "pulse": 5, "flicker": 6}


def _pcache_env_vecs(element):
    """agent2:point_cache_form 卡片的 P14(包络):曲线没写(ease_out=0 不加包络)时按 constant 开窗。"""
    vecs, _ = card_v2_params(element, [0.0, 0.0, 0.0])
    cm, tot, _e = vecs["P14"]
    return {"P14": (cm if cm else 1.0, tot, 1.0)}


def card_v2_params(element, center_unity):
    """CARD_MOTION_V2:运动块 → 卡片母材质 P9..P13 / OrbitCenter(UE cm)。语义对齐网格路径(tree_compile_b 运动关键帧):
    velocity_direction{wind,side,radial,direction+speed}(up/down 仍走原 rise)、force.gravity、drag、orbit{center,period,clockwise}、
    transform_curve{spin(转/3 s),pulse,grow{from,to,duration,delay}}、tumble{rate}。返回 (vecs, 用到的块名集合)。"""
    mot = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", []) or []}
    U = lambda x, y, z, k=100.0: tcp.unity_to_ue_cm((float(x), float(y), float(z)), k)
    used = set()
    vel = [0.0, 0.0, 0.0]; side = radial = 0.0
    vd = mot.get("velocity_direction")
    if vd is not None:
        d = vd.get("direction"); sp = float(vd.get("speed", 1.0))
        if isinstance(d, list) and len(d) == 3:
            vel = [vel[i] + float(d[i]) * sp for i in range(3)]
        vel[0] += float(vd.get("wind", 0.0))
        side = float(vd.get("side", 0.0)); radial = float(vd.get("radial", 0.0))
        if any(vel) or side or radial:
            used.add("velocity_direction")
    v_ue = U(*vel)
    grav = float(mot.get("force", {}).get("gravity", 0.0)) * 100.0 if "force" in mot else 0.0
    drag = float(mot.get("drag", {}).get("strength", 0.0)) if "drag" in mot else 0.0
    orb_w = 0.0; ctr = center_unity
    if "orbit" in mot:
        o = mot["orbit"]; ctr = o.get("center", center_unity)
        orb_w = 2.0 * math.pi / max(float(o.get("period", 1.5)), 0.05) * (-1.0 if o.get("clockwise") else 1.0)
    tc = mot.get("transform_curve", {})
    orb_w += float(tc.get("spin", 0.0)) * 2.0 * math.pi / 3.0
    pulse = float(tc.get("pulse", 0.0))
    gr = tc.get("grow") or {}
    tum = float(mot.get("tumble", {}).get("rate", 0.0)) * 2.0 * math.pi if "tumble" in mot else 0.0
    for k, on in (("force", grav), ("drag", drag), ("orbit", "orbit" in mot), ("transform_curve", orb_w or pulse or gr), ("tumble", tum)):
        if on:
            used.add(k)
    c_ue = U(*ctr)
    env_ = (element.get("phase") or {}).get("envelope") or {}
    tot_ = sum(float(env_.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation")) or 3.0
    curve_ = CURVE_MODES.get(str(env_.get("curve", "")), 0)
    if curve_:
        used.add("phase.curve")
    facing_ = str(((element.get("carriers") or [{}])[0].get("bindings") or {}).get("facing") or "")
    face_mode = 1.0 if facing_ == "velocity_aligned" else 0.0
    if facing_:
        used.add("facing:" + facing_ if facing_ in ("velocity_aligned", "camera_plane", "camera_position") else "facing_ignored:" + facing_)
    vecs = {"P14": (float(curve_), tot_, 1.0 if CARD_ENV_END else 0.0), "P15": (face_mode, 2.0, 0.0),
            "P9": (v_ue.x, v_ue.y, v_ue.z), "P10": (grav, drag, orb_w), "P11": (tum, pulse, float(gr.get("from", 1.0)) if gr else 1.0),
            "P12": (radial * 100.0, float(gr.get("duration", 1.5)) if gr else 0.0, side * 100.0),
            "P13": (float(gr.get("delay", 0.0)) if gr else 0.0, float(gr.get("to", 1.0)) if gr else 1.0,
                    1.0 if element.get("_orbit_trail") else 0.0),
            "OrbitCenter": (c_ue.x, c_ue.y, c_ue.z)}
    return vecs, used


_TEX_EDGE = None
# PARTICLE_LOOK 开关:烟 / 火 / 爆炸这类基础粒子的外观向引擎自带系统靠拢。
# 开 = 贴图是烟 / 火 / 爆炸类的卡片粒子按官方做法渲:逐片随机朝向、大小随机、寿命内变大、静止的也走寿命淡入淡出,
# 并按贴图内容占比放大卡片(size = 看得见的大小)。关 = 与旧版逐像素一致。
PARTICLE_LOOK = os.environ.get("VFX_PARTICLE_LOOK", "0") == "1"
#            随机朝向  大小随机  寿命起  寿命止  慢转
LOOK_PROFILE = {"smoke": (1.00, 0.15, 0.70, 1.25, 0.20),       # 片与片要粘住:大小随机 / 寿命变大都收小
                "fire": (0.06, 0.12, 0.85, 1.00, 0.00),       # 火苗贴图是竖着的,只给小幅摆角
                "explosion": (1.00, 0.15, 0.70, 1.30, 0.10)}
#            流场振幅 cm/s  空间频率 1/cm  收拢(+)/扩散(−)
FLOW_PROFILE = {"smoke": (7.0, 0.010, -0.35), "fire": (4.0, 0.02, 0.55), "explosion": (6.0, 0.01, -0.25)}   # 流场只留一起轻晃,扩散收小
# CARD_MELT(造型类的烟火仍走卡片;对照模板:模板每片很淡、互相盖住一大半、边缘很软)
CARD_MELT = os.environ.get("VFX_CARD_MELT", "0") == "1"
#            单片不透明度倍数  软边内收
MELT_PROFILE = {"smoke": (0.30, 0.20), "fire": (0.55, 0.14), "explosion": (0.40, 0.16)}
JITTER_TOPOS = ("sphere", "hemisphere", "cone", "cylinder", "arc_circle", "box", "single_placement", "torus")
LOOK_CLASS = {"smoke_wisp": "smoke", "smoke_puff": "smoke", "dust_cloud": "smoke", "ash": "smoke",
              "fire_flame": "fire", "explosion": "explosion"}
_TEX_CONTENT = None


def _tex_content(rel):
    """贴图内容放大倍数(data/kb/texture_content_scale.json,analysis/build_content_scale.py 出);表里没有按 1。"""
    global _TEX_CONTENT
    if _TEX_CONTENT is None:
        p = os.path.join(REPO_ROOT, "data", "kb", "texture_content_scale.json")
        _TEX_CONTENT = json.load(open(p, encoding="utf-8")).get("scale", {}) if os.path.exists(p) else {}
    return float(_TEX_CONTENT.get(str(rel or "").replace(chr(92), "/"), 1.0))


def _spawn_jitter(topo_t, tp):
    """PARTICLE_SYSTEM:每轮重新出生的范围(UE cm,x / y 水平、z 竖直)。只给体积类出生形状;线 / 样条 / 点云 / 关系出生不抖,保形。"""
    if topo_t not in JITTER_TOPOS:
        return (0.0, 0.0, 0.0)
    r = float(tp.get("radius", 0.3) or 0.3) * 100.0
    if topo_t == "box":
        sz = tp.get("size") or [0.5, 0.2, 0.5]
        return (float(sz[0]) * 50.0, float(sz[2]) * 50.0, float(sz[1]) * 50.0)
    if topo_t == "single_placement":
        return (8.0, 8.0, 5.0)
    if topo_t == "arc_circle":
        return (r * 0.12, r * 0.12, 5.0)        # 环形:只在环带上抖,不填成圆盘
    h = float(tp.get("height", 0.1) or 0.1) * 50.0
    return (r * 0.3, r * 0.3, max(h * 0.6, 4.0))


# ---- NIAGARA_CARRIER(烟 / 火 / 爆炸直接用模板库的 Niagara 系统)----
# 树和 schema 不动:认出是烟 / 火 / 爆炸的卡片粒子部件,不再生成点云卡片,改放一个官方模板系统的副本。
# 开关 VFX_NIAGARA=1(需同时 VFX_PARTICLE_LOOK=1);关 = 旧路径逐像素不变。模板事实表 data/kb/niagara_bank_probe.json。
NIAGARA_CARRIER = os.environ.get("VFX_NIAGARA", "0") == "1"
NIAGARA_SCALE = float(os.environ.get("VFX_NIAGARA_SCALE", "1.0"))          # 标定用:整体再乘一个系数
NIAGARA_TEMPLATES = {
    # 标准件标定:native_m / native_h_m = scale=1 时的可见宽 / 高(m);User 参数原值见 data/kb/niagara_user_defaults.json(T3D 量出)
    "fire": {"sys": "/Game/NiagaraExamples/FX_Misc/NS_Fire", "native_m": 0.65, "native_h_m": 0.46, "warmup": 1.0,
             "floats": {"Smoke Spawn Scale": 0.0, "Base Light Intentsity": 0.0},
             "life_param": "Lifetime Scale", "rate_param": ("Spawn Rate", 500.0), "ref_count": 40.0,
             "color_param": "Flame Color", "color_mode": "hdr",
             "shape_emitters": ["FlamesAndEmbers", "FlamesOnly", "Lights", "Smoke"], "flame_param": "Flame Scale"},
    # 烟:四个变体比过。NS_Smoke_Plume 是给十几米的大烟柱做的,缩小后要么一团雾要么一串散开的小烟团;
    # NS_Chimney_Smoke(小一号)缩到人的尺度仍是连成一股的烟,选它。单片大小跟树的 size 走(模板原值 30 cm)。
    "smoke": {"sys": "/Game/NiagaraExamples/FX_Smoke/NS_Chimney_Smoke", "native_m": 1.0, "warmup": 4.0, "floats": {},
              "rate_param": ("SpawnRate", 5.0), "ref_count": 60.0, "color_param": "Smoke Color", "color_mode": "albedo",
              "sprite_param": ("Sprite Size", 100.0), "life_script": ("InitializeParticle.Lifetime", 3.0),
              "shape_emitters": ["ChimneySmoke"]},
    "explosion": {"sys": "/Game/NiagaraExamples/FX_Explosions/NS_Explosion_Small", "native_m": 4.0, "warmup": 0.0, "floats": {},
                  "color_param": "Smoke Color", "color_mode": "tint"},
    # 火星(选择式):只有卡片 params.niagara_variant 写了火星变体名才换,没写的火星卡照旧走卡片。
    # 画廊 data/gt/dsyn/probe_spark_1008:这几个系统不随 actor 缩放,大小靠 User.Size / Speed / Lifetime(spark_map);
    # Spark Color Gain 乘在原橙色上,非暖色写进去会发绿 → 不写颜色,采样器只把暖色火星卡分到 spray / burst(树颜色同时归到橙色)。
    "spark": {"sys": "/Game/NiagaraExamples/FX_Sparks/NS_Spark_Continuous", "native_m": 1.0, "warmup": 0.5, "floats": {},
              "spark_map": True, "rate_param": ("Spark Spawn Rate", 200.0), "ref_count": 40.0},
}
# NIAGARA_VARIANT:同一类烟火以前只有一个模板(火 = NS_Fire、烟 = NS_Chimney_Smoke、爆炸 = NS_Explosion_Small),
# 只差颜色和大小。树在 carrier.params.niagara_variant 里写闭词表的变体名就换系统;不写 = 原模板(老树渲染不变)。
# 变体条目只覆盖 sys(以及标定后的 native_m 等);用户参数按原类别的名字写,变体系统里没有的参数写不进去(info 里记 False,不报错)。
NIAGARA_VARIANTS = {
    # 逐个渲染比较后筛过,只收画面上分得开、大小可控的:
    #   不收:SwapFX 的 15 个火焰风格版(与 NS_Fire 看不出差别)、4 个"火 + 烟"版(放到篝火上烟出不来)、footstep / roil(不出东西)、
    #         v5 两个(露方块)、t1c_explosion_v5(像一团面条)、Plume(太淡)、Explosion / _Medium / Dirt_Explosion(粒子大小不随缩放,撑满画面)。
    # native_m 按画廊里相对默认模板的可见尺寸换算;color_param 覆盖的是"这个系统认哪个颜色参数"。
    "fire": {
        "smoky": {"floats": {"Smoke Spawn Scale": 1.0, "Base Light Intentsity": 0.0}},     # 火上冒烟(NS_Fire 自带的烟打开)
    },
    "smoke": {
        "billow": {"sys": "/Game/VFXGenEngine/SwapFX/NS_t1c_smoke_gt", "native_m": 1.7},                    # 白灰色、丝缕状上升的烟柱
        "dark": {"sys": "/Game/VFXGenEngine/SwapFX/NS_t1c_smoke_v5", "native_m": 1.45},                     # 深色乱烟柱
        "ground_dust": {"sys": "/Game/VFXGenEngine/SwapFX/NS_RC_smokevortex", "native_m": 2.0},             # 贴地铺开的扬尘层
    },
    "explosion": {
        "dirt_small": {"sys": "/Game/NiagaraExamples/FX_Explosions/NS_Dirt_Explosion_Small", "native_m": 4.7, "color_param": "Dust Color"},   # 土色扬尘,没有明火
        "dirt_medium": {"sys": "/Game/NiagaraExamples/FX_Explosions/NS_Dirt_Explosion_Medium", "native_m": 5.9, "color_param": "Dust Color"}, # 大尘爆 + 地面焦坑
        "fiery": {"sys": "/Game/VFXGenEngine/SwapFX/NS_t1c_explosion_gt", "native_m": 3.4},                   # 满团火点 + 黑烟
    },
    "spark": {    # 逐个渲染比较后筛过;不收:烟花(整片从天上落)、金属冲击(看不见)
        "spray": {},                                                                                           # 持续往上喷的橙色火星 + 淡烟
        "burst": {"sys": "/Game/NiagaraExamples/FX_Sparks/NS_Spark_Burst", "warmup": 0.0, "rate_param": None}, # 一次性迸开的橙色火星
        "impact_violet": {"sys": "/Game/NiagaraExamples/FX_Sparks/NS_Spark_Impact_Looping", "rate_param": None},  # 循环冲击:紫色火星 + 尘团(颜色改不动)
    },
}


def niagara_template(cls, variant=None, eid="?"):
    """类别默认模板 + 变体覆盖。未知变体名记降级、退回默认模板。"""
    if variant and str(variant).startswith("sys:") and os.environ.get("VFX_NIAGARA_GALLERY") == "1":
        # 官方系统画廊:任意系统按原尺寸放(native_m = 1 → 卡片 size 1 = actor 缩放 1),不写用户参数、不预热;生产渲染不开这个开关
        # 写法 "sys:<路径>|Size=2|Speed=2|color=Spark Color Gain":浮点用户参数直接写;color= 指定树颜色写进哪个颜色参数(按火的 hdr 归一)
        _parts = str(variant)[4:].split("|")
        _g = {"sys": _parts[0], "native_m": 1.0, "floats": {}, "variant": str(variant),
              "warmup": float(os.environ.get("VFX_NIAGARA_GALLERY_WARMUP", "0") or 0)}
        for _kv in _parts[1:]:
            _k, _, _v = _kv.partition("=")
            if _k == "color":
                _g.update({"color_param": _v, "color_mode": "hdr"})
            else:
                _g["floats"][_k] = float(_v)
        return _g
    t = dict(NIAGARA_TEMPLATES[cls])
    if variant:
        v = NIAGARA_VARIANTS.get(cls, {}).get(str(variant))
        if v is None:
            degrade(eid, f"niagara_variant={variant} 不在 {cls} 的变体表里,用默认模板")
        else:
            t.update(v); t["variant"] = str(variant)
    return t


# 出生形状由树定:紧凑的源(锥 / 柱 / 单点,或范围不比单片大多少的球)放一个实例;环 / 线 / 盒 / 大球沿树的出生形状撒多个小实例。
NIAGARA_TOPOS = ("cone", "cylinder", "sphere", "hemisphere", "single_placement", "arc_circle", "torus", "box", "line")
NIAGARA_MAX_INST = 16          # 多实例拼形状的分支已不再进入(见分派处的 niagara_skip),代码留着备查
# 插件 SetNiagaraShapeLocation:环 / 圆柱 / 盒 / 大球 的烟火改成"一个系统、按树的形状出生"(外圈是紧密的一个整体、中间空)
NIAGARA_SHAPE_TOPOS = ("arc_circle", "torus", "cylinder", "box", "sphere", "hemisphere")
NIAGARA_SHAPE = os.environ.get("VFX_NIAGARA_SHAPE", "0") == "1"   # 默认关,造型类仍走卡片
NIAGARA_SHAPED_MOTION = {"orbit", "vortex", "swirl", "spiral", "gather", "attract", "follow_path", "transform_curve"}


def _niagara_user(system, name, value):
    B = unreal.WorldFlexVFXBinderLibrary
    is_col = isinstance(value, unreal.LinearColor)
    fn = B.set_niagara_user_color_default if is_col else B.set_niagara_user_float_default
    v = value if is_col else float(value)
    return bool(fn(system, name, v) or fn(system, "User." + name, v))


def make_niagara_system(eid, cls, effect_dir, scale, height_m=None, color=None, count=None, lifetime=None, n_inst=1, size_m=None,
                        shape=None, rate_mul=1.0, variant=None, spark_reach_m=None):
    """复制模板系统 → 按树写用户参数(颜色 / 数量 / 寿命)/ 预热 → 编译保存。返回 (system, info)。"""
    t = niagara_template(cls, variant, eid)              # NIAGARA_VARIANT
    _exp = os.environ.get("VFX_NIAGARA_SMOKE", "") if cls == "smoke" else ""        # 标定用:"chimney|plume:native_m:sprite_cm:life_ref"
    if _exp:
        _e = _exp.split(":")
        if _e[0] == "chimney":
            t.update({"sys": "/Game/NiagaraExamples/FX_Smoke/NS_Chimney_Smoke", "rate_param": ("SpawnRate", 5.0),
                      "life_script": ("InitializeParticle.Lifetime", 6.5)})
        if len(_e) > 2 and float(_e[2]) > 0:
            t["floats"] = dict(t["floats"], **{"Sprite Size": float(_e[2])})
        if len(_e) > 3 and float(_e[3]) > 0:
            t["life_script"] = (t["life_script"][0], float(_e[3]))
    dst = f"{effect_dir}/NS_{eid}"
    replace_asset(dst)
    if not unreal.EditorAssetLibrary.duplicate_asset(t["sys"], dst):
        raise RuntimeError(f"Niagara 模板复制失败: {t['sys']} -> {dst}")
    system = unreal.EditorAssetLibrary.load_asset(dst)
    B = unreal.WorldFlexVFXBinderLibrary
    applied = {}
    for k, v in t["floats"].items():
        applied[k] = _niagara_user(system, k, v)
    if t.get("spark_map"):                                     # 火星:画廊里 Size=1 / Speed=1 约 0.6 m 的一团、Size=2 / Speed=2 / Lifetime=1.6 约 2.5 m
        # 下限:真树探针里 2 cm 的火星映射成 Size 0.8 / Speed 0.7,一次性迸射几乎看不见 → 保底 1.5 / 1.3 / 0.8
        _sm = (("Size", max(1.5, min(float(size_m or 0.03) / 0.03, 2.5))),            # 树的单粒大小(中位 3 cm)
               ("Speed", max(1.3, min(float(spark_reach_m or 0.6) / 0.6, 2.5))),     # 树里火星飞出的距离(m)
               ("Lifetime", max(0.8, min(float(lifetime or 0.7), 1.6))))
        for k, v in _sm:
            applied[k] = _niagara_user(system, k, v) and round(v, 3)
    if t.get("life_param") and height_m:                       # 火:高度靠寿命倍数拉(粒子活得久就窜得高),宽度靠缩放
        k = max(0.6, min(height_m / (t["native_h_m"] * scale), 3.0))
        applied[t["life_param"]] = _niagara_user(system, t["life_param"], k) and round(k, 3)
    if t.get("rate_param") and count:                          # 数量:树的在场粒子数相对标准件的倍数;多实例时摊到每个实例
        k = max(0.35, min(float(count) / t["ref_count"], 3.0)) / max(1.0, n_inst ** 0.5) * rate_mul
        applied[t["rate_param"][0]] = _niagara_user(system, t["rate_param"][0], t["rate_param"][1] * k) and round(t["rate_param"][1] * k, 2)
    if t.get("sprite_param") and size_m and "Sprite Size" not in t["floats"]:
        v = t["sprite_param"][1] * float(size_m) * min(1.0, 1.0 / max(scale, 0.05))   # 真实树:大片 × 小缩放会炸成一整团,精灵只缩不放(待标定)
        applied[t["sprite_param"][0]] = _niagara_user(system, t["sprite_param"][0], v) and round(v, 1)
    if t.get("life_script") and lifetime:
        f = max(0.12, min(float(lifetime) / t["life_script"][1], 1.5))
        applied["script:" + t["life_script"][0]] = [int(B.scale_niagara_script_float_param(system, t["life_script"][0], f)), round(f, 3)]
    if t.get("color_param") and color:
        r, g, b = ((c / 255.0) ** 2.2 for c in _hex_rgb(color))
        if t["color_mode"] == "hdr":                           # 火:模板原色 (1, 0.32, 0.02) 是亮度归一的色相,树的颜色也归一到最亮通道 = 1
            m = max(r, g, b, 1e-3); lc = unreal.LinearColor(r / m, g / m, b / m, 1.0)
        elif t["color_mode"] == "tint":                        # 爆炸:往树的颜色偏一半,不把烟染成纯色
            lc = unreal.LinearColor(0.5 + (r - 0.5) * 0.6, 0.5 + (g - 0.5) * 0.6, 0.5 + (b - 0.5) * 0.6, 0.7)
        else:
            lc = unreal.LinearColor(r, g, b, 1.0)
        applied[t["color_param"]] = _niagara_user(system, t["color_param"], lc)
    if shape:                                                  # (形状名, unreal.Vector cm)
        sh_ok = {}
        for em in t.get("shape_emitters", []):
            if cls == "fire":
                B.replace_niagara_mesh_location_with_shape(system, em)
            sh_ok[em] = bool(B.set_niagara_shape_location(system, em, shape[0], shape[1], False))
        applied["shape"] = {"shape": shape[0], "size_cm": [round(shape[1].x, 1), round(shape[1].y, 1), round(shape[1].z, 1)], "emitters": sh_ok}
        if t.get("flame_param") and size_m:
            fs = max(0.3, min(float(size_m) / 0.3, 2.0))
            applied[t["flame_param"]] = _niagara_user(system, t["flame_param"], fs) and round(fs, 3)
    if t["warmup"] > 0:
        system.set_editor_property("warmup_time", float(t["warmup"]))
    compiled = bool(B.compile_and_wait_niagara_system(system, True))
    unreal.EditorAssetLibrary.save_loaded_asset(system, False)
    return system, {"template": t["sys"], "system": dst, "class": cls, "actor_scale": round(scale, 4), "instances": n_inst,
                    "user_params": applied, "warmup_s": t["warmup"], "compiled": compiled}


def spawn_niagara_actor(system, loc, scale):
    actor = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.NiagaraActor, loc)
    actor.get_components_by_class(unreal.NiagaraComponent)[0].set_asset(system)
    actor.set_actor_scale3d(unreal.Vector(scale, scale, scale))
    return actor


def card_look(tex_ref):
    """卡片贴图引用 → 烟 / 火 / 爆炸的外观档;不是这三类或开关没开返回 None。"""
    if not PARTICLE_LOOK or not isinstance(tex_ref, str):
        return None
    m = re.match(r"^(?:bank|flip):([a-z_0-9]+)", tex_ref)
    cls = m.group(1) if m else os.path.basename(os.path.dirname(tex_ref.replace(chr(92), "/")))
    return LOOK_CLASS.get(cls)


def _tex_edge(rel):
    """TEXEDGE_PATCH:贴图外圈平均灰度(data/kb/texture_edge.json);表里没有的按 0(= 旧行为)。"""
    global _TEX_EDGE
    if _TEX_EDGE is None:
        p = os.path.join(REPO_ROOT, "data", "kb", "texture_edge.json")
        _TEX_EDGE = json.load(open(p, encoding="utf-8")).get("edge_mean", {}) if os.path.exists(p) else {}
    return float(_TEX_EDGE.get(str(rel or "").replace(chr(92), "/"), 0.0))


def make_points_mic(tools, master, name, effect_dir, lut_png, p4, p5, p6, gather_from_cm, intensity, p7=(0.0, 1.0, 0.0),
                    struct_png=None, p8=(0.0, 0.0, 0.0), extra_vecs=None, look=None, spawn_jit_cm=(0.0, 0.0, 0.0), moving=True):   # FLIPBOOK_PATCH:卡片贴图 / 图集;CARD_MOTION_V2:extra_vecs;PARTICLE_LOOK:look
    path = f"{effect_dir}/{name}"
    replace_asset(path)
    mic = tools.create_asset(name, effect_dir, unreal.MaterialInstanceConstant,
                             unreal.MaterialInstanceConstantFactoryNew())
    mic.set_editor_property("parent", master)
    mel = unreal.MaterialEditingLibrary
    tag = effect_dir.split("/")[-1]
    lut_src = lut_png if os.path.isabs(lut_png) else os.path.join(LUT_DIR, lut_png)
    lt = import_tex_cached(tools, lut_src, f"T_tb_{tag}_{name}_lut")
    if lt is None:
        raise RuntimeError(f"{name}: LUT import failed {lut_png}")
    mel.set_material_instance_texture_parameter_value(mic, "LUTTex", lt)
    for nm, v in (("P4", p4), ("P5", p5), ("P6", p6), ("P7", p7),
                  ("GatherFrom", (gather_from_cm.x, gather_from_cm.y, gather_from_cm.z))):
        mel.set_material_instance_vector_parameter_value(mic, nm, unreal.LinearColor(v[0], v[1], v[2], 1.0))
    mel.set_material_instance_scalar_parameter_value(mic, "Intensity", float(intensity))
    for nm, v in (extra_vecs or {}).items():                                   # CARD_MOTION_V2
        mel.set_material_instance_vector_parameter_value(mic, nm, unreal.LinearColor(float(v[0]), float(v[1]), float(v[2]), 1.0))
    # FLIPBOOK_PATCH:卡片贴图(bank:/flip:/裸名),UseTex=1 时形状取贴图
    st_rel = None
    _use = 0.0
    if struct_png:
        sp = resolve_texture_ref(struct_png, f"{tag}/{name}")
        st_src = sp if os.path.isabs(sp) else (os.path.join(REPO_ROOT, sp) if os.path.exists(os.path.join(REPO_ROOT, sp))
                                                else os.path.join(NOISE_DIR, sp))
        st = import_tex_cached(tools, st_src, f"T_tb_{tag}_{name}_st")
        if st is not None:
            mel.set_material_instance_texture_parameter_value(mic, "StructTex", st)
            st_rel = _rel(st_src)
            _use = 2.0 if (_tex_edge(st_rel) > 0.06 or os.environ.get("VFX_CARD_SHADE_ALL") == "1" or look in LOOK_PROFILE) else 1.0   # TEXEDGE_PATCH;PARTICLE_LOOK:随机旋转后方卡的边角会露出来,烟火一律乘圆形软边
            mel.set_material_instance_scalar_parameter_value(mic, "UseTex", _use)
        else:
            degrade(name, f"卡片贴图导入失败 {struct_png}")
    mel.set_material_instance_vector_parameter_value(mic, "P8", unreal.LinearColor(p8[0], p8[1], p8[2], 1.0))
    _look_rec = None
    if look in LOOK_PROFILE:                                                   # PARTICLE_LOOK
        _rr, _sj, _g0, _g1, _rate = LOOK_PROFILE[look]
        _cs = _tex_content(st_rel)
        mel.set_material_instance_vector_parameter_value(mic, "P16", unreal.LinearColor(_rr, _sj, _cs, 1.0))
        mel.set_material_instance_vector_parameter_value(mic, "P17", unreal.LinearColor(_g0, _g1, _rate, 1.0))
        if CARD_MELT:                                                          # CARD_MELT:向模板靠拢 —— 单片淡、软边宽
            _am, _es = MELT_PROFILE[look]
            mel.set_material_instance_vector_parameter_value(mic, "P20", unreal.LinearColor(_am, _es, 0.0, 1.0))
        _fa, _ff, _tp = FLOW_PROFILE[look] if moving else (0.0, 0.0, 0.0)   # 第七版:原地不动的雾 / 尘加流场会碎,只给会走的烟火
        mel.set_material_instance_vector_parameter_value(mic, "P18", unreal.LinearColor(*[float(v) for v in spawn_jit_cm], 1.0))
        mel.set_material_instance_vector_parameter_value(mic, "P19", unreal.LinearColor(_fa, _ff, _tp, 1.0))
        _look_rec = {"profile": look, "rot_random": _rr, "size_jitter": _sj, "life_scale": [_g0, _g1], "content_scale": _cs,
                     "spawn_jitter_cm": list(spawn_jit_cm), "flow": [_fa, _ff], "taper": _tp,
                     "card_melt": list(MELT_PROFILE[look]) if CARD_MELT else None}
    # p4 可带第 4 项 = Scatter 标志(1 = 由形散开);Custom 节点输入是 float3,不能走 P4.w,用显式标量参数
    mel.set_material_instance_scalar_parameter_value(mic, "Scatter", float(p4[3]) if len(p4) > 3 else 0.0)
    RESOLVED_MICS[name] = {   # RESOLVED_PATCH
        "particle_look": _look_rec,
        "master": master.get_name(), "blend_effective": ("unlit translucent (CARD_V2)" if "alpha_" in master.get_name() else "unlit additive (tree lighting/blend NOT applied on billboard cards)"),
        "lut": _rel(lut_src),
        "struct_tex": st_rel, "raw": {"P4": list(p4), "P5": list(p5), "P6": list(p6), "P7": list(p7), "P8": list(p8),
                "GatherFrom_ue_cm": [gather_from_cm.x, gather_from_cm.y, gather_from_cm.z],
                "Intensity": float(intensity), "Scatter": float(p4[3]) if len(p4) > 3 else 0.0, "UseTex": _use,
                "card_motion_v2": {k: list(v) for k, v in (extra_vecs or {}).items()}},
        "decoded": {"clock_start_s": p4[0], "gather_or_grow_dur_s": p4[1], "per_card_delay_spread_s": p4[2],
                    "card_size_cm": p5[0], "jitter_cm": p5[1], "settle": p5[2],
                    "fade_bottom_frac": p6[0], "zmin_cm": p6[1], "zrange_cm": p6[2],
                    "rise_cm_per_s": p7[0], "life_period_s": p7[1], "wander_cm": p7[2],
                    "emissive_multiplier": float(intensity),
                    "alpha_formula": "softdisc(r<0.30 full, 0 at 0.5) * ease * fadeBottom * life ; life = smoothstep(0,0.12,prog)*(1-smoothstep(0.55,1,prog)) when rising",
                    "color_formula": "LUT(prog along life if rising else height).rgb * (0.85+0.15*sin) * emissive_multiplier",
                    "size_formula": "card_size_cm * (0.35+0.65*ease) ; ease=1-(1-t)^3, t=(TreeTime-start-delay)/dur"}}
    unreal.EditorAssetLibrary.save_asset(path)
    return mic


# ---------------------------------------------------------------------------
# 六向光照烟卡片(six-way lightmap)。A 图 RGB = 右/左/上 三向光照响应、A = 不透明度;
# B 图 RGB = 下/前/后。卡片面朝相机,所以卡片空间 ≈ 视空间:x=ViewRight, y=ViewUp, z=朝相机。
# 光照 = Σ_lights color_i * (max(0,L.x)*A.r + max(0,-L.x)*A.g + max(0,L.y)*A.b
#                            + max(0,-L.y)*B.r + max(0,L.z)*B.g + max(0,-L.z)*B.b)
# 两盏灯:火盆(方向光,世界方向 TorchDirWS)与核心(点光,世界位置 CoreCenterWS,逐卡片算方向)。
# 卡片几何走点云网格(每卡一个退化四边形),WPO 里按相机展开到 Size,并做慢速翻滚(UV 旋转)。
# ---------------------------------------------------------------------------
SIXWAY_WPO_HLSL = r"""
float2 c = UV0 - 0.5;
float idx = frac(sin(dot(WorldPos * 0.01, float3(12.9898, 78.233, 37.719))) * 43758.5453);
float Start = P4.x; float Dur = max(P4.y, 1e-3);
float t = saturate((TreeTime - Start) / Dur);
float env = smoothstep(0.0, 0.15, t);
float Size = P5.x * (0.85 + 0.3 * idx) * env; float Drift = P5.y;
float3 jit = float3(sin(TreeTime * 0.7 + idx * 61.0), sin(TreeTime * 0.9 + idx * 37.0),
                    sin(TreeTime * 0.6 + idx * 17.0)) * Drift;
float3 right = ResolvedView.ViewRight; float3 up = ResolvedView.ViewUp;
return jit + (right * c.x + up * c.y) * Size;
"""

SIXWAY_PIX_HLSL = r"""
float idx = frac(sin(dot(WorldPos * 0.01, float3(12.9898, 78.233, 37.719))) * 43758.5453);
float Start = P4.x; float Dur = max(P4.y, 1e-3);
float t = saturate((TreeTime - Start) / Dur);
float env = smoothstep(0.0, 0.15, t) * (1.0 - smoothstep(0.85, 1.0, t) * P4.z);
// 翻滚:UV 绕中心慢转;翻页:按 fps 推进,逐卡片错相位
float ang = idx * 6.2831853 + TreeTime * P5.z * (idx - 0.5);
float2 uv = UV0 - 0.5;
float2 ruv = float2(uv.x * cos(ang) - uv.y * sin(ang), uv.x * sin(ang) + uv.y * cos(ang)) + 0.5;
float cols = P7.x; float rows = P7.y; float fps = P7.z;
float frames = cols * rows;
float f = floor(frac(TreeTime * fps / frames + idx) * frames);
float2 cell = float2(fmod(f, cols), floor(f / cols));
float2 auv = (saturate(ruv) + cell) / float2(cols, rows);
float4 A = Texture2DSample(TexA, TexASampler, auv);
float3 B = Texture2DSample(TexB, TexBSampler, auv).rgb;
// 卡片空间基
float3 R = ResolvedView.ViewRight; float3 U = ResolvedView.ViewUp; float3 F = -ResolvedView.ViewForward;
float3 Lt = normalize(TorchDirWS);
float3 lt = float3(dot(Lt, R), dot(Lt, U), dot(Lt, F));
float3 Lc = normalize(CoreCenterWS - WorldPos);
float3 lc = float3(dot(Lc, R), dot(Lc, U), dot(Lc, F));
float sixT = max(0,lt.x)*A.r + max(0,-lt.x)*A.g + max(0,lt.y)*A.b + max(0,-lt.y)*B.r + max(0,lt.z)*B.g + max(0,-lt.z)*B.b;
float sixC = max(0,lc.x)*A.r + max(0,-lc.x)*A.g + max(0,lc.y)*A.b + max(0,-lc.y)*B.r + max(0,lc.z)*B.g + max(0,-lc.z)*B.b;
float ambient = (A.r + A.g + A.b + B.r + B.g + B.b) / 6.0;
float dCore = length(CoreCenterWS - WorldPos);
float coreAtt = 1.0 / (1.0 + pow(dCore / max(P6.x, 1.0), 2.0));
float3 col = sixT * TorchColor + sixC * CoreColor * coreAtt + ambient * AmbientColor;
// 圆形软边遮罩,防止卡片方角
float disc = 1.0 - smoothstep(0.42, 0.5, length(UV0 - 0.5));
return float4(col, A.a * disc * env * P6.y);
"""

SIXWAY_DEFAULTS = {
    "P4": (0.0, 3.0, 0.0),        # Start, Dur, DissipateAtEnd(0/1)
    "P5": (120.0, 6.0, 0.35),     # Size cm, Drift cm, Tumble rad/s
    "P6": (220.0, 1.0, 0.0),      # CoreLightRadius cm, AlphaGain, -
    "P7": (8.0, 8.0, 18.0),       # cols, rows, fps
    "TorchDirWS": (0.15, 0.0, -1.0),   # 光来自下方(指向光源的方向 = 向下)
    "TorchColor": (2.4, 1.1, 0.35),
    "CoreCenterWS": (0.0, 0.0, 160.0),
    "CoreColor": (1.6, 2.6, 5.0),
    "AmbientColor": (0.10, 0.11, 0.14),
}


def build_sixway_master(tools, mpc, tex_a, tex_b):
    name = "M_VFX_SixWay"
    path = f"{MAT_DIR}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        return unreal.EditorAssetLibrary.load_asset(path)
    mat = tools.create_asset(name, MAT_DIR, unreal.Material, unreal.MaterialFactoryNew())
    mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    mat.set_editor_property("two_sided", True)
    mel = unreal.MaterialEditingLibrary
    uv0 = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -1500, -300)
    wpos = mel.create_material_expression(mat, unreal.MaterialExpressionWorldPosition, -1500, -180)
    wpos.set_editor_property("world_position_shader_offset",
                             unreal.WorldPositionIncludedOffsets.WPT_EXCLUDE_ALL_SHADER_OFFSETS)
    ta = mel.create_material_expression(mat, unreal.MaterialExpressionTextureObjectParameter, -1500, -60)
    ta.set_editor_property("parameter_name", "TexA"); ta.set_editor_property("texture", tex_a)
    tb = mel.create_material_expression(mat, unreal.MaterialExpressionTextureObjectParameter, -1500, 60)
    tb.set_editor_property("parameter_name", "TexB"); tb.set_editor_property("texture", tex_b)
    vecs = {}
    names = ["P4", "P5", "P6", "P7", "TorchDirWS", "TorchColor", "CoreCenterWS", "CoreColor", "AmbientColor"]
    for i, nm in enumerate(names):
        e = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -1500, 180 + i * 100)
        e.set_editor_property("parameter_name", nm)
        v = SIXWAY_DEFAULTS[nm]
        e.set_editor_property("default_value", unreal.LinearColor(v[0], v[1], v[2], 1.0))
        vecs[nm] = e
    clock = mel.create_material_expression(mat, unreal.MaterialExpressionCollectionParameter, -1500, 1120)
    clock.set_editor_property("collection", mpc)
    clock.set_editor_property("parameter_name", "TreeTime")

    def custom(code, inputs, out_type, x, y):
        c = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, x, y)
        c.set_editor_property("code", code); c.set_editor_property("output_type", out_type)
        ins = []
        for n in inputs:
            ci = unreal.CustomInput(); ci.set_editor_property("input_name", n); ins.append(ci)
        c.set_editor_property("inputs", ins)
        return c

    wpo_in = ["UV0", "WorldPos", "P4", "P5", "TreeTime"]
    wpo = custom(SIXWAY_WPO_HLSL, wpo_in, unreal.CustomMaterialOutputType.CMOT_FLOAT3, -900, 700)
    for e, n in zip([uv0, wpos, vecs["P4"], vecs["P5"], clock], wpo_in):
        if not mel.connect_material_expressions(e, "", wpo, n):
            raise RuntimeError(f"sixway WPO input {n} failed")
    mel.connect_material_property(wpo, "", unreal.MaterialProperty.MP_WORLD_POSITION_OFFSET)

    pix_in = ["UV0", "WorldPos", "TexA", "TexB", "P4", "P5", "P6", "P7", "TorchDirWS", "TorchColor",
              "CoreCenterWS", "CoreColor", "AmbientColor", "TreeTime"]
    pix = custom(SIXWAY_PIX_HLSL, pix_in, unreal.CustomMaterialOutputType.CMOT_FLOAT4, -900, 0)
    for e, n in zip([uv0, wpos, ta, tb, vecs["P4"], vecs["P5"], vecs["P6"], vecs["P7"], vecs["TorchDirWS"],
                     vecs["TorchColor"], vecs["CoreCenterWS"], vecs["CoreColor"], vecs["AmbientColor"], clock], pix_in):
        if not mel.connect_material_expressions(e, "", pix, n):
            raise RuntimeError(f"sixway PIX input {n} failed")
    rgb = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -500, -40)
    rgb.set_editor_property("r", True); rgb.set_editor_property("g", True)
    rgb.set_editor_property("b", True); rgb.set_editor_property("a", False)
    mel.connect_material_expressions(pix, "", rgb, "")
    mel.connect_material_property(rgb, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    am = mel.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -500, 200)
    am.set_editor_property("r", False); am.set_editor_property("g", False)
    am.set_editor_property("b", False); am.set_editor_property("a", True)
    mel.connect_material_expressions(pix, "", am, "")
    mel.connect_material_property(am, "", unreal.MaterialProperty.MP_OPACITY)
    mel.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset(path)
    log(f"建六向光照母材质 {path}")
    return mat


def import_linear_texture(tools, src, name):
    """六向光照响应图是线性数据,不是颜色:关 sRGB。"""
    t = import_tex(tools, src, name)
    if t is None:
        raise RuntimeError(f"six-way texture import failed: {src}")
    t.set_editor_property("srgb", False)
    unreal.EditorAssetLibrary.save_asset(t.get_path_name().split(".")[0])
    return t


# ---------------------------------------------------------------------------
# 树 → 材质实例参数
# ---------------------------------------------------------------------------
def technique_params(carrier, element_env, effect_dir, motion=None, prim="sphere"):
    """外观技法链 → M_VFX_Tree 参数。每条技法映射到具体标量,不映射的记 degraded。"""
    app = carrier.get("appearance", {})
    params = {k: list(v) if isinstance(v, tuple) else v for k, v in DEFAULTS.items()}
    p0, p1, p2, p3, p4, p5 = (list(DEFAULTS["P0"]), list(DEFAULTS["P1"]), list(DEFAULTS["P2"]),
                              list(DEFAULTS["P3"]), list(DEFAULTS["P4"]), list(DEFAULTS["P5"]))
    p6 = list(DEFAULTS["P6"])                       # FLIPBOOK_PATCH
    fb_fps = None
    _irid = False                                   # AGENT_EXT:iridescent
    # 默认:无技法时不滚动、不侵蚀
    p0[0] = p0[1] = 0.0
    p1[1] = 0.05
    if carrier.get("topology") == "mesh" and app.get("blend") in ("opaque", "masked"):
        p0, p1, p3 = (list(OPAQUE_DEFAULTS[k]) for k in ("P0", "P1", "P3"))
        params["SolidLit"] = float(app.get("lighting", "unlit") in
                                   ("lit", "smoke_lit", "six_way", "wet_lit", "subsurface"))
    struct_png, lut_png = "ink_shape.png", "lut_fire.png"
    unmapped = []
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
            if tp.get("texture"):                          # TRUTH2_PATCH:专用溶解噪声(bank:/flip:/裸名)
                params["NoisePng"] = tp["texture"]
        elif name == "distortion":
            p0[2] = float(tp.get("strength", 0.10))
        elif name == "polar_sweep":
            if tp.get("mode") == "off":
                p2[0] = 0.0
                p3[0] = 0.0      # 图案盘要平坦采样:V 向高度衰减会给盘一个对角渐变(太极实测)
            else:
                p2[0] = 1.0
                if AGENT_EXT:                                       # AGENT_EXT:写了 duration / rate = 按时间扫(扩展版母材质 P8)
                    _sw = AX.mesh_sweep_vec(tp, element_env)
                    if _sw:
                        params["P8"] = list(_sw)
                    if isinstance(tp.get("scroll"), list) and len(tp["scroll"]) == 2:
                        p0[0], p0[1] = float(tp["scroll"][0]), float(tp["scroll"][1])
                    if isinstance(tp.get("texture"), str) and struct_png == "ink_shape.png":
                        struct_png = tp["texture"]
        elif name == "posterize":
            p1[0] = float(tp.get("steps", 4))
        elif name == "color_ramp":
            lut_png = tp.get("lut", lut_png)
        elif name == "fresnel":
            params["FresnelExp"] = float(tp.get("power", 3.0))
            params["FresnelGain"] = float(tp.get("intensity", 1.0))
        elif name == "noise_mask":
            struct_png = tp.get("texture", struct_png)
            if "sphere_cutout_radius_m" in tp:
                radius=float(tp["sphere_cutout_radius_m"])
                softness=float(tp.get("sphere_cutout_softness_m",.08))
                center=tp.get("sphere_cutout_center_m")
                if radius<0 or softness<=0 or not isinstance(center,list) or len(center)!=3:
                    raise ValueError("Sphere cutout needs nonnegative radius, positive softness, and vec3 center")
                params["CutoutCenter"]=[-float(center[2])*100,float(center[0])*100,float(center[1])*100]
                params["CutoutRadius"]=radius*100;params["CutoutSoftness"]=softness*100
            if tp.get("as_color"):                       # TRUTH_PATCH:贴图当颜色(卡面 / 图片)
                params["TexColor"] = 1.0
                p3[0] = 0.0                              # 不做高度衰减
        elif name == "flicker":
            p5[2] = float(tp.get("rate", 10.0))
        elif name == "wetness":                     # WETNESS_PATCH:湿润高光 = 边缘菲涅尔亮边,越光滑边越窄;原来整条降级
            sm = float(tp.get("smoothness", 0.7))
            params["FresnelExp"] = 2.0 + 6.0 * max(0.0, min(1.0, sm))
            params["FresnelGain"] = max(float(params.get("FresnelGain", 0.0)), float(tp.get("rim", 0.35)))
        elif name == "flipbook":                    # FLIPBOOK_PATCH:layout 只作没图集时的兜底,图集网格以库为准
            lay = str(tp.get("layout", "8x8")).lower().split("x")
            if len(lay) == 2 and lay[0].isdigit() and lay[1].isdigit():
                p6[0], p6[1] = float(lay[0]), float(lay[1])
            fb_fps = float(tp.get("fps", 12.0))
            if AX.AGENT4 and tp.get("texture"):                 # flipbook 技法里直接写 texture(flip:/bank:)也当卡片形状
                struct_png = tp["texture"]
        elif name == "iridescent" and AGENT_EXT:    # AGENT_EXT:虹彩 = 彩虹色带 LUT + 边缘光(原执行器未映射)
            _irid = True
            params["FresnelExp"] = float(tp.get("power", 2.5))
            params["FresnelGain"] = max(float(params.get("FresnelGain", 0.0)), float(tp.get("intensity", 1.2)))
        else:
            unmapped.append(name)
    # 树里常给 color / color_to 双色而不是 LUT 文件:现场合成一条 LUT。
    # 黑 → color(外圈)→ color_to(核心),让 field 高处是核心色、低处渐暗
    colors = {}
    for tech in app.get("techniques", []) or []:
        tp = tech.get("params") or {}
        for k in ("color", "color_to"):
            if k in tp and k not in colors:
                colors[k] = tp[k]
    shared0 = app.get("params") or {}
    for k in ("color", "color_to"):
        if k in shared0 and k not in colors:
            colors[k] = shared0[k]
    if "color" in colors:
        c0 = _hex_rgb(colors["color"])
        c1 = _hex_rgb(colors.get("color_to", colors["color"]))
        lut_gen = os.path.join(REPO_ROOT, "data", "gt", "d0", "luts_gen",
                               f"lut_{effect_dir.split('/')[-1]}_{abs(hash((c0, c1))) % 10**6}.png")
        write_gradient_lut(lut_gen, (0, 0, 0), c1, c_mid=c0)
        lut_png = lut_gen
    shared = app.get("params") or {}
    if "intensity" in shared:
        params["Intensity"] = float(shared["intensity"]) * 4.0
    if "lut" in shared:
        lut_png = shared["lut"]
    if AGENT_EXT and _irid:                                                # AGENT_EXT:虹彩色带压过双色 LUT
        lut_png = AX.IRID_LUT
    if "structure" in shared:
        struct_png = shared["structure"]
    if "emissive" in app and isinstance(app["emissive"], dict):
        params["Intensity"] = float(app["emissive"].get("multiplier", 1.0)) * 4.0
    # 包络 → 时钟
    env = element_env or {}
    start = float(env.get("start", 0.0))
    total = sum(float(env.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation"))
    if total <= 0:
        total = N_FRAMES / FPS
    p4[0], p4[1] = start, total
    p5[0], p5[1] = total, float(env.get("dissipation", 0.0))
    # reveal_progress -> RevealMode(1 显现 / 2 消散 / 4 纸幕展开),包络时钟驱动侵蚀阈值扫过
    for m in motion or []:
        if m.get("technique") == "reveal_progress":
            mode = (m.get("params") or {}).get("mode", "appear")
            p4[2] = 5.0 if mode in ("burst", "decay", "fade") else \
                2.0 if mode in ("dissolve", "disappear", "vanish") else \
                4.0 if mode in ("unroll", "sheet", "sweep") else 1.0
            if p4[2] != 5.0:
                # reveal 只跨 appearance+climax(起势段),到位后保持;burst(5)例外:Dur = 整个包络,从头衰减
                rise = float(env.get("appearance", 0.0)) + float(env.get("climax", 0.0))
                if rise > 0:
                    p4[1] = rise
    # 平放的圆盘/环默认走极坐标,不然一张方图贴在地上没有环感
    has_polar = any(t.get("technique") == "polar_sweep"
                    for t in app.get("techniques", []) or [])
    if prim in FLAT_PRIMS and not has_polar:
        p2[0] = 1.0
    # FLIPBOOK_PATCH:flip: 引用 → 图集网格 + 一次播完标记;有 flipbook 技法但没 flip: 贴图 → 用树给的 layout
    if isinstance(struct_png, str) and struct_png.startswith("flip:"):
        _g = flip_grid(struct_png)
        if _g:
            p6[0], p6[1] = float(_g["cols"]), float(_g["rows"])
            fps_ = fb_fps if fb_fps is not None else float(_g.get("fps_default", 12.0))
            p6[2] = -abs(fps_) if _g.get("oneshot") else abs(fps_)
    elif fb_fps is not None and p6[0] > 0:
        p6[2] = fb_fps
    # MASK_V2:opaque/masked 网格显式写了贴图、又没写溶解时,按贴图亮度 0.25 裁出形状(以前阈值 0 → 整块方形实心)。
    # d0/D1 里有贴图的 opaque 元素全都写了溶解,不受影响;只作用于采样器新组合出的情况
    if EXEC_V2 and carrier.get("topology") == "mesh" and app.get("blend") in ("opaque", "masked"):
        _tn = {t.get("technique"): (t.get("params") or {}) for t in app.get("techniques", []) or []}
        if (_tn.get("noise_mask") or {}).get("texture") and "dissolve" not in _tn:
            p1[1] = 0.25
    # CURVE_V2:phase.envelope.curve → P7.x(EXEC_V2 才读;关时恒为 0 = 旧的 ease_out 包络)
    p7 = [float(CURVE_MODES.get(str((element_env or {}).get("curve", "ease_out")), 0)) if EXEC_V2 else 0.0, 0.0, 0.0]
    # DISC_EDGE:圆盘其实是方片。关了极坐标又用平铺噪声 / 照片类贴图(贴图外圈不为零)时,四角整块露出来成"地上方片";
    # 乘一圈圆形软边(P7.y = 1)。其余贴图自带圆形轮廓,不动
    _fill = isinstance(struct_png, str) and any(c in struct_png for c in ("noise_tile", "albedo_image"))
    if EXEC_V2 and prim in FLAT_PRIMS and p2[0] < 0.5:        # 采样器把各种贴图换到圆盘上,非铺满类也露方角 → 圆盘一律裁圆
        p7[1] = 1.0
    params.update({"P0": p0, "P1": p1, "P2": p2, "P3": p3, "P4": p4, "P5": p5, "P6": p6, "P7": p7})
    params.update(AX.mesh_tile_vecs(app))                                  # agent2:tile / offset / 显形反向 → P9 / P10
    return params, struct_png, lut_png, unmapped


def _hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def write_gradient_lut(path, c0, c1, c_mid=None):
    """写一条 256×1 RGB PNG(纯 python,不依赖 PIL)。c0 = LUT 左端(暗/外圈),c1 = 右端(核心)。"""
    import struct, zlib
    w, h = 256, 1
    row = bytearray([0])
    for i in range(w):
        t = i / (w - 1)
        if c_mid is not None:
            a, b, tt = (c0, c_mid, t * 2) if t < 0.5 else (c_mid, c1, (t - 0.5) * 2)
        else:
            a, b, tt = c0, c1, t
        row += bytes(int(a[k] + (b[k] - a[k]) * tt) for k in range(3))
    raw = bytes(row)
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    png = bytes.fromhex("89504e470d0a1a0a") + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)
    return path


def write_rainbow_lut(path):
    """七色彩虹 256x1(虹彩条带用):红橙黄绿青蓝紫再回红,首尾相接便于滚动。"""
    import colorsys, struct, zlib
    w = 256
    row = bytearray([0])
    for i in range(w):
        r, g, b = colorsys.hsv_to_rgb(i / w, 0.85, 1.0)
        row += bytes((int(r * 255), int(g * 255), int(b * 255)))
    raw = bytes(row)
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    png = bytes.fromhex("89504e470d0a1a0a") + chunk(b"IHDR", struct.pack(">IIBBBBB", w, 1, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)
    return path


# ---------------------------------------------------------------------------
# TEXBANK_PATCH:纹理库(封闭词表 bank:<类>)。见 analysis/build_texture_bank.py
# ---------------------------------------------------------------------------
BANK_MANIFEST = os.path.join(REPO_ROOT, "data", "kb", "texture_bank.json")
BANK_ROOT = os.path.join(REPO_ROOT, "data", "tex3b")
BANK_PICKS = {}          # 解析记录 -> compile_report
FLIP_MANIFEST = os.path.join(REPO_ROOT, "data", "kb", "flipbook_atlas_bank.json")   # FLIPBOOK_PATCH
_FLIP_CACHE = None


def _flip():
    global _FLIP_CACHE
    if _FLIP_CACHE is None:
        by = {}
        if os.path.exists(FLIP_MANIFEST):
            for e in json.load(open(FLIP_MANIFEST, encoding="utf-8"))["entries"]:
                by.setdefault(e["cls"], []).append(e)
        for v in by.values():
            v.sort(key=lambda x: int(x["id"].rsplit("_", 1)[1]))      # TRUTH_PATCH
        _FLIP_CACHE = by
    return _FLIP_CACHE


def flip_grid(ref):
    """flip:<cls>[{attrs}][#idx] → 库条目(cols/rows/oneshot/fps_default);找不到给 None。"""
    e = _flip_pick(ref)
    return None if e is None else {"cols": e["cols"], "rows": e["rows"], "oneshot": bool(e.get("oneshot")),
                                   "fps_default": e.get("fps_default", 12)}


def _flip_pick(ref, seed_key="_"):
    body = ref[5:]
    cls, _, idx_s = body.partition("#")
    cls = cls.strip(); attrs = {}
    if "{" in cls and cls.endswith("}"):
        cls, _, a = cls.partition("{"); cls = cls.strip()
        for kv in a[:-1].split(","):
            k, _, v = kv.partition(":")
            if k.strip() and v.strip():
                attrs[k.strip()] = v.strip()
    rows = _flip().get(cls) or []
    if not rows:
        return None
    pool = [r for r in rows if not r.get("pin_only")] or rows     # TRUTH_PATCH
    if attrs and not idx_s.strip().isdigit():
        pool = [r for r in pool if all((r.get("attrs") or {}).get(k) == v for k, v in attrs.items())] or pool
    if idx_s.strip().isdigit():
        return rows[int(idx_s) % len(rows)]
    h = hashlib.md5(f"{seed_key}|{cls}".encode("utf-8")).hexdigest()
    return pool[int(h, 16) % len(pool)]
_BANK_CACHE = None
# 库停用 / 类内无可用条目时的兜底(全部是既有的自产 pattern,保证永远渲得出来)
BANK_FALLBACK = {
    "ring_thin": "patterns/ring_thin.png", "magic_circle": "patterns/magic_circle.png",
    "rune_glyph": "patterns/hex_sigil.png", "swirl": "patterns/spiral.png",
    "radial_burst": "patterns/spokes.png", "smoke_wisp": "smoke_shape.png",
    "noise_tile": "patterns/aura.png", "streak_bar": "patterns/bar.png",
    "glow_point": "patterns/aura.png", "flare_star": "patterns/aura.png",
    "spark_splash": "patterns/dust_blob.png", "slash_arc": "patterns/ring_half.png",
    "pattern_deco": "patterns/grid.png", "object_shape": "patterns/leaf.png",
}


def _bank():
    global _BANK_CACHE
    if _BANK_CACHE is None:
        _BANK_CACHE = {}
        try:
            man = json.load(open(BANK_MANIFEST, encoding="utf-8"))
            only_pub = os.environ.get("VFX_TEX_BANK_LICENSE", "") == "public"
            for e in man.get("entries", []):
                if only_pub and e.get("license") not in ("self", "cc0"):
                    continue
                _BANK_CACHE.setdefault(e["cls"], []).append(e)
            for v in _BANK_CACHE.values():
                v.sort(key=lambda x: int(x["id"].rsplit("_", 1)[1]))      # TRUTH_PATCH:自然序,#idx == 编号
        except Exception as ex:
            unreal.log_warning(f"[texbank] 清单读取失败,全部走兜底: {ex}")
    return _BANK_CACHE


def resolve_flip_ref(ref, seed_key):
    """FLIPBOOK_PATCH:flip: 引用 → 图集文件(绝对路径);记 BANK_PICKS。找不到 → 退回 smoke_shape 并降级。"""
    e = _flip_pick(ref, seed_key)
    if e is None:
        degrade(seed_key, f"flipbook 库没有 {ref},退回 smoke_shape.png")
        return "smoke_shape.png"
    path = os.path.join(BANK_ROOT, e["file"])
    BANK_PICKS[seed_key] = {"ref": ref, "resolved": os.path.relpath(path, REPO_ROOT).replace("\\", "/"),
                           "id": e["id"], "license": e["license"], "attrs": e.get("attrs"),
                           "grid": f"{e['cols']}x{e['rows']}", "oneshot": bool(e.get("oneshot")), "kind": "flipbook"}
    return path


def resolve_texture_ref(ref, seed_key):
    """`bank:<类>[#序号]` -> 仓库相对路径;其它值原样返回(旧树不受任何影响)。"""
    if isinstance(ref, str) and ref.startswith("flip:"):        # FLIPBOOK_PATCH
        return resolve_flip_ref(ref, seed_key)
    if not isinstance(ref, str) or not ref.startswith("bank:"):
        return ref
    body = ref[5:]
    cls, _, idx_s = body.partition("#")
    cls = cls.strip()
    # RESOLVER_ATTRS:类名后可跟 {k:v,k:v} 属性过滤
    attrs = {}
    if "{" in cls and cls.endswith("}"):
        cls, _, a = cls.partition("{")
        cls = cls.strip()
        for kv in a[:-1].split(","):
            k, _, v = kv.partition(":")
            if k.strip() and v.strip():
                attrs[k.strip()] = v.strip()
    if os.environ.get("VFX_TEX_BANK", "1") == "0":
        fb = BANK_FALLBACK.get(cls, "smoke_shape.png")
        BANK_PICKS[seed_key] = {"ref": ref, "resolved": fb, "why": "bank disabled"}
        return fb
    rows = _bank().get(cls) or []
    if not rows:
        fb = BANK_FALLBACK.get(cls, "smoke_shape.png")
        BANK_PICKS[seed_key] = {"ref": ref, "resolved": fb, "why": "class empty"}
        degrade(seed_key, f"纹理库里没有类 {cls},退回 {fb}")
        return fb
    base = [r for r in rows if not r.get("pin_only")] or rows     # pin_only 档只能钉,不进哈希池
    pool = base
    if attrs and not idx_s.strip().isdigit():
        pool = [r for r in base if all((r.get("attrs") or {}).get(k) == v for k, v in attrs.items())]
        if not pool:
            pool = base                              # 属性组合在库里为空:退回整类,不降级
    if idx_s.strip().isdigit():
        k = int(idx_s) % len(rows)
        e = rows[k]
    else:
        h = hashlib.md5(f"{seed_key}|{cls}".encode("utf-8")).hexdigest()
        e = pool[int(h, 16) % len(pool)]
    rel = os.path.join("data", "tex3b", e["file"]).replace("\\", "/")
    BANK_PICKS[seed_key] = {"ref": ref, "resolved": rel, "id": e["id"], "license": e["license"],
                            "attrs": e.get("attrs"), "pool": len(pool), "as_color": bool(e.get("as_color"))}
    return rel


def make_mic(tools, master, name, params, struct_png, lut_png, effect_dir):
    path = f"{effect_dir}/{name}"
    replace_asset(path)
    mic = tools.create_asset(name, effect_dir, unreal.MaterialInstanceConstant,
                             unreal.MaterialInstanceConstantFactoryNew())
    mic.set_editor_property("parent", master)
    mel = unreal.MaterialEditingLibrary
    tag = effect_dir.split("/")[-1]
    struct_png = resolve_texture_ref(struct_png, f"{tag}/{name}")   # TEXBANK_PATCH
    # StructTex 路径解析:绝对路径 / 仓库相对(cc0 纹理库 data/engine/...)/ NOISE_DIR 内(默认与 patterns/)
    if os.path.isabs(struct_png):
        st_src = struct_png
    elif os.path.exists(os.path.join(REPO_ROOT, struct_png)):
        st_src = os.path.join(REPO_ROOT, struct_png)
    else:
        st_src = os.path.join(NOISE_DIR, struct_png)
    st = import_tex_cached(tools, st_src, f"T_tb_{tag}_{name}_st")
    lut_src = lut_png if os.path.isabs(lut_png) else os.path.join(LUT_DIR, lut_png)
    lt = import_tex_cached(tools, lut_src, f"T_tb_{tag}_{name}_lut")
    if st is None or lt is None:
        raise RuntimeError(f"{name}: 贴图导入失败 {struct_png} / {lut_png}")
    RESOLVED_MICS[name] = {"master": master.get_name(), "struct_tex": _rel(st_src), "lut": _rel(lut_src),   # RESOLVED_PATCH
                           "raw": {k: params.get(k) for k in ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7", "Intensity", "FresnelExp", "FresnelGain", "CapKill")},
                           "decoded": _decode_tree_params(params)}
    if "SolidLit" in params:
        mel.set_material_instance_scalar_parameter_value(mic, "SolidLit", params["SolidLit"])
        RESOLVED_MICS[name]["raw"]["SolidLit"] = params["SolidLit"]
        RESOLVED_MICS[name]["decoded"].update({
            "blend_effective": "masked", "opacity_mask_clip_value": 0.5,
            "alpha_formula": "step(erosion, field)*(1-step(1,erosion))*alpha_gain*envelope; OpacityMask clips at 0.5; no Fresnel fill",
            "color_formula": "LUT color * Intensity + Fresnel edge; emission scaled by lerp(1,0.15,SolidLit); BaseColor=LUT*SolidLit",
            "master_hlsl_md5": hashlib.md5(OPAQUE_HLSL.encode("utf-8")).hexdigest(),
        })
    if "CutoutRadius" in params:
        RESOLVED_MICS[name]["raw"].update({k:params[k] for k in ("CutoutCenter","CutoutRadius","CutoutSoftness")})
        v=params["CutoutCenter"]
        mel.set_material_instance_vector_parameter_value(mic,"CutoutCenter",unreal.LinearColor(*v,1.0))
        for k in ("CutoutRadius","CutoutSoftness"):
            mel.set_material_instance_scalar_parameter_value(mic,k,params[k])
    mel.set_material_instance_texture_parameter_value(mic, "StructTex", st)
    mel.set_material_instance_texture_parameter_value(mic, "LUTTex", lt)
    if params.get("NoisePng"):                                             # TRUTH2_PATCH:逐 MIC 溶解噪声
        nz_ref = resolve_texture_ref(params["NoisePng"], f"{tag}/{name}/noise")
        nz_src = nz_ref if os.path.isabs(nz_ref) else (os.path.join(REPO_ROOT, nz_ref) if os.path.exists(os.path.join(REPO_ROOT, nz_ref))
                                                       else os.path.join(NOISE_DIR, nz_ref))
        nzt = import_tex_cached(tools, nz_src, f"T_tb_{tag}_{name}_nz")
        if nzt is not None:
            mel.set_material_instance_texture_parameter_value(mic, "NoiseTex", nzt)
    for nm in ["P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7"]:              # FLIPBOOK_PATCH / CURVE_V2
        v = params.get(nm, DEFAULTS.get(nm, (0.0, 0.0, 0.0)))
        mel.set_material_instance_vector_parameter_value(
            mic, nm, unreal.LinearColor(v[0], v[1], v[2], 1.0))
    for nm in ["Intensity", "FresnelExp", "FresnelGain", "CapKill", "TexColor"]:            # TRUTH_PATCH
        mel.set_material_instance_scalar_parameter_value(mic, nm, float(params.get(nm, DEFAULTS.get(nm, 0.0))))
    if AGENT_EXT and params.get("P8") and "TreeAX" in master.get_name():                  # AGENT_EXT:网格极坐标扫描
        v = params["P8"]
        mel.set_material_instance_vector_parameter_value(mic, "P8", unreal.LinearColor(v[0], v[1], v[2], 1.0))
        RESOLVED_MICS[name]["raw"]["P8"] = list(v)
    for _pn in AX.MESH_AX2_INPUTS:                                                           # agent2:贴图平铺 / 偏移 P9 / P10
        if params.get(_pn) and "TreeAX" in master.get_name():
            v = params[_pn]
            mel.set_material_instance_vector_parameter_value(mic, _pn, unreal.LinearColor(v[0], v[1], v[2], 1.0))
            RESOLVED_MICS[name]["raw"][_pn] = list(v)
    unreal.EditorAssetLibrary.save_asset(path)
    return mic


# ---------------------------------------------------------------------------
# 网格
# ---------------------------------------------------------------------------
def make_arc_mesh(tools, name, radius=120.0, width=42.0, a0_deg=-95.0, a1_deg=95.0, segs=72):
    """月牙弧面,YZ 平面、法线 +X 正对 front 相机。算法与 build_tree_v2_slash_arc 相同
    (create_triangle,不用 set_vertex_instance_normal —— 5.7 的 StaticMeshDescription 没那个方法)。"""
    path = f"{MESH_DIR}/{name}"
    replace_asset(path)
    mesh = tools.create_asset(name, MESH_DIR, unreal.StaticMesh, None)
    if mesh is None:
        raise RuntimeError(f"建不出 StaticMesh {path}")
    desc = mesh.create_static_mesh_description()
    pg = desc.create_polygon_group()
    a0, a1 = math.radians(a0_deg), math.radians(a1_deg)
    vids = []
    for i in range(segs + 1):
        u = i / segs
        ang = a0 + (a1 - a0) * u
        half = 0.5 * width * pow(max(1.0 - u, 0.0), 0.45)
        for r in (radius - half, radius + half):
            vid = desc.create_vertex()
            desc.set_vertex_position(vid, unreal.Vector(0.0, r * math.cos(ang), r * math.sin(ang)))
            vids.append(vid)
    for i in range(segs):
        u0, u1 = i / segs, (i + 1) / segs
        corners = [(vids[2 * i], u0, 0.0), (vids[2 * i + 1], u0, 1.0),
                   (vids[2 * i + 3], u1, 1.0), (vids[2 * i + 2], u1, 0.0)]
        insts = []
        for vid, uu, vv in corners:
            vi = desc.create_vertex_instance(vid)
            desc.set_vertex_instance_uv(vi, unreal.Vector2D(uu, vv), 0)
            insts.append(vi)
        desc.create_triangle(pg, [insts[0], insts[1], insts[2]])
        desc.create_triangle(pg, [insts[0], insts[2], insts[3]])
    desc.set_polygon_group_material_slot_name(pg, "Slot0")
    mesh.build_from_static_mesh_descriptions([desc], False)
    mesh.set_editor_property("static_materials", [unreal.StaticMaterial()])
    unreal.EditorAssetLibrary.save_asset(path)
    return mesh


GEN_MESH_DIR = f"{ROOT}/GenMeshes"
GEN_INDEX = os.path.join(REPO_ROOT, "data", "assets", "gen_mesh", "index.json")


def import_generated_mesh(tools, ref):
    """生成道具(engine/mesh_gen/gen_props.py 产的 GLB)→ UE StaticMesh,只导一次。
    返回 (mesh, info) ;找不到 / 没生成 / 导入失败 → (None, 原因)。"""
    if not os.path.exists(GEN_INDEX):
        return None, "gen_mesh/index.json 不存在(先跑 engine/mesh_gen/gen_props.py)"
    idx = json.load(open(GEN_INDEX, encoding="utf-8"))
    info = idx.get(ref)
    if not info or info.get("status") != "done":
        return None, f"道具 {ref} 未生成: {(info or {}).get('error', 'not in index')}"
    src = os.path.join(REPO_ROOT, info["glb"])
    if not os.path.exists(src):
        return None, f"道具 {ref} 的 GLB 缺失: {src}"
    folder = f"{GEN_MESH_DIR}/{ref}"
    reg = unreal.AssetRegistryHelpers.get_asset_registry()
    def _find():
        for ad in reg.get_assets_by_path(folder, recursive=True):
            if str(ad.asset_class_path.asset_name) == "StaticMesh":
                return ad.get_asset()
        return None
    mesh = _find() if unreal.EditorAssetLibrary.does_directory_exist(folder) else None
    if mesh is not None:
        return mesh, info
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", src)
    task.set_editor_property("destination_path", folder)
    task.set_editor_property("destination_name", f"SM_gen_{ref}")
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    tools.import_asset_tasks([task])
    reg.scan_paths_synchronous([folder], True)
    mesh = _find()
    if mesh is None:
        for p in task.get_editor_property("imported_object_paths"):
            a = unreal.EditorAssetLibrary.load_asset(str(p))
            if isinstance(a, unreal.StaticMesh):
                mesh = a
                break
    if mesh is None:
        return None, f"道具 {ref} 导入后找不到 StaticMesh({folder})"
    unreal.EditorAssetLibrary.save_directory(folder, only_if_is_dirty=False, recursive=True)
    log(f"导入生成道具 {ref} -> {mesh.get_path_name()}")
    return mesh, info


# ---------------------------------------------------------------------------
# ORIENT_VOCAB_PATCH:朝向闭词表。新词优先,缺省从老 flag 推(老树零改动、渲染不变)。
# ---------------------------------------------------------------------------
ORIENT_FORWARD = ("outward", "inward", "velocity", "path", "camera", "world_up", "fixed")
ORIENT_UP = ("world_up", "radial", "camera", "path", "fixed")
ORIENT_PIVOT = ("center", "base", "tip")


# TOPO_V2:卡片以前只实现 sphere/hemisphere/arc_circle/cylinder/cone/box,其余拓扑退化成"中心点附近抖一抖";
# 网格粒子没实现的拓扑直接编译崩溃。EXEC_V2 下这些拓扑走同一个取点函数,按真实形状分布。
TOPO_EXTRA = ("line", "spline_trajectory", "sequential", "stroke_set", "bundle", "ring_stack", "torus",
              "mesh_surface", "skinned_surface", "signed_distance_field", "depth_buffer", "point_cache_form")
TOPO_APPROX = {"mesh_surface": "近似:人台尺寸胶囊表面", "skinned_surface": "近似:人台尺寸胶囊表面",
               "signed_distance_field": "场类拓扑未实现,退成球内", "depth_buffer": "场类拓扑未实现,退成球内",
               "point_cache_form": "网格粒子上无点云资产,退成球内"}


def _unflatten_pts(pts, eid="?"):
    """卡片 / 点云的取点全在同一高度(厚度正好为 0,如单层 ring_stack、高度 0 的 arc_circle)时，
    UE 里整组网格不显示(报告却记"做出 N 张卡片")。只在这种情况下给 1 cm 厚度(奇数点抬 1 cm,不用随机数，
    不影响别的元素的取点);有厚度的点云原样返回，旧结果不变。"""
    zs = [p.z for p in pts]
    if len(zs) < 2 or max(zs) - min(zs) >= 0.01:
        return pts
    degrade(eid, "取点厚度为 0(全在同一高度),补 1 cm 厚度避免整组不显示")
    return [unreal.Vector(p.x, p.y, p.z + (1.0 if i % 2 else 0.0)) for i, p in enumerate(pts)]


def _bez(cps, t):
    a, b, c, d = cps[0], cps[1], cps[2], cps[3]
    u = 1.0 - t
    return tuple(u ** 3 * a[i] + 3 * u * u * t * b[i] + 3 * u * t * t * c[i] + t ** 3 * d[i] for i in range(3))


def sample_topology_point(topo_t, tp, center, rnd, k, n):
    """返回 (Unity 米坐标, 方向或 None)。k / n = 第几个 / 共几个,沿线类拓扑按 k 均匀铺开。"""
    tp = tp or {}
    cx, cy, cz = (float(x) for x in (center or [0.0, 1.0, 0.0]))
    t = (k + rnd.random()) / max(n, 1)
    if topo_t == "line":
        a = tp.get("from") or [cx - 1.0, cy, cz]; b = tp.get("to") or [cx + 1.0, cy, cz]
        p = tuple(float(a[i]) + (float(b[i]) - float(a[i])) * t + (rnd.random() - 0.5) * 0.03 for i in range(3))
        return p, tuple(float(b[i]) - float(a[i]) for i in range(3))
    if topo_t in ("spline_trajectory", "sequential"):
        cps = tp.get("control_points")
        if AGENT_EXT and isinstance(cps, list) and len(cps) >= 2 and len(cps) != 4:     # AGENT_EXT:穿过全部控制点
            return AX.spline_point(cps, t)
        if isinstance(cps, list) and len(cps) >= 4:
            cps = [tuple(float(x) for x in c) for c in cps[:4]]
            p = _bez(cps, t); q = _bez(cps, min(1.0, t + 0.01))
            return p, tuple(q[i] - p[i] for i in range(3))
        hx = tp.get("helix") or {}
        r = float(hx.get("radius", tp.get("radius", 0.5))); h = float(hx.get("height", 1.4)); turns = float(hx.get("turns", 1.5))
        a = 2 * math.pi * turns * t
        return (cx + r * math.cos(a), cy + h * t, cz + r * math.sin(a)), (-math.sin(a), h / max(turns, 0.1), math.cos(a))
    if topo_t in ("stroke_set", "bundle"):
        ns = max(1, int(tp.get("strips", 5)))
        s_i = k % ns
        rs = random.Random(1000 + s_i)
        spread = float(tp.get("spread", tp.get("start_radius", 0.3)))
        a0 = 2 * math.pi * s_i / ns + rs.random() * 0.5
        start = (cx + spread * 0.3 * math.cos(a0), cy, cz + spread * 0.3 * math.sin(a0))
        dvec = (spread * math.cos(a0), 1.0, spread * math.sin(a0))
        L = float(tp.get("length", 1.2)); nrm = math.sqrt(sum(x * x for x in dvec)) or 1.0
        u = rnd.random()
        return tuple(start[i] + dvec[i] / nrm * L * u for i in range(3)), dvec
    if topo_t == "ring_stack":
        rings = max(1, int(tp.get("rings", 4))); i = k % rings; h = i / max(rings - 1, 1)
        rb = float(tp.get("radius_bottom", tp.get("radius", 0.6))); rt = float(tp.get("radius_top", rb * (1.0 - float(tp.get("taper", 0.0)))))
        r = rb + (rt - rb) * h; a = 2 * math.pi * rnd.random()
        return (cx + r * math.cos(a), cy + float(tp.get("height", 1.0)) * h, cz + r * math.sin(a)), (math.cos(a), 0.0, math.sin(a))
    if topo_t == "torus":
        R = float(tp.get("radius", 0.8)); tube = float(tp.get("tube", R * 0.15))
        th, ph = 2 * math.pi * rnd.random(), 2 * math.pi * rnd.random()
        rr = R + tube * math.cos(ph)
        return (cx + rr * math.cos(th), cy + tube * math.sin(ph), cz + rr * math.sin(th)), (math.cos(th), 0.0, math.sin(th))
    if topo_t in ("mesh_surface", "skinned_surface"):
        if AGENT_EXT and AX_SURF.get("pts"):                                     # AGENT_EXT:人台真实表面点
            return AX_SURF["pts"][int(rnd.random() * len(AX_SURF["pts"])) % len(AX_SURF["pts"])]
        a = 2 * math.pi * rnd.random(); y = 0.1 + 1.6 * rnd.random(); r = 0.22 if y > 1.45 else 0.2
        return (r * math.cos(a), y, r * math.sin(a)), (math.cos(a), 0.0, math.sin(a))
    r = float(tp.get("radius", 0.5)) * rnd.random() ** (1.0 / 3.0)
    th, ph = 2 * math.pi * rnd.random(), math.acos(2 * rnd.random() - 1)
    d = (math.sin(ph) * math.cos(th), math.cos(ph), math.sin(ph) * math.sin(th))
    return (cx + r * d[0], cy + r * d[1], cz + r * d[2]), d


# APPLY_REPORT:实现在 engine/ue_render/apply_report.py(执行器与 analysis/recompute_apply.py 共用)


FACING_FWD = {"velocity_aligned": "velocity", "camera_plane": "camera", "camera_position": "camera"}


def facing_to_orientation(carrier, cp, element_id="?"):
    """FACING_V2(EXEC_V2):schema 的 bindings.facing → 网格的 orientation.forward(树没写 orientation 时才补)。
    velocity_aligned → velocity,camera_* → camera;其余(custom_axis / look_at_* / mesh_orientation / advanced)未实现,显式降级。"""
    f = ((carrier.get("bindings") or {}).get("facing"))
    if not EXEC_V2 or not f or (cp or {}).get("orientation"):
        return cp
    if f in FACING_FWD:
        cp = dict(cp); cp["orientation"] = {"forward": FACING_FWD[f]}
    else:
        degrade(element_id, f"bindings.facing={f} 未实现,按旧朝向")
    return cp


def resolve_orientation(cp, element_id="?"):
    """载体参数 → 规范朝向字典。未知词记降级并退到 fixed/center。"""
    o = dict((cp or {}).get("orientation") or {})
    fwd = o.get("forward")
    if fwd is None:                                    # 老 flag → 新词(同义,不改行为)
        if cp.get("orient_outward"):
            fwd = "outward"
        elif cp.get("orient_inward"):
            fwd = "inward"
        elif cp.get("orient_to_path"):
            fwd = "path"
        elif cp.get("upright"):
            fwd = "camera"
        else:
            fwd = "fixed"
    up = o.get("up") or cp.get("orient_up") or "fixed"
    pivot = o.get("pivot") or cp.get("pivot") or "center"
    for name, val, vocab in (("forward", fwd, ORIENT_FORWARD), ("up", up, ORIENT_UP), ("pivot", pivot, ORIENT_PIVOT)):
        if val not in vocab:
            degrade(element_id, f"orientation.{name} 未知词 {val},退到默认")
            fwd, up, pivot = (fwd if name != "forward" else "fixed"), (up if name != "up" else "fixed"), (pivot if name != "pivot" else "center")
    return {"forward": fwd, "up": up, "pivot": pivot,
            "roll_deg": float(o.get("roll_deg", cp.get("roll_deg", 0.0))),
            "yaw_jitter_deg": float(o.get("yaw_jitter_deg", cp.get("yaw_random_deg", 0.0))),
            "roll_jitter_deg": float(o.get("roll_jitter_deg", cp.get("roll_random_deg", 0.0))),
            "follow": bool(o.get("follow", True))}


def import_fbx_mesh(tools, rel):
    """仓库里任意 FBX(网格库)→ StaticMesh,只导一次。"""
    src = rel if os.path.isabs(rel) else os.path.join(REPO_ROOT, rel)
    if not os.path.exists(src):
        raise RuntimeError(f"FBX 缺失: {src}")
    # MESHREF_PATCH:每个网格导进**自己的子文件夹**。此前共用一个 Imported 目录,GLB 按名字找不到时
    # 兜底扫目录会取到"第一个 StaticMesh"(实测把道具渲成了刀刃)。
    stem = os.path.splitext(os.path.basename(src))[0]
    parent = os.path.basename(os.path.dirname(src))
    key = stem if stem not in ("model", "mesh", "scene") else f"{parent}_{stem}"
    name = "SM_imp_" + key
    folder = f"{MESH_DIR}/Imported/{key}"
    path = f"{folder}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        m = unreal.EditorAssetLibrary.load_asset(path)
        if m is not None:
            return m
    # GLB 走 Interchange,网格实际落在 <folder>/<stem>/StaticMeshes/<name>,上面的路径永远找不到 →
    # 每棵树都 replace_existing 重导,把会话里正在用的贴图换掉,UE 报 Texture not valid 后崩溃。先找已导入的再导。
    if src.lower().endswith((".glb", ".gltf")):
        for alt in (f"{folder}/{stem}/StaticMeshes/{name}",):
            if unreal.EditorAssetLibrary.does_asset_exist(alt):
                m = unreal.EditorAssetLibrary.load_asset(alt)
                if m is not None:
                    return m
    if src.lower().endswith((".glb", ".gltf")):        # MESHREF_PATCH:生成道具是 GLB,走无 FBX 选项的导入
        task = unreal.AssetImportTask()
        task.set_editor_property("filename", src)
        task.set_editor_property("destination_path", folder)
        task.set_editor_property("destination_name", name)
        task.set_editor_property("automated", True)
        task.set_editor_property("replace_existing", True)
        task.set_editor_property("save", True)
        tools.import_asset_tasks([task])
        m = unreal.EditorAssetLibrary.load_asset(path)
        if m is None:                                     # 先用导入任务自己的产物,再退到只扫本子文件夹
            for pth in task.get_editor_property("imported_object_paths") or []:
                a = unreal.EditorAssetLibrary.load_asset(str(pth))
                if isinstance(a, unreal.StaticMesh):
                    m = a
                    break
        if m is None:
            reg = unreal.AssetRegistryHelpers.get_asset_registry()
            reg.scan_paths_synchronous([folder], True)
            for ad in reg.get_assets_by_path(folder, recursive=True):
                if str(ad.asset_class_path.asset_name) == "StaticMesh":
                    m = ad.get_asset()
                    break
        if m is None:
            raise RuntimeError(f"GLB 导入失败: {src}")
        log(f"导入网格 {rel} -> {m.get_path_name()}")
        return m
    opts = unreal.FbxImportUI()
    opts.set_editor_property("import_mesh", True)
    opts.set_editor_property("import_materials", False)
    opts.set_editor_property("import_textures", False)
    opts.set_editor_property("import_as_skeletal", False)
    opts.set_editor_property("automated_import_should_detect_type", False)
    opts.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_STATIC_MESH)
    smd = opts.get_editor_property("static_mesh_import_data")
    smd.set_editor_property("combine_meshes", True)
    smd.set_editor_property("generate_lightmap_u_vs", False)
    smd.set_editor_property("auto_generate_collision", False)
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", src)
    task.set_editor_property("destination_path", folder)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", True)
    task.set_editor_property("options", opts)
    tools.import_asset_tasks([task])
    m = unreal.EditorAssetLibrary.load_asset(path)
    if m is None:
        for p in task.get_editor_property("imported_object_paths"):
            a = unreal.EditorAssetLibrary.load_asset(str(p))
            if isinstance(a, unreal.StaticMesh):
                m = a
                break
    if m is None:
        raise RuntimeError(f"FBX 导入失败: {src}")
    log(f"导入网格 {rel} -> {m.get_path_name()}")
    return m


def mesh_frame(mesh):
    """TRUTH_PATCH:网格的规范化信息:最长轴 / 最薄轴 / 各轴半长 / 中心偏移。用来把任意网格摆成
    "长轴 = Z(朝向轴)、最薄轴 = X(法线)",以及按米数缩放、按根部放置。"""
    b = mesh.get_bounds()
    ext = [max(b.box_extent.x, 1e-3), max(b.box_extent.y, 1e-3), max(b.box_extent.z, 1e-3)]
    org = [b.origin.x, b.origin.y, b.origin.z]
    long_i = max(range(3), key=lambda i: ext[i])
    thin_i = min(range(3), key=lambda i: ext[i])
    if thin_i == long_i:
        thin_i = (long_i + 1) % 3
    axes = [unreal.Vector(1, 0, 0), unreal.Vector(0, 1, 0), unreal.Vector(0, 0, 1)]
    # TRUTH2_PATCH:枢轴 = 根部。网格从枢轴沿 -长轴 延伸(包围盒中心在负侧)时,把长轴取反,
    # 保证 +Z 永远是"根 → 尖"的方向;base_gap 用绝对值。
    sign = -1.0 if org[long_i] < 0 else 1.0
    long_axis = axes[long_i] * sign
    r = unreal.MathLibrary.make_rot_from_zx(long_axis, axes[thin_i])       # R·Z = 根→尖, R·X = 薄轴
    pre = unreal.MathLibrary.negate_rotator(r)                             # 逆:根→尖 → Z, 薄轴 → X
    return {"ext": ext, "origin": org, "long": long_i, "thin": thin_i, "pre_rot": pre, "sign": sign,
            "half_len": ext[long_i], "base_gap": max(ext[long_i] - abs(org[long_i]), 0.0)}   # 枢轴到根部的距离(cm)


MESH_MANIFEST = os.path.join(REPO_ROOT, "data", "kb", "mesh_bank.json")     # MESHREF_PATCH
_MESH_CACHE = None


def _meshbank():
    global _MESH_CACHE
    if _MESH_CACHE is None:
        by = {}
        if os.path.exists(MESH_MANIFEST):
            for e in json.load(open(MESH_MANIFEST, encoding="utf-8")).get("entries", []):
                by.setdefault(e["cls"], []).append(e)
            for v in by.values():
                v.sort(key=lambda x: int(x["id"].rsplit("_", 1)[1]))
        _MESH_CACHE = by
    return _MESH_CACHE


def resolve_mesh_ref(ref, seed_key):
    """MESHREF_PATCH:`mesh:<cls>{attrs}[#idx]` → 仓库相对的网格文件;解不出返回 None(调用方退回基元)。"""
    body = ref[5:]
    cls, _, idx_s = body.partition("#")
    cls = cls.strip()
    attrs = {}
    if "{" in cls and cls.endswith("}"):
        cls, _, a = cls.partition("{")
        cls = cls.strip()
        for kv in a[:-1].split(","):
            k, _, v = kv.partition(":")
            if k.strip() and v.strip():
                attrs[k.strip()] = v.strip()
    rows = _meshbank().get(cls) or []
    if not rows:
        degrade(seed_key, f"网格库里没有类 {cls}")
        return None
    if idx_s.strip().isdigit():
        e = rows[int(idx_s) % len(rows)]
    else:
        pool = [r for r in rows if not r.get("pin_only") and r.get("license") != "tutorial"]
        if attrs:
            pool = [r for r in pool if all((r.get("attrs") or {}).get(k) == v for k, v in attrs.items())] or pool
        if not pool:
            degrade(seed_key, f"网格类 {cls} 没有可哈希取的条目(全是 pin_only),请用 #idx 钉张")
            return None
        e = pool[int(hashlib.md5(f"{seed_key}|{cls}".encode("utf-8")).hexdigest(), 16) % len(pool)]
    rel = os.path.join("data", "tex3b", e["file"]).replace("\\", "/") if not e["file"].startswith("data/") else e["file"]
    BANK_PICKS[seed_key] = {"ref": ref, "resolved": rel, "id": e["id"], "license": e["license"],
                            "attrs": e.get("attrs"), "kind": "mesh", "extent_cm": e.get("extent_cm")}
    return rel


def resolve_mesh(tools, carrier, element_id):
    prim = (carrier.get("params") or {}).get("primitive", "sphere")
    if isinstance(prim, str) and prim.startswith("mesh:"):               # MESHREF_PATCH:网格闭词表
        rel = resolve_mesh_ref(prim, f"{(REPORT.get('effect_id') or '?')}/{element_id}")
        if rel is None:
            prim = "sphere"
        else:
            return import_fbx_mesh(tools, rel)
    if isinstance(prim, str) and prim.startswith("fbx:"):                # TRUTH_PATCH:任意网格
        return import_fbx_mesh(tools, prim[4:])
    if prim == "arc":
        return make_arc_mesh(tools, f"SM_{_eff()}_arc_{element_id}")
    if prim == "star":
        return tcp.make_star_mesh(tools, MESH_DIR, f"SM_{_eff()}_star_{element_id}")
    if prim == "funnel":
        tw = float((carrier.get("params") or {}).get("twist", 0.0))
        return tcp.make_funnel_mesh(tools, MESH_DIR, f"SM_{_eff()}_funnel_{element_id}", twist=tw)
    if prim == "torus":
        return tcp.make_torus_mesh(tools, MESH_DIR, "SM_torus_ring_v1")      # 共用网格,存在即复用
    if prim == "hoop":
        return tcp.make_torus_mesh(tools, MESH_DIR, "SM_torus_thin_v1", minor=4.0, sides=8)   # 细环(陀螺环/光环)
    if prim == "facing_quad":
        return tcp.make_facing_quad_mesh(tools, MESH_DIR, "SM_quad_yz_v2")                     # 法线朝相机的四边形(upright 平面)
    path = PRIMITIVES.get(prim, PRIMITIVES["sphere"])
    mesh = unreal.EditorAssetLibrary.load_asset(path)
    if mesh is None:
        raise RuntimeError(f"网格缺失: {path}")
    return mesh


# ---------------------------------------------------------------------------
# 检索
# ---------------------------------------------------------------------------
def retrieve_library(element):
    car = element["carriers"][0]["topology"]
    sp = element.get("spawn") or {}
    topo = sp.get("topology") or []
    topo_t = topo[0]["technique"] if topo else "single_placement"
    motions = [m["technique"] for m in element.get("motion", [])]
    lighting = (element["carriers"][0].get("appearance") or {}).get("lighting", "unlit")
    if car == "billboard" and lighting in ("smoke_lit", "six_way", "lit"):
        return SMOKE_LIBRARY.get(topo_t, SMOKE_LIBRARY["sphere"])
    for m in ("turbulence", "force", "velocity_direction", "flow_along_spline",
              "orbit", "tumble", "transform_curve"):
        if m in motions and (car, topo_t, m) in LIBRARY:
            return LIBRARY[(car, topo_t, m)]
    for (c, t, m), sysp in LIBRARY.items():
        if c == car and t == topo_t:
            return sysp
    for (c, t, m), sysp in LIBRARY.items():
        if c == car:
            return sysp
    return None


# ---------------------------------------------------------------------------
# 序列
# ---------------------------------------------------------------------------
CAMERA = {"distance_cm": CAM_DISTANCE_CM, "height_cm": CAM_HEIGHT_CM,
          "target": (0.0, 0.0, LOOK_AT_CM)}


def apply_camera_params(tree):
    """树的 parameters 里可给 camera_distance_m / camera_height_m / camera_target_m(Unity 米,Y-up)。
    没给就用默认机位。大尺度效果(灯神 6 m 高)没有这条根本框不进画面。"""
    for p in tree.get("parameters", []) or []:
        n = p.get("name")
        if n == "camera_distance_m":
            CAMERA["distance_cm"] = float(p["value"]) * 100.0
        elif n == "camera_height_m":
            CAMERA["height_cm"] = float(p["value"]) * 100.0
        elif n == "camera_target_m":
            v = p["value"]
            t = tcp.unity_to_ue_cm((float(v[0]), float(v[1]), float(v[2])))
            CAMERA["target"] = (t.x, t.y, t.z)


def camera_transform():
    tx, ty, tz = CAMERA["target"]
    location = unreal.Vector(tx + CAMERA["distance_cm"], ty, CAMERA["height_cm"])
    rotation = unreal.MathLibrary.find_look_at_rotation(location, unreal.Vector(tx, ty, tz))
    return location, rotation


def add_transform_keys(seq, binding, motion, base_loc, base_scale, base_rot, base_scale_vec=None, pivot=None, center=None, flow=None):
    """transform_curve 的 spin/pulse/grow/swing/drift 打进变换轨。base_scale_vec 给非均匀缩放(圆柱)保形。
    grow  = {from, to, duration}       缩放从 from 倍匀速长到 to 倍(蓄力/冲击环扩张)
    swing = {deg, period}              绕 Z 的往复摆动(鞭打)
    drift = [dx, dy, dz] (m/s, Unity)  匀速平移(飘散)"""
    spin = pulse = 0.0
    spin_axis = "yaw"
    spin_curve = None
    drift_accel = 0.0
    arc = grow = swing = orbit = None
    drift = None
    drift_decay = 0.0
    for m in motion:
        if m["technique"] == "orbit":
            orbit = m.get("params") or {}
        if m["technique"] == "transform_curve":
            p = m.get("params") or {}
            spin = float(p.get("spin", 0.0))
            spin_axis = str(p.get("spin_axis", "yaw"))      # 陀螺环:绕 roll/pitch 轴自转
            pulse = float(p.get("pulse", 0.0))
            grow = p.get("grow")
            swing = p.get("swing")
            drift = p.get("drift")
            drift_decay = float(p.get("drift_decay", 0.0))     # 空气阻力:位移 = v(1-e^{-kt})/k
            if AX.AGENT2 and p.get("spin_turns") is not None:   # agent2:转 N 圈后停下(角度按曲线)
                spin_curve = {"turns": float(p["spin_turns"]), "dur": max(float(p.get("spin_duration", 1.0)), 1e-3),
                              "delay": float(p.get("spin_delay", 0.0)), "ease": str(p.get("spin_ease", "ease_out"))}
            if AX.AGENT2:
                drift_accel = float(p.get("drift_accel", 0.0))  # agent2:沿 drift 方向的加速度 m/s²
        if m["technique"] == "projectile_arc":
            arc = m.get("params") or {}
    _ext = AX.ext_motion(motion) if AGENT_EXT else {}                    # AGENT_EXT:速度 / 重力 / 湍流 / 聚拢散开
    if "flow_along_spline" in _ext:                                      # AGENT_EXT:网格沿样条流动(路径由主循环算好;条带的流动走贴图,不在这里)
        if flow:
            _ext["flow_along_spline"] = flow
        else:
            _ext.pop("flow_along_spline")
    _ctr = (center.x, center.y, center.z) if center is not None else (0.0, 0.0, base_loc.z)
    _seed = (base_loc.x * 0.013 + base_loc.y * 0.029 + base_loc.z * 0.007) % 97.0
    if spin == 0.0 and pulse == 0.0 and arc is None and grow is None and swing is None and drift is None \
            and orbit is None and not _ext and spin_curve is None:
        return
    orb = None
    if orbit is not None:
        c = orbit.get("center", [0.0, 0.0, 0.0])
        c_cm = tcp.unity_to_ue_cm((float(c[0]), float(c[1]), float(c[2])))
        vertical=orbit.get("plane","xz")=="xy"
        odx, ody = (base_loc.y-c_cm.y,base_loc.z-c_cm.z) if vertical else (base_loc.x-c_cm.x,base_loc.y-c_cm.y)
        orb = {"vertical":vertical,"cx": c_cm.y if vertical else c_cm.x, "cy": c_cm.z if vertical else c_cm.y, "r": math.hypot(odx, ody), "a0": math.atan2(ody, odx),
               "w": (2.0 * math.pi / max(float(orbit.get("period", 1.5)), 0.05)) *
                    (-1.0 if orbit.get("clockwise") else 1.0),
               "bob": float(orbit.get("bob", 0.0)) * 100.0,
               "inward": float(orbit.get("inward", 0.0)) * 100.0,
               "face": bool(orbit.get("face_radial"))}                 # ORBIT_FACE_PATCH:朝向随公转角同步转
        # m/s:半径随时间收缩(黑洞吸入)
    # 抛物轨迹:从 start(Unity 米)飞到静止位,历时 duration,中途抬 arc_height;到达后停住
    start_loc = None
    if arc is not None and arc.get("start") is not None:
        st = arc["start"]
        start_loc = tcp.unity_to_ue_cm((float(st[0]), float(st[1]), float(st[2])))
    flight = float((arc or {}).get("duration", 1.2))
    lift = float((arc or {}).get("arc_height", 0.0)) * 100.0
    delay = float((arc or {}).get("delay", 0.0))
    track = binding.add_track(unreal.MovieScene3DTransformTrack)
    section = track.add_section()
    section.set_range(0, N_FRAMES)
    chans = section.get_all_channels()
    # 通道顺序:LocX LocY LocZ RotX RotY RotZ ScaX ScaY ScaZ
    for f in range(0, N_FRAMES + 1, 3):
        t = f / FPS
        frame = unreal.FrameNumber(f)
        _spin_deg = spin * 360.0 * t / 3.0
        if spin_curve is not None:                                          # agent2:角度 = 圈数 × 360 × 曲线(t)
            _spin_deg = spin_curve["turns"] * 360.0 * AX.ease_k((t - spin_curve["delay"]) / spin_curve["dur"], spin_curve["ease"])
        yaw = base_rot.yaw + (_spin_deg if spin_axis == "yaw" else 0.0)
        roll_v, pitch_v = base_rot.roll, base_rot.pitch
        if spin_axis == "roll":
            roll_v += _spin_deg
        elif spin_axis == "pitch":
            pitch_v += _spin_deg
        if swing:
            sw = float(swing.get("deg", 30.0)) * math.sin(2.0 * math.pi * t / max(float(swing.get("period", 1.2)), 0.05))
            ax = swing.get("axis", "yaw")
            if ax == "roll":
                roll_v += sw
            elif ax == "pitch":
                pitch_v += sw
            else:
                yaw += sw
        s = base_scale * (1.0 + pulse * math.sin(t * 2.0 * math.pi / 1.5))
        if grow:
            g0 = float(grow.get("from", 0.2)); g1 = float(grow.get("to", 1.0))
            gk = max(0.0, min(1.0, (t - float(grow.get("delay", 0.0))) / max(float(grow.get("duration", 1.5)), 1e-3)))
            if grow.get("ease") == "out":
                gk = 1.0 - (1.0 - gk) ** 2.6          # BURST_V4:快起慢停(爆发的冲量感)
            s *= g0 + (g1 - g0) * gk
        lx, ly, lz = base_loc.x, base_loc.y, base_loc.z
        if orb is not None:
            a = orb["a0"] + orb["w"] * t
            if orb["face"]:
                yaw += math.degrees(orb["w"] * t)      # ORBIT_FACE_PATCH:出生时已朝径向,加上公转角即保持
            rr_o = max(4.0, orb["r"] - orb["inward"] * t)
            lx = orb["cx"] + rr_o * math.cos(a)
            ly = orb["cy"] + rr_o * math.sin(a)
            lz = base_loc.z + orb["bob"] * math.sin(2.0 * a)
            if orb["vertical"]:
                lx,ly,lz=base_loc.x,orb["cx"]+rr_o*math.cos(a),orb["cy"]+rr_o*math.sin(a)
        if drift:
            dv = tcp.unity_to_ue_cm((float(drift[0]), float(drift[1]), float(drift[2])), 100.0)
            fac = t if drift_decay <= 0.0 else (1.0 - math.exp(-drift_decay * t)) / drift_decay
            lx += dv.x * fac; ly += dv.y * fac; lz += dv.z * fac
            if drift_accel != 0.0:                                          # agent2:沿 drift 方向加速 ½at²
                _dl = math.sqrt(dv.x ** 2 + dv.y ** 2 + dv.z ** 2) or 1.0
                _a2 = 0.5 * drift_accel * 100.0 * t * t / _dl
                lx += dv.x * _a2; ly += dv.y * _a2; lz += dv.z * _a2
        if start_loc is not None:
            k = max(0.0, min(1.0, (t - delay) / max(flight, 1e-3)))
            if AX.AGENT2 and arc.get("ease"):                                # agent2:抛物线进度按曲线(ease_in = 加速飞出)
                k = AX.ease_k(k, arc.get("ease"))
            lx = start_loc.x + (base_loc.x - start_loc.x) * k
            ly = start_loc.y + (base_loc.y - start_loc.y) * k
            lz = start_loc.z + (base_loc.z - start_loc.z) * k + lift * 4.0 * k * (1.0 - k)
        if _ext:
            _o = AX.motion_offset(_ext, t, (base_loc.x, base_loc.y, base_loc.z), _ctr, _seed, drift is not None)
            lx += _o[0]; ly += _o[1]; lz += _o[2]
            _tr, _tp = AX.tumble_rot(_ext, t, _seed, drift is not None)
            roll_v += _tr; pitch_v += _tp
            s *= AX.flow_fade(_ext, t, (base_loc.x, base_loc.y, base_loc.z), _seed)
        if pivot is not None:                                              # AGENT_EXT:条带(顶点是世界坐标、actor 在原点)绕自身中心转 / 缩放
            _pf = AX.pivot_fix(unreal, pivot, unreal.Rotator(roll_v, pitch_v, yaw), s / max(base_scale, 1e-6))
            lx += _pf[0]; ly += _pf[1]; lz += _pf[2]
        vals = [lx, ly, lz, roll_v, pitch_v, yaw, s, s, s]
        if base_scale_vec is not None:
            k = s / max(base_scale, 1e-6)
            vals[6:9] = [base_scale_vec.x * k, base_scale_vec.y * k, base_scale_vec.z * k]
        for ch, v in zip(chans, vals):
            k = ch.add_key(frame, float(v))
            k.set_interpolation_mode(unreal.RichCurveInterpMode.RCIM_LINEAR)   # UE5.7: 单参数


def add_light_intensity_keys(seq, binding, le):
    """PointLight 的 Intensity 属性轨:包络 start 前 0,appearance 段升到峰值,dissipation 段回 0。"""
    try:
        track = binding.add_track(unreal.MovieSceneFloatTrack)
        track.set_property_name_and_path("Intensity", "LightComponent0.Intensity")
        section = track.add_section()
        section.set_range(0, N_FRAMES)
        ch = section.get_all_channels()[0]
        st = le["start"]; app = max(le["appearance"], 1.0 / FPS); tot = max(le["total"], app + 1.0 / FPS)
        dis = min(max(le["dissipation"], 1.0 / FPS), tot - app)
        keys = [(0.0, 0.0), (st, 0.0), (st + app, le["peak"]), (st + tot - dis, le["peak"]), (st + tot, 0.0)]
        seen = set()
        for t, v in keys:
            f = int(round(t * FPS))
            if f in seen or f > N_FRAMES:
                continue
            seen.add(f)
            ch.add_key(unreal.FrameNumber(f), float(v))
        # 属性轨在 -game 下对 spawnable 的组件路径不一定生效:再把 spawn 段裁到包络区间,双保险
        for tr in binding.get_tracks():
            if isinstance(tr, unreal.MovieSceneSpawnTrack):
                for sec in tr.get_sections():
                    sec.set_range(int(round(st * FPS)), min(N_FRAMES, int(round((st + tot) * FPS))))
    except Exception as exc:  # 属性轨失败不阻塞整棵树,但要留痕
        degrade("light", f"Intensity 属性轨失败: {exc}")


def _apply_spawn_window(binding, win):
    """把 spawnable 的 spawn 段裁到 [t0, t1] 秒:顺次生成 / 周期脉冲 / 烟团接力 的逐 actor 生命窗口。"""
    if not win:
        return
    t0, t1 = float(win[0]), float(win[1])
    f0 = max(0, int(round(t0 * FPS))); f1 = min(N_FRAMES, int(round(t1 * FPS)))
    if f1 <= f0:
        return
    for tr in binding.get_tracks():
        if isinstance(tr, unreal.MovieSceneSpawnTrack):
            for sec in tr.get_sections():
                sec.set_range(f0, f1)


# ---------------------------------------------------------------------------
# SCREEN_PATCH:画面层:去色 / 白闪 / 暗角 / Bloom 拉高 / 色差 +
# 镜头抖动 / 推近。做法(命中时把饱和度打键拉到黑白再回弹;
# 相机组件轨上放 Camera Shake 轨,PerlinNoise 模式,时长 0.3 s、淡入淡出 0.1 s):
#   · 不写后处理材质,全部走 CineCameraComponent.PostProcessSettings 的属性轨(浮点 / 四维向量)在 Sequencer 里打键;
#   · 抖动走 MovieSceneCameraShakeTrack + 每棵树现建的 DefaultCameraShakeBase 蓝图(Perlin 模式);
#   · 推近走 CurrentFocalLength 属性轨。
# 树里的写法:element.kind == "screen",role environment,不需要 spawn;phase.envelope 就是强度曲线(0→1→0);
#   carriers[0].topology == "screen",appearance.techniques ∈ {desaturate{amount}, flash{color,intensity},
#   vignette{intensity}, glow_boost{intensity}, chromatic{intensity}};motion ∈ {camera_shake{amplitude_cm,
#   frequency_hz, rotation_deg}, camera_punch{zoom}}。多个 screen 元素按帧相加后截断。
# 选择式:树里没写就什么都不发生,老树逐像素不变;VFX_SCREEN=1 才启用,否则有 screen 元素报 degrade 跳过。
# 探针(probe_screen_api.py)验过:组件子绑定 add_possessable(cine)+set_parent、DoubleVectorTrack 4 通道、
#   CameraShakeTrack.shake_data.shake_class 都能用;通道 add_key 吃显示帧(MPC 的 add_scalar_parameter_key 才吃 tick)。
import math as _math
SCREEN = os.environ.get("VFX_SCREEN", "0") == "1"
SCREEN_DIR = f"{ROOT}/Screen"
SCREEN_TECHS = ("desaturate", "flash", "vignette", "glow_boost", "chromatic",
                "dim", "tint", "contrast", "radial_blur", "shockwave",          # 第二批:压暗 / 偏色 / 对比度 / 径向模糊 / 冲击波折射
                "invert", "pixelate", "fisheye", "water_ripple", "heat_haze", "edge_blur", "ghost", "color_keep",
                "noise", "scanlines", "glitch", "focus_shift")                  # 第三批
SCREEN_MOTIONS = ("camera_shake", "camera_punch", "hit_stop", "slow_mo")       # 顿帧 / 慢动作都在出片阶段做(hold_frames.py)
SCREEN_BASE = {"vignette": 0.4, "bloom": 0.675, "focal": 28.0}      # UE 默认值 / 本执行器相机默认焦距
if AX.AGENT3:
    SCREEN_BASE["bloom"] = 1.0                                       # agent3:基础辉光拉到 1.0(画面层写的 bloom 仍在这个底子上叠)
SCREEN_PP_VERSION = "v4"                       # 改下面的 HLSL / 参数表时改版本号,MPC 和后处理材质按版本号建新资产(旧的不动)
SCREEN_MPC_PATH = f"{SCREEN_DIR}/MPC_Screen_{SCREEN_PP_VERSION}"
SCREEN_PP_PATH = f"{SCREEN_DIR}/M_PP_Screen_{SCREEN_PP_VERSION}"
SCREEN_MPC_PARAMS = ("RadialStrength", "RadialCX", "RadialCY", "ShockRadius", "ShockWidth", "ShockStrength", "ShockCX", "ShockCY",
                     "VigAmount", "VigR", "VigG", "VigB", "Invert", "Pixelate", "Fisheye", "RippleAmp", "RipplePhase",
                     "HazeAmp", "HazeCX", "HazeCY", "HazeR", "HazePhase", "EdgeBlur", "GhostAmp", "GhostDX",
                     "Noise", "NoiseSeed", "Scan", "ScanPhase", "GlitchAmp", "GlitchSeed", "KeepR", "KeepG", "KeepB", "KeepAmt", "KeepTol")
SCREEN_MPC_DEFAULTS = {"RadialCX": 0.5, "RadialCY": 0.5, "ShockCX": 0.5, "ShockCY": 0.5, "ShockWidth": 0.08,
                       "HazeCX": 0.5, "HazeCY": 0.5, "HazeR": 0.3, "KeepTol": 0.5}
SCREEN_PP_V1_PARAMS = ("RadialStrength", "RadialCX", "RadialCY", "ShockRadius", "ShockWidth", "ShockStrength", "ShockCX", "ShockCY")
SCREEN_PP_V1_HLSL = r"""
float2 uv0 = UV;
float2 d2 = uv0 - float2(ShockCX, ShockCY);
float r2 = length(d2);
float ring = exp(-pow((r2 - ShockRadius) / max(ShockWidth, 1e-3), 2.0));
float2 dir2 = d2 / max(r2, 1e-4);
float2 uv1 = uv0 - dir2 * ring * ShockStrength * 0.06;
float2 d1 = uv1 - float2(RadialCX, RadialCY);
float3 col = float3(0, 0, 0);
const int N = 12;
for (int i = 0; i < N; i++)
{
    float t = (float)i / (float)(N - 1);
    float2 suv = uv1 - d1 * RadialStrength * 0.25 * t;
    col += SceneTextureLookup(saturate(suv), 14, false).rgb;
}
col /= (float)N;
col *= 1.0 + ring * ShockStrength * 0.25;
return col + Scene.rgb * 0.0;
"""
STYLE_TECHS = ("posterize", "halftone", "outline", "ink_wash", "comic", "thermal", "speed_lines", "lens_drops", "lens_frost", "sketch",
               "focus_shift")                                              # focus_shift v2:按 SceneDepth 做变半径模糊(物理景深太小)
STYLE_MASK_TECHS = ("outline", "comic", "thermal", "sketch", "ink_wash")   # 要人台 / 道具的 CustomDepth 遮罩
STYLE_VERSION = "v2"
STYLE_PARAMS = ("Posterize", "Halftone", "HalftoneSize", "Outline", "OutlineThick", "OutR", "OutG", "OutB", "Ink", "Thermal",
                "Speed", "SpeedCX", "SpeedCY", "SpeedDensity", "SpeedSeed", "Drops", "DropsDensity", "DropsPhase",
                "Frost", "FrostAmt", "Sketch", "FocusDist", "FocusRange", "FocusAmt")
STYLE_DEFAULTS = {"HalftoneSize": 0.012, "OutlineThick": 1.5, "SpeedCX": 0.5, "SpeedCY": 0.5, "SpeedDensity": 60.0, "DropsDensity": 8.0,
                  "FocusDist": 800.0, "FocusRange": 400.0}
# 屏幕风格化材质(Scene Color After Tonemapping,读 SceneDepth(1)/ CustomDepth(13)/ PostProcessInput0(14)):
# 顺序:镜头冰霜 / 水滴(改 UV 并混色)→ 取色 → 色阶 → 网点 → 描边(深度边 + 色边)→ 水墨 → 素描 → 热成像 → 集中线。
# 热成像的"角色橙红、其余深蓝"靠 CustomDepth 遮罩(人台 / 道具开了 RenderCustomDepth;半透特效不写深度,按亮度算)。
STYLE_HLSL = r"""
float2 c = float2(0.5, 0.5);
float2 uv0 = UV;
float px = 1.0 / 768.0;
float lum0 = dot(SceneTextureLookup(uv0, 14, false).rgb, float3(0.299, 0.587, 0.114));
// 镜头水滴:两层随机网格,每格按概率出一滴,椭圆、沿 y 下滑,滴内折射(采偏移后的画面)+ 很薄的边
float dropMask = 0.0; float2 dropOff = float2(0, 0); float rim = 0.0;
if (Drops > 0.0)
{
    for (int L = 0; L < 2; L++)
    {
        float dens = DropsDensity * (L == 0 ? 1.0 : 1.6);
        float2 g = uv0 * float2(dens, dens * 1.3);
        float2 cell = floor(g);
        float h1 = frac(sin(dot(cell, float2(12.9898, 78.233)) + L * 3.7) * 43758.5453);
        float h2 = frac(sin(dot(cell, float2(39.346, 11.135)) + L * 1.3) * 24634.6345);
        if (h1 < Drops * 0.45)
        {
            float slide = frac(DropsPhase * (0.08 + 0.12 * h2) + h1);
            float2 fc = frac(g) - float2(0.25 + 0.5 * h2, 0.15 + 0.7 * slide);
            float rad = 0.10 + 0.14 * h2;
            float d = length(fc / float2(0.8, 1.3));
            float m = 1.0 - smoothstep(rad * 0.85, rad, d);
            dropMask = max(dropMask, m);
            dropOff += m * fc * 1.8 / dens;
            rim = max(rim, smoothstep(rad * 0.7, rad * 0.9, d) * m);
        }
    }
}
// 镜头冰霜:三层平滑值噪声,从四边按覆盖度长进来
float frost = 0.0;
if (Frost > 0.0)
{
    float edgeD = min(min(uv0.x, 1.0 - uv0.x), min(uv0.y, 1.0 - uv0.y));
    float n = 0.0; float amp = 0.55; float2 q = uv0 * 6.0;
    for (int o = 0; o < 3; o++)
    {
        float2 ip = floor(q); float2 fp = frac(q); fp = fp * fp * (3.0 - 2.0 * fp);
        float a0 = frac(sin(dot(ip, float2(127.1, 311.7))) * 43758.5453);
        float a1 = frac(sin(dot(ip + float2(1, 0), float2(127.1, 311.7))) * 43758.5453);
        float a2 = frac(sin(dot(ip + float2(0, 1), float2(127.1, 311.7))) * 43758.5453);
        float a3 = frac(sin(dot(ip + float2(1, 1), float2(127.1, 311.7))) * 43758.5453);
        n += amp * lerp(lerp(a0, a1, fp.x), lerp(a2, a3, fp.x), fp.y);
        q *= 2.2; amp *= 0.5;
    }
    frost = smoothstep(Frost, Frost - 0.25, edgeD + (n - 0.45) * 0.35) * FrostAmt;
}
float2 uvS = uv0 + dropOff;
float3 col = SceneTextureLookup(saturate(uvS), 14, false).rgb;
// 景深切换:按 SceneDepth 离对焦距离的远近做变半径圆盘模糊(半透特效不写深度,按其后方背景的深度算)
if (FocusAmt > 0.0)
{
    float dep = SceneTextureLookup(uv0, 1, false).r;
    float coc = FocusAmt * smoothstep(0.0, max(FocusRange, 1.0), abs(dep - FocusDist)) * 0.02;
    if (coc > 1e-4)
    {
        float3 acc = col;
        for (int k = 0; k < 12; k++)
        {
            float a = k * 0.5236; float rr = (0.4 + 0.6 * frac(k * 0.618)) * coc;
            acc += SceneTextureLookup(saturate(uv0 + float2(cos(a), sin(a)) * rr), 14, false).rgb;
        }
        col = acc / 13.0;
    }
}
if (frost > 0.0)
{
    float3 b = col;
    b += SceneTextureLookup(saturate(uvS + float2(4.0 * px, 1.0 * px)), 14, false).rgb;
    b += SceneTextureLookup(saturate(uvS - float2(4.0 * px, 1.0 * px)), 14, false).rgb;
    b += SceneTextureLookup(saturate(uvS + float2(1.0 * px, 4.0 * px)), 14, false).rgb;
    b += SceneTextureLookup(saturate(uvS - float2(1.0 * px, 4.0 * px)), 14, false).rgb;
    b /= 5.0;
    col = lerp(col, b * 0.5 + float3(0.42, 0.47, 0.52), saturate(frost));
}
col = lerp(col, col * 1.08 + rim * 0.18, dropMask * Drops);
// 遮罩:人台 / 道具(CustomDepth)
float cd = SceneTextureLookup(uv0, 13, false).r;
float subj = step(cd, 100000.0);
// 色阶:在 gamma 空间量化,暗部不会整片压黑
if (Posterize >= 2.0)
{
    float3 gq = pow(max(col, 1e-4), 1.0 / 2.2);
    gq = floor(gq * Posterize + 0.5) / Posterize;
    col = pow(gq, 2.2);
}
// 网点:按暗度在格子里画黑点
if (Halftone > 0.0)
{
    float lum = pow(dot(col, float3(0.299, 0.587, 0.114)), 0.5);
    float2 g = uv0 / HalftoneSize;
    float2 fc = frac(g) - 0.5;
    float r = length(fc);
    float dark = saturate((0.7 - lum) / 0.7);
    float dot_ = 1.0 - smoothstep(dark * 0.5 - 0.05, dark * 0.5 + 0.05, r);
    col = lerp(col, col * (1.0 - dot_ * 0.85), Halftone);
}
// 描边:深度边(人台 / 道具)+ 颜色边(特效)
float edge = 0.0;
if (Outline > 0.0 || Ink > 0.0 || Sketch > 0.0)
{
    float t = OutlineThick * px;
    float dC = SceneTextureLookup(uv0, 1, false).r;
    float dL = SceneTextureLookup(uv0 - float2(t, 0), 1, false).r; float dR = SceneTextureLookup(uv0 + float2(t, 0), 1, false).r;
    float dU = SceneTextureLookup(uv0 - float2(0, t), 1, false).r; float dD = SceneTextureLookup(uv0 + float2(0, t), 1, false).r;
    float de = (abs(dL - dR) + abs(dU - dD)) / max(dC, 1.0);
    float lL = dot(SceneTextureLookup(uv0 - float2(t, 0), 14, false).rgb, float3(0.299, 0.587, 0.114));
    float lR = dot(SceneTextureLookup(uv0 + float2(t, 0), 14, false).rgb, float3(0.299, 0.587, 0.114));
    float lU = dot(SceneTextureLookup(uv0 - float2(0, t), 14, false).rgb, float3(0.299, 0.587, 0.114));
    float lD = dot(SceneTextureLookup(uv0 + float2(0, t), 14, false).rgb, float3(0.299, 0.587, 0.114));
    float ce = abs(lL - lR) + abs(lU - lD);
    edge = saturate(smoothstep(0.008, 0.04, de) + smoothstep(0.08, 0.22, ce));
}
if (Outline > 0.0) col = lerp(col, float3(OutR, OutG, OutB), edge * Outline);
// 水墨:去色、边加深并晕开、纸纹、压对比
if (Ink > 0.0)
{
    float lum = dot(col, float3(0.299, 0.587, 0.114));
    float wash = pow(saturate(lum * 1.15), 1.4);
    float t2 = OutlineThick * px * 2.5;
    float e2 = edge;
    e2 = max(e2, 0.6 * saturate(abs(dot(SceneTextureLookup(saturate(uv0 + float2(t2, t2)), 14, false).rgb, float3(0.299, 0.587, 0.114)) - lum0) * 4.0));
    float paper = frac(sin(dot(floor(uv0 * 300.0), float2(12.9898, 78.233))) * 43758.5453) * 0.08;
    float3 ink = float3(0.93, 0.9, 0.84) * (0.35 + 0.65 * wash) - e2 * 0.7 - paper;
    col = lerp(col, saturate(ink), Ink);
}
// 素描:白纸 + 深边 + 中暗部两向排线(亮度先开方,暗场景不至于铺满)
if (Sketch > 0.0)
{
    float lum = pow(dot(col, float3(0.299, 0.587, 0.114)), 0.45);
    float h1 = step(0.6, frac((uv0.x + uv0.y) * 90.0)) * smoothstep(0.55, 0.35, lum);
    float h2 = step(0.6, frac((uv0.x - uv0.y) * 90.0)) * smoothstep(0.3, 0.12, lum);
    float3 sk = float3(0.96, 0.95, 0.9) - edge * 0.85 - h1 * 0.28 - h2 * 0.3;
    col = lerp(col, saturate(sk), Sketch);
}
// 热成像:亮度 → 深蓝→紫→橙→白;人台 / 道具强制到橙红
if (Thermal > 0.0)
{
    float lum = dot(col, float3(0.299, 0.587, 0.114));
    float tt = max(lum, subj * 0.78);
    float3 c0 = float3(0.02, 0.03, 0.35), c1 = float3(0.45, 0.05, 0.5), c2 = float3(1.0, 0.45, 0.05), c3 = float3(1.0, 1.0, 0.85);
    float3 th = tt < 0.33 ? lerp(c0, c1, tt / 0.33) : (tt < 0.66 ? lerp(c1, c2, (tt - 0.33) / 0.33) : lerp(c2, c3, (tt - 0.66) / 0.34));
    col = lerp(col, th, Thermal);
}
// 漫画集中线:从中心向外的黑白放射线,中心留空
if (Speed > 0.0)
{
    float2 d = uv0 - float2(SpeedCX, SpeedCY);
    float ang = atan2(d.y, d.x) / 6.2831853 + 0.5;
    float r = length(d);
    float idx = floor(ang * SpeedDensity + SpeedSeed);
    float h = frac(sin(idx * 12.9898 + SpeedSeed * 3.1) * 43758.5453);
    float h2 = frac(sin(idx * 78.233) * 24634.6345);
    float line_ = step(0.55, frac(ang * SpeedDensity + SpeedSeed)) * step(0.35 + h2 * 0.2, r + h * 0.15);
    float3 lc = h > 0.5 ? float3(0, 0, 0) : float3(1, 1, 1);
    col = lerp(col, lc, line_ * Speed * 0.85 * smoothstep(0.25, 0.45, r));
}
return saturate(col) + Scene.rgb * 0.0;
"""
STYLE_SPEC = {"ver": STYLE_VERSION, "mpc": f"{SCREEN_DIR}/MPC_Style_{STYLE_VERSION}", "mat": f"{SCREEN_DIR}/M_PP_Style_{STYLE_VERSION}",
              "params": STYLE_PARAMS, "hlsl": STYLE_HLSL, "defaults": STYLE_DEFAULTS}
SCREEN_PP_V1_ONLY = ("radial_blur", "shockwave")      # 只用这两种(且暗角无颜色)的树走 v1 资产,和早期渲染逐像素一致
SCREEN_PP_NEEDED = ("radial_blur", "shockwave", "invert", "pixelate", "fisheye", "water_ripple", "heat_haze", "edge_blur",
                    "ghost", "color_keep", "noise", "scanlines", "glitch")      # vignette 带颜色时也走材质(见 screen_needs_pp)
# 后处理材质 v2(Scene Color After Tonemapping,参数全走 MPC_Screen_v2 逐帧打键,全 0 时逐像素透传)。顺序:
# UV 扭曲(鱼眼 → 全屏水波 → 局部热浪 → 冲击波环 → 故障横带 → 像素化)→ 采样(径向模糊 + 四周模糊 12 采样,重影 2 采样)
# → 颜色(色彩保留 → 反色 → 故障色块 → 彩色暗角 → 噪点 / 扫描线)。冲击波 =
# "噪声扭 UV + 折射"搬成全屏;其余效果(反色负片 / 像素化 / 鱼眼 / 水下滤镜 / 热浪 / 四周模糊 / 重影晕眩 /
# 色彩保留 / 夜视噪点 / 全息扫描线 / 故障错位)都是常见的屏幕后处理写法,这里各写一个最简版本。
SCREEN_PP_HLSL = r"""
float2 c = float2(0.5, 0.5);
float2 uv0 = UV;
float2 uv = uv0;
{
    float2 d = uv - c; float r2 = dot(d, d);
    uv = c + d * (1.0 - Fisheye * 1.0 * r2);
}
uv += RippleAmp * 0.012 * float2(sin(uv.y * 38.0 + RipplePhase), cos(uv.x * 31.0 + RipplePhase * 1.3));
{
    float2 d = uv - float2(HazeCX, HazeCY); float m = 1.0 - smoothstep(HazeR * 0.5, HazeR, length(d));
    uv += m * HazeAmp * 0.008 * float2(sin(uv.y * 70.0 + HazePhase * 9.0), sin(uv.x * 55.0 + HazePhase * 6.0) * 0.5);
}
float ring = 0.0;
{
    float2 d2 = uv - float2(ShockCX, ShockCY); float r2 = length(d2);
    ring = exp(-pow((r2 - ShockRadius) / max(ShockWidth, 1e-3), 2.0));
    uv -= (d2 / max(r2, 1e-4)) * ring * ShockStrength * 0.06;
}
float gband = 0.0;
if (GlitchAmp > 0.0)
{
    float band = floor(uv.y * 14.0);
    float h = frac(sin(band * 12.9898 + GlitchSeed * 78.233) * 43758.5453);
    gband = step(1.0 - GlitchAmp * 0.55, h);
    uv.x += gband * (h - 0.5) * 0.12 * GlitchAmp;
}
if (Pixelate > 0.0) uv = (floor(uv / Pixelate) + 0.5) * Pixelate;
float3 col = float3(0.0, 0.0, 0.0);
float2 d1 = uv - float2(RadialCX, RadialCY);
float edge = EdgeBlur * smoothstep(0.15, 0.7, length(uv0 - c)) * 0.05;
const int N = 12;
for (int i = 0; i < N; i++)
{
    float t = (float)i / (float)(N - 1);
    float a = t * 6.2831853;
    float2 suv = uv - d1 * RadialStrength * 0.25 * t + float2(cos(a), sin(a)) * edge * (0.5 + 0.5 * frac(t * 3.7));
    col += SceneTextureLookup(saturate(suv), 14, false).rgb;
}
col /= (float)N;
if (GhostAmp > 0.0)
{
    float2 g = float2(GhostDX, 0.0);
    float3 c1 = SceneTextureLookup(saturate(uv + g), 14, false).rgb;
    float3 c2 = SceneTextureLookup(saturate(uv - g), 14, false).rgb;
    col = lerp(col, (col + c1 + c2) / 3.0, GhostAmp);
}
col *= 1.0 + ring * ShockStrength * 0.25;
if (KeepAmt > 0.0)
{
    float3 kc = float3(KeepR, KeepG, KeepB);
    float lum = dot(col, float3(0.299, 0.587, 0.114));
    float cmax = max(col.r, max(col.g, col.b)); float cmin = min(col.r, min(col.g, col.b)); float cs = cmax - cmin;
    float h = 0.0;
    if (cs > 1e-4) { if (cmax == col.r) h = (col.g - col.b) / cs; else if (cmax == col.g) h = 2.0 + (col.b - col.r) / cs; else h = 4.0 + (col.r - col.g) / cs; }
    h = frac(h / 6.0 + 1.0);
    float kmax = max(kc.r, max(kc.g, kc.b)); float kmin = min(kc.r, min(kc.g, kc.b)); float ks = kmax - kmin; float hk = 0.0;
    if (ks > 1e-4) { if (kmax == kc.r) hk = (kc.g - kc.b) / ks; else if (kmax == kc.g) hk = 2.0 + (kc.b - kc.r) / ks; else hk = 4.0 + (kc.r - kc.g) / ks; }
    hk = frac(hk / 6.0 + 1.0);
    float hd = abs(h - hk); hd = min(hd, 1.0 - hd);
    float keep = (1.0 - smoothstep(KeepTol * 0.08, KeepTol * 0.17, hd)) * smoothstep(0.06, 0.18, cs / max(cmax, 1e-3)) * smoothstep(0.25, 0.5, cmax);   // 亮度门:深褐地面和橙色火同色相,只留亮的
    col = lerp(col, lerp(float3(lum, lum, lum), col, keep), KeepAmt);
}
col = lerp(col, 1.0 - col, Invert);
col = lerp(col, float3(frac(GlitchSeed * 3.1), 1.0 - frac(GlitchSeed * 3.1), 0.2), gband * GlitchAmp * 0.35);
{
    float v = smoothstep(0.3, 0.85, length(uv0 - c));
    col = lerp(col, float3(VigR, VigG, VigB), v * VigAmount);
}
{
    float n = frac(sin(dot(uv0 * 1000.0 + NoiseSeed, float2(12.9898, 78.233))) * 43758.5453);
    col += (n - 0.5) * Noise * 0.45;
    col *= 1.0 - Scan * 0.35 * (0.5 + 0.5 * sin(uv0.y * 620.0 + ScanPhase));
}
return saturate(col) + Scene.rgb * 0.0;
"""


def _screen_weights(ph):
    """phase.envelope → 每帧强度 0..1。appearance 段线性升,climax+sustain 段保持,dissipation 段线性降;
    loop 触发且没写够时长 → 一直到片尾。curve:ease_in/out 二次;pulse 2 Hz 脉动;flicker 隔帧 0.35。"""
    env = (ph or {}).get("envelope") or {}
    trig = (ph or {}).get("trigger", "burst")
    st = float(env.get("start", 0.0) or 0.0)
    app = max(0.0, float(env.get("appearance", 0.0) or 0.0))
    hold = max(0.0, float(env.get("climax", 0.0) or 0.0)) + max(0.0, float(env.get("sustain", 0.0) or 0.0))
    dis = max(0.0, float(env.get("dissipation", 0.0) or 0.0))
    curve = env.get("curve", "linear_up")
    clip = N_FRAMES / FPS
    if trig == "loop" and app + hold + dis <= 0.0:
        hold = max(0.0, clip - st - app - dis)
    tot = app + hold + dis
    w = []
    for f in range(N_FRAMES):
        t = f / FPS - st
        if t < 0 or (tot > 0 and t > tot):
            v = 0.0
        elif app > 0 and t < app:
            v = t / app
        elif t <= app + hold:
            v = 1.0
        elif dis > 0:
            v = max(0.0, 1.0 - (t - app - hold) / dis)
        else:
            v = 0.0
        if curve == "ease_out":
            v = 1.0 - (1.0 - v) ** 2
        elif curve == "ease_in":
            v = v * v
        elif curve == "pulse":
            v *= 0.5 + 0.5 * _math.cos(2.0 * _math.pi * 2.0 * max(0.0, t))
        elif curve == "flicker":
            v *= 1.0 if f % 2 == 0 else 0.35
        w.append(max(0.0, min(1.0, v)))
    return w


def _screen_flash_weights(ph, tau=0.04, hold_cap=0.07):
    """白闪专用:appearance 段升到 1,climax+sustain 段保持(封顶 0.07 s ≈ 2 帧),之后按 exp(-t/tau) 收(tau 0.04 s),
    不吃 envelope 的 dissipation / ease_out。探针三轮:ColorOffset 是线性光直加,暗场景里 0.07 的偏移就仍然发白,
    tau 0.08 + 0.2 s 的 hold 在画面上要 10 帧才退完,读成雾;压到 2 帧 hold + 1.2 帧时间常数后 5 帧内退完,才像"一闪"。"""
    env = (ph or {}).get("envelope") or {}
    st = float(env.get("start", 0.0) or 0.0)
    app = max(0.0, float(env.get("appearance", 0.0) or 0.0))
    hold = min(hold_cap, max(0.0, float(env.get("climax", 0.0) or 0.0)) + max(0.0, float(env.get("sustain", 0.0) or 0.0)))
    w = []
    for f in range(N_FRAMES):
        t = f / FPS - st
        if t < 0:
            v = 0.0
        elif app > 0 and t < app:
            v = t / app
        elif t <= app + hold:
            v = 1.0
        else:
            v = _math.exp(-(t - app - hold) / tau)
        w.append(max(0.0, min(1.0, v)))
    return w


def _screen_progress(ph):
    """包络时间轴上的进度 0..1(start → start+总时长),窗口外 -1。冲击波的环半径用它(半径随时间长,强度随 _screen_weights 收)。"""
    env = (ph or {}).get("envelope") or {}
    trig = (ph or {}).get("trigger", "burst")
    st = float(env.get("start", 0.0) or 0.0)
    app = max(0.0, float(env.get("appearance", 0.0) or 0.0))
    hold = max(0.0, float(env.get("climax", 0.0) or 0.0)) + max(0.0, float(env.get("sustain", 0.0) or 0.0))
    dis = max(0.0, float(env.get("dissipation", 0.0) or 0.0))
    clip = N_FRAMES / FPS
    if trig == "loop" and app + hold + dis <= 0.0:
        hold = max(0.0, clip - st - app - dis)
    tot = max(1.0 / FPS, app + hold + dis)
    out = []
    for f in range(N_FRAMES):
        t = f / FPS - st
        out.append(-1.0 if (t < 0 or t > tot) else min(1.0, t / tot))
    return out


def screen_pp_spec(screen):
    """这棵树该用哪一版后处理资产:{"mpc","mat","params","hlsl"}。"""
    v1 = True
    for el in screen or []:
        for tq in ((el.get("carriers") or [{}])[0].get("appearance") or {}).get("techniques") or []:
            n = tq.get("technique")
            if n in SCREEN_PP_NEEDED and n not in SCREEN_PP_V1_ONLY:
                v1 = False
            if n == "vignette" and _vig_color(tq.get("params") or {}):
                v1 = False
    if v1:
        return {"ver": "v1", "mpc": f"{SCREEN_DIR}/MPC_Screen", "mat": f"{SCREEN_DIR}/M_PP_Screen_v1",
                "params": SCREEN_PP_V1_PARAMS, "hlsl": SCREEN_PP_V1_HLSL}
    return {"ver": SCREEN_PP_VERSION, "mpc": SCREEN_MPC_PATH, "mat": SCREEN_PP_PATH, "params": SCREEN_MPC_PARAMS, "hlsl": SCREEN_PP_HLSL}


def ensure_screen_mpc(tools, spec):
    """径向模糊 / 冲击波等的参数集合(全局一份,序列逐帧打键;只有带这些技法的树才把后处理材质挂到相机上)。"""
    path = spec["mpc"]
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        mpc = unreal.EditorAssetLibrary.load_asset(path)
        have = [str(p.get_editor_property("parameter_name")) for p in mpc.get_editor_property("scalar_parameters")]
        if all(n in have for n in spec["params"]):
            return mpc
        raise RuntimeError(f"{path} 参数表和代码不一致,请升 SCREEN_PP_VERSION")
    mpc = tools.create_asset(os.path.basename(path), SCREEN_DIR, unreal.MaterialParameterCollection,
                             unreal.MaterialParameterCollectionFactoryNew())
    ps = []
    for n in spec["params"]:
        p = unreal.CollectionScalarParameter()
        p.set_editor_property("parameter_name", n)
        p.set_editor_property("default_value", float(spec.get("defaults", SCREEN_MPC_DEFAULTS).get(n, 0.0)))
        ps.append(p)
    mpc.set_editor_property("scalar_parameters", ps)
    unreal.EditorAssetLibrary.save_asset(path)
    log(f"建 {path}")
    return mpc


def ensure_screen_pp(tools, mpc, spec):
    """后处理材质:Custom 节点读 MPC 标量,SceneTextureLookup(PostProcessInput0)。"""
    path = spec["mat"]
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        return unreal.EditorAssetLibrary.load_asset(path)
    mel = unreal.MaterialEditingLibrary
    mat = tools.create_asset(os.path.basename(path), SCREEN_DIR, unreal.Material, unreal.MaterialFactoryNew())
    mat.set_editor_property("material_domain", unreal.MaterialDomain.MD_POST_PROCESS)
    loc = None
    for n in ("BL_SCENE_COLOR_AFTER_TONEMAPPING", "BL_AFTER_TONEMAPPING"):
        if hasattr(unreal.BlendableLocation, n):
            loc = getattr(unreal.BlendableLocation, n); break
    if loc is not None:
        mat.set_editor_property("blendable_location", loc)
    uv = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -900, -200)
    st = mel.create_material_expression(mat, unreal.MaterialExpressionSceneTexture, -900, -80)
    st.set_editor_property("scene_texture_id", unreal.SceneTextureId.PPI_POST_PROCESS_INPUT0)
    ids = {}
    for p in mpc.get_editor_property("scalar_parameters"):
        try:
            ids[str(p.get_editor_property("parameter_name"))] = p.get_editor_property("id")
        except Exception:
            pass
    params = []
    for i, n in enumerate(spec["params"]):
        e = mel.create_material_expression(mat, unreal.MaterialExpressionCollectionParameter, -900, 40 + 60 * i)
        e.set_editor_property("collection", mpc)
        e.set_editor_property("parameter_name", n)
        if n in ids:
            try:
                e.set_editor_property("parameter_id", ids[n])
            except Exception as exc:
                log(f"{os.path.basename(path)} 参数 {n} 的 id 设不上({exc}),靠名字解析")
        params.append(e)
    custom = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -500, 0)
    custom.set_editor_property("code", spec["hlsl"])
    custom.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    names = ["UV", "Scene"] + list(spec["params"])
    ins = []
    for n in names:
        ci = unreal.CustomInput(); ci.set_editor_property("input_name", n); ins.append(ci)
    custom.set_editor_property("inputs", ins)
    for e, n in zip([uv, st] + params, names):
        if not mel.connect_material_expressions(e, "", custom, n):
            raise RuntimeError(f"{os.path.basename(path)} Custom 输入 {n} 连接失败")
    if not mel.connect_material_property(custom, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR):
        raise RuntimeError(f"{os.path.basename(path)} Custom → EmissiveColor 连接失败")
    mel.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset(path)
    log(f"建后处理材质 {path}(blendable_location={loc})")
    return mat


def _vig_color(p):
    """vignette 的 color:给了且不是黑就走后处理材质的彩色暗角;没给 / 黑 → 走 VignetteIntensity 轨。"""
    c = p.get("color")
    if isinstance(c, (list, tuple)) and len(c) >= 3:
        try:
            v = [max(0.0, min(1.0, float(x))) for x in c[:3]]
            if max(v) > 0.05:
                return v
        except Exception:
            pass
    return None


def screen_needs_pp(screen):
    for el in screen or []:
        for tq in ((el.get("carriers") or [{}])[0].get("appearance") or {}).get("techniques") or []:
            if tq.get("technique") in SCREEN_PP_NEEDED:
                return True
            if tq.get("technique") == "vignette" and _vig_color(tq.get("params") or {}):
                return True
    return False


def screen_needs_style(screen):
    return any(tq.get("technique") in STYLE_TECHS
               for el in screen or [] for tq in ((el.get("carriers") or [{}])[0].get("appearance") or {}).get("techniques") or [])


def screen_needs_mask(screen):
    return any(tq.get("technique") in STYLE_MASK_TECHS
               for el in screen or [] for tq in ((el.get("carriers") or [{}])[0].get("appearance") or {}).get("techniques") or [])


def screen_needs_focus(screen):
    return False                                                            # v2:景深走风格化材质,相机不再切手动对焦


def _screen_center(p):
    c = p.get("center")
    if isinstance(c, (list, tuple)) and len(c) >= 2:
        try:
            return max(0.0, min(1.0, float(c[0]))), max(0.0, min(1.0, float(c[1])))
        except Exception:
            pass
    return 0.5, 0.5


def _make_shake_class(tools, name, amp_cm, freq_hz, rot_deg, duration, blend_in, blend_out):
    """DefaultCameraShakeBase 蓝图 + PerlinNoise 模式。位移按轴 amplitude(cm),旋转按轴 amplitude(deg)。"""
    path = f"{SCREEN_DIR}/{name}"
    replace_asset(path)
    fac = unreal.BlueprintFactory()
    fac.set_editor_property("parent_class", unreal.DefaultCameraShakeBase)
    bp = tools.create_asset(name, SCREEN_DIR, unreal.Blueprint, fac)
    gen = bp.generated_class()
    cdo = unreal.get_default_object(gen)
    pat = unreal.new_object(unreal.PerlinNoiseCameraShakePattern, outer=cdo, name="RootShakePattern")
    pat.set_editor_property("duration", float(duration))
    pat.set_editor_property("blend_in_time", float(blend_in))
    pat.set_editor_property("blend_out_time", float(blend_out))
    pat.set_editor_property("location_amplitude_multiplier", 1.0)
    pat.set_editor_property("location_frequency_multiplier", 1.0)
    pat.set_editor_property("rotation_amplitude_multiplier", 1.0)
    pat.set_editor_property("rotation_frequency_multiplier", 1.0)
    for ax, k in (("x", 1.0), ("y", 1.0), ("z", 0.6)):
        s = pat.get_editor_property(ax)
        s.set_editor_property("amplitude", float(amp_cm) * k); s.set_editor_property("frequency", float(freq_hz))
        pat.set_editor_property(ax, s)
    for ax, k in (("pitch", 1.0), ("yaw", 1.0), ("roll", 0.3)):
        s = pat.get_editor_property(ax)
        s.set_editor_property("amplitude", float(rot_deg) * k); s.set_editor_property("frequency", float(freq_hz))
        pat.set_editor_property(ax, s)
    cdo.set_editor_property("root_shake_pattern", pat)
    unreal.EditorAssetLibrary.save_asset(path)
    return gen


def apply_screen_layer(tools, seq, comp_b, screen, effect_id, scr_mpc=None, pp_spec=None, style_mpc=None):
    """把 screen 元素合成为相机组件上的属性轨 + 抖动轨(+ 时间膨胀轨 + MPC_Screen 参数轨)。返回 resolved 记录(进编译报告)。"""
    N = N_FRAMES
    sat = [0.0] * N; vig = [0.0] * N; bloom = [0.0] * N; fringe = [0.0] * N; punch = [0.0] * N
    dim = [0.0] * N; contrast = [0.0] * N
    offset = [[0.0, 0.0, 0.0] for _ in range(N)]                 # flash + tint 的加法偏移
    gain = [[1.0, 1.0, 1.0] for _ in range(N)]                   # dim × tint 的乘法增益
    radial = [0.0] * N; rcenter = (0.5, 0.5)
    shock = [0.0] * N; sradius = [0.0] * N; swidth = [0.08] * N; scenter = (0.5, 0.5)
    # 第三批:材质 v2 的其余参数(逐帧),对焦轨,慢动作
    S = {k: [float(SCREEN_MPC_DEFAULTS.get(k, 0.0))] * N for k in SCREEN_MPC_PARAMS}
    ST = {k: [float(STYLE_DEFAULTS.get(k, 0.0))] * N for k in STYLE_PARAMS}          # 屏幕风格化(M_PP_Style)
    focus = None                                                  # (dist_cm 逐帧, aperture 逐帧)
    shakes, stops, slows, resolved = [], [], [], []
    clamp = lambda x, lo, hi: max(lo, min(hi, float(x)))
    for el in screen:
        ph = el.get("phase")
        w = _screen_weights(ph)
        active = [f for f in range(N) if w[f] > 1e-3]
        win = (active[0], active[-1] + 1) if active else None
        techs = ((el.get("carriers") or [{}])[0].get("appearance") or {}).get("techniques") or []
        used = []; extra = {}
        for tq in techs:
            name = tq.get("technique"); p = tq.get("params") or {}
            if name == "desaturate":
                a = clamp(p.get("amount", 0.8), 0.0, 1.0)
                for f in range(N): sat[f] = min(1.0, sat[f] + a * w[f])
            elif name == "flash":
                # 探针标定:ColorOffset 直加 0.9 会把整屏洗白 0.4 s,读成雾;改 0.45×强度,并用专用的 2 帧 hold + exp 收
                # 第三批:hold_s(0–1 s)显式要"白屏停半秒"时才拉长 hold,默认仍 2 帧
                col = p.get("color") or [1.0, 1.0, 1.0]; it = clamp(p.get("intensity", 0.8), 0.0, 2.0)
                wf = _screen_flash_weights(ph, hold_cap=max(0.07, clamp(p.get("hold_s", 0.0), 0.0, 1.0)))
                for f in range(N):
                    for c in range(3): offset[f][c] += float(col[c]) * 0.45 * it * wf[f]
            elif name == "vignette":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0)
                vc = _vig_color(p)
                if vc:                                             # 彩色暗角(受伤暗红)走材质
                    for f in range(N): S["VigAmount"][f] = min(1.0, S["VigAmount"][f] + a * w[f])
                    S["VigR"] = [vc[0]] * N; S["VigG"] = [vc[1]] * N; S["VigB"] = [vc[2]] * N
                    extra["vignette_color"] = vc
                else:
                    for f in range(N): vig[f] += a * w[f]
            elif name == "glow_boost":
                a = clamp(p.get("intensity", 2.0), 0.0, 8.0)
                for f in range(N): bloom[f] += a * w[f]
            elif name == "chromatic":
                a = clamp(p.get("intensity", 3.0), 0.0, 5.0)
                for f in range(N): fringe[f] += a * w[f]
            elif name == "dim":
                # 压暗:ColorGain 整体乘 (1 - 0.85·amount·w),封底 0.1;特效件多是加法 / 自发光 >1,相对就突出来了(大招压黑背景)
                a = clamp(p.get("amount", 0.7), 0.0, 1.0)
                for f in range(N): dim[f] = min(1.0, dim[f] + a * w[f])
            elif name == "tint":
                # 持续偏色:增益往颜色靠(乘法,黑还是黑)+ 很小的加法偏移把暗部也染上(场景是深灰,纯乘法几乎看不出)
                col = p.get("color") or [0.6, 1.0, 0.6]; a = clamp(p.get("amount", 0.6), 0.0, 1.0)
                mx = max(1e-3, max(float(c) for c in col[:3]))
                nc = [float(c) / mx for c in col[:3]]
                for f in range(N):
                    k = a * w[f]
                    for c in range(3):
                        gain[f][c] *= (1.0 - k) + k * nc[c]
                        offset[f][c] += 0.035 * k * nc[c]
            elif name == "contrast":
                a = clamp(p.get("amount", 0.6), 0.0, 1.0)
                for f in range(N): contrast[f] = min(1.0, contrast[f] + a * w[f])
            elif name == "radial_blur":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0)
                rcenter = _screen_center(p); extra["radial_center"] = list(rcenter)
                for f in range(N): radial[f] = min(1.0, radial[f] + a * w[f])
            elif name == "shockwave":
                # 环半径从中心沿包络进度长到 0.9(UV 单位,跑出画面),强度随包络收;宽度 0.02–0.3
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0); wd = clamp(p.get("width", 0.08), 0.02, 0.3)
                scenter = _screen_center(p); extra["shock_center"] = list(scenter)
                pr = _screen_progress(ph)
                for f in range(N):
                    if pr[f] >= 0.0 and w[f] > 1e-3:
                        shock[f] = min(1.0, shock[f] + a * w[f]); sradius[f] = 0.03 + 0.87 * pr[f]; swidth[f] = wd
            elif name == "invert":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for f in range(N): S["Invert"][f] = min(1.0, S["Invert"][f] + a * w[f])
            elif name == "pixelate":
                sz = clamp(p.get("size", 0.05), 0.005, 0.2)        # 方块边长(画面宽的比例),随包络从 0 长到 size
                for f in range(N): S["Pixelate"][f] = max(S["Pixelate"][f], sz * w[f])
            elif name == "fisheye":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0)
                for f in range(N): S["Fisheye"][f] = min(1.0, S["Fisheye"][f] + a * w[f])
            elif name == "water_ripple":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0); sp = clamp(p.get("speed", 1.0), 0.1, 4.0)
                for f in range(N):
                    S["RippleAmp"][f] = min(1.0, S["RippleAmp"][f] + a * w[f]); S["RipplePhase"][f] = f / FPS * sp * 6.2831853
            elif name == "heat_haze":
                a = clamp(p.get("intensity", 0.7), 0.0, 1.0); sp = clamp(p.get("speed", 1.5), 0.1, 6.0)
                cc = _screen_center(p); extra["haze_center"] = list(cc)
                S["HazeCX"] = [cc[0]] * N; S["HazeCY"] = [cc[1]] * N; S["HazeR"] = [clamp(p.get("radius", 0.3), 0.05, 0.8)] * N
                for f in range(N):
                    S["HazeAmp"][f] = min(1.0, S["HazeAmp"][f] + a * w[f]); S["HazePhase"][f] = f / FPS * sp
            elif name == "edge_blur":
                a = clamp(p.get("intensity", 0.7), 0.0, 1.0)
                for f in range(N): S["EdgeBlur"][f] = min(1.0, S["EdgeBlur"][f] + a * w[f])
            elif name == "ghost":
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0); off = clamp(p.get("offset", 0.02), 0.002, 0.08)
                wob = clamp(p.get("wobble_hz", 0.0), 0.0, 6.0)
                for f in range(N):
                    S["GhostAmp"][f] = min(1.0, S["GhostAmp"][f] + a * w[f])
                    S["GhostDX"][f] = off * (_math.sin(2 * _math.pi * wob * f / FPS) if wob > 0 else 1.0)
            elif name == "color_keep":
                col = p.get("color") or [1.0, 0.2, 0.1]; a = clamp(p.get("amount", 1.0), 0.0, 1.0)
                S["KeepR"] = [clamp(col[0], 0, 1)] * N; S["KeepG"] = [clamp(col[1], 0, 1)] * N; S["KeepB"] = [clamp(col[2], 0, 1)] * N
                S["KeepTol"] = [clamp(p.get("tolerance", 0.5), 0.1, 1.2)] * N
                for f in range(N): S["KeepAmt"][f] = min(1.0, S["KeepAmt"][f] + a * w[f])
            elif name == "noise":
                a = clamp(p.get("intensity", 0.5), 0.0, 1.0)
                for f in range(N): S["Noise"][f] = min(1.0, S["Noise"][f] + a * w[f]); S["NoiseSeed"][f] = (f * 0.37) % 7.0
            elif name == "scanlines":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0); sp = clamp(p.get("speed", 1.0), 0.0, 6.0)
                for f in range(N): S["Scan"][f] = min(1.0, S["Scan"][f] + a * w[f]); S["ScanPhase"][f] = -f / FPS * sp * 6.2831853
            elif name == "glitch":
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0)
                for f in range(N): S["GlitchAmp"][f] = min(1.0, S["GlitchAmp"][f] + a * w[f]); S["GlitchSeed"][f] = (f * 1.7 + 0.3) % 9.0
            elif name == "posterize":
                lv = clamp(p.get("levels", 4), 2, 16)
                for f in range(N):
                    if w[f] > 0.05: ST["Posterize"][f] = lv
            elif name == "halftone":
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0)
                ST["HalftoneSize"] = [clamp(p.get("dot_size", 0.012), 0.004, 0.04)] * N
                for f in range(N): ST["Halftone"][f] = min(1.0, ST["Halftone"][f] + a * w[f])
            elif name == "outline":
                a = clamp(p.get("intensity", 0.9), 0.0, 1.0); col = p.get("color") or [0.0, 0.0, 0.0]
                ST["OutlineThick"] = [clamp(p.get("thickness", 1.5), 0.5, 4.0)] * N
                ST["OutR"] = [clamp(col[0], 0, 1)] * N; ST["OutG"] = [clamp(col[1], 0, 1)] * N; ST["OutB"] = [clamp(col[2], 0, 1)] * N
                for f in range(N): ST["Outline"][f] = min(1.0, ST["Outline"][f] + a * w[f])
            elif name == "ink_wash":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for f in range(N): ST["Ink"][f] = min(1.0, ST["Ink"][f] + a * w[f])
            elif name == "comic":
                # 漫画风 = 色阶 4 + 网点 + 黑描边,按强度一起开
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for f in range(N):
                    if a * w[f] > 0.05: ST["Posterize"][f] = max(ST["Posterize"][f], 4.0)
                    ST["Halftone"][f] = min(1.0, ST["Halftone"][f] + 0.8 * a * w[f]); ST["Outline"][f] = min(1.0, ST["Outline"][f] + a * w[f])
            elif name == "thermal":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for f in range(N): ST["Thermal"][f] = min(1.0, ST["Thermal"][f] + a * w[f])
            elif name == "speed_lines":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0); cc = _screen_center(p); extra["speed_center"] = list(cc)
                ST["SpeedCX"] = [cc[0]] * N; ST["SpeedCY"] = [cc[1]] * N; ST["SpeedDensity"] = [clamp(p.get("density", 60), 20, 160)] * N
                for f in range(N): ST["Speed"][f] = min(1.0, ST["Speed"][f] + a * w[f]); ST["SpeedSeed"][f] = float((f // 2) % 7) * 0.37
            elif name == "lens_drops":
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0); dn = clamp(p.get("density", 0.5), 0.05, 1.0)
                ST["DropsDensity"] = [clamp(p.get("grid", 8.0), 3.0, 16.0)] * N
                for f in range(N): ST["Drops"][f] = min(1.0, ST["Drops"][f] + dn * min(1.0, a * 2 * w[f])); ST["DropsPhase"][f] = f / FPS * 2.0
            elif name == "lens_frost":
                cov = clamp(p.get("coverage", 0.35), 0.05, 0.6); a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for f in range(N): ST["Frost"][f] = max(ST["Frost"][f], cov * w[f]); ST["FrostAmt"][f] = min(1.0, ST["FrostAmt"][f] + a * min(1.0, w[f] * 1.5))
            elif name == "sketch":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for f in range(N): ST["Sketch"][f] = min(1.0, ST["Sketch"][f] + a * w[f])
            elif name == "focus_shift":
                # 景深切换(v2):对焦距离(相机到物体,米)从 from_m 按包络进度平滑到 to_m,材质按 SceneDepth 离对焦距离的远近做变半径模糊;
                # 相机物理景深(28 mm、f/1.2、被摄 4–12 m)只有 2–3 px,看不出来,所以不走 FocusSettings 轨
                fm = clamp(p.get("from_m", 8.0), 0.3, 50.0) * 100.0; tm = clamp(p.get("to_m", 4.0), 0.3, 50.0) * 100.0
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0); rg = clamp(p.get("range_m", 3.0), 0.5, 20.0) * 100.0
                pr = _screen_progress(ph)
                st0 = float(((ph or {}).get("envelope") or {}).get("start", 0.0) or 0.0)
                for f in range(N):
                    q = pr[f] if pr[f] >= 0 else (0.0 if f / FPS < st0 else 1.0)
                    q = q * q * (3 - 2 * q)
                    ST["FocusDist"][f] = fm + (tm - fm) * q; ST["FocusRange"][f] = rg
                    ST["FocusAmt"][f] = min(1.0, ST["FocusAmt"][f] + a * w[f])
                extra["focus_cm"] = [fm, tm]
            else:
                degrade(el.get("id", "?"), f"screen 不认识的 technique {name},跳过"); continue
            used.append(name)
        for m in el.get("motion") or []:
            name = m.get("technique"); p = m.get("params") or {}
            if name == "camera_shake":
                if win:
                    amp = clamp(p.get("amplitude_cm", 5.0), 0.0, 40.0)
                    shakes.append((el.get("id", "?"), win, amp, clamp(p.get("frequency_hz", 12.0), 1.0, 40.0),
                                   clamp(p.get("rotation_deg", amp * 0.25), 0.0, 10.0)))
                    used.append(name)
            elif name == "camera_punch":
                z = clamp(p.get("zoom", 1.15), 0.7, 2.0)
                for f in range(N): punch[f] += (z - 1.0) * w[f]
                used.append(name)
            elif name == "hit_stop":
                # 顿帧:在包络 start 那一帧把时间膨胀打到 1/H 一帧,再回 1 → 输出里这一帧停 H 帧,后面整体顺延(队列 ffmpeg 截到 90 帧)
                H = int(round(clamp(p.get("frames", 4), 2, 30)))        # 第三批:上限 30 帧(时停要停 1 s)
                env = (ph or {}).get("envelope") or {}
                k = int(round(float(env.get("start", 0.0) or 0.0) * FPS))
                if 0 <= k < N - 1:
                    stops.append((el.get("id", "?"), k, H)); extra["hit_stop"] = [k, H]; used.append(name)
                else:
                    degrade(el.get("id", "?"), f"hit_stop 起点帧 {k} 不在片内,跳过")
            elif name == "slow_mo":
                # 慢动作:出片阶段把 [k0,k1) 每帧重复 round(1/rate) 次(hold_frames.py),后面顺延、截 90 帧
                rate = clamp(p.get("rate", 0.5), 0.15, 0.8); dur = clamp(p.get("duration_s", 0.6), 0.1, 1.5)
                env = (ph or {}).get("envelope") or {}
                k0 = int(round(float(env.get("start", 0.0) or 0.0) * FPS)); k1 = min(N, k0 + int(round(dur * FPS)))
                if 0 <= k0 < N - 1:
                    slows.append((el.get("id", "?"), k0, k1, rate)); extra["slow_mo"] = [k0, k1, rate]; used.append(name)
                else:
                    degrade(el.get("id", "?"), f"slow_mo 起点帧 {k0} 不在片内,跳过")
            else:
                degrade(el.get("id", "?"), f"screen 不认识的 motion {name},跳过")
        rec = {"id": el.get("id"), "window_frames": win, "used": used, "peak": max(w) if w else 0.0}
        rec.update(extra)
        resolved.append(rec)

    def _lin(k):
        try: k.set_interpolation_mode(unreal.RichCurveInterpMode.RCIM_LINEAR)
        except Exception: pass

    def float_track(prop, path, vals):
        t = comp_b.add_track(unreal.MovieSceneFloatTrack); t.set_property_name_and_path(prop, path)
        s = t.add_section(); s.set_range(0, N); ch = s.get_all_channels()[0]
        for f in range(N): _lin(ch.add_key(unreal.FrameNumber(f), float(vals[f])))

    def vec_track(prop, path, rows):
        t = comp_b.add_track(unreal.MovieSceneDoubleVectorTrack); t.set_property_name_and_path(prop, path)
        t.set_num_channels_used(4)
        s = t.add_section(); s.set_range(0, N); chs = s.get_all_channels()
        for ci, ch in enumerate(chs[:4]):
            for f in range(N): _lin(ch.add_key(unreal.FrameNumber(f), float(rows[f][ci])))

    has_offset = any(any(c > 0 for c in fl) for fl in offset)
    has_gain = any(dim) or any(any(abs(g - 1.0) > 1e-6 for g in gf) for gf in gain)
    if any(sat):
        vec_track("ColorSaturation", "PostProcessSettings.ColorSaturation", [[1.0 - sat[f]] * 3 + [1.0] for f in range(N)])
    if has_offset:
        vec_track("ColorOffset", "PostProcessSettings.ColorOffset", [[min(0.9, offset[f][c]) for c in range(3)] + [0.0] for f in range(N)])
    if has_gain:
        vec_track("ColorGain", "PostProcessSettings.ColorGain",
                  [[max(0.1, gain[f][c] * (1.0 - 0.85 * dim[f])) for c in range(3)] + [1.0] for f in range(N)])
    if any(contrast):
        vec_track("ColorContrast", "PostProcessSettings.ColorContrast", [[1.0 + 0.8 * contrast[f]] * 3 + [1.0] for f in range(N)])
    if any(vig):
        # 探针标定:+0.8 会把整幅压黑只剩中心,改 0.4 + 0.3×强度,封顶 0.7
        float_track("VignetteIntensity", "PostProcessSettings.VignetteIntensity", [min(0.7, SCREEN_BASE["vignette"] + 0.3 * min(1.0, vig[f])) for f in range(N)])
    if any(bloom):
        float_track("BloomIntensity", "PostProcessSettings.BloomIntensity", [SCREEN_BASE["bloom"] * (1.0 + bloom[f]) for f in range(N)])
    if any(fringe):
        float_track("SceneFringeIntensity", "PostProcessSettings.SceneFringeIntensity", [min(5.0, fringe[f]) for f in range(N)])
    if any(punch):
        float_track("CurrentFocalLength", "CurrentFocalLength", [SCREEN_BASE["focal"] * (1.0 + punch[f]) for f in range(N)])
    for i, (eid, win, amp, freq, rot) in enumerate(shakes):
        dur = (win[1] - win[0]) / FPS
        gen = _make_shake_class(tools, f"CS_tb_{effect_id}_{i}", amp, freq, rot, dur, min(0.05, dur / 3), min(0.1, dur / 2))
        st = comp_b.add_track(unreal.MovieSceneCameraShakeTrack)
        sec = st.add_section(); sec.set_range(int(win[0]), int(win[1]))
        sd = sec.get_editor_property("shake_data")
        sd.set_editor_property("shake_class", gen); sd.set_editor_property("play_scale", 1.0)
        sec.set_editor_property("shake_data", sd)
    # 探针:Sequencer 时间膨胀轨(MovieSceneSlomoTrack 1→1/H→1)MRQ 认到了("Time Dilation was used")但没多渲帧,
    # 连渲模式下还只出了 12 帧 → 不走引擎,顿帧在出片阶段做:resolved 记 hit_stop=[k,H],队列 ffmpeg 前由
    # engine/ue_render/hold_frames.py 按报告把第 k 帧复制 H-1 次、后面顺延、截到 90 帧(画面上和引擎停表一样:连镜头抖动一起停)。
    S.update({"RadialStrength": radial, "RadialCX": [rcenter[0]] * N, "RadialCY": [rcenter[1]] * N,
              "ShockRadius": sradius, "ShockWidth": swidth, "ShockStrength": shock,
              "ShockCX": [scenter[0]] * N, "ShockCY": [scenter[1]] * N})
    pp_used = [k for k, vals in S.items() if any(abs(v - float(SCREEN_MPC_DEFAULTS.get(k, 0.0))) > 1e-9 for v in vals)]
    if pp_spec is not None:
        missing = [k for k in pp_used if k not in pp_spec["params"]]
        if missing:
            degrade("screen", f"后处理 {pp_spec['ver']} 没有参数 {missing},这些技法跳过")
        pp_used = [k for k in pp_used if k in pp_spec["params"]]
    if pp_used and scr_mpc is not None:
        mt = seq.add_track(unreal.MovieSceneMaterialParameterCollectionTrack)
        mt.set_editor_property("mpc", scr_mpc)
        sec = mt.add_section(); sec.set_range(0, N)
        tick = seq.get_tick_resolution(); disp = seq.get_display_rate()
        tpf = (tick.numerator / tick.denominator) / (disp.numerator / disp.denominator)
        for name, vals in S.items():
            if name not in pp_used:
                continue
            for f in range(N):
                sec.add_scalar_parameter_key(name, unreal.FrameNumber(int(round(f * tpf))), float(vals[f]))
        for chn in sec.get_all_channels():
            for key in chn.get_keys():
                try: key.set_interpolation_mode(unreal.RichCurveInterpMode.RCIM_LINEAR)
                except Exception: pass
    elif pp_used:
        degrade("screen", f"{pp_used[:4]} 需要 MPC_Screen,本次没建成,跳过")
    st_used = [k for k, vals in ST.items() if any(abs(v - float(STYLE_DEFAULTS.get(k, 0.0))) > 1e-9 for v in vals)]
    if st_used and style_mpc is not None:
        mt = seq.add_track(unreal.MovieSceneMaterialParameterCollectionTrack)
        mt.set_editor_property("mpc", style_mpc)
        sec = mt.add_section(); sec.set_range(0, N)
        tick = seq.get_tick_resolution(); disp = seq.get_display_rate()
        tpf = (tick.numerator / tick.denominator) / (disp.numerator / disp.denominator)
        for name in st_used:
            for f in range(N):
                sec.add_scalar_parameter_key(name, unreal.FrameNumber(int(round(f * tpf))), float(ST[name][f]))
        for chn in sec.get_all_channels():
            for key in chn.get_keys():
                try: key.set_interpolation_mode(unreal.RichCurveInterpMode.RCIM_LINEAR)
                except Exception: pass
    elif st_used:
        degrade("screen", f"{st_used[:4]} 需要 MPC_Style,本次没建成,跳过")
    if focus is not None:
        float_track("ManualFocusDistance", "FocusSettings.ManualFocusDistance", focus[0])
        float_track("CurrentAperture", "CurrentAperture", focus[1])
    log(f"screen 层:{len(screen)} 个元素,轨:sat={any(sat)} offset={has_offset} gain={has_gain} contrast={any(contrast)} vig={any(vig)} "
        f"bloom={any(bloom)} fringe={any(fringe)} punch={any(punch)} shakes={len(shakes)} stops={len(stops)} slows={len(slows)} radial={any(radial)} shock={any(shock)} pp={pp_used} style={st_used} focus={focus is not None}")
    return resolved


def build_sequence(tools, effect_id, placed, mpc, screen=None):
    seq_path = f"{SEQ_DIR}/seq_tb_{effect_id}_c0"
    replace_asset(seq_path)
    seq = tools.create_asset(f"seq_tb_{effect_id}_c0", SEQ_DIR, unreal.LevelSequence,
                             unreal.LevelSequenceFactoryNew())
    seq.set_display_rate(unreal.FrameRate(FPS, 1))
    seq.set_playback_start(0)
    seq.set_playback_end(N_FRAMES)

    need_mask = bool(screen) and screen_needs_mask(screen)                 # 热成像 / 描边 / 漫画 / 素描 / 水墨:人台与道具写 CustomDepth
    for item in placed:
        actor = item["actor"]
        if need_mask:
            for ac in [actor] + list(item.get("extra_actors", []) or []):
                try:
                    for comp in ac.get_components_by_class(unreal.PrimitiveComponent):
                        comp.set_render_custom_depth(True)
                except Exception as exc:
                    degrade("screen", f"CustomDepth 打开失败: {exc}")
        binding = seq.add_spawnable_from_instance(actor)
        if item.get("card_keys"):                            # 逐帧卡片资产,键原样打,不走运动块
            AX.add_card_keys(unreal, seq, binding, item["card_keys"][0], item["card_fps"], item["card_offset"])
            actor.destroy_actor()
            for k_extra, extra in enumerate(item.get("extra_actors", []) or []):
                b2 = seq.add_spawnable_from_instance(extra)
                AX.add_card_keys(unreal, seq, b2, item["card_keys"][k_extra + 1], item["card_fps"], item["card_offset"])
                extra.destroy_actor()
            continue
        # 变换轨的基准缩放必须读 actor 自己的(每个实例可能不同),
        # 不能用 item["scale"] —— 那会把小球水滴全覆盖成 100 cm 巨球(实测踩过)
        add_transform_keys(seq, binding, AX.merge_ext(item.get("motion", []), item.get("motion_ext")) if AGENT_EXT else item.get("motion", []),
                           actor.get_actor_location(), actor.get_actor_scale3d().x,
                           actor.get_actor_rotation(), actor.get_actor_scale3d(),
                           pivot=item.get("pivot_cm"), center=item.get("center_cm"), flow=item.get("flow_cm"))
        if item.get("light_env"):
            add_light_intensity_keys(seq, binding, item["light_env"])
        windows = item.get("spawn_windows") or []          # 逐 actor 生命窗口 [(t0,t1)|None,...],与 [actor]+extra_actors 对齐
        if windows:
            _apply_spawn_window(binding, windows[0])
        actor.destroy_actor()
        extra_motions = item.get("extra_motion") or []     # 逐 actor 的运动覆盖(环堆每环转速不同)
        for k_extra, extra in enumerate(item.get("extra_actors", []) or []):
            b2 = seq.add_spawnable_from_instance(extra)
            mot_k = extra_motions[k_extra] if k_extra < len(extra_motions) and extra_motions[k_extra] is not None else item.get("motion", [])
            add_transform_keys(seq, b2, AX.merge_ext(mot_k, item.get("motion_ext")) if AGENT_EXT else mot_k,
                               extra.get_actor_location(), extra.get_actor_scale3d().x,
                               extra.get_actor_rotation(), extra.get_actor_scale3d(),
                               pivot=item.get("pivot_cm"), center=item.get("center_cm"), flow=item.get("flow_cm"))
            if k_extra + 1 < len(windows):
                _apply_spawn_window(b2, windows[k_extra + 1])
            extra.destroy_actor()

    # MPC 时钟轨:TreeTime 0 → N_FRAMES/FPS 线性
    mpc_track = seq.add_track(unreal.MovieSceneMaterialParameterCollectionTrack)
    mpc_track.set_editor_property("mpc", mpc)
    sec = mpc_track.add_section()
    sec.set_range(0, N_FRAMES)
    # add_scalar_parameter_key 没有 time_unit 参数,吃的是 tick 分辨率(默认 24000/s)而不是显示帧;
    # 直接给 N_FRAMES 会把第二个键打在 0.004 s,TreeTime 开机就跳到终值定住(D0 首批 reveal 全冻就是它)
    tick = seq.get_tick_resolution()
    disp = seq.get_display_rate()
    ticks_per_frame = (tick.numerator / tick.denominator) / (disp.numerator / disp.denominator)
    sec.add_scalar_parameter_key("TreeTime", unreal.FrameNumber(0), 0.0)
    sec.add_scalar_parameter_key("TreeTime", unreal.FrameNumber(int(round(N_FRAMES * ticks_per_frame))),
                                 N_FRAMES / FPS)
    # 浮点通道默认三次插值 + auto 切线:两键的 0→3s 就成了缓入缓出的 S 曲线 —— 整个树时钟都被拉弯,
    # reveal 开头慢(实测纸缘 22→56 px/4f 加速,而变换轨的杆恒速 37.5)。必须改线性。
    for ch in sec.get_all_channels():
        for key in ch.get_keys():
            key.set_interpolation_mode(unreal.RichCurveInterpMode.RCIM_LINEAR)   # UE5.7: 单参数
    if AX.ASSET_SLOT and (AX.ASSET_TIME_MPCS or AX.ASSET_CURVES):                     # 资产槽:资产自带的时间参数集跟树时钟
        _tn, _tb = AX.add_asset_time_tracks(unreal, seq, N_FRAMES, FPS)
        REPORT.setdefault("agent_ext", []).extend(_tn)
        for _b in _tb:
            degrade("asset_slot", _b)

    location, rotation = camera_transform()
    cam = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.CineCameraActor, location, rotation)
    cine = cam.get_cine_camera_component()
    fb = cine.get_editor_property("filmback")
    fb.set_editor_property("sensor_width", 24.0); fb.set_editor_property("sensor_height", 24.0)
    cine.set_editor_property("filmback", fb)
    cine.set_editor_property("current_focal_length", 28.0)
    pps = cine.get_editor_property("post_process_settings")
    pps.set_editor_property("override_auto_exposure_min_brightness", True)
    pps.set_editor_property("override_auto_exposure_max_brightness", True)
    pps.set_editor_property("auto_exposure_min_brightness", 2.2)
    pps.set_editor_property("auto_exposure_max_brightness", 2.2)
    if AX.AGENT3:                                                          # agent3:没有画面层也开基础辉光
        pps.set_editor_property("override_bloom_intensity", True)
        pps.set_editor_property("bloom_intensity", SCREEN_BASE["bloom"])
    scr_mpc = None; pp_spec = None; style_mpc = None
    if screen:                                                             # SCREEN_PATCH:只在有画面层时才开这些 override
        pps.set_editor_property("override_color_saturation", True)
        pps.set_editor_property("override_color_offset", True)
        pps.set_editor_property("override_vignette_intensity", True)
        pps.set_editor_property("override_bloom_intensity", True)
        pps.set_editor_property("override_scene_fringe_intensity", True)
        pps.set_editor_property("vignette_intensity", SCREEN_BASE["vignette"])
        pps.set_editor_property("bloom_intensity", SCREEN_BASE["bloom"])
        pps.set_editor_property("scene_fringe_intensity", 0.0)
        # 第二批:压暗 / 偏色走 ColorGain,对比度走 ColorContrast(默认 1 → 开了 override 也不改画面)
        pps.set_editor_property("override_color_gain", True)
        pps.set_editor_property("override_color_contrast", True)
        pps.set_editor_property("color_gain", unreal.Vector4(1.0, 1.0, 1.0, 1.0))
        pps.set_editor_property("color_contrast", unreal.Vector4(1.0, 1.0, 1.0, 1.0))
        if screen_needs_focus(screen):                                     # 景深切换:手动对焦 + 对焦轨(apply_screen_layer 打键)
            try:
                fs = cine.get_editor_property("focus_settings")
                fs.set_editor_property("focus_method", unreal.CameraFocusMethod.MANUAL)
                fs.set_editor_property("manual_focus_distance", 800.0)
                cine.set_editor_property("focus_settings", fs)
                cine.set_editor_property("current_aperture", 22.0)
            except Exception as exc:
                degrade("screen", f"focus_shift 设手动对焦失败: {exc}")
        if screen_needs_pp(screen):                                        # 后处理材质只挂到用它的树
            try:
                pp_spec = screen_pp_spec(screen)
                scr_mpc = ensure_screen_mpc(tools, pp_spec)
                pp_mat = ensure_screen_pp(tools, scr_mpc, pp_spec)
                wb = pps.get_editor_property("weighted_blendables")
                arr = list(wb.get_editor_property("array") or [])
                item = unreal.WeightedBlendable()
                item.set_editor_property("weight", 1.0); item.set_editor_property("object", pp_mat)
                arr.append(item)
                wb.set_editor_property("array", arr)
                pps.set_editor_property("weighted_blendables", wb)
            except Exception as exc:
                degrade("screen", f"后处理材质挂相机失败: {type(exc).__name__}: {exc}")
                scr_mpc = None
        if screen_needs_style(screen):                                     # 屏幕风格化:第二张材质 M_PP_Style
            try:
                style_mpc = ensure_screen_mpc(tools, STYLE_SPEC)
                st_mat = ensure_screen_pp(tools, style_mpc, STYLE_SPEC)
                wb = pps.get_editor_property("weighted_blendables")
                arr = list(wb.get_editor_property("array") or [])
                item = unreal.WeightedBlendable()
                item.set_editor_property("weight", 1.0); item.set_editor_property("object", st_mat)
                arr.append(item)
                wb.set_editor_property("array", arr)
                pps.set_editor_property("weighted_blendables", wb)
            except Exception as exc:
                degrade("screen", f"风格化材质挂相机失败: {type(exc).__name__}: {exc}")
                style_mpc = None
    cine.set_editor_property("post_process_settings", pps)
    cb = seq.add_spawnable_from_instance(cam)
    comp_b = None
    if screen:
        try:
            comp_b = seq.add_possessable(cine)
            comp_b.set_parent(cb)
        except Exception as exc:
            degrade("screen", f"相机组件子绑定失败: {exc}")
            comp_b = None
    cam.destroy_actor()
    cut = seq.add_track(unreal.MovieSceneCameraCutTrack)
    cs = cut.add_section()
    cs.set_range(0, N_FRAMES)
    bid = unreal.MovieSceneObjectBindingID()
    bid.set_editor_property("guid", cb.get_id())
    cs.set_editor_property("camera_binding_id", bid)
    if screen and comp_b is not None:
        try:
            REPORT["screen"] = apply_screen_layer(tools, seq, comp_b, screen, effect_id, scr_mpc, pp_spec, style_mpc)
        except Exception as exc:
            degrade("screen", f"画面层打键失败: {type(exc).__name__}: {exc}")
    unreal.EditorAssetLibrary.save_asset(seq_path)
    return seq_path


# ---------------------------------------------------------------------------
# 元素分派
# ---------------------------------------------------------------------------
# RELATIONS_PATCH:父→子粒子绑定。
# Niagara 里常用 ParticleRead / SpawnParticlesFromOtherEmitter / 事件处理器做"子发射器长在父粒子上"。
# 本执行器不跑 Niagara 模拟,粒子是一批 Sequencer 里动画的静态网格实例,所以实现方式是:
# 父元素先落地并登记自己每个实例的位置,子元素**用父的实例点代替自己的拓扑采样点**。
# 只新增未实现词的行为,不改任何已实现词的渲染路径(否则现有训练对全部作废)。
INSTANCES = {}


def _parents_of(element):
    """RELATIONS_PATCH:该元素的父绑定列表 [{type, from}]。
    schema 4.3 的正式位置是**树顶层** relations:{type, source, target};main() 会把它按 target 摊到
    element["_rel_parents"]。元素级 relations 只作旧草稿的回退。"""
    out = list(element.get("_rel_parents") or [])
    for r in (element.get("relations") or []):
        if r.get("type") in ("spawns", "samples") and r.get("from"):
            out.append({"type": r["type"], "from": r["from"], "on": r.get("on")})
    return out


def order_by_relations(elements):
    """RELATIONS_PATCH:父必须先落地,子才能拿到父的实例点。稳定拓扑序,有环就按原序退回。"""
    ids = {e.get("id") for e in elements}
    deps = {}
    for e in elements:
        deps[e.get("id")] = {r.get("from") for r in _parents_of(e)
                             if r.get("type") in ("spawns", "samples") and r.get("from") in ids}
        if e.get("_conform_to") in ids:                                   # CONFORM:角色先落地
            deps[e.get("id")].add(e.get("_conform_to"))
    out, done = [], set()
    rest = list(elements)
    while rest:
        ready = [e for e in rest if deps[e.get("id")] <= done]
        if not ready:                      # 成环:按原序放完,relation_points 会各自记降级
            out.extend(rest)
            break
        for e in ready:
            out.append(e)
            done.add(e.get("id"))
        rest = [e for e in rest if e not in ready]
    return out


# ---- CONFORM(贴身特效贴合任意人形,换角色 / 转角度也对得上)----
# 树里 relations 写 {"type": "conforms", "source": <角色元素>, "target": <贴身元素>}。开关打开时:角色先落地,
# 贴身元素的点不再读烘好的 pcache(朝向写死,和侧身人台差 90°),改从场景里实际放着的角色网格三角面按面积采样,
# 带上角色的位置 / 朝向 / 缩放。关 = 旧行为(conforms 只当标注)。只支持静态网格;骨骼动画角色要走 Niagara 骨骼网格采样(未做)。
CONFORM = os.environ.get("VFX_CONFORM", "0") == "1" or AGENT_EXT          # AGENT_EXT:网格表面发射从人台真实网格采点
PLACED_ITEMS = {}


def conform_points(char_eid, n, seed=7):
    """从已落地的角色网格表面按面积均匀采 n 个点。返回 (UE cm 的 unreal.Vector 列表, 说明);失败返回 (None, 原因)。"""
    it = PLACED_ITEMS.get(char_eid)
    if not it or it.get("actor") is None:
        return None, f"贴合目标 {char_eid} 没有落地"
    comps = it["actor"].get_components_by_class(unreal.StaticMeshComponent)
    comps = [c for c in comps if c.static_mesh is not None]
    if not comps:
        return None, f"贴合目标 {char_eid} 不是静态网格(骨骼网格贴合未实现)"
    comp = comps[0]
    sm = comp.static_mesh
    T = comp.get_world_transform()
    tris, areas = [], []
    for s in range(max(1, sm.get_num_sections(0))):
        try:
            sec = unreal.ProceduralMeshLibrary.get_section_from_static_mesh(sm, 0, s)
        except Exception as exc:
            return None, f"读不到 {sm.get_name()} 的三角面: {exc}"
        verts, idx = sec[0], sec[1]
        W = [unreal.MathLibrary.transform_location(T, v) for v in verts]
        for k in range(0, len(idx) - 2, 3):
            a, b, c = W[idx[k]], W[idx[k + 1]], W[idx[k + 2]]
            ux, uy, uz = b.x - a.x, b.y - a.y, b.z - a.z
            vx, vy, vz = c.x - a.x, c.y - a.y, c.z - a.z
            cx, cy, cz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            ar = 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)
            if ar > 0:
                tris.append((a, b, c)); areas.append(ar)
    if not tris:
        return None, f"{sm.get_name()} 没有三角面"
    import random as _r, bisect as _b
    rnd = _r.Random(seed)
    cum, acc = [], 0.0
    for ar in areas:
        acc += ar; cum.append(acc)
    out = []
    for _ in range(int(n)):
        a, b, c = tris[min(_b.bisect_left(cum, rnd.random() * acc), len(tris) - 1)]
        r1, r2 = rnd.random(), rnd.random()
        if r1 + r2 > 1:
            r1, r2 = 1 - r1, 1 - r2
        out.append(unreal.Vector(a.x + r1 * (b.x - a.x) + r2 * (c.x - a.x),
                                 a.y + r1 * (b.y - a.y) + r2 * (c.y - a.y),
                                 a.z + r1 * (b.z - a.z) + r2 * (c.z - a.z)))
    return out, f"{sm.get_name()} {len(tris)} 面"


def ue_cm_to_unity(v):
    """tcp.unity_to_ue_cm 的反变换:UE (X 前, Y 右, Z 上) cm → Unity (x 右, y 上, z 前) m。"""
    return (v.y / 100.0, v.z / 100.0, -v.x / 100.0)


def record_instances(eid, pts_m):
    """登记某元素每个实例的位置(Unity 米)。父元素靠它把位置传给子元素。"""
    pts = [tuple(float(x) for x in p[:3]) for p in pts_m if p is not None]
    if pts:
        INSTANCES[eid] = pts


def relation_points(element, want):
    """RELATIONS_PATCH:元素若绑定了父,返回 want 个采样自父实例的位置;否则 None。

    on=death/collision/location -> 子生在父粒子所在处(父死时的位置,静态实例里就是父的位置);
    on=parent(ParticleRead)     -> 子跟着父粒子,同样落在父的位置上。
    两者在"位置"这一层是同一件事,差别在时序 —— 时序这一层本执行器还表达不了,如实记降级。
    """
    rels = _parents_of(element)
    for r in rels:
        if r.get("type") not in ("spawns", "samples"):
            continue
        src = r.get("from")
        pts = INSTANCES.get(src)
        if not pts:
            REPORT.setdefault("relations_annotation_only", []).append({"element": element.get("id", "?"), "type": "bind-fallback", "from": src})   # 父无实例点时按自身拓扑(作者手放的位置)渲染,不算降级
            continue
        out = []
        for k in range(max(int(want), 1)):
            out.append(pts[k % len(pts)])
        if r.get("on") in ("death", "collision", "location"):
            degrade(element.get("id", "?"),
                    f"relations.on={r['on']} 只落实了位置,触发时序未实现(子按自身包络出现)")
        return out
    return None


# UNSUPPORTED_PATCH:执行器实际实现了的结构词。不在表里的词会被各分支静默忽略,
# 于是树里写了、画面上没有,两边还都不报错 —— 这是最难查的一类失真,所以开编译时先点名。
SUPPORTED = {
    "topo": {"single_placement", "sphere", "hemisphere", "arc_circle", "ring_stack", "box", "cylinder",
             "torus", "mesh_surface", "point_cache_form", "spline_trajectory", "stroke_set", "bundle",
             "sequential", "cone", "line"},
    "rate": {"burst", "constant", "periodic_burst", "event_driven"},   # RELATIONS_PATCH
    "mot": {"turbulence", "force", "velocity_direction", "orbit", "gather_scatter", "projectile_arc",
            "transform_curve", "vat_baked", "conform_to_target", "flow_along_spline", "tumble",
            "reveal_progress", "drag"},
    "car": {"billboard", "mesh", "strip", "light", "point", "decal"},    # agent4:贴地贴花(开关关着时 decal 元素仍不落地,只是审计不再报"未实现")
    "app": {"uv_scroll", "flipbook", "dissolve", "fresnel", "distortion", "iridescent", "wetness",
            "polar_sweep", "color_ramp", "noise_mask", "flicker", "posterize"},
    "trig": {"loop", "burst", "event"},                                # RELATIONS_PATCH
}


def audit_unsupported(element):
    """UNSUPPORTED_PATCH:树里用了但执行器没实现的词 → 记降级,别让它静默消失。"""
    eid = element.get("id", "?")
    sp = element.get("spawn") or {}
    seen = []
    for x in sp.get("topology") or []:
        seen.append(("topo", x.get("technique")))
    rates = sp.get("rates") or []
    if len(rates) > 1:                              # rates[0] 之外的条目各分支都没读
        degrade(eid, f"spawn.rates 有 {len(rates)} 条,执行器只读第 1 条")
    for x in rates:
        seen.append(("rate", x.get("technique")))
    for m in element.get("motion") or []:
        seen.append(("mot", m.get("technique")))
    for c in element.get("carriers") or []:
        seen.append(("car", c.get("topology")))
        for t in ((c.get("appearance") or {}).get("techniques") or []):
            seen.append(("app", t.get("technique")))
    seen.append(("trig", (element.get("phase") or {}).get("trigger")))
    for kind, w in seen:
        if w and w not in SUPPORTED[kind]:
            degrade(eid, f"{kind}:{w} 执行器未实现,已忽略")
    for r in _parents_of(element):
        # RELATIONS_PATCH:spawns/samples 已实现(子生在父实例位置);其余关系词仍未实现
        if r.get("type") not in ("spawns", "samples"):
            REPORT.setdefault("relations_annotation_only", []).append({"element": eid, "type": r.get("type"), "from": r.get("from")})   # 标注类关系不算降级
    if element.get("_relations"):
        degrade(eid, "relations 未接上 from(源发射器解不出),已忽略")


def apply_gen_card_mics(tools, item, mat, effect_dir, eid, limit=256):
    """程序卡片:每片一个 MIC 子实例,把 idx / life0 / life1 写进去(卡片版变量 prog / col / a 由前导 hlsl 算)。返回换了几个槽。"""
    actors = [item.get("actor")] + list(item.get("extra_actors") or [])
    metas = item.get("card_meta") or []
    mel = unreal.MaterialEditingLibrary
    n = 0
    for k, a in enumerate(actors):
        if a is None:
            continue
        use = mat
        if k < limit:
            m = metas[k] if k < len(metas) else {}
            name = f"MIC_{eid}_c{k:03d}"
            replace_asset(f"{effect_dir}/{name}")
            mic = tools.create_asset(name, effect_dir, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
            mic.set_editor_property("parent", mat)
            life = m.get("life") or [0.0, 3.0]
            mel.set_material_instance_scalar_parameter_value(mic, "idx", float(m.get("idx") or 0.0))
            mel.set_material_instance_scalar_parameter_value(mic, "life0", float(life[0]))
            mel.set_material_instance_scalar_parameter_value(mic, "life1", float(life[1]))
            unreal.EditorAssetLibrary.save_asset(f"{effect_dir}/{name}")       # 渲染是另一个 UE 进程,不存盘就退成默认黑材质(实测)
            use = mic
        for c in a.get_components_by_class(unreal.StaticMeshComponent):
            for i in range(max(1, c.get_num_materials())):
                c.set_material(i, use)
                n += 1
    return n


def place_element(tools, masters, element, effect_dir):
    eid = element["id"]
    audit_unsupported(element)                                        # UNSUPPORTED_PATCH
    carrier = element["carriers"][0]
    car = carrier["topology"]
    role = element.get("role")
    sp = element.get("spawn") or {}
    topo = sp.get("topology") or []
    topo_t = topo[0]["technique"] if topo else "single_placement"
    tparams = (topo[0].get("params") if topo else None) or {}
    if EXEC_V2 and topo_t in TOPO_APPROX and (car == "mesh" or (car == "billboard" and topo_t != "point_cache_form"))             and not (AGENT_EXT and topo_t in ("mesh_surface", "skinned_surface") and AX_SURF.get("pts")):   # TOPO_V2:近似要显式记降级(卡片的点云形是真实现)
        degrade(element.get("id", "?"), f"spawn.topology={topo_t} {TOPO_APPROX[topo_t]}")
    pos = tparams.get("position") or tparams.get("center") or [0.0, 1.0, 0.0]
    # 树里位置是 Unity 米(Y-up);全编译器统一走 tcp.unity_to_ue_cm(x=-z, y=x, z=y),
    # 与点云/贝塞尔同一套映射(此前 mesh 分支用 x,z->y,y->z,与点云不一致,眼睛因此飞到边上)
    loc = tcp.unity_to_ue_cm((float(pos[0]), float(pos[1]), float(pos[2])), WORLD_SCALE_CM)
    scale = float((carrier.get("params") or {}).get("scale", 0.5))
    env = (element.get("phase") or {}).get("envelope") or {}
    record = {"id": eid, "role": role, "carrier": car, "topology": topo_t, "made": None}

    def pick_master(appearance):
        lighting = (appearance or {}).get("lighting", "unlit")
        blend = (appearance or {}).get("blend", "additive")
        if AGENT_EXT and car in ("mesh", "strip") and AX.wants_mesh_ax(appearance) and \
                not any("sphere_cutout_radius_m" in (t.get("params") or {}) for t in (appearance or {}).get("techniques", []) or []):
            kind = ("opaque" if blend in ("opaque", "masked") and car == "mesh" else
                    "lit" if lighting in ("lit", "smoke_lit", "six_way", "wet_lit", "subsurface") else
                    "additive" if blend == "additive" else "alpha")
            if f"{kind}_ax" not in masters:                         # AGENT_EXT:极坐标扫描版(按需建,原母材质不动)
                masters[f"{kind}_ax"] = build_master(tools, masters["_mpc"], kind, ax=True)
            return masters[f"{kind}_ax"], kind
        if blend in ("opaque", "masked") and car == "mesh":
            cutout = any("sphere_cutout_radius_m" in (t.get("params") or {})
                         for t in (appearance or {}).get("techniques", [])
                         if t.get("technique") == "noise_mask")
            kind = "opaque_sphere_cutout_v1" if cutout else "opaque"
            if kind not in masters:
                masters[kind] = build_master(tools, masters["_mpc"], "opaque", spatial_cutout=cutout)
            return masters[kind], kind
        if any("sphere_cutout_radius_m" in (t.get("params") or {}) for t in (appearance or {}).get("techniques",[]) if t.get("technique")=="noise_mask"):
            if lighting!="unlit":
                raise ValueError("Spatial smoke cutout v1 currently supports unlit cards only")
            kind="additive" if blend=="additive" else "alpha"
            return build_master(tools,masters["_mpc"],kind,spatial_cutout=True),kind+"_sphere_cutout_v1"
        if lighting in ("lit", "smoke_lit", "six_way", "wet_lit", "subsurface"):
            return masters["lit"], "lit"
        return (masters["additive"], "additive") if blend == "additive" else (masters["alpha"], "alpha")

    def spawn_mesh_actor(mesh, mic, location, rotation, s):
        actor = unreal.EditorLevelLibrary.spawn_actor_from_class(
            unreal.StaticMeshActor, location, rotation)
        actor.static_mesh_component.set_static_mesh(mesh)
        if mic is not None:
            actor.static_mesh_component.set_material(0, mic)
        actor.static_mesh_component.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
        actor.set_actor_scale3d(unreal.Vector(s, s, s))
        return actor

    # ---- agent4:贴地贴花(载体 topology=decal)。DecalActor 朝下投影到地面 / 道具 / 人台脚下,材质 = Mask 贴图 × 颜色 × 包络 ----
    if AX.AGENT4 and car == "decal":
        appr = carrier.get("appearance") or {}
        ap = appr.get("params") or {}
        cp = carrier.get("params") or {}
        techs = {t.get("technique"): (t.get("params") or {}) for t in (appr.get("techniques") or [])}
        tex_ref = (techs.get("noise_mask") or {}).get("texture") or (techs.get("dissolve") or {}).get("texture") or cp.get("texture") or "bank:magic_circle"
        tex_src = resolve_texture_ref(tex_ref, f"{_eff()}/{eid}")
        tex_abs = tex_src if os.path.isabs(tex_src) else (os.path.join(REPO_ROOT, tex_src) if os.path.exists(os.path.join(REPO_ROOT, tex_src)) else os.path.join(NOISE_DIR, tex_src))
        tex = import_tex_cached(tools, tex_abs, f"T_tb_{_eff()}_{eid}_decal")
        if tex is None:
            degrade(eid, f"贴花贴图导入失败 {tex_ref}")
            return None, record
        if "_decal" not in masters:
            masters["_decal"] = AX.build_decal_master(unreal, tools, masters["_mpc"], MAT_DIR)
        mic_path = f"{effect_dir}/MIC_{eid}_decal"
        replace_asset(mic_path)
        mic = tools.create_asset(f"MIC_{eid}_decal", effect_dir, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        mic.set_editor_property("parent", masters["_decal"])
        mel = unreal.MaterialEditingLibrary
        mel.set_material_instance_texture_parameter_value(mic, "Mask", tex)
        r_, g_, b_ = _hex_rgb(ap.get("color", "#ffb060"))
        mel.set_material_instance_vector_parameter_value(mic, "Color", unreal.LinearColor(r_ / 255.0, g_ / 255.0, b_ / 255.0, 1.0))
        _dur = {k: max(float(env.get(k, 0.0) or 0.0), 0.0) for k in ("appearance", "climax", "sustain", "dissipation")}
        if sum(_dur.values()) <= 0.0:
            _dur = {"appearance": 0.15, "climax": 0.2, "sustain": 1.8, "dissipation": 0.6}
        for nm, v in (("Start", float(env.get("start", 0.0) or 0.0)), ("A", max(_dur["appearance"], 0.03)), ("C", _dur["climax"]), ("S", _dur["sustain"]),
                      ("D", max(_dur["dissipation"], 0.03)), ("Rot", float(cp.get("rotation", 0.0) or 0.0)),
                      ("RotSpeed", float(cp.get("rot_speed", 0.0) or 0.0)), ("Expand", float(cp.get("expand_from", 1.0) or 1.0)),
                      ("Intensity", float(ap.get("intensity", 2.0) or 2.0)), ("Opacity", float(cp.get("opacity", 1.0) or 1.0))):
            mel.set_material_instance_scalar_parameter_value(mic, nm, float(v))
        unreal.EditorAssetLibrary.save_asset(mic_path)
        size_m = float(cp.get("size", cp.get("radius", 0.75) * 2.0 if cp.get("radius") is not None else 1.5) or 1.5)
        half = max(size_m * 100.0 / 2.0, 5.0)
        dloc = unreal.Vector(loc.x, loc.y, max(loc.z, 0.0) + 30.0)
        actor = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.DecalActor, dloc, unreal.Rotator(0.0, 0.0, 0.0))
        comp = actor.get_components_by_class(unreal.DecalComponent)[0]
        comp.set_editor_property("decal_size", unreal.Vector(max(60.0, half), half, half))
        comp.set_decal_material(mic)
        comp.set_editor_property("sort_order", int(cp.get("sort_order", 10) or 10))
        actor.set_actor_scale3d(unreal.Vector(1.0, 1.0, 1.0))
        actor.set_actor_rotation(unreal.Rotator(roll=0.0, pitch=-90.0, yaw=float(cp.get("yaw", 0.0) or 0.0)), False)
        record_instances(eid, [tuple(float(x) for x in pos)])
        RESOLVED_MICS[f"DECAL_{eid}"] = {"texture": tex_ref, "size_m": size_m, "color": ap.get("color"), "envelope": dict(env)}
        record.update({"made": "decal", "material": mic_path, "size_m": size_m})
        REPORT.setdefault("agent_ext", []).append(f"{eid}: agent4 贴地贴花 {size_m:.2f} m,贴图 {tex_ref}")
        return {"actor": actor, "motion": [m for m in element.get("motion", []) if m.get("technique") in ("transform_curve", "drift")], "scale": 1.0}, record

    # ---- agent4:角色表面效果(role=target_overlay 或 carrier.params.overlay_target):材质按网格元素照常建,贴到目标网格的 overlay 槽 ----
    if AX.AGENT4 and car == "mesh" and (role == "target_overlay" or (carrier.get("params") or {}).get("overlay_target")):
        appr = carrier.get("appearance") or {}
        ap_ = appr.get("params") or {}
        techs_ = {t.get("technique"): (t.get("params") or {}) for t in (appr.get("techniques") or [])}
        _cmo = ap_.get("custom_material") if isinstance(ap_.get("custom_material"), dict) else appr.get("custom_material") if isinstance(appr.get("custom_material"), dict) else None
        if _cmo:
            spec = dict(_cmo)
        else:                                                                  # 按普通外观合成一份:颜色 × 强度 + 菲涅耳边 + 遮罩
            spec = {"blend": str(appr.get("blend", "additive")), "emissive": str(ap_.get("color", "#ffffff")),
                    "emissive_intensity": float(ap_.get("intensity", 2.0) or 2.0), "opacity": float(ap_.get("opacity", 1.0) or 1.0)}
            fz_ = techs_.get("fresnel")
            if fz_ is not None:
                spec["fresnel"] = {"color": str(ap_.get("color_to", ap_.get("color", "#ffffff"))), "intensity": float(fz_.get("strength", 1.5) or 1.5),
                                   "power": float(fz_.get("power", 2.5) or 2.5)}
            _mt = (techs_.get("noise_mask") or {}).get("texture") or (techs_.get("dissolve") or {}).get("texture")
            if _mt:
                spec["mask"] = _mt
            if techs_.get("uv_scroll") and isinstance((techs_.get("uv_scroll") or {}).get("speed"), (list, tuple)):
                spec["scroll"] = list(techs_["uv_scroll"]["speed"])[:2]
        spec.setdefault("push_cm", float((carrier.get("params") or {}).get("push_cm", 1.5) or 1.5))
        target = (carrier.get("params") or {}).get("overlay_target") or ((element.get("motion") or [{}])[0].get("params") or {}).get("target") or "human_dummy"
        AX.OVERLAYS.append((eid, spec, str(target), dict(env)))
        record.update({"made": "overlay(pending)", "target": str(target), "custom": bool(_cmo)})
        return None, record

    # ---- 逐帧卡片动画资产(卡片关键帧文件,资产槽开着才认)----
    _ck = AX.card_keys_asset(element) if AX.ASSET_SLOT else None
    if _ck is not None:
        if _ck.get("error"):
            degrade(eid, _ck["error"])
            return None, record
        _actors, _keys, _miss = [], [], set()
        _cmeta = []
        _own_mic = None
        if _ck.get("gen"):                                    # 程序卡片:整组共用这个元素自己的材质(appearance 照常;custom_material 在后面整体换上)
            try:
                _gm, _gk = pick_master(carrier.get("appearance"))
                _gp, _gst, _glut, _gun = technique_params(carrier, env, effect_dir, motion=element.get("motion", []), prim="plane")
                for _u in _gun:
                    degrade(eid, f"appearance.technique {_u} 未映射到 M_VFX_Tree")
                _own_mic = make_mic(tools, _gm, f"MIC_{eid}", _gp, _gst, _glut, effect_dir)
                record["master"] = _gk
            except Exception as _gex:
                degrade(eid, f"程序卡片的材质没建成,用默认材质: {type(_gex).__name__}: {str(_gex)[:160]}")
        for _c in _ck["cards"]:
            if _c.get("mesh") == "quad":
                _m = tcp.make_facing_quad_mesh(tools, MESH_DIR, "SM_quad_yz_v2")
            else:
                _m = unreal.EditorAssetLibrary.load_asset(_c.get("mesh") or "/Engine/BasicShapes/Plane.Plane")
            _mt = unreal.EditorAssetLibrary.load_asset(_c["material"]) if _c.get("material") else _own_mic
            if _m is None or (_c.get("material") and _mt is None):
                _miss.add(str(_c.get("material") or _c.get("mesh")))
                continue
            _l = _c.get("location") or [0.0, 0.0, 0.0]; _r = _c.get("rotation") or [0.0, 0.0, 0.0]; _s = _c.get("scale") or [1.0, 1.0, 1.0]
            _a = spawn_mesh_actor(_m, _mt, unreal.Vector(float(_l[0]), float(_l[1]), float(_l[2])),
                                  unreal.Rotator(float(_r[0]), float(_r[1]), float(_r[2])), 1.0)
            _a.set_actor_scale3d(unreal.Vector(float(_s[0]), float(_s[1]), float(_s[2])))
            _actors.append(_a); _keys.append(_c.get("keys") or {})
            _cmeta.append({"life": _c.get("life"), "idx": _c.get("idx")})
        if _miss:
            degrade(eid, f"card_keys 资产缺 {len(_miss)} 项(网格 / 材质加载不到): {sorted(_miss)[:3]}")
        if not _actors:
            degrade(eid, "card_keys 资产里没有可建的卡片")
            return None, record
        record.update({"made": f"{'gen-cards' if _ck.get('gen') else 'card-keys'} x{len(_actors)}", "asset": _ck["path"]})
        if _ck.get("gen"):
            REPORT.setdefault("asset_slot", []).append(f"{eid}: 程序卡片 {len(_actors)} 片(gen: 代码算的关键帧,共用本元素外观)")
        else:
            REPORT.setdefault("asset_slot", []).append(f"{eid}: 逐帧卡片动画 {len(_actors)} 片(原生关键帧原样,fps {_ck['fps']},平移 {_ck['offset_s']} s)")
        return {"actor": _actors[0], "motion": [], "scale": 1.0, "extra_actors": _actors[1:],
                "card_keys": _keys, "card_fps": _ck["fps"], "card_offset": _ck["offset_s"],
                "card_meta": (_cmeta if _ck.get("gen") else None)}, record

    # ---- 六向光照烟卡片环(A5 原型:传送门烟环)----
    six_assets = [a for a in (element.get("assets") or []) if a.get("kind") == "six_way_lightmap"]
    lighting_kind = (carrier.get("appearance") or {}).get("lighting")
    if car == "billboard" and (six_assets or lighting_kind == "six_way"):
        if not six_assets:
            degrade(eid, "lighting=six_way 但没有 six_way_lightmap 资产")
            return None, record
        asset = six_assets[0]
        meta = asset.get("meta") or {}
        folder = meta.get("folder")
        if folder and not os.path.isabs(folder):
            folder = os.path.join(REPO_ROOT, folder)
        members = asset.get("members") or []
        files = [os.path.join(folder, m) for m in members if folder] if folder else []
        low = [f.lower() for f in files]
        tex_a_src = next((f for f, l in zip(files, low) if l.endswith(("_a.tga", "_a.png", "_p.tga", "_p.png"))), None)
        tex_b_src = next((f for f, l in zip(files, low) if l.endswith(("_b.tga", "_b.png", "_n.tga", "_n.png"))), None)
        if len(files) == 1:
            # 单页翻页烟(非六向对):同一张喂 TexA/TexB,RGB 兼作光照响应 —— 换资产扰动的合法退化
            tex_a_src = tex_b_src = files[0]
        if not tex_a_src or not tex_b_src or not os.path.exists(tex_a_src) or not os.path.exists(tex_b_src):
            degrade(eid, f"six_way 两张 lightmap 找不到: {tex_a_src} / {tex_b_src}")
            return None, record
        tag = effect_dir.split("/")[-1]
        tex_a = import_linear_texture(tools, tex_a_src, f"T_tb_{tag}_{eid}_sixA")
        tex_b = import_linear_texture(tools, tex_b_src, f"T_tb_{tag}_{eid}_sixB")
        master = build_sixway_master(tools, masters["_mpc"], tex_a, tex_b)
        # 卡片位置:arc_circle 环上均匀撒 + 抖动;数量取 burst count,默认 48
        rate = (sp.get("rates") or [{}])[0]
        count = int(rate.get("count", 48))
        radius_m = float(tparams.get("radius", 1.4))
        center = tparams.get("center", [0.0, 1.5, 0.0])
        thickness = float(tparams.get("thickness", 0.35))
        import random as _r
        rnd = _r.Random(11)
        pts = []
        for k in range(count):
            if topo_t in ("sphere", "hemisphere", "box"):
                # 烟体积:球内均匀撒卡片(官方 Volumetric = 一团被内部灯照亮的黑烟)
                u, v = rnd.random(), rnd.random()
                th, ph = 2 * math.pi * u, math.acos(2 * v - 1)
                rr = radius_m * rnd.random() ** (1.0 / 3.0)
                px = center[0] + rr * math.sin(ph) * math.cos(th)
                py = center[1] + (abs(rr * math.cos(ph)) if topo_t == "hemisphere" else rr * math.cos(ph))
                pz = center[2] + rr * math.sin(ph) * math.sin(th)
            else:
                a = 2.0 * math.pi * (k + rnd.random() * 0.6) / count
                rr = radius_m + (rnd.random() - 0.5) * thickness
                # 环正对相机:在 Unity 的 x-y 面上(x=屏幕横向, y=竖向),z 只给一点厚度
                px = center[0] + rr * math.cos(a)
                py = center[1] + rr * math.sin(a)
                pz = center[2] + (rnd.random() - 0.5) * thickness * 0.6
            pts.append(tcp.unity_to_ue_cm((px, py, pz)))
        pts = _unflatten_pts(pts, eid)
        mesh, n = tcp.make_point_cloud_mesh(tools, MESH_DIR, f"SM_{_eff()}_cards_{eid}", pts)
        if AX.AGENT2 and n < 4:                                             # agent2:一两片卡的退化网格包围盒是零体积会被剔除,撑开
            _ext = unreal.Vector(300.0, 300.0, 300.0)
            mesh.set_editor_property("positive_bounds_extension", _ext)
            mesh.set_editor_property("negative_bounds_extension", _ext)
            unreal.EditorAssetLibrary.save_loaded_asset(mesh)
        env = (element.get("phase") or {}).get("envelope") or {}
        start = float(env.get("start", 0.0))
        total = sum(float(env.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation")) or 3.0
        size_cm = float((carrier.get("params") or {}).get("size", 1.1)) * 100.0
        fb = meta.get("flipbook", "8x8")
        cols, rows = (int(x) for x in fb.lower().split("x"))
        core_m = meta.get("core_light_m", center)
        core_cm = tcp.unity_to_ue_cm(tuple(float(x) for x in core_m))
        torch = meta.get("torch_dir", [0.15, -1.0, 0.0])          # Unity 系:向下
        torch_ue = tcp.unity_to_ue_cm(tuple(float(x) for x in torch), 1.0)
        mic_path = f"{effect_dir}/MIC_{eid}"
        replace_asset(mic_path)
        mic = tools.create_asset(f"MIC_{eid}", effect_dir, unreal.MaterialInstanceConstant,
                                 unreal.MaterialInstanceConstantFactoryNew())
        mic.set_editor_property("parent", master)
        mel = unreal.MaterialEditingLibrary
        mel.set_material_instance_texture_parameter_value(mic, "TexA", tex_a)
        mel.set_material_instance_texture_parameter_value(mic, "TexB", tex_b)
        motions = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", [])}
        tumble = float(motions.get("tumble", {}).get("speed", 0.35))
        drift = float(motions.get("turbulence", {}).get("strength", 0.06)) * 100.0
        for nm, v in (("P4", (start, total, 0.0)),
                      ("P5", (size_cm, drift, tumble)),
                      ("P6", (float(meta.get("core_light_radius_m", 2.2)) * 100.0, 1.0, 0.0)),
                      ("P7", (float(cols), float(rows), float(meta.get("fps", 18)))),
                      ("TorchDirWS", (torch_ue.x, torch_ue.y, torch_ue.z)),
                      ("TorchColor", tuple(meta.get("torch_color", [2.4, 1.1, 0.35]))),
                      ("CoreCenterWS", (core_cm.x, core_cm.y, core_cm.z)),
                      ("CoreColor", tuple(meta.get("core_color", [1.6, 2.6, 5.0]))),
                      ("AmbientColor", tuple(meta.get("ambient", [0.10, 0.11, 0.14])))):
            mel.set_material_instance_vector_parameter_value(mic, nm, unreal.LinearColor(v[0], v[1], v[2], 1.0))
        unreal.EditorAssetLibrary.save_asset(mic_path)
        actor = spawn_mesh_actor(mesh, mic, unreal.Vector(0.0, 0.0, 0.0), unreal.Rotator(0.0, 0.0, 0.0), 1.0)
        actor.static_mesh_component.set_editor_property("bounds_scale", 6.0)
        RESOLVED_MICS[f"MIC_{eid}"] = {"master": "M_VFX_SixWay", "blend_effective": "translucent, six-way lit",   # RESOLVED_PATCH
                                       "raw": {"P4": [start, total, 0.0], "P5": [size_cm, drift, tumble],
                                               "P6": [float(meta.get("core_light_radius_m", 2.2)) * 100.0, 1.0, 0.0],
                                               "P7": [float(cols), float(rows), float(meta.get("fps", 18))]},
                                       "textures": [_rel(tex_a_src), _rel(tex_b_src)]}
        record.update({"made": f"sixway-cards x{n}", "material": mic_path,
                       "asset": [tex_a_src, tex_b_src]})
        return {"actor": actor, "motion": [], "scale": 1.0}, record

    # ---- 采样形态:SDF 表面点 / pcache 点 → 点云网格 + 点云材质(A6 原型)----
    form_assets = [a for a in (element.get("assets") or [])
                   if a.get("kind") in ("point_cache", "texture") and
                   (a.get("meta") or {}).get("format") in ("unity_pcache", "unity_vf_sdf")]
    if car == "billboard" and (topo_t == "point_cache_form" or form_assets):
        if not form_assets:
            degrade(eid, "point_cache_form 但没有可读的 pcache / sdf 资产")
            return None, record
        asset = form_assets[0]
        meta = asset.get("meta") or {}
        src = meta.get("file")
        if src and not os.path.isabs(src):
            src = os.path.join(REPO_ROOT, src)
        if not src or not os.path.exists(src):
            degrade(eid, f"形态资产文件不存在: {src}")
            return None, record
        fmt = meta.get("format")
        center = meta.get("center_m", [0.0, 0.0, 0.0])
        rot_y = float(meta.get("rotate_y_deg", 0.0))
        box = float(meta.get("box_size_m", 4.0))
        max_pts = int(meta.get("max_points", 20000))
        rate0 = (sp.get("rates") or [{}])[0]
        want = int(rate0.get("count", 0)) or None
        if want:
            max_pts = min(max_pts, want)          # 表面发射:按树的 count 子采样表面点
        _cpts = None
        if CONFORM and element.get("_conform_to"):                         # CONFORM:从角色网格表面现采
            _cpts, _cinfo = conform_points(element["_conform_to"], max_pts)
            if _cpts is None:
                degrade(eid, f"conforms 贴合失败,退回 pcache: {_cinfo}")
            else:
                record["conform"] = {"to": element["_conform_to"], "points": len(_cpts), "mesh": _cinfo}
        if _cpts is not None:
            pts_world = _cpts
            _zs = [v.z for v in pts_world]
            _z0, _z1 = min(_zs), max(_zs)
            hs = [(v.z - _z0) / max(_z1 - _z0, 1e-6) for v in pts_world]
            info = (len(pts_world),)
        else:
            if fmt == "unity_vf_sdf":
                pts_local, info = tcp.sdf_surface_points(src, box_size=box, shell=float(meta.get("shell", 0.03)),
                                                         max_points=max_pts)
            else:
                pts_local = tcp.load_pcache(src, max_points=max_pts)
                info = (len(pts_local),)
            pts_world, hs = [], []
            ys = [p[1] for p in pts_local] or [0.0]
            ymin, ymax = min(ys), max(ys)
            for p in pts_local:
                q = tcp.rotate_y_deg(p, rot_y) if rot_y else p
                q = (q[0] + center[0], q[1] + center[1], q[2] + center[2])
                pts_world.append(tcp.unity_to_ue_cm(q))
                hs.append((p[1] - ymin) / max(ymax - ymin, 1e-6))
        pts_world = _unflatten_pts(pts_world, eid)
        mesh, n = tcp.make_point_cloud_mesh(tools, MESH_DIR, f"SM_{_eff()}_points_{eid}", pts_world, hs)
        zs = [p.z for p in pts_world] or [0.0]
        zmin_cm, zrange_cm = min(zs), max(max(zs) - min(zs), 1.0)
        if AX.AGENT2:
            zmin_cm -= 1.0        # agent2:最低那张卡 h=0 → fadeBottom=smoothstep(0,0,0) 未定义(单片卡整张消失),下移 1 cm 避开
        app = carrier.get("appearance") or {}
        colors = {}
        for tech in app.get("techniques", []) or []:
            for k in ("color", "color_to"):
                if k in (tech.get("params") or {}):
                    colors.setdefault(k, tech["params"][k])
        for k in ("color", "color_to"):
            if k in (app.get("params") or {}):
                colors.setdefault(k, app["params"][k])
        if "color" in colors:
            c0 = _hex_rgb(colors["color"]); c1 = _hex_rgb(colors.get("color_to", colors["color"]))
            lut_png = os.path.join(REPO_ROOT, "data", "gt", "d0", "luts_gen",
                                   f"lut_{effect_dir.split('/')[-1]}_{eid}.png")
            write_gradient_lut(lut_png, c0, c1)
        else:
            lut_png = "lut_fire.png"
        gather = meta.get("gather_from_m")
        gather_cm = tcp.unity_to_ue_cm(tuple(float(x) for x in gather)) if gather else unreal.Vector(0.0, 0.0, 0.0)
        motions = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", [])}
        env = (element.get("phase") or {}).get("envelope") or {}
        start = float(env.get("start", 0.0))
        gather_dur = float(motions.get("gather_scatter", {}).get("duration", 1.5))
        spread = float(motions.get("gather_scatter", {}).get("spread", 0.8))
        if "gather_scatter" not in motions:
            gather_dur, spread, start = 0.05, 0.0, -5.0     # 不聚拢:一开始就在位
        jitter = float(motions.get("turbulence", {}).get("strength", 0.03)) * 100.0
        size_cm = float((carrier.get("params") or {}).get("size", 0.06)) * 100.0
        intensity = float((app.get("params") or {}).get("intensity", 1.0)) * 3.0
        # 表面发射:velocity_direction up/down → 每粒按寿命循环地从表面点升离(官方 Fire/AshesSampling 结构)
        _mots = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", [])}
        _up = float(_mots.get("velocity_direction", {}).get("up", 0.0))
        _dn = float(_mots.get("velocity_direction", {}).get("down", 0.0))
        _rise = (_up - _dn) * 100.0
        _life = float(rate0.get("lifetime", 1.2))
        _wander = float(_mots.get("turbulence", {}).get("strength", 0.0)) * 60.0
        _scatter = 1.0 if str(motions.get("gather_scatter", {}).get("mode", "gather")) in ("scatter", "disperse", "dissolve") else 0.0
        mic = make_points_mic(tools, masters["points"], f"MIC_{eid}", effect_dir, lut_png,
                              (start, gather_dur, spread, _scatter), (size_cm, jitter, 0.15),
                              (float(meta.get("fade_bottom", 0.12)), zmin_cm, zrange_cm), gather_cm, intensity,
                              p7=((_rise, _life, _wander) if _rise != 0.0 else (0.0, 1.0, 0.0)),
                              extra_vecs=_pcache_env_vecs(element) if AX.AGENT2 else None)   # agent2:点云卡片也受元素时间窗
        actor = spawn_mesh_actor(mesh, mic, unreal.Vector(0.0, 0.0, 0.0), unreal.Rotator(0.0, 0.0, 0.0), 1.0)
        # 退化四边形的包围盒是零面积点集,材质展开后可能被剔除:把包围盒放大
        actor.static_mesh_component.set_editor_property("bounds_scale", 4.0)
        record.update({"made": f"points x{n}", "asset": src, "format": fmt, "material": mic.get_path_name()})
        return {"actor": actor, "motion": [], "scale": 1.0}, record

    # ---- 折线闪电:strip + line(两端点)或 strip + mesh_surface(表面随机点对,官方 ElectricitySampling 结构)----
    if car == "strip" and topo_t in ("line", "mesh_surface"):
        import random as _r
        rnd = _r.Random(9)
        n_bolts = int(tparams.get("bolts", 5))
        pairs = []
        if topo_t == "line":
            a = tparams.get("from", [-0.5, 1.0, 0.0])
            b = tparams.get("to", [0.5, 1.5, 0.0])
            # to_spread / from_spread:每道终点/起点在球内随机偏移(等离子球:球心 → 壳上随机点;落雷:天上随机点 → 地面)
            ts = float(tparams.get("to_spread", 0.0)); fs = float(tparams.get("from_spread", 0.0))
            for k in range(n_bolts):
                aa = [float(a[i]) + fs * (2.0 * rnd.random() - 1.0) for i in range(3)]
                bb = [float(b[i]) + ts * (2.0 * rnd.random() - 1.0) for i in range(3)]
                if ts > 0 and tparams.get("to_on_sphere"):
                    # 终点落在以 to 为心、半径 to_spread 的球面上(等离子球贴壳)
                    d = [bb[i] - float(b[i]) for i in range(3)]
                    n = math.sqrt(sum(x * x for x in d)) or 1.0
                    bb = [float(b[i]) + d[i] / n * ts for i in range(3)]
                pairs.append((tcp.unity_to_ue_cm(tuple(aa)), tcp.unity_to_ue_cm(tuple(bb))))
        else:
            pc_assets = [x for x in (element.get("assets") or [])
                         if x.get("kind") == "point_cache" and (x.get("meta") or {}).get("file")]
            if not pc_assets:
                degrade(eid, "mesh_surface 闪电缺 point_cache 资产")
                return None, record
            meta_pc = pc_assets[0]["meta"]
            pts_u = tcp.load_pcache(meta_pc["file"] if os.path.isabs(meta_pc["file"]) else os.path.join(REPO_ROOT, meta_pc["file"]), max_points=4000)
            c0 = meta_pc.get("center_m", [0.0, 0.0, 0.0])
            if CONFORM and element.get("_conform_to"):                     # CONFORM:点对取自角色网格表面(世界坐标,不再加 center)
                _cpts, _cinfo = conform_points(element["_conform_to"], 4000)
                if _cpts is None:
                    degrade(eid, f"conforms 贴合失败,退回 pcache: {_cinfo}")
                else:
                    pts_u = [ue_cm_to_unity(v) for v in _cpts]; c0 = [0.0, 0.0, 0.0]
                    record["conform"] = {"to": element["_conform_to"], "points": len(_cpts), "mesh": _cinfo}
            dmin = float(tparams.get("pair_dist_min", 0.25))
            dmax = float(tparams.get("pair_dist_max", 0.7))
            tries = 0
            while len(pairs) < n_bolts and tries < 600:
                tries += 1
                p1 = pts_u[rnd.randrange(len(pts_u))]
                p2 = pts_u[rnd.randrange(len(pts_u))]
                d = math.sqrt(sum((p1[i] - p2[i]) ** 2 for i in range(3)))
                if dmin <= d <= dmax:
                    pairs.append((tcp.unity_to_ue_cm((p1[0] + c0[0], p1[1] + c0[1], p1[2] + c0[2])),
                                  tcp.unity_to_ue_cm((p2[0] + c0[0], p2[1] + c0[1], p2[2] + c0[2]))))
        master, master_kind = pick_master(carrier.get("appearance"))
        params, st_png, lut_png, unmapped = technique_params(
            carrier, env, effect_dir, motion=element.get("motion", []), prim="strip")
        params["P4"][2] = 0.0
        params["P3"][0] = 0.0
        if params["P5"][2] == 0.0:
            params["P5"][2] = 12.0        # 闪电默认 12 Hz 重掷(官方 LoopDuration 1 s 的强化版)
        for u in unmapped:
            degrade(eid, f"appearance.technique {u} 未映射到 M_VFX_Tree")
        width = float(tparams.get("width", 0.05)) * 100.0
        actors = []
        for k, (pa, pb) in enumerate(pairs):
            pg2 = {kk: (list(vv) if isinstance(vv, list) else vv) for kk, vv in params.items()}
            pg2["P2"] = list(pg2["P2"]); pg2["P2"][2] = 0.17 * k       # 相位错开(flicker 哈希吃 LutShift)
            mic = make_mic(tools, master, f"MIC_{eid}_{k}", pg2, st_png, lut_png, effect_dir)
            mesh = tcp.make_lightning_mesh(tools, MESH_DIR, f"SM_{_eff()}_bolt_{eid}_{k:02d}", pa, pb,
                                           width_cm=width, jag_frac=float(tparams.get("jag", 0.22)),
                                           branches=int(tparams.get("branches", 2)), seed=k * 7 + 3)
            # 材质直接进网格槽(组件覆盖在无槽/序列 spawnable 场景下不可靠,实测隐形)
            slot = unreal.StaticMaterial()
            slot.set_editor_property("material_interface", mic)
            slot.set_editor_property("material_slot_name", "Slot0")
            mesh.set_editor_property("static_materials", [slot])
            unreal.EditorAssetLibrary.save_asset(mesh.get_path_name().split(".")[0])
            actors.append(spawn_mesh_actor(mesh, mic, unreal.Vector(0.0, 0.0, 0.0),
                                           unreal.Rotator(0.0, 0.0, 0.0), 1.0))
        record.update({"made": f"lightning x{len(actors)}", "master": master_kind})
        return {"actor": actors[0], "motion": [], "scale": 1.0, "extra_actors": actors[1:]}, record

    # ---- 贝塞尔条带流:strip + spline_trajectory + control_points(A6 的能量流 / A4 的流线)----
    if car == "strip" and topo_t == "spline_trajectory" and tparams.get("helix"):
        # 螺旋条带(spiral mesh + panning texture;螺旋光束):绕中心轴盘旋上升的彩带
        hx = tparams.get("helix") or {}
        hc = tparams.get("center", [0.0, 0.0, 0.0])
        mesh = tcp.make_helix_ribbon_mesh(
            tools, MESH_DIR, f"SM_{_eff()}_helix_{eid}",
            radius_cm=float(hx.get("radius", 0.4)) * 100.0, height_cm=float(hx.get("height", 1.8)) * 100.0,
            turns=float(hx.get("turns", 2.5)), width_cm=float(hx.get("width", 0.1)) * 100.0,
            segs=int(hx.get("segs", 160)), taper=float(hx.get("taper", 0.0)))
        master, master_kind = pick_master(carrier.get("appearance"))
        params, st_png, lut_png, unmapped = technique_params(
            carrier, env, effect_dir, motion=element.get("motion", []), prim="strip")
        for u in unmapped:
            degrade(eid, f"appearance.technique {u} 未映射到 M_VFX_Tree")
        params["P3"][0] = 0.0
        params["CapKill"] = 0.0
        _mot = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", [])}
        if "reveal_progress" in _mot:
            _rev = _mot["reveal_progress"].get("mode")
            params["P4"][2] = 2.0 if _rev in ("dissolve", "disappear", "vanish") else 3.0
            rise = float(env.get("appearance", 0.0)) + float(env.get("climax", 0.0))
            if rise > 0:
                params["P4"][1] = rise
        if params["P0"][0] == 0.0 and params["P0"][1] == 0.0:
            params["P0"][0] = -0.6
        mic = make_mic(tools, master, f"MIC_{eid}", params, st_png, lut_png, effect_dir)
        actor = spawn_mesh_actor(mesh, mic, tcp.unity_to_ue_cm(tuple(float(x) for x in hc)), unreal.Rotator(0.0, 0.0, 0.0), 1.0)
        record.update({"made": "helix-ribbon", "material": mic.get_path_name(), "master": master_kind})
        return {"actor": actor, "motion": element.get("motion", []), "scale": 1.0}, record

    if car == "strip" and topo_t == "spline_trajectory" and tparams.get("control_points"):
        cps = [tcp.unity_to_ue_cm(tuple(float(x) for x in c)) for c in tparams["control_points"]]
        _ax_poly = None
        if AGENT_EXT and len(cps) >= 2 and len(cps) != 4:                    # AGENT_EXT:穿过全部控制点的折线条带
            _ax_poly = [tcp.unity_to_ue_cm(p) for p in AX.catmull_rom([tuple(float(x) for x in c) for c in tparams["control_points"]], n=120)]
            REPORT.setdefault("agent_ext", []).append(f"{eid}: 样条 {len(cps)} 个控制点,按穿过全部点的折线建条带")
        elif len(cps) != 4:
            degrade(eid, f"spline_trajectory 需要 4 个控制点,给了 {len(cps)}")
            return None, record
        width = float(tparams.get("width", 0.25)) * 100.0
        u_repeat = float(tparams.get("u_repeat", 1.0))
        jag = float(tparams.get("jag", 0.0))
        jag_seed = int(tparams.get("jag_seed", 0))
        motions = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", [])}
        unroll = motions.get("reveal_progress", {}).get("mode") in ("unroll", "sheet", "sweep")
        has_reveal = "reveal_progress" in motions
        if AX.AGENT2 and str((motions.get("reveal_progress") or {}).get("direction", "")) in ("reverse", "end_to_start"):
            cps = list(cps)[::-1]                                          # agent2:控制点倒序 = U 反向,显形从另一头扫
            if _ax_poly is not None:
                _ax_poly = _ax_poly[::-1]
            record["reveal_direction"] = "reverse(条带 U 反向)"
        # 纸/幕布(unroll):等宽单层硬边;能量流(默认):渐宽软边双层
        # u_repeat:贴图沿长度重复次数(烤进网格 UV,材质无平铺参数);jag:折线抖动(电鞭),烤进中心线
        if _ax_poly is not None:
            mesh = AX.make_polyline_ribbon_mesh(unreal, tools, MESH_DIR, f"SM_{_eff()}_stream_{eid}", _ax_poly, width_cm=width,
                                                width_curve=(lambda t: 1.0) if unroll else (lambda t: 0.55 + 0.9 * t),
                                                u_repeat=u_repeat)
        else:
            mesh = tcp.make_bezier_ribbon_mesh(tools, MESH_DIR, f"SM_{_eff()}_stream_{eid}", cps, width_cm=width, segs=120,
                                               width_curve=(lambda t: 1.0) if unroll else (lambda t: 0.55 + 0.9 * t),
                                               u_repeat=u_repeat, jag=jag, jag_seed=jag_seed)
        master, master_kind = pick_master(carrier.get("appearance"))
        params, st_png, lut_png, unmapped = technique_params(
            carrier, env, effect_dir, motion=element.get("motion", []), prim="strip")
        # RevealMode:4 纸幕展开 / 3 条带流显形 / 0 一直在(鞭子这类,包络门控)——没声明 reveal 就不替它显形
        params["P4"][2] = 4.0 if unroll else (3.0 if has_reveal else 0.0)
        rise = float(env.get("appearance", 0.0)) + float(env.get("climax", 0.0))
        if rise > 0 and has_reveal:
            params["P4"][1] = rise       # 流在起势段内冲到终点,之后保持;无 reveal 时 Dur 保持整段包络(鞭子 0.5 s 就熄灭的坑)
        params["P3"][0] = 0.0
        if params["P0"][0] == 0.0 and params["P0"][1] == 0.0 and not unroll:
            params["P0"][0] = -0.9       # 沿长度向终点流
        if AGENT_EXT and "flow_along_spline" in motions and not unroll:            # AGENT_EXT:流速按树里的 speed(原执行器写死 -0.9)
            params["P0"][0] = -float(motions["flow_along_spline"].get("speed", 0.9) or 0.9)
        if not unroll:
            params["P1"][1] = min(params["P1"][1], 0.12)
        for u in unmapped:
            degrade(eid, f"appearance.technique {u} 未映射到 M_VFX_Tree")
        mic = make_mic(tools, master, f"MIC_{eid}", params, st_png, lut_png, effect_dir)
        actors = [spawn_mesh_actor(mesh, mic, unreal.Vector(0.0, 0.0, 0.0), unreal.Rotator(0.0, 0.0, 0.0), 1.0)]
        if not unroll and int(tparams.get("layers", 2)) >= 2:
            # 第二层:细一点、错相位,增加流的层次(layers=1 关掉:锁链这类实体纹样叠两层会糊成弹簧)
            if _ax_poly is not None:                                      # AGENT_EXT:第二层同样沿穿过全部点的折线
                mesh2 = AX.make_polyline_ribbon_mesh(unreal, tools, MESH_DIR, f"SM_{_eff()}_stream_{eid}_b", _ax_poly,
                                                     width_cm=width * 0.45, width_curve=lambda t: 0.6 + 0.6 * t, u_repeat=u_repeat)
            else:
                mesh2 = tcp.make_bezier_ribbon_mesh(tools, MESH_DIR, f"SM_{_eff()}_stream_{eid}_b", cps, width_cm=width * 0.45,
                                                    segs=120, width_curve=lambda t: 0.6 + 0.6 * t,
                                                    u_repeat=u_repeat, jag=jag, jag_seed=jag_seed + 1)
            actors.append(spawn_mesh_actor(mesh2, mic, unreal.Vector(0.0, 0.0, 0.0), unreal.Rotator(0.0, 0.0, 0.0), 1.0))
        record.update({"made": "sheet-unroll" if unroll else f"bezier-stream x{len(actors)}", "material": mic.get_path_name(),
                       "master": master_kind, "u_repeat": u_repeat, "jag": jag})
        if AGENT_EXT:                                                      # AGENT_EXT:条带也吃运动(显形仍由材质做),绕自身中心转 / 缩放
            _sm = [m for m in element.get("motion", []) if m.get("technique") != "reveal_progress"]
            _pp = _ax_poly if _ax_poly is not None else cps
            _pv = (sum(q.x for q in _pp) / len(_pp), sum(q.y for q in _pp) / len(_pp), sum(q.z for q in _pp) / len(_pp))
            if _sm:
                REPORT.setdefault("agent_ext", []).append(f"{eid}: 条带运动 {[m.get('technique') for m in _sm]}(绕条带中心)")
            return {"actor": actors[0], "motion": _sm, "scale": 1.0, "extra_actors": actors[1:], "pivot_cm": _pv}, record
        return {"actor": actors[0], "motion": [], "scale": 1.0, "extra_actors": actors[1:]}, record

    # ---- 资产驱动的 mesh 主体:VAT 包(motion=vat_baked 或 assets 里有 vat_bundle)----
    vat_assets = [a for a in (element.get("assets") or []) if a.get("kind") == "vat_bundle"]
    has_vat_motion = any(m.get("technique") == "vat_baked" for m in element.get("motion", []))
    if car == "mesh" and (vat_assets or has_vat_motion):
        ref = vat_assets[0].get("ref", "goo_vat_local") if vat_assets else "goo_vat_local"
        entry, substituted = resolve_asset("vat_bundle", ref)
        if entry is None:
            degrade(eid, f"vat_bundle {ref} 在本地资产库里没有,也没有替身")
            return None, record
        mesh = unreal.EditorAssetLibrary.load_asset(entry["mesh"])
        mat = unreal.EditorAssetLibrary.load_asset(entry["material"])
        if mesh is None or mat is None:
            degrade(eid, f"vat_bundle {ref} 的 mesh/材质资产缺失: {entry}")
            return None, record
        yaw = float((carrier.get("params") or {}).get("yaw_deg", 0.0))
        if entry.get("fluid"):
            # FLUID_BANK:每个元素一个材质实例 —— 颜色 / 亮度 / 起止时间从树里来,流动内容来自库变体
            app0 = carrier.get("appearance") or {}
            ap = app0.get("params") or {}
            env0 = element.get("phase", {}).get("envelope", {})
            mic_path = f"{effect_dir}/MIC_{eid}"
            replace_asset(mic_path)
            mic = tools.create_asset(f"MIC_{eid}", effect_dir, unreal.MaterialInstanceConstant,
                                     unreal.MaterialInstanceConstantFactoryNew())
            mic.set_editor_property("parent", mat)
            mel_ = unreal.MaterialEditingLibrary
            lin = lambda hx: tuple((c / 255.0) ** 2.2 for c in _hex_rgb(hx))
            # FLUID_STYLE:表面风格(熔金 / 岩浆河 / 毒液 / 黏液 / 血 / 泥浆 / 魔法水)定质感,树的颜色覆盖主色 / 亮色
            _styles = json.load(open(os.path.join(REPO_ROOT, "data", "kb", "fluid_styles.json"), encoding="utf-8"))
            _sn = str(ap.get("style") or "lava_river")
            if _sn not in _styles or _sn.startswith("_"):
                degrade(eid, f"流体风格 {_sn} 不在 data/kb/fluid_styles.json,退回 lava_river")
                _sn = "lava_river"
            _st = _styles[_sn]; _sc = _st["colors"]
            speed = float(next((m.get("params") or {} for m in element.get("motion", []) if m.get("technique") == "vat_baked"), {}).get("speed", 1.0))
            base_p0 = mel_.get_material_instance_vector_parameter_value(mat, "P0")
            base_p2 = mel_.get_material_instance_vector_parameter_value(mat, "P2")
            vals = {"ST0": (float(_st["id"]), 0.6, 0.0), "ST1": (float(_st["rough"]), float(_st["metal"]), float(_st["spec"])),
                    "ST2": (0.008, 1.4, float(_st["relief"])),
                    "MainColor": lin(ap.get("color", _sc["main"])), "HotColor": lin(ap.get("color_to", _sc["hot"])),
                    "DeepColor": lin(_sc["deep"]), "CrustColor": lin(ap.get("crust", _sc["crust"])),
                    # 流动时长 = 烘焙时长 / speed;起点 = 包络 start
                    "P0": (float(env0.get("start", 0.0)), float(base_p0.g) / max(speed, 0.05), float(base_p0.b)),
                    "P2": (float(base_p2.r), float(base_p2.g), 6.0 * float(ap.get("intensity", 1.0)))}
            record["fluid_style"] = _sn
            for nm, v in vals.items():
                mel_.set_material_instance_vector_parameter_value(mic, nm, unreal.LinearColor(v[0], v[1], v[2], 0.0))
            mel_.update_material_instance(mic)
            unreal.EditorAssetLibrary.save_asset(mic_path)
            mat = mic
        elif entry.get("airblob"):
            # AIRBLOB:风格(data/kb/airblob_styles.json)定质感，树的 color / color_to 覆盖主色 / 边光色,intensity 乘自发光
            ap = (carrier.get("appearance") or {}).get("params") or {}
            _styles = json.load(open(os.path.join(REPO_ROOT, "data", "kb", "airblob_styles.json"), encoding="utf-8"))
            _sn = str(ap.get("style") or "water")
            if _sn not in _styles or _sn.startswith("_"):
                degrade(eid, f"空中流体风格 {_sn} 不在 data/kb/airblob_styles.json,退回 water")
                _sn = "water"
            _st = _styles[_sn]
            if _st.get("opaque"):                                 # v2:不透明风格换受光实心母材质的实例(MI_AirL_<id>)
                _ml = unreal.EditorAssetLibrary.load_asset(entry["material"].replace("/MI_Air_", "/MI_AirL_"))
                if _ml is None:
                    degrade(eid, f"空中流体 {entry['airblob']} 缺实心实例 MI_AirL,退回半透明")
                else:
                    mat = _ml
            mic_path = f"{effect_dir}/MIC_{eid}"
            replace_asset(mic_path)
            mic = tools.create_asset(f"MIC_{eid}", effect_dir, unreal.MaterialInstanceConstant,
                                     unreal.MaterialInstanceConstantFactoryNew())
            mic.set_editor_property("parent", mat)
            mel_ = unreal.MaterialEditingLibrary
            lin = lambda hx: tuple((c / 255.0) ** 2.2 for c in _hex_rgb(hx))
            gain = float(ap.get("intensity", 1.0))
            speed = float(next((m.get("params") or {} for m in element.get("motion", []) if m.get("technique") == "vat_baked"), {}).get("speed", 1.0))
            _c = _st["colors"]
            vals = {"MainColor": lin(ap.get("color", _c["main"])), "HotColor": lin(ap.get("color_to", _c["hot"])),
                    "DeepColor": lin(_c["deep"]), "CrustColor": lin(ap.get("crust", _c["crust"])),
                    "ST0": (float(_st["sid"]), float(_st["bump"]), float(_st["env"])),
                    "ST1": (float(_st["rough"]), float(_st["metal"]), float(_st["spec"])),
                    "ST2": (float(_st["freq"]), float(_st["flow"]), float(_st["gain"]) * gain),
                    "SurfA": (float(_st.get("opacity", 1.0)), float(_st.get("rim_opacity", 0.0)), float(_st.get("emis", 0.0))),
                    "SurfC": (float(_st.get("rim", 0.0)), float(_st.get("fexp", 2.0)), 0.0),
                    "OrbP": (float(ap.get("fill", _st.get("fill", 0.1))), float(_st.get("wave", 1.0)), 0.0)}
            base_p0 = mel_.get_material_instance_vector_parameter_value(mat, "P0")
            vals["P0"] = (float(base_p0.r) * max(speed, 0.05), float(base_p0.g), float(base_p0.b))
            for nm, v in vals.items():
                mel_.set_material_instance_vector_parameter_value(mic, nm, unreal.LinearColor(v[0], v[1], v[2], 0.0))
            mel_.update_material_instance(mic)
            unreal.EditorAssetLibrary.save_asset(mic_path)
            record["airblob_style"] = _sn
            mat = mic
        actor = spawn_mesh_actor(mesh, mat, loc, unreal.Rotator(0.0, 0.0, yaw), 1.0)
        # scale 是树里的米制半径;按包里的实际半径(cm)归一
        s = max(0.3, scale * 100.0 / float(entry.get("radius_cm", 60.0)))
        actor.set_actor_scale3d(unreal.Vector(s, s, s))
        record.update({"made": "vat-mesh", "asset": entry["mesh"], "material": entry["material"],
                       "asset_substituted": substituted, "asset_note": entry.get("note")})
        if substituted:
            degrade(eid, f"vat_bundle {ref} 用本地替身 goo_vat_local 顶替(形变内容不同,结构相同)")
        _it = {"actor": actor, "motion": [m for m in element.get("motion", [])
                                          if m.get("technique") != "vat_baked"], "scale": s}
        # CARD_ENV_END:VAT 网格原来不看包络,从第 0 帧亮到最后→ 单次包络给 spawnable 生命窗口
        _env_v = element.get("phase", {}).get("envelope", {})
        _st_v = float(_env_v.get("start", 0.0))
        _tot_v = sum(float(_env_v.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation"))
        if CARD_ENV_END and not entry.get("fluid") and float(_env_v.get("cycle", 0.0) or 0.0) <= 0.0 and _tot_v > 0.0                 and (_st_v > 0.03 or _st_v + _tot_v < N_FRAMES / FPS - 0.05):
            _it["spawn_windows"] = [(_st_v, _st_v + _tot_v)]
            record["vat_window"] = [round(_st_v, 3), round(_st_v + _tot_v, 3)]
        return _it, record

    # ---- 生成道具 mesh(Tripo/Meshy GLB):assets 里 kind == mesh 且 ref 在 gen_mesh 索引里 ----
    gen_assets = [a for a in (element.get("assets") or []) if a.get("kind") in ("mesh", "generated_mesh")
                  and not AX.is_slot_ref(a)]                     # 资产槽:/Game/ 路径的网格放置后再换,不走生成道具
    if car == "mesh" and topo_t == "single_placement" and gen_assets:
        ref = gen_assets[0].get("ref")
        gmesh, ginfo = import_generated_mesh(tools, ref)
        if gmesh is None:
            degrade(eid, f"生成道具不可用({ginfo}),退回基元 mesh")
        else:
            cp = carrier.get("params") or {}
            app = carrier.get("appearance") or {}
            keep = bool((app.get("params") or {}).get("keep_asset_material", True))
            mic = None
            if not keep:
                master, _mk = pick_master(app)
                params, st_png, lut_png, unmapped = technique_params(
                    carrier, env, effect_dir, motion=element.get("motion", []), prim="mesh")
                mic = make_mic(tools, master, f"MIC_{eid}", params, st_png, lut_png, effect_dir)
            # 树里的 scale = 道具最长边(米);GLB 单位不可信,按包围盒归一
            ext = gmesh.get_bounds().box_extent
            longest = 2.0 * max(ext.x, ext.y, ext.z, 1e-3)
            s = float(cp.get("scale", scale)) * 100.0 / longest
            # Rotator 位置参数顺序与 (roll, pitch, yaw) 不一致,必须用关键字(实测 90 落进 pitch)
            rot = unreal.Rotator(roll=float(cp.get("roll_deg", 0.0)), pitch=float(cp.get("pitch_deg", 0.0)),
                                 yaw=float(cp.get("yaw_deg", 0.0)))
            place = unreal.Vector(loc.x, loc.y, loc.z)
            if cp.get("ground", False):
                # 底面落到给定高度(道具"放在桌上/地上")
                bmin_z = gmesh.get_bounds().origin.z - ext.z
                place.z = loc.z - bmin_z * s
            actor = spawn_mesh_actor(gmesh, mic, place, rot, s)
            record.update({"made": f"gen-mesh({ginfo.get('provider', 'tripo')})", "asset": ginfo.get("glb"),
                           "material": mic.get_path_name() if mic else "asset-own", "prompt": ginfo.get("prompt")})
            return {"actor": actor, "motion": element.get("motion", []), "scale": s}, record

    if car == "mesh" and topo_t == "single_placement":
        prim_raw = (carrier.get("params") or {}).get("primitive", "sphere")
        if isinstance(prim_raw, str) and prim_raw.startswith("mesh:"):      # MESHREF_PATCH
            _relmesh = resolve_mesh_ref(prim_raw, f"{(REPORT.get('effect_id') or '?')}/{eid}")
            prim_raw = ("fbx:" + _relmesh) if _relmesh else "sphere"
            carrier = dict(carrier)
            carrier["params"] = dict(carrier.get("params") or {})
            carrier["params"]["primitive"] = prim_raw
        prim = prim_raw if (isinstance(prim_raw, str) and prim_raw.startswith("fbx:")) else PRIMITIVE_ALIAS.get(prim_raw)   # TRUTH_PATCH
        if prim is None:
            degrade(eid, f"基元 {prim_raw} 没有别名映射,退成 sphere")
            prim = "sphere"
        carrier_resolved = dict(carrier)
        carrier_resolved["params"] = dict(carrier.get("params") or {})
        carrier_resolved["params"]["primitive"] = prim
        mesh = resolve_mesh(tools, carrier_resolved, eid)
        master, master_kind = pick_master(carrier.get("appearance"))
        params, st_png, lut_png, unmapped = technique_params(
            carrier, env, effect_dir, motion=element.get("motion", []), prim=prim_raw)
        if prim in ("cylinder", "cone", "funnel"):
            params["CapKill"] = 1.0
            params["P3"][0] = 0.0     # 光束/漏斗不做高度衰减(UE 圆柱 UV.y 顶端为 0,衰减会吃掉下半截)
        for u in unmapped:
            degrade(eid, f"appearance.technique {u} 未映射到 M_VFX_Tree")
        mic = make_mic(tools, master, f"MIC_{eid}", params, st_png, lut_png, effect_dir)
        # 竖直的 plane 面朝相机(-X 朝 +X 看):绕 Y 转 90;平放的不转;树可给显式旋转(如倒置圆锥)
        cpp = carrier.get("params") or {}
        rot = unreal.Rotator(roll=float(cpp.get("roll_deg", 0.0)), pitch=float(cpp.get("pitch_deg", 0.0)),
                             yaw=float(cpp.get("yaw_deg", 0.0)))
        upright = cpp.get("upright") or resolve_orientation(cpp, eid)["forward"] == "camera" or \
                  (prim == "plane" and prim_raw not in FLAT_PRIMS and loc.z > 40.0)
        if prim == "plane" and upright:
            # FACING_QUAD_PATCH:改用法线朝相机的 YZ 四边形;roll_deg = 平面内旋转,yaw_deg = 偏转(不再用 roll 90/yaw -90 的摆动写法)
            mesh = tcp.make_facing_quad_mesh(tools, MESH_DIR, "SM_quad_yz_v2")
            rot = unreal.Rotator(roll=float(cpp.get("roll_deg", 0.0)), pitch=float(cpp.get("pitch_deg", 0.0)),
                                 yaw=float(cpp.get("yaw_deg", 0.0)))
        record_instances(eid, [tuple(float(x) for x in pos)])   # RELATIONS_PATCH:单网格也是一个实例点
        s = scale * 2.0 if prim in ("arc",) else scale * WORLD_SCALE_CM / 50.0
        if isinstance(prim, str) and prim.startswith("fbx:"):               # TRUTH_PATCH:scale = 最长边(米)
            s = scale * WORLD_SCALE_CM / (2.0 * mesh_frame(mesh)["half_len"])
        if prim in ("cylinder", "cone", "funnel") and (carrier.get("params") or {}).get("height") is not None:
            hgt = float((carrier.get("params") or {}).get("height", scale * 4.0))
            actor = spawn_mesh_actor(mesh, mic, loc, rot, 1.0)
            actor.set_actor_scale3d(unreal.Vector(scale * 2.0, scale * 2.0, hgt))
        else:
            actor = spawn_mesh_actor(mesh, mic, loc, rot, s)
            _sxyz = (carrier.get("params") or {}).get("scale_xyz")
            if EXEC_V2 and isinstance(_sxyz, list) and len(_sxyz) == 3:
                # EXEC_V2:single_placement 的 scale_xyz = 在 scale 之上的相对拉伸(Unity x 右 / y 上 / z 前 → UE y / z / x)
                _sc = actor.get_actor_scale3d()
                actor.set_actor_scale3d(unreal.Vector(_sc.x * float(_sxyz[2]), _sc.y * float(_sxyz[0]), _sc.z * float(_sxyz[1])))
                record["scale_xyz_applied"] = list(_sxyz)
        record.update({"made": "mesh+MIC", "material": mic.get_path_name(),
                       "primitive": prim_raw, "master": master_kind})
        # periodic_burst:同一单体每 period 秒重放一次(脉冲环/周期冲击),复制 N 份、各给生命窗口 + 各自的材质起始
        rate0 = (sp.get("rates") or [{}])[0]
        if rate0.get("technique") == "periodic_burst":
            # PERIODIC_TEX_PATCH:复制体共用一张贴图(按元素名哈希一次,再把解析后的路径喂给各份 MIC)
            st_png = resolve_texture_ref(st_png, f"{effect_dir.split('/')[-1]}/MIC_{eid}")
            period = 1.0 / max(float(rate0.get("per_second", 1.0)), 1e-3)     # schema 键:per_second = 每秒脉冲数
            reps = int(rate0.get("count", max(1, int(3.0 / max(period, 0.1)))))  # count = 重复次数
            life_p = float(rate0.get("lifetime", period))                      # lifetime = 每次寿命
            st0 = float(env.get("start", 0.0))
            extras, wins = [], [(st0, st0 + life_p)]
            for k in range(1, reps):
                pk = dict(params); pk["P4"] = list(params["P4"]); pk["P5"] = list(params["P5"])
                pk["P4"][0] = st0 + k * period; pk["P4"][1] = life_p; pk["P5"][0] = life_p
                mic_k = make_mic(tools, master, f"MIC_{eid}_{k:02d}", pk, st_png, lut_png, effect_dir)
                a_k = spawn_mesh_actor(mesh, mic_k, loc, rot, 1.0)
                a_k.set_actor_scale3d(actor.get_actor_scale3d())
                extras.append(a_k)
                wins.append((st0 + k * period, st0 + k * period + life_p))
            pk0 = dict(params); pk0["P4"] = list(params["P4"]); pk0["P5"] = list(params["P5"])
            pk0["P4"][1] = life_p; pk0["P5"][0] = life_p
            mic0 = make_mic(tools, master, f"MIC_{eid}_00", pk0, st_png, lut_png, effect_dir)
            actor.static_mesh_component.set_material(0, mic0)
            mots_k = []
            for k in range(reps):
                mm = []
                for m in element.get("motion", []):
                    m2 = dict(m, params=dict(m.get("params") or {}))
                    if m2.get("technique") == "transform_curve" and m2["params"].get("grow"):
                        g = dict(m2["params"]["grow"]); g["delay"] = st0 + k * period
                        m2["params"]["grow"] = g
                    mm.append(m2)
                mots_k.append(mm)
            record["made"] = f"mesh+MIC periodic x{reps}"
            return {"actor": actor, "motion": mots_k[0], "scale": s, "extra_actors": extras,
                    "extra_motion": mots_k[1:], "spawn_windows": wins}, record
        # BURST_V3:RevealMode=2(消散)在 Start 前整棵可见 —— 延迟起始的单体给 spawnable 生命窗口
        _rev_modes = [(m.get("params") or {}).get("mode") for m in element.get("motion", [])
                      if m.get("technique") == "reveal_progress"]
        _st = float(env.get("start", 0.0))
        if _st > 0.0 and any(md in ("dissolve", "disappear", "vanish", "burst", "decay", "fade") for md in _rev_modes):
            _tot = sum(float(env.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation"))
            return {"actor": actor, "motion": element.get("motion", []), "scale": s,
                    "spawn_windows": [(_st, _st + (_tot if _tot > 0 else 9.0) + 0.1)]}, record
        return {"actor": actor, "motion": element.get("motion", []), "scale": s}, record

    if car == "strip" and topo_t == "bundle" and int(tparams.get("strips", 0)) >= 8:
        # 多股条带束(A4 官方 RibbonPack):几十根细条带绕一条 S 形主路径,虹彩 = 彩虹 LUT 沿长度滚动,
        # 分 4 组 MIC 错开 LutShift 让每股色相不同;整束慢转
        n_str = int(tparams.get("strips", 30))
        spread = float(tparams.get("spread", 0.25))
        length = float(tparams.get("length", 1.6))
        center = tparams.get("center", [0.0, 1.2, 0.0])
        width = float(tparams.get("width", 0.035)) * 100.0
        import random as _r
        rnd = _r.Random(3)
        master, master_kind = pick_master(carrier.get("appearance"))
        app = carrier.get("appearance") or {}
        techs = [t.get("technique") for t in app.get("techniques", []) or []]
        params, st_png, lut_png, unmapped = technique_params(
            carrier, env, effect_dir, motion=element.get("motion", []), prim="strip")
        params["P3"][0] = 0.0
        _mot = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", [])}
        _rev = _mot.get("reveal_progress", {}).get("mode")
        params["P4"][2] = 2.0 if _rev in ("dissolve", "disappear", "vanish") else 3.0
        rise = float(env.get("appearance", 0.0)) + float(env.get("climax", 0.0))
        if rise > 0:
            params["P4"][1] = rise
        if params["P0"][0] == 0.0 and params["P0"][1] == 0.0:
            params["P0"][0] = 0.35
        if "iridescent" in techs:
            lut_png = os.path.join(REPO_ROOT, "data", "gt", "d0", "luts_gen", f"lut_rainbow_{eid}.png")
            write_rainbow_lut(lut_png)
            unmapped = [u for u in unmapped if u != "iridescent"]
        for u in unmapped:
            degrade(eid, f"appearance.technique {u} 未映射到 M_VFX_Tree")
        mics = []
        for g in range(4):
            pg = {k: (list(v) if isinstance(v, list) else v) for k, v in params.items()}
            pg["P2"] = list(pg["P2"]); pg["P2"][2] = 0.25 * g          # LutShift 错开色相
            mics.append(make_mic(tools, master, f"MIC_{eid}_{g}", pg, st_png, lut_png, effect_dir))
        # 主路径:S 形,从 center 左下到右上;每股在控制点上加随机偏移
        base = [(-length * 0.5, -0.25, 0.0), (-length * 0.15, 0.35, 0.15), (length * 0.15, -0.35, -0.15), (length * 0.5, 0.25, 0.0)]
        actors = []
        for k in range(n_str):
            cps = []
            for j, (bx, by, bz) in enumerate(base):
                jit = spread * (0.4 + 0.6 * j / 3.0)
                cps.append(tcp.unity_to_ue_cm((center[0] + bx + (rnd.random() - 0.5) * jit,
                                               center[1] + by + (rnd.random() - 0.5) * jit,
                                               center[2] + bz + (rnd.random() - 0.5) * jit)))
            mesh = tcp.make_bezier_ribbon_mesh(tools, MESH_DIR, f"SM_{_eff()}_strand_{eid}_{k:02d}", cps,
                                               width_cm=width * (0.7 + 0.6 * rnd.random()), segs=48,
                                               width_curve=lambda t: 0.4 + 0.6 * math.sin(math.pi * t))
            actors.append(spawn_mesh_actor(mesh, mics[k % 4], unreal.Vector(0.0, 0.0, 0.0),
                                           unreal.Rotator(0.0, 0.0, 0.0), 1.0))
        record.update({"made": f"strand-bundle x{n_str}", "material": [m.get_path_name() for m in mics],
                       "master": master_kind})
        own_tc = [m for m in element.get("motion", []) if m.get("technique") == "transform_curve"]
        return {"actor": actors[0], "motion": own_tc or [{"technique": "transform_curve", "params": {"spin": 0.12}}],
                "scale": 1.0, "extra_actors": actors[1:]}, record

    if car == "strip":
        # 条带主体走 B 档哲学:程序化弧面 mesh + 树材质,不检索(TeslaCoil 一律是紫闪电)
        master, master_kind = pick_master(carrier.get("appearance"))
        params, st_png, lut_png, unmapped = technique_params(
            carrier, env, effect_dir, motion=element.get("motion", []), prim="arc")
        if params["P0"][0] == 0.0 and params["P0"][1] == 0.0:
            params["P0"][0] = 0.6      # 条带默认沿长度滚动,否则是静止的一道
        for u in unmapped:
            degrade(eid, f"appearance.technique {u} 未映射到 M_VFX_Tree")
        mic = make_mic(tools, master, f"MIC_{eid}", params, st_png, lut_png, effect_dir)
        count = int(tparams.get("strips", 5 if topo_t == "bundle" else 3 if topo_t == "stroke_set" else 1))
        length = float(tparams.get("length", 0.6))
        radius0 = float(tparams.get("start_radius", tparams.get("radius", 0.5)))
        actors = []
        mesh = make_arc_mesh(tools, f"SM_{_eff()}_strip_{eid}", radius=radius0 * WORLD_SCALE_CM * 0.9,
                             width=max(6.0, length * 22.0), a0_deg=-70.0, a1_deg=70.0, segs=48)
        _par = relation_points(element, count)                        # RELATIONS_PATCH
        if _par is not None:
            # 条带绑在父粒子上(ParticleRead 的典型用法:每颗父粒子拖一条 ribbon)
            _par = _par[:24]                                          # 一棵树里几十条弧就够读,再多是浪费
            count = len(_par)
            record["spawned_from"] = (_parents_of(element) or [{}])[0].get("from")
        _locs_m = []
        for k in range(count):
            yaw = 360.0 * k / max(count, 1) + 17.0 * k
            rot = unreal.Rotator(0.0, yaw, 25.0 * math.sin(k * 1.7))
            if _par is not None:
                loc_k = tcp.unity_to_ue_cm(_par[k], WORLD_SCALE_CM)
                _locs_m.append(_par[k])
            else:
                loc_k = loc
            actors.append(spawn_mesh_actor(mesh, mic, loc_k, rot, 1.0))
        record_instances(eid, _locs_m or [tuple(float(x) for x in pos)])   # RELATIONS_PATCH
        record.update({"made": f"strip-mesh x{count}", "material": mic.get_path_name(),
                       "master": master_kind})
        first = actors[0]
        # 其余的先挂进序列由 build_sequence 收;这里只返回一个主 actor + 附加列表
        return {"actor": first, "motion": element.get("motion", []), "scale": 1.0,
                "extra_actors": actors[1:]}, record

    if car == "light":
        actor = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.PointLight, loc)
        comp = actor.get_components_by_class(unreal.PointLightComponent)[0]
        comp.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
        # 树里的 intensity 是 Unity/任意量纲(2500-4000);UE PointLight 是 cd,曝光锁 2.2 时
        # 3000 cd 在 1.5 m 处把地面直接打成白板(D0 首渲五棵树全白地就是它)。压到 1/40 并限半径。
        raw = float((carrier.get("params") or {}).get("intensity", 3000.0))
        # 第二轮实测 /40 仍把地面打成白盘(曝光锁 2.2 极敏感),再压 10 倍并缩半径
        # /400 仍把地面打成白盘;锁定曝光 2.2 下 2-3 cd 就够表达"有一盏光"
        comp.set_intensity(max(0.8, min(raw / 2000.0, 4.0)))
        comp.set_attenuation_radius(220.0)
        comp.set_editor_property("cast_shadows", False)
        col = (carrier.get("appearance") or {}).get("params", {}).get("color")
        if col:
            r, g, b = _hex_rgb(col)
            comp.set_light_color(unreal.LinearColor(r / 255.0, g / 255.0, b / 255.0, 1.0))
        RESOLVED_MICS[f"LIGHT_{eid}"] = {"intensity_cd": max(0.8, min(raw / 2000.0, 4.0)), "tree_intensity": raw,   # RESOLVED_PATCH
                                         "rule": "cd = clamp(tree/2000, 0.8, 4.0)", "attenuation_cm": 220.0,
                                         "cast_shadows": False, "color": col}
        record_instances(eid, [tuple(float(x) for x in pos)])          # RELATIONS_PATCH:灯只有一个实例点
        record.update({"made": "PointLight"})
        # 光也要跟包络:start 之前灭、appearance 段亮起、dissipation 段熄(陨石落地光第 0 帧就亮是没这条)
        return {"actor": actor, "motion": [], "scale": 1.0,
                "light_env": {"start": float(env.get("start", 0.0)), "appearance": float(env.get("appearance", 0.1)),
                              "total": sum(float(env.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation")),
                              "dissipation": float(env.get("dissipation", 0.1)),
                              "peak": max(0.8, min(raw / 2000.0, 4.0))}}, record

    # ---- billboard 辅助元素:默认由树生成(点云卡片 + 上升/寿命),库检索只在显式 reuse=library 时 ----
    reuse = (carrier.get("params") or {}).get("reuse") or (element.get("params") or {}).get("reuse")
    if car == "billboard" and reuse != "library":
        rate = (sp.get("rates") or [{}])[0]
        if rate.get("technique") == "constant":
            count = int(float(rate.get("per_second", 30)) * float(rate.get("lifetime", 1.0)))
        else:
            count = int(rate.get("count", 40))
        count = max(1 if AX.AGENT2 else 4, min(count, 4000))      # agent2:树写几片就几片(光晕 1 片不再叠 4 层)
        radius_m = float(tparams.get("radius", 0.3))
        center = tparams.get("center") or tparams.get("position") or [0.0, 1.0, 0.0]
        import random as _r
        rnd = _r.Random(5)
        pts, pts_m = [], []
        _look_pre = card_look(next((((_t.get("params") or {}).get("texture")) for _t in ((carrier.get("appearance") or {}).get("techniques") or [])
                                    if _t.get("technique") == "noise_mask"), None))     # PARTICLE_SYSTEM:出生前先判是不是烟火
        _par = relation_points(element, count)              # RELATIONS_PATCH
        if _par is not None:
            # 子元素生在父实例位置上(加一点抖动,免得完全重合成一个点)
            for (px, py, pz) in _par:
                q = (px + (rnd.random() - 0.5) * 0.04,
                     py + (rnd.random() - 0.5) * 0.04,
                     pz + (rnd.random() - 0.5) * 0.04)
                pts_m.append(q)
                pts.append(tcp.unity_to_ue_cm(q))
            record["spawned_from"] = (_parents_of(element) or [{}])[0].get("from")
        _mo_n = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", [])}
        _up_n = float((_mo_n.get("velocity_direction") or {}).get("up", 0.0) or 0.0)
        # 火焰龙卷 / 火焰法阵 / 烟雾传送门这类"有造型的"不该用模板实例去拼,原来的载体就是对的。
        # 模板只接"自由喷出的基础粒子":紧凑的源(锥 / 柱 / 单点 / 小球)+ 自由运动(火烟往上走、爆炸往外迸)+ 没有绕转聚拢 + 不长在父部件上。
        # 其余一律走原路径,理由记进编译报告(niagara_skip)。
        _sz0_n = float((carrier.get("params") or {}).get("size", 0.3))
        _rad_n = float(radius_m)
        _nlook = _look_pre
        _var_pre = (carrier.get("params") or {}).get("niagara_variant")
        if NIAGARA_CARRIER and _look_pre is None and _var_pre in NIAGARA_VARIANTS["spark"] and re.match(
                r"^(?:bank|flip):spark_(?:splash|trail)", str(next((((_t.get("params") or {}).get("texture")) for _t in ((carrier.get("appearance") or {}).get("techniques") or [])
                                                                    if _t.get("technique") == "noise_mask"), "") or "")):
            _nlook = "spark"                                # 火星选择式:写了火星变体名才进来,没写的火星卡不受影响
        _compact_n = (topo_t in ("cone", "cylinder", "single_placement") and _rad_n <= 0.5) or                      (topo_t in ("sphere", "hemisphere") and 2.0 * _rad_n <= 1.5 * _sz0_n)
        _shaped_n = sorted(set(_mo_n) & NIAGARA_SHAPED_MOTION)
        _vd_n = _mo_n.get("velocity_direction") or {}
        _spark_reach_n = max(float(_vd_n.get(k, 0.0) or 0.0) for k in ("up", "down", "speed")) * float(((sp.get("rates") or [{}])[0]).get("lifetime", 1.0) or 1.0)
        if _nlook == "spark":                               # 火星的单粒很小,紧凑看出生范围本身;会飞 = 有速度 / 重力 / 一次性触发
            _compact_n = topo_t in ("cone", "cylinder", "single_placement", "sphere", "hemisphere") and _rad_n <= 0.3 and                 not (topo_t == "cylinder" and float(tparams.get("height", 0.1) or 0.1) > 0.5)          # 贴着整个身体的高柱不算紧凑
        _free_n = (_look_pre == "explosion" and float((_mo_n.get("velocity_direction") or {}).get("radial", 0.0) or 0.0) > 0.0) or                   (_look_pre in ("fire", "smoke") and _up_n > 0.2) or                   (_nlook == "spark" and (_spark_reach_n > 0.2 or "force" in _mo_n or (element.get("phase") or {}).get("trigger") in ("burst", "event")))
        _skip_n = None
        if AGENT_EXT and isinstance((carrier.get("appearance") or {}).get("custom_material"), dict) and _nlook in NIAGARA_TEMPLATES:
            record["niagara_skip"] = "写了 custom_material,按卡片 + 自定义材质出,不换 Niagara 模板"   # CUSTOM_CARD
            _nlook = None
        if _nlook in NIAGARA_TEMPLATES and AX.card_rgba_asset(element, REPO_ROOT):
            record["niagara_skip"] = "挂了卡片彩色图集资产,按卡片出,不换 Niagara 模板"   # ASSET_SLOT
            _nlook = None
        if AX.AGENT2 and _nlook in NIAGARA_TEMPLATES and not (carrier.get("params") or {}).get("niagara"):
            record["niagara_skip"] = "默认不换 Niagara 模板(carrier.params.niagara=true 才换)"
            _nlook = None
        if NIAGARA_CARRIER and _nlook in NIAGARA_TEMPLATES:
            _shape_ok_n = NIAGARA_SHAPE and _nlook in ("fire", "smoke") and topo_t in NIAGARA_SHAPE_TOPOS
            # 火山喷发喷的是岩浆 / 碎石,不是火焰 —— 名字是岩浆 / 熔岩 / 喷发的部件(贴图常借用火焰序列图)不换成火焰模板
            _lava_n = _look_pre == "fire" and re.search(r"lava|magma|molten|erupt|volcan", str(eid).lower())
            _skip_n = ("岩浆 / 喷发不是火焰,保留原卡片" if _lava_n else
                       "长在父部件上" if _par is not None else
                       f"出生形状 {topo_t}(半径 {_rad_n:.2f} m)是造型,模板接不了" if not (_compact_n or _shape_ok_n) else
                       f"有造型运动 {_shaped_n}" if _shaped_n else
                       "原地不动(不上升 / 不迸开)" if not _free_n else None)
            if _skip_n:
                record["niagara_skip"] = _skip_n
        if NIAGARA_CARRIER and _nlook in NIAGARA_TEMPLATES and _skip_n is None:
            _sz_n = float((carrier.get("params") or {}).get("size", 0.3))
            _rate_n = (sp.get("rates") or [{}])[0]
            _life_n = float(_rate_n.get("lifetime", 1.0) or 1.0)
            _var_n = (carrier.get("params") or {}).get("niagara_variant")          # NIAGARA_VARIANT
            _tn = niagara_template(_nlook, _var_n, eid)
            # 出生范围(米):环 / 线 / 盒按形状自己的跨度,其余按直径
            if topo_t == "box":
                _bs = tparams.get("size") or [0.5, 0.2, 0.5]; _span_n = max(float(_bs[0]), float(_bs[2]))
            elif topo_t == "line":
                _fa = tparams.get("from") or [0, 0, 0]; _fb = tparams.get("to") or [1, 0, 0]
                _span_n = math.dist([float(x) for x in _fa], [float(x) for x in _fb])
            elif topo_t in ("arc_circle", "torus"):
                _span_n = 2.0 * math.pi * radius_m
            else:
                _span_n = 2.0 * radius_m
            _compact = _compact_n
            _shape_n = None
            if not _compact:                                       # 一个系统,出生形状按树(UE cm;树 y 向上 → UE z 向上)
                if topo_t in ("arc_circle", "torus"):
                    _shape_n = ("Torus", unreal.Vector(radius_m * 100.0, max(_sz_n * 30.0, 5.0), 0.0))
                elif topo_t == "cylinder":
                    _shape_n = ("Cylinder", unreal.Vector(radius_m * 100.0, max(float(tparams.get("height", 0.1) or 0.1) * 100.0, 5.0), 0.0))
                elif topo_t == "box":
                    _bs = tparams.get("size") or [0.5, 0.2, 0.5]
                    _shape_n = ("Box", unreal.Vector(float(_bs[2]) * 100.0, float(_bs[0]) * 100.0, max(float(_bs[1]) * 100.0, 5.0)))
                else:
                    _shape_n = ("Sphere", unreal.Vector(radius_m * 100.0, 0.0, 0.0))
            if _shape_n:
                _k_n = 1; _ext_n = _tn["native_m"]                  # actor 缩放 1:形状尺寸是绝对 cm
            elif _compact:
                _k_n = 1; _ext_n = 2.0 * radius_m + _sz_n
            else:                                                  # 沿树的出生形状撒实例,每个实例一片的大小,间距约 0.6 片宽(片与片叠得上)
                _k_n = int(max(3, min(round(_span_n / max(0.6 * _sz_n, 0.05)), NIAGARA_MAX_INST))); _ext_n = 1.2 * _sz_n
            if _look_pre == "explosion":
                _ext_n += float((_mo_n.get("velocity_direction") or {}).get("radial", 0.0) or 0.0) * 0.5
            _nat_n = _tn["native_m"]
            _exp_n = os.environ.get("VFX_NIAGARA_SMOKE", "").split(":") if _look_pre == "smoke" else []
            if len(_exp_n) > 1 and float(_exp_n[1]) > 0:
                _nat_n = float(_exp_n[1])
            _sc_n = 1.0 if (_shape_n or _nlook == "spark") else max(0.05, _ext_n / _nat_n) * NIAGARA_SCALE   # 火星系统不随 actor 缩放,大小走用户参数
            _system_n, _ninfo = make_niagara_system(
                eid, _nlook, effect_dir, _sc_n, height_m=_up_n * _life_n + 0.5 * _sz_n, spark_reach_m=_spark_reach_n,
                color=(carrier.get("appearance") or {}).get("params", {}).get("color"), count=count, lifetime=_life_n, n_inst=_k_n, size_m=_sz_n,
                shape=_shape_n, rate_mul=(max(1.0, min(_span_n / _tn["native_m"], 6.0)) if _shape_n else 1.0), variant=_var_n)
            _ninfo.update({"topology": topo_t, "extent_m": round(_ext_n, 3), "span_m": round(_span_n, 3), "variant": _tn.get("variant", "default"), "sys": _tn["sys"]})
            if _k_n == 1:
                _actors_n = [spawn_niagara_actor(_system_n, loc, _sc_n)]; _pts_n = [tuple(float(x) for x in center)]
            else:
                _actors_n, _pts_n = [], []
                for _i in range(_k_n):
                    if topo_t == "arc_circle":                     # 环:等角度摆,不随机(随机会留缺口)
                        _a = 2 * math.pi * _i / _k_n
                        _q = (float(center[0]) + radius_m * math.cos(_a), float(center[1]), float(center[2]) + radius_m * math.sin(_a))
                    elif topo_t == "box":
                        _bs = tparams.get("size") or [0.5, 0.2, 0.5]
                        _q = tuple(float(center[j]) + (rnd.random() - 0.5) * float(_bs[j]) * (0.0 if j == 1 else 1.0) for j in range(3))
                    else:
                        _q, _ = sample_topology_point(topo_t, tparams, center, rnd, _i, _k_n)
                    _pts_n.append(_q); _actors_n.append(spawn_niagara_actor(_system_n, tcp.unity_to_ue_cm(_q), _sc_n))
            RESOLVED_MICS[f"NIAGARA_{eid}"] = _ninfo
            record.update({"made": f"niagara:{_tn['sys'].split('/')[-1]} x{_k_n}" + (f" shape={_shape_n[0]}" if _shape_n else ""), "niagara": _ninfo})
            record_instances(eid, _pts_n)
            _t0_n = float(env.get("start", 0.0))
            _win_n = (_t0_n, N_FRAMES / FPS) if _t0_n > 0.03 else None
            return {"actor": _actors_n[0], "motion": [], "scale": _sc_n, "extra_actors": _actors_n[1:],
                    "spawn_windows": [_win_n] * _k_n if _win_n else []}, record
        for k in range(count if _par is None else 0):
            u, v = rnd.random(), rnd.random()
            if topo_t in ("sphere", "hemisphere"):
                th, ph = 2 * math.pi * u, math.acos(2 * v - 1)
                # shell=true:只撒在球面上(贴着球爬的亮点,体内撒会被实心球挡住);缺省体内均匀,老树不变
                rr = radius_m if tparams.get("shell") else radius_m * rnd.random() ** (1.0 / 3.0)
                px = center[0] + rr * math.sin(ph) * math.cos(th)
                py = center[1] + abs(rr * math.cos(ph)) if topo_t == "hemisphere" else center[1] + rr * math.cos(ph)
                pz = center[2] + rr * math.sin(ph) * math.sin(th)
            elif topo_t in ("arc_circle", "cylinder", "cone"):
                a = 2 * math.pi * u
                # PARTICLE_SYSTEM:烟火的锥 / 柱在实心圆盘里出生(旧版是一圈空心环,烟柱中间是空的);环形(arc_circle)保持环
                rr = radius_m * math.sqrt(v) if (_look_pre and topo_t != "arc_circle") else radius_m * (0.85 + 0.3 * v)
                px = center[0] + rr * math.cos(a)
                py = center[1] + (v - 0.5) * float(tparams.get("height", 0.1))
                pz = center[2] + rr * math.sin(a)
            elif topo_t == "box":
                size = tparams.get("size", [2.0, 0.2, 2.0])
                px = center[0] + (u - 0.5) * float(size[0])
                py = center[1] + (v - 0.5) * float(size[1])
                pz = center[2] + (rnd.random() - 0.5) * float(size[2])
            elif EXEC_V2 and topo_t in TOPO_EXTRA:                  # TOPO_V2
                (px, py, pz), _ = sample_topology_point(topo_t, tparams, center, rnd, k, count)
            else:   # single_placement / 其它:点附近小抖动
                px = center[0] + (u - 0.5) * 0.06
                py = center[1] + (v - 0.5) * 0.06
                pz = center[2] + (rnd.random() - 0.5) * 0.06
            pts_m.append((px, py, pz))
            pts.append(tcp.unity_to_ue_cm((px, py, pz)))
        record_instances(eid, pts_m)                                     # RELATIONS_PATCH
        pts = _unflatten_pts(pts, eid)
        mesh, n = tcp.make_point_cloud_mesh(tools, MESH_DIR, f"SM_{_eff()}_cards_{eid}", pts)
        if AX.AGENT2 and n < 4:                                             # agent2:一两片卡的退化网格包围盒是零体积会被剔除,撑开
            _ext = unreal.Vector(300.0, 300.0, 300.0)
            mesh.set_editor_property("positive_bounds_extension", _ext)
            mesh.set_editor_property("negative_bounds_extension", _ext)
            unreal.EditorAssetLibrary.save_loaded_asset(mesh)
        zs = [p.z for p in pts]
        zmin_cm, zrange_cm = min(zs), max(max(zs) - min(zs), 1.0)
        if AX.AGENT2:
            zmin_cm -= 1.0        # agent2:最低那张卡 h=0 → fadeBottom=smoothstep(0,0,0) 未定义(单片卡整张消失),下移 1 cm 避开
        app = carrier.get("appearance") or {}
        colors = {}
        for tech in app.get("techniques", []) or []:
            for k in ("color", "color_to"):
                if k in (tech.get("params") or {}):
                    colors.setdefault(k, tech["params"][k])
        for k in ("color", "color_to"):
            if k in (app.get("params") or {}):
                colors.setdefault(k, app["params"][k])
        if "color" in colors:
            c0 = _hex_rgb(colors["color"]); c1 = _hex_rgb(colors.get("color_to", colors["color"]))
            lut_png = os.path.join(REPO_ROOT, "data", "gt", "d0", "luts_gen",
                                   f"lut_{effect_dir.split('/')[-1]}_{eid}.png")
            # 上升粒子的 LUT 沿寿命:出生亮、消亡暗(加法下变暗 = 变透明)
            if CARD_V2 and app.get("blend") in ("alpha", "alpha_composite", "masked", "opaque"):
                # EXEC_V2 alpha 卡片:变暗会变成黑,淡出交给不透明度(life);颜色只在 color_to → color 之间走(烟发黑)
                write_gradient_lut(lut_png, c1, c0, c_mid=tuple((a + b) // 2 for a, b in zip(c0, c1)))
            else:
                write_gradient_lut(lut_png, c1, (int(c0[0] * 0.25), int(c0[1] * 0.25), int(c0[2] * 0.25)), c_mid=c0)
        else:
            lut_png = "lut_fire.png"
        motions = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", [])}
        env = (element.get("phase") or {}).get("envelope") or {}
        start = float(env.get("start", 0.0))
        lifetime = float(rate.get("lifetime", 1.2))
        up = float(motions.get("velocity_direction", {}).get("up", 0.0))
        down = float(motions.get("velocity_direction", {}).get("down", 0.0))
        rise_cm_s = (up - down) * 100.0
        _v2vecs, _v2used = (card_v2_params(element, (tparams or {}).get("center", [0.0, 1.0, 0.0])) if CARD_V2 else (None, set()))
        if "velocity_direction" in motions and up == 0.0 and down == 0.0 and "velocity_direction" not in _v2used:
            rise_cm_s = 45.0
        if "force" in motions and rise_cm_s == 0.0 and "force" not in _v2used:
            rise_cm_s = -float(motions["force"].get("gravity", -0.3)) * 60.0
        if (_v2used & {"velocity_direction", "force"} or element.get("_orbit_trail")) and rise_cm_s == 0.0:
            rise_cm_s = 0.002                     # CARD_MOTION_V2:打开寿命循环(淡入淡出 + 颜色沿寿命),位移可忽略
        wander = float(motions.get("turbulence", {}).get("strength", 0.0)) * 60.0
        size_cm = float((carrier.get("params") or {}).get("size", 0.05)) * 100.0
        intensity = float((app.get("params") or {}).get("intensity", 1.0)) * 3.0
        # 错峰出现:每张卡按身份延迟至多 appearance 秒再淡入(雨从上"下起来"而不是整幅同时出现)
        spread = float(env.get("appearance", 0.3))
        # FLIPBOOK_PATCH:卡片也读 noise_mask(贴图 / bank: / flip:)与 flipbook{layout,fps};其余技法仍不适用于卡片
        _card_tex, _card_p8 = None, [0.0, 0.0, 0.0]
        _fb_fps = None
        for _t in app.get("techniques", []) or []:
            _tp = _t.get("params") or {}
            if _t.get("technique") == "noise_mask" and _tp.get("texture"):
                _card_tex = _tp["texture"]
            elif _t.get("technique") == "flipbook":
                _lay = str(_tp.get("layout", "8x8")).lower().split("x")
                if len(_lay) == 2 and _lay[0].isdigit() and _lay[1].isdigit():
                    _card_p8[0], _card_p8[1] = float(_lay[0]), float(_lay[1])
                _fb_fps = float(_tp.get("fps", 12.0))
        if isinstance(_card_tex, str) and _card_tex.startswith("flip:"):
            _g = flip_grid(_card_tex)
            if _g:
                _card_p8[0], _card_p8[1] = float(_g["cols"]), float(_g["rows"])
                _fps_c = float(_fb_fps if _fb_fps is not None else _g.get("fps_default", 12))
                _card_p8[2] = -abs(_fps_c) if _g.get("oneshot") else abs(_fps_c)   # TRUTH2_PATCH
        elif _fb_fps is not None and _card_p8[0] > 0:
            _card_p8[2] = _fb_fps
        _rgba = AX.card_rgba_asset(element, REPO_ROOT)                  # ASSET_SLOT:卡片彩色图集(资产槽关着时恒为 None)
        if _rgba:
            _card_tex, _card_p8 = _rgba["path"], list(_rgba["p8"])
            record["asset_slot_card"] = f"卡片彩色图集 {_rgba['ref']}(网格 {_card_p8[0]:.0f}x{_card_p8[1]:.0f},{_card_p8[2]:+.1f} fps,gain {_rgba['gain']:.3f})"
            REPORT.setdefault("agent_ext", []).append(f"{eid}: " + record["asset_slot_card"])
        _look = None if _rgba else card_look(_card_tex)                # PARTICLE_LOOK
        if _look and rise_cm_s == 0.0 and _card_p8[2] >= 0.0:
            rise_cm_s = 0.002                     # 静止的烟 / 火也走寿命循环(淡入淡出、序列图随寿命播、寿命内变大);一次播完的序列图照旧
        _alpha_card = CARD_V2 and app.get("blend") in ("alpha", "alpha_composite", "masked", "opaque")
        _pm = masters["points_alpha"] if _alpha_card else masters["points"]
        _p4_ax, _gfrom_ax = (start, 0.3, spread), unreal.Vector(0.0, 0.0, 0.0)
        if AGENT_EXT:                                                      # AGENT_EXT:卡片上溶解 / 闪烁 / 滚动 / 扭曲 / 色阶 / 显形 / 边缘光 / 抛物线 / 聚拢散开
            _axv, _ax_used, _gath = AX.card_ax_vecs(element, lambda q: tcp.unity_to_ue_cm(q), start, center)
            _v2vecs = dict(_v2vecs or {}); _v2vecs.update(_axv)
            _pm = masters["points_alpha_ax"] if _alpha_card else masters["points_ax"]
            if _gath:
                _p4_ax = (start + (_gath[3] if len(_gath) > 3 else 0.0), max(_gath[2], 0.05), spread, _gath[0])
                _gfrom_ax = tcp.unity_to_ue_cm(tuple(float(x) for x in _gath[1]))
            elif AX.AGENT2:                                                # agent2:没写聚拢时卡片不再从世界原点(地面)飞 0.3 s 到位
                _p4_ax = (start, 0.001, spread)
                _gfrom_ax = tcp.unity_to_ue_cm(tuple(float(x) for x in center))
                record["card_origin"] = "出生即在位(原默认从原点聚拢 0.3 s)"
            if "tumble" in motions:
                _ax_used.add("tumble")                                     # 翻滚本来就接了(P11.x),apply 表误标忽略
            if any(t.get("technique") == "iridescent" for t in (app.get("techniques") or [])):
                lut_png = AX.IRID_LUT; _ax_used.add("iridescent")          # 虹彩:彩虹色带沿寿命走
            element["_ax_used"] = sorted(_ax_used)
            if _ax_used:
                REPORT.setdefault("agent_ext", []).append(f"{eid}: 卡片补齐 {sorted(_ax_used)}")
        # d0 的 alpha 卡片颜色是在"一律加法"的旧执行器下调的(暗色叠在天空上成淡白烟);半透明下颜色即所见,会发黑。
        # 提亮系数把观感拉回原来的亮度,同时保留遮挡(烟发黑)
        _card_int = intensity * ALPHA_CARD_LIFT if _alpha_card else intensity
        if _rgba:                                                          # 图集颜色即所见:不乘 ×3 / 提亮,亮度 = intensity × gain
            _card_int = float((app.get("params") or {}).get("intensity", 1.0)) * _rgba["gain"]
            _v2vecs = dict(_v2vecs or {}); _v2vecs["P20"] = [_rgba["opacity"], 0.0, 1.0]
        _ccm = app.get("custom_material") if AGENT_EXT else None
        if isinstance(_ccm, dict):                                         # CUSTOM_CARD:卡片自定义材质
            _cblend = "additive" if str(_ccm.get("blend", "additive")) == "additive" else "alpha"
            _pm = build_points_master(tools, masters["_mpc"], _cblend, ax=True, custom=_ccm)
            _card_int = 1.0                                                # 亮度由 emissive_intensity 决定,不再乘卡片的 ×3 / 提亮
            record["custom_material"] = f"卡片自定义材质({_cblend}){',带 hlsl' if _ccm.get('hlsl') else ''} [{_pm.get_name()}]"
            if str(_ccm.get("lighting", "unlit")) == "lit":
                if AX.AGENT2:
                    REPORT.setdefault("agent_ext", []).append(f"{eid}: 卡片 lighting=lit 按近似受光出(上亮下暗)")   # agent2
                else:
                    degrade(eid, "custom_material.lighting=lit 在卡片上不生效(卡片没有法线),按 unlit 出")
            if _ccm.get("mask") and _card_tex is None:                     # 卡片的 mask = 卡片形状贴图
                _card_tex = _ccm["mask"]
            elif _ccm.get("mask"):
                degrade(eid, "卡片已有 noise_mask 贴图,custom_material.mask 不再叠加(形状用 noise_mask 那张)")
        mic = make_points_mic(tools, _pm, f"MIC_{eid}", effect_dir, lut_png,
                              _p4_ax, (size_cm, wander * 0.4, 1.0),
                              (0.0, zmin_cm, zrange_cm), _gfrom_ax, _card_int,
                              p7=(rise_cm_s if (rise_cm_s or "velocity_direction" in motions or "force" in motions) else 0.0,
                                  lifetime, wander),
                              struct_png=_card_tex, p8=tuple(_card_p8), extra_vecs=_v2vecs, look=_look,
                              spawn_jit_cm=_spawn_jitter(topo_t, tparams) if (_look and _par is None and abs(rise_cm_s) > 1.0) else (0.0, 0.0, 0.0),
                              moving=abs(rise_cm_s) > 1.0 or bool(_v2used & {"velocity_direction", "force"}))
        if _look:
            record["particle_look"] = _look
        if CARD_V2:
            record["card_v2"] = {"motion_used": sorted(_v2used), "motion_ignored": sorted(set(motions) - _v2used - {"turbulence"}),
                                 "master": _pm.get_name()}
        actor = spawn_mesh_actor(mesh, mic, unreal.Vector(0.0, 0.0, 0.0), unreal.Rotator(0.0, 0.0, 0.0), 1.0)
        actor.static_mesh_component.set_editor_property("bounds_scale", 6.0)
        record.update({"made": f"cards x{n}", "material": mic.get_path_name(),
                       "rise_cm_s": rise_cm_s, "lifetime": lifetime})
        return {"actor": actor, "motion": [], "scale": 1.0}, record

    if car in ("billboard", "strip"):
        sysp = retrieve_library(element)
        if sysp is None:
            degrade(eid, f"{car}/{topo_t} 在 v0 库里没有可检索的系统")
            return None, record
        system = unreal.EditorAssetLibrary.load_asset(sysp)
        if system is None:
            degrade(eid, f"库系统缺失 {sysp}")
            return None, record
        actor = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.NiagaraActor, loc)
        actor.get_components_by_class(unreal.NiagaraComponent)[0].set_asset(system)
        rad = float(tparams.get("radius", 0.5))
        actor.set_actor_scale3d(unreal.Vector(rad, rad, rad))
        record.update({"made": "library", "system": sysp,
                       "note": "结构按签名检索;外观(材质/颜色)未适配,是库原版的"})
        app_t = [t.get("technique") for t in (carrier.get("appearance") or {}).get("techniques", []) or []]
        if app_t or (carrier.get("appearance") or {}).get("params", {}).get("color"):
            degrade(eid, f"库检索 {sysp.split('/')[-1]}:树声明的外观({app_t or 'color'})未套用到库系统")
        return {"actor": actor, "motion": [], "scale": rad}, record

    if car == "mesh" and topo_t == "ring_stack":
        # 环堆叠龙卷风(torus mesh、侵蚀、逐环随机参数):
        # N 个 torus 环沿 Z 堆叠(Execution Index -> Z 偏移),半径按索引曲线放大(Scaling with Index -> Curve),
        # 逐环随机初始朝向/微倾/转速/tiling/侵蚀(Dynamic Parameter 逐粒子随机化 + Initial Orientation 随机),
        # 色阶 = Steps(Floor/Divide 硬分层),侵蚀 = EroAmt/EroSmooth(SmoothStep Min/Max)。
        # 第二层(更大更散的环)与地面平环 = 树里再给两个 ring_stack 元素;法线方向 WPO 径向扭曲母材质暂无(记账)。
        import random as _r
        cpp = carrier.get("params") or {}
        n_ring = max(1, int(tparams.get("rings", 24)))
        height = float(tparams.get("height", 3.8))
        r_b = float(tparams.get("radius_bottom", 0.25))
        r_t = float(tparams.get("radius_top", 1.8))
        ppow = float(tparams.get("profile_pow", 1.4))
        center = tparams.get("center", [0.0, 0.0, 0.0])
        overlap = float(tparams.get("overlap", 1.4))
        tilt = float(tparams.get("tilt_deg", 5.0))
        spin_jit = float(tparams.get("spin_jitter", 0.35))
        tile_jit = float(tparams.get("tile_jitter", 0.5))
        ero_top = tparams.get("erosion_top")
        rnd = _r.Random(int(tparams.get("seed", 11)))
        master, master_kind = pick_master(carrier.get("appearance"))
        params, st_png, lut_png, unmapped = technique_params(
            carrier, env, effect_dir, motion=element.get("motion", []), prim="funnel")
        for u in unmapped:
            degrade(eid, f"appearance.technique {u} 未映射到 M_VFX_Tree")
        params["P3"][0] = 0.0          # 环的 v 是管截面,不做高度衰减
        params["CapKill"] = 0.0
        if cpp.get("bands") is not None:
            params["P1"][0] = float(cpp.get("bands"))      # Floor/Divide 色阶数
        mesh = tcp.make_torus_mesh(tools, MESH_DIR, "SM_torus_ring_v1")   # 共用网格:存在即复用
        base_tile = float(params["P2"][1])
        base_ero = float(params["P1"][1])
        mot = [dict(m, params=dict(m.get("params") or {})) for m in element.get("motion", [])]
        base_spin = 0.0
        for m in mot:
            if m.get("technique") == "transform_curve":
                base_spin = float(m["params"].get("spin", 0.0))
        actors, motions = [], []
        step_m = height / max(n_ring - 1, 1)
        for i in range(n_ring):
            h = i / max(n_ring - 1, 1)
            r_m = r_b + (r_t - r_b) * (h ** ppow)
            pr = dict(params)
            pr["P1"] = list(params["P1"]); pr["P2"] = list(params["P2"])
            pr["P2"][1] = base_tile * (1.0 + tile_jit * (2.0 * rnd.random() - 1.0))
            pr["P2"][2] = float(params["P2"][2]) + 0.06 * rnd.random()
            if ero_top is not None:
                pr["P1"][1] = base_ero + (float(ero_top) - base_ero) * h
            pr["P1"][1] = max(0.0, min(0.95, pr["P1"][1] + 0.04 * (2.0 * rnd.random() - 1.0)))
            mic = make_mic(tools, master, f"MIC_{eid}_{i:02d}", pr, st_png, lut_png, effect_dir)
            loc_i = tcp.unity_to_ue_cm((float(center[0]), float(center[1]) + h * height, float(center[2])))
            rot_i = unreal.Rotator(roll=tilt * (2.0 * rnd.random() - 1.0), pitch=tilt * (2.0 * rnd.random() - 1.0),
                                   yaw=360.0 * rnd.random())
            a = spawn_mesh_actor(mesh, mic, loc_i, rot_i, 1.0)
            sxy = r_m * 100.0 / 50.0
            sz = overlap * step_m * 100.0 / 24.0 if n_ring > 1 else sxy * 0.3
            a.set_actor_scale3d(unreal.Vector(sxy, sxy, sz))
            actors.append(a)
            mm = [dict(m, params=dict(m["params"])) for m in mot]
            for m in mm:
                if m.get("technique") == "transform_curve":
                    m["params"]["spin"] = base_spin * (1.0 + spin_jit * (2.0 * rnd.random() - 1.0))
            motions.append(mm)
        record.update({"made": f"ring-stack x{n_ring}", "material": f"MIC_{eid}_00..{n_ring - 1:02d}",
                       "master": master_kind, "recipe": "torus_tornado"})
        return {"actor": actors[0], "motion": motions[0], "scale": 1.0,
                "extra_actors": actors[1:], "extra_motion": motions[1:]}, record

    if car == "mesh" and (topo_t in ("sphere", "hemisphere", "arc_circle", "cone", "torus", "box", "sequential")
                          or (EXEC_V2 and (topo_t in TOPO_EXTRA or topo_t == "cylinder"))):   # TOPO_V2;cylinder 补(以前"不处理"整棵落空)
        # MESH_PARTICLE_V2 —— mesh 粒子(碎屑/箭/叶/尖刺/环/烟团):在生成拓扑上撒 N 个 mesh,树的材质。
        # 拓扑:sphere/hemisphere 体内;arc_circle 平面环;cone 锥面(顶点在 center,向上张开);torus 环面;box 盒内;
        #       sequential 沿样条顺次(control_points)。
        # 载体参数:primitive / scale / scale_xyz / yaw_random_deg / upright(plane 正对相机)/ orient_outward(朝外)/
        #          orient_to_path(沿路径切向)/ stagger+life(逐 actor 生命窗口 + 逐 actor 材质起始,顺次/接力)。
        # 运动:orbit / transform_curve / projectile_arc(+stagger)/ tumble{rate}(随机轴自转)/
        #       velocity_direction{up,down,side,wind}+drag{strength}(带阻力漂移)。
        rate = (sp.get("rates") or [{}])[0]
        count = int(rate.get("count", 24))
        if count > 600:                                            # 一件一个 actor + MIC:一棵 1.3 万件编了 20 分钟还没完
            degrade(eid, f"spawn.rates count {count} 超出网格粒子上限,近似为 600")
            count = 600
        rad = float(tparams.get("radius", 0.4))
        center = tparams.get("center", [0.0, 1.0, 0.0])
        cpp_mp = carrier.get("params") or {}
        cpp_mp = facing_to_orientation(carrier, cpp_mp, eid)      # FACING_V2
        drop_scale = float(cpp_mp.get("scale", 0.05))
        import random as _r
        rnd = _r.Random(int(tparams.get("seed", 23)))
        master, master_kind = pick_master(carrier.get("appearance"))
        params, st_png, lut_png, unmapped = technique_params(
            carrier, env, effect_dir, motion=element.get("motion", []), prim="sphere")
        for u in unmapped:
            degrade(eid, f"appearance.technique {u} 未映射到 M_VFX_Tree")
        params["P3"][0] = 0.0
        _praw = cpp_mp.get("primitive", "sphere")
        if isinstance(_praw, str) and _praw.startswith("mesh:"):            # MESHREF_PATCH
            _relmesh = resolve_mesh_ref(_praw, f"{(REPORT.get('effect_id') or '?')}/{eid}")
            _praw = ("fbx:" + _relmesh) if _relmesh else "sphere"
            cpp_mp = dict(cpp_mp)
            cpp_mp["primitive"] = _praw
        _is_fbx = isinstance(_praw, str) and _praw.startswith("fbx:")       # TRUTH_PATCH:任意网格
        prim_mp = _praw if _is_fbx else PRIMITIVE_ALIAS.get(_praw, "sphere")
        if prim_mp == "plane" and resolve_orientation(cpp_mp, eid)["forward"] == "camera":
            prim_mp = "facing_quad"                           # FACING_QUAD_PATCH:朝相机的四边形,roll = 平面内旋转
        if prim_mp != "facing_quad" and not _is_fbx and not params.get("TexColor"):
            params["FresnelGain"] = max(params.get("FresnelGain", 0.0), 0.8)   # 平面四边形 / 真网格 / 贴图当颜色 不强制菲涅尔
        if prim_mp != "sphere":
            car_mp = dict(carrier); car_mp["params"] = dict(cpp_mp); car_mp["params"]["primitive"] = prim_mp
            mesh = resolve_mesh(tools, car_mp, eid)
        else:
            mesh = unreal.EditorAssetLibrary.load_asset(PRIMITIVES["sphere"])
        scale_xyz = cpp_mp.get("scale_xyz")
        _mf = mesh_frame(mesh) if _is_fbx else None                         # TRUTH_PATCH
        ORI = resolve_orientation(cpp_mp, eid)                               # ORIENT_VOCAB_PATCH
        orient_up = ORI["up"]
        pivot = ORI["pivot"]
        yaw_rand = ORI["yaw_jitter_deg"]
        roll_rand = ORI["roll_jitter_deg"]                         # ORIENT_VOCAB_PATCH
        upright = ORI["forward"] == "camera"
        orient_out = ORI["forward"] == "outward"
        orient_in = ORI["forward"] == "inward"
        orient_path = ORI["forward"] in ("path", "velocity")
        stagger = float(cpp_mp.get("stagger", 0.0))
        life = float(cpp_mp.get("life", 0.0))
        start0 = float(env.get("start", 0.0))
        pts = []
        _par = relation_points(element, count)                          # RELATIONS_PATCH
        if _par is not None:
            for q in _par:
                d = (q[0] - center[0], q[1] - center[1], q[2] - center[2])
                pts.append((q, d))
            record["spawned_from"] = (_parents_of(element) or [{}])[0].get("from")
        elif topo_t == "sequential":
            cps = tparams.get("control_points") or [[-1.0, 1.0, 0.0], [-0.3, 1.4, 0.3], [0.3, 1.4, -0.3], [1.0, 1.0, 0.0]]
            cps = [tuple(float(x) for x in c) for c in cps]
            for k in range(count):
                t = k / max(count - 1, 1)
                if AGENT_EXT and len(cps) >= 2 and len(cps) != 4:             # AGENT_EXT:穿过全部控制点(原执行器只取前 4 个)
                    p, d = AX.spline_point(cps, t)
                    pts.append((p, d))
                    continue
                p = tcp.cubic_bezier(cps[0], cps[1], cps[2], cps[3], t)
                p2 = tcp.cubic_bezier(cps[0], cps[1], cps[2], cps[3], min(1.0, t + 0.01))
                d = tuple(p2[i] - p[i] for i in range(3))
                pts.append((p, d))
        else:
            for k in range(count):
                u, v = rnd.random(), rnd.random()
                if topo_t in ("sphere", "hemisphere"):
                    th, ph = 2 * math.pi * u, math.acos(2 * v - 1)
                    rr = rad * (0.9 + 0.5 * rnd.random())
                    px = center[0] + rr * math.sin(ph) * math.cos(th)
                    py = center[1] + rr * math.cos(ph) * (0.6 if topo_t == "hemisphere" else 1.0)
                    pz = center[2] + rr * math.sin(ph) * math.sin(th)
                    if topo_t == "hemisphere":
                        py = center[1] + abs(py - center[1])
                    d = (px - center[0], py - center[1], pz - center[2])
                elif topo_t == "arc_circle":
                    th = 2 * math.pi * u
                    rr = rad * (0.9 + 0.5 * rnd.random())
                    px, py, pz = center[0] + rr * math.cos(th), center[1], center[2] + rr * math.sin(th)
                    d = (math.cos(th), 0.0, math.sin(th))
                    if tparams.get("plane","xz")=="xy":
                        px,py,pz=center[0]+rr*math.cos(th),center[1]+rr*math.sin(th),center[2]
                        d=(math.cos(th),math.sin(th),0.0)
                elif topo_t == "cone":
                    hgt = float(tparams.get("height", rad))
                    th = 2 * math.pi * u
                    tt = 0.35 + 0.65 * v
                    rr = rad * tt
                    px, py, pz = center[0] + rr * math.cos(th), center[1] + hgt * tt, center[2] + rr * math.sin(th)
                    d = (rr * math.cos(th), hgt * tt, rr * math.sin(th))
                elif topo_t == "torus":
                    tube = float(tparams.get("tube", rad * 0.15))
                    th, ph = 2 * math.pi * u, 2 * math.pi * v
                    rr = rad + tube * math.cos(ph)
                    px, py, pz = center[0] + rr * math.cos(th), center[1] + tube * math.sin(ph), center[2] + rr * math.sin(th)
                    d = (math.cos(th), 0.0, math.sin(th))
                elif EXEC_V2 and topo_t == "cylinder":               # 与卡片同口径:环上 + 高度内均匀
                    th = 2 * math.pi * u
                    rr = rad * math.sqrt(rnd.random())
                    px, py, pz = center[0] + rr * math.cos(th), center[1] + (v - 0.5) * float(tparams.get("height", 0.4)), center[2] + rr * math.sin(th)
                    d = (math.cos(th), 0.0, math.sin(th))
                elif EXEC_V2 and topo_t in TOPO_EXTRA:              # TOPO_V2
                    (px, py, pz), d = sample_topology_point(topo_t, tparams, center, rnd, k, count)
                else:
                    size = tparams.get("size", [2.0, 1.0, 2.0])
                    px = center[0] + (u - 0.5) * float(size[0])
                    py = center[1] + (v - 0.5) * float(size[1])
                    pz = center[2] + (rnd.random() - 0.5) * float(size[2])
                    d = None
                pts.append(((px, py, pz), d))
        mics = []
        if stagger > 0.0:
            tot_life = life if life > 0 else max(0.5, float(env.get("appearance", 0.3)) + float(env.get("climax", 0.3))
                                                 + float(env.get("sustain", 1.0)) + float(env.get("dissipation", 0.3)))
            for k in range(count):
                pk = dict(params); pk["P4"] = list(params["P4"]); pk["P5"] = list(params["P5"])
                pk["P4"][0] = start0 + k * stagger
                pk["P4"][1] = tot_life
                pk["P5"][0] = tot_life
                mics.append(make_mic(tools, master, f"MIC_{eid}_{k:02d}", pk, st_png, lut_png, effect_dir))
        else:
            mics = [make_mic(tools, master, f"MIC_{eid}", params, st_png, lut_png, effect_dir)] * count
        actors, windows = [], []
        record_instances(eid, [p for p, _ in pts])                          # RELATIONS_PATCH
        for k, (p, d) in enumerate(pts):
            loc_k = tcp.unity_to_ue_cm(p)
            if upright:
                rot_k = unreal.Rotator(roll=roll_rand * (rnd.random() - 0.5), pitch=0.0,
                                       yaw=yaw_rand * (rnd.random() - 0.5))
            elif (orient_out or orient_in or orient_path) and d is not None:
                dv = tcp.unity_to_ue_cm(d, 100.0)
                fwd = unreal.Vector(-dv.x, -dv.y, -dv.z) if orient_in else unreal.Vector(dv.x, dv.y, dv.z)
                if orient_up == "world_up":                                   # TRUTH_PATCH:长轴朝外 + 法线(X)朝上
                    rot_k = unreal.MathLibrary.make_rot_from_zx(fwd, unreal.Vector(0.0, 0.0, 1.0))
                else:
                    rot_k = unreal.MathLibrary.make_rot_from_z(fwd)
            else:
                rot_k = unreal.Rotator(roll=0.0, pitch=0.0, yaw=yaw_rand * rnd.random())
            if _mf is not None:                                               # TRUTH_PATCH:真网格先摆成 长轴=Z / 薄轴=X
                rot_k = unreal.MathLibrary.compose_rotators(_mf["pre_rot"], rot_k)
            if ORI["roll_deg"]:                                               # ORIENT_VOCAB_PATCH:绕自身朝向轴的固定滚转
                rot_k = unreal.MathLibrary.compose_rotators(unreal.Rotator(roll=ORI["roll_deg"], pitch=0.0, yaw=0.0), rot_k)
            jit_s = 0.6 + 0.8 * rnd.random()
            if _mf is not None:
                sc = drop_scale * jit_s * WORLD_SCALE_CM / _mf["half_len"] * 0.5   # scale = 最长边(米)
            else:
                sc = drop_scale * jit_s * WORLD_SCALE_CM / 50.0
            if pivot == "base" and d is not None and not orient_in:           # TRUTH_PATCH:根部落在生成点
                gap = (_mf["base_gap"] if _mf is not None else 50.0) * sc
                dvn = tcp.unity_to_ue_cm(d, 100.0)
                nrm_d = math.sqrt(dvn.x * dvn.x + dvn.y * dvn.y + dvn.z * dvn.z) or 1.0
                loc_k = unreal.Vector(loc_k.x + dvn.x / nrm_d * gap, loc_k.y + dvn.y / nrm_d * gap, loc_k.z + dvn.z / nrm_d * gap)
            a_mp = spawn_mesh_actor(mesh, mics[k], loc_k, rot_k, sc)
            if scale_xyz and _mf is None:
                jit = 0.8 + 0.4 * rnd.random()
                a_mp.set_actor_scale3d(unreal.Vector(float(scale_xyz[0]) * jit, float(scale_xyz[1]) * jit, float(scale_xyz[2]) * jit))
            actors.append(a_mp)
            if stagger > 0.0:
                t0 = start0 + k * stagger
                windows.append((t0, t0 + (life if life > 0 else 9.0)))
        record.update({"made": f"mesh-particles x{count}", "material": mics[0].get_path_name(),
                       "master": master_kind, "topology": topo_t})
        mots = {m.get("technique"): (m.get("params") or {}) for m in element.get("motion", [])}
        own = [m for m in element.get("motion", []) if m.get("technique") in ("orbit", "transform_curve", "projectile_arc")]
        tumble = mots.get("tumble")
        vel = mots.get("velocity_direction")
        drag = mots.get("drag")
        per_actor = []
        rnd2 = _r.Random(29)
        for k in range(len(actors)):
            mm = []
            tc = None
            for m in own:
                m2 = dict(m, params=dict(m.get("params") or {}))
                if m2.get("technique") == "orbit" and (orient_out or orient_in) and ORI["follow"]:
                    m2["params"]["face_radial"] = True                # ORBIT_FACE_PATCH
                if m2.get("technique") == "projectile_arc":
                    stag = float(m2["params"].get("stagger", 0.0))
                    m2["params"]["delay"] = float(m2["params"].get("delay", 0.0)) + stag * rnd2.random()
                if m2.get("technique") == "transform_curve":
                    tc = m2
                mm.append(m2)
            if tumble is not None or vel is not None:
                if tc is None:
                    tc = {"technique": "transform_curve", "params": {}}
                    mm.append(tc)
                if tumble is not None:
                    rate_t = float(tumble.get("rate", 0.6))
                    tc["params"]["spin"] = rate_t * (0.5 + rnd2.random()) * (1 if rnd2.random() < 0.5 else -1)
                    tc["params"]["spin_axis"] = tumble.get("axis") or rnd2.choice(["roll", "pitch", "yaw"])
                if vel is not None:
                    up = float(vel.get("up", 0.0)); dn = float(vel.get("down", 0.0))
                    side = float(vel.get("side", 0.0))
                    jx = side * (2.0 * rnd2.random() - 1.0) + float(vel.get("wind", 0.0)) * (0.6 + 0.8 * rnd2.random())
                    dr = [jx, (up - dn) * (0.7 + 0.6 * rnd2.random()), side * (2.0 * rnd2.random() - 1.0)]
                    radial = float(vel.get("radial", 0.0))
                    if radial != 0.0 and k < len(pts) and pts[k][1] is not None:
                        dvec = pts[k][1]; nrm = math.sqrt(sum(x * x for x in dvec)) or 1.0
                        jr = radial * (0.7 + 0.6 * rnd2.random())
                        dr = [dr[i] + dvec[i] / nrm * jr for i in range(3)]
                    tc["params"]["drift"] = dr
                    if drag is not None:
                        tc["params"]["drift_decay"] = float(drag.get("strength", 0.8))
            # 逐 actor 窗口:grow 以自己的窗口起点为零(否则全体按全局时钟同时长完)
            if stagger > 0.0 and tc is not None and tc["params"].get("grow"):
                g = dict(tc["params"]["grow"]); g["delay"] = start0 + k * stagger
                tc["params"]["grow"] = g
            per_actor.append(mm)
        item = {"actor": actors[0], "motion": per_actor[0] or [{"technique": "transform_curve", "params": {"pulse": 0.25}}],
                "scale": 1.0, "extra_actors": actors[1:], "extra_motion": per_actor[1:] if len(actors) > 1 else None}
        # MP_WINDOW_PATCH:延迟起始 + 消散/爆发类 reveal 的粒子组,没有 stagger 也要有生命窗口(否则第 0 帧就全亮)
        if not windows and start0 > 0.0:
            _rev = [(m.get("params") or {}).get("mode") for m in element.get("motion", []) if m.get("technique") == "reveal_progress"]
            if any(md in ("dissolve", "disappear", "vanish", "burst", "decay", "fade") for md in _rev):
                _tot = sum(float(env.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation"))
                windows = [(start0, start0 + (_tot if _tot > 0 else 9.0) + 0.1)] * len(actors)
        if windows:
            item["spawn_windows"] = windows
        return item, record

    degrade(eid, f"载体 {car} / 拓扑 {topo_t} v0 不处理")
    return None, record


def main():
    tree_path = os.environ.get("VFX_TREE")
    if not tree_path:
        raise SystemExit("VFX_TREE 未设置")
    tree = json.load(open(tree_path, encoding="utf-8"))
    AX.ASSET_TIME_MPCS.clear(); AX.ASSET_CURVES.clear()                                             # 资产槽:每棵树重新收集
    if AGENT_EXT:                                                          # AGENT_EXT:编译前改写成执行器能做的等价写法
        tree, _ax_notes = AX.normalize_tree(tree)
        for _n in _ax_notes:
            if _n.startswith("LIMIT:"):                                    # 扩展里的硬上限 → 明确降级(写进报告)
                _, _le, _lm = _n.split(":", 2)
                degrade(_le, _lm)
        REPORT.setdefault("agent_ext", []).extend(n for n in _ax_notes if not n.startswith("LIMIT:"))
    effect_id = tree["effect_id"]
    apply_camera_params(tree)
    REPORT["effect_id"] = effect_id
    effect_dir = f"{ROOT}/{effect_id}"
    tools = unreal.AssetToolsHelpers.get_asset_tools()

    mpc = ensure_mpc(tools)
    masters = {"additive": build_master(tools, mpc, "additive"),
               "alpha": build_master(tools, mpc, "alpha"),
               "lit": build_master(tools, mpc, "lit"),
               "points": build_points_master(tools, mpc),
               "points_alpha": build_points_master(tools, mpc, "alpha") if CARD_V2 else None,
               "_mpc": mpc}
    if AGENT_EXT:                                                          # AGENT_EXT:卡片补齐版点云母材质(原母材质不动)
        masters["points_ax"] = build_points_master(tools, mpc, ax=True)
        masters["points_alpha_ax"] = build_points_master(tools, mpc, "alpha", ax=True) if CARD_V2 else None

    # RELATIONS_PATCH:schema 4.3 的 relations 在树顶层 {type, source, target};按 target 摊到元素上
    _by_id = {e.get("id"): e for e in tree.get("elements", [])}
    # 只绑定 data/kb/relations_bind.json 登记的边;其余 relations 是标注,不改画面(见该文件 note)
    try:
        _bind_all = json.load(open(os.path.join(REPO_ROOT, "data", "kb", "relations_bind.json"), encoding="utf-8")).get("bind", {})
    except Exception:
        _bind_all = {}
    _bind = {(x.get("type"), x.get("source"), x.get("target")) for x in _bind_all.get(tree.get("effect_id") or "", [])}
    for _r in (tree.get("relations") or []):
        _tgt = _by_id.get(_r.get("target"))
        if CONFORM and _r.get("type") == "conforms" and _tgt is not None and _r.get("source") in _by_id:   # CONFORM
            _tgt["_conform_to"] = _r.get("source")
            REPORT.setdefault("relations_apply", []).append({"type": "conforms", "source": _r.get("source"), "target": _r.get("target"),
                                                             "status": "effective"})
            continue
        # EXEC_V2:白名单之外,只有父元素在公转时才绑定(子跟父转、emits 成拖尾)。静态或上升类父元素不绑:
        # d0 的子元素多是手摆位置,整体绑定会坍缩到父实例点(对比重渲实测变坏,见 relations_bind.json note)
        _bindable = EXEC_V2 and _r.get("type") in ("emits", "spawns", "samples") and _r.get("source") in _by_id \
            and any(m.get("technique") == "orbit" for m in (_by_id[_r["source"]].get("motion") or []))
        _bound = _tgt is not None and ((_r.get("type"), _r.get("source"), _r.get("target")) in _bind or _bindable)
        REPORT.setdefault("relations_apply", []).append({"type": _r.get("type"), "source": _r.get("source"), "target": _r.get("target"),
            "status": "effective" if _bound else ("label" if _r.get("type") in ("triggers", "conforms", "illuminates") else "ignored")})   # APPLY_REPORT
        if _bound:
            _tgt.setdefault("_rel_parents", []).append({"type": "spawns" if _r["type"] == "emits" else _r["type"],
                                                        "from": _r.get("source"), "on": None})
            if EXEC_V2:
                # EXEC_V2:子跟随父的整体运动 —— 父在 orbit / 自转时,子继承同一个 orbit(同圆心同角速度,出生在父实例点上即同相位)
                _pm = {m.get("technique"): m for m in (_by_id[_r["source"]].get("motion") or [])}
                _cm = {m.get("technique") for m in (_tgt.get("motion") or [])}
                if "orbit" in _pm and "orbit" not in _cm:
                    _tgt["motion"] = list(_tgt.get("motion") or []) + [json.loads(json.dumps(_pm["orbit"]))]
                    _tgt["_orbit_trail"] = _r.get("type") == "emits"
                    REPORT.setdefault("exec_v2_inherited_motion", []).append({"element": _tgt.get("id"), "from": _r.get("source"), "motion": "orbit"})
                elif "projectile_arc" in _pm:
                    degrade(_tgt.get("id", "?"), f"父 {_r.get('source')} 走 projectile_arc,子元素不跟随轨迹(只落在父的起点)")
        elif _r.get("type"):
            # triggers/conforms/illuminates 是标注(模型要学的归属),执行器不改画面,不算降级、不挡渲染闸
            REPORT.setdefault("relations_annotation_only", []).append({"element": _r.get("target"), "type": _r.get("type"), "from": _r.get("source")})
    placed = []
    screen_items = []                                                      # SCREEN_PATCH
    PLACED_ITEMS.clear()                                                   # CONFORM
    for element in order_by_relations(tree.get("elements", [])):        # RELATIONS_PATCH
        if element.get("kind") == "screen":                                # SCREEN_PATCH:画面层不落地,交给 build_sequence
            if SCREEN:
                screen_items.append(element)
                REPORT["elements"].append({"id": element["id"], "made": "screen", "resolved": {"screen": True}})
            else:
                degrade(element["id"], "screen 元素(画面层)需要 VFX_SCREEN=1,本次跳过")
                REPORT["elements"].append({"id": element["id"], "made": None, "error": "screen layer disabled"})
            continue
        _mics_before = set(RESOLVED_MICS)          # RESOLVED_PATCH
        AX_SURF.clear()
        _topo0 = (((element.get("spawn") or {}).get("topology") or [{}])[0]).get("technique")
        if AGENT_EXT and _topo0 in ("mesh_surface", "skinned_surface") and element.get("_conform_to"):
            _sp, _si = conform_points(element["_conform_to"], 4000)
            if _sp:
                _cl = (PLACED_ITEMS.get(element["_conform_to"]) or {}).get("actor")
                _cu = AX.ue_to_unity_m(_cl.get_actor_location())[0] if _cl is not None else (0.0, 0.0, 0.0)
                AX_SURF["pts"] = [AX.ue_to_unity_m(v, (_cu[0], _cu[2])) for v in _sp]
                REPORT.setdefault("agent_ext", []).append(f"{element['id']}: 从人台真实网格采了 {len(_sp)} 个表面点")
            else:
                REPORT.setdefault("agent_ext", []).append(f"{element['id']}: 人台表面采点失败({_si}),退回胶囊近似")
        if AGENT_EXT:                                   # custom_material 写在 appearance 或 appearance.params 里都认
            for _c in element.get("carriers") or []:
                _ap = _c.get("appearance") or {}
                _pp = _ap.get("params") or {}
                if isinstance(_pp.get("custom_material"), dict) and not isinstance(_ap.get("custom_material"), dict):
                    _ap["custom_material"] = _pp.pop("custom_material")
        try:
            item, record = place_element(tools, masters, element, effect_dir)
        except Exception as exc:
            degrade(element["id"], f"{type(exc).__name__}: {exc}")
            record = {"id": element["id"], "made": None, "error": str(exc)}
            item = None
        AX_SURF.clear()
        if AGENT_EXT and item is not None and ((element.get("carriers") or [{}])[0]).get("topology") != "billboard":
            item["motion_ext"] = [m for m in (element.get("motion") or []) if m.get("technique") in AX.MERGE_EXT]
            if ((element.get("carriers") or [{}])[0]).get("topology") == "mesh":   # AGENT_EXT:网格沿样条流动的路径
                _fs = AX.flow_spec(element)
                if _fs:
                    item["flow_cm"] = _fs
                    REPORT.setdefault("agent_ext", []).append(f"{element['id']}: 沿样条流动(路径 {_fs['L_m']:.2f} m,{'一次' if _fs['once'] else '循环'})")
        if AGENT_EXT and item is not None and "center_cm" not in item:  # AGENT_EXT:元素中心给聚拢散开 / 径向速度用
            _tp0 = ((((element.get("spawn") or {}).get("topology") or [{}])[0]).get("params") or {})
            _c0 = _tp0.get("center") or _tp0.get("position") or [0.0, 1.0, 0.0]
            item["center_cm"] = tcp.unity_to_ue_cm(tuple(float(x) for x in _c0))
        _cm = ((((element.get("carriers") or [{}])[0]).get("appearance") or {}).get("custom_material"))
        _app_p = (((((element.get("carriers") or [{}])[0]).get("appearance") or {}).get("params")) or {})
        _misplaced = sorted(k for k in ("hlsl", "emissive", "emissive_intensity", "fresnel", "scroll", "base_color")
                            if k in _app_p)
        if AGENT_EXT and _misplaced and not isinstance(_cm, dict):      # 自定义材质字段写进了 appearance.params,原来静默不生效
            degrade(element["id"], f"appearance.params 里的 {_misplaced} 不生效:这些是自定义材质的字段,"
                                   "要写在 appearance.custom_material 里({\"blend\": …, \"emissive\": …, \"hlsl\": …}),不是 params")
        if AGENT_EXT and item is not None and isinstance(_cm, dict) and \
                ((element.get("carriers") or [{}])[0]).get("topology") == "billboard":
            # CUSTOM_CARD:卡片的自定义材质在点云卡片分支里已经接进母材质;这里不能再整张换材质(会塌)
            if record.get("custom_material"):
                REPORT.setdefault("agent_ext", []).append(f"{element['id']}: {record['custom_material']}")
            else:
                degrade(element["id"], f"custom_material 没用上:这个卡片元素做成了 {record.get('made')}(不是点云卡片,"
                                       "例如 reuse=library 的库系统),自定义材质只接在点云卡片上")
            _cm = None
        if AGENT_EXT and item is not None and isinstance(_cm, dict):           # AGENT_EXT:自定义材质替换该元素的材质
            try:
                _mp = None
                if _cm.get("mask"):
                    _mr = resolve_texture_ref(_cm["mask"], f"{effect_id}/{element['id']}/custom_mask")
                    _mp = _mr if os.path.isabs(_mr) else os.path.join(REPO_ROOT, _mr)
                    _mp = _mp if os.path.isfile(_mp) else None
                _xt = {}
                for _tn, _tr in ((_cm.get("textures") or {}) if AX.AGENT2 else {}).items():     # agent2:多贴图槽
                    _r = resolve_texture_ref(str(_tr), f"{effect_id}/{element['id']}/custom_{_tn}")
                    _r = _r if os.path.isabs(_r) else (os.path.join(REPO_ROOT, _r) if os.path.exists(os.path.join(REPO_ROOT, _r)) else os.path.join(NOISE_DIR, _r))
                    if not os.path.isfile(_r):
                        raise RuntimeError(f"custom_material.textures.{_tn} 找不到: {_tr}")
                    _xt[str(_tn)] = _r
                _cm_use = _cm
                if item.get("card_meta") and AX.AGENT2:                   # 程序卡片:补卡片版变量 idx / prog / col / a(网格版材质本来没有)
                    _pp0 = (((element.get("carriers") or [{}])[0]).get("appearance") or {}).get("params") or {}
                    _cm_use = dict(_cm)
                    _cm_use["scalars"] = dict(_cm.get("scalars") or {}, idx=0.0, life0=0.0, life1=3.0)
                    _cm_use["vectors"] = dict(_cm.get("vectors") or {}, col0=str(_pp0.get("color", "#ffffff")),
                                              col1=str(_pp0.get("color_to", _pp0.get("color", "#ffffff"))))
                    _cm_use["hlsl"] = ("float prog = saturate((TreeTime - life0) / max(life1 - life0, 1e-3)); "
                                       "float3 col = lerp(col0.rgb, col1.rgb, prog); float a = op;\n" + str(_cm.get("hlsl") or ""))
                _mat, _cmnote = AX.build_custom_material(unreal, tools, mpc, effect_dir, f"M_cm_{element['id']}", _cm_use,
                                                        (element.get("phase") or {}).get("envelope") or {}, _mp, import_tex_cached, extra_tex=_xt)
                if item.get("card_meta") and AX.AGENT2:
                    _ncm = apply_gen_card_mics(tools, item, _mat, effect_dir, element["id"])
                    _cmnote += f",程序卡片每片 idx / life 单独一个子实例"
                else:
                    _ncm = AX.apply_material(unreal, item, _mat)
                REPORT.setdefault("agent_ext", []).append(f"{element['id']}: {_cmnote},换了 {_ncm} 个材质槽")
                if _ncm == 0:
                    degrade(element["id"], "custom_material 只作用在网格 / 条带 / 卡片网格上,这个元素没有可换材质的网格(粒子系统不换)")
            except Exception as _cex:
                degrade(element["id"], f"custom_material 没建成: {type(_cex).__name__}: {str(_cex)[:200]}")
        if AX.ASSET_SLOT and item is not None and any(AX.is_slot_ref(_a) for _a in (element.get("assets") or [])):
            try:                                                           # 资产槽:树里引用建好的 UE 网格 / 材质
                _sn, _sb = AX.apply_asset_slot(unreal, item, element)
                for _n in _sn:
                    REPORT.setdefault("agent_ext", []).append(f"{element['id']}: {_n}")
                for _b in _sb:
                    degrade(element["id"], _b)
            except Exception as _aex:
                degrade(element["id"], f"资产槽没用上: {type(_aex).__name__}: {str(_aex)[:200]}")
        if item is not None:
            PLACED_ITEMS[element["id"]] = item                             # CONFORM:贴合目标查这里
        # RESOLVED_PATCH:这一元素新建的 MIC/灯 + 落地 actor 的实际变换 + 实际生效的运动
        _new = {k: RESOLVED_MICS[k] for k in RESOLVED_MICS if k not in _mics_before}
        _res = {"materials": _new}
        try:                                                     # ORIENT_VOCAB_PATCH:规范朝向进 resolved
            _res["orientation"] = resolve_orientation((element.get("carriers") or [{}])[0].get("params") or {}, element.get("id", "?"))
        except Exception:
            pass
        if item is not None:
            _acts = [item["actor"]] + list(item.get("extra_actors") or [])
            _mots = [item.get("motion", [])] + list(item.get("extra_motion") or [])
            _res["n_actors"] = len(_acts)
            _res["actors"] = [_actor_info(a, _mots[k] if k < len(_mots) and _mots[k] is not None else item.get("motion", []))
                              for k, a in enumerate(_acts[:64])]
            if item.get("spawn_windows"):
                _res["spawn_windows"] = item["spawn_windows"]
            if item.get("light_env"):
                _res["light"] = item["light_env"]
        record["resolved"] = _res
        try:
            import apply_report as _ar                                                 # APPLY_REPORT
            record["apply"] = _ar.build_apply(element, [d["what"] for d in REPORT["degraded"] if d.get("element") == element.get("id")],
                                              EXEC_V2, REPO_ROOT)
            if AGENT_EXT and not element.get("_ax_used"):
                element["_ax_used"] = AX.ax_used_noncard(element)          # 网格 / 条带上补齐的写法
            if AGENT_EXT and element.get("_ax_used"):                     # AGENT_EXT:补齐了的写法改记生效(apply 表是早期的实测)
                for _f in (record["apply"].get("fields") or []):
                    if _f.get("value") in element["_ax_used"] and _f.get("status") in ("ignored", "unknown"):
                        _f["status"] = "effective"; _f["by"] = "agent_ext"
        except Exception as _ex:
            record["apply"] = {"error": str(_ex)}
        REPORT["elements"].append(record)
        if item is not None:
            # 半透排序:同位置的两层(纸 + 符文)靠包围盒距离排序不可靠,树里给 sort_priority 显式压层
            sp_ = ((element.get("carriers") or [{}])[0].get("params") or {}).get("sort_priority")
            if sp_ is not None:
                for a in [item["actor"]] + list(item.get("extra_actors") or []):
                    comp = getattr(a, "static_mesh_component", None)
                    if comp is not None:
                        comp.set_editor_property("translucency_sort_priority", int(sp_))
            item["_elem"] = element                                        # agent3 自带灯要看元素的角色 / 颜色 / 包络
            placed.append(item)

    if AX.AGENT4 and AX.OVERLAYS:
        # agent4:把 overlay 材质贴到目标网格(人台 / 树里某个 mesh 元素)的 overlay 槽;目标不在就记降级
        _char = AX._char_id(tree)
        for _oe, _ospec, _otg, _oenv in AX.OVERLAYS:
            _tid = _char if (_otg in AX.CHAR_ALIAS or _otg == _char) else _otg
            _hit = [it for it in placed if ((it.get("_elem") or {}).get("id") == _tid)]
            _n = 0
            _shells = []
            try:
                _omp = None
                if _ospec.get("mask"):
                    _omr = resolve_texture_ref(_ospec["mask"], f"{effect_id}/{_oe}/overlay_mask")
                    _omp = _omr if os.path.isabs(_omr) else os.path.join(REPO_ROOT, _omr)
                    _omp = _omp if os.path.isfile(_omp) else None
                _omic, _onote = AX.build_custom_material(unreal, tools, mpc, effect_dir, f"M_ovl_{_oe}", _ospec, _oenv, _omp, import_tex_cached)
            except Exception as _obe:  # noqa: BLE001
                degrade(_oe, f"overlay 材质没建成: {type(_obe).__name__}: {str(_obe)[:160]}")
                continue
            for it in _hit:
                for a in [it["actor"]] + list(it.get("extra_actors") or []):
                    for comp in a.get_components_by_class(unreal.MeshComponent):
                        comp.set_overlay_material(_omic); _n += 1
                        # 实测:set_overlay_material 回读正常但序列渲染里不显示(spawnable 模板 / MRQ 不走 overlay 通道)。
                        # 改用"壳":同网格同位置再放一个 actor,放大 1.2%,挂效果材质;包络由材质自己管。overlay 槽照设,两边都在。
                        try:
                            _sm = comp.get_editor_property("static_mesh") if isinstance(comp, unreal.StaticMeshComponent) else None
                            if _sm is not None:
                                _sh = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.StaticMeshActor, a.get_actor_location(), a.get_actor_rotation())
                                _sh.static_mesh_component.set_static_mesh(_sm)
                                _sh.static_mesh_component.set_material(0, _omic)
                                for _mi in range(1, _sh.static_mesh_component.get_num_materials()):
                                    _sh.static_mesh_component.set_material(_mi, _omic)
                                _sh.static_mesh_component.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
                                _sh.static_mesh_component.set_editor_property("cast_shadow", False)
                                _sc = a.get_actor_scale3d()
                                _sh.set_actor_scale3d(unreal.Vector(_sc.x * 1.012, _sc.y * 1.012, _sc.z * 1.012))
                                _shells.append(_sh)
                        except Exception as _she:  # noqa: BLE001
                            REPORT.setdefault("agent_ext", []).append(f"{_oe}: overlay 壳没建成 {type(_she).__name__}: {str(_she)[:80]}")
                        try:
                            _rb = comp.get_editor_property("overlay_material")
                            REPORT.setdefault("agent_ext", []).append(f"{_oe}: overlay 回读 {_rb.get_name() if _rb else None} on {a.get_name()} / {comp.get_name()} 可见 {comp.is_visible()}")
                        except Exception as _rbe:  # noqa: BLE001
                            REPORT.setdefault("agent_ext", []).append(f"{_oe}: overlay 回读失败 {type(_rbe).__name__}: {str(_rbe)[:80]}")
            if _shells:
                placed.append({"actor": _shells[0], "extra_actors": _shells[1:], "motion": [], "scale": 1.0, "_elem": {"id": _oe, "role": "support_form"}})
            for rec in REPORT["elements"]:
                if rec.get("id") == _oe:
                    rec["made"] = f"overlay on {_tid} ×{_n}(壳 {len(_shells)})" if _n else "overlay(目标不在)"
            if _n:
                REPORT.setdefault("agent_ext", []).append(f"{_oe}: agent4 角色表面效果贴到 {_tid}({_n} 个网格组件)")
            else:
                degrade(_oe, f"overlay 目标 {_otg} 没落地(树里没有这个 mesh 元素 / 人台),表面效果没画")
        AX.OVERLAYS.clear()

    if AX.AGENT3 and placed and not any(rec.get("made") == "PointLight" for rec in REPORT["elements"]):
        # agent3:树里一盏灯都没写时,给 main_form / event_burst 的加法亮元素各配一盏随包络的点光(颜色 = 元素色,照亮角色和地面)
        _n_auto = 0
        for it in list(placed):
            el = it.get("_elem") or {}
            car0 = (el.get("carriers") or [{}])[0]
            app0 = car0.get("appearance") or {}
            if el.get("role") not in ("main_form", "event_burst") or car0.get("topology") not in ("billboard", "mesh", "strip"):
                continue
            if str(app0.get("blend", "additive")) != "additive" or _n_auto >= 3:
                continue
            pp0 = app0.get("params") or {}
            tp0 = (((el.get("spawn") or {}).get("topology") or [{}])[0].get("params") or {})
            pos0 = tp0.get("position") or tp0.get("center")
            try:
                if pos0 is not None:
                    _lloc = tcp.unity_to_ue_cm((float(pos0[0]), float(pos0[1]), float(pos0[2])), WORLD_SCALE_CM)
                else:
                    _lloc = it["actor"].get_actor_location()
                _lloc = unreal.Vector(_lloc.x, _lloc.y, max(_lloc.z, 25.0))
                la = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.PointLight, _lloc)
                lc = la.get_components_by_class(unreal.PointLightComponent)[0]
                lc.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
                _pk = max(0.8, min(0.9 * float(pp0.get("intensity", 1.0) or 1.0), 2.5))
                lc.set_intensity(_pk); lc.set_attenuation_radius(260.0); lc.set_editor_property("cast_shadows", False)
                if pp0.get("color"):
                    _r, _g, _b = _hex_rgb(pp0["color"])
                    lc.set_light_color(unreal.LinearColor(_r / 255.0, _g / 255.0, _b / 255.0, 1.0))
                env0 = (el.get("phase") or {}).get("envelope") or {}
                placed.append({"actor": la, "motion": [], "scale": 1.0,
                               "light_env": {"start": float(env0.get("start", 0.0)), "appearance": max(float(env0.get("appearance", 0.1)), 0.05),
                                             "total": max(sum(float(env0.get(k, 0.0)) for k in ("appearance", "climax", "sustain", "dissipation")), 0.2),
                                             "dissipation": float(env0.get("dissipation", 0.1)), "peak": _pk}})
                REPORT.setdefault("agent_ext", []).append(f"{el.get('id')}: agent3 自带点光({_pk:.1f} cd,随包络,颜色 {pp0.get('color')})")
                _n_auto += 1
            except Exception as _lex:
                REPORT.setdefault("agent_ext", []).append(f"{el.get('id')}: agent3 自带点光没建成 {type(_lex).__name__}: {str(_lex)[:80]}")

    if not placed:
        raise RuntimeError(f"{effect_id}: 没有任何元素落地")
    seq_path = build_sequence(tools, effect_id, placed, mpc, screen_items)   # SCREEN_PATCH
    REPORT["sequence"] = seq_path

    REPORT["resolved_schema"] = "resolved/v1"          # RESOLVED_PATCH
    REPORT["scene"] = _scene_info()
    out_dir = os.environ.get("VFX_REPORT_DIR") or os.path.join(REPO_ROOT, "data", "gt", "d0", "compiled")
    os.makedirs(out_dir, exist_ok=True)
    if BANK_PICKS:
        REPORT["texture_bank"] = BANK_PICKS          # TEXBANK_PATCH:树↔具体贴图的对应关系
    with open(os.path.join(out_dir, f"{effect_id}.report.json"), "w", encoding="utf-8") as h:
        json.dump(REPORT, h, ensure_ascii=False, indent=1)
    made = sum(1 for r in REPORT["elements"] if r.get("made"))
    log(f"{effect_id}: {made}/{len(REPORT['elements'])} 元素落地, "
        f"{len(REPORT['degraded'])} 处降级 -> {seq_path}")


main()
