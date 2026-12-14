# Real2Sim tools

Commands below run from the repository root. Install dependencies using the
[extension README](../../../../extensions/real2sim/README.md#dependencies).
Entry points live in `extensions/real2sim/pipeline/`; append `--help` for options.

| Entry point | Function | Purpose |
|---|---|---|
| `run.py prepare` | `prepare()` | Create video metadata, source frames and an editable workspace. |
| `run.py status`, `snapshot` | `main()`, `snapshot()` | Inspect a task or preserve a scene revision. |
| `predict.py --backend da3` / `vggt` | `main()`, `resolve_vggt()` | Produce spatial evidence; cache VGGT downloads. |
| `depth_mesh.py` | `convert()`, `depth_to_mesh()` | Backproject depth into an untextured visible-surface mesh. |
| `geometry.py depth-cloud`, `cloud-mesh` | `depth_cloud()`, `cloud_mesh()` | Aggregate masked views or mesh oriented surface points. |
| `run.py register-asset` | `register_asset()` | Copy assets and record provenance. |
| `run.py preview`, `finalize` | `preview()`, `finalize()` | Capture actual frames and check runtime/file consistency. |
| `run.py encode`, `compare` | `encode()`, `compare()` | Encode the full result and labelled source/result video. |

## Prepare, author and render

```bash
python extensions/real2sim/pipeline/run.py prepare --video /path/reference.mp4 --output /path/task --method depth-assisted --frames 5
# Agent inspects task.json and reference/, then writes scene/scene.js and assets.
python extensions/real2sim/pipeline/run.py snapshot --run /path/task --label scene01
python extensions/real2sim/pipeline/run.py preview --run /path/task --label preview01 --times 0,1,2
# After inspecting and refining, capture the full sequence and encode:
python extensions/real2sim/pipeline/run.py preview --run /path/task --label final --times 0,1,2 --video
python extensions/real2sim/pipeline/run.py finalize --run /path/task --capture final
python extensions/real2sim/pipeline/run.py encode --run /path/task --capture final
python extensions/real2sim/pipeline/run.py compare --run /path/task --video /path/task/final.mp4 --output /path/task/comparison.mp4
```

Choose times within the actual video duration and use a new label per capture.
`preview --video` captures all frames with Chromium software rendering;
`finalize` checks current scene files against the capture. Set
`CHROMIUM_EXECUTABLE` or `NODE` to select an existing binary.

## Spatial evidence

Use a Linux CUDA host with one idle GPU UUID. Run prediction jobs sequentially:

```bash
python extensions/real2sim/pipeline/predict.py --backend da3 --video /path/reference.mp4 --checkpoint /path/DA3-checkpoint --source-root /path/Depth-Anything-3 --output /path/depth --gpu-uuid GPU-UUID
python extensions/real2sim/pipeline/predict.py --backend vggt --video /path/reference.mp4 --output /path/multiview --gpu-uuid GPU-UUID --cache-dir /path/model-cache
```

Both produce `geometry.npz`, `camera-evidence.json` and sampled source images.
Intrinsics refer to processed pixels; extrinsics are OpenCV world-to-camera.
VGGT downloads its [source archive](https://github.com/facebookresearch/vggt/archive/a288dd0f14786c93483e45524328726ab7b1b4ce.zip)
and [checkpoint](https://huggingface.co/facebook/VGGT-1B/resolve/main/model.pt)
to `~/.cache/gamefactory/real2sim` by default. Supply `--source-root` and
`--checkpoint` to reuse local files; follow upstream licenses.

```bash
python extensions/real2sim/pipeline/depth_mesh.py --geometry /path/depth --output /path/surface --index 0
python extensions/real2sim/pipeline/geometry.py depth-cloud --geometry /path/depth --output /path/cloud --indices 0,1,2 --masks-dir /path/keep-masks
python extensions/real2sim/pipeline/geometry.py cloud-mesh --source /path/cloud/cloud.ply --provenance /path/cloud/provenance.json --output /path/mesh --radii 0.02,0.04
```

Choose meshing radii from the current point spacing and scale. Keep-masks are
grayscale `000000.png`, `000001.png`, etc., aligned to processed depth; positive
pixels remain. Cloud meshing needs oriented surface points; Gaussian splats need
a surface export first. See [spatial construction](spatial-construction.md).

Register external files with `run.py register-asset --run /path/task --source FILE
--role geometry|material|foreground|motion --provenance JSON`. Provenance includes
`producer`, `license`, `coordinate_system`, `scale` and optional `source_sha256`.
Register companion textures/buffers too. Tasks store sources in `scene/`, asset
records in `assets.json`, revisions in `versions/`, captures in `captures/`, and
encoded output as `<capture>.mp4`.
