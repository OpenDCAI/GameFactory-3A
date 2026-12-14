# -*- coding: utf-8 -*-
"""build_sequence.py —— 程序化生成渲染用 Level Sequence(规格书附录 A3.2,路径 A)。

每个渲染任务一个 Level Sequence:SkeletalMeshActor 播目标动画 + CineCamera
按 params["camera"] 摆机位,序列长度 = 动画长度,30fps。
被 render_batch.py import 调用;不直接运行。

UE 5.7 Python API 在 Sequencer 这块版本间变动较大,本文件是按官方文档写的
初版,首次联调如遇 API 名不符,按报错逐个替换即可(卡壳超过半天退路径 B:
编辑器手配模板 Sequence + MRQ 预设,命令行逐个渲,见规格书附录 A3.1)。
"""

import math

try:
    import unreal
except ImportError:
    raise SystemExit("本脚本必须在 Unreal 编辑器的 Python 环境中运行。")

SEQ_DIR = "/Game/VFXGenEngine/Sequences"
FPS = 30

# 机位预设:名字 → 相对角色正面的方位角(度)。距离/高度来自 params["camera"]
CAMERA_AZIMUTH = {"front": 0.0, "side45": 45.0, "side90": 90.0}
LOOK_AT_CHEST_CM = 120.0  # 对准胸口高度(UE 单位 cm)


def _load_anim(anim_path):
    anim = unreal.EditorAssetLibrary.load_asset(anim_path)
    if anim is None:
        raise RuntimeError(f"动画载入失败: {anim_path}")
    return anim


def _anim_skeletal_mesh(anim, params):
    """角色 mesh 解析:params['mesh'] 显式指定 → Skeleton preview mesh →
    按 actor 名搜 /Game/Paragon<actor> 下的 SkeletalMesh(裸名优先,皮肤变体兜底
    ——Kwang 只有 KwangAlbino 等变体且 Skeleton 未设 preview mesh,实测)。"""
    explicit = params.get("mesh")
    if explicit:
        mesh = unreal.EditorAssetLibrary.load_asset(explicit)
        if mesh is None:
            raise RuntimeError(f"params['mesh'] 载入失败: {explicit}")
        return mesh
    skeleton = anim.get_editor_property("skeleton")
    mesh = skeleton.get_preview_mesh() if hasattr(skeleton, "get_preview_mesh") else None
    if mesh is not None:
        return mesh

    actor = params.get("actor", "")
    root = f"/Game/Paragon{actor}"
    ar = unreal.AssetRegistryHelpers.get_asset_registry()
    try:
        ar.scan_paths_synchronous([root], force_rescan=False)
        ar.wait_for_completion()
    except Exception:
        pass
    sk = []
    for ad in ar.get_assets_by_path(root, recursive=True):
        try:
            if str(ad.asset_class_path.asset_name) == "SkeletalMesh":
                sk.append(ad)
        except Exception:
            continue
    for match in (lambda n: n.lower() == actor.lower(),
                  lambda n: n.lower().startswith(actor.lower())):
        for ad in sk:
            if match(str(ad.asset_name)):
                return ad.get_asset()
    raise RuntimeError(
        f"骨架 {skeleton.get_name()} 无 preview mesh 且 {root} 下搜不到 {actor} 的 "
        "SkeletalMesh;在 params 里显式给 'mesh' 字段。")


def _camera_transform(camera_params):
    """params['camera'] → (location, rotation)。角色默认站世界原点、面朝 +X。"""
    az = math.radians(CAMERA_AZIMUTH[camera_params["preset"]])
    dist_cm = camera_params["distance"] * 100.0
    x = dist_cm * math.cos(az)
    y = dist_cm * math.sin(az)
    z = camera_params["height"] * 100.0
    location = unreal.Vector(x, y, z)
    look = unreal.Vector(0.0, 0.0, LOOK_AT_CHEST_CM) - location
    rotation = look.rotator() if hasattr(look, "rotator") else \
        unreal.MathLibrary.find_look_at_rotation(location, unreal.Vector(0, 0, LOOK_AT_CHEST_CM))
    return location, rotation


def build_sequence(params, camera=None, view_suffix=""):
    """params(sampler 产出)→ 新建 LevelSequence 资产,返回其路径。

    绑定用 spawnable(角色与相机都由 Sequence 拥有),不污染当前关卡。
    多机位:camera 显式传入 + view_suffix 区分(seq_<clip>_c0/_c1);
    不传则兼容单机位 params["camera"]。
    """
    clip_id = params["clip_id"] + view_suffix
    if camera is None:
        camera = params.get("camera") or params["cameras"][0]
    anim = _load_anim(params["animation"])
    n_frames = int(params["num_frames"])

    asset_tools = unreal.AssetToolsHelpers.get_asset_tools()
    seq_path = f"{SEQ_DIR}/seq_{clip_id}"
    if unreal.EditorAssetLibrary.does_asset_exist(seq_path):
        unreal.EditorAssetLibrary.delete_asset(seq_path)
    seq = asset_tools.create_asset(
        f"seq_{clip_id}", SEQ_DIR, unreal.LevelSequence, unreal.LevelSequenceFactoryNew())

    seq.set_display_rate(unreal.FrameRate(FPS, 1))
    seq.set_playback_start(0)
    seq.set_playback_end(n_frames)

    # --- 角色 spawnable + 动画轨 ---
    mesh = _anim_skeletal_mesh(anim, params)
    mesh_actor = unreal.EditorLevelLibrary.spawn_actor_from_class(
        unreal.SkeletalMeshActor, unreal.Vector(0, 0, 0))
    mesh_actor.skeletal_mesh_component.set_skeletal_mesh(mesh)
    char_binding = seq.add_spawnable_from_instance(mesh_actor)
    mesh_actor.destroy_actor()

    anim_track = char_binding.add_track(unreal.MovieSceneSkeletalAnimationTrack)
    anim_section = anim_track.add_section()
    anim_section.set_range(0, n_frames)
    anim_section.params.animation = anim

    # --- 相机 spawnable + camera cut ---
    loc, rot = _camera_transform(camera)
    cam_actor = unreal.EditorLevelLibrary.spawn_actor_from_class(
        unreal.CineCameraActor, loc, rot)
    # 输出是 512² 方图:默认 16:9 底片会被裁掉水平视野,挥剑出画(M4a 抽查)。
    # 底片改方形 + 24mm 广角,视野拓宽约一档
    cine = cam_actor.get_cine_camera_component()
    filmback = cine.get_editor_property("filmback")
    filmback.set_editor_property("sensor_width", 24.0)
    filmback.set_editor_property("sensor_height", 24.0)
    cine.set_editor_property("filmback", filmback)
    cine.set_editor_property("current_focal_length", 24.0)
    cam_binding = seq.add_spawnable_from_instance(cam_actor)
    cam_actor.destroy_actor()

    cut_track = seq.add_track(unreal.MovieSceneCameraCutTrack)
    cut_section = cut_track.add_section()
    cut_section.set_range(0, n_frames)
    binding_id = unreal.MovieSceneObjectBindingID()
    binding_id.set_editor_property("guid", cam_binding.get_id())
    cut_section.set_editor_property("camera_binding_id", binding_id)

    unreal.EditorAssetLibrary.save_asset(seq_path)
    unreal.log(f"[build_sequence] {seq_path}: {n_frames}f @ {FPS}fps, "
               f"cam={camera['preset']}")
    return seq_path
