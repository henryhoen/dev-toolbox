# Fedora COSMIC Atomic Dev Toolbox

A reproducible development workstation for **Fedora COSMIC Atomic** built around one flexible Toolbx container (`dev`) while keeping the Atomic host clean.

The project installs a broad programming environment, language/version managers, editors, cloud/database tooling, AI coding assistants, and a verification suite. Setup is intended to be rerunnable: when an upstream package or installer changes, fix the scripts and rerun them instead of repairing the machine by hand.

## Files

| File | Purpose |
|---|---|
| `setup-dev-toolbox.sh` | Idempotent install + update + repair/convergence |
| `verify-dev-toolbox.sh` | Verifies the host and complete `dev` environment |
| `cleanup-dev-toolbox.sh` | Destructively removes the managed environment for a true clean reinstall test |
| `comfyui-dev-toolbox.py` | Optional host ComfyUI installation, launcher backend, and verification probes |
| `gpu-unlock-dev-toolbox.py` | Optional signed host GPU module preparation, enrollment, activation, removal, and current-boot status |
| `tests/test_comfyui.py` | Offline ComfyUI lifecycle and HTTP probe regression tests |
| `tests/test_gpu_unlock.py` | Offline Secure Boot, GPU status, and boot lifecycle regression tests |
| `AGENTS.md` | Persistent instructions for Codex/AI agents working on this repo |
| `PROJECT_CONTEXT.md` | Design decisions and historical context |

## Architecture

```text
Fedora COSMIC Atomic host
│
├── Podman / Toolbx / Flatpak
│
├── GUI applications
│   ├── Visual Studio Code      Flatpak
│   ├── JetBrains Toolbox     user-local tarball
│   │   └── JetBrains IDEs     managed by Toolbox
│   └── Cursor                 user-local AppImage
│
└── Toolbx: dev
    ├── zsh + Oh My Zsh
    ├── Neovim
    ├── native build tools
    ├── language ecosystems
    ├── database clients
    ├── Kubernetes/OpenShift tooling
    ├── language servers
    └── AI coding CLIs
```

The host **owns the machine**. The toolbox **owns the development environment**.

## Quick start

Clone the repository on the Fedora Atomic host and run:

```bash
chmod +x \
  setup-dev-toolbox.sh \
  verify-dev-toolbox.sh \
  cleanup-dev-toolbox.sh
./setup-dev-toolbox.sh
```

Do **not** run `setup-dev-toolbox.sh` from inside the `dev` toolbox. It is a host-side orchestration script and will create/use the toolbox itself.

After setup:

```bash
toolbox enter dev
```

The setup script installs the adjacent `verify-dev-toolbox.sh` as `~/.local/bin/verify-dev-toolbox` and runs it at the end. Keep both scripts together; setup checks that the verifier is readable before making changes.

## Complete clean reinstall test

For a true end-to-end bootstrap test, use the cleanup script from the Fedora Atomic host:

```bash
./cleanup-dev-toolbox.sh
```

For non-interactive CI/manual testing where you intentionally want destructive cleanup:

```bash
./cleanup-dev-toolbox.sh --yes
```

The cleanup script removes the selected Toolbx container and the user-level development environment created/managed by this project, including Oh My Zsh, SDKMAN, nvm, rustup/Cargo, GHCup, uv/Python, LuaLS, generated development helpers/configuration, Cursor artifacts, VS Code, JetBrains Toolbox, and IDEs installed through Toolbox. It also removes `~/.zshrc` so setup can prove that it can recreate the shell configuration from scratch. Optional gpu-unlock boot integration, its standalone helper, and signing identity are preserved; remove it separately as described below.

After cleanup, perform the full acceptance cycle and capture logs:

```bash
./setup-dev-toolbox.sh 2>&1 | tee setup-full-test.log
./verify-dev-toolbox.sh 2>&1 | tee verify-full-test.log
```

If any stage fails, fix the repository scripts rather than applying one-off manual repairs.

### Testing with a throwaway toolbox

All lifecycle scripts honor the `BOX` environment variable. This lets you test against a disposable toolbox without touching the normal `dev` container:

