# Build and review a 3D scene

[Scene Library on Hugging Face](https://huggingface.co/datasets/czkk566/scene-library)

Identify what the player sees from spawn, where they need to go and which
objects they can interact with. Check the [target engine](../../engine_context/)
for supported formats before selecting an asset.

## Choose an approach

| Scene requirement | Recommended approach |
| --- | --- |
| A matching environment already exists, or the art style is open | [Reuse a licensed scene or kit](#reusing-and-editing-library-assets) from Scene Library or the engine's asset store. |
| Open terrain, a custom layout or movable props | [Build the ground first](#build-the-ground-first) and place objects independently. |
| A static interior or diorama from one image | [Use Hi3D](#generate-or-reconstruct-a-scene) when the floor and layout are visible. |
| A detailed interior reconstructed from multiple views | [Use WorldMirror](#generate-or-reconstruct-a-scene) to combine the views into a single mesh. |

## Reusing and editing library assets

Match the setting, art style, file format and license to the brief. In Scene
Library, filter by `usage` to find `editable` or `as-is` scenes. The `operator`
field describes how each asset was made.

- For a scene in the [local catalog](../../../operators/gen_3d_scene/funcs/placement/scene_catalog.json),
  pass its `id` to the [scene importer](../../../operators/gen_3d_scene/funcs/placement/scene_assets.py).
  Use `download` for a local copy or `stage` to register a scene GLB in the
  three.js manifest. Entries marked `source` are download-only.
- For assets outside the local catalog, pin the Scene Library commit. Select a
  `scene_id` in `catalog/scenes.jsonl` or an `avatar_id` in `catalog/avatars.jsonl`.
  Use `hf_hub_download` in dataset mode to fetch only `entry_path`, `metadata_path`
  and required companions at that revision. Preserve relative paths. Avoid
  fetching all of `download_path`, which can cover an entire category.

Verify the file against its published SHA-256 when available. Stop on a mismatch.
Record the asset ID, source and local paths, revision, license, attribution and
checksum result. Briefly explain why the asset fits.

In [three.js](../../engine_context/three_js_api.md), give each instance a stable
ID, source and transform. To move one building, edit its transform and leave
the shared mesh intact.

## Build the ground first

1. Choose a [terrain template](../../../operators/gen_3d_scene/funcs/code/terrain_code_template/__init__.py)
   that fits the route. Pass its name as `template` or use `--template` in the runner.
   Finish grading before placing props.
2. Block out paths, cover and landmarks. To place local GLBs, provide
   [`placements`](../../../operators/README.md#3d-task-inputs) with a unique ID, source and position for each prop.
3. Check each rotated footprint against nearby objects and the ground beneath
   it. Run [`check_scene`](../../../operators/gen_3d_scene/funcs/code/terrain_code_edit.py)
   and fix overlaps, floating props and duplicate IDs. Reserve a shared
   `group` for parts that intentionally touch.
4. Once the greybox passes, export it with `write_scene`. Replace blocks with
   [finished props](../3d_object/SKILL.md), keeping the scene returned by each
   [`swap_mesh`](../../../operators/gen_3d_scene/funcs/placement/place_assets.py) call. Scaling is uniform, so check width and depth after fitting
   the height.
5. Stage textures and rerun `check_scene` after each layout change. When the
   updated scene passes, use `write_scene` to export the final GLB separately
   from the greybox. Open that final file in the engine for review.

## Generate or reconstruct a scene

Use the [scene runner](../../../pipeline/assets_gen/gen_3d_scene/run.py) with
Pillow installed. Explain the chosen method and its limitations before starting.

- **Hi3D** produces a single textured mesh. Get [approval for the estimated cost](../README.md#paid-cloud-backend-ask-the-user-before-spending),
  including retries, before using TokenHub. Keep the inputs and cache unchanged
  to resume a task. Add collision, navigation and interactive props separately.
- **WorldMirror** reconstructs video or frames. To reuse point maps, pass
  the model output as `prediction` to the [operator](../../../operators/gen_3d_scene/operator.py).
  For a flythrough from one image, use WorldPlay. This requires a local
  HY-WorldPlay checkout and HunyuanVideo-1.5 weights. Open skies can distort
  depth. If walls drift, surfaces break or the background stretches, show the
  defect and propose a library scene or a layout built from separate objects.

## Verify in the engine

For procedural layouts, run the [offline tests](../../../test/test_3d_scene_code.py).
Inspect materials, scale, orientation and ground contact from the player camera.

- For a playable level, walk from spawn to the objective. After moving a prop,
  verify that its collider and interaction point follow it.
- For a static preview, inspect the whole scene and a close-up of the focal area.

Return the scene path, a screenshot or recording, and any checks you could not complete.
