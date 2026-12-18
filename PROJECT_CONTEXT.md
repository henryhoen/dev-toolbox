# Project context

## Goal

Build and maintain a flexible programming workstation on **Fedora COSMIC Atomic** while keeping the Atomic host clean.

The central model is:

```text
Fedora COSMIC Atomic host
├── Toolbx / Podman / Flatpak and host integration
├── GUI development applications
│   ├── Visual Studio Code (Flatpak)
│   ├── JetBrains Toolbox (user-local tarball)
│   │   └── JetBrains IDEs (managed by Toolbox)
│   └── Cursor (user-local AppImage)
└── Toolbx: dev
    └── mutable programming environment
```

The user prefers a broad, long-lived toolbox rather than one toolbox per language/tool. Language version managers provide version flexibility inside that environment.

## Scripts

### setup-dev-toolbox.sh

JetBrains Toolbox is host-owned and setup creates a user desktop entry so COSMIC application search can launch it.

Run from the host.

Responsibilities:

- Ensure Flathub exists for the current user.
- Install VS Code as a Flatpak.
- Install JetBrains Toolbox as a user-local host application; JetBrains IDEs are installed interactively through Toolbox.
- Install/update Cursor desktop as a user-local AppImage.
- Create Toolbx container `dev` if missing.
- Install Fedora development packages in the toolbox.
- Install Kubernetes/OpenShift tooling.
- Install Oh My Zsh and configure useful plugins.
- Install SDKMAN, nvm, rustup, GHCup, and uv.
- Perform initial managed-tool installations.
- Install LuaLS manually from upstream.
- Install AI coding CLIs.
- Install the adjacent `verify-dev-toolbox.sh` into `~/.local/bin/verify-dev-toolbox`; there is no embedded verifier copy. Check that the source is readable before making system changes.
- Converge optional host ComfyUI when `WITH_COMFYUI=1` or its persisted enablement marker exists.
- Run verification at the end.

The script should be safe to rerun and acts as install + update + repair/convergence.

The setup script is also the updater: rerunning it upgrades managed infrastructure and repairs drift while leaving manager-controlled SDK/toolchain versions unchanged after bootstrap.

### cleanup-dev-toolbox.sh

Run from the host.

Responsibilities:

- Remove the selected Toolbx container (`dev` by default, configurable with `BOX`).
- Remove project-managed shared-home state so a subsequent setup is a true first-install test.
- Remove Oh My Zsh, SDKMAN, nvm, rustup/Cargo, GHCup, uv/Python, LuaLS, generated helpers/configuration, AI-tool wrappers/installations, and Cursor user-local artifacts created by this project.
- Remove the VS Code Flatpak installed by this project.
- Remove JetBrains Toolbox, its managed IDE/application tree, and JetBrains config/cache for the complete-clean-test workflow.
- Remove `~/.zshrc` for the complete-clean-test workflow so setup must recreate it.
- Stop/disable optional ComfyUI before removing shared Python state; remove its application/integration but preserve `~/ai/comfyui` user data.
- Require explicit confirmation unless `--yes` is provided.
- Be idempotent and verify cleanup at the end.

The cleanup script is part of the normal maintenance contract: when setup starts managing new persistent host/home state, cleanup should be updated in the same change.

### verify-dev-toolbox.sh

May be invoked from the host. It dispatches into `dev` and tests host + toolbox state.

The verifier intentionally collects all failures before returning non-zero. Host failures do not prevent toolbox checks, and either host failures or a nonzero toolbox result make the overall run fail. Separate summaries retain the host failure list. Setup explicitly forwards `BOX` and `VSCODE_FLATPAK`; the verifier forwards these and `CHECK_TIMEOUT` into Toolbx. Full output is designed to be pasted into Codex/ChatGPT for diagnosis.

## Full acceptance test

The strongest regression test for this repository is:

```bash
./cleanup-dev-toolbox.sh --yes
./setup-dev-toolbox.sh 2>&1 | tee setup-full-test.log
./verify-dev-toolbox.sh 2>&1 | tee verify-full-test.log
```

This is preferred before handing major changes off because Toolbx shares `$HOME`; merely creating another toolbox is not a complete first-install test for SDKMAN, nvm, rustup, GHCup, uv/Python, Oh My Zsh, LuaLS, or other user-level state.

## Tooling currently intended

### Shell/editor/general CLI

- zsh
- Oh My Zsh
- Neovim
- Git
- GitHub CLI (`gh`)
- curl/wget
- jq/yq
- ripgrep
- fd
- fzf
- direnv
- tmux
- shellcheck
- rsync
- tree
- common Unix/network diagnostic tools

### Native development

- GCC/G++
- Clang/LLVM/LLD
- Make
- CMake
- Ninja
- GDB
- LLDB
- pkg-config and common development libraries

