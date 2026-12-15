# -*- coding: utf-8 -*-
"""Render driver: runs generated GDScript effects in the stage project with Godot's Movie Maker mode.

Each effect is one Godot process (a real 768x768 window is required, Movie Maker cannot run headless):
90 frames at 30 fps are written as PNG and encoded to mp4 with ffmpeg.

    from render import render_code
    res = render_code([{"code": "a.gd", "effect_id": "fire_001", "out_mp4": "x.mp4"}], work_dir)
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

# Load limits for child processes (the engine, ffmpeg); none of them changes the output:
#   RENDER_PRIORITY  below_normal (default) or idle (Windows)
#   RENDER_CPUS      run the children on the first N logical CPUs only (needs psutil); default: all
#   GODOT_MAX_FPS    cap Godot's real-time frame rate (the movie is still written at 30 fps); default: no cap
_PRIO = {"idle": "IDLE_PRIORITY_CLASS", "below_normal": "BELOW_NORMAL_PRIORITY_CLASS"}
LOW = {"creationflags": getattr(subprocess, _PRIO.get(os.environ.get("RENDER_PRIORITY", "below_normal"),
                                                       "BELOW_NORMAL_PRIORITY_CLASS"))} if os.name == "nt" else {}
RENDER_CPUS = int(os.environ.get("RENDER_CPUS", "0") or 0)
GODOT_MAX_FPS = int(os.environ.get("GODOT_MAX_FPS", "0") or 0)
# Godot needs a window to render into. It cannot take the focus (stage/project.godot: window/size/no_focus), opens
# in the bottom-right corner (Godot keeps a new window partly on screen) and the runner moves it off screen as soon as
# it starts (stage/runner.gd), so renders do not cover the desktop. GODOT_WINDOW=show keeps it on screen.
OFFSCREEN = [] if os.environ.get("GODOT_WINDOW", "") == "show" else ["--position", "32000,32000"]


def _run_limited(cmd, timeout=None, **kw):
    """subprocess.run with the priority above, and the CPU limit applied right after start."""
    p = subprocess.Popen(cmd, **kw, **LOW)
    if RENDER_CPUS > 0:
        try:
            import psutil
            psutil.Process(p.pid).cpu_affinity(list(range(min(RENDER_CPUS, os.cpu_count() or 1))))
        except Exception:
            pass
    try:
        return p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        raise
HERE = os.path.dirname(os.path.abspath(__file__))
GODOT = os.environ.get("GODOT_EXE", "godot")
STAGE = os.path.join(HERE, "stage")
LIBRARY = os.path.join(STAGE, "library")       # textures and meshes staged for the effects (filled at translate time)
FPS, N_FRAMES, RES = 30, 90, 768
TAG = "[vfx_godot]"


def prepare_library():
    for sub in ("textures", "meshes"):
        os.makedirs(os.path.join(LIBRARY, sub), exist_ok=True)
    f = os.path.join(LIBRARY, ".gdignore")
    if not os.path.exists(f):
        open(f, "w", encoding="utf-8").write("")
    return LIBRARY


def _uid(code, tag=""):
    return hashlib.sha1((code + tag + str(time.time_ns()) + str(threading.get_ident())).encode("utf-8")).hexdigest()[:12]


def _encode(frames_dir, out_mp4):
    pngs = sorted(f for f in os.listdir(frames_dir) if re.fullmatch(r"f\d{8}\.png", f)) if os.path.isdir(frames_dir) else []
    if not pngs:
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    _run_limited(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-start_number", "0",
                  "-i", os.path.join(frames_dir, "f%08d.png"), "-frames:v", str(len(pngs)),
                  "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-r", str(FPS), out_mp4])
    return len(pngs)


def is_black(mp4):
    """True when every sampled frame of the video is black (the stage alone is never black)."""
    try:
        raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-threads", "1", "-i", mp4, "-vf", "select=not(mod(n\\,15)),scale=16:16",
                              "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True, timeout=60).stdout
    except Exception:
        return False
    return len(raw) >= 256 and max(raw) <= 8


def _parse_log(text):
    errs = [m.group(1).strip() for m in re.finditer(r"\[vfx_godot\] ERR (.*)", text)]
    fail = re.search(r"\[vfx_godot\] FAIL \S+?: (.*)", text)
    done = re.search(r"\[vfx_godot\] RUN_DONE \S+ frames=(\d+) runtime_errors=(\d+) shader_errors=(\d+)", text)
    return {
        "build_ok": f"{TAG} BUILD_OK" in text,
        "fail": fail.group(1).strip() if fail else None,
        "runtime": [e for e in errs if e.startswith("run script")],
        "shader": [e for e in errs if " shader " in f" {e} "],
        "done": done.groups() if done else None,
    }


def _render_one(j, work, timeout, log, keep_frames):
    eid = j["effect_id"]
    code = open(j["code"], encoding="utf-8").read()
    jobs_dir = os.path.join(STAGE, "_jobs")
    os.makedirs(jobs_dir, exist_ok=True)
    script_name = f"j_{re.sub(r'[^A-Za-z0-9_]', '_', eid)[:40]}_{_uid(code, eid)}.gd"
    script_abs = os.path.join(jobs_dir, script_name)
    script_res = f"res://_jobs/{script_name}"
    with open(script_abs, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(code.replace("\r\n", "\n"))
    frames = os.path.join(work, "frames", eid)
    shutil.rmtree(frames, ignore_errors=True)
    os.makedirs(frames, exist_ok=True)
    jf = os.path.join(work, "jobs", f"{eid}.json")
    os.makedirs(os.path.dirname(jf), exist_ok=True)
    json.dump({"script": script_res, "effect_id": eid, "char": bool(j.get("char")), "post": bool(j.get("post")),
               "seed": int(j.get("seed", 12345))}, open(jf, "w", encoding="utf-8"), ensure_ascii=False)
    lg = os.path.join(work, "logs", f"{eid}.log")
    os.makedirs(os.path.dirname(lg), exist_ok=True)
    cmd = [GODOT, "--path", STAGE, "--write-movie", os.path.join(frames, "f.png").replace("\\", "/"),
           "--fixed-fps", str(FPS), "--quit-after", str(N_FRAMES), "--resolution", f"{RES}x{RES}",
           "--windowed", "--audio-driver", "Dummy"] + OFFSCREEN + (["--max-fps", str(GODOT_MAX_FPS)] if GODOT_MAX_FPS > 0 else []) \
        + ["--", f"--job={jf}"]
    t0 = time.time()
    with open(lg, "w", encoding="utf-8", errors="replace") as fh:
        try:
            _run_limited(cmd, timeout=timeout, stdout=fh, stderr=subprocess.STDOUT)
        except subprocess.TimeoutExpired:
            fh.write(f"\n[render] TIMEOUT {timeout}s\n")
    try:
        os.remove(script_abs)
    except OSError:
        pass
    for f in os.listdir(frames):
        if f.endswith(".wav"):
            os.remove(os.path.join(frames, f))
    text = open(lg, encoding="utf-8", errors="replace").read()
    P = _parse_log(text)
    out = j["out_mp4"]
    if os.path.exists(out):
        os.remove(out)
    if not P["build_ok"]:
        err = P["fail"] or ("no BUILD_OK from the runner: " + " / ".join(x for x in text.strip().splitlines()[-8:]))
        log(f"[render] {eid}: build FAIL {time.time() - t0:.0f}s")
        return {"ok": False, "stage": "compile", "error": err.replace(script_res, "effect.gd")[:2000], "log": lg}
    n = _encode(frames, out)
    if not keep_frames:
        shutil.rmtree(frames, ignore_errors=True)
    extra = {"log": lg, "runtime_errors": [e.replace(script_res, "effect.gd")[:300] for e in P["runtime"][:8]],
             "shader_errors": [e.replace(script_res, "effect.gd")[:300] for e in P["shader"][:8]]}
    log(f"[render] {eid}: {n}/{N_FRAMES} frames, {time.time() - t0:.0f}s"
        + (f", {len(P['runtime'])} runtime errors" if P["runtime"] else "")
        + (f", {len(P['shader'])} shader errors" if P["shader"] else ""))
    if n >= N_FRAMES:
        return {"ok": True, "stage": "render", "frames": n, "black": is_black(out), **extra}
    if os.path.exists(out):
        os.remove(out)
    return {"ok": False, "stage": "render", "frames": n, **extra, "error": f"only {n}/{N_FRAMES} frames (see {lg})"}


def render_code(jobs, work, log=print, parallel=1, timeout=600, keep_frames=False):
    """jobs: [{code, effect_id, out_mp4, char?, post?}] -> {effect_id: {ok, stage, error, frames, ...}}.
    stage="compile": the script failed to load or build(ctx) raised; stage="render": fewer than 90 frames."""
    work = os.path.abspath(work)
    os.makedirs(work, exist_ok=True)
    prepare_library()
    jobs = [dict(j, code=os.path.abspath(j["code"]), out_mp4=os.path.abspath(j["out_mp4"])) for j in jobs]
    res = {}

    def one(j):
        try:
            return j["effect_id"], _render_one(j, work, timeout, log, keep_frames)
        except Exception as e:  # noqa: BLE001
            return j["effect_id"], {"ok": False, "stage": "render", "error": f"driver error {type(e).__name__}: {e}"}

    if parallel <= 1:
        for j in jobs:
            k, v = one(j)
            res[k] = v
    else:
        with ThreadPoolExecutor(max_workers=parallel) as ex:
            for k, v in ex.map(one, jobs):
                res[k] = v
    return res
