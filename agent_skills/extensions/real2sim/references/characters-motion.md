# Characters and motion

Use the existing [motion skill](../../../asset_qa/motion/SKILL.md) for character
rigging, skinning, motion generation and retargeting. Follow its environment
instructions and `pipeline/assets_gen/gen_motion/run.py` entry points:

- **Mesh without a rig:** use the Puppeteer `--task-type rig` workflow. Keep
  the generated mesh and rig/skin files together for animation.
- **Motion from a description:** use MoMask `--task-type text_to_motion`, then
  retarget the clip to the character. Derive action descriptions and event
  timing from the reference video.
- **Existing BVH/FBX clip:** use `--task-type retarget` with the source motion,
  target mesh and matching rig. Check mapping and replay on the target asset.
- **Config-authored motion:** follow the skill's `GenMotionOperator` `vibe`
  workflow for rhythm/events, root curves, limb operators and refinement.

Read its rigging/skinning reports, warnings and contact/IK metrics before
integrating the animated asset. Register geometry and motion provenance in the
Real2Sim task, including coordinate conventions, units and animation duration.

For reconstruction, compare the integrated result to the video: character
identity/proportions, facing, root trajectory, action/reaction timing and foot,
hand or prop contact. Separate asset, rig/skin, motion and placement errors.
Track individuals through occlusion; mark measured, interpolated and held spans.
Set the full pose at each absolute time so out-of-order seeks cannot retain a
later state. Inspect neighboring frames and full-speed playback as well as
still poses. Apply these checks to code-authored characters too.
