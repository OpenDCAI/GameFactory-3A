# Real2Sim

Build editable Three.js scenes from reference videos with a coding agent.
Real2Sim provides video evidence, depth and camera prediction adapters, geometry
utilities, scene capture, and video encoding. The agent authors the scene,
camera, materials, lighting, characters, animation, and effects, using the
reference video and selected spatial evidence.

## Construction methods

| Method | Input | Scene construction |
|---|---|---|
| `procedural` | Reference video | Author geometry, appearance, camera and motion directly from video observations and measurements. |
| `depth-assisted` | Reference video and depth/intrinsic predictions | Use depth for spatial measurements, support surfaces, proportions and occlusion; author or refine the final scene. |
| `multiview-assisted` | Reference video and multiview geometry/camera predictions | Combine spatial evidence across views, select useful geometry, and construct an editable scene with independent materials and animation. |

Depth and multiview predictions guide construction. The agent can retain useful
surfaces, replace regions, or author the entire final mesh from the measurements.
Record how each input informed the result in the task's asset provenance.

## Installation

Requirements: Python 3.10+, Node.js 22+, FFmpeg and ffprobe on `PATH`.
Run the following commands from the repository root:

```bash
python -m venv extensions/real2sim/.venv
source extensions/real2sim/.venv/bin/activate
pip install -r extensions/real2sim/requirements.txt
npm install --prefix extensions/real2sim
cd extensions/real2sim
npx playwright install chromium
cd ../..
```

For prediction, install the selected backend's Python dependencies, including
PyTorch and OpenCV, following [Depth Anything 3](https://github.com/ByteDance-Seed/Depth-Anything-3)
or [VGGT](https://github.com/facebookresearch/vggt). Install DA3 and provide its
checkpoint path. For VGGT, the prediction command downloads the official source
and checkpoint automatically on first use and reuses the local cache afterward.
Model weights are stored outside the tracked extension.

## Start a task

Prepare video evidence and an editable workspace:

```bash
python extensions/real2sim/pipeline/run.py prepare \
  --video /path/to/reference.mp4 \
  --output /path/to/new-task \
  --method depth-assisted --frames 5
```

Give your coding agent the following task, replacing the paths and method:

> Read `extensions/real2sim/SKILL.md` and `/path/to/new-task/AGENT_TASK.md`.
> Recreate the reference video as an editable Three.js scene using the
> `depth-assisted` method. Inspect the video and sample more frames as needed.
> Measure spatial and temporal relationships, author the scene and supporting
> assets, render and inspect the result, then refine it. Deliver the editable
> scene, a complete video and a synchronized source/result comparison.

Configure the agent's model, reasoning settings, credentials and tools in its
client. The extension commands run local tools; the coding agent controls the
construction process. An agent with file, shell and image tools can use the
extension directly, including through SSH on a remote host.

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

Read [SKILL.md](SKILL.md) for the agent workflow and the supporting references
for [spatial construction](references/spatial-construction.md),
[appearance](references/appearance.md), and [characters and motion](references/characters-motion.md).
