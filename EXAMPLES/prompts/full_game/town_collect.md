# Build a playable town scavenger hunt

Build a small three.js browser game set in a stylized low-poly town. Find a
suitable town GLB in our `czkk566/scene-library` Hugging Face Dataset. Use the
[library asset workflow](../../../agent_skills/asset_qa/3d_scene/SKILL.md#reusing-and-editing-library-assets)
to find the environment, download the selected files and record the source.

- Use the downloaded environment in the playable scene. Add two distinct
  reusable GLB props as separate instances and place both in reachable spots.
  Keep their positions, rotations and scales editable in the project layout or
  scene code. Record the source and licence for the town and both props.
- Let the player move through a small playable area, collect either prop in any
  order, and see progress from 0/2 to 2/2. Show a win state at 2/2 and let the
  player restart with both props restored and the count reset.
- Launch the game and play through movement, both pickups, the win state and
  restart. Move or rescale one prop as a check and verify that the other prop
  stays in place and that the edited prop remains collectible.

Deliver the runnable project, a local launch command, the editable placement
data or its code location, and an asset record with IDs, source paths, licences
and attribution. Record the HF Dataset commit and the town GLB's SHA-256, and
include a screenshot and the results of the gameplay checks you actually ran.
