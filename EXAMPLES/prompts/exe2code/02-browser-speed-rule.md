# Recover a browser game's speed rule and normalize it

Analyze the page at `<url>` or the saved bundle `<artifact>` with REA. I own the
page or have permission to inspect it. Use the
[exe2code workflow](../../../agent_skills/extensions/exe2code/SKILL.md):
`analyze_javascript_application` for the bundle, `inspect_web_page` or
`analyze_web_bundle` for the live page, and a runtime probe to confirm the rule.

Answer from evidence:

- Where is the speed variable updated, and is the increment per frame or per
  real second?
- What clamps it, and is the check before or after the add?
- Which event advances distance and score?
- Confirm at runtime: wrap the update function, sample the speed at least 40
  times, and fit it against the frame count. Report the display rate and the
  maximum deviation.

State the rule as a formula and name the exact source locations. Then add a
frame-rate-normalized variant that keeps the same start, cap and 60 Hz
acceleration, with a 30/60/120 Hz comparison.

Deliver the formula, the probe CSV, the observed display rate, the normalized
variant and the comparison table.
