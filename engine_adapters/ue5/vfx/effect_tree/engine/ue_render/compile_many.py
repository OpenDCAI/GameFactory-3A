# -*- coding: utf-8 -*-
# 一个编辑器会话编译 N 棵树(VFX_TREES 分号分隔);MRQ_QUEUE=1 时末尾建连渲队列。
# One editor session compiles N effect trees; with MRQ_QUEUE=1 it then queues their sequences for one render launch.
#   VFX_TREES_FILE  text file, one tree path per line (or VFX_TREES: paths joined by ';')
#   VFX_REPO        package root (default: two levels above this file)
#   VFX_REPORT_DIR  folder for the <id>.report.json files
#   VFX_MRQ_OUT     frame output root of the queued render (default: <project>/Saved/VFXPreviewBatch)
#   DEL_MASTERS     1 or tree: delete the master materials first so that they are rebuilt
#   VFX_EXECUTOR    executor script run for each tree (default: engine/ue_render/tree_compile_b.py)
# Feature flags (VFX_EXEC_V2, VFX_SCREEN, ...) are read from the environment by the executor.
import os, runpy, traceback
import unreal
REPO = (os.environ.get("VFX_REPO") or os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))).replace(os.sep, "/")
EXECUTOR = os.environ.get("VFX_EXECUTOR") or REPO + "/engine/ue_render/tree_compile_b.py"
if os.environ.get("DEL_MASTERS") in ("1", "tree"):
    _dm = ("/Game/VFXGenEngine/TreeB/Materials/M_VFX_Tree_additive", "/Game/VFXGenEngine/TreeB/Materials/M_VFX_Tree_alpha",
           "/Game/VFXGenEngine/TreeB/Materials/M_VFX_Tree_lit") if os.environ.get("DEL_MASTERS") == "tree" else \
          ("/Game/VFXGenEngine/TreeB/Materials/M_VFX_Tree_additive", "/Game/VFXGenEngine/TreeB/Materials/M_VFX_Tree_alpha",
           "/Game/VFXGenEngine/TreeB/Materials/M_VFX_Tree_lit", "/Game/VFXGenEngine/TreeB/Materials/M_VFX_Points")
    for p in _dm:
        if unreal.EditorAssetLibrary.does_asset_exist(p):
            unreal.EditorAssetLibrary.delete_asset(p); unreal.log(f"[del] {p}")
def tree_list():
    """VFX_TREES_FILE(每行一个路径)优先;Windows 环境变量上限 32767 字符,几百棵的绝对路径塞不进 VFX_TREES。"""
    f = os.environ.get("VFX_TREES_FILE")
    if f and os.path.isfile(f):
        return [x.strip() for x in open(f, encoding="utf-8-sig") if x.strip()]
    return [x for x in os.environ.get("VFX_TREES", "").split(";") if x]


for t in tree_list():
    os.environ["VFX_TREE"] = t
    try:
        runpy.run_path(EXECUTOR, run_name="__main__")
        unreal.log(f"[compile_many] OK {t}")
    except SystemExit:
        pass
    except Exception:
        unreal.log_error(f"[compile_many] FAIL {t}:\n" + traceback.format_exc())
if os.environ.get("MRQ_QUEUE") == "1":                 # 同一会话里把这批序列排进一个 MRQ 队列(一次启动连渲)
    try:
        runpy.run_path(REPO + "/engine/ue_render/build_mrq_queue.py", run_name="__main__")
    except Exception:
        unreal.log_error("[compile_many] MRQ queue build failed: " + " | ".join(traceback.format_exc().strip().splitlines()[-3:]))   # 单行,Select-String 过滤才抓得到异常本身
unreal.log("[compile_many] ALL_DONE")
