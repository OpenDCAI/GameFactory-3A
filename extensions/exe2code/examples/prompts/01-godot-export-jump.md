# Godot 4: recover a jump rule and add one

Paste the prompt into an agent with REA attached. I own the build or have
permission to inspect it. Replace `<workspace>` and `<artifact>`.

## Tool sequence

`open_binary` → `inspect_artifact` (summary) → `extract_artifact` → read the
packed scripts → compare them with the source project.

## Prompt

> In `<workspace>`, analyze the exported Godot build `<artifact>` (a `.zip` or
> `.pck`). Inventory the archive, confirm that the packed scripts match the
> source project, then answer from evidence:
>
> 1. Which function owns the player transform, and does it ever move vertically?
> 2. Are hazard checks planar or height-aware? Quote the exact expressions.
> 3. Which inputs are already bound, and which key is free for a jump?
> 4. Does the project have a deterministic self-test, and which functions does
>    it call?
>
> For each answer, cite the artifact digest and the file or function it came
> from, and label it observed, derived or unknown. Do not guess a missing symbol
> into existence.
>
> Then propose the smallest change that adds a jump without a physics body:
> vertical integration in the controller, an air state, a power cost and a
> landing frame. Implement it in `<workspace>` after the analysis. Add one
> self-test assertion for takeoff, airtime and landing, and state which checks
> still need a real engine run.

## What a good answer includes

- Archive inventory and proof that the packed scripts match the source.
- The exact `y` assignment and the planar hazard expressions with locations.
- A jump design with takeoff speed, gravity, airtime, cost and a landing frame.
- Static-only limits called out, plus the remaining in-engine test.

## Worked result

[`godot/`](../../engine_examples/godot/README.md) contains the height-only
`VerticalJump` helper and its tuning table.
