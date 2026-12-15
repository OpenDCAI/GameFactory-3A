# -*- coding: utf-8 -*-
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
if os.environ.get("MRQ_QUEUE") == "1":
    try:
        runpy.run_path(REPO + "/engine/ue_render/build_mrq_queue.py", run_name="__main__")
    except Exception:
        unreal.log_error("[compile_many] MRQ queue build failed: " + " | ".join(traceback.format_exc().strip().splitlines()[-3:]))
unreal.log("[compile_many] ALL_DONE")
