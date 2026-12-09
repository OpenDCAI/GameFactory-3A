# Game Design

## When to use

Start from the user's requirements and follow the guides below to design the story where applicable, define the gameplay mechanics and their numerical balance, and lay out the core loop and either the level flow or the progression path.

## Choose the design focus

| Player experience | Prioritize |
|---|---|
| Systems and progression (e.g. management, collection, or idle) | Core loop, resource flows, progression, configuration, and interaction states. Add 3C and levels only if they affect decisions. |
| Content and action (e.g. action adventure or exploration) | Character, controls, camera (3C), and level flow. Add only the systems needed to support the intended play. |
| Story-led or hybrid | Identify the primary player activity, design only the needed tracks, and connect them in a playable slice. Do not force a plot onto a non-narrative game. |

## Required reading

**Read both core guides in order before making design decisions.** Reading both does not mean adding a plot to a non-narrative game or adding systems the brief does not need.

1. [Story design](a1_story_design.md): research references and turn the brief into playable beats when a story is needed.
2. [Systems and balance](a2_systems_and_balance.md): define the core loop, rules, progression, and balance as applicable.

## Optional references

Use these only when helpful; none is required reading.

- [Character, controls, camera, and level design](a3_character_and_level_design.md): movement, camera, and spatial progression.
- [Interaction design](a4_interaction_design.md): screens, whitebox cues, and asset inspection.
- [Decomposition](a5_decomposition.md): chapters, assets, screens, dependencies, and a review checklist.
- [Task tracking](a6_task_tracking.md): task records, statuses, and evidence.
- [Genre reference index](references/game_story_inference.md): example works to study. Record what to borrow, adapt, or exclude; distinguish inspiration from assets cleared for reuse.

## Design and handoff

1. Define the intended player experience and core loop. Map required beats or gameplay milestones to chapters, rounds, or progression stages.
2. Detail the next playable slice. Use stable asset IDs, record task dependencies, and keep design outputs, reference notes, and TODOs in the game workspace.
3. When designing camera or action feedback, use the [game-feel skill](../game-feel/SKILL.md): tie cues to confirmed events and specify reduced-motion behavior and checks. Keep `UI -> Mechanic -> runtime framework`; treat proposed bindings as requirements until published by Mechanic.

## Acceptance

Review the upcoming slice item by item: link each requirement to a player action or observable outcome and a test. Play the core loop before detailing later content, and revise from observed results rather than assuming the design works because it builds.
