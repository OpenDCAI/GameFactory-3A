# rea_reference

Recover how a shipped reference implements a feature with REA, then re-implement
the mechanism in this repository's own code.

- **Source:** [morluto/rea](https://github.com/morluto/rea) — MCP server, CLI and
  agent skill for inspecting shipped binaries, JavaScript/Electron, .NET,
  Android packages, firmware and websites.
- **License:** MIT. No upstream code is copied here; only the workflow and its
  conclusions are recorded.
- **Part used:** the investigation order and evidence discipline, not the
  runtime. See [`NOTES.md`](NOTES.md).
- **Corresponding Skill:**
  [`agent_skills/extensions/exe2code/SKILL.md`](../../../../agent_skills/extensions/exe2code/SKILL.md).
- **Extra install:** only when used: `npx rea-agents setup` and a disassembler
  backend. Pinned Android/native backends are in [`../../assets/`](../../assets/);
  REA reads their variables at start, so restart it after exporting them.

## Boundaries

Use REA only on software you own or are authorized to inspect. Do not bypass
DRM, licenses, authentication or anti-cheat, or ship another product's assets.

In scope: a mechanic's rule, constants, update order, state machine, input map,
audio routing or package layout. Out of scope: copied code, strings, art or data,
and feel or readability, which need a real play test. REA produces evidence, not
assets and not a run; a static reconstruction is not a behavioral guarantee.