```bash
BOX=dev-test ./setup-dev-toolbox.sh
BOX=dev-test ./verify-dev-toolbox.sh
BOX=dev-test ./cleanup-dev-toolbox.sh
```

The generated `~/.local/bin/dev-shell` helper is bound to the toolbox name used during setup. Remove the throwaway container afterwards with:

```bash
toolbox rm -f dev-test
```

Note that Toolbx shares the host user's home directory, so a throwaway toolbox is fresh for RPM/DNF packages but still sees existing user-level installations such as SDKMAN, nvm, rustup, GHCup, uv/Python, Oh My Zsh, and `~/.local`.

## Setup, update, and repair

Run from the Fedora Atomic host:

```bash
./setup-dev-toolbox.sh
```

The setup script is the single convergence command for this repository. On a fresh machine it installs the environment; on an existing machine it updates and repairs the environment it manages.

Each run handles:

- Flatpak application installation/updates
- JetBrains Toolbox installation/updates
- Cursor desktop AppImage installation/updates
- DNF upgrades inside `dev`
- required Fedora package installation
- Oh My Zsh installation/update
- SDKMAN manager + metadata updates
- nvm manager updates
- rustup manager updates
- GHCup manager updates
- uv manager updates and initial CPython bootstrap
- Lua Language Server updates
- OpenShift `oc` updates
- Claude Code, Cursor Agent, OpenAI Codex CLI, and GitHub Copilot CLI updates
- optional host ComfyUI release/dependency updates, once explicitly enabled
- generated wrappers/configuration repair
- verification at the end

### What it intentionally does not upgrade

The following manager-controlled SDK/toolchain versions remain under manual user control once initially installed:

- SDKMAN candidates: Java, Maven, Gradle, Quarkus
- nvm Node.js versions
- rustup Rust toolchains
- GHCup GHC/Cabal/HLS/Stack versions
- uv-managed Python versions (including patch versions)

This keeps project/runtime upgrades deliberate while still keeping the surrounding manager applications and development environment current.

## Verification

Run at any time from the host:

```bash
./verify-dev-toolbox.sh
```

or, after setup has installed the helper:

```bash
verify-dev-toolbox
```

The verifier checks both host-side integration and the complete environment inside `dev`. It deliberately continues after individual failures and prints separate host and toolbox summaries. It exits nonzero if either host or toolbox verification fails, and runs toolbox checks even when host checks fail. Setup forwards the selected `BOX` and `VSCODE_FLATPAK` to verification; `CHECK_TIMEOUT` controls the timeout for individual checks (20 seconds by default).

Important checks include:

```bash
nvim --version
java --version
mvn --version
gradle --version
quarkus --version
node --version
uv --version
uvx --version
rustc --version
rust-analyzer --version
ghc --version
cabal --version
haskell-language-server-wrapper --version
go version
zig version
lua-language-server --version
psql --version
kubectl version --client
oc version --client
helm version --short
codex --version
claude --version
agent --version
copilot --version
```

If setup/update fails, paste the **complete script output**, especially the verification summary. The intended maintenance workflow is to fix the repository scripts so rerunning setup repairs the machine.

## Installed development environment

### Shell and terminal tooling

- zsh
- Oh My Zsh
- Neovim
- Git
- GitHub CLI
- curl / wget
- jq / yq
- ripgrep
- fd
- fzf
- direnv
- tmux
- shellcheck
- rsync
- tree

The setup maintains toolbox-specific zsh configuration in:

```text
~/.config/dev-toolbox/zshrc
```

and inserts only a small managed source block into the user's normal `~/.zshrc`.

### C / C++ and native tools

- GCC / G++
- Clang / LLVM / LLD
- Make
- CMake
- Ninja
- GDB
- LLDB
- pkg-config
- common development headers/libraries

### Java / JVM

Managed by **SDKMAN**:

- Java
- Maven
- Gradle
- Quarkus CLI

SDKMAN candidate versions are not automatically advanced by rerunning the setup/update script.

### Node.js

Managed by **nvm**. Setup initially installs the current LTS and makes it the default.

The Oh My Zsh nvm plugin is configured for lazy loading.

### Python

