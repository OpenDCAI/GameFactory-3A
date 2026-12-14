"""CPU-only numeric visible-surface geometry from existing depth/K; no image texture."""

import argparse, json, hashlib, sys
from pathlib import Path


def convert(geometry, output, index=0, mask=None):
    import numpy as np, trimesh
    from depth_surface import depth_to_mesh

    geometry = Path(geometry)
    output = Path(output)
    if output.exists():
        raise FileExistsError("fresh mesh output required")
    with np.load(geometry / "geometry.npz", allow_pickle=False) as data:
        depth = data["depth"][index].copy()
        K = data["intrinsics"][index].copy()
    if mask:
        from PIL import Image

        m = np.asarray(Image.open(mask).convert("L")) > 0
        if m.shape != depth.shape:
            raise ValueError(
                "mask must match processed depth size; positive pixels retained"
            )
        depth[~m] = np.nan
    if not np.isfinite(K).all() or abs(np.linalg.det(K)) < 1e-12:
        raise ValueError("invalid K")
    vertices, faces, uv = depth_to_mesh(depth, K)
    if not len(faces):
        raise ValueError("no valid faces")
    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    mesh.remove_unreferenced_vertices()
    output.mkdir(parents=True)
    mesh.export(output / "geometry.glb")
    meta = (
        json.loads((geometry / "camera-evidence.json").read_text())
        if (geometry / "camera-evidence.json").exists()
        else {}
    )
    provenance = {
        "producer": "numeric depth_to_mesh on existing depth/K",
        "source_sha256": meta.get("source_sha256"),
        "depth_sha256": hashlib.sha256(
            (geometry / "geometry.npz").read_bytes()
        ).hexdigest(),
        "license": "source geometry/model license must be verified for this task",
        "coordinate_system": "source camera frame: +X right, +Y up, -Z forward; OpenCV y/z sign flipped",
        "scale": "relative unless upstream independently validates metric scale",
        "representation": "triangle_mesh",
        "appearance": "none; untextured geometry",
        "frame_index": index,
        "mask": str(mask) if mask else None,
        "vertices": len(mesh.vertices),
        "faces": len(mesh.faces),
        "limitations": [
            "single visible surface only",
            "no multi-frame fusion or hidden-surface completion",
            "no albedo/texture inference",
            "no automatic moving-object or reflection mask",
        ],
    }
    (output / "provenance.json").write_text(json.dumps(provenance, indent=2))
    return provenance


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--geometry", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--index", type=int, default=0)
    p.add_argument("--mask")
    a = p.parse_args()
    print(json.dumps(convert(a.geometry, a.output, a.index, a.mask), indent=2))
