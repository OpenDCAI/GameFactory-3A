# Recover an Android app's JNI audio chain

Analyze `<artifact>` (an APK) with REA. I own the APK or have permission to
inspect it. Install the Android backends from
[`extensions/exe2code/assets/`](../../../extensions/exe2code/assets/README.md)
first, source `env.sh`, and restart REA. Use the
[exe2code workflow](../../../agent_skills/extensions/exe2code/SKILL.md):
`decode_android_resources` and `inspect_android_package` for the manifest and
resources, `inspect_android_class` / `inspect_android_method` for the DEX, and
`inspect_android_jni_bindings` plus `analyze_function` for the native side.

Answer from evidence:

- List the exported components and requested permissions.
- Find the class that declares the native audio methods.
- Map each `native` declaration to its `Java_*` export, including the overload
  suffix, and decompile the ones on the playback path.
- Follow the call chain from the JNI entry to the audio backend, and name the
  backend from the linked libraries.

Report the argument order at the Java/native boundary, the decode path and the
error mapping. Do not run the app; label everything static.

Deliver a minimal host-side wrapper that calls the same boundary with the
recovered order, the evidence for each mapping, and the device checks that
remain.
