#!/usr/bin/env bash
set -Eeuo pipefail

BOX="${BOX:-dev}"
VSCODE_FLATPAK="${VSCODE_FLATPAK:-com.visualstudio.code}"
WITH_COMFYUI="${WITH_COMFYUI:-0}"
WITH_GPU_UNLOCK="${WITH_GPU_UNLOCK:-0}"


log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\n\033[1;33mWARNING: %s\033[0m\n' "$*" >&2; }

if [[ -f /run/.toolboxenv ]]; then
  echo "Run this script on the Fedora Atomic host, not from inside a toolbox." >&2
  exit 1
fi

# Keep verification in one source file and fail before making system changes if
# this checkout is incomplete. Resolve relative to the script, not the caller.
SCRIPT_DIR="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
VERIFIER_SOURCE="$SCRIPT_DIR/verify-dev-toolbox.sh"
[[ -f "$VERIFIER_SOURCE" && -r "$VERIFIER_SOURCE" ]] || {
  echo "Verification script is missing or unreadable: $VERIFIER_SOURCE" >&2
  exit 1
}

[[ "$WITH_COMFYUI" == 0 || "$WITH_COMFYUI" == 1 ]] || {
  echo "WITH_COMFYUI must be 0 or 1." >&2
  exit 1
}
COMFYUI_SOURCE="$SCRIPT_DIR/comfyui-dev-toolbox.py"
if [[ "$WITH_COMFYUI" == 1 || -f "$HOME/.config/dev-toolbox/comfyui-enabled" ]]; then
  [[ -r "$COMFYUI_SOURCE" ]] || { echo "Missing ComfyUI helper: $COMFYUI_SOURCE" >&2; exit 1; }
fi

[[ "$WITH_GPU_UNLOCK" == 0 || "$WITH_GPU_UNLOCK" == 1 ]] || {
  echo "WITH_GPU_UNLOCK must be 0 or 1." >&2
  exit 1
}
GPU_UNLOCK_SOURCE="$SCRIPT_DIR/gpu-unlock-dev-toolbox.py"
if [[ "$WITH_GPU_UNLOCK" == 1 ]]; then
  [[ -r "$GPU_UNLOCK_SOURCE" ]] || { echo "Missing gpu-unlock helper: $GPU_UNLOCK_SOURCE" >&2; exit 1; }
fi

command -v toolbox >/dev/null || { echo "toolbox is required on the host." >&2; exit 1; }
command -v flatpak >/dev/null || { echo "flatpak is required on the host." >&2; exit 1; }

log "Ensuring Flathub is configured"
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo

log "Installing/updating Flatpak applications"
flatpak install --user -y flathub "$VSCODE_FLATPAK"
flatpak update --user -y

log "Installing/updating JetBrains Toolbox on the host"
install_jetbrains_toolbox() {
  local distribution metadata_url download_url version tmp binary
  case "$(uname -m)" in
    x86_64) distribution="linux" ;;
    aarch64) distribution="linuxARM64" ;;
    *) warn "Unsupported architecture for JetBrains Toolbox: $(uname -m)"; return 1 ;;
  esac

  metadata_url="https://data.services.jetbrains.com/products/releases?code=TBA&latest=true&type=release"
  tmp="$(mktemp -d)"
  curl -fsSL "$metadata_url" -o "$tmp/toolbox.json"
  read -r version download_url < <(
    python3 - "$distribution" "$tmp/toolbox.json" <<'PYTOOLBOX'
import json, sys
dist, path = sys.argv[1], sys.argv[2]
with open(path, encoding="utf-8") as fh:
    data = json.load(fh)["TBA"][0]
print(data["version"], data["downloads"][dist]["link"])
PYTOOLBOX
  )

  [[ -n "$version" && -n "$download_url" ]] || { warn "Could not resolve the latest JetBrains Toolbox release"; return 1; }

  mkdir -p "$HOME/.local/opt/jetbrains-toolbox" "$HOME/.local/bin" \
    "$HOME/.local/share/icons" "$HOME/.local/share/applications" \
    "$HOME/.local/share/JetBrains/Toolbox/apps" \
    "$HOME/.local/share/JetBrains/Toolbox/scripts"
  curl -fL "$download_url" -o "$tmp/jetbrains-toolbox.tar.gz"
  rm -rf "$HOME/.local/opt/jetbrains-toolbox"
  mkdir -p "$HOME/.local/opt/jetbrains-toolbox"
  tar -xzf "$tmp/jetbrains-toolbox.tar.gz" -C "$HOME/.local/opt/jetbrains-toolbox" --strip-components=1

  binary="$HOME/.local/opt/jetbrains-toolbox/bin/jetbrains-toolbox"
  [[ -x "$binary" ]] || { warn "JetBrains Toolbox executable not found after extraction"; return 1; }
  ln -sfn "$binary" "$HOME/.local/bin/jetbrains-toolbox"
  printf '%s\n' "$version" > "$HOME/.local/opt/jetbrains-toolbox/.version"

  # The current Linux Toolbox tarball ships its launcher icon at bin/toolbox.svg.
  # Install an explicit copy and reference it by absolute path. This avoids COSMIC
  # falling back to a generic application icon when icon-theme lookup misses.
  toolbox_icon="$HOME/.local/opt/jetbrains-toolbox/bin/toolbox.svg"
  if [[ -s "$toolbox_icon" ]]; then
    install -m 0644 "$toolbox_icon" "$HOME/.local/share/icons/jetbrains-toolbox.svg"
  else
    warn "JetBrains Toolbox icon not found at expected path: $toolbox_icon"
    return 1
  fi

  mkdir -p "$HOME/.local/share/applications"
  cat > "$HOME/.local/share/applications/jetbrains-toolbox.desktop" <<EOF_TOOLBOX_DESKTOP
