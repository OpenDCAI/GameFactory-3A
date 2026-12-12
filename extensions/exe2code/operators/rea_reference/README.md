# rea_reference

Recover how a shipped reference implements a feature with REA, then re-implement
the mechanism in this repository's own code.

- **Source:** [morluto/rea](https://github.com/morluto/rea) — MCP server, CLI and
  agent skill for inspecting shipped artifacts (native binaries, JavaScript and
  Electron apps, .NET assemblies, Android packages, firmware, websites).
- **License:** MIT (upstream `LICENSE`). No upstream code is copied into this
  directory; only the workflow and its conclusions are recorded.
- **Part used:** the investigation order and evidence discipline — open the
  artifact, inventory it, decompile or disassemble the one function that matters,
  prove the rule with a runtime probe when the build can run, and state what
  stayed unverified. See [`NOTES.md`](NOTES.md).
- **Corresponding Skill:**
  [`agent_skills/code_gen/mechanic/game_generation.md`](../../../../agent_skills/code_gen/mechanic/game_generation.md)
  — use this while mapping a reference mechanic onto the target engine's Mechanic
  contract.
- **Extra install:** yes, only when used. REA is a local MCP server
  (`npx rea-agents setup`) and native analysis needs a disassembler backend.
  Pinned Android/native backends are listed in
  [`extensions/exe2code/assets/`](../../assets/); REA reads their environment variables at
  process start, so restart it after exporting them.

## Authorization

Use REA only on software you own or are authorized to inspect. Do not use it to
bypass DRM, licenses, authentication or anti-cheat, to extract and ship another
product's assets, or to reproduce copyrighted content. This directory records
*how a mechanism works*, not the original's code, art or data.

## Scope

In scope: a mechanic's rule, constants, update order, state machine, input map,
audio routing, or a packaged build's file layout.

Out of scope: copied code, strings, sprites, audio or data; anything that needs
redistribution; and feel, comfort or readability, which still require a real play
test. REA does not run the target's gameplay for you, and a static reconstruction
is not a behavioral guarantee.

## Use it when

- A shipped reference demonstrates a mechanic you want to re-implement cleanly.
- You need a constant or an update order, and guessing would be dishonest.
- You must confirm that a packaged build matches the source you are about to edit.

Do not use it when the source is readable, when the question is about feel, or
when the artifact is not yours.
