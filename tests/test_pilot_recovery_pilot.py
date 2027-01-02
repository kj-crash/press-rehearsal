"""HTTP recovery tests using disposable data and an explicitly injected fault."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from urllib.error import HTTPError, URLError

from tests.test_pilot_service_pilot import Service, ROOT


class FaultService(Service):
    def __init__(self, data, flag, audit):
        super().__init__(data)
        self.flag, self.audit = flag, audit

    def start(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('PRKEY_', 'PILOT_'))}
        env.update(PRKEY_DATA=str(self.data), PRKEY_HOST='127.0.0.1', PRKEY_PORT=str(self.port),
                   PILOT_RESTORE_FAULT_FLAG=str(self.flag), PILOT_RESTORE_AUDIT=str(self.audit))
        self.process = subprocess.Popen([sys.executable, str(ROOT / 'tests/pilot_restore_fault_service.py')],
                                        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(100):
            if self.process.poll() is not None:
                raise RuntimeError('fault service exited: ' + self.process.stderr.read().decode())
            try:
                self.request('/api/v1/remote-config')
                return
            except URLError:
                time.sleep(.05)
        raise RuntimeError('fault service did not become ready')


class RecoveryPilot(unittest.TestCase):
    def test_old_top_level_remote_backup_and_invalid_restore(self):
        with ExitStack() as stack:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix='pilot-old-backup-'))
            service = Service(Path(tmp) / 'data')
            stack.callback(service.stop)
            service.start()
            legacy = {'format': 'prkey-backup', 'macros': [{'name': 'old', 'steps': [
                {'action': 'tap', 'key': 'up', 'wait': 0}]}],
                'remote': {'layout': 'stacked', 'macro_buttons': [{'macro': 'old', 'icon': 'bolt'}]}}
            response = service.request('/api/v1/backup/restore', {'backup': legacy, 'mode': 'replace'})
            self.assertIn('remote', response['applied_settings'])
            self.assertEqual(service.request('/api/v1/macros/old')['steps'], legacy['macros'][0]['steps'])
            saved = service.request('/api/v1/remote-config')['config']
            self.assertEqual(saved['layout'], 'stacked')
            self.assertEqual(saved['macro_buttons'][0]['macro'], 'old')
            before = service.request('/api/v1/backup')
            invalid = copy.deepcopy(legacy)
            invalid['settings'] = {'hen': {'enabled': True, 'port': 99999}}
            with self.assertRaises(HTTPError) as error:
                service.request('/api/v1/backup/restore', {'backup': invalid, 'mode': 'replace'})
            self.assertEqual(error.exception.code, 400)
            service.stop()
            service.start()
            after = service.request('/api/v1/backup')
            before.pop('created_at')
            after.pop('created_at')
            self.assertEqual(after, before)

    def test_injected_mid_restore_write_failure_rolls_back_after_restart(self):
        with ExitStack() as stack:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix='pilot-restore-fault-'))
            root = Path(tmp)
            flag, audit = root / 'armed', root / 'audit'
            service = FaultService(root / 'data', flag, audit)
            stack.callback(service.stop)
            service.start()
            original = [{'action': 'tap', 'key': 'up', 'wait': 0}]
            for name in ('alpha', 'beta'):
                service.request('/api/v1/macros/' + name, {'steps': original})
            original_files = {name: (service.data / 'macros' / (name + '.json')).read_bytes()
                              for name in ('alpha', 'beta')}
            before = service.request('/api/v1/backup')
            replacement = copy.deepcopy(before)
            for macro in replacement['macros']:
                macro['steps'] = [{'action': 'tap', 'key': 'down', 'wait': 0}]
            flag.touch()
            with self.assertRaises(HTTPError) as error:
                service.request('/api/v1/backup/restore', {'backup': replacement, 'mode': 'replace'})
            self.assertEqual(error.exception.code, 400)
            self.assertIn('Previous files were preserved', error.exception.read().decode())
            writes = audit.read_text().splitlines()
            self.assertEqual(writes[0], 'alpha.json')
            self.assertEqual(writes[-1], 'beta.json')
            self.assertFalse(flag.exists())
            for name, content in original_files.items():
                self.assertEqual((service.data / 'macros' / (name + '.json')).read_bytes(), content)
            service.stop()
            service.start()
            after = service.request('/api/v1/backup')
            before.pop('created_at')
            after.pop('created_at')
            self.assertEqual(after, before)
            for name, content in original_files.items():
                self.assertEqual((service.data / 'macros' / (name + '.json')).read_bytes(), content)
