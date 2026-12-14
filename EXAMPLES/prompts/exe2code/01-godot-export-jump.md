# Recover a Godot jump and add it without a physics body

Analyze the exported Godot build `<artifact>` in `<workspace>` with REA. I own
the build or have permission to inspect it. Use the
[exe2code workflow](../../../agent_skills/extensions/exe2code/SKILL.md):
`open_binary` → `inspect_artifact` → `extract_artifact`, then read the packed
scripts and confirm they match the source project.

Answer from evidence:

- Which function owns the player transform, and does it ever move vertically?
- Are hazard checks planar or height-aware? Quote the exact expressions.
- Which inputs are already bound, and which key is free for a jump?
- Does the project have a deterministic self-test, and which functions does it
  call?

Cite the artifact digest and the file or function behind each answer, and label
it observed, derived or unknown. Then add the smallest jump that needs no
physics body: vertical integration in the controller, an air state, a power
cost and a landing frame. Add a self-test assertion for takeoff, airtime and
landing.

Deliver the changed project, the exact jump parameters, the self-test output,
and the checks that still need a real engine run.
