#!/usr/bin/env python3
"""The app settings contract (protocol v2) of this package, checked without podman, systemd or a real install.

The Cockpit page (Tools > Applications > <app> > Settings) runs scripts/settings.py, a stub that only runs the shared
engine vendored at scripts/lib/woow_app_settings.py, against config/settings.json. This test:

  pins     the engine to the pinned 2.0.4 candidate SHA-256 and the stub to the canonical one (Woow_cockpit app-settings/)
  checks   config/settings.json with the engine's own validation
  runs     the real commands in a throwaway HOME with fake systemctl, systemd-run and podman on PATH:
             get     a fresh HOME holding only the example env file(s): ok, schema 2, every field, only the
                     problems the example has on purpose (EXAMPLE_PROBLEMS)
             apply   values are stored (env files stay 0600) and handed to `systemd-run --user ... -I <engine> run`;
                     a secret reaches podman on stdin only and is never in argv, logs or state files
             run     in a copy of the package whose installer/action scripts are recorders, the background run
                     executes the declared installer and try-restarts the declared units that are running

Run: python3 tests/app-settings.py  (stdlib only; CI: .github/workflows/scripts.yml)

The package-specific cases at the end cover the identity guard: scripts/settings-install.sh passes
--allow-identity-change to scripts/install.sh only when the confirmed login_server or hostname changed.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True  # importing the engine must not leave scripts/lib/__pycache__ in the checkout
REPO = Path(__file__).resolve().parent.parent
ENGINE = REPO / 'scripts/lib/woow_app_settings.py'
STUB = REPO / 'scripts/settings.py'
MANIFEST = REPO / 'config/settings.json'
# Woow_cockpit app-settings/VERSIONS: "2.0.4  <sha256>". Upgrading the engine = copy both files again and update
# these two lines together.
ENGINE_VERSION = '2.0.4'
ENGINE_SHA256 = '496c0dfbe182d2e13b663d3f78d11ef37b161eb131ac05338e9551f75a1d16b5'
STUB_SHA256 = '5c7bd0a37490c10aa7caccb4b031130f44470ad69c2fc964aa977aef7e020ee7'

# ---- this package -------------------------------------------------------------------------------------------------
APP = 'woow-tailscale'
NODE_ENV = '.config/woow-tailscale/tailscale.env'
# home-relative env file -> the repo file a fresh install starts from
ENV_FILES = {NODE_ENV: 'config/node/tailscale.env.example',
             '.config/woow-tailscale/woow-tailscale.env': 'config/woow-tailscale.env.example'}
# one apply per entry: (field values to set, {home-relative env file: {KEY: expected text}}, confirm keys)
INSTALL_CASE = ({'hostname': 'office-1'}, {NODE_ENV: {'TS_HOSTNAME': 'office-1'}}, ['hostname'])
RUNTIME_CASE = ({'accept_dns': False, 'log_level': 'debug', 'no_logs': True, 'tags': 'tag:server,tag:woow'},
                {NODE_ENV: {'TS_ACCEPT_DNS': 'false', 'TS_LOG_LEVEL': 'debug', 'TS_NO_LOGS_NO_SUPPORT': 'true',
                            'TS_TAGS': 'tag:server,tag:woow'}}, [])
SECRET_CASE = None       # no podman secret: TS_AUTHKEY stays in the 0600 node env file (see AuthKey below)
# The package-relative installer argv the background run executes for INSTALL_CASE (after the engine's own handling).
INSTALL_ARGV = ['scripts/settings-install.sh']
# Units the fake systemctl reports as loaded and running (try-restart only touches those).
RUNNING_UNITS = ['woow-tailscale.service']
# The example node env keeps TS_HOSTNAME=woow-node on purpose: install.sh refuses it, and so does the page.
EXAMPLE_PROBLEMS = {'hostname': 'invalid-value'}
# -------------------------------------------------------------------------------------------------------------------

FAKE_SECRET = 'fake-value-for-tests-7f3a'  # never a real credential; must never show up in argv, logs or state

SHIM = r'''#!{python} -I
"""Fake {tool} for tests/app-settings.py: records argv (never stdin), answers from $SHIM_STATE."""
import json, os, sys
tool, argv = {tool!r}, sys.argv[1:]
data = sys.stdin.read() if (tool == 'podman' and argv[:2] == ['secret', 'create']) else ''
with open(os.environ['SHIM_LOG'], 'a', encoding='utf-8') as log:
    log.write(json.dumps({{'tool': tool, 'argv': argv, 'stdin_len': len(data)}}) + '\n')
with open(os.environ['SHIM_STATE'], encoding='utf-8') as handle:
    state = json.load(handle)
if tool == 'systemctl':
    unit = argv[-1] if argv else ''
    if 'is-active' in argv:
        sys.exit(0 if unit in state['active'] else 3)
    if 'show' in argv:
        if '--property=LoadState' in argv and '--property=ActiveState' in argv:
            if state.get('show_exit'):
                sys.exit(state['show_exit'])
            unit = argv[argv.index('show') + 1]
            active = unit in state['active']
            print('LoadState=' + ('loaded' if active else 'not-found'))
            print('ActiveState=' + ('active' if active else 'inactive'))
            sys.exit(0)
        if '--property=LoadState' in argv:
            print('loaded' if unit in state['loaded'] else 'not-found')
        elif '--property=ActiveState' in argv:
            print('active' if unit in state['active'] else 'inactive')
        sys.exit(0)
    sys.exit(0)
if tool == 'podman' and argv[:2] == ['secret', 'inspect']:
    labels = state['secrets'].get(argv[-1])
    if labels is None:
        print('Error: no secret with name or id: no such secret', file=sys.stderr)
        sys.exit(125)
    print(json.dumps([{{'Spec': {{'Name': argv[-1], 'Labels': labels}}}}]))
    sys.exit(0)
if tool == 'podman' and argv[:2] == ['secret', 'create']:
    labels, rest, i = {{}}, argv[2:], 0
    while i < len(rest):
        if rest[i] == '--label':
            key, _, value = rest[i + 1].partition('=')
            labels[key] = value
            i += 2
        elif rest[i].startswith('--'):
            i += 1
        else:
            break
    state['secrets'][rest[i]] = labels
    with open(os.environ['SHIM_STATE'], 'w', encoding='utf-8') as handle:
        json.dump(state, handle)
    sys.exit(0 if data else 1)
sys.exit(0)
'''

RECORDER_SH = '''#!/bin/bash
# Recorder standing in for a package script in tests/app-settings.py.
{
  printf 'SCRIPT=%s\\n' "$0"
  printf 'CHANGES=%s\\n' "${WOOW_SETTINGS_CHANGES-}"
  if (($#)); then printf 'ARG=%s\\n' "$@"; fi
  printf 'END\\n'
} >>"$RECORD_FILE"
exit "${RECORDER_EXIT:-0}"
'''

RECORDER_PY = '''import os, sys
with open(os.environ['RECORD_FILE'], 'a', encoding='utf-8') as out:
    out.write('SCRIPT=%s\\nCHANGES=%s\\n' % (sys.argv[0], os.environ.get('WOOW_SETTINGS_CHANGES', '')))
    out.write(''.join('ARG=%s\\n' % arg for arg in sys.argv[1:]) + 'END\\n')
sys.exit(int(os.environ.get('RECORDER_EXIT', '0')))
'''


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_engine():
    spec = importlib.util.spec_from_file_location('woow_app_settings_under_test', ENGINE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def records(path):
    """[{'script', 'changes', 'args'}] written by the recorders."""
    out, current = [], None
    if not Path(path).exists():
        return out
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        key, _, value = line.partition('=')
        if key == 'SCRIPT':
            current = {'script': value, 'changes': '', 'args': []}
        elif key == 'CHANGES':
            current['changes'] = value
        elif key == 'ARG':
            current['args'].append(value)
        elif line == 'END':
            out.append(current)
    return out


class Sandbox:
    """A throwaway HOME with the example env files, fake tools on PATH and an optional copy of the package."""

    def __init__(self, test, *, installed=True, fake_package=False):
        self.root = Path(tempfile.mkdtemp(prefix='app-settings-test.'))
        test.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home = self.root / 'home'
        self.bin = self.root / 'bin'
        self.log = self.root / 'shim.log'
        self.state = self.root / 'shim-state.json'
        self.record = self.root / 'record.txt'
        self.bin.mkdir(parents=True)
        for tool in ('systemctl', 'systemd-run', 'podman'):
            path = self.bin / tool
            path.write_text(SHIM.format(python=sys.executable, tool=tool), encoding='utf-8')
            path.chmod(0o755)
        self.write_state(active=list(RUNNING_UNITS), loaded=list(RUNNING_UNITS), secrets={})
        for rel, example in ENV_FILES.items():
            target = self.home / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / example, target)
            target.chmod(0o600)
        manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
        if installed:
            quadlet = self.home / '.local/state/woow-quadlet' / manifest.get('quadlet_app', manifest['app'])
            quadlet.mkdir(parents=True)
            (quadlet / 'manifest').write_text('installed by the test\n', encoding='utf-8')
        self.package = REPO
        if fake_package:
            self.package = self.root / 'package'
            self.copy_package(manifest)

    def write_state(self, **state):
        self.state.write_text(json.dumps(state), encoding='utf-8')

    def copy_package(self, manifest):
        """The engine, stub, manifest and documents of the package; every script the manifest runs is a recorder."""
        for rel in ('scripts/settings.py', 'scripts/lib/woow_app_settings.py', 'config/settings.json'):
            (self.package / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, self.package / rel)
        for rel in list(manifest.get('docs', {}).values()) + [v for s in manifest.get('version', [])
                                                                for k, v in s.items() if k != 'git']:
            if not rel.startswith('https://') and (REPO / rel).is_file():
                (self.package / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / rel, self.package / rel)
        scripts = [manifest['install']['argv'][0]] if 'install' in manifest else []
        scripts += [action['argv'][0] for action in manifest.get('actions', [])]
        for rel in scripts:
            path = self.package / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(RECORDER_PY if rel.endswith('.py') else RECORDER_SH, encoding='utf-8')
            path.chmod(0o755)

    def env(self, **extra):
        env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin', 'LANG': 'C.UTF-8',
               'SHIM_LOG': str(self.log), 'SHIM_STATE': str(self.state), 'RECORD_FILE': str(self.record),
               'XDG_RUNTIME_DIR': str(self.root / 'run')}
        env.update(extra)
        return env

    def settings(self, *args, stdin=None, **extra):
        """(exit code, the last stdout line as JSON, the whole stdout) of scripts/settings.py."""
        result = subprocess.run([sys.executable, '-I', str(self.package / 'scripts/settings.py'), *args],
                                input=(stdin if stdin is not None else '').encode('utf-8'), capture_output=True,
                                env=self.env(**extra), cwd=str(self.root), timeout=120)
        out = result.stdout.decode('utf-8')
        lines = out.strip().splitlines()
        return result.returncode, (json.loads(lines[-1]) if lines else None), out + result.stderr.decode('utf-8')

    def run_background(self, **extra):
        """What the transient unit runs: <python> -I <engine> run."""
        result = subprocess.run([sys.executable, '-I', str(self.package / 'scripts/lib/woow_app_settings.py'),
                                 'run'], stdin=subprocess.DEVNULL, capture_output=True, env=self.env(**extra),
                                cwd=str(self.root), timeout=300)
        lines = result.stdout.decode('utf-8').strip().splitlines()
        return result.returncode, (json.loads(lines[-1]) if lines else None)

    def calls(self, tool=None):
        if not self.log.exists():
            return []
        entries = [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()]
        return [entry for entry in entries if tool is None or entry['tool'] == tool]

    def env_text(self, rel):
        return (self.home / rel).read_text(encoding='utf-8')

    def everything_written(self):
        """Every byte the commands left behind: shim log, recorder output, state dir, env files."""
        chunks = [self.log, self.record]
        chunks += [p for p in (self.home / '.local/state').rglob('*') if p.is_file()]
        chunks += [self.home / rel for rel in ENV_FILES]
        return '\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in chunks if p.is_file())


def apply_request(values, confirm=()):
    return json.dumps({'set': values, 'confirm': list(confirm)})


def env_value(text, key):
    value = None
    for line in text.splitlines():
        if line.startswith(key + '='):
            value = line[len(key) + 1:]
    return value


class EngineFiles(unittest.TestCase):
    def test_engine_is_the_released_version(self):
        self.assertEqual(sha256(ENGINE), ENGINE_SHA256, 'scripts/lib/woow_app_settings.py is not the released '
                         f'engine {ENGINE_VERSION}: copy it again from Woow_cockpit app-settings/, do not edit it')
        self.assertIn(f"ENGINE_VERSION = '{ENGINE_VERSION}'", ENGINE.read_text(encoding='utf-8'))

    def test_stub_is_unchanged(self):
        self.assertEqual(sha256(STUB), STUB_SHA256, 'scripts/settings.py must be Woow_cockpit settings-stub.py as is')
        self.assertTrue(os.access(STUB, os.X_OK), 'scripts/settings.py must be executable')

    def test_manifest_passes_the_engine_validation(self):
        engine = load_engine()
        data = engine.strict_json(MANIFEST.read_text(encoding='utf-8'))
        manifest = engine.validate_manifest(data)  # raises Refusal('manifest-invalid', ...) on any problem
        self.assertEqual(manifest['app'], APP)
        for name in ('guide', 'changelog'):
            self.assertIn(name, manifest['docs'], f'docs.{name} is missing')
            self.assertTrue((REPO / manifest['docs'][name]).is_file(), manifest['docs'][name])
        self.assertTrue(manifest['docs'].get('homepage', '').startswith('https://github.com/WOOWTECH/'))
        for field in manifest['fields']:
            self.assertTrue(field['description'], f'{field["key"]} has no description')
        for rel in ([manifest['install']['argv'][0]] if manifest['install'] else []) + \
                [action['argv'][0] for action in manifest['actions']]:
            self.assertTrue((REPO / rel).is_file(), f'{rel} (run by the manifest) is missing')


class Commands(unittest.TestCase):
    def test_get_in_a_fresh_home(self):
        box = Sandbox(self, installed=False)
        code, answer, out = box.settings('get')
        self.assertEqual(code, 0, out)
        self.assertTrue(answer['ok'], answer)
        self.assertEqual((answer['schema'], answer['engine'], answer['app']), (2, ENGINE_VERSION, APP))
        self.assertEqual(answer.get('problems', {}), EXAMPLE_PROBLEMS, 'the example env files and the manifest disagree')
        manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
        self.assertEqual([f['key'] for f in answer['fields']], [f['key'] for f in manifest['fields']])
        self.assertEqual(set(answer['values']), {f['key'] for f in manifest['fields']})
        for field in manifest['fields']:
            if field['type'] == 'password':
                self.assertEqual(answer['values'][field['key']], {'set': False}, field['key'])
        self.assertTrue(answer['package_version'], 'no package version found')
        self.assertEqual(set(answer['docs']), {'guide', 'changelog', 'homepage'})
        self.assertEqual(answer['apply']['state'], 'idle')
        for name in ('guide', 'changelog'):
            code, doc, out = box.settings('doc', name)
            self.assertEqual(code, 0, out)
            self.assertTrue(doc['ok'] and doc['markdown'].strip(), name)
        # get never touches systemd-run, never creates or reads a secret value
        self.assertEqual(box.calls('systemd-run'), [])
        self.assertFalse([c for c in box.calls('podman') if c['argv'][:2] == ['secret', 'create']])

    def test_get_without_an_install(self):
        box = Sandbox(self, installed=False)
        for rel in ENV_FILES:
            (box.home / rel).unlink()
        code, answer, out = box.settings('get')
        self.assertEqual((code, answer['ok'], answer['code']), (1, False, 'not-installed'), out)

    def _apply(self, box, case):
        values, expected, confirm = case
        code, answer, out = box.settings('apply', stdin=apply_request(values, confirm))
        self.assertEqual(code, 0, out)
        self.assertTrue(answer['ok'] and answer['started'], answer)
        self.assertEqual(sorted(answer['changes']), sorted(values))
        for rel, keys in expected.items():
            text = box.env_text(rel)
            for key, value in keys.items():
                self.assertEqual(env_value(text, key), value, f'{rel}: {key}')
            self.assertEqual(stat.S_IMODE((box.home / rel).stat().st_mode), 0o600, rel)
        runs = box.calls('systemd-run')
        self.assertEqual(len(runs), 1, runs)
        manifest = json.loads((box.package / 'config/settings.json').read_text(encoding='utf-8'))
        argv = runs[0]['argv']
        self.assertEqual(argv[:5], ['--user', '--quiet', '--collect', f'--unit={APP}-settings-apply.service',
                                    f'--property=RuntimeMaxSec={manifest.get("apply_timeout", 1800)}'])
        self.assertTrue(argv[5].startswith(f'--description=Apply {APP} settings ('), argv)
        self.assertEqual(argv[6:], ['--', sys.executable, '-I',
                                    str((box.package / 'scripts/lib/woow_app_settings.py').resolve()), 'run'])
        return answer

    @unittest.skipIf(INSTALL_CASE is None, 'no install field')
    def test_apply_an_install_field(self):
        box = Sandbox(self)
        answer = self._apply(box, INSTALL_CASE)
        self.assertTrue(answer['install'])

    @unittest.skipIf(RUNTIME_CASE is None, 'no runtime field')
    def test_apply_a_runtime_field(self):
        box = Sandbox(self)
        answer = self._apply(box, RUNTIME_CASE)
        self.assertFalse(answer['install'])
        self.assertTrue(answer['restart'])

    @unittest.skipIf(SECRET_CASE is None, 'no podman secret field')
    def test_a_secret_goes_to_podman_on_stdin_only(self):
        key, name = SECRET_CASE
        box = Sandbox(self)
        code, answer, out = box.settings('apply', stdin=apply_request({key: FAKE_SECRET}, self._confirm(key)))
        self.assertEqual(code, 0, out)
        creates = [c for c in box.calls('podman') if c['argv'][:2] == ['secret', 'create']]
        self.assertEqual(len(creates), 1, creates)
        self.assertEqual(creates[0]['argv'][-2:], [name, '-'])
        self.assertIn(f'io.woowtech.app={APP}', creates[0]['argv'])
        self.assertEqual(creates[0]['stdin_len'], len(FAKE_SECRET))
        self.assertNotIn(FAKE_SECRET, out)
        self.assertNotIn(FAKE_SECRET, box.everything_written())
        code, answer, out = box.settings('get')
        self.assertEqual(answer['values'][key], {'set': True}, out)
        # clearing never deletes the secret: it becomes a new placeholder, which get reports as not set
        if self._field(key).get('clearable'):
            code, answer, out = box.settings('apply', stdin=json.dumps({'clear': [key], 'confirm': self._confirm(key)}))
            self.assertEqual(code, 0, out)
            code, answer, out = box.settings('get')
            self.assertEqual(answer['values'][key], {'set': False}, out)

    @unittest.skipIf(INSTALL_CASE is None, 'no install field')
    def test_the_background_run_executes_the_installer(self):
        box = Sandbox(self, fake_package=True)
        self._apply(box, INSTALL_CASE)
        code, answer = box.run_background()
        self.assertEqual((code, answer['state']), (0, 'succeeded'), answer)
        runs = records(box.record)
        self.assertEqual(len(runs), 1, runs)
        self.assertEqual(Path(runs[0]['script']).resolve(), (box.package / INSTALL_ARGV[0]).resolve())
        self.assertEqual(runs[0]['args'], INSTALL_ARGV[1:])
        self.assertEqual(sorted(runs[0]['changes'].split(',')), sorted(INSTALL_CASE[0]))
        code, answer, out = box.settings('get')
        self.assertEqual(answer['apply']['state'], 'succeeded', out)

    @unittest.skipIf(RUNTIME_CASE is None, 'no runtime field')
    def test_the_background_run_restarts_only_running_declared_units(self):
        box = Sandbox(self, fake_package=True)
        answer = self._apply(box, RUNTIME_CASE)
        code, result = box.run_background()
        self.assertEqual((code, result['state']), (0, 'succeeded'), result)
        restarts = [c['argv'] for c in box.calls('systemctl') if 'try-restart' in c['argv']]
        expected = [u for u in answer['restart'] if u in RUNNING_UNITS]
        self.assertEqual(restarts, [['--user', 'try-restart', *expected]] if expected else [])
        self.assertFalse([c for c in box.calls('systemctl') if {'start', 'restart'} & set(c['argv'])],
                         'the engine must never start or restart, only try-restart')

    def _field(self, key):
        return next(f for f in json.loads(MANIFEST.read_text(encoding='utf-8'))['fields'] if f['key'] == key)

    def _confirm(self, key):
        return [key] if 'confirm_change' in self._field(key) else []


# ---- woow-tailscale specifics -----------------------------------------------------------------------------------------
WRAPPER = REPO / 'scripts/settings-install.sh'


class IdentityGuard(unittest.TestCase):
    """scripts/settings-install.sh: --allow-identity-change exactly when a confirmed identity field changed."""

    def copy_wrapper(self, target):
        # A throwaway HOME alone does not isolate the wrapper's host-wide probes.
        # Redirect only the copied script, as in tests/ubuntu-native.py.
        script = WRAPPER.read_text(encoding='utf-8')
        for probe in ('/usr/sbin/tailscaled', '/run/tailscale/tailscaled.sock'):
            self.assertEqual(script.count(probe), 1)
            script = script.replace(probe, '"$HOME/fixture-host' + probe + '"')
        target.write_text(script, encoding='utf-8')
        target.chmod(0o755)

    def test_native_tailscale_blocks_the_installer(self):
        for probe in ('binary', 'socket'):
            with self.subTest(probe=probe), socket.socket(socket.AF_UNIX) as sock:
                box = Sandbox(self, fake_package=True)
                self.copy_wrapper(box.package / 'scripts/settings-install.sh')
                (box.package / 'scripts/install.sh').write_text(RECORDER_SH, encoding='utf-8')
                fixture = box.home / 'fixture-host'
                if probe == 'binary':
                    native = fixture / 'usr/sbin/tailscaled'
                    native.parent.mkdir(parents=True)
                    native.touch(mode=0o755)
                else:
                    endpoint = fixture / 'run/tailscale/tailscaled.sock'
                    endpoint.parent.mkdir(parents=True)
                    # Keep the Unix socket address short even under a deep CI TMPDIR.
                    previous = Path.cwd()
                    try:
                        os.chdir(endpoint.parent)
                        sock.bind(endpoint.name)
                    finally:
                        os.chdir(previous)
                proc = subprocess.run(['bash', str(box.package / 'scripts/settings-install.sh')],
                                      env=box.env(WOOW_SETTINGS_CHANGES='hostname'), capture_output=True, timeout=10)
                self.assertEqual(proc.returncode, 1)
                self.assertIn(b'Quadlet settings cannot be applied to native Tailscale', proc.stderr)
                self.assertFalse(box.record.exists())

    def wrapper_args(self, changes):
        root = Path(tempfile.mkdtemp(prefix='settings-install-test.'))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / 'scripts').mkdir()
        self.copy_wrapper(root / 'scripts/settings-install.sh')
        (root / 'scripts/install.sh').write_text(RECORDER_SH, encoding='utf-8')
        record = root / 'record.txt'
        env = {'PATH': '/usr/bin:/bin', 'RECORD_FILE': str(record), 'HOME': str(root)}
        if changes is not None:
            env['WOOW_SETTINGS_CHANGES'] = changes
        result = subprocess.run(['bash', str(root / 'scripts/settings-install.sh')], env=env, capture_output=True,
                                timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        runs = records(record)
        self.assertEqual(len(runs), 1, runs)
        self.assertEqual(Path(runs[0]['script']).resolve(), (root / 'scripts/install.sh').resolve())
        return runs[0]['args']

    def test_identity_fields_pass_the_flag(self):
        for changes in ('hostname', 'login_server', 'tags,hostname', 'login_server,hostname,accept_dns'):
            self.assertEqual(self.wrapper_args(changes), ['--allow-identity-change'], changes)

    def test_other_changes_never_pass_the_flag(self):
        for changes in (None, '', 'tags', 'accept_dns,log_level', 'hostnames', 'my_hostname', 'login_server2'):
            self.assertEqual(self.wrapper_args(changes), [], changes)

    def test_identity_fields_need_a_confirmation(self):
        manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
        fields = {f['key']: f for f in manifest['fields']}
        for key in ('login_server', 'hostname'):
            self.assertIn('confirm_change', fields[key], key)
            self.assertEqual(fields[key]['apply'], 'install', key)
        self.assertEqual(manifest['install']['argv'], ['scripts/settings-install.sh'])
        # only identity fields go through the installer, so the flag can never ride along with anything else
        self.assertEqual(sorted(k for k, f in fields.items() if f['apply'] == 'install'), ['hostname', 'login_server'])
        box = Sandbox(self)
        before = box.env_text(NODE_ENV)
        for values in ({'hostname': 'office-1'}, {'login_server': 'https://headscale.example.com'}):
            code, answer, out = box.settings('apply', stdin=apply_request(values))
            self.assertEqual((code, answer['code']), (1, 'confirm-required'), out)
        self.assertEqual(box.env_text(NODE_ENV), before, 'a refused apply must not touch the env file')
        self.assertEqual(box.calls('systemd-run'), [])

    def test_a_confirmed_login_server_change_reaches_install_with_the_flag(self):
        box = Sandbox(self, fake_package=True)
        self.copy_wrapper(box.package / 'scripts/settings-install.sh')   # the real wrapper, a recorder install.sh
        (box.package / 'scripts/install.sh').write_text(RECORDER_SH, encoding='utf-8')
        values = {'login_server': 'https://headscale.example.com'}
        code, answer, out = box.settings('apply', stdin=apply_request(values, ['login_server']))
        self.assertEqual((code, answer['install'], answer['restart']), (0, True, []), out)
        self.assertEqual(env_value(box.env_text(NODE_ENV), 'TS_LOGIN_SERVER'), 'https://headscale.example.com')
        code, result = box.run_background()
        self.assertEqual((code, result['state']), (0, 'succeeded'), result)
        runs = records(box.record)
        self.assertEqual([(r['changes'], r['args']) for r in runs], [('login_server', ['--allow-identity-change'])])
        self.assertFalse([c for c in box.calls('systemctl') if 'try-restart' in c['argv']],
                         'install.sh restarts the node itself; nothing else to restart')


class Fields(unittest.TestCase):
    def test_every_field_reaches_the_node(self):
        """Each env key the page writes is one the entrypoint reads (TS_NO_LOGS_NO_SUPPORT: tailscaled itself)."""
        manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
        entrypoint = (REPO / 'entrypoint.sh').read_text(encoding='utf-8')
        example = (REPO / ENV_FILES[NODE_ENV]).read_text(encoding='utf-8')
        for field in manifest['fields']:
            key = field['env']
            if key != 'TS_NO_LOGS_NO_SUPPORT':
                self.assertIn('${' + key + ':-', entrypoint, f'entrypoint.sh does not read {key}')
            self.assertIsNotNone(env_value(example, key), f'{ENV_FILES[NODE_ENV]} has no {key}=')
        self.assertEqual(manifest['env_file'], NODE_ENV)

    def test_values_the_installer_or_tailscale_refuse_are_refused(self):
        box = Sandbox(self)
        refused = [({'hostname': 'woow-node'}, 'pattern'), ({'hostname': 'bad_name'}, 'pattern'),
                   ({'hostname': ''}, 'required'), ({'login_server': 'headscale.example.com'}, 'url-invalid'),
                   ({'login_server': 'ftp://headscale.example.com'}, 'url-invalid'),
                   ({'tags': 'server'}, 'pattern'), ({'tags': 'tag:a, tag:b'}, 'unsafe-chars'),
                   ({'advertise_routes': '192.168.2.0'}, 'pattern'), ({'advertise_routes': 'local_subnets'}, 'pattern'),
                   ({'advertise_routes': '10.0.0.0/33'}, 'pattern'), ({'exit_node': 'auto:best'}, 'pattern'),
                   ({'log_level': 'verbose'}, 'not-an-option'), ({'accept_dns': 'yes'}, 'type')]
        for values, code_expected in refused:
            confirm = [k for k in values if k in ('hostname', 'login_server')]
            code, answer, out = box.settings('apply', stdin=apply_request(values, confirm))
            self.assertEqual((code, answer['code']), (1, code_expected), (values, out))
        self.assertEqual(box.calls('systemd-run'), [])
        accepted = {'advertise_routes': '192.168.2.0/24,fd7a:115c:a1e0::/48', 'exit_node': '100.64.0.1',
                    'advertise_exit_node': True}
        code, answer, out = box.settings('apply', stdin=apply_request(accepted))
        self.assertEqual(code, 0, out)
        text = box.env_text(NODE_ENV)
        self.assertEqual(env_value(text, 'TS_ADVERTISE_ROUTES'), '192.168.2.0/24,fd7a:115c:a1e0::/48')
        self.assertEqual(env_value(text, 'TS_EXIT_NODE'), '100.64.0.1')
        self.assertEqual(env_value(text, 'TS_ADVERTISE_EXIT_NODE'), 'true')

    def test_the_example_keeps_its_comments_and_order(self):
        box = Sandbox(self)
        code, answer, out = box.settings('apply', stdin=apply_request({'accept_routes': False}))
        self.assertEqual(code, 0, out)
        before = (REPO / ENV_FILES[NODE_ENV]).read_text(encoding='utf-8').splitlines()
        after = box.env_text(NODE_ENV).splitlines()
        self.assertEqual(len(before), len(after))
        self.assertEqual([i for i, (a, b) in enumerate(zip(before, after)) if a != b],
                         [before.index('TS_ACCEPT_ROUTES=true')])

    def test_install_records_the_checkout_for_cockpit(self):
        common = (REPO / 'scripts/common.sh').read_text(encoding='utf-8')
        install = (REPO / 'scripts/install.sh').read_text(encoding='utf-8')
        self.assertIn(f'TS_PACKAGE_DIR_FILE=$HOME/.config/{APP}/package-dir', common)
        self.assertIn('printf \'%s\\n\' "$REPO" >"$TS_PACKAGE_DIR_FILE.tmp"', install)
        self.assertIn('umask 077', install)
        # before a first run stops for review, and never in --dry-run
        self.assertLess(install.index('$TS_PACKAGE_DIR_FILE.tmp'), install.index('created the settings files'))


class AuthKey(unittest.TestCase):
    """TS_AUTHKEY: stored in the 0600 node env file (the entrypoint reads the variable), never shown or logged."""

    def test_the_key_is_stored_and_never_shown(self):
        box = Sandbox(self)
        code, answer, out = box.settings('apply', stdin=apply_request({'auth_key': FAKE_SECRET}))
        self.assertEqual((code, answer['restart']), (0, ['woow-tailscale.service']), out)
        self.assertEqual(env_value(box.env_text(NODE_ENV), 'TS_AUTHKEY'), FAKE_SECRET)
        self.assertEqual(stat.S_IMODE((box.home / NODE_ENV).stat().st_mode), 0o600)
        self.assertNotIn(FAKE_SECRET, out)
        written = box.everything_written().replace(box.env_text(NODE_ENV), '')
        self.assertNotIn(FAKE_SECRET, written)
        code, answer, out = box.settings('get')
        self.assertEqual(answer['values']['auth_key'], {'set': True})
        self.assertNotIn(FAKE_SECRET, out)
        # a blank value keeps it; clear removes the line, as the README asks once the node is enrolled
        code, answer, out = box.settings('apply', stdin=apply_request({'auth_key': ''}))
        self.assertEqual((code, answer['code']), (1, 'no-change'), out)
        code, answer, out = box.settings('apply', stdin=json.dumps({'clear': ['auth_key']}))
        self.assertEqual(code, 0, out)
        self.assertIsNone(env_value(box.env_text(NODE_ENV), 'TS_AUTHKEY'))
        code, answer, out = box.settings('get')
        self.assertEqual(answer['values']['auth_key'], {'set': False})


if __name__ == '__main__':
    unittest.main(verbosity=2)
