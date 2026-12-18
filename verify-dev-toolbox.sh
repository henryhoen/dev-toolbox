#!/usr/bin/env bash
set -uo pipefail

BOX="${BOX:-dev}"
VSCODE_FLATPAK="${VSCODE_FLATPAK:-com.visualstudio.code}"

PASS=0
FAIL=0
FAILED_TESTS=()
CHECK_TIMEOUT="${CHECK_TIMEOUT:-20}"

blue='\033[1;34m'
green='\033[1;32m'
red='\033[1;31m'
reset='\033[0m'

section() { printf '\n%b==> %s%b\n' "$blue" "$*" "$reset"; }

check() {
  local name="$1"; shift
  local output rc
  output="$(timeout --foreground "${CHECK_TIMEOUT}s" "$@" 2>&1)"; rc=$?
  if (( rc == 0 )); then
    ((PASS++))
    printf '%bPASS%b  %-34s %s\n' "$green" "$reset" "$name" "$(printf '%s' "$output" | head -n 1)"
  else
    ((FAIL++))
    FAILED_TESTS+=("$name")
    if (( rc == 124 )); then
      printf '%bFAIL%b  %-34s TIMEOUT after %ss\n' "$red" "$reset" "$name" "$CHECK_TIMEOUT"
    else
      printf '%bFAIL%b  %-34s rc=%d\n' "$red" "$reset" "$name" "$rc"
    fi
    if [[ -n "$output" ]]; then
      printf '%s\n' "$output" | sed 's/^/      /' | head -n 12
    fi
  fi
  return 0
}

check_shell() {
  local name="$1" cmd="$2"
  local output rc
  output="$(timeout --foreground "${CHECK_TIMEOUT}s" zsh -lc 'source "$HOME/.zshrc" >/dev/null 2>&1; eval "$1"' zsh "$cmd" 2>&1)"; rc=$?
  if (( rc == 0 )); then
    ((PASS++))
    printf '%bPASS%b  %-34s %s\n' "$green" "$reset" "$name" "$(printf '%s' "$output" | tail -n 1)"
  else
    ((FAIL++))
    FAILED_TESTS+=("$name")
    if (( rc == 124 )); then
      printf '%bFAIL%b  %-34s TIMEOUT after %ss\n' "$red" "$reset" "$name" "$CHECK_TIMEOUT"
    else
      printf '%bFAIL%b  %-34s rc=%d\n' "$red" "$reset" "$name" "$rc"
    fi
    printf '%s\n' "$output" | sed 's/^/      /' | head -n 16
  fi
  return 0
}


check_in_tmp() {
  local name="$1"; shift
  local tmp output rc
  tmp="$(mktemp -d)"

  output="$(
    cd "$tmp" &&
    timeout --foreground "${CHECK_TIMEOUT}s" "$@" 2>&1
  )"; rc=$?

  rm -rf "$tmp"

  if (( rc == 0 )); then
    ((PASS++))
    printf '%bPASS%b  %-34s %s\n' "$green" "$reset" "$name" "$(printf '%s' "$output" | head -n 1)"
  else
    ((FAIL++))
    FAILED_TESTS+=("$name")
    if (( rc == 124 )); then
      printf '%bFAIL%b  %-34s TIMEOUT after %ss\n' "$red" "$reset" "$name" "$CHECK_TIMEOUT"
    else
      printf '%bFAIL%b  %-34s rc=%d\n' "$red" "$reset" "$name" "$rc"
    fi
    if [[ -n "$output" ]]; then
      printf '%s\n' "$output" | sed 's/^/      /' | head -n 12
    fi
  fi
  return 0
}

check_shell_in_tmp() {
  local name="$1" cmd="$2"
  local tmp output rc
  tmp="$(mktemp -d)"

  output="$(
    timeout --foreground "${CHECK_TIMEOUT}s" \
      env DEV_VERIFY_TMP="$tmp" zsh -lc 'source "$HOME/.zshrc" >/dev/null 2>&1; cd "$DEV_VERIFY_TMP" && eval "$1"' zsh "$cmd" 2>&1
  )"; rc=$?

  rm -rf "$tmp"

  if (( rc == 0 )); then
    ((PASS++))
    printf '%bPASS%b  %-34s %s\n' "$green" "$reset" "$name" "$(printf '%s' "$output" | tail -n 1)"
  else
    ((FAIL++))
    FAILED_TESTS+=("$name")
    if (( rc == 124 )); then
      printf '%bFAIL%b  %-34s TIMEOUT after %ss\n' "$red" "$reset" "$name" "$CHECK_TIMEOUT"
    else
      printf '%bFAIL%b  %-34s rc=%d\n' "$red" "$reset" "$name" "$rc"
    fi
    if [[ -n "$output" ]]; then
      printf '%s\n' "$output" | sed 's/^/      /' | head -n 16
    fi
  fi
  return 0
}


