# REA working notes

Conclusions from using [REA](https://github.com/morluto/rea) on this branch.
This records what it answered and where it stopped; it is not a tutorial and
not a copy of upstream code. The upstream README and its
`reverse-engineer-anything` skill remain the authority on the tool.

REA inspects a shipped artifact — native binary, JavaScript/Electron app, .NET
assembly, Android package, firmware, browser session — and returns observations
bound to the artifact digest, provider identity, coverage and limitations. It
answers "how is this feature implemented in this build?" and produces evidence,
not assets and not a game.

## Evidence discipline

- Separate **observed** (bytes, symbols, DOM), **derived** (a rule computed from
  observations), **inferred** (a hypothesis about intent) and **unknown** (not
  covered). A decompiled function proves its constants, not the runtime path.
- Bind every conclusion to the artifact digest and provider version.
- Read `limitations` before quoting; a missing symbol is not proof of absence
  when coverage is partial.
- Read the summary first, then one function, then assembly only if needed.

## Four investigation shapes

| Shape | Artifact | Proved | Did not prove |
|---|---|---|---|
| Native decompile | Mindustry `libarc.so` (Android) | JNI `Soloud.sourcePlay` argument order, `WavStream::loadMem` → `stb_vorbis`, OpenSL ES backend | Playback quality; one decompiler's overload inference |
| Package inventory | A Godot 4 export `.zip` | The shipped `.pck` holds four compiled GDSC script segments that match the source layout | That the game behaves as intended, or how it feels |
| JavaScript bundle | Web T-Rex runner `index.js` | Speed rises `0.001` per rendered frame, from `6`, capped at `13` | That difficulty is equal on another refresh rate |
| Symbol-led rebuild | `th04-port64.exe` | 8-bit angle circle, ring spacing `i*256/n`, one aim term for the whole ring, folded quarter-sine velocity | That the rebuild is byte-identical to the original |

Each shape produced one reusable artifact next to this directory:
[`browser/`](../../engine_examples/browser/),
[`godot/`](../../engine_examples/godot/) and
[`native_cpp/`](../../engine_examples/native_cpp/).

## Runtime probing

When the build runs, measure instead of asserting. Wrapping the update function
and sampling over CDP turned "the code adds every frame" into 45 samples within
one tick of `6 + 0.001 * frames`, and measured a 120.2 Hz display. The sampler is
[`browser/probe_speed.mjs`](../../engine_examples/browser/probe_speed.mjs). A probe
still covers one build, one machine and one display, and cannot measure feel.

## Environment pitfalls

- Ghidra 12.2 requires JDK 25; JDK 21 logs an unsupported-version warning and
  native analysis fails.
- No macOS native components ship with Ghidra; build them with
  `support/gradle/gradlew buildNatives`.
- apktool and jadx cache under `~/Library`; point them at a writable directory
  when the workspace is sandboxed.
- REA reads provider variables at start; restart it after exporting them.
- Pinned versions and checksums are in [`../../assets/`](../../assets/).

## Authorization

Use REA only on software you own or are authorized to inspect. Do not use it to
bypass DRM, licenses, authentication or anti-cheat, to extract and ship another
product's assets, or to reproduce copyrighted content. Record the mechanism and
re-implement it independently.
