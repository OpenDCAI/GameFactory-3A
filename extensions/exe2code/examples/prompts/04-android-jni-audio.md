# Android: recover a JNI audio chain

Paste the prompt into an agent with REA attached. I own the APK or have
permission to inspect it. Replace `<artifact>` and `<workspace>`.

## Tool sequence

`decode_android_resources` → `inspect_android_package` →
`inspect_android_class` / `inspect_android_method` →
`inspect_android_jni_bindings` → `analyze_function` on the native side. Install
the backends from [`assets/`](../../assets/README.md) first and restart REA
after sourcing `env.sh`.

## Prompt

> Analyze `<artifact>` (an APK). Answer from evidence:
>
> 1. Decode the manifest and resource tables. List exported components and
>    requested permissions.
> 2. Decompile the DEX and find the class that declares the native audio
>    methods.
> 3. Map each `native` declaration to its `Java_*` export, including the
>    overload suffix, and decompile the ones on the playback path.
> 4. Follow the call chain from the JNI entry to the audio backend, and name the
>    backend from the linked libraries.
>
> Report the argument order at the Java/native boundary, the decode path and the
> error mapping. Do not run the app; label everything static.
>
> Then write a minimal host-side wrapper in `<workspace>` that calls the same
> boundary with the recovered order, and note which behavior still needs a
> device test.

## What a good answer includes

- Package identity, exported components and permissions.
- The exact JNI signature suffix and argument reordering.
- A call chain ending at a named backend, with the linked library that proves it.
- A device-test gap listed instead of claimed success.

## Worked result

[`NOTES.md`](../../operators/rea_reference/NOTES.md) records the Mindustry
`libarc.so` chain; [`assets/`](../../assets/README.md) installs the backends.