[Desktop Entry]
Type=Application
Name=JetBrains Toolbox
Comment=Install and manage JetBrains IDEs
Exec=$HOME/.local/bin/jetbrains-toolbox
Icon=$HOME/.local/share/icons/jetbrains-toolbox.svg
Terminal=false
Categories=Development;IDE;
StartupNotify=true
EOF_TOOLBOX_DESKTOP
  chmod 0644 "$HOME/.local/share/applications/jetbrains-toolbox.desktop"
  command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true

  echo "JetBrains Toolbox installed: $version"
}
install_jetbrains_toolbox

# Dev Containers makes VS Code capable of attaching to the running Toolbx container.
# Failure is non-fatal because extension installation behavior can vary between builds.
flatpak run "$VSCODE_FLATPAK" --install-extension ms-vscode-remote.remote-containers >/dev/null 2>&1 || \
  warn "Could not preinstall VS Code Dev Containers extension; install 'Dev Containers' from VS Code if needed."

log "Installing/updating Cursor desktop as a user-local AppImage"
install_cursor_desktop() {
  local arch url tmp
  case "$(uname -m)" in
    x86_64) arch="x64" ;;
    aarch64) arch="arm64" ;;
    *) warn "Unsupported architecture for Cursor desktop: $(uname -m)"; return 0 ;;
  esac
  mkdir -p "$HOME/.local/opt/cursor" "$HOME/.local/bin" "$HOME/.local/share/applications" \
    "$HOME/.local/share/icons"
  url="https://api2.cursor.sh/updates/download/golden/linux-${arch}/cursor/"
  tmp="$(mktemp)"
  if curl -fL "$url" -o "$tmp"; then
    install -m 0755 "$tmp" "$HOME/.local/opt/cursor/cursor.AppImage"
    ln -sfn "$HOME/.local/opt/cursor/cursor.AppImage" "$HOME/.local/bin/cursor"

    # Extract Cursor's real application icon from the AppImage. Cursor's Linux
    # desktop identity is co.anysphere.cursor; older/newer AppImages may place
    # the same artwork at different paths, so use a strict priority list.
    icon_tmp="$(mktemp -d)"
    cursor_icon=""
    if (
      cd "$icon_tmp" &&
      "$HOME/.local/opt/cursor/cursor.AppImage" --appimage-extract >/dev/null 2>&1
    ); then
      for candidate in \
        "$icon_tmp/squashfs-root/co.anysphere.cursor.png" \
        "$icon_tmp/squashfs-root/usr/share/icons/hicolor/512x512/apps/co.anysphere.cursor.png" \
        "$icon_tmp/squashfs-root/usr/share/icons/hicolor/512x512/apps/cursor.png" \
        "$icon_tmp/squashfs-root/usr/share/icons/hicolor/256x256/apps/co.anysphere.cursor.png" \
        "$icon_tmp/squashfs-root/usr/share/icons/hicolor/256x256/apps/cursor.png" \
        "$icon_tmp/squashfs-root/usr/share/icons/hicolor/128x128/apps/co.anysphere.cursor.png" \
        "$icon_tmp/squashfs-root/usr/share/icons/hicolor/128x128/apps/cursor.png"; do
        if [[ -s "$candidate" ]]; then
          cursor_icon="$candidate"
          break
        fi
      done
    fi

    if [[ -n "$cursor_icon" ]]; then
      install -m 0644 "$cursor_icon" "$HOME/.local/share/icons/co.anysphere.cursor.png"
    else
      rm -rf "$icon_tmp"
      warn "Cursor AppImage did not contain a usable application icon."
      return 1
    fi
    rm -rf "$icon_tmp"

    cat > "$HOME/.local/share/applications/cursor.desktop" <<EOF
