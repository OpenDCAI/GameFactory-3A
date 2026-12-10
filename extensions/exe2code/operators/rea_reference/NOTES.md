# REA working notes

Conclusions from using [REA](https://github.com/morluto/rea) on this branch.
This records *what it answered and where it stopped*; it is not a tutorial and
not a copy of upstream code. The upstream README, `docs/get-started/` and the
bundled `reverse-engineer-anything` skill remain the authority on the tool.

## What it is

An MCP server, CLI and agent skill that inspects a *shipped artifact* — native
binary, JavaScript or Electron app, .NET assembly, Android package, firmware,
browser session — and returns observations bound to the artifact digest,
provider identity, coverage and limitations. It answers "how is this feature
implemented in this build?" It produces evidence, not assets and not a game.

## Evidence discipline worth keeping

- Separate what was **observed** (bytes, symbols, DOM), **derived** (a rule
  computed from observations), **inferred** (a hypothesis about intent) and
  **unknown** (not covered by the provider). A decompiled function proves its
  constants; it does not prove the runtime path that reaches it.
- Bind every conclusion to the artifact digest and the provider version.
- Read `limitations` before quoting a result. A missing symbol is not proof of
  absence when coverage is partial.
- Prefer the smallest artifact and the smallest function that answers the
  question: summary first, then one function, then assembly only if needed.

## Four investigation shapes that worked here

| Shape | Artifact | What it proved | What it did not prove |
|---|---|---|---|
| Native decompile | Mindustry `libarc.so` (Android) | JNI `Soloud.sourcePlay` argument order, `WavStream::loadMem` → `stb_vorbis`, OpenSL ES backend | Playback quality; one decompiler's overload inference |
| Package inventory and extract | A Godot 4 export `.zip` | The shipped `.pck` contains four compiled GDSC script segments, matching the source layout | That the game behaves as intended, or how it feels |
| Built-in JavaScript bundle | Web T-Rex runner `index.js` | Speed rises `0.001` per rendered frame, from `6`, capped at `13` | That difficulty is equal on another refresh rate |
| Symbol-led reconstruction | `th04-port64.exe` | 8-bit angle circle, ring spacing `i*256/n`, one aim term for the whole ring, folded quarter-sine velocity | That the rebuild is byte-identical to the original |

Each shape produced one reusable artifact, kept next to this directory:
[`browser/`](../../engine_examples/browser/) for the frame-rate rule,
[`godot/`](../../engine_examples/godot/) for the height-only jump, and
[`native_cpp/`](../../engine_examples/native_cpp/) for the ring-danmaku math.

## Runtime probing beats guessing

When the build can run, confirm the static rule instead of asserting it.
Wrapping the update function and sampling state over CDP turned "the code adds
every frame" into 45 samples within one tick (`0.001`) of `6 + 0.001 * frames`,
and measured the actual display rate at 120.2 Hz. The sampler generalized from
that run lives in [`browser/probe_speed.mjs`](../../engine_examples/browser/probe_speed.mjs).

A probe has limits too: one build, one machine, one display. It does not make the
rule universal, and it cannot measure feel.

## Authorization and scope

Use REA only on software you own or are authorized to inspect. Do not use it to
bypass DRM, licenses, authentication or anti-cheat, to extract and ship another
product's assets, or to reproduce copyrighted content. Record the mechanism and
re-implement it independently; do not lift the original's code, art or data.

## Environment pitfalls (from this branch)

- **Ghidra 12.2 requires JDK 25**, not 21. JDK 21 logs an unsupported-version
  warning and native analysis fails.
- The Ghidra release ships no macOS native components. Build them once with
  `support/gradle/gradlew buildNatives` and copy the result into the matching
  `os/mac_*` directory.
- apktool and jadx write caches under `~/Library` by default; point them at a
  writable directory (`-p`, `JADX_CACHE_DIR`, `JADX_CONFIG_DIR`, `JADX_TMP_DIR`)
  when the workspace is sandboxed.
- REA reads provider environment variables at process start. Exporting them
  after the server is running changes nothing until it restarts.
- Pinned versions, URLs and checksums for the optional backends are in
  [`extensions/exe2code/assets/`](../../assets/); they are not vendored here.

## When not to use it

- The source is available and readable: read it.
- The question is about feel, comfort or readability: play and record instead.
- The artifact is not yours and the answer would need unauthorized access.
- A redesign is wanted, not a reconstruction: "how it works" is not "what this
  game needs".