### Java/JVM

Managed by SDKMAN after bootstrap:

- Java
- Maven
- Gradle
- Quarkus CLI

### JavaScript/Node

Managed by nvm after bootstrap:

- Node.js LTS initially
- npm follows Node

### Python

Managed by uv inside Toolbx:

- Official standalone uv/uvx under `~/.local/bin`; update the manager on every setup run without profile edits.
- Bootstrap latest stable CPython only if offline discovery finds no managed CPython. Explicit `cpython` plus `--managed-python --system` avoids project pins, active virtual environments, and Fedora's Python influencing bootstrap.
- Keep all installed Python versions, including patches, user-managed after bootstrap. Do not run `uv python upgrade` or install newer runtimes on normal reruns.
- Bootstrap with `--no-bin`; do not replace/alias host or system Python. Use project `.venv` environments, `uv pip`, or `uv sync`/`uv run`.
- Verify uv/uvx, the managed interpreter, and offline environment creation/imports/package inspection in a temporary directory.
- Cleanup removes the binaries, installer receipt, and standard uv data/cache (honoring XDG), including Python/tool environments. Preserve user uv configuration and project `.venv` directories; those environments may need recreation. Custom uv storage outside the standard directories is left alone.

This provides general Python development support. Optional ComfyUI uses a separate host-created environment described below. Never reuse a project virtual environment between host and Toolbx.

### Rust

Managed by rustup after bootstrap:

- stable Rust initially
- cargo
- rustfmt
- clippy
- rust-analyzer

### Haskell

Managed by GHCup after bootstrap:

- GHC
- Cabal
- Haskell Language Server
- Stack

The HLS verification command is deliberately:

```bash
haskell-language-server-wrapper --version
```

not `haskell-language-server --version`.

### Other languages

- Go
- Zig
- Lua + LuaRocks
- Lua Language Server (manual upstream install)
- Perl + cpanminus
- Erlang + rebar3
- Ruby + RubyGems
- GnuCOBOL
- Common Lisp: SBCL and CLISP
- Scheme: Guile
- Prolog: SWI-Prolog

### Databases

Client/development tooling only:

- SQLite (`sqlite3`, development headers)
- PostgreSQL client tools (`psql`, `pg_dump`, `pg_restore`) and `libpq-devel`

Do not install `postgresql-server` merely to obtain PostgreSQL client tools. Database servers are better run through Podman when needed.

### Containers/cloud

- Podman stays host-owned but should be usable from Toolbx integration.
- kubectl
- OpenShift `oc`
- Helm

### AI coding tools

- OpenAI Codex CLI
- Claude Code
- Cursor Agent CLI
- GitHub Copilot CLI
- Cursor desktop editor

Codex and Copilot are currently installed through the nvm-managed default Node environment. The scripts provide wrappers under `~/.local/bin` so they remain usable when nvm is lazy-loaded by Oh My Zsh.

## Optional host ComfyUI

