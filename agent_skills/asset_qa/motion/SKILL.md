# Motion Generation

Describe a motion in JSON and let the code solve it into a BVH and an animated GLB. The code lives in `<repo_path>/operators/gen_motion/funcs/vibe_motion_utils`, where `<repo_path>` is the repository root. The parameter reference is the header of `motion_utils/program.py`.

## Workflow

Five steps. If the result is not right, edit the `config` and run again; do not edit the code.

1. **Prepare the skeleton.** Write `skeleton` directly (`name`, `names`, `parents`, world-space `rest`). With no skeleton, pass a mesh plus a `rigging` config and the code fits one; add `skinning` to also skin the mesh.
2. **Write the motion.** `config` has three blocks (they may also be wrapped in `motion`, next to an optional `base` name label; `video` is ignored):
   - `rhythm`: `duration`, `fps`, `events` (named times, may be `{}`); optional `time_unit` (`fraction` by default, or `seconds`), `phases`, `beats`.
   - `style`: `turn_degrees`, `travel_ratio`, `jump_ratio`, `crouch_ratio`, `arm_reach`, `arm_clearance`. Curves can refer to them as `"$turn_degrees"`.
   - `program`: `action`, `forward`, `root`, `parts`, `refine`. `root` is `curves` (x / y / z / yaw, optionally pitch / roll / forward_speed; lengths are in mean leg lengths) or `ballistic`. Each entry in `parts` picks one operator (see Operators). `refine` requires `iterations`, `foot_margin_ratio`, `residual_weight`, `ground_weight`, and optionally `body_ground`, `collision`, `smooth`.
3. **Run.** `GenMotionOperator(output_dir=...).run({"task_type": "vibe", "task_id": ..., "config": ...})`. Also pass `target_mesh_path` to get skinning and the GLB.
4. **Check the reports.** Read `warnings` in `vibe_report.json` and resolve `metrics.failures`. For `ik_residual`, `metrics.ik_unreachable_parts` gives each error as a fraction of chain length. With a mesh, check `rig_report.json` (`ok`, `outside_joints`) and, for skinning, `skin_report.json` (`passed`).
5. **Preview.** Replay the exported clip at full speed and pause at the widest pose. On a skinned GLB, watch whether a moving limb pulls skin from a resting body part. Compare `metrics.edge_stretch_p99` and `metrics.edge_stretch_max` before and after changing the binding, using the same motion.

Missing required parameters and unknown fields raise an error; optional parameters fall back to defaults. Example configs are in `<repo_path>/test/vibe_motion_examples/*.json` (`male02_landing.json` is a complete humanoid).

## Reuse an existing motion clip

For an existing BVH or FBX clip, run `GenMotionOperator` with a Blender `bpy` Python runtime and `task_type="retarget"`. Pass `source_motion_path`, `target_mesh_path`, and the matching `target_rig_path` (`rig.txt` with skin weights).

The operator derives the bone mapping by default. Replay the exported FBX on the target character and check limb motion, left/right correspondence, and foot contact.

## Operators

Bind the root joint to a `trunk` part (use `rest` for a passive trunk). Pick one operator per part. `category` is one of `head`, `trunk`, `upper_limb`, `lower_limb`, `tail`. A time can be a number (a fraction of the duration by default), an event name, `phase.start` / `phase.end`, or `"1.25s"`, optionally with an offset such as `"jump.end-0.1s"`.

| Goal | Operator |
|---|---|
| Hold still | `rest` |
| Turn the trunk, head or tail by angle | `rotation` (pitch / twist / roll curves) |
| Point a bone along a direction or at a target | `aim` |
| Swing or raise an arm | `arm_arc` |
| Plant, step or coil a leg or other long limb (3+ joints) | `effector` (`keys` / `plants` / `gait`) |
| Cloaks, hair, tails with inertia | `spring` |
| Carry a prop or place it directly | `translate` |

