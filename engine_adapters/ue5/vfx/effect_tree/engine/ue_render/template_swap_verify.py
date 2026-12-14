# -*- coding: utf-8 -*-
"""template_swap_verify.py —— 库 Niagara 模板换贴图的验证;tree_compile_b 复用其中的 import_tex。

四类库模板 × [库原版 | 换 v5 生成贴图],唯一变量是渲染器材质的贴图:
  fire      NS_Fire                      路1:User.Flame Material 用户参数
  electric  NS_Player_Electricity_Looping 路2:插件 SwapNiagaraRendererMaterials
  smoke     NS_Smoke_Plume                路2(复制副本换,原资产零污染)
  explosion NS_Explosion_Small            路2(decal/light 渲染器保留)
v5 贴图 = 生成的 RGBA 贴图。

用法:
  UnrealEditor-Cmd.exe <project>.uproject ^
      -ExecutePythonScript="<本文件>"
产出: /Game/VFXGenEngine/Sequences/seq_ts_<cat>_{orig,v5}_c0
"""

import os
import sys

import unreal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_sequence import _camera_transform  # noqa: E402

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
TEX_DIR = os.path.join(REPO_ROOT, "data", "tex3b", "task2_v5", "engine_pack_v5", "textures")
MASTER = "/Game/VFXGenEngine/S1/M_VFX_Master"
DST = "/Game/VFXGenEngine/SwapFX"
SEQ_DIR = "/Game/VFXGenEngine/Sequences"
FPS = 30
N_FRAMES = 120

# (类, 模板系统, 换装路径, v5贴图, 相机(距离,高度))
CASES = [
    ("fire", "/Game/NiagaraExamples/FX_Misc/NS_Fire", "userparam",
     "vfx_v5_fire_0.png", (3.2, 1.3)),
    ("electric", "/Game/NiagaraExamples/FX_Player/NS_Player_Electricity_Looping",
     "swap", "vfx_v5_electric_1.png", (3.2, 1.2)),
    ("smoke", "/Game/NiagaraExamples/FX_Smoke/NS_Smoke_Plume", "swap",
     "vfx_v5_smoke_0.png", (5.5, 2.2)),
    ("explosion", "/Game/NiagaraExamples/FX_Explosions/NS_Explosion_Small", "swap",
     "vfx_v5_explosion_1.png", (4.2, 1.4)),
]


def import_tex(tools, path, name):
    asset_path = f"{DST}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(asset_path):
        unreal.EditorAssetLibrary.delete_asset(asset_path)
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", path)
    task.set_editor_property("destination_path", DST)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("save", True)  # -game 独立进程,必须落盘
    task.set_editor_property("replace_existing", True)
    tools.import_asset_tasks([task])
    tex = unreal.EditorAssetLibrary.load_asset(asset_path)
    if isinstance(tex, unreal.Texture2D):
        tex.set_editor_property("never_stream", True)
        unreal.EditorAssetLibrary.save_asset(asset_path)
        return tex
    return None


def build_translucent_master(tools):
    """M_VFX_Master_Alpha:烟/尘/爆类的半透明变体(方案B 按类别分口径)。
    opacity = Tex.a × ParticleColor.a(覆盖度口径,黑烟也挡光),
    emissive = Tex.rgb × Tint × ParticleColor(暗色即暗色,不加亮)。"""
    path = f"{MASTER}_Alpha"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    mat = tools.create_asset("M_VFX_Master_Alpha", MASTER.rsplit("/", 1)[0],
                             unreal.Material, unreal.MaterialFactoryNew())
    mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    mat.set_editor_property("two_sided", True)
    mat.set_editor_property("used_with_niagara_sprites", True)
    mat.set_editor_property("used_with_niagara_ribbons", True)
    mel = unreal.MaterialEditingLibrary
    tex = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -700, -160)
    tex.set_editor_property("parameter_name", "BaseTexture")
    tint = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -700, 100)
    tint.set_editor_property("parameter_name", "Tint")
    tint.set_editor_property("default_value", unreal.LinearColor(1, 1, 1, 1))
    pc = mel.create_material_expression(mat, unreal.MaterialExpressionParticleColor, -700, 300)
    m1 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -420, -100)
    mel.connect_material_expressions(tex, "RGB", m1, "A")
    mel.connect_material_expressions(tint, "", m1, "B")
    m2 = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -240, -100)
    mel.connect_material_expressions(m1, "", m2, "A")
    mel.connect_material_expressions(pc, "", m2, "B")
    mel.connect_material_property(m2, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    oa = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -240, 120)
    mel.connect_material_expressions(tex, "A", oa, "A")
    mel.connect_material_expressions(pc, "A", oa, "B")
    mel.connect_material_property(oa, "", unreal.MaterialProperty.MP_OPACITY)
    mel.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset(path)
    return path


def make_mic(tools, name, tex, parent=None):
    full = f"{DST}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(full):
        unreal.EditorAssetLibrary.delete_asset(full)
    mic = tools.create_asset(name, DST, unreal.MaterialInstanceConstant,
                             unreal.MaterialInstanceConstantFactoryNew())
    mic.set_editor_property("parent",
                            unreal.EditorAssetLibrary.load_asset(parent or MASTER))
    mel = unreal.MaterialEditingLibrary
    mel.set_material_instance_texture_parameter_value(mic, "BaseTexture", tex)
    mel.set_material_instance_scalar_parameter_value(mic, "PassMode", 0.0)
    mel.set_material_instance_scalar_parameter_value(mic, "EmissiveIntensity", 2.0)
    mel.set_material_instance_vector_parameter_value(
        mic, "Tint", unreal.LinearColor(1, 1, 1, 1))  # v5 贴图自带颜色
    unreal.EditorAssetLibrary.save_asset(full)
    return mic