- `comfyui-dev-toolbox.py` owns ComfyUI-specific lifecycle and probes. Main setup invokes it after Toolbx has installed the shared uv binary; it runs on the host and rejects Toolbx execution.
- `WITH_COMFYUI=1` opts in. `~/.config/dev-toolbox/comfyui-enabled` persists intent before network work so reruns repair failed installs too. Setup requires the adjacent helper when enabled; the standalone verifier uses the repository helper or its installed copy under `~/.local/lib/dev-toolbox/comfyui.py`.
- Use official stable ComfyUI releases, uv-managed CPython 3.13, and CUDA 13.0 PyTorch from the official wheel index. NVIDIA driver >=580 and `libcuda.so.1` are host prerequisites; no layering, driver changes, or system CUDA Toolkit installation.
- Bundle the latest stable official Zig compiler per application release, verify its upstream SHA-256, and generate private CC/CXX wrappers. Host Triton/PyTorch kernels need a C compiler plus libc/Python headers even when initial CUDA operations and HTTP startup succeed. Do not solve this with host RPM layering or a toolbox compiler pointing at host temporary paths.
- Preserve the exact CPython path after initial app bootstrap. Refresh ComfyUI/application packages on setup, record revision/backend/interpreter in `install.json` and installed package pins in `requirements.lock`.
- Stage each release and its host venv in a permanent uniquely named directory under `~/.local/opt/comfyui`, validate before switching `current`, retain `previous`, and prune only older clean managed releases. Refuse source modifications and unmanaged file collisions. Do not rename virtual environments, which contain absolute paths.
- Install `~/.local/bin/comfyui` and `~/.config/systemd/user/comfyui.service`. First install neither enables nor starts the service. Updates preserve enablement, and stop/restart only an already active service after candidate validation. Restore the old current link if activation fails.
- `--base-directory ~/ai/comfyui` separates persistent models, images, user workflows/settings, and custom nodes from application releases. Use loopback port 8188, offline mode, no browser launch. Models are exclusively manual: never download any during installation, update, startup probes, or verification.
- Native FP8 is selected through model workflows/loaders, never forced globally. Preserve upstream's default Dynamic VRAM behavior; do not add blanket lowvram/fast flags. FP8 storage support does not promise native accelerated FP8 compute or model-specific quality/memory fit.
- ComfyUI-GGUF is the single managed custom-node exception: clone upstream `https://github.com/molbal/ComfyUI-GGUF.git` main into each staged release's `.managed-custom-nodes/ComfyUI-GGUF`, install requirements constrained against the application packages, and record its exact commit in `install.json`. `managed-nodes.yaml` adds this release-local node search path without touching user nodes. Validate before activation; include extension source changes/commits in modification protection and pruning decisions. Existing pre-GGUF and city96 releases remain valid rollback targets; new active releases use molbal exclusively. No automatic model downloads or conversion.
- GGUF models use the GGUF UNet/CLIP loaders and existing diffusion_models/text_encoders data directories. Use molbal's explicit Dynamic VRAM diffusion and CLIP loaders to combine GGUF and Dynamic VRAM; legacy loaders remain on the older memory path. Do not mix scaled FP8 text encoders in legacy GGUF CLIP loaders or promise model-specific memory/performance results.
- Host verification collects release/lock, launcher/unit, package consistency, CUDA/Triton compilation, FP8 storage/default Dynamic VRAM support, and HTTP readiness results. Use a fresh temporary Triton cache to exercise driver compilation and the batched outer product used by FLUX text encoding; allow 120 seconds for cold JIT compilation. Startup uses empty temporary data, disables user custom nodes, whitelists only the managed GGUF extension, requires the GGUF Dynamic VRAM diffusion and all four CLIP loader registrations, reaps its child on timeout, and does not interfere with an existing server.
- Cleanup disables/stops the managed user service before deleting app/runtime state, and private Zig/Triton caches under `${XDG_CACHE_HOME:-~/.cache}/dev-toolbox/comfyui`, but retains all `~/ai/comfyui` content. The managed GGUF extension/config/dependencies are inside release directories already removed by cleanup. Cleanup and setup share a file lock to prevent concurrent removal. Other custom-node installs and dependencies remain user-managed.
- `tests/test_comfyui.py` supplies offline policy and subprocess tests; live acceptance can use a temporary installation with no models and no service enablement.

## Optional host gpu-unlock

