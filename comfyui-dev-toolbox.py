#!/usr/bin/env python3
"""Optional host ComfyUI lifecycle. Models are always installed manually."""
import argparse
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

HOME = Path.home()
ROOT = HOME / '.local/opt/comfyui'
DATA = HOME / 'ai/comfyui'
CONFIG = HOME / '.config/dev-toolbox'
ENABLED = CONFIG / 'comfyui-enabled'
HELPER = HOME / '.local/lib/dev-toolbox/comfyui.py'
LAUNCHER = HOME / '.local/bin/comfyui'
UNIT = HOME / '.config/systemd/user/comfyui.service'
REPO = 'https://github.com/Comfy-Org/ComfyUI.git'
GGUF_REPO = 'https://github.com/molbal/ComfyUI-GGUF.git'
GGUF_DYNAMIC_NODES = {
    'UnetLoaderGGUFDynamicVRAM', 'CLIPLoaderGGUFDynamicVRAM',
    'DualCLIPLoaderGGUFDynamicVRAM', 'TripleCLIPLoaderGGUFDynamicVRAM',
    'QuadrupleCLIPLoaderGGUFDynamicVRAM',
}
CUDA_INDEX = 'https://download.pytorch.org/whl/cu130'
UV = HOME / '.local/bin/uv'
GPU_TEST = """import torch
assert torch.version.cuda and torch.version.cuda.startswith("13."), torch.version.cuda
assert torch.cuda.is_available(), "CUDA unavailable on the host"
x = torch.ones((8, 8), device="cuda")
assert (x @ x)[0, 0].item() == 8
# Driver initialization builds Triton's C extension; this needs a host compiler.
from triton.runtime import driver
driver.active.get_current_device()
# This outer-product shape exercises the Triton path used by FLUX text encoding.
a = torch.ones((2, 32, 1), device="cuda")
b = torch.ones((2, 1, 64), device="cuda")
assert torch.bmm(a, b).sum().item() == 4096
print(torch.__version__, torch.version.cuda, torch.cuda.get_device_name(0))
"""


def run(*args, capture=False, **kwargs):
    result = subprocess.run([str(a) for a in args], check=True, text=True,
                            stdout=subprocess.PIPE if capture else None, **kwargs)
    return result.stdout.strip() if capture else ''


def uv(*args, **kwargs):
    # Never inherit a project, active venv, backend or index from the calling shell.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('UV_', 'PIP_', 'PYTHON')) and k != 'VIRTUAL_ENV'}
    return run(UV, '--no-config', *args, env=env, **kwargs)


def install_compiler(release):
    """Use the official self-contained Zig bundle, including libc headers."""
    with urllib.request.urlopen('https://ziglang.org/download/index.json', timeout=30) as response:
        index = json.load(response)
    versions = [v for v in index if re.fullmatch(r'\d+\.\d+\.\d+', v)]
    version = max(versions, key=lambda v: tuple(map(int, v.split('.'))))
    asset = index[version][f'{platform.machine()}-linux']
    url, checksum = asset['tarball'], asset['shasum']
    if not url.startswith('https://ziglang.org/') or not re.fullmatch(r'[0-9a-f]{64}', checksum):
        raise RuntimeError('Invalid Zig release metadata.')
    compiler = release / '.compiler'
    compiler.mkdir()
    archive = compiler / 'zig.tar.xz'
    print('Installing host JIT compiler: Zig', version, flush=True)
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, archive.open('wb') as output:
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
            output.write(chunk)
    if digest.hexdigest() != checksum:
        raise RuntimeError('Zig archive checksum mismatch.')
    with tarfile.open(archive, 'r:xz') as bundle:
        bundle.extractall(compiler, filter='data')
    archive.unlink()
    binaries = list(compiler.glob('*/zig'))
    if len(binaries) != 1:
        raise RuntimeError('Zig archive did not contain exactly one compiler.')
    zig = binaries[0]
    run(zig, 'version')
    # Triton expects CC/CXX to name a single executable, not "zig cc".
    for name, mode in (('cc', 'cc'), ('c++', 'c++')):
        wrapper = compiler / name
        wrapper.write_text(f'#!/usr/bin/env bash\nset -e\nexec "$(dirname "$(readlink -f "$0")")/{zig.parent.name}/zig" {mode} "$@"\n')
        wrapper.chmod(0o755)
    return {'version': version, 'url': url, 'sha256': checksum}


