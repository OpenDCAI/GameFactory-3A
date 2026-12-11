# Real2Sim tool reference

Run commands from the repository root. Install dependencies using the
[extension README](../../../../extensions/real2sim/README.md#installation).
All tools below live in `extensions/real2sim/pipeline/`.

## Prepare a workspace

```bash
python extensions/real2sim/pipeline/run.py prepare \
  --video /path/to/reference.mp4 --output /path/to/new-task \
  --method depth-assisted --frames 5
```

`prepare()` creates task metadata, reference frames and the browser runtime.
The agent writes `scene/scene.js` and its assets after inspecting the video.

## Predict spatial evidence

Run prediction on a Linux CUDA host. Use a single idle GPU UUID for all
prediction jobs, sequentially:

```bash
python extensions/real2sim/pipeline/predict.py \
  --backend da3 --video /path/to/reference.mp4 \
  --checkpoint /path/to/DA3-checkpoint \
  --source-root /path/to/Depth-Anything-3 \
  --output /path/to/depth-evidence --gpu-uuid GPU-UUID --frames 8

python extensions/real2sim/pipeline/predict.py \
  --backend vggt --video /path/to/reference.mp4 \
  --output /path/to/multiview-evidence --gpu-uuid GPU-UUID --frames 8 \
  --cache-dir /path/to/model-cache
```

Both adapters write `geometry.npz`, `camera-evidence.json`, and sampled source
images. Intrinsics refer to the processed images. Extrinsics use the OpenCV
world-to-camera convention. Reused evidence should match the source video hash.

VGGT downloads:

- [Source archive](https://github.com/facebookresearch/vggt/archive/a288dd0f14786c93483e45524328726ab7b1b4ce.zip)
- [VGGT-1B checkpoint](https://huggingface.co/facebook/VGGT-1B/resolve/main/model.pt)

The default cache is `~/.cache/gamefactory/real2sim`. To use existing files,
provide `--source-root /path/to/vggt --checkpoint /path/to/model.pt`.
The source and checkpoint remain subject to their upstream licenses.

Convert existing predictions or point clouds with the geometry tools:

```bash
python extensions/real2sim/pipeline/depth_mesh.py \
  --geometry /path/to/depth-evidence --output /path/to/surface --index 0

python extensions/real2sim/pipeline/geometry.py depth-cloud \
  --geometry /path/to/depth-evidence --output /path/to/cloud \
  --indices 0,1,2 --masks-dir /path/to/keep-masks

python extensions/real2sim/pipeline/geometry.py cloud-mesh \
  --source /path/to/cloud/cloud.ply \
  --provenance /path/to/cloud/provenance.json \
  --output /path/to/mesh --radii 0.02,0.04
```

Choose surface sampling, masks and meshing radii from the current input's
resolution, scale and point spacing. Masks are grayscale PNGs named
`000000.png`, `000001.png`, etc., aligned to processed prediction pixels;
positive pixels are retained. Point-cloud meshing consumes oriented surface
points. Gaussian splats require a surface export before this step.

## Author and render

The workspace contains source evidence and a browser runtime. Author
`scene/scene.js` with this interface:

```javascript
import * as THREE from './vendor/three.module.js';

export function createScene() {
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera();
  function update(t) { /* Set the complete scene state at time t. */ }
  function configureRenderer(renderer) { /* Configure lighting output and shadows. */ }
  return { scene, camera, update, configureRenderer };
}
```

The agent adds geometry, materials, lights and animation. `createScene()` may be
asynchronous and may also return `prepareRender(renderer)` for asset loading.
`update(t)` uses absolute seconds and supports repeated or out-of-order seeks.
Serve the `scene/` directory with a local HTTP server to play it in a browser.

```bash
python extensions/real2sim/pipeline/run.py snapshot --run /path/to/new-task --label scene01
python extensions/real2sim/pipeline/run.py preview --run /path/to/new-task \
  --label preview01 --times 0,1,2

# After the agent inspects and refines the scene:
python extensions/real2sim/pipeline/run.py preview --run /path/to/new-task \
  --label final --times 0,1,2 --video
python extensions/real2sim/pipeline/run.py finalize --run /path/to/new-task --capture final
python extensions/real2sim/pipeline/run.py encode --run /path/to/new-task --capture final
python extensions/real2sim/pipeline/run.py compare --run /path/to/new-task \
  --video /path/to/new-task/final.mp4 --output /path/to/new-task/comparison.mp4
```

Choose capture times within the actual video duration. Each capture and snapshot
uses a new label. Capture runs Chromium with software rendering, records scene
file hashes and runtime state, and checks repeated seeks. `finalize` confirms
that the current scene matches its capture; visual correspondence is reviewed
against the source separately. `encode` writes `<task>/final.mp4` from the full
captured sequence. `CHROMIUM_EXECUTABLE` can select an existing Chromium binary;
`NODE` can select a Node.js executable.

`compare` encodes a synchronized, labelled source/result video using the task's
frame rate and dimensions, with the source on the left and the result on the right.

External assets can be registered with `register-asset --source FILE --role
geometry|material|foreground|motion --provenance JSON`. Provenance includes
`producer`, `license`, `coordinate_system`, and `scale`, with an optional
`source_sha256`. Register companion buffers and textures along with their model.

## Workspace layout

```text
task/
  AGENT_TASK.md          Agent task entry
  task.json             Video metadata, source hash and sampled evidence
  reference/            Reference frames
  assets.json           External asset provenance
  scene/                Editable Three.js scene and assets
  versions/             Scene snapshots
  captures/             Captured images and runtime records
  final.mp4             Encoded result
```

Keep source videos, checkpoints and generated artifacts outside the tracked
extension. Deliver final videos and synchronized comparisons; keep diagnostic
images and logs in the task workspace. After encoding and verifying the result,
remove bulk intermediate frame sequences while retaining scene sources,
provenance, runtime records and representative images.
