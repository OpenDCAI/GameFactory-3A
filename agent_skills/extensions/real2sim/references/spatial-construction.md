# Spatial construction

Use depth, camera and multiview estimates to resolve spatial questions in the
current input. Record source hashes, prediction array dimensions, frame indices,
image preprocessing, coordinate convention and scale. Check correspondences
between source frames and cached predictions before reusing them.

Intrinsics describe processed-image pixels; apply the corresponding resize/crop
transform when comparing original pixels. Extrinsics may be world-to-camera
rather than camera-to-world. Apply the same world transform to cameras and
geometry. Compare exported point projections numerically to catch convention
errors, then independently inspect source/candidate landmarks and apparent scale.

Analyze confidence, depth discontinuities, sky, moving subjects, HUD, reflections
and newly exposed surfaces before aggregation. Separate dynamic subjects from
the static environment. Masks remove observations; they do not recover geometry
behind an occluder. A single backprojected depth map is a visible surface, while
multiple views need alignment and consistency checks before fusion.

Choose how to represent the scene from coverage and structure. Continuous
ground/terrain and separately placed objects are useful when predicted surfaces
are fragmented. The agent may fit planes, remove spikes, split objects,
retopologize, fill holes and rebuild unreliable regions, including the entire
final mesh. No retained-triangle fraction is required. Record how predictions
influenced the final spatial decisions and identify authored completion.

Select voxel size, depth cuts, component filtering and meshing radii using the
current input's scale, confidence and point spacing. A small connected component
can be a meaningful object. Gaussian splats and point clouds are different
representations; use an actual surface exporter to obtain a triangle mesh.

Inspect neutral surfaces, alternate views and the full source camera trajectory.
When moving the camera reveals a hole, construct supported completion and check
it again. A restricted camera can diagnose coverage but does not reproduce a
larger source move. Distinguish unobserved surfaces from surfaces that have not
yet been constructed; missing observations can still support plausible authored
completion, explicitly labelled as inference.