def runtime_env(release):
    env = os.environ.copy()
    cache = Path(env.get('XDG_CACHE_HOME') or HOME / '.cache') / 'dev-toolbox/comfyui'
    env.update(CC=str(release / '.compiler/cc'), CXX=str(release / '.compiler/c++'),
               ZIG_GLOBAL_CACHE_DIR=str(cache / 'zig'), TRITON_CACHE_DIR=str(cache / 'triton'))
    return env


def run_gpu_test(release):
    if not os.access(release / '.compiler/cc', os.X_OK):
        raise RuntimeError('ComfyUI host JIT compiler is missing; rerun setup to install it.')
    # A fresh Triton cache ensures previous successful compilation cannot hide
    # missing compiler/header/linker dependencies on a later verification run.
    with tempfile.TemporaryDirectory(prefix='dev-toolbox-comfy-jit-') as name:
        env = runtime_env(release)
        env['TRITON_CACHE_DIR'] = name
        run(python_for(release), '-c', GPU_TEST, env=env)


def host_preflight():
    if Path('/run/.toolboxenv').exists():
        raise RuntimeError('ComfyUI must run on the host, not inside Toolbx.')
    if platform.machine() not in ('x86_64', 'aarch64'):
        raise RuntimeError('ComfyUI NVIDIA installation supports x86_64/aarch64.')
    drivers = run('nvidia-smi', '--query-gpu=driver_version', '--format=csv,noheader', capture=True)
    if not drivers or any(int(v.split('.')[0]) < 580 for v in drivers.splitlines()):
        raise RuntimeError('CUDA 13 requires an NVIDIA driver from series 580 or newer.')
    ctypes.CDLL('libcuda.so.1')
    print('Host NVIDIA driver:', drivers.replace('\n', ', '), flush=True)


def current_release():
    link = ROOT / 'current'
    if not link.is_symlink():
        raise RuntimeError('ComfyUI has no current release; rerun setup with WITH_COMFYUI=1.')
    release = link.resolve()
    if release.parent != ROOT.resolve() or not (release / 'install.json').is_file():
        raise RuntimeError('ComfyUI current release is outside the managed installation.')
    return release


def source_clean(release):
    manifest = json.loads((release / 'install.json').read_text())
    sources = [(release, manifest['commit'])]
    if 'gguf' in manifest:
        sources.append((release / '.managed-custom-nodes/ComfyUI-GGUF', manifest['gguf']['commit']))
    return all(not run('git', '-C', path, 'status', '--porcelain', capture=True)
               and run('git', '-C', path, 'rev-parse', 'HEAD', capture=True) == commit
               for path, commit in sources)


def clean_source(release):
    if not source_clean(release):
        raise RuntimeError(f'Local ComfyUI changes found in {release}; preserve them outside the managed checkout before updating.')


def python_for(release):
    return release / '.venv/bin/python'


def server_command(release, data, port):
    command = [str(python_for(release)), str(release / 'main.py'),
            '--base-directory', str(data), '--listen', '127.0.0.1', '--port', str(port),
            '--disable-auto-launch', '--offline']
    config = release / 'managed-nodes.yaml'
    if config.is_file():
        command += ['--extra-model-paths-config', str(config)]
    return command


