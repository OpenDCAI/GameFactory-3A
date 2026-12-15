# Engines and presets

`authoring.md` was written for the Unreal executor with the `extended` preset, as a standalone package: where it runs `run_trees.py`, use `pipeline/assets_gen/gen_vfx/run.py`, and the `reports/<id>.report.json` and `summary.json` it mentions are in the task folder's `engine_work/`.

## Presets

`seed` and `holdout` run the base executor on every engine. `extended` adds everything in `authoring.md` on all three engines: `unity3d` and `godot` first rewrite the tree with the same code as `ue5`, so the three engines read the same elements.

| Feature | `seed` / `holdout` | `extended` |
|---|---|---|
| Elements, spawn shapes, motion and appearance techniques of schema 4.3 | As the seed trees use them | Yes |
| `draw:` textures, custom materials, `gen:` cards, decals, effects on the character's surface | No (`draw:` falls back to `bank:noise_tile`) | Yes |
| The rest of `authoring.md` section 2 | No | Yes |
| Strips along a spline | Exactly four control points; otherwise not drawn | Two or more points |
| `spawn.rates` | One entry | Every entry |
| Cards of a one-shot element | Can stay visible after their envelope | Fade out with the envelope |
| Screen layer | `godot` always; `unity3d` and `ue5` with `holdout` only | Yes |
| Hit-stop and slow motion | No | Yes |

## Differences between engines

- Only `ue5` has Unreal assets plugged in through `element.assets` (`/Game/...` meshes and materials), a colour atlas on billboards, `refraction` on a lit material and approximate lighting of a lit billboard with a custom material.
- `refraction` needs a shape with normals (sphere, box, cylinder, cone, tilted disc) on every engine; it does nothing on strips and on the facing quad, arc, star, funnel, torus and hoop. On `unity3d` and `godot` it is an approximation: keep refracting surfaces from overlapping on screen. On `godot` it bends only the opaque scene.
- A custom material's `hlsl` is compiled as written by `ue5` and `unity3d` and translated to Godot's shading language by `godot`: keep it to plain expression code over the documented variables. Where the result is not a number, the emissive adds nothing and the opacity is 0.
- Brightness and bloom differ a little; `godot` shows dim additive layers brighter; per-card randomness (which card flickers when) differs.
- `ue5` and `unity3d` stop with an error on a tree that has only screen-layer elements.
- `godot` opens a window for each tree; it does not take the focus and moves off screen.
- A field an executor does not apply is ignored and, at best, named in `engine_notes`. A custom material, drawn texture or program card that could not be built is listed in `degraded`.
