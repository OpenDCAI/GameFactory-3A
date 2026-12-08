---
name: game-design
description: Plan playable games from a brief, script, or reference works. Choose the design focus by genre and player experience; specify story, gameplay systems and balance, character controls and camera, levels, UI, and the next playable slice as needed.
---

# Game Design

## When to use

Use for a new game or a change to its story, core loop, systems, levels, or progression. Start with the brief, existing script or build, target platform, assets, references, and constraints. Separate user requirements from proposed design choices.

## Choose the design focus

| Player experience | Prioritize |
|---|---|
| Systems and progression (e.g. management, collection, or idle) | Core loop, resource flows, progression, configuration, and interaction states. Add 3C and levels only if they affect decisions. |
| Content and action (e.g. action adventure or exploration) | Character, controls, camera (3C), and level flow. Add only the systems needed to support the intended play. |
| Story-led or hybrid | Identify the primary player activity, design only the needed tracks, and connect them in a playable slice. Do not force a plot onto a non-narrative game. |

## Design and handoff

1. Define the intended player experience and core loop. If references are named or needed, use the [reference index](references/game_anime_genre_reference.md) as a starting point. Record what to borrow, adapt, or exclude and distinguish reference-only material from assets cleared for reuse.
2. Read only the relevant guides:
   - [Story design](story_design.md): read for reference research, story adaptation, or a playable script.
   - [Systems and balance](systems_and_balance.md): read for mechanics, progression, economy, and numerical tuning.
   - [Character, controls, camera, and level design](character_and_level_design.md): read when movement, camera, or spatial progression matters.
   - [Interaction design](interaction_design.md): read when planning screens, whitebox cues, or asset inspection.
3. Use [decomposition](decomposition.md) to map required beats or gameplay milestones to chapters, rounds, or progression stages. Detail the next playable slice, reference shared assets by stable ID, and schedule dependencies through [task tracking](task_tracking.md). Keep design outputs, reference notes, and TODOs in the game workspace.
4. Hand off camera and action feedback to the [game-feel skill](../game-feel/SKILL.md): tie cues to confirmed events, include reduced-motion behavior, and specify how to verify each cue. Keep `UI -> Mechanic -> runtime framework`; treat proposed bindings as requirements until published by Mechanic.

## Acceptance

Link each required item to a player action or observable outcome and a test. Review the upcoming slice item by item with the [decomposition checklist](decomposition.md#mandatory-item-by-item-checklist). Play the core loop before detailing later content, and revise from observed results rather than assuming the design works because it builds.