[Desktop Entry]
Name=Cursor
Comment=AI code editor
Exec=$HOME/.local/opt/cursor/cursor.AppImage %F
Icon=$HOME/.local/share/icons/co.anysphere.cursor.png
Type=Application
Categories=Development;IDE;
Terminal=false
StartupNotify=true
EOF
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
  else
    warn "Cursor desktop download failed."
  fi
  rm -f "$tmp"
}
install_cursor_desktop

# Do not launch Cursor during setup.
# Cursor's AppImage may remain in the foreground when invoked with --install-extension,
# which would block this installer. Install the Dev Containers extension from Cursor
# after first launch if desired.

log "Creating toolbox '$BOX' if necessary"
if ! toolbox run --container "$BOX" true >/dev/null 2>&1; then
  toolbox create --container "$BOX"
else
  echo "Toolbox '$BOX' already exists."
fi

log "Converging development environment inside '$BOX'"
toolbox run --container "$BOX" env DEV_TOOLBOX_NAME="$BOX" bash -s <<'INNER'
set -Eeuo pipefail

log() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn() { printf '\n\033[1;33mWARNING: %s\033[0m\n' "$*" >&2; }

log "Updating toolbox packages"
sudo dnf upgrade --refresh -y

# Packages that are expected to exist on supported Fedora releases.
PACKAGES=(
  zsh neovim git gh curl unzip zip tar gzip bzip2 xz
  jq yq ripgrep fd-find tree tmux ShellCheck rsync file which less man-db findutils
  procps-ng iproute bind-utils
  gcc gcc-c++ make cmake ninja-build gdb lldb clang llvm lld pkgconf
  openssl-devel libffi-devel gmp gmp-devel ncurses ncurses-compat-libs
  golang zig
  lua lua-devel luarocks
  perl perl-App-cpanminus
  erlang erlang-rebar3
  sbcl clisp guile30
  gnucobol
  ruby ruby-devel readline-devel libyaml-devel
  sqlite sqlite-devel
  postgresql libpq-devel
  direnv fzf
  helm
)

log "Selecting Fedora wget package"
if rpm -q wget2-wget >/dev/null 2>&1; then
  echo "wget2-wget is already installed."
elif rpm -q wget1-wget >/dev/null 2>&1; then
  echo "wget1-wget is already installed."
elif dnf -q repoquery --available wget2-wget >/dev/null 2>&1; then
  sudo dnf install -y wget2-wget
elif dnf -q repoquery --available wget1-wget >/dev/null 2>&1; then
  sudo dnf install -y wget1-wget
else
  warn "No Fedora wget provider package was found."
fi

log "Installing Fedora development packages"
AVAILABLE=()
MISSING=()
for pkg in "${PACKAGES[@]}"; do
  if dnf -q repoquery --available --qf '%{name}' "$pkg" 2>/dev/null | grep -Fxq "$pkg"; then
    AVAILABLE+=("$pkg")
  else
    MISSING+=("$pkg")
  fi
