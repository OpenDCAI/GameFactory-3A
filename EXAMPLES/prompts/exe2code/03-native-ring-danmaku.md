# Recover a ring-danmaku pattern from a native binary

Analyze `<artifact>` (PE or ELF) with REA. I own the binary or have permission
to inspect it. Use the
[exe2code workflow](../../../agent_skills/extensions/exe2code/SKILL.md):
`open_binary`, `analyze_function` and `procedure_pseudo_code`; read
`procedure_assembly` only where the pseudo-code is ambiguous.

Answer from evidence:

- Find the function that spaces ring members and write its formula.
- Find how aiming rotates the pattern: is the aim term applied per member or
  once to the whole ring?
- Recover the angle unit and the sine/arctangent tables.
- Disassemble one dispatcher case and list the template fields it reads.

Cite the symbol or address behind each answer and label it observed, derived or
unknown. Do not reproduce the binary's tables; describe how to generate them.
Then write an independent implementation that reproduces a 12-member worked
example and exits non-zero on a mismatch.

Deliver the implementation, the one-page derivation, and the self-check output.
