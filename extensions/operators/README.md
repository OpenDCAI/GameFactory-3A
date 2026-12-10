# extensions/operators/

Operator-shaped additions that are not part of the core asset pipeline.

A module belongs here when it is reusable, owns one task boundary, and does not
yet satisfy `agent_skills/develop_harness/operatar_require.md`. That includes
tool wrappers and analysis procedures, not only asset generators.

## Promotion

Move a module to `operators/<task>/` when it has a stable constructor and return
dict, a CPU-only test under `test/`, and at least one consumer in `pipeline/`.
Keep a one-line pointer to the promoted module in the table below.

## Modules

| Module | One line |
|---|---|
| [`rea_reference/`](rea_reference/) | Recover how a shipped reference implements a feature, then re-implement it in this repository's own code. |
