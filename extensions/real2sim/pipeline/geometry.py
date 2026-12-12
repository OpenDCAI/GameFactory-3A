"""No-model CLI adapters for cached multi-view geometry and external point clouds."""

import argparse, json, sys
from pathlib import Path

from geometry_adapters import depth_cloud, cloud_mesh

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    a = s.add_parser("depth-cloud")
    a.add_argument("--geometry", required=True)
    a.add_argument("--output", required=True)
    a.add_argument("--indices", required=True)
    a.add_argument("--stride", type=int, default=4)
    a.add_argument("--voxel", type=float, default=0)
    a.add_argument("--masks-dir")
    a.add_argument("--unmasked-diagnostic", action="store_true")
    a = s.add_parser("cloud-mesh")
    a.add_argument("--source", required=True)
    a.add_argument("--output", required=True)
    a.add_argument("--provenance", required=True)
    a.add_argument("--radii", required=True)
    a = p.parse_args()
    if a.cmd == "depth-cloud":
        r = depth_cloud(
            a.geometry,
            a.output,
            [int(x) for x in a.indices.split(",")],
            a.stride,
            a.voxel,
            a.masks_dir,
            a.unmasked_diagnostic,
        )
    else:
        r = cloud_mesh(
            a.source, a.output, a.provenance, [float(x) for x in a.radii.split(",")]
        )
    print(json.dumps(r, ensure_ascii=False, indent=2))