def build_seq(name, ns_path, cam, user_mat=None, user_colors=None):
    """user_colors: {"User.Flame Color": (r,g,b), ...}

    色板的注入点是 Niagara 的 LinearColor 用户参数,不是材质 —— M_Flames 没有
    颜色参数,色相来自 ParticleColor,而 NS_Fire 把它暴露成 User.Flame Color /
    User.Smoke Color(实测 11 个用户参数)。改这个才换得动色板。"""
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    ns = unreal.EditorAssetLibrary.load_asset(ns_path)
    seq_path = f"{SEQ_DIR}/seq_{name}_c0"
    if unreal.EditorAssetLibrary.does_asset_exist(seq_path):
        unreal.EditorAssetLibrary.delete_asset(seq_path)
    seq = tools.create_asset(f"seq_{name}_c0", SEQ_DIR,
                             unreal.LevelSequence, unreal.LevelSequenceFactoryNew())
    seq.set_display_rate(unreal.FrameRate(FPS, 1))
    seq.set_playback_start(0)
    seq.set_playback_end(N_FRAMES)

    actor = unreal.EditorLevelLibrary.spawn_actor_from_class(
        unreal.NiagaraActor, unreal.Vector(0, 0, 10))
    comp = actor.get_components_by_class(unreal.NiagaraComponent)[0]
    comp.set_asset(ns)
    if user_mat is not None:
        comp.set_variable_material("User.Flame Material", user_mat)
    for pname, rgb in (user_colors or {}).items():
        comp.set_variable_linear_color(
            pname, unreal.LinearColor(rgb[0], rgb[1], rgb[2],
                                      rgb[3] if len(rgb) > 3 else 1.0))
    seq.add_spawnable_from_instance(actor)
    actor.destroy_actor()

    camera = {"preset": "front", "distance": cam[0], "height": cam[1]}
    loc, rot = _camera_transform(camera)
    cam_a = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.CineCameraActor, loc, rot)
    cine = cam_a.get_cine_camera_component()
    fb = cine.get_editor_property("filmback")
    fb.set_editor_property("sensor_width", 24.0)
    fb.set_editor_property("sensor_height", 24.0)
    cine.set_editor_property("filmback", fb)
    cine.set_editor_property("current_focal_length", 28.0)
    pps = cine.get_editor_property("post_process_settings")
    pps.set_editor_property("override_auto_exposure_min_brightness", True)
    pps.set_editor_property("override_auto_exposure_max_brightness", True)
    pps.set_editor_property("auto_exposure_min_brightness", 2.2)
    pps.set_editor_property("auto_exposure_max_brightness", 2.2)
    cine.set_editor_property("post_process_settings", pps)
    cb = seq.add_spawnable_from_instance(cam_a)
    cam_a.destroy_actor()
    cut = seq.add_track(unreal.MovieSceneCameraCutTrack)
    cs = cut.add_section()
    cs.set_range(0, N_FRAMES)
    bid = unreal.MovieSceneObjectBindingID()
    bid.set_editor_property("guid", cb.get_id())
    cs.set_editor_property("camera_binding_id", bid)
    unreal.EditorAssetLibrary.save_asset(seq_path)
    unreal.log(f"[tswap] {seq_path}")


TRANSLUCENT_CATS = {"smoke", "explosion", "dust"}  # 方案B:烟尘爆走覆盖度口径


def main():
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    alpha_master = build_translucent_master(tools)
    for cat, ns_path, mode, tex_file, cam in CASES:
        tex = import_tex(tools, os.path.join(TEX_DIR, tex_file), f"T_v5_{cat}")
        if tex is None:
            unreal.log_warning(f"[tswap] {cat}: 贴图导入失败")
            continue
        parent = alpha_master if cat in TRANSLUCENT_CATS else None
        mic = make_mic(tools, f"MIC_v5_{cat}", tex, parent)
        # 原版
        build_seq(f"ts_{cat}_orig", ns_path, cam)
        # 换装版
        if mode == "userparam":
            build_seq(f"ts_{cat}_v5", ns_path, cam, user_mat=mic)
        else:
            dup_path = f"{DST}/NS_{cat}_v5"
            if unreal.EditorAssetLibrary.does_asset_exist(dup_path):
                unreal.EditorAssetLibrary.delete_asset(dup_path)
            if not unreal.EditorAssetLibrary.duplicate_asset(ns_path, dup_path):
                unreal.log_warning(f"[tswap] {cat}: duplicate 失败")
                continue
            dup = unreal.EditorAssetLibrary.load_asset(dup_path)
            n = unreal.WorldFlexVFXBinderLibrary.swap_niagara_renderer_materials(dup, mic)
            unreal.EditorAssetLibrary.save_asset(dup_path)
            unreal.log(f"[tswap] {cat}: 换掉 {n} 个渲染器材质")
            build_seq(f"ts_{cat}_v5", dup_path, cam)
    unreal.log("[tswap] done")


if __name__ == "__main__":
    main()