def install_gguf(release, constraints):
    """Keep the managed extension/dependencies in the staged release, not user data."""
    nodes = release / '.managed-custom-nodes'
    nodes.mkdir()
    checkout = nodes / 'ComfyUI-GGUF'
    run('git', 'clone', '--depth', '1', '--branch', 'main', GGUF_REPO, checkout)
    uv('pip', 'install', '--python', python_for(release), '--index-url', 'https://pypi.org/simple',
       '-r', checkout / 'requirements.txt', '-c', constraints)
    # JSON is a YAML subset; relative paths survive home-directory aliases.
    (release / 'managed-nodes.yaml').write_text(json.dumps({
        'dev_toolbox': {'custom_nodes': '.managed-custom-nodes'}
    }) + '\n')
    return {'repo': GGUF_REPO, 'commit': run('git', '-C', checkout, 'rev-parse', 'HEAD', capture=True)}


def check_memory_support(release):
    run(python_for(release), '-c', '''
import torch
from comfy.cli_args import parser, enables_dynamic_vram
assert enables_dynamic_vram(), "Dynamic VRAM is not enabled by default"
parser.parse_args(["--fp8_e4m3fn-unet", "--fp8_e4m3fn-text-enc"])
x = torch.ones(8, device="cuda")
assert torch.equal(x.to(torch.float8_e4m3fn).float(), x)
import comfy_aimdo.control
print("Native FP8 storage and Dynamic VRAM support available")
''', cwd=release, env=runtime_env(release))


def probe_server(release):
    """Use empty data and only managed nodes; never load/download models."""
    manifest = release / 'install.json'
    if manifest.is_file() and 'gguf' in json.loads(manifest.read_text()):
        if not (release / 'managed-nodes.yaml').is_file() or not (
                release / '.managed-custom-nodes/ComfyUI-GGUF/__init__.py').is_file():
            raise RuntimeError('Managed GGUF installation is incomplete; rerun setup.')
    with tempfile.TemporaryDirectory(prefix='dev-toolbox-comfyui-') as name:
        temp = Path(name)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        with (temp / 'server.log').open('w+') as log:
            command = server_command(release, temp, port) + ['--disable-all-custom-nodes']
            managed_gguf = (release / 'managed-nodes.yaml').is_file()
            if managed_gguf:
                command += ['--whitelist-custom-nodes', 'ComfyUI-GGUF']
            process = subprocess.Popen(command,
                                       cwd=release, stdout=log, stderr=subprocess.STDOUT,
                                       env=runtime_env(release), start_new_session=True)
            try:
                deadline = time.monotonic() + 60
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        with opener.open(f'http://127.0.0.1:{port}/system_stats', timeout=1) as response:
                            stats = json.load(response)
                        if 'system' in stats and 'devices' in stats and process.poll() is None:
                            if managed_gguf:
                                with opener.open(f'http://127.0.0.1:{port}/object_info', timeout=2) as response:
                                    nodes = json.load(response)
                                if not GGUF_DYNAMIC_NODES.issubset(nodes):
                                    raise RuntimeError('Managed GGUF Dynamic VRAM loaders did not register:\n' +
                                                       (temp / 'server.log').read_text()[-12000:])
                            print('ComfyUI HTTP readiness passed (no models).', flush=True)
                            return
                    except (OSError, ValueError, urllib.error.URLError):
                        pass
                    time.sleep(0.25)
                log.seek(0)
                raise RuntimeError('ComfyUI startup failed:\n' + log.read()[-12000:])
            finally:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()


def point_link(name, release):
    pending = ROOT / (name + '.new')
    pending.unlink(missing_ok=True)
    pending.symlink_to(release.name)
    pending.replace(ROOT / name)


