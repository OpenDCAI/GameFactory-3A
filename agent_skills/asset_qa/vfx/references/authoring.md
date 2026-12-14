# Writing trees for the extended executor

`engine/ue_render_agent/tree_compile_agent.py` is a copy of `engine/ue_render/tree_compile_b.py` with a set of extra
tree features behind switches. The dataset videos were rendered without them. Run it with

    python run_trees.py --ue <UnrealEditor-Cmd.exe> --trees <folder> --out <folder> --preset extended

The preset turns on `VFX_EXEC_V2`, `VFX_SCREEN`, `VFX_CARD_ENV_END` (cards fade out when their envelope ends),
`VFX_PARTICLE_LOOK`, `VFX_NIAGARA`, `VFX_AGENT_EXT`, `VFX_AGENT_EXT2`, `VFX_AGENT_EXT3`, `VFX_AGENT_EXT4` and `VFX_ASSET_SLOT`. Trees stay valid schema 4.3: every extension is written in fields the schema leaves free (`params`,
`meta`, `assets`).

**Tree code runs on your machine.** `draw:` textures and `gen:` cards (below) are Python code inside the tree. Before
compiling, `run_trees.py` runs each one in a separate `python -I` process with a 20 s limit. This is not a sandbox: the code
has your user's permissions. Only run trees you trust.

After each run, read `reports/<id>.report.json`. It lists what every element became, which texture each `bank:` / `flip:`
reference resolved to, and every degraded element with the reason. `summary.json` collects the degraded elements and the
`draw:` / `gen:` code that failed.

Not in this package: the `fx:` mesh library and an extra texture and flipbook set that the extension was developed with.
A reference to them is reported as degraded: an element with an `fx:` mesh keeps a stand-in primitive (a sphere for
`asset_mesh`) whose longest side is the carrier `scale` in metres, and a missing `bank:` / `flip:` class is replaced by a
shipped one (section 5).

Coordinates are the tree's (Unity) metres: y up, +x towards the left of the frame, +z into the frame. At the default camera
about 3.8 m across and 2.6 m above the ground are visible.

## 1. Structure words the executor implements

The schema enumerations are wider than what the executor draws. Words outside this list are ignored and reported as degraded.

| Field | Implemented values |
|---|---|
| `spawn.topology[].technique` | arc_circle, box, bundle, cone, cylinder, hemisphere, line, mesh_surface, point_cache_form, ring_stack, sequential, single_placement, sphere, spline_trajectory, stroke_set, torus |
| `spawn.rates[].technique` | burst, constant, event_driven, periodic_burst |
| `motion[].technique` | conform_to_target, drag, flow_along_spline, force, gather_scatter, orbit, projectile_arc, reveal_progress, transform_curve, tumble, turbulence, vat_baked, velocity_direction |
| `carriers[].topology` | billboard, decal, light, mesh, point, strip |
| `carriers[].appearance.techniques[].technique` | color_ramp, dissolve, distortion, flicker, flipbook, fresnel, iridescent, noise_mask, polar_sweep, posterize, uv_scroll, wetness |
| `phase.trigger` | burst, event, loop |
| `elements[].kind` | omit, `particle` or `mesh` for ordinary elements; `screen` for the screen layer (section 12) |

## 2. What the extension adds

Base extension (`VFX_AGENT_EXT`):

- Splines (`spline_trajectory`, strips along a spline): any number of control points (two or more). The curve passes
  through all of them (centripetal Catmull-Rom, sampled evenly by arc length).
- Several `spawn.rates` entries each take effect, e.g. a burst followed by a constant stream. An entry with `"at": <seconds>`
  fires at that time.
- `mesh_surface` / `skinned_surface` spawn from the real surface of the `human_dummy` mesh, not a capsule.
- `carriers[].bindings.facing = mesh_orientation` faces along the surface normal. `orientation.up = world` means `world_up`.
- Mesh particles may exceed 600; they are split into groups, up to 2000 per element (each is a mesh actor). Above that the
  element is capped and the report says so. For thousands of sparks or dust specks use billboards (up to 4000).
- Carrier topology `sphere` means mesh + `params.primitive = sphere`.
- On billboards: dissolve, flicker, uv_scroll, distortion, posterize, fresnel, reveal_progress (appear / dissolve),
  projectile_arc (the group flies along the arc, cards staggered into a trail), gather_scatter, tumble, iridescent.
- On meshes (single and particles): velocity_direction, force.gravity, turbulence, gather_scatter, tumble, iridescent.
  On strips: transform_curve (grow / spin / pulse around the strip centre), orbit, projectile_arc, turbulence,
  velocity_direction, force.
- `envelope.cycle` shorter than the clip replays the element once per cycle, on meshes, strips, lights and billboards.
- `conform_to_target {target: human_dummy or the id of a mesh element}` spawns on the target's real surface and keeps
  particles on it.
- `flow_along_spline`: on strips the texture flows along the strip (`speed`); on billboards and meshes each instance
  moves along the path (`duration` in seconds to cover the path, or `speed` in m/s; `delay`; `stagger` between instances;
  `mode: once` to stop at the end, looping otherwise). The path is the motion's own `control_points` (two or more, metres),
  or the element's `spline_trajectory`.
- `lighting` `simple_lit`, `simple_lit_translucent`, `specular_color` and `translucent` on meshes and strips are drawn lit.
  `lighting: distortion` makes a transparent surface that refracts the background (water ball, glass, heat shell); its
  strength comes from the distortion technique, colour and fresnel only tint the rim.
- `polar_sweep`: `{mode: angular | radial, duration}` sweeps in over time; `{rate: turns/s, amount}` rotates a sweep.
  Works on billboards, meshes and strips. On a mesh, `mode` alone only samples the texture in polar coordinates (discs do
  this by default) and does not move; add `duration` or `rate`. `scroll` and `texture` inside polar_sweep are used too.

Second set (`VFX_AGENT_EXT2`):

- Spin a number of turns and stop: `transform_curve {spin_turns, spin_duration, spin_delay, spin_ease: ease_out | ease_in
  | linear | ease_in_out}`. Accelerating flight: `projectile_arc {ease: ease_in | ease_out | linear}`. Accelerating drift:
  `transform_curve {drift: [x, y, z], drift_accel: m/s²}`.
