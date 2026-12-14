# Restyle an existing effect tree

Our forest game needs a frost version of a fire burst: the same timing and shape, but
pale blue ice shards and cold mist instead of flames and smoke. Find a fire burst
among the seed trees of the
[Inverse-VFX dataset](https://huggingface.co/datasets/dongyu2005/Inverse-VFX)
(`data/seed_trees/index.jsonl` lists each tree with a description and its clip) and
use the [VFX skill](../../../agent_skills/asset_qa/vfx/SKILL.md).

- Report the seed tree you picked and why its timing and shape fit.
- Copy it under a new `effect_id`. Change colours, textures and motion only where
  the frost look needs it, and keep the element windows.
- Render the original and the copy on the same engine with `--preset seed`, the
  preset the seed trees were rendered with. Fix the copy until `degraded` and
  `code_errors` are empty.
- Compare frames of the two clips at the same times and check that the copy keeps
  the shape and rhythm of the original.

Deliver the new tree, both clips, the report of the new render and a side-by-side
of three matching frames.
