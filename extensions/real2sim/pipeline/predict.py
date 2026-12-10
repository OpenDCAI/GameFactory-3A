"""Extract video depth and camera evidence with DA3 or VGGT on one GPU."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import zipfile

VGGT_REVISION = "a288dd0f14786c93483e45524328726ab7b1b4ce"
VGGT_SOURCE_URL = f"https://github.com/facebookresearch/vggt/archive/{VGGT_REVISION}.zip"
VGGT_CHECKPOINT_URL = "https://huggingface.co/facebook/VGGT-1B/resolve/main/model.pt"


def download(url, target):
    """Download once into the local cache; publish only a completed file."""
    target = Path(target)
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    print(f"Downloading {url} -> {target}", flush=True)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "GameFactory-Real2Sim"})
        with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as stream:
            import shutil
            shutil.copyfileobj(response, stream, length=1024 * 1024)
            expected = response.headers.get("Content-Length")
        if partial.stat().st_size == 0 or (expected and partial.stat().st_size != int(expected)):
            raise IOError("Incomplete download")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def resolve_vggt(cache, source_root=None, checkpoint=None):
    cache = Path(cache).expanduser().resolve()
    cache.mkdir(parents=True, exist_ok=True)
    import fcntl
    with (cache / "vggt-download.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        source = Path(source_root).expanduser().resolve(strict=True) if source_root else cache / f"vggt-{VGGT_REVISION}"
        if not source_root and not (source / "vggt/models/vggt.py").is_file():
            archive = download(VGGT_SOURCE_URL, cache / f"vggt-{VGGT_REVISION}.zip")
            with zipfile.ZipFile(archive) as package:
                for member in package.infolist():
                    destination = (cache / member.filename).resolve()
                    if not destination.is_relative_to(source) or (member.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("Unexpected path in VGGT source archive")
                package.extractall(cache)
            archive.unlink()
        weights = (Path(checkpoint).expanduser().resolve(strict=True) if checkpoint
                   else download(VGGT_CHECKPOINT_URL, cache / "VGGT-1B/model.pt"))
    return source, weights


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("da3", "vggt"), required=True)
    parser.add_argument("--video", required=True)
    parser.add_argument("--checkpoint", help="Local checkpoint; VGGT downloads its official weights when omitted")
    parser.add_argument("--source-root", help="Installed backend source checkout")
    parser.add_argument("--cache-dir", default="~/.cache/gamefactory/real2sim", help="Source and checkpoint download cache")
    parser.add_argument("--output", required=True)
    parser.add_argument("--gpu-uuid", required=True)
    parser.add_argument("--frames", type=int, default=8)
    parser.add_argument("--resolution", type=int, default=504)
    args = parser.parse_args()
    if not args.gpu_uuid.startswith("GPU-") or "," in args.gpu_uuid:
        raise ValueError("Provide exactly one physical GPU UUID")
    if args.frames < 1 or args.resolution < 14:
        raise ValueError("frames and resolution must be positive")
    output = Path(args.output).resolve()
    if output.exists():
        raise FileExistsError(output)
    if args.backend == "vggt":
        source_root, checkpoint = resolve_vggt(args.cache_dir, args.source_root, args.checkpoint)
        args.source_root = str(source_root)
    else:
        if not args.checkpoint:
            parser.error("--checkpoint is required for DA3")
        checkpoint = Path(args.checkpoint).expanduser().resolve(strict=True)
    # Set isolation before importing a CUDA runtime. Concurrent jobs use one lock.
    import fcntl

    lock_path = (
        Path(os.environ.get("TMPDIR", "/tmp")) / f"real2sim-{args.gpu_uuid}.lock"
    )
    with lock_path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        status = subprocess.check_output(
            [
                "nvidia-smi",
                "-i",
                args.gpu_uuid,
                "--query-gpu=memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
        ).strip()
        memory, utilization = [int(x.strip()) for x in status.split(",")]
        if memory > 1024 or utilization > 5:
            raise RuntimeError(
                "Selected GPU is busy; choose an idle device before starting inference"
            )
        os.environ["CUDA_VISIBLE_DEVICES"] = args.gpu_uuid
        os.environ["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
        if args.source_root:
            sys.path.insert(0, str(Path(args.source_root).resolve(strict=True)))
        import cv2
        import numpy as np
        import torch
        from PIL import Image

        if torch.cuda.device_count() != 1:
            raise RuntimeError("Single GPU isolation failed")
        video = Path(args.video).resolve(strict=True)
        cap = cv2.VideoCapture(str(video))
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if fps <= 0 or count <= 0:
            cap.release()
            raise ValueError("Cannot read video metadata")
        indices = np.unique(
            np.linspace(0, count - 1, min(args.frames, count)).round().astype(int)
        )
        output.mkdir(parents=True)
        samples = output / "samples"
        samples.mkdir()
        images, paths = [], []
        try:
            for index in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(index))
                ok, frame = cap.read()
                if not ok:
                    raise RuntimeError(f"Cannot decode frame {index}")
                image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                path = samples / f"{int(index):06d}.png"
                image.save(path)
                images.append(image)
                paths.append(str(path))
        finally:
            cap.release()
        start = time.monotonic()
        if args.backend == "da3":
            from depth_anything_3.api import DepthAnything3

            model = DepthAnything3.from_pretrained(str(checkpoint)).to("cuda:0").eval()
            with torch.inference_mode():
                prediction = model.inference(
                    paths, process_res=args.resolution, infer_gs=False
                )
            arrays = {
                k: getattr(prediction, k)
                for k in (
                    "depth",
                    "conf",
                    "intrinsics",
                    "extrinsics",
                    "processed_images",
                )
                if getattr(prediction, k, None) is not None
            }
            metric = bool(prediction.is_metric)
        else:
            from vggt.models.vggt import VGGT
            from vggt.utils.pose_enc import pose_encoding_to_extri_intri

            width = max(14, round(args.resolution / 14) * 14)
            prepared = []
            for image in images:
                height = max(14, round(image.height * width / image.width / 14) * 14)
                prepared.append(
                    np.asarray(image.resize((width, height)), dtype=np.float32) / 255
                )
            tensor = (
                torch.from_numpy(np.stack(prepared)).permute(0, 3, 1, 2).to("cuda:0")
            )
            model = VGGT()
            model.load_state_dict(
                torch.load(checkpoint, map_location="cpu", weights_only=True)
            )
            model = model.to("cuda:0").eval()
            dtype = (
                torch.bfloat16
                if torch.cuda.get_device_capability(0)[0] >= 8
                else torch.float16
            )
            with torch.inference_mode(), torch.autocast("cuda", dtype=dtype):
                prediction = model(tensor)
            extrinsics, intrinsics = pose_encoding_to_extri_intri(
                prediction["pose_enc"], tensor.shape[-2:]
            )
            arrays = {
                "depth": prediction["depth"][0, ..., 0].float().cpu().numpy(),
                "conf": prediction["depth_conf"][0].float().cpu().numpy(),
                "intrinsics": intrinsics[0].float().cpu().numpy(),
                "extrinsics": extrinsics[0].float().cpu().numpy(),
                "processed_images": (np.stack(prepared) * 255).astype(np.uint8),
            }
            metric = False
        if arrays["conf"].ndim == 4 and arrays["conf"].shape[-1] == 1:
            arrays["conf"] = arrays["conf"][..., 0]
        if arrays["conf"].shape != arrays["depth"].shape:
            raise ValueError("Depth and confidence dimensions must agree")
        torch.cuda.synchronize()
        np.savez_compressed(output / "geometry.npz", **arrays)
        source_revision = None
        if args.source_root:
            revision = subprocess.run(
                ["git", "-C", args.source_root, "rev-parse", "HEAD"],
                text=True,
                capture_output=True,
            )
            if revision.returncode == 0:
                source_revision = revision.stdout.strip()
        report = {
            "source_sha256": hashlib.sha256(video.read_bytes()).hexdigest(),
            "backend": args.backend,
            "checkpoint": str(checkpoint),
            "source_revision": source_revision,
            "gpu_uuid": args.gpu_uuid,
            "visible_gpus": torch.cuda.device_count(),
            "seconds": time.monotonic() - start,
            "metric": metric,
            "frame_indices": indices.tolist(),
            "times_sec": (indices / fps).tolist(),
            "source_sizes": [list(im.size) for im in images],
            "camera_convention": "OpenCV world-to-camera extrinsics; intrinsics in processed-image pixels",
            "geometry_sha256": hashlib.sha256(
                (output / "geometry.npz").read_bytes()
            ).hexdigest(),
        }
        (output / "camera-evidence.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
