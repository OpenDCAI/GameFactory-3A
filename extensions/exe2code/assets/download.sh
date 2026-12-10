#!/usr/bin/env bash
# Download and verify the pinned REA toolchain described in manifest.json.
#
#   ./download.sh --list
#   ./download.sh --dry-run
#   ./download.sh --only apktool,jadx --dest /tmp/rea-tools
#   ./download.sh
#   ./download.sh --check
#
# Requires bash 3.2+, curl, python3, tar, unzip and shasum or sha256sum.
# Nothing is written inside the repository unless --dest points there.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFEST="$HERE/manifest.json"
DEFAULT_DEST="${XDG_CACHE_HOME:-$HOME/.cache}/gf3a-extensions/rea-toolchain"

DEST="$DEFAULT_DEST"
ONLY=""
MODE="install"
FORCE=0

usage() {
  cat <<'EOF'
Usage: ./download.sh [options]

  --list             print the pinned tools without downloading
  --dry-run          print what would be downloaded and where
  --check            verify an existing installation, no network
  --only a,b         restrict to the listed tool ids
  --dest DIR         install somewhere other than the default cache
  --force            re-download and re-extract even if complete
  -h, --help         show this help

The default destination is $XDG_CACHE_HOME/gf3a-extensions/rea-toolchain
(or ~/.cache/gf3a-extensions/rea-toolchain). Run with --dest to keep the
download elsewhere. After a successful install, source the generated env.sh
before starting REA so it can see the providers.
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

need() {
  command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"
}

human() {
  local bytes="${1:-0}"
  if [ -z "$bytes" ] || [ "$bytes" -le 0 ] 2>/dev/null; then
    printf '?'
  elif [ "$bytes" -ge 1000000000 ]; then
    awk -v b="$bytes" 'BEGIN { printf "%.2f GB", b / 1e9 }'
  elif [ "$bytes" -ge 1000000 ]; then
    awk -v b="$bytes" 'BEGIN { printf "%.0f MB", b / 1e6 }'
  else
    awk -v b="$bytes" 'BEGIN { printf "%.0f KB", b / 1e3 }'
  fi
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{ print $1 }'
  else
    shasum -a 256 "$1" | awk '{ print $1 }'
  fi
}

safe_rm() {
  local target="$1"
  [ -n "$target" ] || die "refusing to remove an empty path"
  [ "$target" != "/" ] || die "refusing to remove /"
  case "$target" in
    "$DEST"/*) ;;
    *) die "refusing to remove $target: outside $DEST" ;;
  esac
  [ "$target" != "$DEST" ] || die "refusing to remove the install root"
  rm -rf -- "$target"
}

rows() {
  python3 - "$MANIFEST" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    data = json.load(handle)

for tool in data.get("tools", []):
    fields = [
        tool.get("id", ""),
        tool.get("version", ""),
        tool.get("kind", ""),
        tool.get("url", ""),
        tool.get("file", ""),
        tool.get("sha256", "") or "",
        str(tool.get("bytes", "") or ""),
        tool.get("license", "") or "",
        tool.get("homepage", "") or "",
        tool.get("install_dir", "") or "",
        tool.get("provides", "") or "",
        tool.get("resolver", "") or "",
        str(tool.get("release", "") or ""),
        "END",
    ]
    print("|".join(fields))
PY
}

selected() {
  if [ -z "$ONLY" ]; then
    return 0
  fi
  case ",$ONLY," in
    *",$1,"*) return 0 ;;
    *) return 1 ;;
  esac
}

download() {
  local url="$1"
  local out="$2"
  local flags=(-fL --retry 3 --retry-delay 2 --connect-timeout 20)
  if [ -t 1 ]; then
    flags+=(--progress-bar)
  else
    flags+=(--silent --show-error)
  fi
  curl "${flags[@]}" -o "$out.tmp" "$url"
  mv "$out.tmp" "$out"
}

verify() {
  local file="$1"
  local expected="$2"
  local actual
  actual="$(sha256_of "$file")"
  if [ "$actual" != "$expected" ]; then
    die "sha256 mismatch for $(basename "$file"): expected $expected, got $actual"
  fi
}

adoptium_resolve() {
  local release="$1"
  local os_name arch
  case "$(uname -s)" in
    Darwin) os_name="mac" ;;
    Linux) os_name="linux" ;;
    *) die "adoptium: unsupported operating system $(uname -s)" ;;
  esac
  case "$(uname -m)" in
    arm64 | aarch64) arch="aarch64" ;;
    x86_64 | amd64) arch="x64" ;;
    *) die "adoptium: unsupported architecture $(uname -m)" ;;
  esac
  curl -fsSL --retry 3 --connect-timeout 20 \
    "https://api.adoptium.net/v3/assets/latest/$release/hotspot?architecture=$arch&image_type=jdk&os=$os_name&vendor=eclipse" \
    | python3 -c '
import json
import sys

data = json.load(sys.stdin)
if not data:
    sys.exit("adoptium: no matching JDK build")
package = data[0]["binary"]["package"]
print(package["link"])
print(package["checksum"])
'
}

find_java_home() {
  local root="$DEST/jdk-25"
  local candidate
  [ -d "$root" ] || return 1
  candidate="$(find "$root" -maxdepth 5 -type f -path "*/bin/java" -print -quit 2>/dev/null)"
  [ -n "$candidate" ] || return 1
  dirname "$(dirname "$candidate")"
}

install_one() {
  local id="$1"
  local version="$2"
  local kind="$3"
  local url="$4"
  local file="$5"
  local sha="$6"
  local bytes="$7"
  local resolver="$8"
  local release="$9"

  if [ "$MODE" = "dry" ]; then
    local shown_url="$url"
    if [ -n "$resolver" ]; then
      shown_url="adoptium:$release (resolved at install time)"
    fi
    printf 'plan  %-18s %-10s %9s  %s\n' "$id" "$version" "$(human "$bytes")" "$shown_url"
    printf '                                -> %s\n' "$DEST/$id"
    return 0
  fi

  if [ -n "$resolver" ]; then
    [ "$resolver" = "adoptium" ] || die "$id: unsupported resolver '$resolver'"
    local resolved
    resolved="$(adoptium_resolve "$release")"
    url="$(printf '%s\n' "$resolved" | sed -n '1p')"
    sha="$(printf '%s\n' "$resolved" | sed -n '2p')"
    file="$(basename "${url%%\?*}")"
  fi

  local dir="$DEST/$id"
  local archive="$DEST/_downloads/$file"
  local marker="$dir/.complete"

  if [ "$FORCE" -eq 0 ] && [ -f "$marker" ] && [ "$(cat "$marker")" = "$sha" ]; then
    printf 'ok    %-18s %s already installed\n' "$id" "$version"
    return 0
  fi

  printf 'get   %-18s %-10s %8s  %s\n' "$id" "$version" "$(human "$bytes")" "$file"
  mkdir -p "$DEST/_downloads"
  if [ "$FORCE" -ne 0 ] || [ ! -f "$archive" ] || [ "$(sha256_of "$archive")" != "$sha" ]; then
    download "$url" "$archive"
  else
    printf '      %-18s reusing cached archive\n' ""
  fi
  verify "$archive" "$sha"

  mkdir -p "$dir"
  case "$kind" in
    jar)
      cp -f "$archive" "$dir/$file"
      ;;
    zip)
      if [ -n "$(ls -A "$dir" 2>/dev/null)" ]; then
        safe_rm "$dir"
      fi
      mkdir -p "$dir"
      unzip -q "$archive" -d "$dir"
      ;;
    jdk)
      if [ -n "$(ls -A "$dir" 2>/dev/null)" ]; then
        safe_rm "$dir"
      fi
      mkdir -p "$dir"
      tar -xzf "$archive" -C "$dir"
      ;;
    *)
      die "$id: unsupported kind '$kind'"
      ;;
  esac

  printf '%s' "$sha" >"$marker"
  printf 'done  %-18s %s -> %s\n' "$id" "$version" "$dir"
}

