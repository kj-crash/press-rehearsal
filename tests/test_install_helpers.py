import os
import pwd
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'tools/install_helpers.py'


class InstallerTest(unittest.TestCase):
    def test_network_service_requires_environment_file_and_nonblank_token(self):
        unit = SCRIPT.parents[1] / 'press-rehearsal.service.example'
        fields = dict(line.split('=', 1) for line in unit.read_text().splitlines() if '=' in line)
        self.assertTrue(fields['EnvironmentFile'].startswith('/'))
        preflight = shlex.split(fields['ExecStartPre'])
        for token in (None, '', '   ', 'test-only'):
            with self.subTest(token=token):
                env = {} if token is None else {'PRKEY_TOKEN': token}
                result = subprocess.run(preflight, env=env, capture_output=True, text=True)
                if token == 'test-only':
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('PRKEY_TOKEN', result.stderr)

    def test_render_units_and_refuse_overwrite(self):
        account = pwd.getpwuid(os.getuid()).pw_name
        if os.getuid() == 0:
            self.skipTest('requires a non-root test account')
        with tempfile.TemporaryDirectory() as root:
            run = [sys.executable, str(SCRIPT), '--user', account, '--output', root]
            subprocess.run(run, check=True, capture_output=True, text=True)
            directory = Path(root)
            files = sorted(path.name for path in directory.iterdir())
            self.assertEqual(files, ['prkey-pair.socket', 'prkey-pair@.service', 'prkey-wake.socket', 'prkey-wake@.service'])
            for action in ('pair', 'wake'):
                socket = (directory / f'prkey-{action}.socket').read_text()
                self.assertIn('SocketMode=0600', socket)
                self.assertIn('SocketUser=' + account, socket)
                self.assertIn('Accept=yes', socket)
            before = {p.name: p.read_bytes() for p in directory.iterdir()}
            retry = subprocess.run(run, capture_output=True, text=True)
            self.assertNotEqual(retry.returncode, 0)
            self.assertEqual(before, {p.name: p.read_bytes() for p in directory.iterdir()})

    def test_invalid_account_fails(self):
        with tempfile.TemporaryDirectory() as root:
            run = subprocess.run([sys.executable, str(SCRIPT), '--user', 'root', '--output', root], capture_output=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(list(Path(root).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
