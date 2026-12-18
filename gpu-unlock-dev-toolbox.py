#!/usr/bin/env python3
"""Opt-in Fedora Atomic gpu-unlock lifecycle, with Secure Boot required."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

REVISION = '7eb51bccae0a0b7e599e084d971170e9a1e82d0c'
REPO = 'https://github.com/Zagitta/gpu-unlock.git'
PACKAGE = 'dev-toolbox-gpu-unlock'
ROOT = Path.home() / '.local/share/dev-toolbox/gpu-unlock'
HELPER = Path.home() / '.local/lib/dev-toolbox/gpu-unlock.py'
LAUNCHER = Path.home() / '.local/bin/dev-gpu-unlock'
PCI = Path('/sys/bus/pci/devices')
MODULE = Path('/sys/module/gpu_unlock')
CMDLINE = Path('/proc/cmdline')
LOCKDOWN = Path('/sys/kernel/security/lockdown')
MANAGED = '# Managed by dev-toolbox gpu-unlock'
INPUT_HASHES = '''7e118923c7a23edc36114d63273a46e3e04e9af98695a42203e7ac2dfe9fc1dc  inputs/NVIDIA-kernel-module-source-610.43.03.tar.xz
e084451db730a6df29d3d74f655749c4d236e3c945f7d94b5205e84318fe2f90  inputs/NVIDIA-Linux-x86_64-610.43.03-no-compat32.run
'''


def run(*args, capture=False, **kwargs):
    if capture:
        kwargs['stdout'] = subprocess.PIPE
    result = subprocess.run([str(a) for a in args], check=True, text=True, **kwargs)
    return result.stdout.strip() if capture else ''


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def manifest():
    return json.loads((ROOT / 'install.json').read_text())


def save(state):
    pending = ROOT / 'install.json.new'
    pending.write_text(json.dumps(state, indent=2) + '\n')
    pending.replace(ROOT / 'install.json')


def host_only():
    if Path('/run/.toolboxenv').exists() or Path('/run/.containerenv').exists():
        raise RuntimeError('Run gpu-unlock on the Atomic host, not in Toolbx/a container.')
    if os.geteuid() == 0:
        raise RuntimeError('Run as your normal user; only individual host operations use sudo.')


def secure_boot():
    output = run('mokutil', '--sb-state', capture=True)
    if 'SecureBoot enabled' not in output or 'validation is disabled' in output.lower():
        raise RuntimeError('Secure Boot and shim validation must stay enabled.')
    if not LOCKDOWN.exists() or not re.search(r'\[(integrity|confidentiality)\]', LOCKDOWN.read_text()):
        raise RuntimeError('Kernel lockdown must be active; signature enforcement is never disabled.')


def deployments():
    status = json.loads(run('rpm-ostree', 'status', '--json', capture=True))
    if status.get('transaction'):
        raise RuntimeError('An rpm-ostree transaction is running. Retry after it finishes.')
    return status['deployments']


def settled():
    current = deployments()[0]
    if not current.get('booted'):
        raise RuntimeError('An OS deployment is pending. Reboot into it before preparing/installing gpu-unlock.')
    return current


def target_device(target=None):
    devices = []
    for path in sorted(PCI.iterdir()):
        if (path / 'vendor').read_text().strip() == '0x10de' and (path / 'class').read_text().startswith('0x03'):
            devices.append(path.name)
    if target is None:
        if len(devices) != 1:
            raise RuntimeError('Use prepare --target <full PCI address> to select one NVIDIA display GPU.')
        target = devices[0]
    if not re.fullmatch(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]', target) or target not in devices:
        raise RuntimeError('Target must be a full PCI address of a present NVIDIA display GPU (not "all").')
    return target, (PCI / target / 'device').read_text().strip()


def ensure_key():
    keys = ROOT / 'keys'
    keys.mkdir(mode=0o700, exist_ok=True)
    key, cert = keys / 'mok.key', keys / 'mok.der'
    if key.exists() != cert.exists():
        raise RuntimeError('Incomplete signing keypair; restore it. Existing keys are never replaced.')
    if not key.exists():
        with tempfile.TemporaryDirectory(dir=keys) as name:
            temporary = Path(name)
            run('openssl', 'req', '-new', '-x509', '-newkey', 'rsa:3072', '-nodes',
                '-days', '3650', '-sha256', '-subj', '/CN=dev-toolbox gpu-unlock/',
                '-addext', 'basicConstraints=critical,CA:FALSE',
                '-addext', 'keyUsage=critical,digitalSignature',
                '-addext', 'extendedKeyUsage=codeSigning,1.3.6.1.4.1.2312.16.1.2',
                '-keyout', temporary / 'mok.key', '-outform', 'DER', '-out', temporary / 'mok.der',
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            (temporary / 'mok.key').chmod(0o600)
            (temporary / 'mok.key').replace(key)
            (temporary / 'mok.der').replace(cert)
    if keys.stat().st_mode & 0o077 or key.stat().st_mode & 0o077:
        raise RuntimeError('Signing directory/key permissions must be 0700/0600. Keys are never printed.')
    return key, cert


def enrollment_state(cert):
    # mokutil 0.7.2 returns 0 for an importable key and 1 for several distinct
    # states. Query MOK directly, excluding the separate kernel keyring check.
    result = subprocess.run(['mokutil', '--test-key', str(cert), '--ignore-keyring'],
                            capture_output=True, text=True, env=dict(os.environ, LC_ALL='C'))
    messages = {
        f'{cert} is already enrolled': 'enrolled',
        f'{cert} is not enrolled': 'unenrolled',
        f'{cert} is already in the enrollment request': 'pending',
        f'{cert} is blocked in dbx': 'blocked',
        f'{cert} is blocked in MokListX': 'blocked',
    }
    state = messages.get(result.stdout.strip())
    if result.returncode not in (0, 1) or result.stderr.strip() or not state:
        raise RuntimeError(f'Could not confirm MOK enrollment. Check mokutil --test-key {cert} --ignore-keyring.')
    if state == 'blocked':
        raise RuntimeError('Signing certificate is blocked by dbx or MokListX. Enrollment and installation refused.')
    return state


def enrolled(cert):
    state = enrollment_state(cert)
    if state == 'pending':
        raise RuntimeError('Signing certificate enrollment is pending. Reboot and confirm Enroll MOK.')
    if state != 'enrolled':
        raise RuntimeError('Signing certificate is not enrolled. Run dev-gpu-unlock enroll, then reboot and confirm Enroll MOK.')


def enroll():
    secure_boot()
    _, cert = validate_artifacts(manifest())
    state = enrollment_state(cert)
    if state == 'enrolled':
        print('Certificate already enrolled. Run dev-gpu-unlock install.')
    else:
        if state == 'unenrolled':
            run('sudo', 'mokutil', '--import', cert)
        print('Enrollment pending. Reboot and confirm Enroll MOK, then run dev-gpu-unlock install.')


def install_helper():
    for path in (HELPER, LAUNCHER):
        if path.exists() and MANAGED not in path.read_text():
            raise RuntimeError(f'Refusing to overwrite an unmanaged file: {path}')
    HELPER.parent.mkdir(parents=True, exist_ok=True)
    LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
    if Path(__file__).resolve() != HELPER.resolve():
        shutil.copyfile(__file__, HELPER)
    LAUNCHER.write_text('#!/usr/bin/env bash\n' + MANAGED + '\nset -Eeuo pipefail\n'
                        'exec /usr/bin/python3 "$HOME/.local/lib/dev-toolbox/gpu-unlock.py" "$@"\n')
    LAUNCHER.chmod(0o755)


def package_spec(kernel, kcore):
    # No stripping/debug extraction after signing. The exact kernel requirement
    # deliberately prevents an unattended update booting an incompatible module.
    return f'''%global debug_package %{{nil}}
%global __os_install_post %{{nil}}
Name: {PACKAGE}
Version: 2.0.0
Release: 1.git{REVISION[:12]}%{{?dist}}
Summary: Signed gpu_unlock for {kernel}
License: GPL-2.0-only AND LicenseRef-NVIDIA
Requires: kernel-core = {kcore}
%description
Explicitly enabled host GPU unlock built for one kernel. Secure Boot required.
%install
install -Dm644 /signed/gpu_unlock.ko %{{buildroot}}/usr/lib/modules/{kernel}/extra/gpu_unlock.ko
install -Dm644 /work/05-dev-toolbox-gpu-unlock.conf %{{buildroot}}/usr/lib/dracut/dracut.conf.d/05-dev-toolbox-gpu-unlock.conf
cd /build/stage
for data in usr/lib/firmware/gpu-unlock/*/* usr/share/licenses/gpu-unlock/* usr/share/licenses/gpu-unlock-firmware/*; do
    install -Dm644 "$data" "%{{buildroot}}/$data"
done
%files
/usr/lib/modules/{kernel}/extra/gpu_unlock.ko
/usr/lib/firmware/gpu-unlock
/usr/share/licenses/gpu-unlock
/usr/share/licenses/gpu-unlock-firmware
/usr/lib/dracut/dracut.conf.d/05-dev-toolbox-gpu-unlock.conf
%post
/usr/sbin/depmod -a {kernel}
%postun
/usr/sbin/depmod -a {kernel}
'''


def prepare(target=None):
    secure_boot()
    old = manifest() if (ROOT / 'install.json').exists() else {}
    if old.get('phase') != 'installed':
        settled()
    if platform.machine() != 'x86_64':
        raise RuntimeError('This pinned NVIDIA firmware/build integration currently supports x86_64 only.')
    target, device = target_device(target)
    kernel = platform.release()
    if not re.fullmatch(r'[A-Za-z0-9_.+-]+', kernel):
        raise RuntimeError('Unexpected kernel release.')
    kcore = run('rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}', f'kernel-core-{kernel}', capture=True)
    if not re.fullmatch(r'[A-Za-z0-9_.+-]+', kcore):
        raise RuntimeError('Could not resolve the booted Fedora kernel package.')
    if old:
        reusable = (old.get('kernel') == kernel and old.get('revision') == REVISION
                    and old.get('target') == target and old.get('device') == device)
        if reusable and old.get('phase') in ('prepared', 'installed'):
            validate_artifacts(old)
            if old['phase'] == 'installed':
                check_installed(old)
            install_helper()
            if old['phase'] == 'installed':
                print('Already installed. Run dev-gpu-unlock status to check this boot.')
            else:
                print('Already prepared. Run dev-gpu-unlock enroll, then dev-gpu-unlock install.')
            return
        if old.get('phase') in ('staging', 'installed', 'removing'):
            raise RuntimeError('An installation/removal is already managed. Finish staging or remove, reboot and reset before rebuilding.')
    key, cert = ensure_key()
    os_release = platform.freedesktop_os_release()
    fedora = os_release.get('VERSION_ID', '')
    if os_release.get('ID') != 'fedora' or not re.fullmatch(r'\d+', fedora):
        raise RuntimeError('A Fedora Atomic host is required.')
    image = None
    with tempfile.TemporaryDirectory(prefix='build-', dir=ROOT) as name:
        work, signing, packaging = (Path(name) / subdir for subdir in ('build', 'sign', 'package'))
        work.mkdir()
        run('git', 'init', work / 'source', stdout=subprocess.DEVNULL)
        run('git', '-C', work / 'source', 'fetch', '--depth=1', REPO, REVISION)
        run('git', '-C', work / 'source', 'checkout', '--detach', 'FETCH_HEAD', stdout=subprocess.DEVNULL)
        if run('git', '-C', work / 'source', 'rev-parse', 'HEAD', capture=True) != REVISION:
            raise RuntimeError('Upstream revision mismatch.')
        recipes = (work / 'source/kernel/gpu_unlock/recipes.c').read_text()
        if not re.search(r'\b(?:GA|AD|TU)\d+\(' + re.escape(device) + r'\)', recipes):
            raise RuntimeError(f'GPU {device} is absent from the pinned upstream support table.')
        print(f'Preparing {target} ({device}) for {kernel}. RTX 20/40 support is experimental.', flush=True)
        (work / 'input-hashes').write_text(INPUT_HASHES)
        # Build dependencies stay in a disposable rootless Fedora container.
        (work / 'Containerfile').write_text(f'''FROM registry.fedoraproject.org/fedora:{fedora}
RUN dnf install -y gcc make python3 zstd xz tar gzip rpm-build cpio kmod openssl perl diffutils findutils elfutils-libelf-devel kernel-devel-{kernel} && dnf clean all
''')
        (work / 'build.sh').write_text('''set -Eeuo pipefail
cd /work
make -C source INPUTS=/work/inputs inputs
sha256sum -c input-hashes
make -C source INPUTS=/work/inputs ASSETS=/work/assets firmware
make -C source/kernel/gpu_unlock KDIR="/usr/src/kernels/$KERNEL"
make -C source ASSETS=/work/assets DESTDIR=/work/stage install-firmware install-licenses
''')
        try:
            image = run('podman', 'build', '--quiet', '--file', work / 'Containerfile', work, capture=True).splitlines()[-1]
            common = ['podman', 'run', '--rm', '--security-opt=no-new-privileges']
            run(*common, '-v', f'{work}:/work:Z', '-e', f'KERNEL={kernel}', image, 'bash', '/work/build.sh')

            # Only a plain copy of the module crosses into the signer. No
            # scripts, spec, symlinks or source mounts accompany the key.
            relative = Path('source/kernel/gpu_unlock/gpu_unlock.ko')
            built = work / relative
            if built.resolve() != work.resolve() / relative or not built.is_file():
                raise RuntimeError('Expected a regular module file inside the build directory.')
            signing.mkdir()
            signed = signing / 'gpu_unlock.ko'
            shutil.copyfile(built, signed)
            run(*common, '--network=none', '--read-only', '--cap-drop=ALL',
                '-v', f'{signing}:/sign:Z', '-v', f'{key.parent}:/keys:ro,Z',
                '--entrypoint', f'/usr/src/kernels/{kernel}/scripts/sign-file', image,
                'sha256', '/keys/mok.key', '/keys/mok.der', '/sign/gpu_unlock.ko')

            packaging.mkdir()
            (packaging / '05-dev-toolbox-gpu-unlock.conf').write_text(
                MANAGED + '\nforce_drivers=" gpu_unlock ${force_drivers} "\n')
            (packaging / 'gpu-unlock.spec').write_text(package_spec(kernel, kcore))
            (packaging / 'package.sh').write_text('''set -Eeuo pipefail
cd /work
rpmbuild -bb --define '_topdir /work/rpm' gpu-unlock.spec
mkdir extracted
cd extracted
rpm2cpio /work/rpm/RPMS/x86_64/*.rpm | cpio -id --quiet
cmp "usr/lib/modules/$KERNEL/extra/gpu_unlock.ko" /signed/gpu_unlock.ko
test "$(modinfo -F signer "usr/lib/modules/$KERNEL/extra/gpu_unlock.ko")" = 'dev-toolbox gpu-unlock'
''')
            run(*common, '--network=none', '-v', f'{packaging}:/work:Z', '-v', f'{work}:/build:ro,Z',
                '-v', f'{signing}:/signed:ro,Z', '-e', f'KERNEL={kernel}', image, 'bash', '/work/package.sh')
            packages = list((packaging / 'rpm/RPMS/x86_64').glob('*.rpm'))
            if len(packages) != 1:
                raise RuntimeError('Expected exactly one signed module RPM.')
            artifacts = ROOT / 'artifacts'
            artifacts.mkdir(exist_ok=True)
            destination = artifacts / packages[0].name
            shutil.copyfile(packages[0], destination)
            module = artifacts / 'gpu_unlock.ko'
            shutil.copyfile(signed, module)
            firmware = run('modinfo', '-F', 'firmware', module, capture=True).splitlines()
            if not firmware:
                raise RuntimeError('Built module declares no firmware; refusing an unverifiable package.')
            state = {'revision': REVISION, 'kernel': kernel, 'target': target, 'device': device,
                     'rpm': destination.name, 'rpm_sha256': digest(destination),
                     'module_sha256': digest(module), 'certificate_sha256': digest(cert),
                     'firmware': firmware, 'phase': 'prepared'}
            save(state)
        finally:
            if image:
                subprocess.run(['podman', 'image', 'rm', image], check=False,
                               stdout=subprocess.DEVNULL)
    install_helper()
    print('Prepared and signed; no boot settings or trusted keys changed.')
    print('Next: dev-gpu-unlock enroll; reboot and confirm Enroll MOK; dev-gpu-unlock install.')


def validate_artifacts(state):
    cert = ROOT / 'keys/mok.der'
    package = ROOT / 'artifacts' / state['rpm']
    if Path(state['rpm']).name != state['rpm']:
        raise RuntimeError('Invalid package path in manifest.')
    for path, expected in ((cert, state['certificate_sha256']), (package, state['rpm_sha256']),
                           (ROOT / 'artifacts/gpu_unlock.ko', state['module_sha256'])):
        if digest(path) != expected:
            raise RuntimeError(f'Prepared artifact changed: {path}')
    return package, cert


def inspect_staged_initramfs(state, entry):
    kernel = state['kernel']
    with tempfile.TemporaryDirectory(prefix='check-', dir=ROOT) as name:
        image = Path(name) / 'initramfs.img'
        with image.open('wb') as stream:
            run('sudo', 'ostree', '--repo=/ostree/repo', 'cat', entry['checksum'],
                f'/usr/lib/modules/{kernel}/initramfs.img', stdout=stream)
        listing = run('lsinitrd', image, capture=True)
        if (f'usr/lib/modules/{kernel}/extra/gpu_unlock.ko' not in listing or not state['firmware']
                or any('firmware/' + fw not in listing for fw in state['firmware'])):
            raise RuntimeError('Staged initramfs is missing the module/firmware.')
        extracted = Path(name) / 'gpu_unlock.ko'
        with extracted.open('wb') as stream:
            run('lsinitrd', '-f', f'usr/lib/modules/{kernel}/extra/gpu_unlock.ko', image, stdout=stream)
        if digest(extracted) != state['module_sha256']:
            raise RuntimeError('Module signature bytes changed in the staged initramfs.')
        forced = run('lsinitrd', '-f', 'etc/cmdline.d/20-force_drivers.conf', image, capture=True)
        drivers = re.findall(r'rd.driver.pre=([^\s]+)', forced)
        flattened = [driver for group in drivers for driver in group.split(',')]
        if 'gpu_unlock' not in flattened or any(
                flattened.index(d) < flattened.index('gpu_unlock') for d in flattened if d.startswith('nvidia')):
            raise RuntimeError('Staged initramfs does not force gpu_unlock before NVIDIA.')
    print('Staged initramfs verified: signed module, firmware, and load order.')


def activation(state):
    return 'gpu_unlock.targets=' + state['target']


def module_arguments(cmdline):
    # kmod treats '-' and '_' in module names as equivalent.
    return [arg for arg in shlex.split(cmdline)
            if arg.partition('.')[0].replace('-', '_') == 'gpu_unlock' and '.' in arg]


def deployment_arguments():
    return module_arguments(run('rpm-ostree', 'kargs', '--deploy-index=0', capture=True))


def local_packages(entry):
    return [p for p in entry.get('requested-local-packages', []) if p.startswith(PACKAGE + '-')]


def finalization_locked(entry):
    # rpm-ostree status can omit the lock stored in the staged metadata.
    current = json.loads(run('ostree', 'admin', 'status', '--json', capture=True))['deployments'][0]
    if (not current['staged'] or current['checksum'] != entry['checksum']
            or current['serial'] != entry['serial'] or current['stateroot'] != entry['osname']):
        raise RuntimeError('Staged deployment changed while checking the finalization lock.')
    return current['finalization-locked']


def check_installed(state):
    entry = deployments()[0]
    if (state.get('deployment') != entry['id']
            or local_packages(entry) != [state['rpm'].removesuffix('.rpm')]
            or not entry.get('regenerate-initramfs')
            or deployment_arguments() != [activation(state)]
            or (not entry['booted'] and finalization_locked(entry))):
        raise RuntimeError('Installed state is stale. Check rpm-ostree status and dev-gpu-unlock status. '
                           'If the deployment was discarded or rolled back and the package and target are absent, '
                           'run dev-gpu-unlock reset, prepare and install again. Otherwise use dev-gpu-unlock remove.')


def check_staging(state, next_step=None):
    """Validate a saved checkpoint, or the exact change just requested."""
    entries = deployments()
    entry = entries[0]
    booted = next(d for d in entries if d.get('booted'))
    step = next_step or state['step']
    if (booted['id'] != state.get('origin')
            or entry.get('base-checksum', entry['checksum']) != booted.get('base-checksum', booted['checksum'])
            or entry['osname'] != booted['osname']
            or (next_step is None and entry['id'] != state.get('deployment'))
            or (next_step is not None and entry['id'] == state['deployment'])):
        raise RuntimeError('Deployment changed or staging did not produce a new deployment. '
                           'Check rpm-ostree status before retrying. Use dev-gpu-unlock reset if the installation is absent.')
    if entry.get('initramfs-etc'):
        raise RuntimeError('Tracked initramfs-etc files conflict with local regeneration. Existing overlays were preserved.')
    if local_packages(booted):
        raise RuntimeError('An unmanaged gpu-unlock package is already requested on the booted deployment.')
    if step != 'initial':
        if not entry.get('staged') or not finalization_locked(entry):
            raise RuntimeError('The staged deployment is not locked. Stop and inspect rpm-ostree status before rebooting.')
        expected = sorted([*booted.get('requested-local-packages', []), state['rpm'].removesuffix('.rpm')])
        if sorted(entry.get('requested-local-packages', [])) != expected:
            raise RuntimeError('Unexpected local packages in the staged deployment.')
        for key in set(entry) | set(booted):
            if key == 'initramfs-args' or (key.startswith('requested-') and key != 'requested-local-packages'):
                if entry.get(key, []) != booted.get(key, []):
                    raise RuntimeError(f'Unexpected change to {key} in the staged deployment.')
        if bool(entry.get('regenerate-initramfs')) != (step in ('ready', 'targeted')):
            raise RuntimeError('Unexpected local initramfs regeneration setting in the staged deployment.')
    if deployment_arguments() != ([activation(state)] if step == 'targeted' else []):
        raise RuntimeError('Unmanaged or changed gpu_unlock kernel arguments found. Reconcile them before retrying.')
    return entry


def stage(state, next_step, command, *args):
    check_staging(state)
    run('sudo', 'rpm-ostree', command, '--lock-finalization', *args)
    entry = check_staging(state, next_step)
    state.update(deployment=entry['id'], step=next_step)
    save(state)
    return entry


def install():
    secure_boot()
    state = manifest()
    if state['phase'] == 'removing':
        raise RuntimeError('Removal is pending. Reboot and reset before preparing again.')
    package, cert = validate_artifacts(state)
    enrolled(cert)
    if platform.release() != state['kernel'] or target_device(state['target'])[1] != state['device']:
        raise RuntimeError('Kernel/GPU changed. Remove any staged installation before preparing again.')
    if state['phase'] == 'installed':
        check_installed(state)
        (ROOT / 'enabled').touch()
        print('Already staged/installed. Run dev-gpu-unlock status and reboot if pending.')
        return
    if state['phase'] == 'prepared':
        booted = settled()
        state.update(phase='staging', origin=booted['id'], deployment=booted['id'], step='initial',
                     previous_initramfs=booted.get('regenerate-initramfs', False))
    elif state.get('phase') != 'staging' or state.get('step') not in ('initial', 'layered', 'ready', 'targeted'):
        raise RuntimeError('Missing deployment checkpoint. Check rpm-ostree status before removal or reset.')
    check_staging(state)
    save(state)
    (ROOT / 'enabled').touch()
    if state['step'] == 'initial':
        step = 'ready' if state['previous_initramfs'] else 'layered'
        stage(state, step, 'install', '--idempotent', package)
    elif state['step'] == 'targeted':
        # Interrupted after adding the target. Removing it also rebuilds the image.
        stage(state, 'ready', 'kargs', '--delete=' + activation(state))
    elif state['step'] == 'ready':
        # Force local assembly even with no RPM changes, retaining dracut args.
        stage(state, 'ready', 'initramfs-etc', '--force-sync')
    if state['step'] == 'layered':
        stage(state, 'ready', 'initramfs', '--enable')

    inspect_staged_initramfs(state, check_staging(state))
    final = stage(state, 'targeted', 'kargs', '--append=' + activation(state))
    try:
        # kargs creates a new deployment and can run dracut again.
        inspect_staged_initramfs(state, final)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError):
        # Even if this cleanup fails, the unverified deployment stays locked.
        stage(state, 'ready', 'kargs', '--delete=' + activation(state))
        raise
    check_staging(state)
    run('sudo', 'ostree', 'admin', 'lock-finalization', '--unlock')
    check_installed(state)
    state['phase'] = 'installed'
    save(state)
    print('Staged. Reboot, then run dev-gpu-unlock status.')
    print('Recovery options include selecting the previous deployment or removing gpu_unlock.targets= for one boot.')


def kernel_evidence(log, target):
    """Use the last target-specific event, including suspend/resume failures."""
    event = None
    for line in log.splitlines():
        if not re.search(r'\b' + re.escape(target) + r':\s', line):
            continue
        if re.search(r'gpu_unlock: (?:unlocked(?: again after resume)?|still unlocked after resume)\s*$', line):
            event = ('success', line)
        elif re.search(r'gpu_unlock:.*(?:fail|left as is)', line):
            event = ('failure', line)
    return event


def status():
    failures = []

    def check(name, action):
        try:
            value = action()
            print(f'PASS  {name}' + (f': {value}' if value else ''))
        except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
            failures.append(name)
            print(f'FAIL  {name}: {error}')

    if not (ROOT / 'install.json').is_file():
        print('NOT CONFIGURED: gpu-unlock has not been prepared by this repository.')
        return 1
    state = manifest()
    print(f"GPU {state['target']} ({state['device']}); prepared kernel {state['kernel']}; phase {state['phase']}")
    print(f"Upstream revision: {state['revision']}")
    check('Secure Boot and lockdown', secure_boot)

    def require(condition, message):
        if not condition:
            raise RuntimeError(message)

    check('Signing certificate enrolled', lambda: enrolled(ROOT / 'keys/mok.der'))
    check('Running kernel matches build', lambda: require(platform.release() == state['kernel'], 'Rebuild required for this kernel.'))
    check('Prepared artifacts intact', lambda: validate_artifacts(state) and None)
    check('Module loaded', lambda: require(MODULE.is_dir(), 'gpu_unlock is not loaded; activation/reboot may be pending.'))

    def installed_module():
        filename = Path(run('modinfo', '-n', 'gpu_unlock', capture=True))
        if digest(filename) != state['module_sha256']:
            raise RuntimeError('Installed module differs from the prepared signed module.')
        key = run('modinfo', '-F', 'sig_key', filename, capture=True)
        if not key or run('modinfo', '-F', 'signer', filename, capture=True) != 'dev-toolbox gpu-unlock':
            raise RuntimeError('Installed module signature metadata is missing/unexpected.')
        if MODULE.is_dir() and 'E' in (MODULE / 'taint').read_text():
            raise RuntimeError('Loaded module has an unverified signature.')
        return 'dev-toolbox gpu-unlock'

    check('Installed signed module', installed_module)
    check('Boot target enabled', lambda: require(module_arguments(CMDLINE.read_text()) == [activation(state)],
                                                'Expected only the managed GPU target on this boot.'))

    def gpu_bound():
        require(target_device(state['target'])[1] == state['device'], 'Device ID changed at the selected PCI address.')
        driver = (PCI / state['target'] / 'driver').resolve().name
        require(driver == 'nvidia', 'Selected GPU is not bound to NVIDIA.')
        output = run('nvidia-smi', '-i', state['target'], '--query-gpu=name,driver_version', '--format=csv,noheader', capture=True)
        return output

    check('Selected NVIDIA GPU usable', gpu_bound)

    def evidence():
        # Never inspect previous boots or accept an unrelated GPU's success.
        log = run('journalctl', '-k', '-b', '--no-pager', '-o', 'cat', capture=True)
        event = kernel_evidence(log, state['target'])
        require(event is not None, 'No unlock evidence for this GPU in this boot. If journal access is restricted, inspect sudo journalctl -k -b.')
        require(event[0] == 'success', event[1])
        return event[1]

    check('Current boot unlock evidence', evidence)
    check('Installation active', lambda: require(state['phase'] == 'installed', 'Preparation, staging, or removal is pending.'))
    print('UNLOCK CONFIRMED by current-boot kernel evidence.' if not failures else
          'UNLOCK NOT CONFIRMED: ' + ', '.join(failures))
    print('This reports kernel evidence, not a throughput benchmark or a live selector read. A full GPU power loss can reset the unlock.')
    return int(bool(failures))


def remove():
    state = manifest()
    if state['phase'] == 'prepared':
        print('Only prepared; no host installation to remove. Run dev-gpu-unlock reset to discard build artifacts.')
        return
    # Removal deliberately works even if Secure Boot was changed externally.
    # Preserve other kernel arguments, key enrollment, initramfs preferences and
    # the current boot. Never discard an unrelated pending OS deployment.
    def removal_target():
        entry = deployments()[0]
        if not entry.get('booted') and entry['id'] != state.get('deployment'):
            raise RuntimeError('Unrelated deployment pending. Check rpm-ostree status before removal.')
        packages = local_packages(entry)
        if packages and packages != [state['rpm'].removesuffix('.rpm')]:
            raise RuntimeError('GPU package changed externally. Refusing to remove it.')
        args = deployment_arguments()
        if args and (args != [activation(state)] or state.get('step') != 'targeted'):
            raise RuntimeError('GPU target arguments changed externally. Refusing to remove them.')
        return packages, args

    packages, args = removal_target()
    state['phase'] = 'removing'
    save(state)
    if args:
        run('sudo', 'rpm-ostree', 'kargs', '--delete=' + activation(state))
        state['deployment'] = deployments()[0]['id']
        save(state)
        packages, args = removal_target()
        if args:
            raise RuntimeError('GPU target removal did not take effect. Check rpm-ostree kargs.')
    if packages:
        run('sudo', 'rpm-ostree', 'uninstall', '--idempotent', PACKAGE)
        state['deployment'] = deployments()[0]['id']
        save(state)
    (ROOT / 'enabled').unlink(missing_ok=True)
    print('Removal staged. Reboot before rebuilding or deleting artifacts.')
    print('Signing keys/certificate enrollment and local initramfs regeneration are preserved.')
    if not state.get('previous_initramfs', True):
        print('If no other feature needs local initramfs regeneration, restore it manually with: sudo rpm-ostree initramfs --disable')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'enroll', 'install', 'status', 'remove', 'reset'))
    parser.add_argument('--target', help='Full PCI address; prepare only (defaults to the only NVIDIA display GPU).')
    args = parser.parse_args()
    host_only()
    if args.target and args.action != 'prepare':
        parser.error('--target is only valid for prepare')
    if args.action == 'status':
        return status()
    if ROOT.exists() and not (ROOT / '.managed-by-dev-toolbox').is_file():
        raise RuntimeError(f'Refusing to modify an unmanaged state directory: {ROOT}')
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    (ROOT / '.managed-by-dev-toolbox').touch()
    with (ROOT / 'lifecycle.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == 'prepare':
            prepare(args.target)
        elif args.action == 'enroll':
            enroll()
        elif args.action == 'install':
            install()
        elif args.action == 'remove':
            remove()
        else:
            # Reset only after host removal has actually completed. Retain the
            # signing identity so rebuilds never require deleting trusted keys.
            if (MODULE.exists() or local_packages(deployments()[0]) or deployment_arguments()
                    or subprocess.run(['rpm', '-q', PACKAGE], stdout=subprocess.DEVNULL).returncode == 0):
                raise RuntimeError('Remove gpu-unlock and reboot before reset. A module, package or GPU argument is still present.')
            shutil.rmtree(ROOT / 'artifacts', ignore_errors=True)
            (ROOT / 'install.json').unlink(missing_ok=True)
            (ROOT / 'enabled').unlink(missing_ok=True)
            print('Build state reset. Private signing key and enrolled certificate preserved. Run prepare to rebuild.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f'gpu-unlock: {error}', file=sys.stderr)
        sys.exit(1)
