# Interaction and Presentation Design

## Screens and bindings

- Keep persistent in-game menus and HUD compact and at the edges; show only essentials, reveal other information on demand, and keep key gameplay areas unobstructed.
- Sketch only needed screens. Record `screen_id`, `chapter_ids`, `beat_ids`,
  `template_id`, entry/exit conditions, content, and bindings.
- Map actions to commands and displays to state or events. Define feedback and
  empty, disabled, or error states. Use the published Mechanic contract as the
  only source of gameplay rules and state.
- Choose a [genre layout](game_layout_templates/) by player activity. Treat
  preview data as placeholders; test readability and input at the target viewport.

## Semantic Colors for Whitebox Generation

Record `semantic_id`, `meaning`, `color`, `secondary_cue`, `applies_to`, and
`visibility` in a project-local legend. Pair colors with non-color cues and use
those cues consistently in the scene, inspection screens, and final art. Keep
function, ownership, state, and selection distinct without revealing hidden data.

## Character and Equipment Inspection Checklist

- Link selection, model preview, and visible stats by asset ID. Handle locked,
  incompatible, and missing models; compare only compatible slots.
- Keep read-only inspection separate from equipping, unlocking, and recruiting.
