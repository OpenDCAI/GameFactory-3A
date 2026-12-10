"""CPU geometry adapters for existing artifacts, never reconstruction-model calls."""

import hashlib, json
from pathlib import Path
import numpy as np


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fresh(output):
    p = Path(output)
    if p.exists():
        raise FileExistsError("fresh output required")
    return p


def depth_cloud(
    geometry,
    output,
    indices,
    stride=4,
    voxel=0.0,
    masks_dir=None,
    unmasked_diagnostic=False,
):
    import open3d as o3d
    from PIL import Image

    geometry = Path(geometry)
    out = fresh(output)
    if stride < 1 or voxel < 0 or not indices or len(set(indices)) != len(indices):
        raise ValueError("invalid sampling")
    if len(indices) > 1 and not masks_dir and not unmasked_diagnostic:
        raise ValueError(
            "multi-view dynamic/sky masks required, or explicit unmasked diagnostic"
        )
    meta = json.loads((geometry / "camera-evidence.json").read_text())
    parts = []
    with np.load(geometry / "geometry.npz", allow_pickle=False) as data:
        for i in indices:
            d = data["depth"][i]
            K = data["intrinsics"][i]
            E = data["extrinsics"][i]
            if (
                not np.isfinite(K).all()
                or not np.isfinite(E).all()
                or abs(np.linalg.det(K)) < 1e-12
            ):
                raise ValueError("invalid camera")
            keep = np.isfinite(d) & (d > 0)
            if masks_dir:
                mask = (
                    np.asarray(
                        Image.open(Path(masks_dir) / f"{i:06d}.png").convert("L")
                    )
                    > 0
                )
                if mask.shape != d.shape:
                    raise ValueError("mask/depth dimensions differ")
                keep &= mask
            ys, xs = np.mgrid[0 : d.shape[0] : stride, 0 : d.shape[1] : stride]
            uv = np.stack([xs, ys, np.ones_like(xs)], axis=-1)
            z = d[::stride, ::stride]
            valid = keep[::stride, ::stride]
            points = (uv @ np.linalg.inv(K).T * z[..., None])[valid]
            if len(points) < 16:
                raise ValueError("too few valid points")
            cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points))
            cloud.estimate_normals(
                o3d.geometry.KDTreeSearchParamKNN(knn=min(30, len(points) - 1))
            )
            cloud.orient_normals_towards_camera_location(np.zeros(3))
            world_to_cam = np.eye(4)
            world_to_cam[:3, :4] = E[:3, :4]
            cam_to_world = np.linalg.inv(world_to_cam)
            cloud.transform(cam_to_world)
            parts.append(cloud)
    cloud = o3d.geometry.PointCloud()
    for p in parts:
        cloud += p
    if voxel > 0:
        cloud = cloud.voxel_down_sample(voxel)
    cloud.remove_non_finite_points()
    cloud.normalize_normals()
    out.mkdir(parents=True)
    o3d.io.write_point_cloud(str(out / "cloud.ply"), cloud)
    result = {
        "producer": "CPU backprojection of cached depth/K and inverse world-to-camera extrinsics",
        "source_sha256": meta["source_sha256"],
        "depth_sha256": sha(geometry / "geometry.npz"),
        "representation": "point_cloud",
        "coordinate_system": "predicted world coordinates, OpenCV basis; NOT Three.js camera-local mesh",
        "scale": "upstream relative scale",
        "license": "verify upstream source/model license",
        "indices": indices,
        "points": len(cloud.points),
        "voxel": voxel,
        "mask_directory": str(masks_dir) if masks_dir else None,
        "unmasked_diagnostic": unmasked_diagnostic,
        "limitations": [
            "aggregation, not optimized multi-view reconstruction",
            "camera/depth drift not corrected",
            "normal estimates may fail near discontinuities",
            "dynamic/reflective regions invalid unless masked",
            "no independent material or hidden surfaces",
        ],
    }
    (out / "provenance.json").write_text(json.dumps(result, indent=2))
    return result


def cloud_mesh(source, output, provenance, radii):
    import open3d as o3d

    source = Path(source)
    out = fresh(output)
    meta = json.loads(Path(provenance).read_text())
    if meta.get("representation") != "point_cloud":
        raise ValueError("only explicit point clouds, not Gaussian splats")
    if not radii or any(not np.isfinite(r) or r <= 0 for r in radii):
        raise ValueError("positive physical-unit ball radii required")
    # A Gaussian PLY is not an oriented surface cloud, even if the filename is .ply.
    with source.open("rb") as f:
        header = f.read(16384).split(b"end_header")[0]
    if any(x in header for x in [b"f_dc_0", b"scale_0", b"rot_0", b"opacity"]):
        raise ValueError(
            "Gaussian splat attributes detected; use validated surface export first"
        )
    cloud = o3d.io.read_point_cloud(str(source))
    if len(cloud.points) < 3 or not cloud.has_normals():
        raise ValueError("oriented normals required; cannot infer surface silently")
    points = np.asarray(cloud.points)
    normals = np.asarray(cloud.normals)
    if (
        not np.isfinite(points).all()
        or not np.isfinite(normals).all()
        or np.any(np.linalg.norm(normals, axis=1) < 1e-8)
    ):
        raise ValueError("invalid cloud coordinates/normals")
    cloud.normalize_normals()
    mesh = o3d.geometry.TriangleMesh.create_from_point_cloud_ball_pivoting(
        cloud, o3d.utility.DoubleVector(sorted(radii))
    )
    mesh.remove_degenerate_triangles()
    mesh.remove_duplicated_triangles()
    mesh.remove_unreferenced_vertices()
    if not len(mesh.triangles):
        raise ValueError("no mesh faces at these radii")
    import trimesh

    result_mesh = trimesh.Trimesh(
        vertices=np.asarray(mesh.vertices),
        faces=np.asarray(mesh.triangles),
        process=False,
    )
    out.mkdir(parents=True)
    result_mesh.export(out / "geometry.glb")
    result = {
        **meta,
        "producer": "Open3D ball pivoting on existing oriented cloud",
        "input_cloud_sha256": sha(source),
        "representation": "triangle_mesh",
        "radii": radii,
        "vertices": len(result_mesh.vertices),
        "triangles": len(result_mesh.faces),
        "appearance": "none",
        "limitations": meta.get("limitations", [])
        + [
            "not a full 3DGS/VGGT/WorldPlay pipeline",
            "BPA may leave holes or bridge surfaces; inspect neutral/side views",
            "no automatic hidden-surface completion or material",
        ],
    }
    (out / "provenance.json").write_text(json.dumps(result, indent=2))
    return result
