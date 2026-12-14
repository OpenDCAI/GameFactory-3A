# exe2code/

Executable-to-code supplements: recover how a shipped build implements a feature, then re-implement it cleanly.

`extensions/` is a container for modules; this is the first one. The module adds
no rule and is not imported by `pipeline/`, `operators/`, `engine_adapters/` or
`test/`. See the [exe2code skill](../../agent_skills/extensions/exe2code/SKILL.md)
for the workflow and engine coverage.

| Directory | Holds |
|---|---|
| [`assets/`](assets/) | Pinned tool downloads (manifest + script); no payloads. |
| [`operators/`](operators/) | A reference-analysis operator, recorded as a link plus conclusions. |
| [`engine_examples/`](engine_examples/) | One runnable VFX or game-feel demo per engine. |

Prompt examples live at [`EXAMPLES/prompts/exe2code/`](../../EXAMPLES/prompts/exe2code/).

Each leaf directory opens with a one-sentence README and the same five fields:
source, license, part used, corresponding skill, extra install. Promote a demo
into `engine_adapters/<engine>/examples/` or a module into `operators/<task>/`
once it stops being a supplement; until then, nothing here is imported by the
framework.

Keep the rules short: supplement rather than restate; commit manifests and
scripts, not archives or weights; link and conclude instead of copying code;
name the build that was observed and what remains unverified.

Use only artifacts you own or are authorized to inspect, and do not copy
third-party code without its license.
