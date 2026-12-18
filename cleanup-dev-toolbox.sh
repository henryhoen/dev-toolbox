#!/usr/bin/env bash
set -Eeuo pipefail

BOX="${BOX:-dev}"
VSCODE_FLATPAK="${VSCODE_FLATPAK:-com.visualstudio.code}"
ASSUME_YES=0

log()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\n\033[1;33mWARNING: %s\033[0m\n' "$*" >&2; }

usage() {
  cat <<USAGE
Usage: $(basename "$0") [--yes]

Completely removes the development environment created by setup-dev-toolbox.sh.
Run this on the Fedora Atomic host, not from inside Toolbx.

Environment variables:
  BOX                  Toolbox name to remove (default: dev)
  VSCODE_FLATPAK       VS Code Flatpak ID

Options:
  -y, --yes             Skip the destructive confirmation prompt
  -h, --help            Show this help

WARNING: this intentionally removes ~/.zshrc and user-level development
manager/config directories so setup-dev-toolbox.sh can be tested from a
clean state.
USAGE
}

while (($#)); do
  case "$1" in
    -y|--yes) ASSUME_YES=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

if [[ -f /run/.toolboxenv ]]; then
  echo "Run this script on the Fedora Atomic host, not from inside a toolbox." >&2
  exit 1
fi

cat <<EOF_SUMMARY
This will remove the development environment for toolbox '$BOX', including:
  - the '$BOX' Toolbx container and everything installed in it
  - ~/.zshrc and ~/.oh-my-zsh
  - SDKMAN, nvm, rustup/Cargo, GHCup, and uv installations and managed runtimes
  - uv-managed Python/tool environments and cache (project .venv directories remain)
  - LuaLS, OpenShift oc, Codex/Copilot wrappers, Claude Code, Cursor Agent
  - Cursor desktop AppImage/configuration installed by this project
  - VS Code Flatpak, including its per-user Flatpak app data
  - JetBrains Toolbox and every IDE/application installed through Toolbox
  - JetBrains Toolbox/IDE configuration and cache managed by this clean-test workflow
  - optional ComfyUI service/application (models, images, workflows are preserved)
  - generated dev-toolbox configuration and verification helpers

Your source repositories and unrelated files in your home directory are not removed.
Optional gpu-unlock boot integration/signing keys are preserved. Remove that
separately with: dev-gpu-unlock remove (then reboot).
EOF_SUMMARY

if (( ! ASSUME_YES )); then
  printf '\nType DELETE to continue: '
  read -r answer
  [[ "$answer" == "DELETE" ]] || { echo "Cancelled."; exit 0; }
fi

# Stop the managed host application before deleting its shared uv interpreter.
# User content in ~/ai/comfyui is deliberately outside this cleanup scope.
log "Removing optional ComfyUI service and application"
COMFYUI_MANAGED=0
if [[ -f "$HOME/.config/dev-toolbox/comfyui-enabled" || -f "$HOME/.local/opt/comfyui/.managed-by-dev-toolbox" ]] ||
    { [[ -f "$HOME/.config/systemd/user/comfyui.service" ]] && grep -Fxq '# Managed by dev-toolbox' "$HOME/.config/systemd/user/comfyui.service"; } ||
    { [[ -f "$HOME/.local/bin/comfyui" ]] && grep -Fxq '# Managed by dev-toolbox' "$HOME/.local/bin/comfyui"; }; then
  COMFYUI_MANAGED=1
  mkdir -p "$HOME/.config/dev-toolbox"
  exec {comfyui_lock_fd}> "$HOME/.config/dev-toolbox/comfyui.lock"
  flock -n "$comfyui_lock_fd" || { echo "ComfyUI setup is running; retry cleanup afterwards." >&2; exit 1; }
  if [[ -f "$HOME/.config/systemd/user/comfyui.service" ]]; then
    if ! grep -Fxq '# Managed by dev-toolbox' "$HOME/.config/systemd/user/comfyui.service"; then
      echo "Refusing to remove an unmanaged comfyui.service." >&2
      exit 1
    fi
    systemctl --user disable --now comfyui.service
  fi
  if [[ -e "$HOME/.local/bin/comfyui" ]] && ! grep -Fxq '# Managed by dev-toolbox' "$HOME/.local/bin/comfyui"; then
    echo "Refusing to remove an unmanaged ComfyUI launcher." >&2
    exit 1
  fi
  if [[ -f "$HOME/.local/opt/comfyui/.managed-by-dev-toolbox" ]]; then
    rm -rf -- "$HOME/.local/opt/comfyui"
  elif [[ -e "$HOME/.local/opt/comfyui" ]]; then
    echo "Refusing to remove an unmanaged ComfyUI directory." >&2
    exit 1
  fi
  rm -f -- "$HOME/.config/systemd/user/comfyui.service" \
    "$HOME/.config/systemd/user/default.target.wants/comfyui.service" \
    "$HOME/.local/bin/comfyui"
  systemctl --user daemon-reload || warn "Could not reload user systemd after ComfyUI cleanup."
fi
rm -f -- "$HOME/.local/lib/dev-toolbox/comfyui.py"
rm -rf -- "${XDG_CACHE_HOME:-$HOME/.cache}/dev-toolbox/comfyui"

log "Removing toolbox '$BOX'"
if command -v toolbox >/dev/null 2>&1; then
  toolbox rm -f "$BOX" 2>/dev/null || true
else
  warn "toolbox command not found; skipping toolbox removal."
fi

log "Removing shell and language/version-manager state"
rm -rf -- \
  "$HOME/.oh-my-zsh" \
  "$HOME/.sdkman" \
  "$HOME/.nvm" \
  "$HOME/.rustup" \
  "$HOME/.cargo" \
  "$HOME/.ghcup" \
  "${XDG_DATA_HOME:-$HOME/.local/share}/uv" \
  "${XDG_CACHE_HOME:-$HOME/.cache}/uv" \
  "$HOME/.config/dev-toolbox"

# A clean setup test intentionally recreates ~/.zshrc from scratch.
rm -f -- "$HOME/.zshrc"

log "Removing manually installed developer tools"
rm -rf -- \
  "$HOME/.local/opt/lua-language-server" \
  "$HOME/.local/opt/cursor" \
  "$HOME/.local/opt/jetbrains-toolbox" \
  "$HOME/.local/share/JetBrains/Toolbox" \
  "$HOME/.config/JetBrains" \
  "$HOME/.cache/JetBrains" \
  "$HOME/.local/share/cursor-agent"

rm -f -- \
  "$HOME/.local/bin/uv" \
  "$HOME/.local/bin/uvx" \
  "${XDG_CONFIG_HOME:-$HOME/.config}/uv/uv-receipt.json" \
  "$HOME/.local/bin/dev-shell" \
  "$HOME/.local/bin/verify-dev-toolbox" \
  "$HOME/.local/bin/lua-language-server" \
  "$HOME/.local/bin/oc" \
  "$HOME/.local/bin/codex" \
  "$HOME/.local/bin/copilot" \
  "$HOME/.local/bin/claude" \
  "$HOME/.local/bin/agent" \
  "$HOME/.local/bin/cursor-agent" \
  "$HOME/.local/bin/cursor" \
  "$HOME/.local/bin/jetbrains-toolbox" \
  "$HOME/.local/share/applications/cursor.desktop" \
  "$HOME/.local/share/applications/jetbrains-toolbox.desktop" \
  "$HOME/.local/share/icons/co.anysphere.cursor.png" \
  "$HOME/.local/share/icons/jetbrains-toolbox.svg" \
  "$HOME/.local/share/icons/hicolor/256x256/apps/jetbrains-toolbox.png" \
  "$HOME/.config/autostart/jetbrains-toolbox.desktop"

# Native Claude Code may keep installation/configuration state here.
rm -rf -- "$HOME/.claude"

# Cursor desktop/CLI user configuration and extension state. These are removed
# because this script is specifically for a complete clean reinstall test.
rm -rf -- \
  "$HOME/.config/Cursor" \
  "$HOME/.cache/Cursor" \
  "$HOME/.cursor"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

log "Removing VS Code Flatpak and its app data"
if command -v flatpak >/dev/null 2>&1; then
  if flatpak info --user "$VSCODE_FLATPAK" >/dev/null 2>&1; then
    flatpak uninstall --user --delete-data -y "$VSCODE_FLATPAK" || true
  else
    echo "$VSCODE_FLATPAK is not installed for this user."
  fi
else
  warn "flatpak command not found; skipping Flatpak cleanup."
fi

log "Cleanup verification"
failures=0

check_absent_path() {
  local path="$1"
  if [[ -e "$path" || -L "$path" ]]; then
    printf 'FAIL  still exists: %s\n' "$path"
    failures=$((failures + 1))
  else
    printf 'PASS  removed:      %s\n' "$path"
  fi
}

if (( COMFYUI_MANAGED )); then
  check_absent_path "$HOME/.local/opt/comfyui"
  check_absent_path "$HOME/.local/bin/comfyui"
  check_absent_path "$HOME/.config/systemd/user/comfyui.service"
  check_absent_path "$HOME/.config/systemd/user/default.target.wants/comfyui.service"
fi
check_absent_path "$HOME/.local/lib/dev-toolbox/comfyui.py"
check_absent_path "${XDG_CACHE_HOME:-$HOME/.cache}/dev-toolbox/comfyui"
check_absent_path "$HOME/.zshrc"
check_absent_path "$HOME/.oh-my-zsh"
check_absent_path "$HOME/.sdkman"
check_absent_path "$HOME/.nvm"
check_absent_path "$HOME/.rustup"
check_absent_path "$HOME/.cargo"
check_absent_path "$HOME/.ghcup"
check_absent_path "$HOME/.local/bin/uv"
check_absent_path "$HOME/.local/bin/uvx"
check_absent_path "${XDG_DATA_HOME:-$HOME/.local/share}/uv"
check_absent_path "${XDG_CACHE_HOME:-$HOME/.cache}/uv"
check_absent_path "${XDG_CONFIG_HOME:-$HOME/.config}/uv/uv-receipt.json"
check_absent_path "$HOME/.config/dev-toolbox"
check_absent_path "$HOME/.local/opt/lua-language-server"
check_absent_path "$HOME/.local/opt/cursor"
check_absent_path "$HOME/.local/opt/jetbrains-toolbox"
check_absent_path "$HOME/.local/bin/jetbrains-toolbox"
check_absent_path "$HOME/.local/share/JetBrains/Toolbox"
check_absent_path "$HOME/.config/JetBrains"
check_absent_path "$HOME/.cache/JetBrains"
check_absent_path "$HOME/.local/share/applications/jetbrains-toolbox.desktop"
check_absent_path "$HOME/.config/autostart/jetbrains-toolbox.desktop"
check_absent_path "$HOME/.local/share/cursor-agent"

if command -v toolbox >/dev/null 2>&1 && toolbox run --container "$BOX" true >/dev/null 2>&1; then
  printf 'FAIL  toolbox still exists: %s\n' "$BOX"
  failures=$((failures + 1))
else
  printf 'PASS  toolbox removed: %s\n' "$BOX"
fi

if command -v flatpak >/dev/null 2>&1; then
  if flatpak info --user "$VSCODE_FLATPAK" >/dev/null 2>&1; then
    printf 'FAIL  Flatpak still installed: %s\n' "$VSCODE_FLATPAK"
    failures=$((failures + 1))
  else
    printf 'PASS  Flatpak absent: %s\n' "$VSCODE_FLATPAK"
  fi
fi

printf '\n'
if (( failures )); then
  echo "Cleanup completed with $failures verification failure(s)." >&2
  exit 1
fi

echo "Cleanup complete. The environment is ready for a fresh setup test."
echo
echo "Next run:"
echo "  ./setup-dev-toolbox.sh 2>&1 | tee setup-full-test.log"