- A body of fixed length travelling along a path (snake, dragon, school of fish): on a billboard element,
  `flow_along_spline {control_points, duration, body_length: 0–1 of the path, head_start: 0–1, mode: once}`. The cards
  line up along that stretch and follow the head; they disappear past either end. List the points in travel order.
  For a card element `envelope.appearance` is the fade-in time; use ≤ 0.05 for full brightness on arrival.
- `reveal_progress {direction: reverse}` reveals from the other end (strips) or with U reversed (planes, meshes).
- Mesh texture tiling and offset: `tile: [u, v]`, `offset: [u, v]` in the uv_scroll or noise_mask params.
- Billboard count is taken as written (1 means one card). Cards start in the spawn area instead of flying in from the
  origin during the first 0.3 s.
- Fire and smoke billboards are no longer swapped for Niagara templates; set `carriers[].params.niagara = true` to ask
  for one.
- Point-cloud billboards (`point_cache_form`) follow the element's `phase.envelope`.
- `appearance.lighting = lit` on billboards is approximated: brighter on the side facing the main light, plus ambient. The
  report marks it as approximate.
- Custom material parameter slots: `custom_material {hlsl, textures: {name: "bank:…" | "flip:…" | path}, scalars: {name:
  value}, vectors: {name: [r, g, b]}}`; use the names directly in the HLSL. Mesh and billboard versions both have them.

Default quality (`VFX_AGENT_EXT3`, nothing to write): translucent and additive elements fade where they meet the ground or
the character (soft particles); if a tree has no light element, bright additive core / burst elements get a point light of
the same colour that follows their envelope; bloom is on. Write your own light element for a specific colour, position or
timing (then no light is added).

Decals and character surface effects (`VFX_AGENT_EXT4`): sections 9 and 10.

Defaults to remember: a billboard without a texture uses the ink-stroke shape; billboards get a 0.08 UV wobble;
`envelope.curve` defaults to `ease_out`.

## 3. What changes the picture on each carrier

✓ = writing it changes the picture, ✗ = no visible change. ✓ only means the picture changed, not that it looks as intended;
check the report and the video.

| Feature | Billboard | Single mesh | Mesh particles | Strip |
|---|---|---|---|---|
| color_ramp (+ color_to), dissolve, distortion (texture warp), flicker, fresnel, iridescent, noise_mask, polar_sweep (with duration / rate), posterize, uv_scroll, wetness | ✓ | ✓ | ✓ | ✓ |
| envelope.cycle | ✓ | ✓ | ✓ | ✓ |
| lighting = distortion (background refraction) | ✗ | ✓ | ✓ | ✓ |
| lighting = lit / simple_lit / translucent | ✗ | ✓ | ✓ | ✓ |
| conform_to_target, flow_along_spline (with a path), force, gather_scatter, orbit, projectile_arc, reveal_progress, tumble, turbulence, velocity_direction.up | ✓ | ✓ | ✓ | ✓ |
| transform_curve grow / pulse / spin | ✓ | ✓ | ✓ | ✓ |
| appearance.params.color_to (colour over life) | ✓ | ✓ | ✓ | ✓ |

Billboards are self-lit sprites: they take no lighting (beyond the approximation above) and do not refract. Use a lit mesh
for paper or debris that should catch light, and the screen layer's `heat_haze` for air distortion.

## 4. Limits

- `spawn.topology` `signed_distance_field` / `depth_buffer` fall back to random points in a sphere. `point_cache_form` has
  a real point-cloud shape only on billboards.
- `point` carriers with `box` / `arc_circle` topology are not handled; use small billboards.
- `flow_along_spline` without a path (no `control_points`, no `spline_trajectory`) cannot move along anything; the report
  says so.
- Mesh particles: at most 2000 per element.
- `lighting` `volumetric`, `decal_surface` and `shader_graph` are not supported (drawn unlit).
- The character mesh is static; effects that follow a character animation are posed on the static mannequin.

## 5. Assets

**Textures** go in texture parameters (`appearance.techniques[].params.texture` and the like) as `"bank:<class>"` (the
executor picks one), `"bank:<class>#<n>"` (a fixed entry) or `"bank:<class>{attr:value,...}"` (filter by attributes; an empty
filter falls back to the whole class). Bare file names or ids are not resolved; a path to your own PNG is used as is.
Attributes: `density` dense / medium / sparse, `edge` hard / mid / soft, `form` elongated / mid / round.
A class that is not in the tables below (texture or flipbook) is replaced before compiling, and the report lists the
replacement as degraded: a few known names go to a close class (`cloud_noise` to a cloud-like `noise_tile#n`,
`ring_burst` to a soft ring `glow_point#0`, `smoke_explosion` to `explosion`, ...); any other name becomes the soft
cloud noise `noise_tile#84` in a custom material's texture slot or a `uv_scroll` / `distortion` / `dissolve` texture,
the soft disc `glow_point#22` as a card shape or mask, and `smoke_puff` as a flipbook.

| Class | Content | Entries |
|---|---|---|
| glow_point | round soft glow, light dot | 51 |
| flare_star | star flare, lens flare with spikes | 32 |
| spark_splash | splashing sparks, specks | 49 |
| slash_arc | slash arc, swing trail | 48 |
| magic_circle | magic circle, ring of runes | 50 |
| rune_glyph | rune, glyph, emblem | 50 |
| radial_burst | radial rays, impact spokes | 41 |
| swirl | vortex, spiral | 49 |
| smoke_wisp | smoke, wisps, cloud | 50 |
| streak_bar | long thin light bar | 51 |
| noise_tile | seamless noise, tileable | 147 |
| pattern_deco | decorative pattern; also `form` aurora / bolt / chain / vine, `tile: strip` | 56 |
| object_shape | object silhouette | 49 |
| ring_thin | thin ring, ring band | 55 |
| albedo_image | colour image used as colour (card faces, pictures); fixed entries only (`#n`) | 21 |

**Flipbooks** (`"flip:<class>"`, alpha shapes, grid and frame count come from the bank): put it in the noise_mask texture
of a billboard (the card shape) and add a `flipbook` technique for `fps`; card size is `carriers[].params.size` (metres).
Classes: fire_flame (23), smoke_puff (20), explosion (8), ash (8, fixed entries only), buff_magic (5), spark_trail (4),
dust_cloud (1).

    "techniques": [{"technique": "noise_mask", "params": {"texture": "flip:explosion"}},
                   {"technique": "flipbook", "params": {"fps": 24}}]

