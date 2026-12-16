#!/usr/bin/python3 -I
"""scripts/settings.py: the app settings contract (protocol v2) of this Podman package.

The Cockpit page (Tools > Applications > <app> > Settings) runs it as the app's owner through its service helper:

    /usr/bin/python3 -I <package>/scripts/settings.py get | apply | action <id> | doc guide|changelog

Tailscale has two installation targets. The common engine has no pre-save hook in
settings.json. Keep it unchanged and check this package's target at its CLI boundary.
"""
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import sys

ENGINE = Path(__file__).resolve().parent / 'lib' / 'woow_app_settings.py'


def main():
    if not ENGINE.is_file():
        message = '{"ok": false, "code": "engine-missing", "error": "套件缺少 scripts/lib/woow_app_settings.py。"}\n'
        sys.stdout.buffer.write(message.encode('utf-8'))
        sys.stdout.buffer.flush()
        return 1
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location('woow_app_settings', ENGINE)
    settings = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(settings)

    args = sys.argv[1:]

    class TailscaleContext(settings.Context):
        first = False

        def call(self, argv, **kwargs):
            # Bind permission to complete setup to this job only. Losing an
            # installed unit after apply must never start a new installation.
            if self.first and argv[0] == 'systemd-run':
                argv = [*argv, '--first-setup']
            return super().call(argv, **kwargs)

        def first_setup(self, node):
            # install.sh explicitly records this checkout before asking for a real
            # hostname. Uninstall can leave both env files and the pointer behind.
            directory = node.path.parent
            pointer = settings.read_regular(directory / 'package-dir', settings.MAX_SMALL_FILE, 'package-dir')
            if (not pointer or pointer[0] != os.fsencode(self.package) + b'\n' or pointer[1].st_uid != os.getuid()
                    or os.path.lexists(self.quadlet_dir() / 'node-env.sha256')
                    or not settings.EnvFile.load(directory / 'woow-tailscale.env', 'woow-tailscale.env').exists):
                return False
            if args == ['run', '--first-setup']:
                job = settings.read_json_file(self.state_file(settings.REQUEST_FILE)) or {}
                return (job.get('kind') == 'settings' and job.get('install') and not job.get('again')
                        and 'hostname' in job.get('changes', []) and node.get('TS_HOSTNAME') not in (None, '', 'woow-node'))
            if node.get('TS_HOSTNAME') != 'woow-node':
                return False
            if args == ['apply']:
                # cmd_apply already validated the input. Require an actual hostname
                # edit; its format and confirmation still belong to the engine.
                return 'hostname' in settings.strict_json(self.stdin.getvalue().decode()).get('set', {})
            return args == ['get']

        def env_files(self):
            files = super().env_files()  # Preserve the engine's not-installed answer.
            if (os.access('/usr/sbin/tailscaled', os.X_OK)
                    or Path('/run/tailscale/tailscaled.sock').is_socket()
                    or Path('/etc/default/tailscaled').exists()):
                raise settings.Refusal('native-tailscale', '偵測到原生 Tailscale。此設定頁只能管理本帳號的 Quadlet。')
            unit = self.home / '.config/containers/systemd/woow-tailscale.container'
            manifest = settings.read_regular(self.quadlet_dir() / 'manifest', settings.MAX_SMALL_FILE, 'manifest')
            source = settings.read_regular(unit, settings.MAX_SMALL_FILE, 'woow-tailscale.container')
            if manifest and source and source[0]:
                expected = hashlib.sha256(source[0]).hexdigest().encode() + b'  ' + os.fsencode(unit)
                if expected in manifest[0].splitlines() and source[1].st_uid == manifest[1].st_uid == os.getuid():
                    if args == ['run', '--first-setup']:
                        raise settings.Refusal('target-changed', '首設等候期間已出現其他 Quadlet，請重新檢查。')
                    if self.unit_property('woow-tailscale.service', 'LoadState') != 'loaded':
                        raise settings.Refusal('not-installed', '無法確認此帳號已載入 Tailscale Quadlet。')
                    self.first = False
                    return files
            if not manifest and not source and self.first_setup(files[self.manifest()['env_file']]):
                self.first = True
                return files
            raise settings.Refusal('not-installed', '找不到完整的 Tailscale Quadlet 安裝。初次設定請先執行安裝命令，再確認新的節點名稱。')

        def check_job(self):
            # The engine treats a queued job whose unit ended as interrupted.
            # Record a target refusal as failed, with no installer or restart.
            request = settings.read_json_file(self.state_file(settings.REQUEST_FILE))
            status_path = self.state_file(settings.STATUS_FILE)
            status = settings.read_json_file(status_path) or {}
            if not request or status.get('state') != 'queued' or request.get('id') != status.get('id'):
                return None  # let the engine report no-request
            try:
                self.env_files()
            except settings.Refusal as error:
                status.update(state='failed', code=error.code, error=str(error), finished_at=settings.now())
                settings.write_json_file(status_path, status)
                return settings.emit(self.stdout, {'ok': False, 'id': status['id'], 'state': 'failed',
                                                    'code': error.code, 'error': str(error)}, 1)
            os.environ['WOOW_SETTINGS_FIRST_SETUP'] = '1' if self.first else '0'
            return None

    try:
        ctx = TailscaleContext.from_environment()
        ctx.engine = Path(__file__).resolve()  # systemd-run must re-enter the target guard
        if args in (['run'], ['run', '--first-setup']):
            result = ctx.check_job()
            return result if result is not None else settings.main(['run'], ctx)
        if len(args) == 2 and args[0] == 'action':
            ctx.env_files()
        if args == ['apply'] and not sys.stdin.isatty():
            ctx.stdin = io.BytesIO(ctx.stdin.read(settings.MAX_INPUT + 1))
    except settings.Refusal as error:
        return settings.emit(sys.stdout.buffer, {'ok': False, 'code': error.code, 'error': str(error)}, 1)
    except OSError:
        return settings.emit(sys.stdout.buffer, {'ok': False, 'code': 'failed', 'error': '無法核對設定目標。'}, 1)
    return settings.main(args, ctx)


if __name__ == '__main__':
    sys.exit(main())
