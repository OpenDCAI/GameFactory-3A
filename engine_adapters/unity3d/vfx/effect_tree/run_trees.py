# -*- coding: utf-8 -*-
"""Render effect trees with the Unity port of the UE executor (URP project in unity_project/).

    python run_trees.py --trees <tree .json files or folders> --out <output folder> --unity <Unity editor binary>
                        [--preset seed|holdout] [--data <folder that contains data/>] [--ids a,b | --ids-file f]

Exits with 1 when a tree has no video or fewer than 90 frames.

Presets as in the UE package: seed (seed trees and variants), holdout (adds the screen layer). The screen layer
is computed on the host (per-frame tables from ../executor_godot/godot_exec/screen.py) and handed to Unity as
<id>.stage.json. Output: <out>/<id>.mp4 (768x768, 30 fps, 90 frames) and <out>/report.json.
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
METHOD = "VFXGen.EditorTools.UeParityRenderer.RenderCli"


# Child processes (the engine, ffmpeg) run at below-normal priority so the desktop stays responsive; it does not change the output.
LOW = {"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {}

def screen_spec(tree):
    """Per-frame screen-layer tables for ParityStage, or None when the tree has no screen element."""
    sys.path.insert(0, os.path.join(HERE, "..", "executor_godot"))
    from godot_exec import screen as GS, screen_shader as SS
    from godot_exec.common import El
    rep = {"degradations": [], "ue_same_ignored": []}
    els = [El(k, e, rep, None, None, tree) for k, e in enumerate(tree.get("elements") or [])
           if e.get("kind") == "screen" or ((e.get("carriers") or [{}])[0] or {}).get("topology") == "screen"]
    if not els:
        return None, []
    L = GS.layer(els)
    tracks = {}
    for k, vals in list(L["S"].items()) + list(L["CG"].items()) + list(L["ST"].items()):
        if k == "Grade":
            continue
        dv = float(SS.DEFAULTS.get(k, 0.0))
        if any(abs(v - dv) > 1e-9 for v in vals):
            tracks[k] = [round(float(v), 6) for v in vals]
    notes = []
    if "Thermal" in tracks:
        notes.append("screen: thermal masks the character / props through UE custom depth; Unity maps by brightness only")
    if "Fringe" in tracks:
        notes.append("screen: chromatic aberration approximated by a radial R/B offset")
    pp = any(k in tracks for k in SS.PARAMS_PP)
    style = any(k in tracks for k in SS.PARAMS_ST)
    needs_depth = any(k in tracks for k in ("Outline", "Ink", "Sketch", "FocusAmt"))
    # The Unity screen shader has no defaults of its own: a parameter that is not set is 0. So for each pass that runs,
    # also send the parameters whose default is not 0 (for example the edge width of ink_wash, the centre of a radial blur).
    for group, on in ((SS.PARAMS_PP, pp), (SS.PARAMS_ST, style)):
        for k in group if on else ():
            dv = float(SS.DEFAULTS.get(k, 0.0))
            if k not in tracks and dv != 0.0:
                tracks[k] = [round(dv, 6)] * GS.N
    spec = {"version": 1, "screen": {
        "tracks": tracks, "bloom": [round(b, 6) for b in L["bloom"]] if any(L["bloom"]) else None,
        "punch": [round(p, 6) for p in L["punch"]] if any(L["punch"]) else None,
        "shakes": [[w0, w1, amp, freq, rot, min(0.05, (w1 - w0) / 30.0 / 3), min(0.1, (w1 - w0) / 30.0 / 2)]
                   for (w0, w1), amp, freq, rot in L["shakes"]],
        "pp": pp, "style": style, "needs_depth": needs_depth, "frame_lag": 0,
        "uv_top_is_one": 1, "depth_flip": 0, "debug": 0}}
    return spec, notes + rep["degradations"]


def encode(frames_dir, out_mp4):
    n = len([f for f in os.listdir(frames_dir) if f[:4].isdigit() and f.endswith(".png")]) if os.path.isdir(frames_dir) else 0
    if n:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "30", "-i", os.path.join(frames_dir, "%04d.png"),
                        "-c:v", "libx264", "-threads", "4", "-pix_fmt", "yuv420p", "-crf", "18", out_mp4], check=True, **LOW)
    return n


def tree_files(paths, ids):
    """--trees takes tree .json files or folders of them, as in the UE executor; --ids / --ids-file pick from them."""
    files = []
    for t in paths:
        if os.path.isdir(t):
            files += sorted(glob.glob(os.path.join(t, "*.json")))
        elif os.path.isfile(t) and t.endswith(".json"):
            files.append(t)
        else:
            sys.exit(f"--trees: {t} is neither a tree .json file nor a folder")
    if ids:
        stem = {os.path.basename(f)[:-5]: f for f in files}
        missing = [i for i in ids if i not in stem]
        if missing:
            sys.exit("ids not found under --trees: " + ", ".join(missing))
        files = [stem[i] for i in dict.fromkeys(ids)]
    if not files:
        sys.exit("no trees to render")
    return files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trees", required=True, nargs="+", help="tree .json files, or folders of them")
    ap.add_argument("--out", required=True)
    ap.add_argument("--unity", required=True, help="Unity / Tuanjie editor binary")
    ap.add_argument("--project", default=os.path.join(HERE, "unity_project"))
    ap.add_argument("--data", default=os.path.join(HERE, "..", "executor_ue"),
                    help="folder that contains data/ (kb, tex3b, assets); default: the UE executor package next to this one")
    ap.add_argument("--export", default=os.path.join(HERE, "export"), help="meshes and stage exported from the UE project")
    ap.add_argument("--preset", default="seed", choices=["seed", "holdout"])
    ap.add_argument("--ids", default="", help="comma-separated tree ids to pick from --trees")
    ap.add_argument("--ids-file", default="", help="file of tree ids (one per line) to pick from --trees")
    ap.add_argument("--chunk", type=int, default=30, help="trees per editor session")
    ap.add_argument("--keep-frames", action="store_true")
    a = ap.parse_args()

    data = os.path.abspath(a.data)
    if not os.path.isdir(os.path.join(data, "data", "kb")):
        sys.exit(f"{data} has no data/kb: pass --data <folder that contains data/>")
    os.environ["VFX_EDIT_ROOT"] = data            # the screen-layer module of ../executor_godot reads the same data
    ids = [x for x in a.ids.split(",") if x]
    if a.ids_file:
        ids += [x.strip() for x in open(a.ids_file, encoding="utf-8").read().replace(",", " ").split() if x.strip()]
    files = tree_files(a.trees, ids)
    groups = {}                                   # the editor takes one folder and a list of ids per session
    for f in files:
        groups.setdefault(os.path.dirname(os.path.abspath(f)), []).append(os.path.basename(f)[:-5])
    chunks = [(folder, tids[i:i + a.chunk]) for folder, tids in groups.items() for i in range(0, len(tids), a.chunk)]
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    work = os.path.join(out, "work")
    no_reports = os.path.join(work, "no_reports")
    os.makedirs(no_reports, exist_ok=True)
    report = {}
    for ci, (folder, part) in enumerate(chunks):
        sdir, fdir = os.path.join(work, "stage_%d" % ci), os.path.join(work, "frames")
        notes = {}
        for tid in part:
            tree = json.load(open(os.path.join(folder, tid + ".json"), encoding="utf-8"))
            if a.preset == "holdout":
                spec, nt = screen_spec(tree)
                notes[tid] = nt
                if spec is not None:
                    os.makedirs(sdir, exist_ok=True)
                    json.dump(spec, open(os.path.join(sdir, tid + ".stage.json"), "w", encoding="utf-8"), ensure_ascii=False)
            else:
                notes[tid] = ["%s: screen layer skipped, it runs with --preset holdout (as in UE)" % e.get("id")
                              for e in tree.get("elements") or [] if e.get("kind") == "screen"]
        args = ["-trees", folder, "-ids", ",".join(part), "-outDir", fdir, "-repo", data,
                "-export", os.path.abspath(a.export), "-res", "768", "-frames", "90", "-reports", no_reports]
        if os.path.isdir(sdir):
            args += ["-stageSpec", sdir]
        ulog = os.path.join(work, "unity_%d.log" % ci)
        t0 = time.time()
        p = subprocess.run([a.unity, "-batchmode", "-quit", "-projectPath", os.path.abspath(a.project),
                            "-executeMethod", METHOD, "-logFile", ulog] + args, capture_output=True, **LOW)
        print("[run] %d trees in %.0fs, editor exit %s (log %s)" % (len(part), time.time() - t0, p.returncode, ulog), flush=True)
        for tid in part:
            d = os.path.join(fdir, tid)
            mp = os.path.join(d, "meta.json")
            if not os.path.exists(mp):
                report[tid] = {"ok": False, "error": "no frames (see the editor log)"}
                print("[run] %s: FAILED" % tid, flush=True)
                continue
            meta = json.load(open(mp, encoding="utf-8"))
            n = encode(d, os.path.join(out, tid + ".mp4"))
            report[tid] = {"ok": n >= 90, "frames": n, "degraded": (meta.get("degraded") or []) + notes.get(tid, []),
                           "unity_warnings": meta.get("unity_warnings") or []}
            if not a.keep_frames:
                shutil.rmtree(d, ignore_errors=True)
            print("[run] %s: %d frames, %d notes, %d warnings" % (tid, n, len(report[tid]["degraded"]),
                                                                  len(report[tid]["unity_warnings"])), flush=True)
    json.dump(report, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    n_ok = sum(1 for r in report.values() if r.get("ok"))
    print("[run] %d trees, %d rendered, %d with notes -> %s" % (
        len(report), n_ok, sum(1 for r in report.values() if r.get("degraded")), out))
    sys.exit(0 if report and n_ok == len(report) else 1)      # 1 when a tree has no video or fewer than 90 frames


if __name__ == "__main__":
    main()
