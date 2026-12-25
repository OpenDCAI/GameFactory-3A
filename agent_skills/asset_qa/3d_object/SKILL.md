# Build and review a 3D object

[Scene Library on Hugging Face](https://huggingface.co/datasets/czkk566/scene-library)

Identify the object's role, height in metres, viewing distance and moving parts.
Check the [target engine](../../engine_context/) for supported formats. Prefer a
self-contained GLB for three.js.

## Choose an approach

| Object requirement | Recommended approach |
| --- | --- |
| A licensed model matches the brief and budget | [Reuse the model](#reuse-a-model) after checking scale, facing and motion. |
| Exact dimensions or independent movement | [Build from a spec](#build-from-a-spec). Give each moving part its own node. |
| Local motion or edits on an existing mesh | [Choose a local mesh strategy](#local-motion-and-mesh-edits). |
| An organic shape, such as a face or creature | [Generate the whole form](#generate-from-a-reference) from a complete reference. |
| Equipment that must fit a character | Measure the body first, then [fit each piece](composition_examples.md#character-and-garment-motion) to the relevant bone or node. |

If [`suits_code_asset`](../../../operators/gen_3d_object/funcs/code/code_asset.py)
reports an `ambiguous` route, consider combining approaches. For example,
generate a car body and give each wheel its own node so it can steer and spin.

## Reuse a model

For **avatars**, select an `avatar_id` in `catalog/avatars.jsonl`. Check the
preview, license, height, triangle count, skeleton and animation list. A rig
can have zero clips. Plan [motion or retargeting](../motion/SKILL.md) if needed.
Follow the [library download steps](../3d_scene/SKILL.md#reusing-and-editing-library-assets)
and keep required notices, including the license file for Rocketbox characters.

For a local GLB, pass `asset_path` to the [operator](../../../operators/gen_3d_object/operator.py)
or `--asset-path` to the runner. This copies the original without inference or cleanup.
For a **registered model**, use [`fetch_asset_pack`](../../../operators/gen_3d_object/funcs/load/asset_pack.py)
with the selected game and asset IDs. If the built-in entry excludes that game,
download the individual GLB and import it locally.

In an existing three.js project, [stage and import the GLB](../../../operators/gen_3d_object/funcs/load/asset_import.py)
with matching game, run and task IDs. Preserve the root transform. Supply the
asset ID, forward axis and height, and set the type to `avatar` for characters.
Resolve import errors before review.

## Build from a spec

1. Start with the [minimal spec](../../../test/test_3d_object_spec.py). Declare
   `units`, `forward` and `height_metres`. Name each part and set its dimensions
   in metres. Use the [assembly helpers](../../../operators/gen_3d_object/funcs/code/code_asset_templates/assembly.py)
   for repeated or mirrored parts.
2. Use `attach` to align faces and `parent` to inherit movement. For a chest,
   align the lid with the rim and place its pivot at the hinge.
3. When [combining parts with a GLB](composition_examples.md#with-generated-components),
   inspect the fitted dimensions, orientation and materials. Uniform scaling
   can leave gaps. Check roughness and metalness after import.
4. Build with `build_code_asset` and keep strict validation on. Fix failed
   checks and inspect warnings about disconnected parts, reversed faces or
   orientation. If automatic revision stops, read `stop_reason` before retrying.

## Local motion and mesh edits

Keep the original mesh when only motion changes. Choose an `operation`:

- **Rigid part:** Use `pose_mesh_part` with a separate node, a correct pivot, and anchor/local transforms.
- **Local deformation:** Use `deform_mesh` with masked vertex offsets from the rest mesh; do not accumulate offsets.
- **Existing skin:** Use `skin_mesh` with existing weights and inverse-bind-adjusted joint matrices. For new rigs or clips, see [Motion Generation](../motion/SKILL.md).
- **Surface replacement:** Sample and rebuild with `sample_sections` and `reconstruct_sections` at matching depth quantization, then place aligned patches with `replace_mesh_regions` (no seam welding).

[`Edit3DObjectOperator`](../../../operators/edit_3d_object/operator.py) returns a path to mesh JSON, not a GLB or clip. Recompute invalidated normals and tangents, then check rest and extreme poses in the engine.

## Generate from a reference

Choose a backend in the [object runner](../../../pipeline/assets_gen/gen_3d_object/run.py).
Follow the [setup guide](../README.md#environment-setup-map) and get
[approval for the estimated cost](../README.md#paid-cloud-backend-ask-the-user-before-spending),
including retries, before any paid run.

| Model | `--backend` | When to use it |
| --- | --- | --- |
| Tripo | `tripo` | Image or text to GLB. |
| Meshy | `meshy` | Image or text, with direct FBX, OBJ and USDZ output. |
| [Rodin](../../../models/README.md#rodin-image-to-glb) | `rodin` | One approved image to GLB via Hyper3D. Confirm upload and key mode. Use only non-sensitive images for the shared trial. |
| Hunyuan3D (HY3D) | `hy3d` | Image or text via TokenHub. |
| Hi3D | `hi3d` | Single image via TokenHub. Ignores `--decimation-target`. |
| TRELLIS.2 | `trellis2` | Run on a local GPU (the default). |

Rodin keeps the original GLB by default. If you opt into floor removal with
`strip_ground_plate`, check for missing bottom faces around UV seams.
Use a private cache and keep trial task identifiers private. Review the
selected task list before confirming any batch upload.

For image input, frame the whole subject against a clean background. Check that
character rigs support the intended motion. Install `trimesh` for automatic floor removal.

Set `scale_hint_metres` for import. In JSONL tasks, set `decimation_target` and
`texture_size` where supported. Use `--prompt` for text-only runs.

## Verify in the engine

For three.js, [launch the project in a browser](../../engine_context/three_js_api.md#native-engine-functions-and-commands).
Inspect the model from the front, back, sides and top with backface culling
enabled. Then check it at gameplay distance.

| Check | What to verify |
| --- | --- |
| Appearance | Compare the silhouette and materials with the brief. Look for cropped limbs and missing surfaces on every side visible in play. |
| Ground contact | Check for floating feet or an unintended floor. If cleanup removed a deliberate base, disable `strip_ground_plate` and rerun. |
| Scale and facing | Compare the model with a known dimension. Move the character or vehicle straight ahead and confirm it faces the direction of travel. |
| Motion | Check foot contact during a stride, the grip on a held item and the pivot of each moving part. |
| Performance | Check triangle count and texture size at the intended viewing distance. |

If a check fails, change the input that caused the defect. For example, reframe
a cropped concept before generating another mesh. If two attempts fail on a
dimension or joint you can specify exactly, switch to a spec.

Return the asset path, source, license, dimensions, facing axis and a capture
from the engine. Flag unverified checks. If no version passes, keep a playable
placeholder and explain what still needs work.
