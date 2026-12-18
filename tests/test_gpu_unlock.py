"""Offline gpu-unlock regression tests; never enroll keys or touch host boot state."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'gpu-unlock-dev-toolbox.py'
spec = importlib.util.spec_from_file_location('gpu_unlock_lifecycle', SOURCE)
gpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpu)


class EvidenceTests(unittest.TestCase):
    target = '0000:01:00.0'

    def test_only_exact_target_and_success_message_count(self):
        for log in ('', 'pci 0000:02:00.0: gpu_unlock: unlocked',
                    'pci 0000:01:00.0: gpu_unlock: unlock failed (-110)',
                    'pci 0000:01:00.0: selector write: SS0=0x88888888',
                    'pci 0000:01:00.0: gpu_unlock: unlocked something unexpected'):
            event = gpu.kernel_evidence(log, self.target)
            self.assertTrue(event is None or event[0] != 'success', log)

    def test_last_resume_event_wins(self):
        boot = 'pci 0000:01:00.0: gpu_unlock: unlocked\n'
        self.assertEqual(gpu.kernel_evidence(boot, self.target)[0], 'success')
        failed = boot + 'nvidia 0000:01:00.0: gpu_unlock: unlock after resume failed (-110)\n'
        self.assertEqual(gpu.kernel_evidence(failed, self.target)[0], 'failure')
        resumed = failed + 'nvidia 0000:01:00.0: gpu_unlock: unlocked again after resume\n'
        self.assertEqual(gpu.kernel_evidence(resumed, self.target)[0], 'success')
        skipped = boot + 'nvidia 0000:01:00.0: gpu_unlock: not bound to nvidia, left as is after resume'
        self.assertEqual(gpu.kernel_evidence(skipped, self.target)[0], 'failure')


class SigningIdentityTests(unittest.TestCase):
    def test_real_certificate_is_module_only_and_key_is_preserved(self):
        with tempfile.TemporaryDirectory() as name, patch.object(gpu, 'ROOT', Path(name)):
            key, cert = gpu.ensure_key()
            before = key.read_bytes()
            details = subprocess.run(['openssl', 'x509', '-inform', 'DER', '-in', str(cert),
                                      '-noout', '-text'], check=True, capture_output=True, text=True).stdout
            self.assertIn('1.3.6.1.4.1.2312.16.1.2', details)
            self.assertIn('CA:FALSE', details)
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            self.assertEqual(key.parent.stat().st_mode & 0o777, 0o700)
            gpu.ensure_key()
            self.assertEqual(key.read_bytes(), before)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paths = patch.multiple(gpu, ROOT=self.root, PCI=self.root / 'pci',
                                    MODULE=self.root / 'module', CMDLINE=self.root / 'cmdline',
                                    LOCKDOWN=self.root / 'lockdown', HELPER=self.root / 'helper.py',
                                    LAUNCHER=self.root / 'launcher')
        self.paths.start()
        self.addCleanup(self.paths.stop)
        (self.root / '.managed-by-dev-toolbox').touch()
        self.target = '0000:01:00.0'
        device = gpu.PCI / self.target
        device.mkdir(parents=True)
        (device / 'vendor').write_text('0x10de\n')
        (device / 'class').write_text('0x030000\n')
        (device / 'device').write_text('0x2782\n')
        (device / 'driver').symlink_to(self.root / 'drivers/nvidia')
        gpu.CMDLINE.write_text('quiet gpu_unlock.targets=' + self.target)
        gpu.LOCKDOWN.write_text('none [integrity] confidentiality\n')
        (self.root / 'keys').mkdir(mode=0o700)
        (self.root / 'keys/mok.der').write_text('public cert')
        (self.root / 'artifacts').mkdir()
        self.rpm = self.root / 'artifacts' / (gpu.PACKAGE + '-2.0.0-1.fc45.x86_64.rpm')
        self.rpm.write_bytes(b'package')
        self.module = self.root / 'artifacts/gpu_unlock.ko'
        self.module.write_bytes(b'signed module')
        self.state = {'phase': 'prepared', 'kernel': '7.test.x86_64', 'revision': gpu.REVISION,
                      'target': self.target, 'device': '0x2782', 'rpm': self.rpm.name,
                      'firmware': ['gpu-unlock/610.43.03/booter_load_ad102.bin'],
                      'rpm_sha256': gpu.digest(self.rpm),
                      'module_sha256': gpu.digest(self.module),
                      'certificate_sha256': gpu.digest(self.root / 'keys/mok.der')}
        gpu.save(self.state)
        self.calls = []
        self.log = 'pci 0000:01:00.0: gpu_unlock: unlocked\n'
        self.booted = {'id': 'fedora-boot.0', 'osname': 'fedora', 'serial': 0, 'booted': True,
                       'checksum': 'boot', 'regenerate-initramfs': False, 'requested-local-packages': []}
        self.entries = [self.booted]
        self.args = 'quiet'
        self.locked = False
        self.generation = 0
        self.mok = (1, 'is already enrolled', '')
        self.run_process = subprocess.run
        process = patch.object(gpu.subprocess, 'run', self.fake_process)
        process.start()
        self.addCleanup(process.stop)
        self.mock_run = patch.object(gpu, 'run', self.fake_run)
        self.mock_run.start()
        self.addCleanup(self.mock_run.stop)
        release = patch.object(gpu.platform, 'release', return_value=self.state['kernel'])
        release.start()
        self.addCleanup(release.stop)

    def fake_process(self, args, **kwargs):
        if args[:3] == ['podman', 'image', 'rm']:
            return subprocess.CompletedProcess(args, 0)
        cert = str(self.root / 'keys/mok.der')
        self.assertEqual(args, ['mokutil', '--test-key', cert, '--ignore-keyring'])
        self.assertEqual(kwargs['env']['LC_ALL'], 'C')
        code, message, error = self.mok
        return subprocess.CompletedProcess(args, code, cert + ' ' + message + '\n', error)

    def change_deployment(self, command, *args):
        self.generation += 1
        checksum = f'stage{self.generation}'
        current = dict(self.entries[0], id=f'fedora-{checksum}.0', checksum=checksum, staged=True, booted=False)
        current['base-checksum'] = 'boot'
        self.locked = '--lock-finalization' in args
        if command == 'install':
            current['requested-local-packages'] = [*current['requested-local-packages'], self.rpm.stem]
        elif command == 'initramfs':
            self.assertIn('--enable', args)
            current['regenerate-initramfs'] = True
        elif command == 'initramfs-etc':
            self.assertIn('--force-sync', args)
        elif command == 'kargs':
            action, arg = args[-1].split('=', 1)
            if action == '--append':
                self.args += ' ' + arg
            else:
                self.assertEqual(action, '--delete')
                self.assertIn(' ' + arg, self.args)
                self.args = self.args.replace(' ' + arg, '')
        elif command == 'uninstall':
            current['requested-local-packages'] = [p for p in current['requested-local-packages'] if p != self.rpm.stem]
        else:
            self.fail(f'unexpected rpm-ostree transaction {command}')
        self.entries = [current, self.booted]

    def fake_run(self, *args, **kwargs):
        self.calls.append(tuple(str(a) for a in args))
        if args[:2] == ('mokutil', '--sb-state'):
            return 'SecureBoot enabled'
        if args[:3] == ('rpm-ostree', 'status', '--json'):
            return json.dumps({'deployments': self.entries})
        if args[:2] == ('rpm-ostree', 'kargs'):
            self.assertEqual(args[2:], ('--deploy-index=0',))
            return self.args
        if args[:4] == ('ostree', 'admin', 'status', '--json'):
            current = self.entries[0]
            return json.dumps({'deployments': [dict(current, stateroot=current['osname'],
                                                    **{'finalization-locked': self.locked})]})
        if args[:2] == ('sudo', 'rpm-ostree'):
            self.change_deployment(*args[2:])
        if args == ('sudo', 'ostree', 'admin', 'lock-finalization', '--unlock'):
            self.assertTrue(self.locked)
            self.locked = False
        if args[:2] == ('rpm', '-q'):
            return '7.test-300.fc45'
        if args[:2] == ('modinfo', '-n'):
            return str(self.module)
        if args[:3] == ('modinfo', '-F', 'signer'):
            return 'dev-toolbox gpu-unlock'
        if args[:3] == ('modinfo', '-F', 'sig_key'):
            return 'serial'
        if args[0] == 'journalctl':
            self.assertIn('-b', args)
            self.assertIn('-k', args)
            return self.log
        if args[0] == 'nvidia-smi':
            return 'NVIDIA RTX fixture, driver fixture'
        return ''

    def test_secure_boot_and_lockdown_both_required(self):
        gpu.secure_boot()
        gpu.LOCKDOWN.write_text('[none] integrity confidentiality')
        with self.assertRaisesRegex(RuntimeError, 'lockdown'):
            gpu.secure_boot()
        with patch.object(gpu, 'run', return_value='SecureBoot disabled'):
            with self.assertRaisesRegex(RuntimeError, 'Secure Boot'):
                gpu.secure_boot()

    def test_shim_validation_disabled_rejected(self):
        with patch.object(gpu, 'run', return_value='SecureBoot enabled\nSecureBoot validation is disabled in shim'):
            with self.assertRaisesRegex(RuntimeError, 'shim validation'):
                gpu.secure_boot()

    def test_pending_os_update_blocks_install_before_any_mutation(self):
        self.entries.insert(0, {'checksum': 'new-os', 'staged': True})
        with self.assertRaisesRegex(RuntimeError, 'pending'):
            gpu.install()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))
        self.assertEqual(gpu.manifest()['phase'], 'prepared')

    def test_fedora_zero_status_unenrolled_rejected_and_imported_only_by_enroll(self):
        self.mok = (0, 'is not enrolled', '')
        with self.assertRaisesRegex(RuntimeError, 'not enrolled'):
            gpu.install()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(gpu.status(), 1)
        self.assertIn('FAIL  Signing certificate enrolled', output.getvalue())
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))
        self.assertEqual(gpu.manifest()['phase'], 'prepared')
        gpu.enroll()
        self.assertEqual([c for c in self.calls if c[0] == 'sudo'],
                         [('sudo', 'mokutil', '--import', str(self.root / 'keys/mok.der'))])

    def test_only_exact_enrollment_is_accepted_and_unknown_results_never_import(self):
        gpu.enroll()
        for code, message, error, expected in (
                (1, 'is already in the enrollment request', '', 'pending'),
                (1, 'is blocked in dbx', '', 'blocked'),
                (1, 'is blocked in MokListX', '', 'blocked'),
                (1, 'is already in db', '', 'Could not confirm'),
                (255, 'is already enrolled', '', 'Could not confirm'),
                (0, 'is already enrolled', 'EFI read error', 'Could not confirm'),
                (0, 'unexpected message', '', 'Could not confirm'),
                (0, 'is not enrolled\nother.der is already enrolled', '', 'Could not confirm')):
            with self.subTest(message=message):
                self.mok = (code, message, error)
                with self.assertRaisesRegex(RuntimeError, expected):
                    gpu.install()
                if expected == 'pending':
                    with contextlib.redirect_stdout(io.StringIO()) as output:
                        gpu.enroll()
                    self.assertIn('pending', output.getvalue())
                else:
                    with self.assertRaisesRegex(RuntimeError, expected):
                        gpu.enroll()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))
        self.assertFalse((self.root / 'enabled').exists())

    def test_changed_artifacts_block_install(self):
        self.rpm.write_text('tampered')
        with self.assertRaisesRegex(RuntimeError, 'artifact changed'):
            gpu.install()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))

    def test_initramfs_overlay_blocks_install_before_any_mutation(self):
        self.booted['initramfs-etc'] = ['/etc/crypttab']
        with self.assertRaisesRegex(RuntimeError, 'initramfs-etc'):
            gpu.install()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))
        self.assertEqual(gpu.manifest(), self.state)
        self.assertFalse((self.root / 'enabled').exists())
        self.assertEqual(self.booted['initramfs-etc'], ['/etc/crypttab'])

    def interrupt_before_layering(self):
        with patch.object(self, 'change_deployment', side_effect=subprocess.CalledProcessError(1, 'sudo')):
            with self.assertRaises(subprocess.CalledProcessError):
                gpu.install()
        self.assertEqual(gpu.manifest()['step'], 'initial')
        self.calls.clear()

    def test_cancelled_install_will_not_adopt_unrelated_pending_deployment_on_same_base(self):
        self.interrupt_before_layering()
        self.entries.insert(0, dict(self.booted, id='fedora-other.0', checksum='other',
                                    booted=False, staged=True, **{'base-checksum': 'boot'}))
        with self.assertRaisesRegex(RuntimeError, 'Deployment changed'):
            gpu.install()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))

    def test_retry_after_reboot_into_different_base_with_same_kernel_is_refused(self):
        self.interrupt_before_layering()
        self.booted.update(id='fedora-other.0', checksum='other')
        with self.assertRaisesRegex(RuntimeError, 'Deployment changed'):
            gpu.install()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))

    def test_unmanaged_module_arguments_rejected_initially_and_on_retry(self):
        for arg in ('gpu_unlock.targets=all', 'gpu-unlock.targets=all', 'gpu-unlock.debug=1',
                    'gpu_unlock.targets=' + self.target):
            self.args = 'quiet ' + arg
            with self.subTest(arg=arg), self.assertRaisesRegex(RuntimeError, 'Unmanaged'):
                gpu.install()
        self.assertFalse((self.root / 'enabled').exists())
        self.args = 'quiet'
        self.interrupt_before_layering()
        self.args += ' gpu-unlock.targets=all'
        with self.assertRaisesRegex(RuntimeError, 'Unmanaged'):
            gpu.install()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))

    def test_recheck_arguments_after_inspection_before_adding_target(self):
        def changed(*_):
            self.args += ' gpu-unlock.targets=all'
        with patch.object(gpu, 'inspect_staged_initramfs', side_effect=changed):
            with self.assertRaisesRegex(RuntimeError, 'Unmanaged'):
                gpu.install()
        self.assertTrue(self.locked)
        self.assertFalse(any(c[:3] == ('sudo', 'rpm-ostree', 'kargs') for c in self.calls))

    def test_signed_initramfs_verified_before_activation_and_before_unlocking(self):
        inspected = []

        def inspect(state, entry):
            self.assertEqual(state['phase'], 'staging')
            self.assertTrue((self.root / 'enabled').exists())
            self.assertTrue(self.locked)
            self.assertEqual(entry['id'], self.entries[0]['id'])
            self.assertEqual(entry['id'], gpu.manifest()['deployment'])
            self.assertTrue(entry['regenerate-initramfs'])
            self.assertEqual(self.args, ('quiet gpu_unlock.targets=' + self.target) if inspected else 'quiet')
            inspected.append(entry['checksum'])

        with patch.object(gpu, 'inspect_staged_initramfs', side_effect=inspect):
            gpu.install()
        self.assertEqual(inspected, ['stage2', 'stage3'])
        self.assertEqual(gpu.manifest()['phase'], 'installed')
        self.assertFalse(self.locked)
        self.assertFalse(any('reboot' in c or 'grubby' in c for c in self.calls))

    def test_bad_final_image_removes_target_and_remains_locked_until_successful_retry(self):
        with patch.object(gpu, 'inspect_staged_initramfs', side_effect=[None, RuntimeError('bad final image')]):
            with self.assertRaisesRegex(RuntimeError, 'bad final image'):
                gpu.install()
        self.assertTrue(self.locked)
        self.assertEqual(self.args, 'quiet')
        self.assertEqual(gpu.manifest()['phase'], 'staging')
        self.assertEqual(gpu.manifest()['step'], 'ready')
        with patch.object(gpu, 'inspect_staged_initramfs') as inspect:
            gpu.install()
        self.assertEqual(inspect.call_count, 2)
        self.assertFalse(self.locked)

    def test_failed_final_inspection_and_cleanup_keep_target_locked_for_recovery(self):
        def fail_cleanup(state, entry):
            if state['step'] == 'targeted':
                self.locked_on_failure = self.locked
                raise RuntimeError('bad final image')

        original = self.change_deployment

        def fail_delete(*args):
            if str(args[-1]).startswith('--delete='):
                raise subprocess.CalledProcessError(1, 'sudo')
            original(*args)

        with patch.object(gpu, 'inspect_staged_initramfs', side_effect=fail_cleanup), \
                patch.object(self, 'change_deployment', side_effect=fail_delete):
            with self.assertRaises(subprocess.CalledProcessError):
                gpu.install()
        self.assertTrue(self.locked_on_failure and self.locked)
        self.assertEqual(gpu.manifest()['phase'], 'staging')
        with patch.object(gpu, 'inspect_staged_initramfs') as inspect:
            gpu.install()
        self.assertEqual(inspect.call_count, 2)
        self.assertFalse(self.locked)

    def reject_first_image(self):
        with patch.object(gpu, 'inspect_staged_initramfs', side_effect=RuntimeError('bad initramfs')):
            with self.assertRaisesRegex(RuntimeError, 'bad initramfs'):
                gpu.install()
        self.assertEqual(gpu.manifest()['phase'], 'staging')
        self.assertEqual(self.args, 'quiet')
        self.assertTrue(self.locked)
        self.calls.clear()

    def test_rejected_initramfs_rebuilt_on_retry_preserving_existing_preferences(self):
        self.booted['regenerate-initramfs'] = True
        self.booted['initramfs-args'] = ['--add', 'my-dracut-module']
        self.booted['requested-local-packages'] = ['another-package-1-1.noarch']
        self.reject_first_image()
        rejected = self.entries[0]['checksum']
        with patch.object(gpu, 'inspect_staged_initramfs') as inspect:
            gpu.install()
        self.assertNotEqual(inspect.call_args_list[0].args[1]['checksum'], rejected)
        self.assertIn(('sudo', 'rpm-ostree', 'initramfs-etc', '--lock-finalization', '--force-sync'), self.calls)
        self.assertFalse(any(c[:3] == ('sudo', 'rpm-ostree', 'install') for c in self.calls))
        self.assertEqual(self.entries[0]['initramfs-args'], self.booted['initramfs-args'])
        self.assertTrue(gpu.manifest()['previous_initramfs'])

    def test_noop_rebuild_cannot_reuse_rejected_image(self):
        self.reject_first_image()
        with patch.object(self, 'change_deployment'), patch.object(gpu, 'inspect_staged_initramfs') as inspect:
            with self.assertRaisesRegex(RuntimeError, 'new deployment'):
                gpu.install()
        inspect.assert_not_called()
        self.assertTrue(self.locked)

    def test_retry_refuses_replaced_deployment_even_with_same_base_and_package(self):
        self.reject_first_image()
        self.entries[0].update(id='fedora-stage2.1', serial=1)
        with self.assertRaisesRegex(RuntimeError, 'Deployment changed'):
            gpu.install()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))

    def test_install_checks_actual_deployment_on_every_rerun(self):
        with patch.object(gpu, 'inspect_staged_initramfs'):
            gpu.install()
        self.calls.clear()
        (self.root / 'enabled').unlink()
        gpu.install()
        self.assertTrue((self.root / 'enabled').exists())
        gpu.prepare()
        self.assertTrue(gpu.LAUNCHER.is_file())
        target = self.args
        self.args = 'quiet'
        with self.assertRaisesRegex(RuntimeError, 'stale'):
            gpu.install()
        self.args = target
        self.entries[0]['requested-local-packages'] = []
        with self.assertRaisesRegex(RuntimeError, 'stale'):
            gpu.install()
        self.entries = [self.booted]
        self.args = 'quiet'
        for action in (gpu.install, gpu.prepare):
            with self.subTest(action=action), self.assertRaisesRegex(RuntimeError, 'reset'):
                action()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))

    def test_installed_rerun_requires_enrollment_after_reboot(self):
        with patch.object(gpu, 'inspect_staged_initramfs'):
            gpu.install()
        self.entries = [dict(self.entries[0], booted=True, staged=False)]
        self.calls.clear()
        gpu.install()
        self.mok = (0, 'is not enrolled', '')
        with self.assertRaisesRegex(RuntimeError, 'not enrolled'):
            gpu.install()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))

    def test_unlocked_or_foreign_stage_is_never_activated(self):
        self.reject_first_image()
        self.locked = False
        with self.assertRaisesRegex(RuntimeError, 'not locked'):
            gpu.install()
        self.locked = True
        self.entries[0]['requested-packages'] = ['unrelated-package']
        with self.assertRaisesRegex(RuntimeError, 'requested-packages'):
            gpu.install()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))

    def test_remove_preserves_other_boot_settings_and_keys(self):
        with patch.object(gpu, 'inspect_staged_initramfs'):
            gpu.install()
        self.calls.clear()
        self.args += ' gpu-unlock.targets=all'
        with self.assertRaisesRegex(RuntimeError, 'changed externally'):
            gpu.remove()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))
        self.args = 'quiet gpu_unlock.targets=' + self.target
        gpu.remove()
        self.assertEqual(self.args, 'quiet')
        self.assertEqual(gpu.manifest()['phase'], 'removing')
        self.assertFalse((self.root / 'enabled').exists())
        self.assertTrue((self.root / 'keys/mok.der').exists())
        self.assertIn(('sudo', 'rpm-ostree', 'uninstall', '--idempotent', gpu.PACKAGE), self.calls)
        self.assertFalse(any(c[0] == 'sudo' and ('mokutil' in c or 'initramfs' in c) for c in self.calls))

    def test_prepared_only_removal_never_changes_host(self):
        gpu.remove()
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))
        self.assertEqual(gpu.manifest()['phase'], 'prepared')

    def test_staged_initramfs_must_have_exact_module_and_correct_driver_order(self):
        original_run = self.fake_run
        for force, module, expected in (
                ('rd.driver.pre=gpu_unlock\nrd.driver.pre=nvidia', b'signed module', True),
                ('rd.driver.pre=nvidia\nrd.driver.pre=gpu_unlock', b'signed module', False),
                ('rd.driver.pre=gpu_unlock\nrd.driver.pre=nvidia', b'unsigned module', False),
                ('rd.driver.pre=nvidia', b'signed module', False)):
            def fake_run(*args, **kwargs):
                if args[0] == 'lsinitrd':
                    if '-f' not in args:
                        return 'usr/lib/modules/7.test.x86_64/extra/gpu_unlock.ko\nusr/lib/firmware/gpu-unlock/610.43.03/booter_load_ad102.bin'
                    if args[2].endswith('gpu_unlock.ko'):
                        kwargs['stdout'].write(module)
                        return ''
                    return force
                return original_run(*args, **kwargs)
            with self.subTest(force=force, module=module), patch.object(gpu, 'run', fake_run):
                if expected:
                    gpu.inspect_staged_initramfs(self.state, self.booted)
                else:
                    with self.assertRaises(RuntimeError):
                        gpu.inspect_staged_initramfs(self.state, self.booted)

    def test_success_requires_all_checks_and_current_boot_target_evidence(self):
        self.state['phase'] = 'installed'
        gpu.save(self.state)
        gpu.MODULE.mkdir()
        (gpu.MODULE / 'taint').write_text('O')
        for log, result in [(self.log, 0), ('', 1),
                            ('pci 0000:02:00.0: gpu_unlock: unlocked', 1),
                            (self.log + 'nvidia 0000:01:00.0: gpu_unlock: unlock after resume failed (-110)', 1)]:
            self.log = log
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(gpu.status(), result)
            self.assertIn('UNLOCK CONFIRMED' if result == 0 else 'UNLOCK NOT CONFIRMED', output.getvalue())

    def test_status_collects_all_failures_without_host_mutation(self):
        gpu.CMDLINE.write_text('quiet')
        output = io.StringIO()
        self.mok = (0, 'is not enrolled', '')
        with contextlib.redirect_stdout(output):
            self.assertEqual(gpu.status(), 1)
        for name in ('Signing certificate enrolled', 'Module loaded', 'Boot target enabled', 'Installation active'):
            self.assertIn('FAIL  ' + name, output.getvalue())
        self.assertTrue(any(c[0] == 'journalctl' for c in self.calls))
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))

    def test_status_rejects_another_device_or_additional_target_even_with_success_log(self):
        self.state['phase'] = 'installed'
        gpu.save(self.state)
        gpu.MODULE.mkdir()
        (gpu.MODULE / 'taint').write_text('O')
        (gpu.PCI / self.target / 'device').write_text('0x2704\n')
        gpu.CMDLINE.write_text('quiet gpu_unlock.targets=' + self.target + ' gpu-unlock.targets=all')
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(gpu.status(), 1)
        self.assertIn('FAIL  Boot target enabled', output.getvalue())
        self.assertIn('FAIL  Selected NVIDIA GPU usable', output.getvalue())

    def test_target_is_explicit_and_never_all(self):
        self.assertEqual(gpu.target_device(), (self.target, '0x2782'))
        for target in ('all', '01:00.0', '0000:02:00.0', '0000:01:00.0;reboot'):
            with self.assertRaises(RuntimeError):
                gpu.target_device(target)

    def test_existing_signing_key_is_never_replaced(self):
        key = self.root / 'keys/mok.key'
        key.write_text('precious key')
        key.chmod(0o600)
        self.assertEqual(gpu.ensure_key()[0].read_text(), 'precious key')
        key.chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, 'permissions'):
            gpu.ensure_key()
        self.assertFalse(any(c[0] == 'openssl' for c in self.calls))

    def test_rpm_has_exact_kernel_dependency_and_no_signature_stripping(self):
        spec = gpu.package_spec(self.state['kernel'], '7.test-300.fc45')
        self.assertIn('Requires: kernel-core = 7.test-300.fc45', spec)
        self.assertIn('%global __os_install_post %{nil}', spec)
        self.assertIn('/usr/sbin/depmod -a 7.test.x86_64', spec)
        self.assertIn('05-dev-toolbox-gpu-unlock.conf', spec)
        self.assertNotIn('dkms', spec.lower())

    def test_installed_preparation_refuses_to_reuse_device_id_after_card_replacement(self):
        self.state['phase'] = 'installed'
        gpu.save(self.state)
        (gpu.PCI / self.target / 'device').write_text('0x2704\n')
        with self.assertRaisesRegex(RuntimeError, 'remove'):
            gpu.prepare()
        self.assertFalse(gpu.LAUNCHER.exists())

    def test_prepare_rebuilds_for_replacement_and_isolates_key_from_build_and_packaging(self):
        (gpu.PCI / self.target / 'device').write_text('0x2704\n')
        key = self.root / 'keys/mok.key'
        key.write_text('private fixture')
        key.chmod(0o600)
        containers = []

        def fake_run(*args, **kwargs):
            if args[:2] == ('git', 'init'):
                source = Path(args[2])
                (source / 'kernel/gpu_unlock').mkdir(parents=True)
                (source / 'kernel/gpu_unlock/recipes.c').write_text('AD103(0x2704)')
            if args[0] == 'git' and 'rev-parse' in args:
                return gpu.REVISION
            if args[:2] == ('podman', 'build'):
                return 'builder-image-id'
            if args[:2] == ('podman', 'run'):
                containers.append(args)
                mounts = {dest: Path(src) for src, dest, mode in
                          (args[i+1].split(':') for i, arg in enumerate(args) if arg == '-v')}
                if args[-1] == '/work/build.sh':
                    self.assertEqual(set(mounts), {'/work'})
                    work = mounts['/work']
                    self.run_process(['bash', '-n', str(work / 'build.sh')], check=True)
                    (work / 'source/kernel/gpu_unlock/gpu_unlock.ko').write_bytes(b'unsigned fixture')
                    # Upstream can overwrite anything in its writable mount.
                    (work / 'gpu-unlock.spec').write_text('untrusted')
                    (work / 'sign-package.sh').write_text('untrusted')
                elif '/keys' in mounts:
                    self.assertEqual(set(mounts), {'/sign', '/keys'})
                    self.assertIn(f'{key.parent}:/keys:ro,Z', args)
                    self.assertIn('--network=none', args)
                    self.assertIn('--read-only', args)
                    self.assertEqual(args[args.index('--entrypoint') + 1:],
                                     ('/usr/src/kernels/7.test.x86_64/scripts/sign-file', 'builder-image-id',
                                      'sha256', '/keys/mok.key', '/keys/mok.der', '/sign/gpu_unlock.ko'))
                    module = mounts['/sign'] / 'gpu_unlock.ko'
                    self.assertEqual(list(mounts['/sign'].iterdir()), [module])
                    self.assertEqual(module.read_bytes(), b'unsigned fixture')
                    module.write_bytes(b'signed fixture')
                else:
                    self.assertEqual(set(mounts), {'/work', '/build', '/signed'})
                    self.assertIn('--network=none', args)
                    self.assertEqual(args[-1], '/work/package.sh')
                    self.assertIn(f"{mounts['/signed']}:/signed:ro,Z", args)
                    work = mounts['/work']
                    self.run_process(['bash', '-n', str(work / 'package.sh')], check=True)
                    spec = (work / 'gpu-unlock.spec').read_text()
                    self.assertIn('/signed/gpu_unlock.ko', spec)
                    self.assertNotIn('make -C', spec)
                    self.assertNotIn('/keys', spec)
                    packages = work / 'rpm/RPMS/x86_64'
                    packages.mkdir(parents=True)
                    (packages / self.rpm.name).write_bytes(b'rpm fixture')
            if args[:3] == ('modinfo', '-F', 'firmware'):
                return 'gpu-unlock/610.43.03/booter_load_ad102.bin'
            return self.fake_run(*args, **kwargs)

        with patch.object(gpu, 'run', fake_run), \
                patch.object(gpu.platform, 'machine', return_value='x86_64'), \
                patch.object(gpu.platform, 'freedesktop_os_release', return_value={'ID': 'fedora', 'VERSION_ID': '45'}):
            gpu.prepare()
            gpu.prepare()  # The updated device ID can now reuse the cache.
        self.assertEqual(gpu.manifest()['device'], '0x2704')
        self.assertEqual(gpu.manifest()['phase'], 'prepared')
        self.assertEqual(len(containers), 3)
        self.assertEqual(self.module.read_bytes(), b'signed fixture')
        self.assertFalse((self.root / 'enabled').exists())
        self.assertTrue(gpu.LAUNCHER.is_file())
        self.assertFalse(any(c[0] == 'sudo' for c in self.calls))


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.bin = self.home / 'bin'
        self.bin.mkdir()
        # Cleanup removes the uv receipt under XDG_CONFIG_HOME. Never inherit
        # any of the caller's storage paths or shell startup hooks here.
        self.env = dict(HOME=str(self.home), PATH=f'{self.bin}:/usr/bin:/bin',
                        XDG_CONFIG_HOME=str(self.home / '.config'),
                        XDG_DATA_HOME=str(self.home / 'data'), XDG_CACHE_HOME=str(self.home / 'cache'))

    def script(self, name, contents):
        path = self.bin / name
        path.write_text('#!/usr/bin/env bash\n' + contents)
        path.chmod(0o755)

    def test_verifier_exercises_installed_launcher_even_before_activation(self):
        root = self.home / '.local/share/dev-toolbox/gpu-unlock'
        root.mkdir(parents=True)
        (root / 'install.json').touch()
        launcher = self.home / '.local/bin/dev-gpu-unlock'
        launcher.parent.mkdir(parents=True)
        self.script('timeout', 'shift 2\nif [[ "$1" == */dev-gpu-unlock ]]; then exec "$@"; fi\n')
        self.script('toolbox', 'echo TOOLBOX_CHECKS_RAN\n')
        for mode in (None, 0o644, 0o755):
            with self.subTest(mode=mode):
                if mode == 0o644:
                    launcher.write_text('#!/usr/bin/env bash\n[[ "$1" == --help ]]\n')
                    launcher.chmod(mode)
                elif mode == 0o755:
                    launcher.unlink()
                    with patch.multiple(gpu, LAUNCHER=launcher, HELPER=self.home / '.local/lib/dev-toolbox/gpu-unlock.py'):
                        gpu.install_helper()
                result = subprocess.run(['bash', str(SOURCE.parent / 'verify-dev-toolbox.sh')],
                                        env=self.env, capture_output=True, text=True)
                self.assertEqual(result.returncode, int(mode != 0o755), result.stdout + result.stderr)
                self.assertEqual('  - gpu-unlock launcher' in result.stdout, mode != 0o755)
                self.assertIn('gpu-unlock launcher', result.stdout)
                if mode == 0o755:
                    self.assertIn('usage:', result.stdout)
                self.assertNotIn('gpu-unlock current boot', result.stdout)
                self.assertIn('TOOLBOX_CHECKS_RAN', result.stdout)

    def test_verifier_gpu_failure_does_not_skip_toolbox(self):
        root = self.home / '.local/share/dev-toolbox/gpu-unlock'
        root.mkdir(parents=True)
        (root / 'enabled').touch()
        self.script('timeout', '[[ "${@: -1}" != status ]]\n')
        self.script('toolbox', 'echo TOOLBOX_CHECKS_RAN\nexit 0\n')
        result = subprocess.run(['bash', str(SOURCE.parent / 'verify-dev-toolbox.sh')],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('gpu-unlock launcher', result.stdout)
        self.assertIn('  - gpu-unlock current boot', result.stdout)
        self.assertIn('TOOLBOX_CHECKS_RAN', result.stdout)

    def test_general_cleanup_preserves_boot_integration_and_keys(self):
        receipt = self.home / '.config/uv/uv-receipt.json'
        receipt.parent.mkdir(parents=True)
        receipt.write_text('fixture')
        preserve = ['.local/share/dev-toolbox/gpu-unlock/keys/mok.key',
                    '.local/share/dev-toolbox/gpu-unlock/install.json',
                    '.local/share/dev-toolbox/gpu-unlock/enabled',
                    '.local/lib/dev-toolbox/gpu-unlock.py', '.local/bin/dev-gpu-unlock']
        for path in preserve:
            destination = self.home / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text('precious')
        self.script('toolbox', '[[ "$1" == rm ]]\n')
        self.script('flatpak', 'exit 1\n')
        result = subprocess.run(['bash', str(SOURCE.parent / 'cleanup-dev-toolbox.sh'), '--yes'],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(receipt.exists())
        self.assertTrue(all((self.home / path).read_text() == 'precious' for path in preserve))


if __name__ == '__main__':
    unittest.main()
