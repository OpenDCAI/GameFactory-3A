# -*- coding: utf-8 -*-
"""Compile effect trees in the Unreal project of this package and render them to video.

    python run_trees.py --ue "<UE_5.7>/Engine/Binaries/Win64/UnrealEditor-Cmd.exe" --trees <folder or .json files> --out <folder>
                        [--preset seed|holdout|extended] [--project <.uproject>] [--chunk 48] [--no-render] [--keep-frames]

Output in <out>: reports/<id>.report.json (what each tree field did), videos/<id>.mp4 (768 x 768, 30 fps, 3 s),
logs/, summary.json. The exit code is 1 if a tree failed to compile, reported a degraded element, or has no video.

Presets (the first two are the flags the dataset videos were rendered with):
    seed      VFX_EXEC_V2                 seed trees and variants
    holdout   VFX_EXEC_V2 + VFX_SCREEN    held-out trees (adds the screen layer: shake, flash, colour grading)
    extended  holdout + VFX_CARD_ENV_END, VFX_PARTICLE_LOOK, VFX_NIAGARA, VFX_AGENT_EXT, VFX_AGENT_EXT2..4, VFX_ASSET_SLOT
              trees that use the extended features (engine/ue_render_agent, see AUTHORING.md). Before compiling, the
              draw: and gen: code in the trees is run on this machine (needs numpy and Pillow; only run trees you trust);
              after rendering, hit_stop / slow_mo are applied to the frames. Prepared trees go to <out>/prepared.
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
PRESETS = {"seed": {"VFX_EXEC_V2": "1"}, "holdout": {"VFX_EXEC_V2": "1", "VFX_SCREEN": "1"},
           "extended": {"VFX_EXEC_V2": "1", "VFX_SCREEN": "1", "VFX_CARD_ENV_END": "1", "VFX_PARTICLE_LOOK": "1",
                        "VFX_NIAGARA": "1", "VFX_AGENT_EXT": "1", "VFX_AGENT_EXT2": "1", "VFX_AGENT_EXT3": "1",
                        "VFX_AGENT_EXT4": "1", "VFX_ASSET_SLOT": "1"}}
AGENT_DIR = os.path.join(HERE, "engine", "ue_render_agent")
# Variables the executor reads. They are cleared first so that a preset always means the same thing.
CLEAR = ["VFX_TREES", "VFX_TREE", "DEL_MASTERS", "MRQ_QUEUE", "VFX_EXEC_V2", "VFX_SCREEN", "VFX_CARD_ENV_END",
         "VFX_PARTICLE_LOOK", "VFX_NIAGARA", "VFX_NIAGARA_SMOKE", "VFX_NIAGARA_GALLERY", "VFX_NIAGARA_GALLERY_WARMUP",
         "VFX_NIAGARA_SHAPE", "VFX_NIAGARA_SCALE", "VFX_FRESNEL_MASK", "VFX_CONFORM", "VFX_CARD_MELT",
         "VFX_CARD_SHADE_ALL", "VFX_ALPHA_CARD_LIFT", "VFX_TEX_BANK", "VFX_TEX_BANK_LICENSE", "VFX_EXECUTOR",
         "VFX_AGENT_EXT", "VFX_AGENT_EXT2", "VFX_AGENT_EXT3", "VFX_AGENT_EXT4", "VFX_AGENT_EXT5", "VFX_ASSET_SLOT"]
FRAMES = 90


def fwd(p):
    return os.path.abspath(p).replace("\\", "/")


def tree_files(args):
    out = []
    for t in args:
        out += sorted(glob.glob(os.path.join(t, "*.json"))) if os.path.isdir(t) else [t]
    return [fwd(t) for t in out]


def prepare_trees(trees, out, tot):
    """extended preset: run the draw: / gen: code of each tree and write the prepared copy to <out>/prepared."""
    sys.path.insert(0, AGENT_DIR)
    import agent_draw
    import agent_gen
    os.makedirs(os.path.join(out, "prepared"), exist_ok=True)
    done = []
    for t in trees:
        tree = json.load(open(t, encoding="utf-8"))
        eid = tree["effect_id"]
        work = os.path.join(out, "prepared", eid)
        tree, n1, e1 = agent_draw.prepare(tree, work)
        tree, n2, e2 = agent_gen.prepare(tree, work)
        if e1 + e2:
            tot["prepare_errors"][eid] = e1 + e2
        p = os.path.join(out, "prepared", eid + ".json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(tree, fh, ensure_ascii=False, indent=1)
        done.append(fwd(p))
    return done


def editor_running():
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq UnrealEditor*"], capture_output=True)
    return b"UnrealEditor" in r.stdout


def run_chunk(k, trees, a, env, tot):
    ids = [json.load(open(t, encoding="utf-8"))["effect_id"] for t in trees]
    listfile = os.path.join(a.out, "logs", "trees_%02d.txt" % k)
    with open(listfile, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(trees) + "\n")
    env = dict(env, VFX_TREES_FILE=fwd(listfile))
    project = fwd(a.project)
    queue = os.path.join(os.path.dirname(project), "Content", "VFXGenEngine", "Preview", "Q_Batch.uasset")
    limit = 90 * len(trees) + 2400
    t0 = time.time()
    log = os.path.join(a.out, "logs", "compile_%02d.log" % k)
    with open(log, "wb") as fh:
        try:
            subprocess.run([a.ue, project, "-ExecutePythonScript=" + fwd(os.path.join(HERE, "engine", "ue_render", "compile_many.py")),
                            "-unattended", "-nosplash", "-nosound", "-stdout", "-FullStdOutLogOutput"],
                           stdout=fh, stderr=subprocess.STDOUT, env=env, timeout=limit)
        except subprocess.TimeoutExpired:
            tot["timeouts"] += 1
    for line in open(log, encoding="utf-8", errors="replace"):
        if "[compile_many] OK" in line:
            tot["compiled"] += 1
        elif "[compile_many] FAIL" in line:
            tot["failed"].append(line.strip().split("FAIL", 1)[1].strip()[:200])
    if a.no_render:
        return
    if not (os.path.isfile(queue) and os.path.getmtime(queue) > t0):
        tot["notes"].append("chunk %d: the render queue was not written, nothing rendered (see %s)" % (k, log))
        return
    try:
        subprocess.run([a.ue, project, "/Game/VFXGenEngine/Maps/ChoreoStage", "-game",
                        "-MoviePipelineConfig=/Game/VFXGenEngine/Preview/Q_Batch", "-windowed", "-resx=768", "-resy=768",
                        "-unattended", "-nosplash", "-nosound"], env=env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=limit)
    except subprocess.TimeoutExpired:
        tot["timeouts"] += 1
    for i in ids:
        fd = os.path.join(a.out, "frames", "tb_" + i)
        if a.preset == "extended" and len(glob.glob(os.path.join(fd, "*.png"))) >= FRAMES:   # hit_stop / slow_mo
            subprocess.run([sys.executable, os.path.join(AGENT_DIR, "hold_frames.py"), fd,
                            os.path.join(a.out, "reports", i + ".report.json"), "--frames", str(FRAMES)],
                           stdout=subprocess.DEVNULL)
        pngs = sorted(glob.glob(os.path.join(fd, "*.png")))
        mp4 = os.path.join(a.out, "videos", i + ".mp4")
        if len(pngs) >= FRAMES:
            stem = os.path.basename(pngs[0])[:-4]
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "30", "-start_number", str(int(stem)),
                            "-i", os.path.join(fd, "%0" + str(len(stem)) + "d.png"), "-frames:v", str(FRAMES),
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", mp4])
        if os.path.isfile(mp4):
            tot["videos"] += 1
            if not a.keep_frames:
                shutil.rmtree(fd, ignore_errors=True)
        else:
            tot["no_video"].append(i)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ue", required=True, help="path of UnrealEditor-Cmd.exe (Unreal Engine 5.7)")
    ap.add_argument("--trees", required=True, nargs="+", help="tree .json files, or folders of them")
    ap.add_argument("--out", required=True, help="output folder")
    ap.add_argument("--preset", default="seed", choices=sorted(PRESETS))
    ap.add_argument("--project", default=os.path.join(HERE, "ue_project", "EffectTreeUE.uproject"))
    ap.add_argument("--chunk", type=int, default=48, help="trees per editor session")
    ap.add_argument("--no-render", action="store_true", help="compile only: reports, no video")
    ap.add_argument("--keep-frames", action="store_true", help="keep the rendered png frames")
    a = ap.parse_args()
    a.out = os.path.abspath(a.out)
    trees = tree_files(a.trees)
    if not trees:
        raise SystemExit("no tree files found")
    for need in (a.ue, a.project):
        if not os.path.isfile(need):
            raise SystemExit("not found: " + need)
    examples = os.path.join(os.path.dirname(os.path.abspath(a.project)), "Content", "NiagaraExamples")
    if not os.path.isdir(examples):
        raise SystemExit("Content/NiagaraExamples is missing in the project: add Epic's Niagara Examples Pack first (see README)")
    if not a.no_render and shutil.which("ffmpeg") is None:
        raise SystemExit("ffmpeg is not on PATH (needed to encode the frames; use --no-render to compile only)")
    if editor_running():
        raise SystemExit("an Unreal Editor process is running; close it first (one editor at a time on a project)")
    for sub in ("logs", "reports", "videos"):
        os.makedirs(os.path.join(a.out, sub), exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in CLEAR}
    env.update(PRESETS[a.preset])
    env.update({"VFX_REPO": fwd(HERE), "VFX_REPORT_DIR": fwd(os.path.join(a.out, "reports")),
                "VFX_MRQ_OUT": fwd(os.path.join(a.out, "frames"))})
    if not a.no_render:
        env["MRQ_QUEUE"] = "1"
    tot = {"trees": len(trees), "preset": a.preset, "compiled": 0, "failed": [], "videos": 0, "no_video": [],
           "degraded": {}, "timeouts": 0, "notes": []}
    if a.preset == "extended":
        env["VFX_EXECUTOR"] = fwd(os.path.join(AGENT_DIR, "tree_compile_agent.py"))
        tot["prepare_errors"] = {}
        trees = prepare_trees(trees, a.out, tot)
    step = max(1, a.chunk)
    for k in range(0, len(trees), step):
        run_chunk(k // step, trees[k:k + step], a, env, tot)
        print("chunk %d: %d compiled, %d videos so far" % (k // step, tot["compiled"], tot["videos"]), flush=True)
    for r in sorted(glob.glob(os.path.join(a.out, "reports", "*.report.json"))):
        d = json.load(open(r, encoding="utf-8"))
        if d.get("degraded"):
            tot["degraded"][d.get("effect_id") or os.path.basename(r)] = d["degraded"]
    with open(os.path.join(a.out, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(tot, fh, ensure_ascii=False, indent=1)
    print("%d trees: %d compiled, %d failed, %d with degraded elements, %d videos%s"
          % (len(trees), tot["compiled"], len(tot["failed"]), len(tot["degraded"]), tot["videos"],
             "" if a.no_render else ", %d without video" % len(tot["no_video"])))
    if tot.get("prepare_errors"):
        print("%d trees had draw: / gen: code that failed (see summary.json)" % len(tot["prepare_errors"]))
    ok = tot["compiled"] == len(trees) and not tot["failed"] and not tot["degraded"] and (a.no_render or not tot["no_video"]) \
        and not tot.get("prepare_errors")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
