# Edit an existing 3D object

Use this guide for local surface repair, facial animation, hair or cloth motion, and independently moving parts. Keep the original mesh, UVs, and materials outside the edit. Identify the affected region, rest pose, and coordinate frame first.

| Need | Operation |
| --- | --- |
| Move a rigid part | Use `pose_mesh_part` with a separate part and the correct pivot: `anchor_transform @ local_transform`. |
| Animate a mouth, eyelids, hair, or cloth | Use `deform_mesh` with same-topology vertex offsets and an optional soft mask. Evaluate every pose from the rest mesh, not the previous frame. If lips are fused, rebuild the lip boundary and add a mouth interior before authoring the opening pose. |
| Pose an already bound mesh | Use `skin_mesh` with existing weights and joint matrices that include the inverse bind transforms. For new rigs, weights, or motion clips, see [Motion Generation](../motion/SKILL.md). |
| Replace a damaged surface | Use `replace_mesh_regions` with a face mask and aligned patches. If a closed surface needs section-based reconstruction, run `sample_sections` and `reconstruct_sections` with matching `depth_quantization`. Check patch boundaries; the operator does not weld seams or transfer UVs automatically. |

Pass the mesh arrays and operation-specific inputs to [`Edit3DObjectOperator.run()`](../../../operators/edit_3d_object/operator.py). The result's `edit_path` points to a JSON artifact, not a GLB or animation clip. For animation export, evaluate each pose, recompute invalidated normals and tangents, and export morph targets or drive the deformation in the engine. Check the rest and extreme poses for seams, clipping, and unintended movement outside the mask.

See the [Trailblazer face animation demo](../../../docs/demos/edit_3d_object/README.md) for a local face rebuild with mouth opening, blinking, and hair flutter.
