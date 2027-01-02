"""Actual HTTP macro job with isolated probe and externally observed fake HID."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.error import URLError
from tests.test_pilot_service_pilot import Service, ROOT


class SimulatedService(Service):
    def __init__(self, data, probe_port, observer):
        super().__init__(data)
        self.probe_port = probe_port
        self.observer = observer

    def start(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('PRKEY_', 'PILOT_'))}
        env.update(PRKEY_DATA=str(self.data), PRKEY_HOST='127.0.0.1', PRKEY_PORT=str(self.port),
                   PILOT_PROBE_PORT=str(self.probe_port), PILOT_HID_OBSERVER=str(self.observer))
        self.process = subprocess.Popen([sys.executable, str(ROOT / 'tests/pilot_simulated_service.py')],
                                        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(100):
            if self.process.poll() is not None:
                raise RuntimeError('simulated service exited: '+self.process.stderr.read().decode())
            try:
                self.request('/api/v1/remote-config')
                return
            except URLError:
                time.sleep(.05)
        raise RuntimeError('simulated service did not become ready')


class ConditionalPilot(unittest.TestCase):
    def test_saved_conditional_job_executes_only_when_probe_is_reachable(self):
        with tempfile.TemporaryDirectory(prefix='pilot-conditional-') as tmp:
            root = Path(tmp)
            data = root / 'data'
            data.mkdir()
            (data / 'setup.json').write_text(json.dumps({'console': '02:00:00:00:00:01', 'ip': '', 'delay': 20}))
            observer_path = root / 'hid.sock'
            observer = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            observer.bind(str(observer_path))
            observer.settimeout(.1)
            self.addCleanup(observer.close)
            probe = socket.socket()
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
            probe.listen(8)
            self.addCleanup(probe.close)
            service = SimulatedService(data, port, observer_path)
            self.addCleanup(service.stop)
            service.start()
            service.request('/api/v1/macros/branch', {'steps': [{'action': 'tap', 'key': 'up', 'wait': 0}]})
            service.request('/api/v1/macros/conditional', {'steps': [{
                'action': 'choose_check', 'check_ip': '10.254.254.254', 'check_port': str(port),
                'if_reachable': 'branch', 'if_unreachable': '', 'wait': 0}]})
            remote = service.request('/api/v1/remote-config')
            settings = remote['config']
            settings['macro_buttons'] = [{'macro': 'conditional', 'icon': 'bolt'}]
            service.request('/api/v1/remote-config', {**settings, '_revision': remote['revision']})
            def run():
                job = service.request('/api/v1/macros/conditional/run', {})['job_id']
                for _ in range(100):
                    result = service.request('/api/v1/jobs/' + job)
                    if result['state'] in ('done', 'failed', 'stopped'):
                        self.assertEqual(result['state'], 'done', result)
                        break
                    time.sleep(.05)
                else:
                    self.fail('macro did not finish')
                reports = []
                while True:
                    try:
                        reports.append(observer.recv(32))
                    except socket.timeout:
                        break
                for report in reports:
                    self.assertEqual(len(report), 9, 'malformed HID datagram')
                    self.assertEqual(report[:3], b'\xa1\x00\x00', 'unexpected HID header or modifier')
                return reports
            release = b'\xa1' + bytes(8)
            press_up = b'\xa1\x00\x00\x52' + bytes(5)
            expected_press = [press_up, release, release, release, release]
            self.assertEqual(run(), expected_press, 'reachable branch must send only Up and releases')
            probe.close()
            # Hold the same port bound but not listening: connection is refused,
            # and no unrelated process can take over the endpoint.
            closed_probe = socket.socket()
            closed_probe.bind(('127.0.0.1', port))
            self.addCleanup(closed_probe.close)
            self.assertEqual(run(), [release], 'unreachable branch must only send a release')
            service.stop()
            service.start()
            self.assertEqual(service.request('/api/v1/remote-config')['config']['macro_buttons'][0]['macro'], 'conditional')
            self.assertEqual(run(), [release], 'saved conditional must survive restart')
            closed_probe.listen(8)
            self.assertEqual(run(), expected_press, 'reachable branch must still work after restart')