**Prop meshes**: `{"kind": "mesh", "ref": "<id>"}` in `elements[].assets`, with `carriers[].params.primitive =
"asset_mesh"`. Ids: firewood_pile, flag_bar, genie_lamp, human_dummy, magic_crystal, meteor_rock, potion_bottle,
scroll_roller, spell_book, volcano_cone.

**The character.** `human_dummy` is a 1.75 m mannequin. A tree that needs a character adds it as an environment element:

    {"id": "mannequin", "role": "environment", "kind": "mesh", "space": "local",
     "phase": {"trigger": "loop", "envelope": {"start": 0.0, "appearance": 0.1, "climax": 0.1, "sustain": 5.0,
               "dissipation": 0.1, "curve": "ease_out", "cycle": 0.0}},
     "spawn": {"rates": [{"technique": "burst", "count": 1}],
               "topology": [{"technique": "single_placement", "params": {"position": [0.0, 0.0, 0.0]}}]},
     "motion": [],
     "carriers": [{"topology": "mesh",
                   "appearance": {"lighting": "lit", "blend": "alpha", "techniques": [], "params": {"keep_asset_material": true}},
                   "params": {"primitive": "asset_mesh", "scale": 1.75, "ground": true}}],
     "assets": [{"kind": "mesh", "ref": "human_dummy", "available": true, "meta": {}}]}

It stands at the origin facing +x (the left of the frame). Effects that emit from the body reference `human_dummy` in their
own `assets` or in `conform_to_target`.

**Camera**: tree parameters `camera_distance_m`, `camera_height_m` and `camera_target_m` (the dataset trees mostly use
4.6–5.0 m, 1.35–1.5 m and `[0, 1, 0]`).

**Asset slot** (`VFX_ASSET_SLOT`): material or shape a tree cannot express can be built as an Unreal asset first and
plugged into the tree through `element.assets`:

- `{"kind": "mesh", "ref": "/Game/<folder>/SM_x", "meta": {"scale_mode": "longest_m" | "native"}}` replaces the element's
  static mesh. `longest_m` (default): `carriers[].params.scale` is the longest side in metres; `native`: asset size × scale.
- `{"kind": "material", "ref": "/Game/<folder>/M_x", "meta": {"time_mpc": "/Game/<folder>/MPC_x", "time_param": "T",
  "time_offset": 0.0, "time_rate": 1.0}}` replaces the material of all the element's meshes; the sequence keys the
  material parameter collection linearly (tree clock × rate + offset) so the asset follows the tree's timeline.
  `kind: material` is specific to this executor (schema 4.3 has no material asset kind).
- Colour atlas on billboards: `{"kind": "flipbook" | "texture", "ref": "<PNG path>", "meta": {"channels": "rgba", "cols":
  8, "rows": 4, "fps": 16, "oneshot": false, "gain": 2.7, "opacity": 1.0}}`. Colour comes from the atlas rgb (stored
  sRGB), shape from its alpha; position, count, motion, life and envelope still come from the tree. Brightness =
  `appearance.params.intensity` × `gain`; `opacity` scales each card.
- Keyframed cards: `{"kind": "point_cache", "ref": ..., "meta": {"format": "card_keys", "file": "<json>"}}`, the format
  `gen:` writes (section 8).

Import your own assets into `ue_project/Content/<folder>` before referencing them.

## 6. Custom textures (`draw:`)

When no texture class fits (yin-yang, a specific rune, cracks, poison veins, a card face, an object outline), draw a mask:

1. In the `assets` of the element that uses it: `{"kind": "texture", "ref": "draw:<name>", "meta": {"size": 512, "draw":
   "<python code>"}}`
2. Reference it from a texture parameter: `{"technique": "noise_mask", "params": {"texture": "draw:<name>"}}` (also the
   texture of dissolve / uv_scroll, or `custom_material.mask`).

The code gets `np` (numpy), `size`, `x` / `y` (a −1..1 grid, y up, x right), `r` / `theta` (polar), `fbm(x, y, octaves=4,
seed=0, scale=4.0)` (0..1 fractal noise) and `smoothstep(a, b, v)`, and must assign `img`: a (size, size) greyscale in 0..1.
White is opaque, black transparent; colour still comes from `appearance.params.color` / `color_to`. numpy and the standard
library only, 20 s. If it fails, the texture falls back to `bank:noise_tile` and the error is listed in `summary.json`.

    yin-yang:  disk = r < 0.95; top = (x**2 + (y-0.475)**2) < 0.475**2; bot = (x**2 + (y+0.475)**2) < 0.475**2
               yang = ((x < 0) | top) & ~bot; img = disk * yang.astype(float)
    cracks:    n = fbm(x, y, octaves=5, seed=3, scale=3.0); img = smoothstep(0.02, 0.0, np.abs(n - 0.5)) * (r < 0.95)

Combine with dissolve / reveal_progress to make the pattern appear, spread or fade over time. Billboards read the texture as
their shape, but small cards make a pattern unreadable; for a pattern that must be seen, use a mesh (`primitive` plane /
disc) or larger cards.

## 7. Custom material

Elements whose look depends on the material (glow, energy, glass, ice, water, lava, magic light, translucent bodies, smoke
and fire puffs) usually look better with a custom material than with the default material and a bank texture. Write it in
`carriers[].appearance.params.custom_material` (under `params`; directly under `appearance` it fails schema validation):

    {"blend": "additive" | "alpha" | "masked" | "opaque", "lighting": "unlit" | "lit",
     "emissive": "#rrggbb", "emissive_intensity": 2.0, "opacity": 0.8, "mask": "bank:<class>" | "draw:<name>",
     "scroll": [u, v],                      mask scroll in UV per second
     "fresnel": {"power": 3.0, "color": "#rrggbb", "intensity": 1.5},
     "base_color": "#rrggbb", "roughness": 0.4, "metallic": 0.0,       used with lighting = lit
     "textures": {...}, "scalars": {...}, "vectors": {...},          extra inputs, see section 2
     "hlsl": "<optional HLSL that rewrites em (float3 emissive) and op (float opacity) before output>"}

