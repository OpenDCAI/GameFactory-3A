# Systems and Balance

Use for gameplay rules, resource economy, progression, or tuning. Start with
`player action -> cost/risk -> feedback/reward -> next choice`. Define what makes
repeating the loop enjoyable and how the player progresses or recovers from failure.

## Specify each system

1. Record purpose, unlock conditions, input, and state transitions. Draw a basic
   player-facing UI sketch (a text wireframe is sufficient). Map each display to
   a state or event and each action to a rule, result, and error state. Consult
   [interaction design](a4_interaction_design.md) if more screen detail is needed.
2. Define item grants, resource sources and sinks, timing and clock source, caps,
   and configuration fields with units, defaults, and valid ranges. Specify how
   retries, duplicate requests, saves, and reloads affect rewards and state.
3. Write the conditions that change a decision, not just the happy path. For a
   buff, specify stacking, refresh, order, cap, and expiry; for random rewards,
   specify probability weights, guarantees, resets, and duplicate handling when
   relevant. Avoid adding mechanics the core loop does not need.

## Research and tune

Use the [reference index](references/game_story_inference.md) to find
comparable games. Prefer official rules or observed behavior; treat community
estimates as leads, not verified numbers. Record the source, build or version
when known, and the reason an observed pattern fits this game. Do not copy values
without reconciling the target session length, difficulty, and progression.

Treat initial parameters as hypotheses. Check early, typical, and extreme cases
against target metrics such as turns to unlock, time to recover, or resource
balance. Play the loop, record measured results and exploits such as repeatable
rewards, and adjust the smallest relevant parameter before retesting. Keep the
system spec, wireframes, config tables, and test observations in the game workspace.