def write_integration():
    HELPER.parent.mkdir(parents=True, exist_ok=True)
    if Path(__file__).resolve() != HELPER.resolve():
        shutil.copyfile(__file__, HELPER)
    LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
    LAUNCHER.write_text('''#!/usr/bin/env bash
# Managed by dev-toolbox
set -Eeuo pipefail
exec /usr/bin/python3 "$HOME/.local/lib/dev-toolbox/comfyui.py" run "$@"
''')
    LAUNCHER.chmod(0o755)
    UNIT.parent.mkdir(parents=True, exist_ok=True)
    UNIT.write_text('''# Managed by dev-toolbox
[Unit]
Description=ComfyUI local image generation
ConditionPathExists=%h/.config/dev-toolbox/comfyui-enabled

[Service]
Type=simple
ExecStart="%h/.local/bin/comfyui"
WorkingDirectory=%h
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
''')
    run('systemctl', '--user', 'daemon-reload')


def latest_tag():
    request = urllib.request.Request('https://api.github.com/repos/Comfy-Org/ComfyUI/releases/latest',
                                     headers={'User-Agent': 'dev-toolbox'})
    with urllib.request.urlopen(request, timeout=30) as response:
        metadata = json.load(response)
    tag = metadata.get('tag_name', '')
    if metadata.get('draft') or metadata.get('prerelease') or not re.fullmatch(r'v\d+\.\d+\.\d+', tag):
        raise RuntimeError('Could not resolve a stable ComfyUI release.')
    return tag


