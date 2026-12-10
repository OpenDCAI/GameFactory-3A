# assets/

Pinned external downloads for the supplements in this directory: a manifest plus a script, never the payloads.

- **Source:** the five releases listed in [`manifest.json`](manifest.json) — apktool, jadx, jadx-headless-mcp, Ghidra and Temurin JDK 25.
- **License:** per tool: Apache-2.0 for apktool, jadx, jadx-headless-mcp and Ghidra; `GPL-2.0-only WITH Classpath-exception-2.0` for the Temurin JDK. The full table is in the manifest.
- **Part used:** only the releases needed to run the REA Android/native analysis loop recorded in [`../operators/rea_reference/`](../operators/rea_reference/). No source is vendored.
- **Corresponding Skill:**
  [`agent_skills/develop_harness/README.md`](../../../agent_skills/develop_harness/README.md)
  — this is developer tooling for the harness, not an agent runtime skill.
- **Extra install:** run `./download.sh` (about 0.84 GB of downloads, roughly
  1.7 GB after extraction). Ghidra needs JDK 25; see the note below.

## Tools

| Id | Version | License | Source | Why it is here |
|---|---|---|---|---|
| `apktool` | 3.0.3 | Apache-2.0 | [iBotPeaches/Apktool](https://github.com/iBotPeaches/Apktool) | Plain-text `AndroidManifest.xml`, `res/values`, `assets/`, `lib/` |
| `jadx` | 1.5.7 | Apache-2.0 | [skylot/jadx](https://github.com/skylot/jadx) | DEX to Java, CLI only |
| `jadx-headless-mcp` | 0.8.0 | Apache-2.0 | [1013503897/jadx-headless-mcp](https://github.com/1013503897/jadx-headless-mcp) | REA's Android decompiler backend |
| `ghidra` | 12.2 | Apache-2.0 | [NationalSecurityAgency/ghidra](https://github.com/NationalSecurityAgency/ghidra) | Native decompilation and call chains |
| `jdk-25` | 25.0.5.1+2 | GPL-2.0-only WITH Classpath-exception-2.0 | [Eclipse Temurin](https://adoptium.net/) | Ghidra 12.2 refuses JDK 21 |

The four archive checksums (apktool, jadx, jadx-headless-mcp, Ghidra) are pinned
in the manifest. They were computed from the release assets and cross-checked
against the artifacts used on the `rea` branch where available. The JDK entry
resolves through the Adoptium API for the current platform and verifies the
checksum that API returns; the URL and SHA-256 recorded in the manifest are the
macOS arm64 build.

## Use

```sh
./download.sh --list                 # ids, versions, sizes, licenses, homepages
./download.sh --dry-run              # plan without writing anything
./download.sh                        # install everything into the cache
./download.sh --only apktool,jadx    # install a subset
./download.sh --check                # verify an existing installation, offline
```

The default destination is `${XDG_CACHE_HOME:-$HOME/.cache}/gf3a-extensions/rea-toolchain`.
Use `--dest DIR` to put it elsewhere. Nothing is written inside the repository
unless you point `--dest` there, and `--check` never touches the network.

A successful install writes `env.sh` and a `bin/apktool` launcher:

```sh
. ~/.cache/gf3a-extensions/rea-toolchain/env.sh
```

That exports `REA_APKTOOL_COMMAND`, `REA_JADX_MCP_JAR`, `GHIDRA_INSTALL_DIR`,
`JAVA_HOME` and the matching `PATH` entries, and only for the tools that were
actually installed. REA reads these variables at process start, so restart it
after sourcing.

## Ghidra on macOS

The 12.2 release ships no macOS native components. Build them once and place
them in the installation:

```sh
cd "$GHIDRA_INSTALL_DIR/support/gradle" && ./gradlew buildNatives
```

Then copy the produced `os/mac_arm_64` files into the same directory of the
installation. JDK 25 must already be active; JDK 21 logs an unsupported-version
warning and native analysis fails.

## Updating

Treat the manifest as a lock file. Change a version, checksum and size together,
then re-run `download.sh --force --only <id>` and `download.sh --check`. Do not
edit an installed tree by hand; reinstall instead.

## Deliberately not committed

Archives, extracted tools, caches and JDK runtimes stay out of git. Only the
manifest, the script and this README are reviewed. If a tool's license does not
allow redistribution, the manifest links to it instead of hosting it.