Between two `plants` an `effector` target slides along the ground from one plant to the next. When the body leaves the ground (jump, flip), add `keys` in that gap with `"frame": "body"` so the feet travel with the body, e.g. a tuck at `"offset": [0, 0.5, 0.05]` (leg lengths, relative to the rest foot). Otherwise the legs stretch toward the floor and `failures` reports `ik_residual`.

`pole` sets the side a knee or elbow bends toward, in the axes of `pole_frame` (`root` by default, which only turns with the heading). If the body turns over during the motion (flip, roll, lying down), use `"pole_frame": "body"` so the bend side turns with the body.

## Troubleshooting

Look at the report first, then change the config accordingly.

| Symptom | Fix |
|---|---|
| `failures` contains `non_finite_motion` or `bone_length` | The `config` is wrong; check `skeleton` and the curve values. |
| Large `ik_max_residual` / `failures` has `ik_residual` | The target is out of reach: add airborne `keys` (see Operators), reduce the amplitude, widen `flexion` / `limits`, or check that `plants` do not conflict with the root motion. |
| Large `contact_foot_max_speed` | Check the stance windows. To keep walking speed, try `gait.anchor="mid"`, shorten the gait period, and lower `root.y` just enough to keep planted toes within reach. Replay the knees and feet. |
| Penetrates the ground | Raise `root.y`, or add `body_ground` to `refine` (needs a mesh). |
| A limb passes through the body | Add `collision` to `refine` (needs a mesh) and raise `iterations`. |
| Joint angles jump | Add `despike_degrees` / `sigma_frames` under `refine.smooth`. |
| A joint bends the wrong way | Point `pole` to the side the joint should bend toward (`"rest"` takes the bend of the bind pose) and keep `flexion` positive. If it only happens while the body is turned over, set `"pole_frame": "body"`. |
| Nearby body parts share weights | Try `skinning.gate` to limit influences by distance along the mesh surface (see `test_geodesic_gate_blocks_influence_across_air` in `test/test_vibe_rigging.py`). Use `skinning.part_bones` or `skinning.regions` for explicit bone assignments. |
| Skin still stretches near a joint | Pin vertices with known bone influences using `skin_constraints.anchors` and replay the same pose. For a detached piece that should move rigidly, use `skinning.component_rigid` with `component_max_fraction` sized to that piece. |

## Physical Plausibility

Notes on making the motion look physically right.

1. For landings and other contact with the ground, include physical cushioning; a hovering body should bob up and down slightly.
2. For punches and other power moves with no stated timing, make them fast and explosive, and let the body twist along with the striking limb to show force.
3. For flight, adjust the body posture: a dive is parallel to the ground, a hover faces forward and stays perpendicular to the ground.
4. For actions with recoil, such as firing, add the recoil shake.
5. For long limbs that spiral upward, design the motion path first so the flow line is smooth.

## External dependencies

When a task needs an external model, clone its repository from `operators/gen_motion/repo_links.txt` into the Git-ignored `third_party/` directory and write the adapter needed for that task.

- **Puppeteer** — Automatic rigging from a character mesh.
  1. Convert the mesh to `mesh.obj`. Run Puppeteer's `skeleton/demo.py` on that OBJ and save the predicted joint positions and hierarchy as `skeleton.txt`.
  2. Pass the skeleton and the same OBJ to `skinning/main.py`. Save its skeleton and per-vertex skin weights as `rig.txt`. Keep `mesh.obj` with it because the weights refer to that OBJ's vertex indices.
- **MoMask** — Human motion generation from a text prompt.
  1. Run MoMask's `gen_t2m.py` with `--text_prompt` and an optional `--motion_length` in frames (20 fps, `0` lets MoMask estimate the length).
  2. Save the foot-IK BVH as `motion.bvh` when available, otherwise use the raw BVH. For in-place motion, remove horizontal root translation. Keep the joint positions (`joints.npy`) or preview (`preview.mp4`) if needed and available.
- **CLIP** — MoMask uses CLIP when it needs to encode a text prompt.