def setup():
    host_preflight()
    if not UV.is_file():
        raise RuntimeError('Run the main setup to install the uv Python foundation first.')
    for path in (UNIT, LAUNCHER):
        if path.exists() and '# Managed by dev-toolbox' not in path.read_text().splitlines()[:3]:
            raise RuntimeError(f'Refusing to overwrite an unmanaged file: {path}')
    if ROOT.exists() and not (ROOT / '.managed-by-dev-toolbox').is_file():
        raise RuntimeError(f'Refusing to overwrite an unmanaged installation: {ROOT}')
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / '.managed-by-dev-toolbox').touch()
    old = current_release() if (ROOT / 'current').is_symlink() else None
    if old:
        clean_source(old)
    tag = latest_tag()
    # Keep the exact bootstrap interpreter on subsequent updates, including patches.
    if old:
        interpreter = json.loads((old / 'install.json').read_text())['python']
        if not Path(interpreter).is_file():
            raise RuntimeError('Recorded ComfyUI Python is missing. Restore it or clean/reinstall ComfyUI.')
    else:
        try:
            interpreter = uv('python', 'find', '3.13', '--managed-python', '--system', '--offline', '--resolve-links', capture=True)
        except subprocess.CalledProcessError:
            uv('python', 'install', '3.13', '--no-bin')
            interpreter = uv('python', 'find', '3.13', '--managed-python', '--system', '--offline', '--resolve-links', capture=True)
    print('ComfyUI release:', tag, 'Python:', interpreter, flush=True)
    candidate = Path(tempfile.mkdtemp(prefix='release-', dir=ROOT)).resolve()
    try:
        run('git', 'clone', '--depth', '1', '--branch', tag, REPO, candidate)
        # Only these generated files belong alongside the upstream checkout.
        with (candidate / '.git/info/exclude').open('a') as exclude:
            exclude.write('\n.venv/\n.compiler/\n.managed-custom-nodes/\nmanaged-nodes.yaml\ninstall.json\nrequirements.lock\ntorch-constraints.txt\n')
        compiler = install_compiler(candidate)
        uv('venv', '--python', interpreter, '--no-python-downloads', candidate / '.venv')
        python = python_for(candidate)
        uv('pip', 'install', '--python', python, '--index-url', CUDA_INDEX,
           'torch', 'torchvision', 'torchaudio')
        constraints = candidate / 'torch-constraints.txt'
        constraints.write_text(uv('pip', 'freeze', '--python', python, capture=True) + '\n')
        uv('pip', 'install', '--python', python, '--index-url', 'https://pypi.org/simple',
           '--extra-index-url', CUDA_INDEX, '--index-strategy', 'unsafe-best-match',
           '-r', candidate / 'requirements.txt', '-c', constraints)
        # Constrain extension installs against the entire validated application set.
        constraints.write_text(uv('pip', 'freeze', '--python', python, capture=True) + '\n')
        gguf = install_gguf(candidate, constraints)
        uv('pip', 'check', '--python', python)
        run_gpu_test(candidate)
        check_memory_support(candidate)
        probe_server(candidate)
        (candidate / 'requirements.lock').write_text(uv('pip', 'freeze', '--python', python, capture=True) + '\n')
        (candidate / 'install.json').write_text(json.dumps({
            'release': tag, 'commit': run('git', '-C', candidate, 'rev-parse', 'HEAD', capture=True),
            'python': interpreter, 'torch_index': CUDA_INDEX,
            'uv': uv('--version', capture=True), 'compiler': compiler, 'gguf': gguf,
        }, indent=2) + '\n')
    except BaseException:
        shutil.rmtree(candidate)
        raise
    # Keep an already running service on the previous release until validation ends.
    active = subprocess.run(['systemctl', '--user', 'is-active', '--quiet', 'comfyui.service']).returncode == 0
    if active:
        run('systemctl', '--user', 'stop', 'comfyui.service')
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        for directory in ('models/checkpoints', 'models/diffusion_models', 'models/text_encoders',
                          'models/vae', 'models/loras', 'input', 'output', 'user', 'custom_nodes'):
            (DATA / directory).mkdir(parents=True, exist_ok=True)
        write_integration()
        point_link('current', candidate)
        if active:
            run('systemctl', '--user', 'start', 'comfyui.service')
    except BaseException:
        if old:
            point_link('current', old)
            if active:
                run('systemctl', '--user', 'start', 'comfyui.service')
        else:
            (ROOT / 'current').unlink(missing_ok=True)
        raise
    if old:
        point_link('previous', old)
    keep = {candidate, old}
    for release in ROOT.glob('release-*'):
        if release.resolve() not in keep and release.is_dir() and not release.is_symlink() and (release / 'install.json').is_file():
            # Never discard user modifications from an older checkout.
            if source_clean(release):
                shutil.rmtree(release)
    print('ComfyUI ready at http://127.0.0.1:8188. Start with: systemctl --user start comfyui.service', flush=True)
    print(f'Models are manual: {DATA / "models"}. Service autostart is unchanged.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('setup', 'run', 'gpu', 'memory', 'dependencies', 'startup', 'manifest'))
    # The public launcher forwards all flags, including --help, to ComfyUI.
    if sys.argv[1:2] == ['run']:
        args, extra = argparse.Namespace(action='run'), sys.argv[2:]
    else:
        args, extra = parser.parse_args(), []
    if Path('/run/.toolboxenv').exists():
        parser.error('ComfyUI is host-owned; run this on the Fedora Atomic host.')
    if args.action == 'setup':
        CONFIG.mkdir(parents=True, exist_ok=True)
        # Persist intent before network work, so a rerun repairs partial installs.
        ENABLED.touch()
        with (CONFIG / 'comfyui.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            setup()
        return
    release = current_release()
    if args.action == 'run':
        os.chdir(release)
        command = server_command(release, DATA, 8188) + extra
        os.execve(command[0], command, runtime_env(release))
    elif args.action == 'gpu':
        host_preflight()
        run_gpu_test(release)
    elif args.action == 'dependencies':
        uv('pip', 'check', '--offline', '--python', python_for(release))
    elif args.action == 'memory':
        check_memory_support(release)
    elif args.action == 'startup':
        probe_server(release)
    else:
        print((release / 'install.json').read_text(), end='')
        if not (release / 'requirements.lock').is_file():
            raise RuntimeError('ComfyUI dependency lock is missing.')


if __name__ == '__main__':
    # Let the HTTP probe reap its child when the outer verifier times out.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f'ComfyUI: {error}', file=sys.stderr)
        sys.exit(1)
