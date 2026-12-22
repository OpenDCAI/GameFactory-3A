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
| An organic shape, such as a face or creature | [Generate the whole form](#generate-from-a-reference) from a complete reference. |
| Equipment that must fit a character | Measure the body first, then [fit each piece](composition_examples.md#character-and-garment-motion) to the relevant bone or node. |

If [`suits_code_asset`](../../../operators/gen_3d_object/funcs/code_asset.py)
reports an `ambiguous` route, consider combining approaches. For example,
generate a car body and give each wheel its own node so it can steer and spin.

## Reuse a model

For **avatars**, select an `avatar_id` in `catalog/avatars.jsonl`. Check the
preview, license, height, triangle count, skeleton and animation list. A rig
can have zero clips. Plan [motion or retargeting](../motion/SKILL.md) if needed.
Follow the [library download steps](../3d_scene/SKILL.md#reusing-and-editing-library-assets)
and keep required notices, including the license file for Rocketbox characters.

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
   in metres. Use the [assembly helpers](../../../operators/gen_3d_object/funcs/code_asset_templates/assembly.py)
   for repeated or mirrored parts.
2. Use `attach` to align faces and `parent` to inherit movement. For a chest,
   align the lid with the rim and place its pivot at the hinge.
3. When [combining parts with a GLB](composition_examples.md#with-generated-components),
   inspect the fitted dimensions, orientation and materials. Uniform scaling
   can leave gaps. Check roughness and metalness after import.
4. Build with `build_code_asset` and keep strict validation on. Fix failed
   checks and inspect warnings about disconnected parts, reversed faces or
   orientation. If automatic revision stops, read `stop_reason` before retrying.

## Generate from a reference

Choose a backend in the [object runner](../../../pipeline/assets_gen/gen_3d_object/run.py).
Follow the [setup guide](../README.md#environment-setup-map) and get
[approval for the estimated cost](../README.md#paid-cloud-backend-ask-the-user-before-spending),
including retries, before any paid run.

| Model | `--backend` | When to use it |
| --- | --- | --- |
| Tripo | `tripo` | Preferred cloud backend for an image-to-GLB task. |
| Meshy | `meshy` | Cloud alternative with direct FBX, OBJ and USDZ output. |
| Hunyuan3D (HY3D) | `hy3d` | Image or text via TokenHub. Only this backend accepts `--prompt`. |
| Hi3D | `hi3d` | Single image via TokenHub. Ignores `--decimation-target`. |
| TRELLIS.2 | `trellis2` | Run on a local GPU (the default). |

For image input, frame the whole subject against a clean background. Check that
character rigs support the intended motion. Install `trimesh` for automatic floor removal.

Set height in metres and choose a role for the triangle and texture budgets.
[`run_art_plan`](../../../operators/gen_3d_object/operator.py) maps these values
automatically. For JSONL tasks, set `scale_hint_metres` and specify
`decimation_target` and `texture_size` where supported.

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
| Performance | Compare the triangle count and texture size with the [role budget](../../../operators/gen_3d_object/funcs/generate/art_plan.py). |

If a check fails, change the input that caused the defect. For example, reframe
a cropped concept before generating another mesh. If two attempts fail on a
dimension or joint you can specify exactly, switch to a spec.

Return the asset path, source, license, dimensions, facing axis and a capture
from the engine. Flag unverified checks. If no version passes, keep a playable
placeholder and explain what still needs work.
