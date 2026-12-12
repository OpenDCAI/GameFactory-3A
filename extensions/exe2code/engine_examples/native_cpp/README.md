# native_cpp/

Engine-agnostic ring danmaku and aiming: a one-byte angle circle, even ring spacing, and one aim term that turns the whole pattern.

- **Source:** rules recovered from [`N0zoM1z0/th04`](https://github.com/N0zoM1z0/th04)
  at commit `23a73b7` (Windows x64 `th04-port64.exe`, SHA-256
  `8257fbf8e952690ab8963844ba92f810399f9f67ca74db463ca006aaf3fbe750`). The package
  ships without the game data, and so does this directory.
- **License:** MIT for the repository-authored source and docs. Vendored `ymfm`
  is BSD-3-Clause and is not used here. This directory is an independent
  implementation of the observed conventions; it contains no upstream code,
  tables or assets.
- **Part used:** the 256-step angle circle (1 byte = one turn, 64 = +y), ring
  spacing `(i << 8) / n`, the aim term added to every member, the symmetric
  spread rule, and the folded quarter-sine `polar()`. The tables are regenerated
  from the documented formulas instead of copied.
- **Corresponding Skill:**
  [`agent_skills/code_gen/mechanic/game_generation.md`](../../../../agent_skills/code_gen/mechanic/game_generation.md).
  A bullet pattern is Mechanic-owned state and presentation. `create-vfx-effects`
  covers UE5/Unity particle systems, not projectile patterns.
- **Extra install:** a C++17 compiler. No engine, no dependencies.

## Build and run

```sh
c++ -std=c++17 -O2 -Wall -Wextra -pedantic demo.cpp -o ring_demo && ./ring_demo
```

The demo prints the worked example and exits non-zero if any check fails. It
also checks the regenerated tables against the entries recorded from the binary
(`atan_ratio[64] = 10`, `[128] = 19`, `[255] = 32`; `sine_quarter[16] = 98`,
`[32] = 181`, `[63] = 256`).

## API

`ring_member_angle(i, n)` returns the even offset `i * 256 / n`.
`angle_to(origin, target)` returns the byte angle of the vector, with no
floating point. `polar(angle, speed)` turns an angle and a speed into a packed
velocity. `apply_aim_and_rotation(base, aimed, aim, rotation)` adds one aim term
to a member; `aimed_ring_member(i, n, origin, target)` composes the three.
`spread_member_angle(i, n, step)` builds a symmetric fan.

## The rule in one paragraph

A ring is just the circle divided into `n` equal byte steps. Sampling one
member is `i * 256 / n`. Aiming is not per-member math: compute the angle from
the emitter to the target once and add it to every member, so member 0 points at
the target and the rest keep their spacing. Velocity comes from one quarter-sine
table with quadrant folding, which is why a byte angle is enough and why the
whole pattern costs no trig at spawn time. With an even member count the spread
straddles the aim line by half a step; with an odd count one member sits on it.

## What does not transfer

The shipped build has a 66-entry pattern dispatcher, a pooled bullet bank,
on-screen culling, deferred events, directional sprite selection and a rank-based
speed scale. None of that is here. Copy the spacing and aiming rules, then let
the target game own pooling, rendering and difficulty.

## Limits

- The tables are generated from the documented formulas at startup. They match
  the recorded entries, but this is not a byte-for-byte copy of the binary's
  `.rdata`.
- Units are game-specific: a "speed" here is whatever the caller means by it,
  and screen Y points down by convention. Convert once at the boundary.
- `polar()` uses an arithmetic right shift on a signed value. C++20 defines it;
  on exotic targets, replace it with a floor division and keep the same result.
- This is a static reconstruction. It does not prove the original's pattern
  timing, spawn cadence or feel; those need the original running beside it.
