---
name: real2sim
description: Reconstruct editable Three.js scenes from reference videos with procedural, depth-assisted or multiview-assisted construction, rendering and source comparison.
---

# Real2Sim

Use this skill to turn a reference video into an editable scene and a rendered
reconstruction. The agent owns the scene construction; tools provide video
evidence, optional spatial predictions and rendering. Installation is documented
in the [extension README](../../../extensions/real2sim/README.md).
Commands and `<REPO_PATH>/...` paths refer to the repository checkout root.

## Choose the construction method

| Method | Input and use | Output engine |
|---|---|---|
| `procedural` | Measure the video and author geometry, camera, appearance and motion. | Three.js |
| `depth-assisted` | Analyze depth and camera evidence to constrain layout, proportions, support and occlusion; author or refine the scene. | Three.js |
| `multiview-assisted` | Inspect cross-view geometry and cameras, select useful measurements or surfaces, and construct a coherent scene. | Three.js |

Follow the method requested by the task. Depth and multiview predictions are
supporting evidence: retain useful surfaces, replace regions or rebuild all final
geometry from their measurements. Record how predictions informed the result and
distinguish retained geometry, authored geometry and inferred completion.

## Workflow

1. Prepare a new workspace with `run.py prepare`. Read its `AGENT_TASK.md` and
   `task.json`; inspect the video and sampled images, adding frames as needed.
   Identify shots, camera motion, static structure, foreground identities,
   actions and effects from this input. Separate observations, measurements,
   predictions and assumptions.
2. For assisted construction, generate spatial evidence with `predict.py` or
   inspect a source-hash-matched cache. Check image preprocessing, intrinsics,
   extrinsics, confidence and cross-view alignment. Use numeric geometry tools
   where useful; read [spatial construction](references/spatial-construction.md).
3. Author `scene/scene.js` and supporting assets. Establish major surfaces and
   the full camera trajectory, then compose objects, independent materials,
   lighting, characters and temporal behavior. Read
   [appearance](references/appearance.md) and, for animated subjects,
   [characters and motion](references/characters-motion.md) as needed.
4. Snapshot meaningful revisions, render actual images, inspect them against
   source frames at matched times and refine the scene. Check silhouettes,
   apparent scale, occlusion, support/contact and action timing. Rebuild gaps or
   stretched surfaces rather than reducing the requested camera motion.
5. Capture the complete sequence, finalize file consistency, encode the result
   and create a synchronized source/result comparison. Inspect decoded frames
   and times not used to drive revisions. Deliver editable sources/assets,
   rendered video and the comparison; keep diagnostic files in the workspace.

## Operations and entry points

All entry points below are under `extensions/real2sim/pipeline/`.

| Command | Key function | Purpose |
|---|---|---|
| `run.py prepare` | `prepare()` | Read video metadata, sample evidence and create the editable workspace. |
| `predict.py --backend da3\|vggt` | `main()`, `resolve_vggt()` | Produce depth/camera evidence; download and cache VGGT when needed. |
| `depth_mesh.py` | `convert()`, `depth_to_mesh()` | Backproject existing depth into an untextured visible-surface mesh. |
| `geometry.py depth-cloud` | `depth_cloud()` | Aggregate masked depth views in a common coordinate system. |
| `geometry.py cloud-mesh` | `cloud_mesh()` | Build triangle geometry from oriented surface points. |
| `run.py register-asset` | `register_asset()` | Copy an external asset and record its source, license, coordinates and scale. |
| `run.py snapshot` | `snapshot()` | Preserve an editable scene revision. |
| `run.py preview` | `preview()` | Capture selected times or the full sequence with runtime/file records. |
| `run.py finalize` | `finalize()` | Confirm that current scene files match a successful capture. |
| `run.py encode` | `encode()` | Encode the full captured sequence as MP4. |
| `run.py compare` | `compare()` | Encode synchronized source/result video with labels. |
| `run.py status` | `main()` | Inspect task metadata, scene availability and captures. |

See the [tool reference](references/tools.md) for commands, prediction formats,
mask conventions and workspace layout. Sample agent tasks are in
[EXAMPLES/prompts/real2sim](../../../EXAMPLES/prompts/real2sim).

## Scene interface and evidence

Export `createScene()` returning `{scene, camera, update(t)}` from
`scene/scene.js`; optionally return `configureRenderer(renderer)` and
`prepareRender(renderer)`. Import Three.js from `./vendor/three.module.js`.
Set the complete animated state from absolute time, including resets, so repeated
and out-of-order seeks produce the same frame.

Use new labels for captures and snapshots. Runtime and file consistency checks
complement source comparison; they do not determine visual correspondence.
Intrinsics refer to processed-image pixels, and camera transforms need explicit
coordinate conventions. Source-image projection includes baked illumination;
keep it distinct from independent materials. Register companion buffers and
textures with externally sourced models.

Model selection, credentials and reasoning settings belong to the agent client.
Keep API records there. Before GPU prediction choose one idle UUID, verify one
visible CUDA device and run models sequentially. After verified encoding remove
bulk intermediate PNG sequences while retaining code, final videos, provenance,
runtime records and representative evidence.
