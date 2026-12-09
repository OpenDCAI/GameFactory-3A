# Chapters, Assets and Generation Tasks

Outline the full player journey, including future asset and screen needs, but
specify only the next playable slice in detail. Use rounds, sessions, or
progression stages instead of chapters when there is no story.

## 1. Map Requirements and Beats

Give requirements and beats or gameplay milestones stable IDs. Mark inputs as
required, optional, or proposed. Map each required item to a chapter and an
acceptance check; flag contradictions or gaps. Use [story design](a1_story_design.md)
when writing or adapting a script.

## 2. Build the Chapter Timeline

| Fields | Record |
|---|---|
| `id`, `order`, `title`, `requirement_ids`, `beat_ids` | Identity, play order, and scope |
| `play_time_minutes`, `story_time` | Estimated play window and, where relevant, fictional time |
| `entry_conditions`, `goal`, `beats`, `mechanics` | Required state, player goal, ordered actions, and difficulty changes |
| `exit_conditions`, `next`, `retry`, `checkpoint` | Outcomes, branch destinations, reconvergence, and state retained on retry |
| `asset_refs`, `screen_refs`, `acceptance` | Required assets and screens, plus observable checks |

Estimate mutually exclusive branches separately. Check that entry conditions
can be met and that state stays consistent across chapters.

## 3. List Assets and Screens

- Give each required asset a stable ID, type, purpose, first-use chapter, consuming
  beats, source (`generate`, `reuse`, `licensed`, or `procedural`), style constraints,
  variants, dependencies, and acceptance. Record the artifact for reused assets.
  Define shared assets once; distinguish new assets from variants handled by
  materials, animation, or Mechanic state.
- List only the screens each chapter needs, keep shared screens such as title and
  settings separate, and fill `screen_refs` using the IDs defined in
  [interaction design](a4_interaction_design.md).

## 4. Schedule the Next Slice

Follow design → assets and Mechanic → UI bindings → assembly → play validation.
Parallelize independent work, but implement UI bindings only after Mechanic
publishes its finalized contract. Use [task tracking](a6_task_tracking.md) for task
records, status, and evidence. On design changes, recheck affected chapter, asset,
and screen references, and reopen downstream tasks as needed.

## Mandatory Item-by-Item Checklist

Review requirements, chapters, assets, screens, and tasks individually. Record
`item_id`, `chapter_id`, `check`, `status`, `reference`, and `issue`. Use
`confirmed`, `missing`, or `not_applicable`; explain what makes an item inapplicable.

- [ ] Check requirement coverage, chapter timing, goals, branch conditions, and retry state.
- [ ] Check asset coverage, sources, variants, dependencies, and acceptance.
- [ ] Check [screen states and bindings](a4_interaction_design.md#screens-and-bindings), [whitebox cues](a4_interaction_design.md#semantic-colors-for-whitebox-generation), and [inspection states](a4_interaction_design.md#character-and-equipment-inspection-checklist) where applicable.
- [ ] Check each task's inputs, outputs, dependencies, and acceptance evidence.

Report unresolved IDs and resolve required gaps before marking the next slice
ready. Design confirmation is not implementation completion or a passed playtest.
