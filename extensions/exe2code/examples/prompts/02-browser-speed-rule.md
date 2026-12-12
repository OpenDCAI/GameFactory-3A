# Browser: recover a speed ramp and normalize it

Paste the prompt into an agent with REA attached. I own the page or have
permission to inspect it. Replace `<url>`, `<artifact>` and `<workspace>`.

## Tool sequence

`analyze_javascript_application` on the saved bundle → `inspect_web_page` or
`analyze_web_bundle` on the live page → `probe_speed.mjs` for runtime
confirmation.

## Prompt

> Analyze the page at `<url>` or the saved bundle `<artifact>`. Answer from
> evidence:
>
> 1. Where is the speed variable updated, and is the increment per frame or per
>    real second?
> 2. What clamps it, and is the check before or after the add?
> 3. Which event advances distance and score?
> 4. Confirm the rule at runtime: wrap the update function, sample the speed at
>    least 40 times, and fit it against the frame count. Report the measured
>    display rate and the maximum deviation.
>
> State the rule as a formula and name the exact source locations. Then implement
> a frame-rate-normalized variant in `<workspace>` that keeps the same start,
> cap and 60 Hz acceleration, with a 30/60/120 Hz comparison table.

## What a good answer includes

- A formula such as `speed = min(cap, start + accel * frames)`.
- The check-before-add detail and the one-step overshoot.
- 40+ samples, the observed display rate and the deviation.
- A normalized variant with the same 60 Hz rate and a comparison table.

## Worked result

[`browser/`](../../engine_examples/browser/README.md) has the lab, the probe and
the expected 0.150 / 0.300 / 0.600 gains.