check_one() {
  local id="$1"
  local version="$2"
  local kind="$3"
  local file="$4"
  local sha="$5"
  local resolver="$6"
  local dir="$DEST/$id"
  local marker="$dir/.complete"
  local ok=1

  if [ ! -f "$marker" ]; then
    ok=0
  elif [ -z "$resolver" ] && [ "$(cat "$marker")" != "$sha" ]; then
    ok=0
  fi

  case "$kind" in
    jar) [ -f "$dir/$file" ] || ok=0 ;;
    zip) [ -d "$dir" ] && [ -n "$(ls -A "$dir" 2>/dev/null)" ] || ok=0 ;;
    jdk) find_java_home >/dev/null || ok=0 ;;
    *) ok=0 ;;
  esac

  if [ "$ok" -eq 1 ]; then
    printf 'PASS  %-18s %s\n' "$id" "$version"
    return 0
  fi
  printf 'FAIL  %-18s %s (run ./download.sh --only %s)\n' "$id" "$version" "$id"
  return 1
}

write_env() {
  local env_file="$DEST/env.sh"
  local jdk_home=""
  local apktool_jar=""
  local mcp_jar=""
  local ghidra_dir=""

  jdk_home="$(find_java_home || true)"
  apktool_jar="$(ls "$DEST"/apktool/*.jar 2>/dev/null | head -1 || true)"
  mcp_jar="$(ls "$DEST"/jadx-headless-mcp/*.jar 2>/dev/null | head -1 || true)"
  ghidra_dir="$(ls -d "$DEST"/ghidra/ghidra_* 2>/dev/null | head -1 || true)"

  mkdir -p "$DEST/bin"
  if [ -n "$apktool_jar" ]; then
    cat >"$DEST/bin/apktool" <<EOF
#!/usr/bin/env bash
set -euo pipefail
if [ -n "\${JAVA_HOME:-}" ] && [ -x "\$JAVA_HOME/bin/java" ]; then
  exec "\$JAVA_HOME/bin/java" -jar "$apktool_jar" "\$@"
fi
exec java -jar "$apktool_jar" "\$@"
EOF
    chmod +x "$DEST/bin/apktool"
  fi

  {
    echo '#!/usr/bin/env bash'
    echo "# Generated by extensions/exe2code/assets/download.sh. Source it before starting REA."
    echo "export GF3A_EXT_REA_TOOLCHAIN=\"$DEST\""
    if [ -n "$jdk_home" ]; then
      echo "export JAVA_HOME=\"$jdk_home\""
      echo 'export PATH="$JAVA_HOME/bin:$PATH"'
    fi
    if [ -x "$DEST/jadx/bin/jadx" ]; then
      echo "export PATH=\"$DEST/jadx/bin:\$PATH\""
    fi
    if [ -n "$apktool_jar" ]; then
      echo "export REA_APKTOOL_COMMAND=\"$DEST/bin/apktool\""
      echo "export PATH=\"$DEST/bin:\$PATH\""
    fi
    if [ -n "$mcp_jar" ]; then
      echo "export REA_JADX_MCP_JAR=\"$mcp_jar\""
    fi
    if [ -n "$ghidra_dir" ]; then
      echo "export GHIDRA_INSTALL_DIR=\"$ghidra_dir\""
      echo 'export PATH="$GHIDRA_INSTALL_DIR:$PATH"'
    fi
    echo "# REA reads these variables at process start; restart it after sourcing."
  } >"$env_file"
  chmod +x "$env_file"

  printf '\nWrote %s\n' "$env_file"
  printf 'Next: . "%s"\n' "$env_file"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --list) MODE="list" ;;
    --dry-run) MODE="dry" ;;
    --check) MODE="check" ;;
    --force) FORCE=1 ;;
    --dest)
      [ $# -ge 2 ] || die "--dest needs a path"
      DEST="$2"
      shift
      ;;
    --only)
      [ $# -ge 2 ] || die "--only needs a comma-separated list"
      ONLY="$2"
      shift
      ;;
    -h | --help) usage; exit 0 ;;
    *) die "unknown argument: $1 (try --help)" ;;
  esac
  shift
