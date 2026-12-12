# exe2code prompts

Copy-ready prompts for the [exe2code skill](../../../../agent_skills/extensions/exe2code/SKILL.md).
Each file contains a prompt, the REA tool sequence, the evidence a good answer
must contain, and the worked result in this module.

| Prompt | Target | Worked result |
|---|---|---|
| [`01-godot-export-jump.md`](01-godot-export-jump.md) | Godot 4 export | `engine_examples/godot/` |
| [`02-browser-speed-rule.md`](02-browser-speed-rule.md) | Minified JS | `engine_examples/browser/` |
| [`03-native-ring-danmaku.md`](03-native-ring-danmaku.md) | Native PE/ELF | `engine_examples/native_cpp/` |
| [`04-android-jni-audio.md`](04-android-jni-audio.md) | Android APK + JNI | `operators/rea_reference/NOTES.md` |

Replace `<workspace>`, `<artifact>` and `<url>` before sending. Every prompt
assumes you own the artifact or have permission to inspect it; keep that
assumption when you adapt them.

Ask the agent to label **observed**, **derived**, **inferred** and **unknown**
facts, and to cite the artifact digest. A confident answer without those labels
is not a REA result.
