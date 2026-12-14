# godot/

A height-only jump for a Godot 4 character, with the air state published for damage checks and HUD.

- **Source:** internal `rea`-branch experiment on this repository's generated
  Godot 4 game (FAULTLINE, sample 0190). No public upstream; the jump patch and
  its static analysis are summarized here.
- **License:** Apache-2.0 (this repository). No third-party code or assets.
- **Part used:** only the vertical integration — one `height`/`velocity` pair, a
  power gate, an airborne flag and a landing frame. Planar collision, terrain
  and enemy damage stay untouched.
- **Corresponding Skill:**
  [`agent_skills/extensions/exe2code/SKILL.md`](../../../../agent_skills/extensions/exe2code/SKILL.md).
- **Extra install:** Godot 4.x. No plugin, no physics body, no extra node.

## Use

1. Add `vertical_jump.gd` to the project. It registers as `VerticalJump`.
2. In the player controller: `var jump := VerticalJump.new()`.
3. On the jump input: `power = jump.try_jump(power)`, using the game's own power
   budget in seconds.
4. Once per frame: `var landed := jump.step(delta)`, then place the body at
   `jump.world_y(ground_y)`. Play the landing cue only when `landed` is true.
5. Gate planar hazard checks with `not jump.is_airborne()` where a dodge is
   intended; keep the check itself in the hazard's own layer.
6. Call `jump.reset()` on respawn, teleport, retry and scene change.

The helper is a `Resource` so the `@export` values can be tuned from an inspector
when it is saved as a `.tres`, and instantiated directly when it is not.

## Why not a physics body

The source project's collision is a planar push against a list of cylinders:
terrain, bounds, props and patrols all test horizontal distance and ignore `y`.
Adding a `CharacterBody3D` would require a collider per prop, change the existing
push feel, and invalidate the project's deterministic `--audit` step. A vertical
offset costs four numbers and about ten lines, and when `height` is `0` the body
transform is identical to the pre-jump logic.

Airborne immunity is a deliberate gameplay trade, not a side effect. Check the
window against the hazard's crossing time: a patrol with a 2.25 m contact radius
crossed at 6.5 m/s needs about 0.69 s, and a 0.80 s airtime is tight but usable.
A height threshold would give a shorter window and feel inconsistent.

## Tuning

Airtime is `2 * takeoff_speed / gravity` for the simple arc:

| Feel | Takeoff speed | Gravity | Airtime |
|---|---|---|---|
| Stock | 5.6 | 14.0 | 0.80 s |
| Heavier mech | 6.2 | 17.0 | 0.73 s |
| Floatier | 5.2 | 10.0 | 1.04 s |

Compare the airtime with the hazard window, not only with the jump height. A jump
that is tall but slow can be worse at dodging than a short, fast one.

## Limits

- **Statically reviewed only.** The experiment machine had no Godot install. The
  original patch was checked with `gdlint` and by hand-stepping the integration;
  this generalized helper has been reviewed by hand but not linted or run. Verify
  it in the editor and re-record evidence.
- Height is presentation plus a dodge gate. It does not let the player clear
  solid props; planar collision still blocks them. Adding real vertical clearance
  means giving `solids` a height condition and handling landing inside a prop.
- Do not put camera shake or HUD text into the jump state. Publish the state and
  let presentation consume it, as the game-feel Skill requires.