if [[ ! -f /run/.toolboxenv ]]; then
  section "Host checks"
  check "toolbox" toolbox --version
  check "Podman host" podman --version
  check "dev toolbox exists" toolbox run --container "$BOX" true
  check "VS Code Flatpak" flatpak info --user "$VSCODE_FLATPAK"
  check "JetBrains Toolbox launcher" test -x "$HOME/.local/bin/jetbrains-toolbox"
  check "JetBrains Toolbox binary" test -x "$HOME/.local/opt/jetbrains-toolbox/bin/jetbrains-toolbox"
  check "JetBrains Toolbox version marker" test -s "$HOME/.local/opt/jetbrains-toolbox/.version"
  check "JetBrains Toolbox desktop entry" test -s "$HOME/.local/share/applications/jetbrains-toolbox.desktop"
  check "JetBrains Toolbox icon" test -s "$HOME/.local/share/icons/jetbrains-toolbox.svg"
  check "JetBrains Toolbox apps directory" test -d "$HOME/.local/share/JetBrains/Toolbox/apps"
  check "JetBrains Toolbox scripts directory" test -d "$HOME/.local/share/JetBrains/Toolbox/scripts"
  check "Cursor AppImage" test -x "$HOME/.local/opt/cursor/cursor.AppImage"
  check "Cursor desktop entry" test -s "$HOME/.local/share/applications/cursor.desktop"
  check "Cursor icon" test -s "$HOME/.local/share/icons/co.anysphere.cursor.png"

  if [[ -f "$HOME/.config/dev-toolbox/comfyui-enabled" ]]; then
    section "Optional host ComfyUI"
    COMFYUI_HELPER="$(dirname "$(readlink -f "$0")")/comfyui-dev-toolbox.py"
    [[ -r "$COMFYUI_HELPER" ]] || COMFYUI_HELPER="$HOME/.local/lib/dev-toolbox/comfyui.py"
    check "ComfyUI release and lock" python3 "$COMFYUI_HELPER" manifest
    check "ComfyUI launcher" test -x "$HOME/.local/bin/comfyui"
    check "ComfyUI service unit" systemd-analyze --user verify "$HOME/.config/systemd/user/comfyui.service"
    CHECK_TIMEOUT=120 check "ComfyUI CUDA and Triton JIT" python3 "$COMFYUI_HELPER" gpu
    check "ComfyUI FP8 and Dynamic VRAM" python3 "$COMFYUI_HELPER" memory
    check "ComfyUI dependencies" python3 "$COMFYUI_HELPER" dependencies
    CHECK_TIMEOUT=90 check "ComfyUI HTTP startup" python3 "$COMFYUI_HELPER" startup
  fi

  GPU_UNLOCK_STATE="$HOME/.local/share/dev-toolbox/gpu-unlock"
  if [[ -f "$GPU_UNLOCK_STATE/enabled" || -f "$GPU_UNLOCK_STATE/install.json" ||
        -f "$GPU_UNLOCK_STATE/.managed-by-dev-toolbox" ]]; then
    section "Optional host gpu-unlock"
    check "gpu-unlock launcher" "$HOME/.local/bin/dev-gpu-unlock" --help
  fi
  if [[ -f "$GPU_UNLOCK_STATE/enabled" ]]; then
    GPU_UNLOCK_HELPER="$(dirname "$(readlink -f "$0")")/gpu-unlock-dev-toolbox.py"
    [[ -r "$GPU_UNLOCK_HELPER" ]] || GPU_UNLOCK_HELPER="$HOME/.local/lib/dev-toolbox/gpu-unlock.py"
    check "gpu-unlock current boot" python3 "$GPU_UNLOCK_HELPER" status
  elif [[ -f "$GPU_UNLOCK_STATE/install.json" ]]; then
    printf '\ngpu-unlock is prepared or removal is pending; use dev-gpu-unlock status.\n'
  fi

  section "Toolbox checks"
  SELF="$(readlink -f "$0")"
  toolbox run --container "$BOX" env BOX="$BOX" VSCODE_FLATPAK="$VSCODE_FLATPAK" CHECK_TIMEOUT="$CHECK_TIMEOUT" bash "$SELF"
  rc=$?
  if (( rc != 0 )); then
    printf '\n%bToolbox verification reported failures.%b\n' "$red" "$reset"
  fi

  printf '\nHost verification summary: %d passed, %d failed\n' "$PASS" "$FAIL"
  if (( FAIL > 0 )); then
    printf '%bFailed host checks:%b\n' "$red" "$reset"
    printf '  - %s\n' "${FAILED_TESTS[@]}"
  fi
  if (( rc != 0 )); then
    exit "$rc"
  fi
  if (( FAIL > 0 )); then
    exit 1
  fi
  printf '%bHost and toolbox verification complete.%b\n' "$green" "$reset"
  exit 0
