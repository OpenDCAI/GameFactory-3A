# Author and render one game effect

Make the hit effect for a heavy punch in our fighting game: the fist lands on the
opponent at chest height, a white-hot flash pops, orange sparks burst outward and
fall, a thin shock ring spreads along the ground and the screen shakes briefly.
Work from this repository checkout and use the
[VFX skill](../../../agent_skills/asset_qa/vfx/SKILL.md). Render with Godot unless
Unreal Engine or Unity is installed on this machine.

- Start from the closest tree in `test/vfx_tree_examples/` or the dataset's seed
  trees, and give it a new `effect_id`. Plan the layers first (flash, sparks, ring,
  screen shake) and give each one its time window; the whole hit should read within
  the first second of the 3 s clip.
- Render with `pipeline/assets_gen/gen_vfx/run.py --tree <file> --task-id fight_heavy_punch`.
  Fix the tree until `degraded` and `code_errors` in `report.json` are empty.
- Sample frames across the clip and compare timing, silhouette and colour with the
  description. Revise the tree and render again, at most five rounds.
- Run `pipeline/assets_gen/gen_vfx/eval.py --task-id fight_heavy_punch` on the final render.

Deliver the tree, the clip and `report.json` from the task folder, three frames
(impact, peak, fade-out) with one line each on what they show, and every
`engine_notes` entry you accepted with the reason.
