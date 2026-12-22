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
| `gen_3d_object` | `Gen3DObjectOperator` | Generate, load or build an object | [Model](gen_3d_object/funcs/model/), [load](gen_3d_object/funcs/load/), [code](gen_3d_object/funcs/code/) |
| `gen_3d_scene` | `Gen3DSceneOperator` | Generate, reconstruct or compose a scene | [Code](gen_3d_scene/funcs/code/), [point cloud to mesh](gen_3d_scene/funcs/pointcloud_to_mesh/), [asset placement](gen_3d_scene/funcs/placement/), [model](gen_3d_scene/funcs/model/) |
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
| [scene_catalog.json](gen_3d_scene/funcs/placement/scene_catalog.json) | published Scene Library samples | `SCENE_ASSETS`, `download()`, `stage()` and `fetch_scene_assets()` in [scene_assets.py](gen_3d_scene/funcs/placement/scene_assets.py) |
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
from operators.gen_3d_scene.funcs.placement import scene_assets

local_glb = scene_assets.download("lanterntown")
```

Use `scene_assets.stage()` for self-contained scene GLBs, environments and
textures. `scene_assets.download()` retrieves `kind="source"` files for their
native tools.

```python
from operators.gen_3d_object.funcs.load.asset_pack import fetch_asset_pack

fetch_asset_pack(
    games=["my_game"], assets=["pine_01"], run_id="my_run",
    import_into_project=False,
)
```

## 3D task inputs

Pass one task to the [object](gen_3d_object/operator.py) or [scene](gen_3d_scene/operator.py)
operator with `run()`. The CLI runners accept one JSON record per line.

| Entry point | Input | Result |
|---|---|---|
| [Object · model](gen_3d_object/funcs/model/generate_object.py) | `image_path`, `image` or `prompt` | Generate an object with the selected model. |
| [Object · load](gen_3d_object/funcs/load/asset_import.py) | `asset_path` | Copy a local GLB unchanged. Set `asset_id` for three.js import in per-game mode. |
| [Object · code](gen_3d_object/funcs/code/build_object.py) | `spec` or `compose` | Build named parts or fit equipment to a character. |
| [Scene · code](gen_3d_scene/funcs/code/terrain_code_edit.py) | `template` | Generate terrain and a layout from code. |
| [Scene · point cloud to mesh](gen_3d_scene/funcs/pointcloud_to_mesh/build_scene_mesh.py) | `prediction` (Python only) | Mesh existing WorldMirror point maps without rerunning inference. |
| [Scene · placement](gen_3d_scene/funcs/placement/place_assets.py) | `placements` with optional `template` | Place local GLBs on flat ground or on generated terrain. |
| [Scene · model](gen_3d_scene/funcs/model/generate_scene.py) | `image_path` or `image`, also `frames`, `frames_dir` or `video_path` for WorldMirror | Hi3D (`--backend hi3d`) writes a GLB directly. WorldMirror reconstructs point maps for meshing. |

Each placement uses [Prop](gen_3d_scene/funcs/code/terrain_code_edit.py) fields.
`at` gives X and Z in metres and `yaw` is in degrees. The layout supplies ground height.

```json
{"task_id":"courtyard","placements":[{"id":"bench","source":"assets/bench.glb","at":[2,3],"yaw":90}]}
```

For a saved prediction, supply `points` and `colors` of shape `(S, H, W, 3)`
and `depth` of shape `(S, H, W)`. [Meshing](gen_3d_scene/funcs/pointcloud_to_mesh/build_scene_mesh.py)
uses the pixel grid to connect neighbouring points. After export,
[`optimise`](gen_3d_scene/funcs/placement/glb.py) can resize embedded textures in place.

### Scene evaluation

| Command | What it tells you |
|---|---|
| `eval.py --self-check` | Meshes synthetic scenes with known answers, against upstream's filtering |
| `eval.py --contract-check` | Whether `WorldPlayModel`'s calls still match the HY-WorldPlay checkout |
| `render.py scene.glb` | Rasterises the mesh offscreen, so holes and rubber sheets are visible |