fi

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.ghcup/bin:$PATH"

section "Environment"
printf 'OS:           '; source /etc/os-release; printf '%s\n' "${PRETTY_NAME:-unknown}"
printf 'Architecture: %s\n' "$(uname -m)"
printf 'Kernel:       %s\n' "$(uname -r)"
printf 'PATH:         %s\n' "$PATH"

section "Toolbox identity and shell"
check "toolbox marker" test -f /run/.toolboxenv
check "zsh" zsh --version
check "Oh My Zsh directory" test -f "$HOME/.oh-my-zsh/oh-my-zsh.sh"
check "Oh My Zsh startup" env TERM=dumb zsh -f -c 'source "$HOME/.zshrc" >/dev/null 2>&1; print -r -- OMZ_STARTUP_OK'

# Verify every plugin configured by setup-dev-toolbox.sh exists in the installed OMZ tree.
OMZ_PLUGINS=(
  git dnf sudo extract podman kubectl oc helm mvn gradle sdk npm nvm golang rust
  cabal rebar ruby gem perl cpanm postgres rsync fzf direnv colored-man-pages
  command-not-found history-substring-search
)
for plugin in "${OMZ_PLUGINS[@]}"; do
  check "OMZ plugin: $plugin" test -d "$HOME/.oh-my-zsh/plugins/$plugin"
done

section "Core CLI tools"
check_in_tmp "neovim" nvim --version
check_in_tmp "git" git --version
check_in_tmp "GitHub CLI" gh --version
check_in_tmp "curl" curl --version
check_in_tmp "wget" wget --version
check_in_tmp "jq" jq --version
check_in_tmp "yq" yq --version
check_in_tmp "ripgrep" rg --version
check_in_tmp "fd" fd --version
check_in_tmp "fzf" fzf --version
check_in_tmp "direnv" direnv version
check_in_tmp "tmux" tmux -V
check_in_tmp "shellcheck" shellcheck --version
check_in_tmp "rsync" rsync --version
check_in_tmp "tree" tree --version

section "Native build toolchain"
check_in_tmp "gcc" gcc --version
check_in_tmp "g++" g++ --version
check_in_tmp "clang" clang --version
check_in_tmp "make" make --version
check_in_tmp "cmake" cmake --version
check_in_tmp "ninja" ninja --version
check_in_tmp "gdb" gdb --version
check_in_tmp "lldb" lldb --version
check_in_tmp "pkg-config" pkg-config --version

section "Java / SDKMAN"
check_shell "SDKMAN" 'sdk version | tail -n 1'
check_shell_in_tmp "Java" 'java --version 2>&1 | head -n 1'
check_shell_in_tmp "Maven" 'mvn --version | head -n 1'
check_shell_in_tmp "Gradle" 'gradle --version | grep -m1 "Gradle "'
check_shell_in_tmp "Quarkus CLI" 'quarkus --version'

section "Node / nvm"
check "nvm" bash -c 'source "$HOME/.nvm/nvm.sh" && nvm --version'
check_shell_in_tmp "Node" 'node --version'
check_shell_in_tmp "npm" 'npm --version'

section "Python / uv"
check_in_tmp "uv" uv --version
check_in_tmp "uvx" uvx --version
check_in_tmp "uv-managed CPython" bash -c '
  set -e
  python="$(uv python find cpython --managed-python --system --offline --no-config)"
  "$python" --version
