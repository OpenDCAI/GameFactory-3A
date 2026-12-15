# Refine the details of a realistic 3D environment

Make **{setting}** feel believable up close and in motion. Work in the engine. Preserve the layout, gameplay, collision, and art direction of existing scenes. If starting from scratch, establish a short playable route before detailing it.

Use any supplied project `{project}`, route `{route_and_actions}`, camera `{camera}`, asset constraints `{assets}`, areas `{zones}`, and performance budget `{target}`. Infer missing details.

## Inspect the route

Walk each area at gameplay speed. Save a baseline view where the player stops, turns, or interacts. Prioritize surfaces that fill the frame, objects within reach, and places where materials meet. Identify what looks artificial in each view before editing.

## Refine visible details

- **Construction.** Give exposed edges thickness and small bevels. Add joints, fasteners, and supports where parts meet. Seat posts, stones, and roots on the actual slope. Check for floating props and light leaking through seams.
- **Materials.** Match generated and imported assets using a real brick, board, or tile as a scale reference. Align wood grain with each board. Verify PBR channel packing, normal orientation, and roughness under grazing light. Break up visible tiling while preserving fine relief.
- **Weather and use.** Follow the paths of water, wind, and traffic. Darken stone below a drain, collect moss in sheltered joints, polish frequently touched handles, or expose worn steps beneath snow. Leave protected surfaces cleaner.
- **Vegetation and motion.** Grow plants from suitable soil or crevices. Vary density and age. Anchor roots and cloth ties while letting tips move with the wind. Keep the route and interactions clear.
- **Local lighting.** Ground objects with contact shadows. Preserve texture around bright lamps. Check that reflections meet their sources at the waterline and follow camera movement.

Use local assets, original geometry, or licensed downloads as appropriate. Optional sources include [czkk566/scene-library](https://huggingface.co/datasets/czkk566/scene-library) and [Poly Haven](https://polyhaven.com/license). Verify paths, licenses, and checksums.

## Compare and deliver

Rebuild and repeat the route. Compare unedited views at matching positions, angles, and fields of view. Check for shimmer, sliding textures, disappearing surfaces, blocked interactions, and frame-time spikes. Fix and retest.

Deliver the editable scene, launch command, asset sources or generation settings, and paired captures for each area. Note remaining issues. If requested, record and verify the full route.
