"""Check real dispatch paths in a small fixture. No systemd, APT or Podman changes."""
import subprocess
import tempfile
import unittest
from pathlib import Path


class UbuntuDispatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'scripts').mkdir()
        (self.root / 'systemctl').write_text('#!/bin/sh\necho active\n')
        (self.root / 'systemctl').chmod(0o755)
        (self.root / 'os-release').write_text('ID=ubuntu\nVERSION_CODENAME=noble\n')
        for name in ('install','upgrade','ubuntu-native','migrate-legacy','restore','settings-install'):
            source = Path(__file__).resolve().parents[1] / 'scripts' / (name + '.sh')
            script = source.read_text()
            for location in ('/etc/os-release','/usr/sbin/tailscaled','/etc/default/tailscaled',
                             '/run/tailscale/tailscaled.sock'):
                script = script.replace(location, str(self.root / Path(location).name))
            (self.root / 'scripts' / source.name).write_text(script)

    def check_script(self, name, *args, ok=True):
        env = {'HOME': str(self.root), 'PATH': f'{self.root}:/usr/bin:/bin'}
        r = subprocess.run(['bash', 'scripts/' + name + '.sh', *args], env=env,
                           cwd=self.root, text=True, capture_output=True, timeout=8)
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def test_native_plan(self):
        for name in ('install','upgrade'):
            text = self.check_script(name, '--dry-run')
            self.assertIn('Ubuntu noble', text)
            self.assertIn('kernel tailscale0', text)
            self.assertIn('No changes', text)

    def test_default_never_starts_podman(self):
        (self.root / 'scripts/ubuntu-native.sh').write_text('echo "native $# $*"\n')
        for name in ('install', 'upgrade'):
            self.assertEqual(self.check_script(name).strip(), 'native 0')
        self.assertEqual(self.check_script('install','--stage').strip(), 'native 1 --stage')

    def test_no_implicit_fallback(self):
        self.assertIn('Unsupported Ubuntu option',
                      self.check_script('install','--build-only',ok=False))
        self.assertIn('Choose one', self.check_script('install','--stage','--dry-run',ok=False))

    def test_no_second_node(self):
        (self.root / 'tailscaled').write_text('#!/bin/sh\n')
        (self.root / 'tailscaled').chmod(0o755)
        for name, args in (('install',['--podman']),('restore',[]),('migrate-legacy',[])):
            self.assertIn('Native Tailscale detected', self.check_script(name,*args,ok=False))
        self.assertIn('cannot be applied',self.check_script('settings-install',ok=False))

    def test_settings_only_use_legacy_for_existing_unit(self):
        unit = self.root / '.config/containers/systemd/woow-tailscale.container'
        unit.parent.mkdir(parents=True)
        unit.touch()
        (self.root / 'scripts/install.sh').write_text('echo "args=$*"\n')
        self.assertIn('args=--podman',self.check_script('settings-install'))


if __name__ == '__main__':
    unittest.main()
