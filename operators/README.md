# operators/

Task **operators** — one per asset-generation task type.

Each operator directory has a uniform layout:

```
operators/<task>/
├── __init__.py
├── operator.py       # Top-level class, e.g. Gen3DObjectOperator
├── funcs/            # Decoupled steps (one file per logical function)
└── metrics/          # Task-specific evaluation code
```

`metrics/` is co-located with each operator on purpose — the evaluation logic
is tightly coupled to that operator's outputs (e.g., CG needs temporal-consistency
metrics; 3D-object needs Chamfer + PBR checks; motion needs foot-skate + jerk).

## Operators

| Operator | Class | Description | Steps in `funcs/` |
|---|---|---|---|
| `gen_tpose_image` | `GenTPoseImageOperator` | Character image → T-pose RGBA, ready for rigging | `gen_tpose_image` |
| `gen_3d_object` | `Gen3DObjectOperator` | Generate a single 3D asset from image / text | [Generation](gen_3d_object/funcs/generate/), [loading](gen_3d_object/funcs/load/), [post-processing](gen_3d_object/funcs/postprocess/), [specs](gen_3d_object/funcs/code_asset.py) |
| `gen_3d_scene` | `Gen3DSceneOperator` | Reconstruct a 3D scene from a reference image, or compose ground + placed objects | [Generation](gen_3d_scene/funcs/generate/), [loading](gen_3d_scene/funcs/load/), [post-processing](gen_3d_scene/funcs/postprocess/), [layouts](gen_3d_scene/funcs/terrain_code_edit.py) |
| `gen_motion` | `GenMotionOperator` | Rig a character, generate or fetch a clip, and retarget it | `rig_character`, `generate_motion`, `fetch_motion`, `retarget_motion` |
| `gen_audio` | `GenAudioOperator` | Generate character dialogue and game sound effects | `generate_dialogue`, `generate_sound_effect`, `prepare_reference_audio`, `resample_audio` |
| `gen_cg_video` | `GenCGVideoOperator` | Generate CG / cutscene video | — |
| `gen_vfx` | `GenVFXOperator` | Compile and render one effect tree (JSON) in UE5, Unity or Godot | `tree_io`, `executor_runtime` |

`gen_motion` covers rigging, text-to-motion, library downloads, and retargeting
in one operator; `task_type` on the task selects the route, so there is no
separate `retarget` operator.

Two directories are reserved but not implemented yet — `operator.py` is empty in
both, so do not import them:

| Reserved | Intended scope | Current state |
|---|---|---|
| `process_input` | Parse text, preprocess image, extract character | Placeholder |
| `gen_ui` | HUD / front-end generation, with `agent/`, `prompts/`, `skills/` | Placeholder; the runnable UI path is `pipeline/code_gen/gen_ui/` |

Code generation for gameplay and UI has no operator layer: `pipeline/code_gen/gen_mechanic/`
and `pipeline/code_gen/gen_ui/` drive an agent against the engine adapters directly.

`metrics/` exposes a single `evaluate(result, task)` entry point per task and runs
without a model, weights, or a GPU. Only `gen_3d_scene` (boundary-edge ratio,
largest-component share, stretch p99) and `gen_motion` (rig, BVH, and retarget
artifact checks) are implemented; the remaining `metrics/` packages are empty
placeholders.

`gen_vfx` takes no generative model: the author writes the effect tree, and the injected
`renderer` is the executor runtime. Its `metrics/` read the executor report (rendered,
degraded elements, failed tree code). The executor code is in
`engine_adapters/<engine>/vfx/effect_tree/`; the binary stage projects and asset banks are
pinned in [executor_catalog.json](gen_vfx/funcs/executor_catalog.json) and downloaded into
`.models/vfx_executor/` on first use.

## Reusable assets from Hugging Face

Curated Hugging Face assets are registered in JSON catalogues and downloaded by
the operator modules:

| Catalogue | Indexes | Runtime registry and functions |
|---|---|---|
| [scene_catalog.json](gen_3d_scene/funcs/load/scene_catalog.json) | published Scene Library samples | `SCENE_ASSETS`, `download()`, `stage()` and `fetch_scene_assets()` in [scene_assets.py](gen_3d_scene/funcs/load/scene_assets.py) |
| [object_catalog.json](gen_3d_object/funcs/load/object_catalog.json) | object GLBs; no samples are registered yet | `ASSET_PACK`, `download()` and `fetch_asset_pack()` in [asset_pack.py](gen_3d_object/funcs/load/asset_pack.py) |

A catalogue only registers and describes assets. Importing `scene_assets.py` or
`asset_pack.py` reads the local JSON, validates it and merges each sample into
the registry next to the built-in URL entries, which stay in the Python files.
The import does not contact the Hub. The Python functions download, cache and
stage the selected assets. A catalogue is not a game project's
`public/assets/manifest.json`; staging an asset writes its manifest record,
including the licence and attribution.

To choose an asset, filter a catalogue by category and by fields such as
`title`, `format`, `kind` or `asset_type` and `licence`, then pass the `id` to
the Python functions. `SCENE_ASSETS[id]` and `ASSET_PACK[id]` return the
expanded entry.

### Catalogue format

Each top-level key is a category that maps to a list of samples, one per line.
A row from `scene_catalog.json`:

```json
{"id": "lanterntown", "title": "LanternTown", "kind": "scene", "format": "glb", "delivery_type": "mesh", "source_id": "source-020", "filename": "town_lo.glb", "revision": "461112fb912429bb844a4b2d03e2513d3137bc19", "sha256": "646b51718e616338e0064c85a888649b3e8fdce2bb313969155c34e4fe5b1bef", "licence": "MIT", "attribution": "Johnathon Selstad (zalo)"}
```

The loader derives the remaining fields of the runtime entry:

- The Hub directory is `scenes/<category>/<id>` for scenes and
  `<category>/<type>/<id>` for objects.
- The download covers the asset directory. `"scope": "file"` restricts it to the
  primary file and its `meta.json`.
- `repo_id` defaults to `czkk566/scene-library`. Set `"repo_id"` on a row to use
  a different Dataset.
- Scene entries get `category` and `tags` from the category key.

Scene rows require `id`, `title`, `kind`, `format`, `delivery_type`,
`source_id`, `filename`, `revision`, `sha256`, `licence` and `attribution`, and
may add `scope`, `repo_id`, `archive_entry_path` and `status`. `kind: "scene"`
marks a self-contained GLB that `stage()` can register in a three.js project.
`kind: "source"` marks web, authoring, splat and simulation files that are
download-only; `archive_entry_path` names the entry file inside an archive.

Object rows require `id`, `type`, `format` (`"glb"`), `filename`, `revision`,
`asset_type`, `forward_axis`, `height_metres`, `licence` and `attribution`, and
may add `sha256`, `scope`, `repo_id`, `tags`, `notes` and `verified_by`. For an
asset published under `foreground/tree/pine_01/`:

```json
{
  "foreground": [
    {"id": "pine_01", "type": "tree", "format": "glb", "filename": "model.glb", "revision": "<full Hugging Face commit SHA>", "sha256": "<64-character SHA-256>", "asset_type": "prop", "forward_axis": "+z", "height_metres": 8.0, "licence": "CC0-1.0", "attribution": "Example asset author", "tags": ["tree", "conifer"]}
  ]
}
```

Pin `revision` to a Dataset commit SHA. Use the asset's actual licence,
attribution and dimensions. The import fails on a duplicate `id`, including one
that matches a built-in entry, and on missing or unknown fields, wrong types,
invalid paths and malformed SHA-256 values.

### Publishing files in the Dataset

The default Hugging Face Dataset is [czkk566/scene-library](https://huggingface.co/datasets/czkk566/scene-library).
Its `catalog/sources.jsonl` lists candidate sources. The published entries from
`catalog/scenes.jsonl` are synchronized into `scene_catalog.json` at a pinned
Dataset commit. Review the format, licence, attribution and any published status
before choosing an entry.

Place the files in the Hub directory derived above. Include the primary file and
`meta.json` with the source, licence, attribution, dimensions and tags. Record
the primary file's 64-character SHA-256 in `meta.json` or in the catalogue row.
The download must match every recorded digest. For example, get the digest with
`(Get-FileHash -Algorithm SHA256 model.glb).Hash` in PowerShell.

### Downloading and staging

Install `huggingface_hub` in the environment used to run the operator, then
request the chosen IDs. `download()` returns a path in the Hub cache. Use
`fetch_asset_pack()` for object task outputs and optional three.js import, or
`scene_assets.stage()` to register a scene asset in a particular three.js project.
Set `HF_HUB_OFFLINE=1` to use the previously downloaded Hub snapshot offline.

```python
from operators.gen_3d_scene.funcs.load import scene_assets

local_glb = scene_assets.download("lanterntown")
```

Use `scene_assets.stage()` for self-contained scene GLBs, environments and
textures. `scene_assets.download()` retrieves `kind="source"` files for their
native tools.

```python
from operators.gen_3d_object.funcs import fetch_asset_pack

fetch_asset_pack(
    games=["my_game"], assets=["pine_01"], run_id="my_run",
    import_into_project=False,
)
```

## Note on `gen_3d_scene`

The split in `funcs/postprocess/` exists to fix the perforated meshes the upstream
HunyuanWorldMirror code produces. Upstream answers "is this pixel valid?" and
"is this pixel on a discontinuity?" with the same deletion, which punches holes
through solid surfaces because a discontinuity belongs to the boundary *between*
two pixels, not to either one. So `scene_mask.py` only judges pixels and
`points_to_mesh.py` only judges faces, using a tangent-plane test that keeps a
ground plane receding at a grazing angle intact while still cutting where a
foreground silhouette meets the background. On real reference images that lifts
retained coverage from roughly 82% of pixels to over 99%.

Two artefacts survive that and are handled separately, because neither is a
continuity problem. Sky is predicted at a finite depth and has to be segmented
out by the operator's `sky_model`. And where the depth head blurs an occlusion
boundary into a ramp, the sheet spanning it passes every per-edge test; it is
caught instead by comparing each face's own normal against the ones it inherits.

Nothing under `operators/gen_3d_scene/` or `pipeline/assets_gen/gen_3d_scene/`
names a model: the operator takes `model`, `video_model` and `sky_model` as
injected dependencies, so swapping the Hunyuan backends for another scene
generator touches only `models/`. Three pipeline tools inspect the output
without needing weights or a GPU:

| Command | What it tells you |
|---|---|
| `eval.py --self-check` | Meshes synthetic scenes with known answers, against upstream's filtering |
| `eval.py --contract-check` | Whether `WorldPlayModel`'s calls still match the HY-WorldPlay checkout |
| `render.py scene.glb` | Rasterises the mesh offscreen, so holes and rubber sheets are visible |
