# -*- coding: utf-8 -*-
"""build_mrq_queue.py —— 把一批已编译树的序列放进一个 MoviePipelineQueue 资产,一次 UE 启动连渲。

现在每棵树单独起一次 UE 跑 MRQ,渲染段 26.5 s/棵里大头是启动。改成:
  编译会话末尾跑本脚本(环境变量 VFX_TREES 同 compile_many)→ /Game/VFXGenEngine/Preview/Q_Batch,
  每个 job = ChoreoStage 地图 + seq_tb_<id>_c0 + MRQ_Preview768 的副本(输出目录按序列名分文件夹);
  然后一次:UnrealEditor-Cmd <proj> /Game/VFXGenEngine/Maps/ChoreoStage -game -MoviePipelineConfig=/Game/VFXGenEngine/Preview/Q_Batch ...
  每个文件夹再 ffmpeg 成 mp4。
输出目录:<工程>/Saved/VFXPreviewBatch/<序列名>/<帧号>.png
"""
import json
import os

import unreal

MAP = "/Game/VFXGenEngine/Maps/ChoreoStage"
PRESET = "/Game/VFXGenEngine/Preview/MRQ_Preview768"
QDIR, QNAME = "/Game/VFXGenEngine/Preview", "Q_Batch"
OUT_ROOT = (os.environ.get("VFX_MRQ_OUT") or os.path.join(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()), "VFXPreviewBatch")).replace(os.sep, "/")


def main():
    f = os.environ.get("VFX_TREES_FILE")
    trees = ([x.strip() for x in open(f, encoding="utf-8-sig") if x.strip()] if f and os.path.isfile(f)
             else [x for x in os.environ.get("VFX_TREES", "").split(";") if x])
    ids = [json.load(open(t, encoding="utf-8"))["effect_id"] for t in trees]
    qpath = f"{QDIR}/{QNAME}"
    # 复用已有队列资产并清空,不删了重建(delete+create 后 create 可能返回空)
    queue = unreal.EditorAssetLibrary.load_asset(qpath) if unreal.EditorAssetLibrary.does_asset_exist(qpath) else None
    if isinstance(queue, unreal.MoviePipelineQueue):
        queue.delete_all_jobs()
    else:
        queue = unreal.AssetToolsHelpers.get_asset_tools().create_asset(QNAME, QDIR, unreal.MoviePipelineQueue, None)
    if queue is None:
        unreal.log_error(f"[mrq_queue] FAIL 队列资产拿不到 {qpath}")
        return
    preset = unreal.EditorAssetLibrary.load_asset(PRESET)
    n = 0
    for eid in ids:
        seq = f"/Game/VFXGenEngine/Sequences/seq_tb_{eid}_c0"
        if not unreal.EditorAssetLibrary.does_asset_exist(seq):
            unreal.log_warning(f"[mrq_queue] 缺序列 {seq},跳过")
            continue
        job = queue.allocate_new_job(unreal.MoviePipelineExecutorJob)
        job.job_name = f"tb_{eid}"
        job.map = unreal.SoftObjectPath(MAP)
        job.sequence = unreal.SoftObjectPath(seq)
        job.set_configuration(preset)
        cfg = job.get_configuration()
        out = cfg.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting)
        out.output_directory = unreal.DirectoryPath(f"{OUT_ROOT}/tb_{eid}")
        out.file_name_format = "{frame_number}"
        n += 1
    unreal.EditorAssetLibrary.save_asset(qpath)
    unreal.log(f"[mrq_queue] OK {n} jobs -> {qpath}")


main()
