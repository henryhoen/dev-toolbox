"""Offline regression tests for optional ComfyUI lifecycle and HTTP probing."""
import importlib.util
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'comfyui-dev-toolbox.py'
spec = importlib.util.spec_from_file_location('comfyui_lifecycle', SOURCE)
comfy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(comfy)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        paths = {'HOME': self.home, 'ROOT': self.home / 'app', 'DATA': self.home / 'data',
                 'CONFIG': self.home / 'config', 'ENABLED': self.home / 'config/enabled',
                 'HELPER': self.home / 'lib/comfyui.py', 'LAUNCHER': self.home / 'bin/comfyui',
                 'UNIT': self.home / 'systemd/comfyui.service', 'UV': self.home / 'bin/uv'}
        self.paths = patch.multiple(comfy, **paths)
        self.paths.start()
        self.addCleanup(self.paths.stop)
        comfy.UV.parent.mkdir(parents=True)
        comfy.UV.touch()
        self.calls = []
        self.tag = 'v1.0.0'
        self.fail_install = False
        self.fail_start = False
        self.dirty = False
        self.active = False
        self.missing_python = False
        for name, value in [('host_preflight', lambda: None), ('latest_tag', lambda: self.tag),
                            ('probe_server', lambda _: None), ('run', self.fake_run), ('uv', self.fake_uv),
                            ('install_compiler', self.fake_compiler)]:
            mock = patch.object(comfy, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        active = patch.object(comfy.subprocess, 'run', lambda *_args, **_kw: type('Result', (), {'returncode': 0 if self.active else 3})())
        active.start()
        self.addCleanup(active.stop)

    def fake_compiler(self, release):
        compiler = release / '.compiler'
        compiler.mkdir()
        for name in ('cc', 'c++'):
            wrapper = compiler / name
            wrapper.touch()
            wrapper.chmod(0o755)
        return {'version': 'test-zig', 'url': 'https://ziglang.org/test', 'sha256': 'a' * 64}

    def fake_run(self, *args, **kwargs):
        args = tuple(str(a) for a in args)
        self.calls.append(args)
        if args[:2] == ('git', 'clone'):
            candidate = Path(args[-1])
            (candidate / '.git/info').mkdir(parents=True)
            (candidate / 'requirements.txt').write_text('torch\naiohttp\n')
        if args[0] == 'git' and 'status' in args:
            return ' M main.py' if self.dirty else ''
        if args[0] == 'git' and 'rev-parse' in args:
            return 'a' * 40
        if args[:3] == ('systemctl', '--user', 'start') and self.fail_start:
            self.fail_start = False
            raise subprocess.CalledProcessError(1, args)
        return ''

    def fake_uv(self, *args, **kwargs):
        args = tuple(str(a) for a in args)
        self.calls.append(('uv',) + args)
        if args[:2] == ('python', 'find'):
            if self.missing_python:
                raise subprocess.CalledProcessError(1, args)
            return sys.executable
        if args[:2] == ('python', 'install'):
            self.missing_python = False
        if args[0] == 'venv':
            venv = Path(args[-1])
            (venv / 'bin').mkdir(parents=True)
            (venv / 'bin/python').symlink_to(sys.executable)
        if args[:2] == ('pip', 'install') and self.fail_install:
            raise subprocess.CalledProcessError(1, args)
        if args[:2] == ('pip', 'freeze'):
            return 'torch==2.11.0+cu130\naiohttp==3.14.0'
        if args == ('--version',):
            return 'uv test'
        return ''

    def test_bootstrap_no_models_or_autostart(self):
        self.missing_python = True
        comfy.setup()
        release = comfy.current_release()
        manifest = json.loads((release / 'install.json').read_text())
        self.assertEqual(manifest['python'], sys.executable)
        self.assertIn(('uv', 'python', 'install', '3.13', '--no-bin'), self.calls)
        self.assertTrue((release / 'requirements.lock').is_file())
        self.assertTrue(comfy.UNIT.is_file())
        self.assertEqual(manifest['gguf']['repo'], comfy.GGUF_REPO)
        self.assertEqual(manifest['gguf']['repo'], 'https://github.com/molbal/ComfyUI-GGUF.git')
        self.assertTrue((release / '.managed-custom-nodes/ComfyUI-GGUF').is_dir())
        self.assertFalse((comfy.DATA / 'custom_nodes/ComfyUI-GGUF').exists())
        self.assertFalse(any(c[:3] in [('systemctl', '--user', 'start'), ('systemctl', '--user', 'enable')] for c in self.calls))
        self.assertEqual(list((comfy.DATA / 'models').rglob('*.safetensors')), [])
        # Only package installs are used; no model client or model download exists.
        self.assertTrue(all(c[0] in ('git', 'uv', 'systemctl', str(comfy.python_for(release))) for c in self.calls))
        self.assertTrue(all(not p.is_file() for p in (comfy.DATA / 'models').rglob('*')))

    def test_update_preserves_python_data_and_previous(self):
        comfy.setup()
        old = comfy.current_release()
        (comfy.DATA / 'output/image.png').write_text('precious')
        self.calls.clear()
        self.tag = 'v1.1.0'
        self.active = True
        comfy.setup()
        self.assertNotEqual(comfy.current_release(), old)
        self.assertEqual((comfy.ROOT / 'previous').resolve(), old)
        self.assertFalse(any(c[:3] in [('uv', 'python', 'find'), ('uv', 'python', 'install')] for c in self.calls))
        self.assertIn(('systemctl', '--user', 'stop', 'comfyui.service'), self.calls)
        self.assertIn(('systemctl', '--user', 'start', 'comfyui.service'), self.calls)
        self.assertEqual((comfy.DATA / 'output/image.png').read_text(), 'precious')

    def test_city96_release_migrates_to_molbal(self):
        comfy.setup()
        old = comfy.current_release()
        manifest_path = old / 'install.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['gguf']['repo'] = 'https://github.com/city96/ComfyUI-GGUF.git'
        manifest_path.write_text(json.dumps(manifest))
        self.calls.clear()
        comfy.setup()
        current = comfy.current_release()
        self.assertNotEqual(current, old)
        self.assertEqual(json.loads((current / 'install.json').read_text())['gguf']['repo'],
                         'https://github.com/molbal/ComfyUI-GGUF.git')
        self.assertTrue(any(c[:2] == ('git', 'clone') and comfy.GGUF_REPO in c for c in self.calls))
        self.assertFalse(any('https://github.com/city96/ComfyUI-GGUF.git' in c for c in self.calls))
        self.assertEqual((comfy.ROOT / 'previous').resolve(), old)

    def test_failed_install_keeps_current_and_running_service(self):
        comfy.setup()
        old = comfy.current_release()
        self.active = True
        self.calls.clear()
        self.fail_install = True
        with self.assertRaises(subprocess.CalledProcessError):
            comfy.setup()
        self.assertEqual(comfy.current_release(), old)
        self.assertEqual(list(comfy.ROOT.glob('release-*')), [old])
        self.assertNotIn(('systemctl', '--user', 'stop', 'comfyui.service'), self.calls)

    def test_restart_failure_rolls_back(self):
        comfy.setup()
        old = comfy.current_release()
        self.active = True
        self.fail_start = True
        with self.assertRaises(subprocess.CalledProcessError):
            comfy.setup()
        self.assertEqual(comfy.current_release(), old)

    def test_dirty_source_is_never_overwritten(self):
        comfy.setup()
        old = comfy.current_release()
        self.dirty = True
        self.calls.clear()
        with self.assertRaisesRegex(RuntimeError, 'Local ComfyUI changes'):
            comfy.setup()
        self.assertEqual(comfy.current_release(), old)
        self.assertFalse(any(c[:2] == ('git', 'clone') for c in self.calls))

    def test_unmanaged_directory_refused(self):
        comfy.ROOT.mkdir()
        (comfy.ROOT / 'keep').write_text('personal')
        with self.assertRaisesRegex(RuntimeError, 'unmanaged'):
            comfy.setup()
        self.assertEqual((comfy.ROOT / 'keep').read_text(), 'personal')

    def test_committed_source_changes_are_preserved(self):
        comfy.setup()
        old = comfy.current_release()
        manifest = json.loads((old / 'install.json').read_text())
        manifest['commit'] = 'b' * 40
        (old / 'install.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(RuntimeError, 'Local ComfyUI changes'):
            comfy.setup()
        self.assertEqual(comfy.current_release(), old)

    def test_modified_gguf_checkout_is_preserved(self):
        comfy.setup()
        old = comfy.current_release()
        original_run = self.fake_run

        def modified_gguf(*args, **kwargs):
            if 'status' in args and str(args[2]).endswith('ComfyUI-GGUF'):
                return ' M nodes.py'
            return original_run(*args, **kwargs)

        with patch.object(comfy, 'run', modified_gguf):
            with self.assertRaisesRegex(RuntimeError, 'Local ComfyUI changes'):
                comfy.setup()
        self.assertEqual(comfy.current_release(), old)

    def test_failed_gguf_install_keeps_current(self):
        comfy.setup()
        old = comfy.current_release()
        original_uv = self.fake_uv

        def fail_gguf(*args, **kwargs):
            if any('ComfyUI-GGUF/requirements.txt' in str(arg) for arg in args):
                raise subprocess.CalledProcessError(1, args)
            return original_uv(*args, **kwargs)

        with patch.object(comfy, 'uv', fail_gguf):
            with self.assertRaises(subprocess.CalledProcessError):
                comfy.setup()
        self.assertEqual(comfy.current_release(), old)
        self.assertEqual(list(comfy.ROOT.glob('release-*')), [old])

    def test_unmanaged_unit_is_preserved(self):
        comfy.UNIT.parent.mkdir(parents=True, exist_ok=True)
        comfy.UNIT.write_text('personal service')
        with self.assertRaisesRegex(RuntimeError, 'unmanaged file'):
            comfy.setup()
        self.assertEqual(comfy.UNIT.read_text(), 'personal service')

    def test_home_alias_does_not_prune_previous_release(self):
        comfy.ROOT.mkdir()
        (comfy.ROOT / '.managed-by-dev-toolbox').touch()
        alias = self.home / 'alias'
        alias.symlink_to(comfy.ROOT, target_is_directory=True)
        with patch.object(comfy, 'ROOT', alias):
            comfy.setup()
            old = comfy.current_release()
            comfy.setup()
            self.assertTrue(old.is_dir())
            self.assertEqual((comfy.ROOT / 'previous').resolve(), old)

    def test_launcher_forwards_help_to_comfyui(self):
        comfy.setup()
        with patch.object(sys, 'argv', ['helper', 'run', '--help']), \
                patch.object(comfy.os, 'chdir'), patch.object(comfy.os, 'execve') as execute:
            comfy.main()
        self.assertIn('--help', execute.call_args.args[1])
        self.assertIn('--listen', execute.call_args.args[1])
        self.assertEqual(execute.call_args.args[2]['CC'], str(comfy.current_release() / '.compiler/cc'))

    def test_only_two_clean_releases_retained(self):
        for version in range(3):
            self.tag = f'v1.{version}.0'
            comfy.setup()
        self.assertEqual(len(list(comfy.ROOT.glob('release-*'))), 2)


class CompilerTests(unittest.TestCase):
    def test_official_bundle_checksum_and_wrappers(self):
        bundle = io.BytesIO()
        with tarfile.open(fileobj=bundle, mode='w:xz') as archive:
            contents = b'#!/bin/sh\necho compiler-fixture\n'
            entry = tarfile.TarInfo('zig-linux/zig')
            entry.size = len(contents)
            entry.mode = 0o755
            archive.addfile(entry, io.BytesIO(contents))
        payload = bundle.getvalue()
        digest = hashlib.sha256(payload).hexdigest()
        index = {'0.17.1': {'x86_64-linux': {
            'tarball': 'https://ziglang.org/download/0.17.1/zig.tar.xz', 'shasum': digest}}}
        with tempfile.TemporaryDirectory() as name:
            release = Path(name)
            with patch.object(comfy.platform, 'machine', return_value='x86_64'), \
                    patch.object(comfy.urllib.request, 'urlopen', side_effect=[
                        io.BytesIO(json.dumps(index).encode()), io.BytesIO(payload)]), \
                    patch.object(comfy, 'run'):
                manifest = comfy.install_compiler(release)
            self.assertEqual(manifest['sha256'], digest)
            compiler = release / '.compiler/cc'
            self.assertTrue(os.access(compiler, os.X_OK))
            result = subprocess.run([str(compiler), '--version'], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('compiler-fixture', result.stdout)
            self.assertEqual(comfy.runtime_env(release)['CC'], str(compiler))

    def test_corrupt_bundle_is_rejected(self):
        index = {'0.17.1': {'x86_64-linux': {
            'tarball': 'https://ziglang.org/download/0.17.1/zig.tar.xz', 'shasum': '0' * 64}}}
        with tempfile.TemporaryDirectory() as name, \
                patch.object(comfy.platform, 'machine', return_value='x86_64'), \
                patch.object(comfy.urllib.request, 'urlopen', side_effect=[
                    io.BytesIO(json.dumps(index).encode()), io.BytesIO(b'incomplete')]):
            with self.assertRaisesRegex(RuntimeError, 'checksum mismatch'):
                comfy.install_compiler(Path(name))

    def test_verifier_rejects_missing_compiler(self):
        with tempfile.TemporaryDirectory() as name:
            with self.assertRaisesRegex(RuntimeError, 'host JIT compiler is missing'):
                comfy.run_gpu_test(Path(name))


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.bin = self.home / 'bin'
        self.bin.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), PATH=f'{self.bin}:/usr/bin:/bin',
                        XDG_DATA_HOME=str(self.home / 'data'), XDG_CACHE_HOME=str(self.home / 'cache'),
                        XDG_CONFIG_HOME=str(self.home / '.config'), MOCK_CALLS=str(self.home / 'calls'))

    def script(self, name, text):
        path = self.bin / name
        path.write_text('#!/usr/bin/env bash\n' + text)
        path.chmod(0o755)

    def touch(self, path, text='keep'):
        path = self.home / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_cleanup_preserves_data_and_stops_before_removing_python(self):
        self.script('systemctl', 'printf "%s\\n" "$*" >> "$MOCK_CALLS"\n[[ -f "$HOME/.local/bin/uv" ]] || exit 99\n')
        self.script('toolbox', '[[ "$1" == rm ]]\n')
        self.script('flatpak', 'exit 1\n')
        self.touch('.local/bin/uv')
        self.touch('cache/dev-toolbox/comfyui/zig/cache-artifact')
        self.touch('.local/opt/comfyui/.managed-by-dev-toolbox')
        self.touch('.local/opt/comfyui/current-data')
        self.touch('.config/dev-toolbox/comfyui-enabled')
        self.touch('.config/systemd/user/comfyui.service', '# Managed by dev-toolbox\n')
        self.touch('.local/lib/dev-toolbox/comfyui.py')
        self.touch('.local/bin/comfyui', '#!/usr/bin/env bash\n# Managed by dev-toolbox\n')
        precious = [self.touch('ai/comfyui/models/model.safetensors'),
                    self.touch('ai/comfyui/output/image.png'),
                    self.touch('ai/comfyui/user/workflows/example.json')]
        cleanup = SOURCE.parent / 'cleanup-dev-toolbox.sh'
        result = subprocess.run(['bash', str(cleanup), '--yes'], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('--user disable --now comfyui.service', (self.home / 'calls').read_text())
        for path in ('.local/opt/comfyui', '.local/bin/comfyui', '.local/lib/dev-toolbox/comfyui.py',
                     '.config/systemd/user/comfyui.service', '.config/dev-toolbox/comfyui-enabled',
                     'cache/dev-toolbox/comfyui'):
            self.assertFalse((self.home / path).exists(), path)
        self.assertTrue(all(path.read_text() == 'keep' for path in precious))
        # Rerunning after removal is safe even if no user systemd instance exists.
        self.script('systemctl', 'exit 1\n')
        result = subprocess.run(['bash', str(cleanup), '--yes'], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_cleanup_without_opt_in_preserves_unmanaged_comfyui(self):
        self.script('toolbox', '[[ "$1" == rm ]]\n')
        self.script('flatpak', 'exit 1\n')
        launcher = self.touch('.local/bin/comfyui', 'personal launcher')
        app = self.touch('.local/opt/comfyui/personal')
        unit = self.touch('.config/systemd/user/comfyui.service', 'personal service')
        result = subprocess.run(['bash', str(SOURCE.parent / 'cleanup-dev-toolbox.sh'), '--yes'],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(launcher.exists() and app.exists() and unit.exists())

    def test_stop_failure_preserves_application_and_interpreter(self):
        self.script('systemctl', 'exit 1\n')
        self.touch('.config/systemd/user/comfyui.service', '# Managed by dev-toolbox\n')
        interpreter = self.touch('.local/bin/uv')
        app = self.touch('.local/opt/comfyui/.managed-by-dev-toolbox')
        result = subprocess.run(['bash', str(SOURCE.parent / 'cleanup-dev-toolbox.sh'), '--yes'],
                                env=self.env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(interpreter.exists() and app.exists())

    def test_cleanup_refuses_concurrent_setup(self):
        self.touch('.config/dev-toolbox/comfyui-enabled')
        lock_path = self.touch('.config/dev-toolbox/comfyui.lock')
        app = self.touch('.local/opt/comfyui/.managed-by-dev-toolbox')
        with lock_path.open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = subprocess.run(['bash', str(SOURCE.parent / 'cleanup-dev-toolbox.sh'), '--yes'],
                                    env=self.env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('ComfyUI setup is running', result.stderr)
        self.assertTrue(app.exists())

    def test_optional_verifier_collects_failure_and_runs_container(self):
        self.touch('.config/dev-toolbox/comfyui-enabled')
        self.script('timeout', '[[ "${MOCK_FAIL:-}" != 1 || "${@: -1}" != startup ]]\n')
        self.script('toolbox', 'echo container >> "$MOCK_CALLS"\nexit 0\n')
        for fail, expected in [('0', 0), ('1', 1)]:
            env = dict(self.env, MOCK_FAIL=fail)
            result = subprocess.run(['bash', str(SOURCE.parent / 'verify-dev-toolbox.sh')],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
            self.assertIn('Optional host ComfyUI', result.stdout)
            self.assertIn(f'{expected} failed', result.stdout)
            self.assertIn('container', (self.home / 'calls').read_text())
            if expected:
                self.assertIn('  - ComfyUI HTTP startup', result.stdout)


class ProbeTests(unittest.TestCase):
    def test_missing_managed_gguf_cannot_silently_skip_verification(self):
        with tempfile.TemporaryDirectory() as name:
            release = Path(name)
            (release / 'install.json').write_text(json.dumps({'gguf': {'commit': 'a' * 40}}))
            with self.assertRaisesRegex(RuntimeError, 'GGUF installation is incomplete'):
                comfy.probe_server(release)

    def test_managed_gguf_must_register_and_user_nodes_stay_disabled(self):
        for registered in ('dynamic', 'legacy', 'missing'):
            with self.subTest(registered=registered), tempfile.TemporaryDirectory() as name:
                release = Path(name)
                (release / '.venv/bin').mkdir(parents=True)
                (release / '.venv/bin/python').symlink_to(sys.executable)
                (release / 'managed-nodes.yaml').write_text('{}')
                (release / 'main.py').write_text('''
import argparse, json
from http.server import BaseHTTPRequestHandler, HTTPServer
p = argparse.ArgumentParser()
p.add_argument('--port', type=int)
p.add_argument('--whitelist-custom-nodes', nargs='+')
a, other = p.parse_known_args()
assert a.whitelist_custom_nodes == ['ComfyUI-GGUF']
assert '--disable-all-custom-nodes' in other
assert '--extra-model-paths-config' in other
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        value = {'system': {}, 'devices': []}
        if self.path == '/object_info':
            value = NODE_FIXTURE
        self.wfile.write(json.dumps(value).encode())
HTTPServer(('127.0.0.1', a.port), Handler).serve_forever()
'''.replace('NODE_FIXTURE', repr(
                    dict.fromkeys(comfy.GGUF_DYNAMIC_NODES, {}) if registered == 'dynamic' else
                    {'UnetLoaderGGUF': {}, 'CLIPLoaderGGUF': {}} if registered == 'legacy' else {})))
                if registered == 'dynamic':
                    comfy.probe_server(release)
                else:
                    with self.assertRaisesRegex(RuntimeError, 'GGUF Dynamic VRAM loaders did not register'):
                        comfy.probe_server(release)

    def test_http_probe_uses_empty_data_and_reaps_process(self):
        with tempfile.TemporaryDirectory() as name:
            release = Path(name)
            (release / '.venv/bin').mkdir(parents=True)
            (release / '.venv/bin/python').symlink_to(sys.executable)
            (release / 'main.py').write_text('''
import argparse, json, os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument('--port', type=int)
p.add_argument('--base-directory')
a, other = p.parse_known_args()
assert '--offline' in other and '--disable-all-custom-nodes' in other
assert not list(Path(a.base_directory).glob('models/**/*'))
Path('child-pid').write_text(str(os.getpid()))
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({'system': {}, 'devices': []}).encode())
HTTPServer(('127.0.0.1', a.port), Handler).serve_forever()
''')
            comfy.probe_server(release)
            pid = int((release / 'child-pid').read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    def test_failed_start_reports_log(self):
        with tempfile.TemporaryDirectory() as name:
            release = Path(name)
            (release / '.venv/bin').mkdir(parents=True)
            (release / '.venv/bin/python').symlink_to(sys.executable)
            (release / 'main.py').write_text('raise RuntimeError("startup fixture failed")\n')
            with self.assertRaisesRegex(RuntimeError, 'startup fixture failed'):
                comfy.probe_server(release)


if __name__ == '__main__':
    unittest.main()