On meshes (single and particles) and strips the HLSL has `uv`, `TreeTime` (seconds), `env` (envelope 0..1), `m` (mask
value), `Fres` (fresnel 0..1), and `em` / `op` (emissive already multiplied by intensity, and opacity). The custom material
replaces the element's appearance chain (color_ramp, dissolve, flipbook no longer apply; write them in the HLSL if needed).
The mask multiplies both emissive and opacity by default; disc and ring primitives are cut round automatically. `col`,
`a`, `prog` and `idx` do not exist on meshes; using them fails the material, and the report shows "undeclared identifier".

On billboards it replaces only each card's final colour and opacity; motion, life, the shape texture (noise_mask /
flipbook, or the mask if neither is written) and dissolve / flicker / reveal still apply. The HLSL has `uv` (0..1 in the
card), `TreeTime`, `env`, `m` (card shape), `Fres` (distance from the card centre 0..1), `a` (current opacity: shape ×
envelope × life), `col` (color → color_to over life; the emissive colour when `emissive` is not set), `idx` (random 0..1 per
card) and `prog` (life progress 0..1). `lighting = lit` has no effect on cards (no normals). Fire / smoke / spark cards with
a custom material are never swapped for Niagara templates.

Cards and planes are squares: wherever `em` (additive) or `op` (alpha) is not zero at the border, the square edge shows.
Let a soft-edged mask (`glow_point`, a flipbook, a `draw:` shape) or the HLSL take both to zero toward the border, for
example `float r = saturate(1.0 - 2.0 * length(uv - 0.5)); em *= r; op *= r;`. A tileable `noise_tile` fills the whole
square: use it to break up a shape, not as the shape.

Fades still follow `phase.envelope`; motion, scale and position are unchanged.

    glass shell (mesh)   {"blend": "alpha", "emissive": "#9fd8ff", "emissive_intensity": 0.6, "opacity": 0.15,
                          "fresnel": {"power": 4, "intensity": 2.5}}
    lava (mesh)          {"blend": "masked", "lighting": "lit", "base_color": "#2a0a00", "emissive": "#ff5a00",
                          "emissive_intensity": 4, "mask": "draw:lava_cracks", "scroll": [0.05, 0.02],
                          "hlsl": "op = 1.0; em *= 0.6 + 0.4 * sin(TreeTime * 3.0 + uv.x * 12.0);"}
                         (fully opaque surface with only the cracks glowing: set op to 1 in the HLSL)
    flame (cards)        {"blend": "additive", "emissive_intensity": 3.0,
                          "hlsl": "em = lerp(float3(1.0, 0.5, 0.1), float3(0.7, 0.07, 0.01), prog) * 1.8 * (1.0 - 0.5 * prog); op = a * (1.0 - prog);"}
                         (orange at birth, dark red and fainter at death; additive cards pile up, so keep each card
                         saturated and not too bright or the stack turns white)
    smoke (cards)        {"blend": "alpha", "emissive": "#8a8f96", "emissive_intensity": 1.0, "opacity": 0.35,
                          "hlsl": "em *= 0.8 + 0.4 * (1.0 - uv.y); op *= smoothstep(0.0, 0.2, prog) * (1.0 - prog);"}
                         (the brightness of alpha smoke is its emissive colour; a dark colour gives black blobs)
    energy dots (cards)  {"blend": "additive", "emissive": "#7fe8ff", "emissive_intensity": 4.0,
                          "fresnel": {"power": 2, "intensity": 2, "color": "#ffffff"},
                          "hlsl": "em *= 0.7 + 0.3 * sin(TreeTime * 9.0 + idx * 6.28);"}

Recipes for common particle materials (write them into `hlsl`):

- Soft smoke / dust / cloud cards (alpha): `"mask": "flip:smoke_puff"` or `"bank:smoke_wisp"`,
  `"hlsl": "float k = pow(m, 1.6); em = col * k * 1.2; op = a * k * (1.0 - 0.6 * prog);"` (the power tightens the puff, so
  it neither turns grey nor shows the square card).
- Dissolve with a glowing edge (meshes, strips, cards): `"mask": "bank:noise_tile"`,
  `"hlsl": "float t = 1.0 - env; float e = smoothstep(t - 0.06, t + 0.06, m); float edge = e - smoothstep(t + 0.02, t + 0.14, m); em = em * e + float3(1.0, 0.55, 0.15) * edge * 5.0; op = e;"`
  (as env falls from 1 to 0 the dark parts of the noise burn through first, with an orange rim).
- Two scrolling layers (energy bodies, shields, light pillars): `"textures": {"N": "bank:noise_tile"}`,
  `"hlsl": "float n1 = Texture2DSample(N, NSampler, uv * 1.0 + float2(TreeTime * 0.25, 0.0)).r; float n2 = Texture2DSample(N, NSampler, uv * 1.7 - float2(0.0, TreeTime * 0.18)).r; float f = saturate(n1 * n2 * 2.4); em = em * (0.4 + f * 2.5); op = 0.25 + f;"`
- Fresnel energy shell (mesh, additive): `"fresnel": {"power": 3.0, "intensity": 2.0}`,
  `"hlsl": "em *= 0.85 + 0.15 * sin(TreeTime * 5.0); op = Fres;"`
- Recolour a colour image: `"textures": {"C": "<PNG path or bank:albedo_image#n>"}`,
  `"hlsl": "float3 t = Texture2DSample(C, CSampler, uv).rgb; float g = dot(t, float3(0.3, 0.59, 0.11)); em = g * float3(0.3, 0.8, 1.0) * 3.0; op = g;"`
- Strip or trail fading along its length: `"mask": "bank:streak_bar"`, `"scroll": [0.6, 0.0]`,
  `"hlsl": "op = m * (1.0 - uv.x); em = em * m * 2.0;"`
- Flickering lightning: `"mask": "bank:pattern_deco{form:bolt}"`,
  `"hlsl": "float on = step(0.45, frac(TreeTime * 13.0)); em = em * 4.0 * on; op = m * on;"` (on cards, offset the phase
  with `idx`: `frac(TreeTime * 13.0 + idx * 3.7)`).
- Black-body colour (fire, lava, red-hot metal): `"hlsl": "float T = env * (1.0 - 0.7 * prog); em = lerp(float3(0.9, 0.08, 0.0), float3(1.0, 0.85, 0.55), pow(T, 2.0)) * (1.0 + 3.0 * T); op = a;"`
- Refraction (SceneTexture) is not available in custom materials: use the screen layer's `heat_haze` for heat, and the
  distortion technique + fresnel for glass or water balls.

