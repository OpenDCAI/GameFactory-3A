# Materials, lighting and effects

Use the current video's visible material cues and texture scale to author base
colour, roughness, metalness, normal detail, transparency and emission. Keep
materials independent of scene lights and camera exposure. Projected source
colour includes shadows, reflections and occlusion; identify it as baked
projection when used for diagnosis rather than treating it as recovered albedo.

Inspect UV stretch, seams, normals and material-region boundaries. Flat or planar
mapping may fit some surfaces and distort others. Derive region classification
from this input's geometry and appearance; do not transfer another scene's hue,
height thresholds or material proportions.

For colour or brightness errors compare neutral geometry, material labels and a
controlled-light view. Separate base colour from light direction, sky fill,
exposure, tone mapping and output colour space. Fix the identified cause rather
than compensating for geometry errors with light or camera changes.

Match shadow direction and softness, contact shadows, reflection response and
light changes from the source. Inspect water, glass, metal, particles and
transient effects separately. Keep effect geometry and timing independent of
background material so that flashes, smoke and moving light are not baked into
static scene textures.