- `gpu-unlock-dev-toolbox.py` manages this separate, explicit host boot feature. `WITH_GPU_UNLOCK=1 ./setup-dev-toolbox.sh` calls `prepare` only; default setup never advances the module or enrolls keys. Standalone `python3 ./gpu-unlock-dev-toolbox.py prepare` is preferred when the development environment is already installed.
- Require Fedora Atomic x86_64, enabled Secure Boot/shim validation and active kernel lockdown. Reject Toolbx/container/root invocation; run only individual administrative operations through sudo. Never disable verification, replace existing trust, patch NVIDIA or flash VBIOS.
- Pin official Zagitta/gpu-unlock commit `7eb51bccae0a0b7e599e084d971170e9a1e82d0c`. Discover/select one full NVIDIA display PCI address, validate its device ID against that source's recipes, and never default to `targets=all`. Reuse preparation only for the same device ID, address, kernel and revision. RTX 20/40 support is experimental upstream.
- Build dependencies and exact `kernel-devel` stay in rootless Fedora Podman containers. Verify NVIDIA inputs against pinned SHA-256 values before firmware extraction. Generate a private RSA key and a module-only certificate (shim OID `1.3.6.1.4.1.2312.16.1.2`). Only the offline `sign-file` process gets a read-only key mount and a separate directory containing a regular module copy. Build scripts and RPM packaging run without the key. Preparation leaves boot settings and trusted keys unchanged.
- State, prepared RPM/module and keys live in `~/.local/share/dev-toolbox/gpu-unlock`; installed helper/launcher are `~/.local/lib/dev-toolbox/gpu-unlock.py` and `~/.local/bin/dev-gpu-unlock`. Keys are never replaced automatically. The key directory/key require 0700/0600. A file lock serializes lifecycle mutations; artifact hashes are recorded in `install.json`.
- Match explicit C-locale `mokutil --test-key` output for the exact certificate. Fedora's mokutil 0.7.2 returns zero for an unenrolled certificate. Only an explicit unenrolled result permits import. A pending request requires reboot confirmation. Refuse blocked and ambiguous results. Installation and successful status require confirmed enrollment.
- Refuse unrelated pending deployments, tracked `initramfs-etc` overlays and unmanaged GPU module arguments (including hyphenated aliases). Layer only `dev-toolbox-gpu-unlock`. Its exact kernel-core dependency blocks kernel updates until removal/rebuild. Disable RPM stripping/debug extraction and compare extracted module bytes. Prepend the module using `05-dev-toolbox-gpu-unlock.conf` and run depmod in package scriptlets.
- Keep each installation transaction locked with `--lock-finalization`. Record the original booted ID and each staged ID, including deployment serial. Recheck ownership, local RPM requests, regeneration preferences and effective GPU arguments across transactions. A cached installed result requires the matching deployment, RPM and exact target. A discarded deployment can be reset once the module, package and arguments are absent.
- Inspect the identical signed module, firmware and driver order before adding the target and again in the new deployment created by `rpm-ostree kargs`. Only release finalization on the verified deployment. On final inspection failure attempt to remove the target while locked. Keep the staging marker for recovery. Retry with a new image using `rpm-ostree initramfs-etc --force-sync` when regeneration is already enabled, preserving dracut preferences.
- `status` is read-only and aggregates failures. Require Secure Boot/lockdown, certificate enrollment, matching running kernel, installed signed-module byte identity, loaded module with no unverified-signature taint, target kernel argument, selected NVIDIA GPU availability, and exact target success evidence from the current kernel boot journal. Later recognized resume failures invalidate earlier successes. No journal access means unconfirmed; never silently escalate or accept another GPU/boot's evidence. This proves kernel-log evidence, not a live selector read or performance gain, and runtime GPU power loss can reset the unlock.
- The main verifier checks the installed launcher with `--help` for any managed GPU state and invokes status after the independent `enabled` marker is created, including interrupted staging. Prepared-only state is reported as pending. GPU failures must not stop other host/toolbox checks.
- General development cleanup deliberately preserves the boot integration, helpers, artifacts and signing identity. `dev-gpu-unlock remove` stages removal of only its exact target argument/package. It preserves keys, certificate enrollment and local initramfs preferences (printing how to restore regeneration if appropriate). After reboot, `reset` deletes prepared artifacts/manifest but preserves the enrolled signing identity. For kernel updates: remove/reboot/reset, update/reboot OS, prepare/install/reboot. Old Atomic deployments remain recovery options; no pending deployments are discarded.
- Offline regression tests live in `tests/test_gpu_unlock.py`. Destructive cleanup fixtures must supply their own HOME and XDG directories, including `XDG_CONFIG_HOME`. Hardware acceptance still requires user MOK enrollment and booting the staged module on the actual GPU.

## Oh My Zsh decisions

The current desired plugin set is centered on tools actually present and supported by current Oh My Zsh.

Important historical correction: `cargo`, `rustup`, `fd`, and `ripgrep` were previously suggested as separate plugins but do not exist in the current installation. Rust integration is handled by the `rust` plugin and fd/ripgrep work without dedicated OMZ plugins.

The nvm plugin initializes nvm and is configured for lazy loading. SDKMAN still needs its initialization script sourced; the `sdk` plugin alone is not a replacement for SDKMAN initialization.

## Host versus toolbox policy

Host-owned examples:

- Podman
- Toolbx
- Flatpak
- rpm-ostree / bootc / host system management
- GUI IDE/editors, including JetBrains Toolbox-managed IDEs
- Optional ComfyUI and its dedicated host-created Python environment

Toolbox-owned examples:

- compilers
- language CLIs
- build tools
- Neovim
- zsh environment
- Git/dev CLI tools
- kubectl/oc/Helm
- database clients
- language servers
- AI terminal agents

Duplicating a development tool inside Toolbx even when Fedora Atomic already exposes a host copy is acceptable and often preferred. The toolbox should be a self-contained development workstation rather than accidentally depending on host package versions.

## Failure-handling philosophy

The repository exists partly so the environment never has to be rebuilt manually.

When setup fails:

1. User runs/pastes setup or verifier output.
2. Diagnose the precise Fedora/upstream mismatch.
3. Fix the script, not just the current machine.
4. Add or improve a verifier check if useful.
5. Preserve rerun safety so executing setup again repairs the environment.

Known examples that motivated this policy:

- Fedora did not provide `lua-language-server` as a DNF package, so LuaLS moved to an upstream binary install.
- Fedora did not provide `haskell-language-server`, so Haskell tooling moved to GHCup.
- HLS exposes `haskell-language-server-wrapper`, which is the command the verifier must check.
- Several previously assumed Oh My Zsh plugins no longer existed upstream and were removed.

## Expected interaction with Codex

When continuing work in Codex, a typical request can simply be:

> Read AGENTS.md and PROJECT_CONTEXT.md, inspect the current scripts, then continue maintaining this Fedora COSMIC Atomic dev-toolbox project. If I paste installer/verifier output, fix the scripts so rerunning setup resolves the issue and extend verification when appropriate.