done

[ -f "$MANIFEST" ] || die "manifest not found: $MANIFEST"
need python3

case "$MODE" in
  list | dry | install)
    need curl
    need unzip
    need tar
    command -v sha256sum >/dev/null 2>&1 || command -v shasum >/dev/null 2>&1 \
      || die "missing required command: sha256sum or shasum"
    ;;
esac

if [ -n "$ONLY" ]; then
  known_ids="$(rows | cut -d'|' -f1)"
  for only_id in $(printf '%s' "$ONLY" | tr ',' ' '); do
    if ! printf '%s\n' "$known_ids" | grep -Fxq "$only_id"; then
      die "--only: unknown tool id '$only_id'"
    fi
  done
fi

if [ "$MODE" = "list" ]; then
  printf '%-20s %-10s %9s  %-44s %s\n' "ID" "VERSION" "SIZE" "LICENSE" "URL"
  while IFS='|' read -r id version kind url file sha bytes license homepage install_dir provides resolver release sentinel; do
    selected "$id" || continue
    printf '%-20s %-10s %9s  %-44s %s\n' "$id" "$version" "$(human "$bytes")" "$license" "$homepage"
  done < <(rows)
  exit 0
fi

failures=0
while IFS='|' read -r id version kind url file sha bytes license homepage install_dir provides resolver release sentinel; do
  selected "$id" || continue
  if [ "$MODE" = "check" ]; then
    if ! check_one "$id" "$version" "$kind" "$file" "$sha" "$resolver"; then
      failures=$((failures + 1))
    fi
  else
    install_one "$id" "$version" "$kind" "$url" "$file" "$sha" "$bytes" "$resolver" "$release"
  fi
done < <(rows)

if [ "$MODE" = "check" ]; then
  if [ "$failures" -ne 0 ]; then
    printf '\n%d tool(s) incomplete.\n' "$failures"
    exit 1
  fi
  printf '\nAll selected tools are installed.\n'
  exit 0
fi

if [ "$MODE" = "install" ]; then
  write_env
  if [ "$(uname -s)" = "Darwin" ] && [ -d "$DEST/ghidra" ]; then
    cat <<'EOF'

Note: Ghidra 12.2 ships no macOS native components. Build them once:
  cd "$GHIDRA_INSTALL_DIR/support/gradle" && ./gradlew buildNatives
then copy the produced os/mac_arm_64 files into the matching os/mac_arm_64
directory of the installation.
EOF
  fi
  printf '\nDone. REA reads these variables at start, so restart it after sourcing env.sh.\n'
fi