done
if ((${#AVAILABLE[@]})); then
  sudo dnf install -y "${AVAILABLE[@]}"
fi
if ((${#MISSING[@]})); then
  warn "These packages are not available in the enabled Fedora repositories and were skipped: ${MISSING[*]}"
fi

# Keep the mutable Toolbx environment tidy after upgrades.
sudo dnf autoremove -y || true

# Install only the SWI-Prolog core system.  The larger swi-prolog-full/pl
# metapackages pull in GUI/Java integration that is unnecessary for this CLI
# development toolbox.
if dnf -q repoquery --available swi-prolog-core >/dev/null 2>&1; then
  sudo dnf install -y swi-prolog-core
elif dnf -q repoquery --available swi-prolog-cli >/dev/null 2>&1; then
  sudo dnf install -y swi-prolog-cli
elif dnf -q repoquery --available swi-prolog-nox >/dev/null 2>&1; then
  sudo dnf install -y swi-prolog-nox
else
  warn "A minimal SWI-Prolog package was not found in enabled repositories."
fi

log "Installing/updating kubectl from the current stable Kubernetes RPM repository"
K8S_STABLE_VERSION="$(curl -fsSL https://dl.k8s.io/release/stable.txt)"
if [[ ! "$K8S_STABLE_VERSION" =~ ^v([0-9]+)\.([0-9]+)\.[0-9]+$ ]]; then
  echo "Could not determine the current stable Kubernetes release." >&2
  exit 1
fi
K8S_MINOR="v${BASH_REMATCH[1]}.${BASH_REMATCH[2]}"
echo "Using Kubernetes RPM repository: $K8S_MINOR"
sudo tee /etc/yum.repos.d/kubernetes.repo >/dev/null <<K8SREPO
[kubernetes]
name=Kubernetes
baseurl=https://pkgs.k8s.io/core:/stable:/${K8S_MINOR}/rpm/
enabled=1
gpgcheck=1
gpgkey=https://pkgs.k8s.io/core:/stable:/${K8S_MINOR}/rpm/repodata/repomd.xml.key
K8SREPO
sudo dnf install -y kubectl

mkdir -p "$HOME/.local/bin" "$HOME/.local/opt" "$HOME/.config/dev-toolbox"

# Fedora's guile30 package installs guile3.0. Provide the conventional
# `guile` command in the user-local path expected by tooling.
if command -v guile3.0 >/dev/null 2>&1; then
  ln -sfn "$(command -v guile3.0)" "$HOME/.local/bin/guile"
fi

log "Installing/updating Oh My Zsh"
if [[ ! -d "$HOME/.oh-my-zsh" ]]; then
  RUNZSH=no CHSH=no KEEP_ZSHRC=yes \
    sh -c "$(curl -fsSL https://raw.githubusercontent.com/ohmyzsh/ohmyzsh/master/tools/install.sh)" "" --unattended
elif [[ -x "$HOME/.oh-my-zsh/tools/upgrade.sh" ]]; then
  ZSH="$HOME/.oh-my-zsh" "$HOME/.oh-my-zsh/tools/upgrade.sh" || warn "Oh My Zsh update failed"
fi

# Use the official standalone installer to install/update uv itself. Keep
# shell integration in our managed zsh config, not uv-generated profile edits.
install_python_foundation() {
  local installer uv_bin
  uv_bin="$HOME/.local/bin/uv"
  installer="$(mktemp)"
  if curl -fsSL https://astral.sh/uv/install.sh -o "$installer" &&
      UV_INSTALL_DIR="$HOME/.local/bin" UV_NO_MODIFY_PATH=1 sh "$installer"; then
    log "uv manager installed/updated"
  else
    warn "uv installer failed; checking for a usable existing installation"
  fi
  rm -f "$installer"
  if [[ ! -x "$uv_bin" || ! -x "$HOME/.local/bin/uvx" ]]; then
    echo "uv and uvx are required for the Python environment." >&2
    return 1
  fi
  "$uv_bin" --version

  # An explicit CPython request ignores project/global version pins. --system
  # excludes active virtual environments; --managed-python excludes Fedora's
  # Python. Discovery is offline so reruns cannot download/upgrade a runtime.
  if ! "$uv_bin" python find cpython --managed-python --system --offline --no-config >/dev/null 2>&1; then
    log "Bootstrapping uv-managed CPython"
    "$uv_bin" python install cpython --no-bin --no-config
  fi
  # Do not create shared-home python/python3 aliases or upgrade installed Python.
}
log "Installing/updating Python foundation"
install_python_foundation

log "Installing/updating SDKMAN manager"
if [[ ! -s "$HOME/.sdkman/bin/sdkman-init.sh" ]]; then
  curl -fsSL 'https://get.sdkman.io?rcupdate=false' | bash
fi

if [[ -s "$HOME/.sdkman/bin/sdkman-init.sh" ]]; then
  set +u
  # shellcheck disable=SC1090
  source "$HOME/.sdkman/bin/sdkman-init.sh"
  sdk selfupdate || warn "SDKMAN self-update failed"
  sdk update || warn "SDKMAN metadata update failed"
  set -u
fi

log "Installing/updating nvm manager"
NVM_TAG="$(curl -fsSL https://api.github.com/repos/nvm-sh/nvm/releases/latest | jq -r '.tag_name // empty' 2>/dev/null)"
[[ -n "$NVM_TAG" ]] || { echo "Could not determine latest nvm release from GitHub API." >&2; exit 1; }
if [[ ! -s "$HOME/.nvm/nvm.sh" ]]; then
  PROFILE=/dev/null bash -c "curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/${NVM_TAG}/install.sh | bash"
else
  PROFILE=/dev/null bash -c "curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/${NVM_TAG}/install.sh | bash" || warn "nvm update failed"
fi

log "Installing/updating rustup manager"
if [[ ! -x "$HOME/.cargo/bin/rustup" ]]; then
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
else
  "$HOME/.cargo/bin/rustup" self update || warn "rustup self-update failed"
fi

log "Installing/updating GHCup manager"
if [[ ! -x "$HOME/.ghcup/bin/ghcup" ]]; then
  curl --proto '=https' --tlsv1.2 -sSf https://get-ghcup.haskell.org | \
    BOOTSTRAP_HASKELL_NONINTERACTIVE=1 BOOTSTRAP_HASKELL_MINIMAL=1 sh
else
  "$HOME/.ghcup/bin/ghcup" upgrade || warn "GHCup update failed"
fi

export PATH="$HOME/.ghcup/bin:$HOME/.cargo/bin:$HOME/.local/bin:$PATH"

# Bootstrap manager-controlled toolchains only when they are missing.
# Once present, their versions are intentionally left under user control.
if [[ -x "$HOME/.ghcup/bin/ghcup" ]]; then
  command -v ghc >/dev/null 2>&1 || ghcup install ghc --set || true
  command -v cabal >/dev/null 2>&1 || ghcup install cabal --set || true
  command -v haskell-language-server-wrapper >/dev/null 2>&1 || ghcup install hls --set || true
  command -v stack >/dev/null 2>&1 || ghcup install stack --set || true
fi

if [[ -x "$HOME/.cargo/bin/rustup" ]]; then
  if ! "$HOME/.cargo/bin/rustup" show active-toolchain >/dev/null 2>&1; then
    "$HOME/.cargo/bin/rustup" toolchain install stable || true
    "$HOME/.cargo/bin/rustup" default stable || true
  fi
  "$HOME/.cargo/bin/rustup" component add rustfmt clippy rust-analyzer || true
fi

if [[ -s "$HOME/.nvm/nvm.sh" ]]; then
  # shellcheck disable=SC1090
  source "$HOME/.nvm/nvm.sh"
  if [[ ! -s "$HOME/.nvm/alias/default" ]]; then
    nvm install --lts
    nvm alias default 'lts/*'
  fi
fi

log "Installing AI coding CLIs"
if [[ -s "$HOME/.nvm/nvm.sh" ]]; then
  # Codex and GitHub Copilot CLI are officially distributed through npm.
  source "$HOME/.nvm/nvm.sh"
  nvm use default >/dev/null
  npm install -g @openai/codex@latest @github/copilot@latest

  # Keep these commands usable even with the Oh My Zsh nvm plugin in lazy mode.
  for tool in codex copilot; do
    cat > "$HOME/.local/bin/$tool" <<EOF
#!/usr/bin/env bash
set -e
export NVM_DIR="\$HOME/.nvm"
. "\$NVM_DIR/nvm.sh"
NODE_BIN="\$(dirname "\$(nvm which default)")"
exec "\$NODE_BIN/$tool" "\$@"
EOF
    chmod +x "$HOME/.local/bin/$tool"
  done
fi

# Anthropic recommends the native installer; npm installation is deprecated.
if command -v claude >/dev/null 2>&1; then
  claude update || warn "Claude Code update failed"
else
  curl -fsSL https://claude.ai/install.sh | bash
fi

# Cursor's terminal Agent is independent from the Cursor desktop AppImage.
if command -v agent >/dev/null 2>&1; then
  agent update || warn "Cursor Agent update failed"
else
  curl https://cursor.com/install -fsS | bash
fi

if [[ -s "$HOME/.sdkman/bin/sdkman-init.sh" ]]; then
  # Bootstrap SDKMAN candidates only when missing. Existing candidate versions
  # remain user-managed and are not advanced by this script.
  set +u
  # shellcheck disable=SC1090
  source "$HOME/.sdkman/bin/sdkman-init.sh"

  [[ -e "$HOME/.sdkman/candidates/java/current" ]] || sdk install java || true
  [[ -e "$HOME/.sdkman/candidates/maven/current" ]] || sdk install maven || true
  [[ -e "$HOME/.sdkman/candidates/gradle/current" ]] || sdk install gradle || true
  [[ -e "$HOME/.sdkman/candidates/quarkus/current" ]] || sdk install quarkus || true

  set -u
fi

log "Installing/updating Lua Language Server"
install_luals() {
  local arch asset tag tmp luals_bin
  case "$(uname -m)" in
    x86_64) arch="x64" ;;
    aarch64) arch="arm64" ;;
    *) warn "Unsupported architecture for LuaLS binary: $(uname -m)"; return 1 ;;
  esac

  tag="$(curl -fsSL https://api.github.com/repos/LuaLS/lua-language-server/releases/latest | jq -r '.tag_name // empty')"
  [[ -n "$tag" ]] || { warn "Could not determine latest LuaLS release."; return 1; }

  asset="lua-language-server-${tag}-linux-${arch}.tar.gz"
  tmp="$(mktemp -d)"
  curl -fL "https://github.com/LuaLS/lua-language-server/releases/download/${tag}/${asset}" -o "$tmp/luals.tar.gz"

  rm -rf "$HOME/.local/opt/lua-language-server"
  mkdir -p "$HOME/.local/opt/lua-language-server"
  tar -xzf "$tmp/luals.tar.gz" -C "$HOME/.local/opt/lua-language-server"

  luals_bin="$(find "$HOME/.local/opt/lua-language-server" -type f -name lua-language-server -perm /111 -print -quit)"
  if [[ -z "$luals_bin" ]]; then
    warn "LuaLS archive did not contain an executable lua-language-server."
    rm -rf "$tmp"
    return 1
  fi

  cat > "$HOME/.local/bin/lua-language-server" <<EOF
#!/usr/bin/env bash
exec "$luals_bin" "\$@"
EOF
  chmod +x "$HOME/.local/bin/lua-language-server"

  printf '%s\n' "$tag" > "$HOME/.local/opt/lua-language-server/.version"
  rm -rf "$tmp"

  "$HOME/.local/bin/lua-language-server" --version >/dev/null
}
install_luals

log "Installing/updating OpenShift oc client"
install_oc() {
  local arch url tmp
  case "$(uname -m)" in
    x86_64) arch="linux" ;;
    aarch64) arch="linux-arm64" ;;
    *) warn "Unsupported architecture for oc binary: $(uname -m)"; return 0 ;;
  esac
  url="https://mirror.openshift.com/pub/openshift-v4/clients/ocp/latest/openshift-client-${arch}.tar.gz"
  tmp="$(mktemp -d)"
  if curl -fL "$url" -o "$tmp/oc.tar.gz"; then
    tar -xzf "$tmp/oc.tar.gz" -C "$tmp"
    install -m 0755 "$tmp/oc" "$HOME/.local/bin/oc"
  else
    warn "Automatic oc download failed. Install the client matching your OpenShift cluster manually."
  fi
  rm -rf "$tmp"
}
install_oc