## 8. Program cards (`gen:`)

Figurative shapes and motions with structure (a dragon, snake or school of fish swimming along a curve; a paper crane,
blade, sword or shield with its own shape and path; a segmented skeleton; a tidy array; parts appearing on a designed
schedule) are hard to build from emitters and motion techniques. For such an element, a short piece of code computes where
each card is, which way it points and how big it is at every frame; the executor plays it back exactly.

1. Write the element as usual: `carriers[0].topology = "mesh"`, `params.primitive = "plane"`; the appearance (colour,
   texture, custom_material) is shared by all its cards. Parts with a different colour or texture go into separate
   elements (e.g. dragon_body, dragon_head, dragon_spikes). `phase.envelope` covers the whole time span.
2. Add to its `assets`: `{"kind": "point_cache", "ref": "gen:<name>", "meta": {"format": "card_keys", "gen": "<python code>"}}`.

The code (numpy and the standard library, 20 s) gets `np`, `math`, `fps` (30), `n_frames` (90), `T` (3.0 s),
`smoothstep(a, b, v)`, `lerp(a, b, u)`, `fbm1(t, seed=0, scale=2.0)` (0..1 1D noise), `along(points, u)` (point at arc-length
fraction u on a polyline `[[x, y, z], ...]`), `catmull(points, u)` (point on a smooth curve through the points), `aim(dx, dy)`
(roll angle in degrees that points the card's top edge along the screen direction (dx towards the left, dy up)),
`sim(...)` and `trail(...)` (below). It must assign `cards`, a list of dicts:

| Key | Value |
|---|---|
| shape | "plane" (default: camera-facing quad, top edge up the screen), "sphere", "cube", "cone", "cylinder" |
| size | [width, height] in metres (plane) or one number (diameter / edge of other shapes) |
| pos | [[t, x, y, z], ...] position keys (seconds, metres, tree coordinates; linear between keys, so key every frame for smooth motion: `for f in range(n_frames + 1): t = f / fps`) |
| rot | optional [[t, roll], ...] rotation in the screen plane (degrees; use `aim` along the path tangent), or [[t, roll, pitch, yaw]] |
| scale | optional [[t, s], ...] multiplier on size (grow, shrink, breathe) |
| life | optional [t0, t1]: visible only in this interval (staged appearance, a bolt that flashes on and off) |

Limits: 600 cards, 200 keys per card and channel. If the code fails or exceeds them, the asset is removed, the element is
drawn as written without it, and the error is listed in `summary.json`.

    36 dragon segments swim down a curve to the ground, head first, entering one by one:
    P = [[1.7, 3.3, 0.7], [1.1, 2.7, 0.35], [0.75, 2.0, 0.1], [1.05, 1.2, -0.05], [1.0, 0.1, 0.0]]
    cards = []
    for i in range(36):
        pos, rot, t_in = [], [], None
        for f in range(n_frames + 1):
            t = f / fps; u = smoothstep(0.15, 1.8, t) - i * 0.028
            if u < 0: u = 0.0
            elif t_in is None: t_in = t
            p = catmull(P, u); q = catmull(P, min(u + 0.01, 1.0))
            pos.append([t, p[0], p[1], p[2]]); rot.append([t, aim(q[0] - p[0], q[1] - p[1])])
        k = 1.0 - 0.6 * i / 35.0
        cards.append({"shape": "plane", "size": [0.26 * k, 0.34 * k], "pos": pos, "rot": rot, "life": [t_in or 0.0, 1.83]})

Use ordinary elements for what they can do (a fire, random light dots, a beam); program cards are for the shaped part.
With a custom material, cards also have `idx` (position in the list, 0..1), `prog` (progress through the card's `life`),
`col` and `a`. A camera-facing plane has `Fres` ≈ 0, so compute a rim from `uv` (e.g. `pow(abs(uv.x - 0.5) * 2, 2)`). The
custom material replaces noise_mask, so put the shape in `custom_material.mask`. A thin texture (streak_bar) turns a body
into a line; bodies and heads need `glow_point{form:elongated}` or a `draw:` silhouette. Metal (sword, shield):
`{blend: opaque, lighting: lit, base_color, metallic: 1, roughness: 0.2–0.3}` on cube / cone / cylinder / sphere.

**Particle physics.** `cards = sim(...)` returns cards that each fall, drag, swirl and bounce, for sparks, debris, rain,
leaves, embers, snow (add a second set with `+=`, or edit size / rot per card):

    sim(n=100, origin=(x, y, z), spread=0.0 or [sx, sy, sz], direction=(0, 1, 0), cone_deg=30, speed=(min, max) m/s,
        gravity=-9.8 (positive rises: smoke, hot air), drag=0.5 (per second, proportional to speed),
        curl=0.0 (curl noise; 0.3–1 is plenty), vortex=0.0 (tangential speed around the vertical axis through origin, m/s;
        with pull = centripetal acceleration ≈ vortex² / radius), ground=None (a height such as 0.0 makes them bounce),
        bounce=0.4, friction=0.6 (horizontal damping on landing), t0=0.0 (first birth), stagger=0.0 (last birth after the
        first, seconds), life=(min, max) s, size=0.1 or [w, h] m, scale_end=None (end multiplier: 0 shrinks away, 3 grows),
        shape="plane", spin=0 (deg/s), seed=0, keys=16)

    sparks spraying from a hit point, bouncing on the ground, tails along the flight direction:
    cards = sim(n=200, origin=(0.3, 1.2, 0), direction=(1, 0.6, 0), cone_deg=55, speed=(2.5, 6), gravity=-9.8, drag=0.9,
                curl=0.3, ground=0.0, bounce=0.45, t0=0.3, stagger=0.08, life=(0.8, 1.8), size=[0.05, 0.12], scale_end=0.15, seed=3)
    for c in cards:
        p = c["pos"]; c["rot"] = [[p[i][0], aim(p[i+1][1] - p[i][1], p[i+1][2] - p[i][2])] for i in range(len(p) - 1)]

    embers spiralling slowly upwards around the character:
    cards = sim(n=70, origin=(0, 0.9, 0), spread=[0.35, 0.2, 0.35], speed=(0.2, 0.5), gravity=0.6, drag=0.4, curl=0.5,
                vortex=0.9, pull=0.8, t0=0.5, stagger=0.6, life=(1.4, 2.4), size=0.06, scale_end=0.0)

**Trails.** `cards = trail(head, n_seg=12, lag=0.04, width=0.08, length=0.25, taper=0.4)`: `head` is the head's position keys
`[[t, x, y, z], ...]`; it returns n_seg cards that lag behind, face the direction of motion and thin out towards the end
(projectile trails, blade light, a wing's streak). Add the head as one more card or a separate element.

    head = [[f/fps, 1.6 - 1.6*(f/fps), 1.0 + 1.2*math.sin(math.pi*f/fps/2), 0] for f in range(61)]
    cards = trail(head) + [{"shape": "plane", "size": 0.18, "pos": head}]

## 9. Ground decals

Burn marks, cracks, magic circles, blood, ice, landing rings: a layer lying on the ground. Write it as its own element with
carrier topology `decal`, positioned by `spawn` `single_placement.position` (y = 0):

    carriers[0] = {"topology": "decal",
                   "appearance": {"techniques": [{"technique": "noise_mask", "params": {"texture": "bank:magic_circle"}}],
                                  "params": {"color": "#ff9a3c", "intensity": 3}},
                   "params": {"size": 2.2, "rotation": 0, "rot_speed": 25, "expand_from": 0.25, "opacity": 1}}

The texture can be `bank:<class>` or `draw:<name>` (draw cracks and burn marks yourself). `size` is the diameter in metres,
`rot_speed` degrees per second, `expand_from` the starting scale when it appears. Brightness and visibility follow
`phase.envelope`. Burn mark: dark red, intensity 0.6; magic circle: intensity 3 with rot_speed. Decals project onto the
ground, props and the character's feet; for a disc in the air use a mesh.

## 10. Effects on the character's surface

Dissolve, freezing, petrification, burning, invisibility or a rim light that sits on the character: write a mesh element
with its material as usual (fresnel, dissolve, reveal_progress, noise_mask, custom_material, colour) and add
`carriers[0].params.overlay_target = "human_dummy"` and `motion: [{"technique": "conform_to_target", "params": {"target":
"human_dummy"}}]`. The executor applies the material as a shell on the mannequin's surface (its own look stays underneath);
visibility follows `phase.envelope`. Intensity 1–2 is enough (3 overexposes the whole body); for a rim only use fresnel
with low intensity, for a pattern give a noise_mask texture.

    ice-blue rim light revealed from the feet up:
    appearance {blend: additive, techniques: [{fresnel, params: {power: 2.5, strength: 1.5}},
                {noise_mask, params: {texture: "bank:noise_tile"}}, {reveal_progress, params: {mode: "appear", direction: "up"}}],
                params: {color: "#9fe0ff", intensity: 2.5}}

`overlay_target` can also be the id of a mesh element in the tree (an effect on a prop or a rock).

## 11. Layering

Rich effects usually have 7–15 layers, each doing one thing, with staggered timing: flash shortest (0.25–0.4 s), core
0.6–1.2 s, smoke 1.2–1.5 s, sparks and debris up to 3 s, decals 3–4 s, lights 0.6–1.5 s.

- **Explosion / hit**: ① flash, 2–3 additive cards (1.5–8 m, 0.25–0.6 s, one large, one small) ② core (disc mesh with a
  polar_sweep-rotated radial texture, or a `draw:` ray pattern; 0.6–1.2 s) ③ dark base (alpha black cards darkening the
  centre for 0.7 s, for contrast) ④ shock ring (ring or hoop mesh growing 0.3 → 2 m over 0.5–0.7 s) ⑤ refraction ball
  (sphere mesh, `lighting: distortion`, growing and vanishing over 0.3–0.85 s) ⑥ screen layer radial_blur / shockwave
  0.5 s ⑦ sparks (`sim`: speed 3–8, drag 0.8–1.5, curl 0.3, ground bounce, life 1–3 s) ⑧ debris (`sim` cards or mesh
  particles with gravity and ground; `meteor_rock` for rocks) ⑨ smoke, 2–3 alpha cards (smoke_wisp, 5–7 m, 1.2–1.5 s,
  growing while fading) ⑩ light 0.6–1.5 s ⑪ decal (burn mark or cracks, 3–4 s). A small hit drops ④⑤⑧⑪ and keeps
  ①②⑦⑩ plus a decal.
- **Projectile + hit**: a glow card and a light at the head, three trails (strips along the path: a thin bright core
  3–5 cm, a main band 30–75 cm with a scrolling texture, a wider faint back band), sparks behind (`sim` with curl); at
  the target switch to the hit recipe.
- **Slash**: an arc mesh (`primitive: arc`) or plane with `bank:slash_arc`, uv_scroll and dissolve (0.3–0.5 s), two flash
  cards at the start, a thin bright core strip, a few sparks.
- **Casting / magic circle / healing / charging**: ① ground circle (decal or disc mesh with magic_circle / rune_glyph,
  rot_speed 10–30, 2 s) ② a second ring turning the other way ③ a vertical light pillar (tall additive cards 3.5 × 2.5 m,
  or a cylinder mesh) ④ rising light dots (`sim`: gravity 0.3–0.8, curl 0.5, drag 0.4) ⑤ light ⑥ a burst at the end of
  the charge (flash + ring). Healing: warm white-gold; poison / curse: green-purple with smoke.
- **Shield / barrier**: a sphere mesh (fresnel + noise_mask hexagons or runes + dissolve to appear), a ring decal on the
  ground, a larger fainter second sphere, light dots on the shield surface (`mesh_surface` or `conform_to_target`), a
  light; on impact a polar_sweep ripple and a flash on the shield.
- **Teleport / vanish / death dissolve**: a character overlay (dissolve / reveal_progress + fresnel, 0.8–1.5 s), a flash,
  a radial disc, rising or falling dots (`sim`), a light; repeat at the arrival point.
- **Tornado / whirlwind**: 2–3 helix strips (`spawn.topology` params `helix {radius, height, turns, width, taper}`,
  vertical uv_scroll, dissolve at the top), many fine `sim` particles (vortex 2–4, pull, positive gravity, life 2–3 s), a
  ring decal, flying debris, a refraction disc, a light.
- **Beam / lightning**: 3–5 strips with the same start and end, each jittered with curl, short-lived (0.2–0.5 s) and taking
  turns (staggered life), a glow at both ends, sparks at the hit point, a light; texture `pattern_deco{form:bolt}`,
  5–10 cm wide.
- **Fire / campfire / burning**: 3–4 layers of `flip:fire_flame` or smoke_wisp cards (0.4–0.8 m, life 0.8–2 s, rising
  with slight curl), 2 larger slower alpha smoke layers, `sim` sparks (positive gravity, curl, drag, life 1–2 s), a
  flickering light, a burn-mark decal.
- **Water**: splash cards falling under gravity (`sim`), ripples on landing (decal or a disc with polar_sweep radial), a
  water-ball mesh (distortion), fine mist.

Give each layer its own `phase.envelope` (staggered `start`) and keep colours within 2–3 hues; bright layers additive,
smoke and water alpha, metal and stone opaque lit.

## 12. Screen layer

A separate element: `{"id": ..., "kind": "screen", "role": "environment", "phase": {...}, "carriers": [{"topology":
"screen", "appearance": {"techniques": [{"technique": <name>, "params": {...}}, ...]}}], "motion": [{"technique": <camera
move>, "params": {...}}]}`. No `spawn`; `phase.envelope` is the strength curve over time (0 → 1 → 0). Several screen
elements add per frame and are clamped. Colours are `[r, g, b]` floats 0–1; `center` is `[u, v]` in frame fractions
(0.5, 0.5 is the middle).

Techniques (parameter = default, range):

| Technique | Parameters |
|---|---|
| desaturate | amount = 0.8 (0–1) |
| flash | color = [1, 1, 1], intensity = 0.8 (0–2), hold_s = 0 (0–1) |
| vignette | intensity = 0.6 (0–1), optional color |
| glow_boost | intensity = 2 (0–8) |
| chromatic | intensity = 3 (0–5) |
| dim | amount = 0.7 (0–1) |
| tint | color, amount = 0.6 |
| contrast | amount = 0.6 |
| radial_blur | intensity = 0.6, center |
| shockwave | intensity = 0.8, width = 0.08 (0.02–0.3), center |
| invert | intensity = 1 |
| pixelate | size = 0.05 (0.005–0.2) |
| fisheye | intensity = 0.6 |
| water_ripple | intensity = 0.6, speed = 1 |
| heat_haze | intensity = 0.7, speed = 1.5, center, radius = 0.3 |
| edge_blur | intensity = 0.7 |
| ghost | intensity = 0.8, offset = 0.02, wobble_hz = 0 |
| color_keep | color, amount = 1, tolerance = 0.5 |
| noise | intensity = 0.5 |
| scanlines | intensity = 0.6, speed = 1 |
| glitch | intensity = 0.8 |
| posterize | levels = 4 (2–16) |
| halftone | intensity = 0.8, dot_size = 0.012 |
| outline | intensity = 0.9, color, thickness = 1.5 |
| ink_wash, comic, thermal, sketch | stylised looks (comic = posterize + halftone + outline) |
| speed_lines | intensity, center, density = 60 |
| lens_drops | intensity = 0.8, density = 0.5, grid = 8 |
| lens_frost | coverage = 0.35, intensity = 1 |
| focus_shift | from_m = 8, to_m = 4 (0.3–50, camera distance), range_m = 3, intensity = 1 |

Camera moves (`motion[].technique`): `camera_shake` (amplitude_cm = 5 (0–40), frequency_hz = 12 (1–40), rotation_deg),
`camera_punch` (zoom = 1.15 (0.7–2)), `hit_stop` (frames = 4 (2–30), freezes at `envelope.start`), `slow_mo` (rate = 0.5
(0.15–0.8), duration_s = 0.6 (0.1–1.5)). `hit_stop` and `slow_mo` are applied to the rendered frames by `hold_frames.py`.

The source of a screen effect (fire, explosion, character) is still made of ordinary elements; the screen element acts on
the whole frame, so put something in the background for it to act on.

## 13. Tips

- Figurative objects (an axe, a card, an ice block, a dragon) built from cylinders and boxes read as abstract blocks.
  Check the prop meshes first; otherwise put a texture on a billboard or plane (`bank:object_shape`, `bank:albedo_image`)
  or draw the outline with `draw:`.
- Patterns (yin-yang, magic-circle ornament, cracks, poison veins, runes) come from textures, not geometry:
  `bank:magic_circle` / `rune_glyph` / `pattern_deco` or `draw:`, with dissolve / reveal_progress / polar_sweep to make them
  appear, spread and fade.
- Write colours in the appearance colour parameters (`"#rrggbb"`); without them the default material colour shows (dust
  that should be ochre comes out as golden magic light).
- Transparent, glass or energy shells: `appearance.blend` alpha (or additive) + fresnel, `lighting` unlit. `lit` takes
  scene lighting, and a transparent ball written as lit renders as a solid shiny ball. Emitters of light (fire, electricity,
  magic) use additive.
- Direction of motion: `velocity_direction` takes components `up`, `down`, `radial` (outwards from the centre, negative
  inwards), `side`, `wind`. Rising sparks use `up`, rain and falling leaves `down`; do not rely on the spawn position alone.
  "Gather, then burst" is one element with `gather_scatter {mode: gather, duration, spread}` and a second element whose
  `envelope.start` is delayed to the end of the gather and bursts outwards (`gather_scatter {mode: scatter}` or positive
  `velocity_direction.radial`).
- An expanding shock ring needs `transform_curve` `grow = {from, to, duration, delay}` with a `dissipation` fade; a ring
  with constant scale does not read as expanding.
- Check the report before changing a tree: it shows what each element actually became, which texture it used and what was
  degraded.

## 14. Parameter conventions

The schema leaves these `params` open; the executor reads the keys and formats below. Colours are `"#rrggbb"` strings. Keys
not listed are mostly ignored.

| Location | Type | Examples |
|---|---|---|
| carriers[].params.primitive | str | "disc", "plane", "sphere" |
| carriers[].params.scale | float | 1.75, 1, 0.16 |
| carriers[].params.size | float | 0.03, 0.025 |
| carriers[].params.intensity | int | 2600, 2000 (lights) |
| carriers[].params.upright | bool | true |
| carriers[].params.scale_xyz | list | [0.05, 0.4, 0.05], [1.0, 0.028, 0.3] |
| carriers[].params.life | float | 6.0, 2.8 |
| carriers[].params.stagger | float | 0.01, 0.06 |
| carriers[].params.ground | bool | true |
| carriers[].params.yaw_random_deg | float | 360.0, 60.0 |
| carriers[].params.orient_up | str | "world_up" |
| carriers[].params.orient_outward, orient_inward | bool | true |
| carriers[].params.height | float | 2.1, 4.4 |
| carriers[].params.pitch_deg, yaw_deg, roll_deg | float | 90.0, 20.0, -32.0 |
| carriers[].params.orientation | dict | {"forward": "velocity", "up": "camera", "pivot": "center"} |
| carriers[].params.orient_to_path | bool | true |
| carriers[].params.bands | int | 2, 3 |
| carriers[].params.sort_priority | int | 1, 2 |
| carriers[].params.radius | float | 0.78, 0.8 |
| carriers[].params.segments | int | 48, 56 |
| carriers[].params.pivot | str | "base" |
| carriers[].appearance.params.color, color_to | str | "#FFB040", "#FFFFFF" |
| carriers[].appearance.params.intensity | float | 2.2, 0.65 |
| carriers[].appearance.params.keep_asset_material | bool | true |
| carriers[].appearance.techniques[].params.texture | str | "bank:noise_tile{density:dense}", "bank:noise_tile#99" |
| carriers[].appearance.techniques[].params.amount | float | 0.05, 0.1 |
| carriers[].appearance.techniques[].params.softness | float | 0.3, 0.02 |
| carriers[].appearance.techniques[].params.mode | str | "off", "radial", "angular" |
| carriers[].appearance.techniques[].params.scroll | list | [1.6, 0.0], [0.0, -1.2] |
| carriers[].appearance.techniques[].params.noise_scale | float | 2.0, 4.0 |
| carriers[].appearance.techniques[].params.intensity | float | 0.2, 1.2 |
| carriers[].appearance.techniques[].params.power | float | 4.0, 1.2 |
| carriers[].appearance.techniques[].params.strength | float | 0.035, 0.02 |
| carriers[].appearance.techniques[].params.color, color_to | str | "#B070FF", "#FFFFFF" |
| carriers[].appearance.techniques[].params.rate | float | 10.0, 16.0 |
| carriers[].appearance.techniques[].params.layout | str | "8x8", "4x4" |
| carriers[].appearance.techniques[].params.fps | int | 12, 14 |
| carriers[].appearance.techniques[].params.as_color | bool | true |
| carriers[].appearance.techniques[].params.stops, steps | int | 2, 3 |
| carriers[].appearance.techniques[].params.depth | float | 0.3 |
| carriers[].appearance.techniques[].params.smoothness | float | 0.86 |
| motion[].params.strength, pulse | float | 0.15, 0.3 |
| motion[].params.up, down, radial, side, wind | float | 0.4, 1.2 |
| motion[].params.spin | float | 0.5, 0.22 |
| motion[].params.spin_axis | str | "yaw", "roll", "pitch" |
| motion[].params.mode | str | "dissolve", "appear", "burst" |
| motion[].params.grow | dict | {"from": 0.2, "to": 1.0, "duration": 1.0, "delay": 0.3, "ease": "out"} |
| motion[].params.duration, delay, period | float | 1.0, 0.15, 4.0 |
| motion[].params.start, to, center | list | [0.0, 1.05, 0.0] |
| motion[].params.arc_height | float | 0.1, 0.12 |
| motion[].params.bob | float | 0.04, 0.08 |
| motion[].params.rate | float | 0.7, 0.3 |
| motion[].params.gravity | float | -0.9, -0.5 |
| motion[].params.swing | dict | {"period": 2.7, "deg": 8.0, "axis": "roll"} |
| motion[].params.speed | float | 0.9, 0.4 |
| motion[].params.axis | str or list | "yaw", [0, 1, 0] |
| motion[].params.stagger, spread | float | 0.06, 0.35 |
| motion[].params.scale_from, scale_to | float | 0.86, 1.06 |
| motion[].params.radius | float | 0.62, 0.9 |
| motion[].params.drift | list | [0.0, 0.28, 0.0] |
| spawn.topology[].params.position, center | list | [0.0, 0.05, 0.0], [0.0, 1.0, 0.0] |
| spawn.topology[].params.radius | float | 0.3, 0.6 |
| spawn.topology[].params.seed | int | 11, 23 |
| spawn.topology[].params.size | list | [0.42, 0.42, 0.42] |
| spawn.topology[].params.width, height | float | 0.07, 1.6 |
| spawn.topology[].params.control_points | list | [[-1.45, 0.95, 0.0], [-0.5, 1.55, 0.0], ...] |
| spawn.topology[].params.jag, bolts, branches | float, int | 0.3, 3, 1 (lightning) |
| spawn.topology[].params.from, to, from_spread, to_spread | list, float | [0.0, 1.05, 0.0], 0.3 |
| spawn.topology[].params.source | str | "generated_mesh_surface", "sdf_surface", "pcache" |
| spawn.topology[].params.helix | dict | {"radius": 0.48, "height": 1.6, "turns": 3.0, "width": 0.09, "taper": 0.2, "segs": 160} |
| spawn.topology[].params.rings | int | 5, 3 |
| spawn.topology[].params.radius_bottom, radius_top, profile_pow | float | 0.3, 1.25, 1.3 |
| spawn.topology[].params.overlap, tilt_deg, spin_jitter, tile_jitter | float | 1.3, 6.0, 0.3, 0.5 |
| spawn.topology[].params.strips | int | 10, 3 |
| spawn.topology[].params.length | float | 0.5, 1.6 |
| spawn.topology[].params.to_on_sphere | bool | true |
| spawn.topology[].params.erosion_top, tube, thickness | float | 0.45, 0.08, 0.04 |
| spawn.topology[].params.pair_dist_min, pair_dist_max | float | 0.3, 0.85 |
| parameters[name=camera_distance_m].value | float | 4.8, 5.0 |
| parameters[name=camera_height_m].value | float | 1.4, 1.5 |
| parameters[name=camera_target_m].value | list | [0.0, 1.0, 0.0] |
