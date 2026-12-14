# browser/

A single-page lab and a CDP sampler that show whether a speed ramp is tied to frames or to seconds.

- **Source:** [wayou/t-rex-runner](https://github.com/wayou/t-rex-runner), the
  Chromium offline dinosaur extracted to the web. The rule was read from
  `index.js` and measured on that live page.
- **License:** BSD-3-Clause (upstream). No upstream code, sprites or audio are
  redistributed; the lab draws its own primitives.
- **Part used:** the speed rule — `SPEED 6`, `ACCELERATION 0.001` per rendered
  frame, `MAX_SPEED 13`, and the check-before-add order — plus the fact that the
  ramp is frame-bound, and the CDP probing method. The per-second variant is new.
- **Corresponding Skill:**
  [`agent_skills/extensions/exe2code/SKILL.md`](../../../../agent_skills/extensions/exe2code/SKILL.md).
- **Extra install:** none for the lab. Node.js >= 22 for the probe (global
  `fetch` and `WebSocket`, no dependencies).

## Run the lab

Open `frame_rate_speed_lab.html` in any browser. No server and no assets.

The controls set the rule and the simulated rate. `per frame` is the shipped
behavior; `per second` converts the same acceleration into a time rate;
`constant` removes the ramp so you can watch the ground move at one speed.
`this display` steps once per animation frame, while 30/60/120 Hz step a fixed
interval from an accumulator.

`Compare 5 s` runs both modes at all three rates with the current controls:

| Mode | 30 Hz | 60 Hz | 120 Hz |
|---|---|---|---|
| per frame (`0.001`) | +0.150 | +0.300 | +0.600 |
| per second (`0.06/s`) | +0.300 | +0.300 | +0.300 |

That ratio is the whole point. The rule is not "too slow" or "too fast"; it is
`0.001` per update, so the real-time ramp depends on how many updates a second
contains. At 60 Hz the cap takes `(13 - 6) / 0.001 = 7000` frames, about 116.7 s;
at 120 Hz the same real second has twice the frames and reaches it in about
58.3 s.

## Probe a live page

The sampler attaches to one page over CDP, evaluates one expression on an
interval, and writes a CSV. For this lab:

```sh
PAGE_MATCH='frame_rate_speed_lab.html' \
READY_EXPR='!!window.__lab' \
SAMPLE_EXPR='({ t: performance.now(), frames: window.__lab.frames, speed: window.__lab.speed })' \
OUT=lab-probe.csv node probe_speed.mjs
```

For the original page the same probe reads the shipped state:

```sh
PAGE_MATCH='t-rex-runner' \
READY_EXPR='!!window.Runner && !!Runner.instance_' \
SAMPLE_EXPR='({ t: performance.now(), speed: Runner.instance_.currentSpeed })' \
OUT=original-probe.csv node probe_speed.mjs
```

Wrap the update function and count frames when you need the frame count the page
does not expose. The sampler reloads only with `RELOAD=1`; it always brings the
page to the front first, because a background tab throttles
`requestAnimationFrame` to a stop.

## What the probe proves, and what it does not

- It turns "the code looks like it adds every frame" into a measurement: in the
  source experiment, 45 samples stayed within one tick (`0.001`) of
  `6 + 0.001 * frames`, and the display ran at 120.2 Hz, not 60.
- It measures one build on one machine with one display. Another refresh rate is
  another run, not a different rule.
- It cannot measure difficulty, comfort or readability. Those need a play test
  and a recording.

## Limits

- The cap is checked before the add, so the final value can exceed the maximum by
  one step. That is the shipped behavior, not a rounding bug; say so when you
  quote a cap.
- Fixed-rate modes are a simulation budget, not a way to change the monitor. The
  lab advances simulated time from real elapsed time, so 120 Hz does not run the
  page twice as fast in wall-clock terms.
- The normalized form changes difficulty over time. Treat it as a rule change
  that needs its own balance pass, not as a free bug fix.