log "Writing managed zsh configuration"
cat > "$HOME/.config/dev-toolbox/zshrc" <<'ZSHCONF'
# Managed by setup-dev-toolbox.sh
export ZSH="$HOME/.oh-my-zsh"
ZSH_THEME="robbyrussell"

# Load nvm lazily and honor .nvmrc when entering projects.
zstyle ':omz:plugins:nvm' lazy yes
zstyle ':omz:plugins:nvm' autoload yes
zstyle ':omz:plugins:nvm' silent-autoload yes

plugins=(
  git dnf sudo extract
  podman kubectl oc helm
  mvn gradle sdk
  npm nvm
  golang
  rust
  cabal
  rebar
  ruby gem
  perl cpanm
  postgres
  rsync fzf direnv
  colored-man-pages command-not-found history-substring-search
)

source "$ZSH/oh-my-zsh.sh"

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.ghcup/bin:$PATH"

# The Oh My Zsh `sdk` plugin provides SDKMAN completion but does not initialize SDKMAN.
# Keep SDKMAN initialization at the bottom so its selected JAVA_HOME/PATH win.
export SDKMAN_DIR="$HOME/.sdkman"
[[ -s "$SDKMAN_DIR/bin/sdkman-init.sh" ]] && source "$SDKMAN_DIR/bin/sdkman-init.sh"
ZSHCONF

