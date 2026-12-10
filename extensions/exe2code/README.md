# exe2code/

Executable-to-code supplements: recover how a shipped build implements a feature, then re-implement it cleanly. Optional additions to 3AGameFactory; **no rule lives here.**

Rules live in `agent_skills/`, runtime contracts in `engine_adapters/`, and the
asset chain in `operators/` and `pipeline/`. This module keeps only what the
`rea` experiments produced and what is reusable *before* it earns a place in
those layers: a measured rule, a worked demo, a pinned tool, a reference
implementation.

`extensions/` is a container for modules; add a sibling directory for a
different subject instead of growing this one. Nothing under
`extensions/exe2code/` is imported by `pipeline/`, `operators/`,
`engine_adapters/` or `test/`. Agents and developers read it on demand.

## Layout

| Directory | Holds | Promotion path |
|---|---|---|
| [`assets/`](assets/) | A manifest plus a download script for third-party tools or reference assets. No payload is committed. | Move a pinned entry into `scripts/` once the main pipeline depends on it. |
| [`operators/`](operators/) | Operator-shaped modules that are not in the core asset pipeline. | Move a module into `operators/<task>/` once it meets `agent_skills/develop_harness/operatar_require.md`. |
| [`engine_examples/`](engine_examples/) | One VFX or game-feel trick per engine directory, with a runnable demo. | Move a demo into `engine_adapters/<engine>/examples/` once it becomes an engine API. |

## Rules for an extension

1. **Supplement, never rule.** Point at the owning Skill instead of restating or
   overriding its rule.
2. **README first, five fixed fields.** Every extension directory opens with a
   one-sentence summary. Its README always states: source link, license, which
   part is used, the Skill it corresponds to, and whether extra installation is
   required.
3. **Manifests, not payloads.** Commit JSON, scripts and small source files.
   Downloads, model weights and media stay outside git; `assets/` records
   versions and SHA-256 instead.
4. **Link and conclude, do not copy.** Record a third-party repository as a URL
   plus what it answered. Vendor code only when its license allows it, and name
   that license in the README.
5. **Evidence with limits.** Name the build that was observed and what remains
   unverified. An extension reviewed only statically says so.
6. **No new runtime coupling.** A Skill, adapter, operator or pipeline step may
   not import an extension.
7. **Name the engine, not the genre.** `engine_examples/<engine>/` is chosen by
   the API the demo exercises.

## README shape

Each extension README starts with one sentence, then the same five fields:

- **Source:** a URL, or "internal experiment" with the artifact digest.
- **License:** an SPDX identifier or the exact upstream statement.
- **Part used:** what was taken, and what was deliberately not taken.
- **Corresponding Skill:** a repo-relative link.
- **Extra install:** "none", or exactly what to install or run.

Then the minimum needed to use it: how to run the demo, what it measured, and
what it does not prove.