'
check_in_tmp "Python virtual environment" bash -c '
  set -e
  python="$(uv python find cpython --managed-python --system --offline --no-config)"
  uv venv --offline --no-config --python "$python" .venv
  .venv/bin/python -c "import sys, ssl, sqlite3, ctypes; assert sys.prefix != sys.base_prefix; print(sys.version)"
  uv pip list --offline --no-config --python .venv/bin/python
'

section "AI coding tools"
check_shell_in_tmp "OpenAI Codex CLI" 'source "$HOME/.nvm/nvm.sh"; nvm use default >/dev/null; codex --version'
check_in_tmp "Claude Code" claude --version
check_in_tmp "Cursor Agent CLI" agent --version
check_shell_in_tmp "GitHub Copilot CLI" 'source "$HOME/.nvm/nvm.sh"; nvm use default >/dev/null; copilot --version'

section "Rust"
check_shell_in_tmp "rustup" 'rustup --version | head -n 1'
check_shell_in_tmp "rustc" 'rustc --version'
check_shell_in_tmp "cargo" 'cargo --version'
check_shell_in_tmp "rustfmt" 'rustfmt --version'
check_shell_in_tmp "clippy" 'cargo clippy --version'
check_shell_in_tmp "rust-analyzer" 'rust-analyzer --version'

section "Haskell / GHCup"
check_shell_in_tmp "GHCup" 'ghcup --version'
check_shell_in_tmp "GHC" 'ghc --version'
check_shell_in_tmp "Cabal" 'cabal --version | head -n 1'
check_shell_in_tmp "Stack" 'stack --version | head -n 1'
check_shell_in_tmp "Haskell Language Server" 'haskell-language-server-wrapper --version'

section "Other languages"
check_in_tmp "Go" go version
check_in_tmp "Zig" zig version
check_in_tmp "Lua" lua -v
check_in_tmp "LuaRocks" luarocks --version
check_in_tmp "Lua Language Server" "$HOME/.local/bin/lua-language-server" --version
check "LuaLS command path" bash -c 'command -v lua-language-server'
check "LuaLS resolved path" bash -c 'p="$(command -v lua-language-server)" && readlink -f "$p"'
check_in_tmp "Perl" perl -v
check "cpanm command" bash -c 'command -v cpanm >/dev/null'
check_in_tmp "cpanminus module" perl -MApp::cpanminus -e 'print "$App::cpanminus::VERSION\n"'
check_in_tmp "Erlang" erl -version
check_in_tmp "rebar3" rebar3 version
check_in_tmp "Ruby" ruby --version
check_in_tmp "RubyGems" gem --version
check_in_tmp "GnuCOBOL" cobc --version
check_in_tmp "SBCL" sbcl --version
check_in_tmp "CLISP" clisp --version
check_in_tmp "Guile" guile --version
check_in_tmp "SWI-Prolog" swipl --version

section "Database clients"
check_in_tmp "SQLite" sqlite3 --version
check_in_tmp "PostgreSQL psql" psql --version
check_in_tmp "PostgreSQL pg_dump" pg_dump --version
check_in_tmp "PostgreSQL pg_restore" pg_restore --version

section "Containers / Kubernetes / OpenShift"
check_in_tmp "kubectl" kubectl version --client
check_in_tmp "Helm" helm version --short
check_in_tmp "OpenShift oc" oc version --client

section "PATH and managed files"
check "user-local bin in PATH" bash -c 'command -v lua-language-server >/dev/null && command -v oc >/dev/null'
check "LuaLS version marker" test -s "$HOME/.local/opt/lua-language-server/.version"
check "managed zsh config" test -s "$HOME/.config/dev-toolbox/zshrc"

printf '\n============================================================\n'
printf 'Verification summary: %b%d passed%b, %b%d failed%b\n' "$green" "$PASS" "$reset" "$red" "$FAIL" "$reset"
if (( FAIL > 0 )); then
  printf '%bFailed checks:%b\n' "$red" "$reset"
  printf '  - %s\n' "${FAILED_TESTS[@]}"
  printf '\nPaste the complete output of this verifier when asking for a fix.\n'
  exit 1
fi
printf '%bEverything verified successfully.%b\n' "$green" "$reset"