# Put one stable managed hook into ~/.zshrc without clobbering personal additions.
START='# >>> dev-toolbox managed >>>'
END='# <<< dev-toolbox managed <<<'
TMP_RC="$(mktemp)"
if [[ -f "$HOME/.zshrc" ]]; then
  awk -v s="$START" -v e="$END" '
    $0==s {skip=1; next}
    $0==e {skip=0; next}
    !skip {print}
  ' "$HOME/.zshrc" > "$TMP_RC"
fi
cat > "$HOME/.zshrc" <<EOFZ
$START
[[ -f "\$HOME/.config/dev-toolbox/zshrc" ]] && source "\$HOME/.config/dev-toolbox/zshrc"
$END
EOFZ
cat "$TMP_RC" >> "$HOME/.zshrc" 2>/dev/null || true
rm -f "$TMP_RC"

log "Creating convenience wrappers"
cat > "$HOME/.local/bin/dev-shell" <<EOS
#!/usr/bin/env bash
exec toolbox run --container "$DEV_TOOLBOX_NAME" zsh -l
EOS
chmod +x "$HOME/.local/bin/dev-shell"

log "Toolbox convergence complete"
printf '\nUse: toolbox enter %s\nThen start: zsh\n\n' "$DEV_TOOLBOX_NAME"
INNER

