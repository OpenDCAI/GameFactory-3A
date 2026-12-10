---
name: real2sim
description: Build editable Three.js scenes from reference videos using procedural, depth-assisted, or multiview-assisted construction, with video analysis, spatial tools, rendering and animation.
---

# Real2Sim

Use this skill when a user provides a reference video and wants an editable
scene, scene code or a rendered reconstruction. Read [README.md](README.md) for
installation and tool commands. All paths below are relative to this extension.

## Start with the video

Read the task's `AGENT_TASK.md` and `task.json`, inspect sampled images and decode
additional frames when needed. Determine shots, camera motion, static structure,
foreground identities, actions and effects from the current video. Separate
image observations, script measurements, learned predictions and assumptions.
Keep intrinsics tied to the resize/crop that produced them. Single-view
predictions and assumed object sizes do not establish metric scale by themselves.

Use the method selected by the task:

| Method | Work to perform |
|---|---|
| Procedural | Measure the video and author geometry, camera, appearance and motion. |
| Depth-assisted | Analyze depth and camera evidence, derive useful spatial constraints, and author or refine the scene. |
| Multiview-assisted | Inspect cross-view geometry and cameras, retain useful structure or measurements, and build a coherent editable scene. |

You own the final scene. Depth and multiview predictions are supporting evidence,
not mandatory final meshes. Retain useful surfaces, replace regions or rebuild
the entire geometry when appropriate. Record which measurements informed layout,
proportions, support, occlusion and camera decisions. Distinguish retained
predictions, authored geometry and inferred completion. Read
[spatial-construction.md](references/spatial-construction.md) for spatial work.

## Construct and inspect

Establish camera and major surfaces, then compose objects, independent materials,
lighting and temporal behavior. Keep them editable. A neutral preview can expose
surface discontinuities and silhouette errors before appearance detail is added.
Use source/candidate images at corresponding times to check landmarks, apparent
scale, occlusion, support and the full camera path. An export round trip checks
coordinate consistency; it does not independently establish camera accuracy.

Render actual images with `pipeline/run.py preview`, inspect them and revise the
scene. Diagnose geometry, camera, materials, lighting, characters and motion as
separate causes. Gaps or stretched surfaces call for surface repair or new
geometry; do not hide them by reducing the requested camera motion. For each
material change inspect how it behaves with the scene's lighting; see
[appearance.md](references/appearance.md).

For identifiable animated subjects, read
[characters-motion.md](references/characters-motion.md). Asset shape, skeleton,
motion, root trajectory and contact need separate attention. Use source motion
as evidence, including transition timing and interactions. Tool or service names
only describe assets that were actually produced by those tools.

## Render contract

Author `scene/scene.js` with `createScene()` returning `scene`, `camera` and
`update(t)`, optionally `configureRenderer(renderer)` and
`prepareRender(renderer)`. Use `./vendor/three.module.js`. Set all animated state
from absolute time, including state that resets after an action. Loading a
later time before an earlier one must produce the same earlier frame.

Snapshot meaningful scene revisions and use new capture labels. Runtime checks
cover loading, finite transforms, repeated seeks and file hashes; use source
comparison and measurements to assess visual correspondence. Correct runnable
code alone does not establish that the video has been reproduced.

## Evidence and delivery

Use `register-asset` for external geometry, materials, foreground and motion,
including source, license, coordinate system and scale. Source-image projection
can be a labelled diagnostic; independent materials should separate base colour
from baked illumination. Only claim measured or predicted quantities where the
data supports them.

Complete the full sequence, inspect decoded output and compare with the source
at matched times, including times not used to drive revisions. Fix actionable
defects before delivery. Record remaining differences and evidence boundaries
in task records. Final delivery consists of editable scene sources/assets,
rendered video and a synchronized source/result comparison.

Put debug crops, previews and logs in the workspace rather than the user's video
delivery folder. Remove bulk intermediate PNG sequences after verified encoding;
keep final videos, code, provenance, runtime records and representative evidence.

Model selection and reasoning settings belong to the agent client. Keep API
credentials and request/response records in that client's local environment.
Before GPU prediction choose one idle UUID, verify one visible CUDA device, and
run prediction models sequentially. `pipeline/predict.py` enforces single-device
visibility and checks the selected device before loading a backend.
