"""Prepare video evidence and render agent-authored Three.js scenes."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess

EXTENSION = Path(__file__).resolve().parents[1]
METHODS = ("procedural", "depth-assisted", "multiview-assisted")


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def write_json(path, value):
    Path(path).write_text(
        json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def label(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value):
        raise ValueError(
            "Use an alphanumeric label with optional underscores or hyphens"
        )
    return value


def execute(args):
    env = os.environ.copy()
    env["CUDA_VISIBLE_DEVICES"] = ""
    subprocess.run([str(x) for x in args], env=env, check=True)


def prepare(video, output, method, frames=5):
    video = Path(video).resolve(strict=True)
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    if frames < 1:
        raise ValueError("frames must be positive")
    probe = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_frames",
            "-show_entries",
            "stream=width,height,avg_frame_rate,nb_read_frames",
            "-of",
            "json",
            str(video),
        ],
        text=True,
    )
    stream = json.loads(probe)["streams"][0]
    numerator, denominator = map(int, stream["avg_frame_rate"].split("/"))
    fps = numerator / denominator
    count = int(stream["nb_read_frames"])
    if not math.isfinite(fps) or fps <= 0 or count <= 0:
        raise ValueError("Video must have a positive frame count and frame rate")
    scene = output / "scene"
    reference = output / "reference"
    three = EXTENSION / "node_modules/three/build/three.module.js"
    if not three.is_file():
        raise FileNotFoundError(
            "Install extension Node dependencies before preparing a task"
        )
    scene.mkdir(parents=True)
    reference.mkdir()
    (scene / "vendor").mkdir()
    shutil.copy2(three, scene / "vendor/three.module.js")
    core = three.with_name("three.core.js")
    if core.is_file():
        shutil.copy2(core, scene / "vendor/three.core.js")
    for name in ("index.html", "main.js"):
        shutil.copy2(EXTENSION / "pipeline" / name, scene / name)
    profile = {
        "width": int(stream["width"]),
        "height": int(stream["height"]),
        "fps": fps,
        "frame_count": count,
        "duration_sec": count / fps,
    }
    write_json(scene / "profile.json", profile)
    n = min(frames, count)
    indices = sorted({round(i * (count - 1) / max(n - 1, 1)) for i in range(n)})
    evidence = []
    for index in indices:
        target = reference / f"frame-{index:06d}.png"
        execute(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                video,
                "-vf",
                f"select=eq(n\\,{index})",
                "-frames:v",
                "1",
                target,
            ]
        )
        evidence.append(
            {
                "frame": index,
                "time_sec": index / fps,
                "path": target.relative_to(output).as_posix(),
                "sha256": digest(target),
            }
        )
    task = {
        "schema": "real2sim.task.v1",
        "method": method,
        "source_video": str(video),
        "source_sha256": digest(video),
        "profile": profile,
        "frames": evidence,
    }
    write_json(output / "task.json", task)
    write_json(output / "assets.json", {"assets": []})
    (output / "AGENT_TASK.md").write_text(
        f"Read {EXTENSION.parents[1] / 'agent_skills/extensions/real2sim/SKILL.md'} and task.json.\n"
        "Inspect the source video and frames. Author scene/scene.js and supporting assets.\n"
        "Use the selected method, render, inspect and refine the editable scene.\n",
        encoding="utf-8",
    )
    return task


def task_root(path):
    root = Path(path).resolve(strict=True)
    if read_json(root / "task.json").get("schema") != "real2sim.task.v1":
        raise ValueError("Not a real2sim task directory")
    return root


def snapshot(root, name):
    destination = root / "versions" / label(name)
    shutil.copytree(root / "scene", destination)
    return {"snapshot": str(destination)}


def preview(root, name, times, video=False):
    destination = root / "captures" / label(name)
    execute(
        [
            os.environ.get("NODE", "node"),
            EXTENSION / "pipeline/render.cjs",
            "--run",
            root,
            "--output",
            destination,
            "--times",
            times,
        ]
        + (["--video"] if video else [])
    )
    return {
        "capture": str(destination),
        "runtime": read_json(destination / "runtime.json"),
    }


def finalize(root, name):
    capture = root / "captures" / label(name)
    runtime = read_json(capture / "runtime.json")
    changed = [
        p
        for p, h in runtime["files"].items()
        if not (root / "scene" / p).is_file() or digest(root / "scene" / p) != h
    ]
    current = {
        p.relative_to(root / "scene").as_posix()
        for p in (root / "scene").rglob("*")
        if p.is_file()
    }
    added = sorted(current - set(runtime["files"]))
    result = {
        "runtime_ok": runtime["ok"],
        "changed_files": changed,
        "added_files": added,
        "ready": runtime["ok"] and not changed and not added,
    }
    write_json(root / f"finalize-{name}.json", result)
    return result


def encode(root, name):
    if not finalize(root, name)["ready"]:
        raise ValueError("Capture must pass runtime checks and match the current scene")
    profile = read_json(root / "task.json")["profile"]
    frames = root / "captures" / label(name) / "video-frames"
    expected = {f"{i:06d}.png" for i in range(profile["frame_count"])}
    if {p.name for p in frames.glob("*.png")} != expected:
        raise ValueError("Capture the complete video sequence before encoding")
    target = root / f"{name}.mp4"
    execute(
        [
            "ffmpeg",
            "-v",
            "error",
            "-n",
            "-framerate",
            str(profile["fps"]),
            "-i",
            frames / "%06d.png",
            "-c:v",
            "libx264",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            target,
        ]
    )
    return {"video": str(target), "sha256": digest(target)}


def register_asset(root, source, role, provenance):
    source = Path(source).resolve(strict=True)
    meta = read_json(provenance)
    for field in ("producer", "license", "coordinate_system", "scale"):
        if field not in meta:
            raise ValueError(f"Asset provenance requires {field}")
    task = read_json(root / "task.json")
    if meta.get("source_sha256") and meta["source_sha256"] != task["source_sha256"]:
        raise ValueError("Asset source hash differs from the task video")
    destination = root / "scene/assets" / source.name
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(exist_ok=True)
    shutil.copy2(source, destination)
    manifest = read_json(root / "assets.json")
    item = {
        "path": destination.relative_to(root / "scene").as_posix(),
        "role": role,
        "sha256": digest(destination),
        "provenance": meta,
    }
    manifest["assets"].append(item)
    write_json(root / "assets.json", manifest)
    return item


def compare(root, video, output):
    task = read_json(root / "task.json")
    profile = task["profile"]
    source = Path(task["source_video"]).resolve(strict=True)
    if digest(source) != task["source_sha256"]:
        raise ValueError("Reference video changed since task preparation")
    video = Path(video).resolve(strict=True)
    target = Path(output).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    size = f"{profile['width']}:{profile['height']}"
    common = (
        f"setpts=PTS-STARTPTS,fps={profile['fps']},scale={size},setsar=1,"
        f"trim=duration={profile['duration_sec']}"
    )
    graph = (
        f"[0:v]{common},drawtext=text=SOURCE:x=12:y=12:fontsize=22:"
        "fontcolor=white:box=1:boxcolor=black@0.6[left];"
        f"[1:v]{common},drawtext=text=RESULT:x=12:y=12:fontsize=22:"
        "fontcolor=white:box=1:boxcolor=black@0.6[right];"
        "[left][right]hstack=inputs=2:shortest=1[out]"
    )
    execute(
        [
            "ffmpeg",
            "-v",
            "error",
            "-n",
            "-i",
            source,
            "-i",
            video,
            "-filter_complex",
            graph,
            "-map",
            "[out]",
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            target,
        ]
    )
    return {"comparison": str(target), "sha256": digest(target)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("prepare")
    p.add_argument("--video", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--method", choices=METHODS, default="procedural")
    p.add_argument("--frames", type=int, default=5)
    for name in (
        "status",
        "snapshot",
        "preview",
        "finalize",
        "encode",
        "compare",
        "register-asset",
    ):
        p = commands.add_parser(name)
        p.add_argument("--run", required=True)
        if name in ("snapshot", "preview"):
            p.add_argument("--label", required=True)
        if name == "preview":
            p.add_argument("--times", required=True)
            p.add_argument("--video", action="store_true")
        if name in ("finalize", "encode"):
            p.add_argument("--capture", required=True)
        if name == "compare":
            p.add_argument("--video", required=True)
            p.add_argument("--output", required=True)
        if name == "register-asset":
            p.add_argument("--source", required=True)
            p.add_argument(
                "--role",
                choices=("geometry", "material", "foreground", "motion"),
                required=True,
            )
            p.add_argument("--provenance", required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        result = prepare(args.video, args.output, args.method, args.frames)
    else:
        root = task_root(args.run)
        if args.command == "status":
            result = {
                "task": read_json(root / "task.json"),
                "scene_exists": (root / "scene/scene.js").is_file(),
                "captures": sorted(p.name for p in (root / "captures").glob("*")),
            }
        elif args.command == "snapshot":
            result = snapshot(root, args.label)
        elif args.command == "preview":
            result = preview(root, args.label, args.times, args.video)
        elif args.command == "finalize":
            result = finalize(root, args.capture)
        elif args.command == "encode":
            result = encode(root, args.capture)
        elif args.command == "compare":
            result = compare(root, args.video, args.output)
        else:
            result = register_asset(root, args.source, args.role, args.provenance)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
