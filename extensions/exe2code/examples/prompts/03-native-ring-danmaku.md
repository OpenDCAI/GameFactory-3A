# Native C++: recover a bullet pattern

Paste the prompt into an agent with REA attached. I own the binary or have
permission to inspect it. Replace `<artifact>` and `<workspace>`.

## Tool sequence

`open_binary` → `analyze_function` / `procedure_pseudo_code` →
`procedure_assembly` only where the pseudo-code is ambiguous.

## Prompt

> Analyze `<artifact>` (PE or ELF). Answer from evidence:
>
> 1. Find the function that spaces ring members and write its formula.
> 2. Find how aiming rotates the pattern: is the aim term applied per member or
>    once to the whole ring?
> 3. Recover the angle unit and the sine/arctangent tables.
> 4. Disassemble one dispatcher case and list the template fields it reads.
>
> Cite the symbol or address for each answer and label observed, derived or
> unknown. Do not reproduce the binary's tables; describe how to generate them.
>
> Then write an independent implementation in `<workspace>` that reproduces one
> worked example with 12 members and exits non-zero on a mismatch.

## What a good answer includes

- `(i * 256) / n` spacing and the one-byte angle convention.
- Aim added to every member, so member 0 points at the target.
- The folded quarter-sine and quadrant fix-ups.
- A self-checking demo, not a copied table.

## Worked result

[`native_cpp/`](../../engine_examples/native_cpp/README.md) implements the
reference and its twelve-velocity check.
