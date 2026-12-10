# extensions/engine_examples/

One reusable VFX or game-feel trick per directory, in the engine that shows it
best.

Each `<engine>/` directory is self-contained, needs no build of this repository,
and opens with a one-sentence README plus the five fixed fields. These are
reading and copy sources, not runtime dependencies: no adapter or pipeline step
imports them.

| Engine | Demo | Reusable idea |
|---|---|---|
| [`godot/`](godot/) | Height-only jump | Keep collision planar and publish an air state instead of adding a physics body. |
| [`browser/`](browser/) | Frame-rate speed lab | Normalize a per-frame ramp to per-second, and prove it with a CDP probe. |
| [`native_cpp/`](native_cpp/) | Ring danmaku | Put the whole ring on a 256-step circle and rotate it with one aim term. |

Add an engine directory only when the demo exercises that engine's own API. A
genre is not an engine, and a screenshot is not a demo.