Managed by **[uv](https://docs.astral.sh/uv/)** inside Toolbx. Setup installs/updates the official standalone uv and uvx binaries in `~/.local/bin`, without letting the installer change shell profiles. If no uv-managed CPython exists, setup installs the latest stable CPython available to uv. Existing managed Python versions remain unchanged on reruns, even when a project has a different Python pin or a virtual environment is active.

Python discovery during setup excludes Fedora's system Python. Bootstrap uses `--no-bin`, so setup does not create shared-home `python`/`python3` aliases or replace system Python. Use uv to select interpreters and keep dependencies in a `.venv` for each project:

```bash
toolbox enter dev
cd ~/projects/my-project
uv venv
source .venv/bin/activate
uv pip install -r requirements.txt
python --version
```

For projects with `pyproject.toml` and `uv.lock`, use `uv sync` and `uv run` instead. To deliberately add/select a Python version:

```bash
uv python install 3.13 --no-bin
uv python pin 3.13
uv venv --python 3.13
```

No global pip, Poetry, Conda, or extra Python CLI packages are installed. `uv pip` handles packages in virtual environments; `uv tool`/`uvx` are available for isolated CLI tools. Verification checks uv/uvx, a managed interpreter, and offline virtual-environment creation with standard-library imports and package inspection.

Cleanup removes uv/uvx, the standalone installer receipt, and standard uv data/cache directories (`~/.local/share/uv` and `~/.cache/uv`, honoring XDG overrides), including managed Python and uv tool environments. It preserves uv configuration and project `.venv` directories; recreate those environments after removing their underlying interpreter. Custom uv storage outside these directories is not removed. Host and Toolbx projects should use separate virtual environments even though `$HOME` is shared.

### Rust

Managed by **rustup**. Setup initially installs stable Rust plus:

- Cargo
- rustfmt
- Clippy
- rust-analyzer

### Haskell

Managed by **GHCup**:

- GHC
- Cabal
- Haskell Language Server
- Stack

For HLS, the expected executable is:

```bash
haskell-language-server-wrapper
```

### Other languages

- Go
- Zig
- Lua + LuaRocks
- Perl + cpanminus
- Erlang + rebar3
- Ruby + RubyGems
- GnuCOBOL
- Common Lisp via SBCL and CLISP
- Guile Scheme
- SWI-Prolog

Lua Language Server is installed from the upstream binary release because it is not assumed to be available as a Fedora package.

## Database tooling

Installed in the toolbox:

- SQLite CLI and development files
- PostgreSQL client/development tooling
  - `psql`
  - `pg_dump`
  - `pg_restore`
  - `libpq-devel`

The PostgreSQL server package is intentionally not required. Run database servers in Podman when needed.

## Kubernetes and OpenShift

The toolbox contains:

- kubectl
- OpenShift `oc`
- Helm

Podman remains host-owned and is used through Toolbx host integration.

## AI coding tools

The environment includes:

- OpenAI Codex CLI
- Claude Code
- Cursor desktop
- Cursor Agent CLI
- GitHub Copilot CLI

Codex and Copilot are installed into the nvm-managed default Node environment. Small wrappers in `~/.local/bin` make them available even before lazy nvm initialization.

Authentication is intentionally left to the user; the setup/verifier should not store API keys or credentials.

## Optional local image generation: ComfyUI

ComfyUI is an optional **host application**, with its own host-created uv virtual environment for direct NVIDIA driver access. Enable it from the Fedora Atomic host:

```bash
WITH_COMFYUI=1 ./setup-dev-toolbox.sh
```

Setup remembers this choice in `~/.config/dev-toolbox/comfyui-enabled`. Subsequent ordinary setup runs update/repair ComfyUI too. The default installation does not include it. `WITH_COMFYUI=0` does not undo a remembered installation; full cleanup removes the marker and application.

This NVIDIA-only integration checks `nvidia-smi` and the host CUDA driver library, requires driver series 580 or newer for CUDA 13, and supports x86_64/aarch64 where the upstream wheels are available. It uses uv-managed Python 3.13, which upstream recommends for compatibility, plus stable CUDA 13.0 PyTorch wheels. It does not layer host packages or install a system CUDA Toolkit. Each release includes a self-contained [official Zig compiler bundle](https://ziglang.org/learn/getting-started/), verified against the upstream SHA-256 checksum, for Triton/PyTorch runtime C/C++ compilation. The launcher and service set `CC`/`CXX` only for ComfyUI; no system compiler or global shell changes are needed. See the [ComfyUI installation reference](https://github.com/Comfy-Org/ComfyUI/blob/master/docs/installation.md) and [NVIDIA CUDA compatibility table](https://docs.nvidia.com/deploy/cuda-compatibility/latest/minor-version-compatibility.html).

| State | Location |
|---|---|
| Current application and host virtual environment | `~/.local/opt/comfyui/current` |
| Validated releases, previous release for recovery | `~/.local/opt/comfyui/release-*`, `~/.local/opt/comfyui/previous` |
| Private host C/C++ compiler | `current/.compiler/` |
| Release commit, exact Python path, backend/compiler, package versions | `current/install.json`, `current/requirements.lock` |
| Launcher | `~/.local/bin/comfyui` |
| Installed lifecycle/probe helper | `~/.local/lib/dev-toolbox/comfyui.py` |
| User systemd unit | `~/.config/systemd/user/comfyui.service` |
| Models | `~/ai/comfyui/models/` |
| Images, workflows/settings, custom nodes | `~/ai/comfyui/input/`, `output/`, `user/`, `custom_nodes/` |

**Setup never downloads models.** Download them manually afterwards into the appropriate model subdirectories, following the model's official ComfyUI instructions. Neither verification nor startup needs a model; successful checks establish that the application and GPU work, not that any particular generation workflow works.

Start in a host terminal with `comfyui`, or use the user service:

```bash
systemctl --user start comfyui.service
# Open http://127.0.0.1:8188
journalctl --user -u comfyui.service -f
systemctl --user stop comfyui.service
```

The first installation leaves the service stopped and disabled. To start it automatically at login, opt in separately with `systemctl --user enable comfyui.service`. Existing service enablement and running state are preserved on successful updates. The managed launcher binds to loopback and uses ComfyUI's `--offline` mode; no paid API nodes or automatic browser launch are enabled.

Each setup resolves the latest official stable ComfyUI release and refreshes its application dependencies, records their exact installed versions, and tests a new environment before switching `current`. It preserves the exact Python interpreter selected at bootstrap, even across patch releases. A failed candidate leaves the current release and running service alone; a failed service restart restores the previous current release. Two clean releases are retained; modified checkouts are never silently overwritten or pruned. Keep custom nodes outside the application checkout. Custom-node dependencies are user-managed and may need reinstalling into a new release environment.

### Larger models: FP8, GGUF, and Dynamic VRAM

Rerun `./setup-dev-toolbox.sh` to add quantized-model support to an existing enabled ComfyUI installation. No models are downloaded.

- **Native FP8:** use a model's official ComfyUI workflow and compatible FP8 weights with the built-in loaders. Where supported, `Load Diffusion Model` exposes a `weight_dtype` option such as `fp8_e4m3fn`. Select precision per workflow; setup does not force FP8 globally or change VAE precision. FP8 weight storage does not guarantee accelerated FP8 computation on every GPU.
- **Dynamic VRAM:** current upstream enables it by default. The managed launcher/service keep that default, allowing native models to offload weights as memory pressure changes. No extra `--lowvram` or experimental `--fast` flags are added. Available system RAM, disk speed, GPU memory, and activation sizes still limit practical model/resolution choices.
- **GGUF:** setup installs [ComfyUI-GGUF](https://github.com/molbal/ComfyUI-GGUF) from its upstream `main` branch into each staged release, records its exact commit, and installs its dependencies in that release's host venv. Put compatible diffusion `.gguf` files under `~/ai/comfyui/models/diffusion_models/` and use **Unet Loader (GGUF, Dynamic VRAM)**. Quantized text encoders go under `models/text_encoders/` and use the matching **GGUF, Dynamic VRAM** CLIP loader. Choose a quantization offered for the specific model; lower bit widths reduce weight memory with possible quality loss.

GGUF and FP8 are alternative weight formats. The managed molbal fork explicitly supports Dynamic VRAM through its dedicated diffusion and CLIP loader nodes. Select the nodes named **GGUF, Dynamic VRAM** in your workflow; its legacy GGUF loaders use the older memory path. Native FP8 and GGUF with Dynamic VRAM are both available; model format, quality, memory use, and speed depend on the workflow. Do not mix scaled FP8 text encoders into a legacy GGUF CLIP loader; the extension explicitly rejects that combination. See [ComfyUI's Dynamic VRAM explanation](https://blog.comfy.org/p/dynamic-vram-in-comfyui-saving-local) and the [GGUF loader implementation](https://github.com/molbal/ComfyUI-GGUF/blob/main/nodes.py).

The managed extension lives in `current/.managed-custom-nodes/ComfyUI-GGUF`, discovered via `current/managed-nodes.yaml`. User custom nodes remain under `~/ai/comfyui/custom_nodes`; avoid installing a second copy of ComfyUI-GGUF there. Setup replaces the previously managed city96 extension with molbal in the new release; the previous release remains available for rollback. GGUF updates participate in candidate validation and rollback. Modified managed GGUF checkouts block updates and are preserved during pruning. Cleanup removes the extension with the application release while preserving all user data.

Verification runs host-side dependency checks, real CUDA tensor operations plus fresh-cache Triton driver/kernel compilation, an FP8 storage/default Dynamic VRAM support check, and an isolated HTTP startup probe on a temporary port. The probe uses empty temporary data and disables custom nodes except the managed GGUF extension, whose diffusion and all four Dynamic VRAM CLIP loader registrations are required. These checks do not download models, run generation workflows, or stop an existing server; they do not prove model-specific quality, performance, or memory fit. GPU/JIT and startup checks have 120/90-second outer timeouts respectively. The GPU check exercises the batched outer-product operation used by FLUX text encoding, catching missing host compilers before a workflow fails. Run `./verify-dev-toolbox.sh` from the host to include these checks.

Cleanup stops/disables the managed service before removing ComfyUI and shared uv Python state. It removes the application (including its compiler), service, launcher, helper, enablement marker, and private compiler/Triton caches under `~/.cache/dev-toolbox/comfyui` (honoring `XDG_CACHE_HOME`), while **preserving all of `~/ai/comfyui`**, including manually downloaded models and generated work. A clean reinstall with `WITH_COMFYUI=1` reconnects to that data.

Offline regression tests (no models, package downloads, or GPU required):

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

## Optional host gpu-unlock with Secure Boot

[gpu-unlock](https://github.com/Zagitta/gpu-unlock) changes NVIDIA GPU tensor-throughput selectors before the normal NVIDIA driver binds the card. This is an experimental host boot feature, separate from ComfyUI and Toolbx. RTX 20/40 support is experimental upstream; inclusion in its PCI table does not guarantee a successful boot or a speedup. This integration currently supports x86_64 Fedora Atomic only.

Secure Boot, shim validation, and kernel lockdown **must remain enabled**. The helper never disables verification, replaces existing trusted keys, patches NVIDIA, or flashes a VBIOS. It generates a personal RSA signing key with a module-only certificate, which you explicitly enroll through MOK Manager. Enrolling the certificate extends the set of trusted module signers; signing does not prove that gpu-unlock is safe.

Prepare from the host, after booting any pending OS update:

```bash
python3 ./gpu-unlock-dev-toolbox.py prepare
# With multiple NVIDIA display GPUs, select exactly one full PCI address:
# python3 ./gpu-unlock-dev-toolbox.py prepare --target 0000:01:00.0
```

Alternatively, `WITH_GPU_UNLOCK=1 ./setup-dev-toolbox.sh` prepares it as part of setup. This flag only prepares the package; ordinary setup runs do not upgrade this boot component or repeat enrollment. The standalone command avoids rerunning the whole development setup.

Preparation pins upstream commit `7eb51bccae0a0b7e599e084d971170e9a1e82d0c` and checks the GPU against its support table. Reuse requires the same kernel, revision, PCI address and device ID. Build dependencies, including the exact running kernel's `kernel-devel`, must be available from that Fedora release's repositories. No build RPMs are layered onto the host.

The helper uses separate rootless Fedora Podman containers for building, signing and packaging. It checks the NVIDIA firmware inputs against pinned SHA-256 hashes. Only the offline signer sees the private key. It runs Fedora's `sign-file` directly on a copy of the module with no build scripts mounted. Packaging checks that the signed module bytes survive intact. Preparation installs `~/.local/bin/dev-gpu-unlock` and leaves boot settings and enrolled keys unchanged.

Then perform the two explicit host steps:

```bash
dev-gpu-unlock enroll
# Reboot and confirm "Enroll MOK" using the one-time password you chose.
dev-gpu-unlock install
# Reboot again into the new deployment.
dev-gpu-unlock status
```

`enroll` preserves existing trusted certificates and only requests import when `mokutil` explicitly reports the personal certificate as unenrolled. A pending request needs confirmation at reboot. A blocked certificate or an unreadable result stops enrollment and installation. Keep the key under `~/.local/share/dev-toolbox/gpu-unlock/keys/` private and backed up. Directory and key modes are 0700 and 0600.

`install` requires positive confirmation of MOK enrollment. An unrelated pending deployment, tracked `rpm-ostree initramfs-etc` files or existing `gpu_unlock.*` / `gpu-unlock.*` arguments block installation. The helper leaves those settings alone.

Installation layers one local signed module/firmware RPM with an exact kernel dependency and enables local initramfs regeneration. It locks deployment finalization and checks the signed module bytes, firmware and gpu-unlock-before-NVIDIA load order twice, before adding the PCI target and again in the final deployment. Only a verified deployment is released for the next reboot. The helper never reboots or loads the module in the current session.

If inspection fails, **leave finalization locked**. Correct the reported problem and retry `dev-gpu-unlock install`, or use `dev-gpu-unlock remove`. The helper attempts to remove its target after a failed final check. A retry rebuilds the rejected image while retaining existing dracut arguments. It requires the recorded booted and staged deployment identities and checks the package request and kernel arguments again. If another transaction intervened, inspect `rpm-ostree status` and `rpm-ostree kargs` before proceeding. After discarding an installation or rolling back, if the package, module and target are absent, run `dev-gpu-unlock reset` and prepare again.

### Seeing whether it worked

`dev-gpu-unlock status` reports all checks and exits nonzero unless it confirms:

- Secure Boot and kernel lockdown remain active, and the signing certificate is enrolled;
- the running kernel matches, the signed module is loaded, and its installed bytes match the prepared module;
- the chosen GPU is enabled on this boot's command line and works through the NVIDIA driver;
- the **current boot's kernel journal** contains that exact GPU's unlock success, with no later recognized unlock/resume failure.

Success ends with `UNLOCK CONFIRMED by current-boot kernel evidence.` An installed package, `nvidia-smi` alone, another GPU's success, or a previous boot's log is insufficient. Missing journal access produces an unconfirmed result. Inspect `sudo journalctl -k -b` if necessary. With managed GPU state present, `./verify-dev-toolbox.sh` runs the installed launcher with `--help`. It reports preparation as pending and adds the current-boot check once installation starts. A GPU failure still allows the remaining checks to run.

This establishes boot/resume kernel evidence, not a live hardware selector read or measured throughput. A full GPU power loss can reset the selectors. Measure application speed separately using the same workflow, model, precision and power limits; no models or benchmarks are downloaded automatically.

### Removal, recovery, and kernel updates

```bash
dev-gpu-unlock remove
# Reboot into the deployment without the GPU target/module package.
dev-gpu-unlock reset
```

Removal deletes only this integration's target argument and package request. Reset deletes prepared artifacts and the manifest once the module, package and GPU arguments are absent. Both preserve signing keys and certificate enrollment. Local initramfs regeneration is preserved because other host features may need it. If gpu-unlock enabled it and nothing else needs it, the removal output gives the command to restore the prior setting. General `cleanup-dev-toolbox.sh` preserves this entire boot integration and its helpers.

The exact kernel dependency intentionally blocks an OS kernel update until this RPM is removed. Before updating kernels, run `remove`, reboot without gpu-unlock, run `reset`, update/reboot the OS, then `prepare` and `install` for the new kernel. The retained enrolled key does not need enrolling again. Upstream code is pinned rather than automatically advanced by ordinary setup.

For a failed activated boot, remove `gpu_unlock.targets=...` in the bootloader editor for one boot, or select the previous Atomic deployment. If the GPU remains unusable, fully power off before recovery. Fedora Atomic Secure Boot installation has a [community success report](https://github.com/Zagitta/gpu-unlock/issues/80) and an [open documentation proposal](https://github.com/Zagitta/gpu-unlock/pull/79); this repository's integration still needs hardware acceptance testing on your exact GPU/kernel/driver.

## IDEs

JetBrains Toolbox is installed on the host. Setup creates a user desktop entry at `~/.local/share/applications/jetbrains-toolbox.desktop`, allowing it to be launched from COSMIC search.


### JetBrains Toolbox and JetBrains IDEs

JetBrains Toolbox is installed on the Fedora host as a user-local application under `~/.local/opt/jetbrains-toolbox`. It is not installed inside the `dev` Toolbx container.

After setup, launch it with:

```bash
jetbrains-toolbox
```

Install IntelliJ IDEA, PyCharm, CLion, or other JetBrains IDEs from Toolbox. Those IDEs are host-side GUI applications managed by Toolbox; they are not installed inside `dev`. Because Toolbx shares `$HOME`, host-side JetBrains IDEs can directly see user-managed SDKs such as SDKMAN, rustup, GHCup, and nvm data under your home directory. Tools installed only into the Toolbx filesystem remain container-side.

The setup script installs Toolbox itself but intentionally does not launch it or silently install an IDE.

### Visual Studio Code

VS Code is installed as a Flatpak. The setup attempts to install the **Dev Containers** extension so VS Code can attach to the running `dev` Toolbx container.

Recommended workflow:

```bash
toolbox enter dev
cd ~/projects/my-project
```

Then attach VS Code to the running `dev` container so language servers and compilers execute in the same environment as the project tooling.

### Cursor

Cursor desktop is installed as a user-local AppImage. Cursor Agent is installed separately inside the toolbox.

Cursor is VS Code-derived and can use a container-attached workflow where supported.

## Oh My Zsh

The configured plugin list should only contain plugins that actually exist in the current Oh My Zsh installation.

Current categories include integrations for:

- Git / Fedora utilities
- Podman
- Kubernetes / OpenShift / Helm
- Maven / Gradle / SDKMAN
- npm / nvm
- Go
- Rust
- Haskell Cabal
- Erlang rebar
- Ruby / gems
- Perl / cpanminus
- PostgreSQL
- rsync / fzf / direnv
- shell quality-of-life plugins

Do not re-add obsolete/nonexistent separate plugins such as `cargo`, `rustup`, `fd`, or `ripgrep` without verifying current upstream support.

## Design principles

1. **Keep Atomic atomic.** Avoid filling the host with layered development RPMs.
2. **One flexible toolbox.** Use `dev` as a full mutable workstation rather than creating a container per command.
3. **Use version managers where they add value.** SDKMAN, nvm, rustup, GHCup, and uv own their ecosystems.
4. **Make failures reproducible.** Fix installation scripts rather than applying undocumented manual repairs.
5. **Test everything important.** Every meaningful installed tool should have a non-interactive verifier check.
6. **Preserve user configuration.** Managed zsh snippets must not destroy unrelated dotfiles.
7. **Prefer trustworthy sources.** Fedora repositories and official upstream installers/releases come before third-party packaging.

## Continuing development with Codex

Codex automatically uses repository `AGENTS.md` instructions as project guidance. `AGENTS.md` applies to the directory tree beneath it.

After adding `AGENTS.md` and `PROJECT_CONTEXT.md` to the repository, a useful first Codex prompt is:

```text
Read AGENTS.md, README.MD, and PROJECT_CONTEXT.md, then inspect the three shell scripts.
This repository configures my Fedora COSMIC Atomic development toolbox.
Continue from that context. When I paste setup/update/verification failures, fix the scripts so rerunning setup repairs the environment rather than giving me one-off manual fixes.
```

The repository keeps `AGENTS.md` concise and uses it as a map to deeper project documentation, while the longer historical/design context lives in `PROJECT_CONTEXT.md`.