# Boot changes and MOK enrollment stay explicit; opt-in setup only prepares a
# pinned, signed package using a disposable build container.
if [[ "$WITH_GPU_UNLOCK" == 1 ]]; then
  log "Preparing optional host gpu-unlock (Secure Boot required)"
  python3 "$GPU_UNLOCK_SOURCE" prepare
fi

# ComfyUI is an explicit host exception: its own host-created venv uses the
# NVIDIA driver directly. The shared uv binary was installed above in Toolbx.
if [[ "$WITH_COMFYUI" == 1 || -f "$HOME/.config/dev-toolbox/comfyui-enabled" ]]; then
  log "Installing/updating optional host ComfyUI (no models)"
  python3 "$COMFYUI_SOURCE" setup
fi

log "Installing verification helper"
mkdir -p "$HOME/.local/bin"
install -m 0755 "$VERIFIER_SOURCE" "$HOME/.local/bin/verify-dev-toolbox"

log "Verifying complete development environment"
if ! BOX="$BOX" VSCODE_FLATPAK="$VSCODE_FLATPAK" "$HOME/.local/bin/verify-dev-toolbox"; then
  echo
  warn "One or more verification checks failed. Paste the complete verification output when asking for a fix."
  exit 1
fi

log "Setup/update complete"
echo "Toolbox: $BOX"
echo "VS Code: $VSCODE_FLATPAK"
echo "JetBrains Toolbox: $HOME/.local/bin/jetbrains-toolbox"
echo "Install JetBrains IDEs from Toolbox after first launch."
echo
echo "For VS Code, start the '$BOX' toolbox and use Dev Containers -> Attach to Running Container."
echo "IntelliJ can directly see SDKMAN/GHCup/rustup files under your shared home; for toolbox-only system tools, use its terminal/toolchain container support where applicable."
