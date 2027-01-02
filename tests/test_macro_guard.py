"""Exercise saved macro guards via loopback HTTP and an in-memory MQTT packet."""
import http.client
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import ha_bridge
import keyboard_service as service


class MacroGuardTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.multiple(service, DATA=root, MACROS=root / 'macros',
                                           RECOVERY=root / 'macros' / '.recovery', JOBS={}))
        stack.enter_context(patch.dict(os.environ, {'PRKEY_TOKEN': 'test-only', 'NO_PROXY': '127.0.0.1'}))
        config = {'device_type': 'ps5', 'ip': '192.168.1.10', 'console': 'AA:BB:CC:DD:EE:FF'}
        stack.enter_context(patch.object(service.setup_ui, 'read', return_value=config))
        stack.enter_context(patch.object(ha_bridge, 'power_status', return_value='off'))
        stack.enter_context(patch.object(service.setup_ui, 'power', return_value='off'))
        self.probe = stack.enter_context(patch.object(service, '_custom_health_check',
                                                     return_value={'status': 'unreachable'}))
        self.wake = stack.enter_context(patch.object(service.setup_ui, 'wake', return_value={'message': 'Wake request accepted.'}))
        stack.enter_context(patch.object(service, '_wait_console_online', return_value=True))
        self.channel = stack.enter_context(patch.object(service, '_MacroDeviceChannel'))
        self.legacy = stack.enter_context(patch.object(service.macros, 'run', return_value='done'))
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), service.Handler)
        stack.enter_context(patch.object(ha_bridge.prkey, 'port', return_value=self.server.server_port))
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(self.server.server_close)
        stack.callback(self.server.shutdown)

    def request(self, path, data=None, accepted=(200, 202), method=None):
        client = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        try:
            client.request(method or ('GET' if data is None else 'POST'), '/api/v1/' + path,
                           None if data is None else json.dumps(data),
                           {'Authorization': 'Bearer test-only', 'Content-Type': 'application/json'})
            response = client.getresponse()
            body = json.loads(response.read())
            self.assertIn(response.status, accepted, body)
            return body
        finally:
            client.close()

    def save(self, steps=None, **options):
        self.request('macros/example', {
            'steps': steps or [{'action': 'delay', 'wait': 0}],
            'options': {'guard_check': 'builtin:ps5', 'guard_state': 'reachable', **options},
        })

    def run_saved(self, mqtt=False, name='example'):
        previous = set(service.JOBS)
        if mqtt:
            topic = (ha_bridge.COMMAND + '/macro/example').encode()
            body = len(topic).to_bytes(2, 'big') + topic + b'PRESS'
            reader, writer = socket.socketpair()
            with reader, writer:
                writer.sendall(bytes([0x30, len(body)]) + body)
                ha_bridge._read_command(reader)
        else:
            self.request(f'macros/{name}/run', {})
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            for job_id in set(service.JOBS) - previous:
                job = self.request('jobs/' + job_id)
                if job['state'] not in ('queued', 'running'):
                    return job
            time.sleep(.01)
        self.fail('No completed macro job')

    def assert_blocked(self, job):
        self.assertEqual(job['state'], 'failed', job)
        self.assertIn('Safety check', job['error'])
        self.channel.assert_not_called()
        self.wake.assert_not_called()
        self.legacy.assert_not_called()

    def test_api_checks_before_wake_even_with_unknown_override(self):
        self.save(wake=True, guard_ignore=True)
        self.assert_blocked(self.run_saved())

    def test_macro_operations_cannot_overwrite_or_remove_another_guard(self):
        self.save(wake=True)
        self.request('macros/example.meta', {'steps': []}, accepted=(400,))
        self.request('macros/example/duplicate', {'name': 'example.meta'}, accepted=(400,))
        self.request('macros/example.meta', method='DELETE', accepted=(400,))
        self.assertEqual(self.request('macros/example')['options']['guard_check'], 'builtin:ps5')
        self.assert_blocked(self.run_saved())

    def test_invalid_options_rejected_before_mutating_steps(self):
        self.save()
        original = self.request('macros/example')
        for options in (None, [], 'invalid', {'wake': 'false'}):
            for path in ('macros/example', 'macros/import'):
                with self.subTest(path=path, options=options):
                    self.request(path, {'name':'example', 'steps':[], 'options':options}, accepted=(400,))
                    self.assertEqual(self.request('macros/example'), original)
        service._macro_options_path('example').write_text('{')
        self.request('macros/example', {'steps':[]}, accepted=(400,))
        self.assertEqual(service._steps('example'), original['steps'])

    def test_damaged_snapshot_cannot_recreate_unguarded_macro(self):
        self.save(wake=True)
        service._macro_options_path('example').write_text('{')
        self.request('macros/example', method='DELETE')
        version, = self.request('macros/recovery')['versions']
        self.assertTrue(version['options_unavailable'])
        error = self.request('macros/example/restore', {'id':version['id']}, accepted=(400,))
        self.assertIn('safety settings', error['error'])
        self.request('macros/import', {'macro':version}, accepted=(400,))
        self.request('backup/restore', {'format':'prkey-backup', 'macros':[version]}, accepted=(400,))
        self.assertEqual(self.request('macros')['macros'], [])

    def test_mqtt_checks_legacy_tap_before_playback(self):
        self.save(steps=[{'key': 'up', 'count': 1, 'wait': 0}])
        self.assert_blocked(self.run_saved(mqtt=True))

    def test_poll_respects_timeout_shorter_than_interval(self):
        self.save(steps=[{'action': 'poll_check', 'check_ip': '192.168.1.7',
                          'poll_interval': 60, 'timeout': 1, 'wait': 0}], guard_check='')
        self.assertEqual(self.run_saved()['state'], 'failed')
        self.probe.assert_called_once_with({'ip': '192.168.1.7', 'port': None})
        self.channel.assert_called_once_with(service.setup_ui.read(), defer=True)

    def test_builtin_guard_allows_matching_state_and_blocks_unknown(self):
        self.save(guard_state='unreachable')
        self.assertEqual(self.run_saved()['state'], 'done')
        self.channel.reset_mock()
        service.setup_ui.power.return_value = 'unknown'
        self.assert_blocked(self.run_saved())

    def test_blocked_target_checked_without_switching_devices(self):
        target = {'device_type': 'ps5', 'ip': '192.168.1.11', 'console': 'AA:BB:CC:DD:EE:01'}
        self.save(device=target['console'])
        with patch.object(service.setup_ui, 'saved_device_config', return_value=target), \
             patch.object(service.setup_ui, 'select_device') as select:
            self.assert_blocked(self.run_saved())
            service.setup_ui.power.assert_called_once_with(target)
            select.assert_not_called()

    def test_custom_guard_uses_saved_endpoint_and_requires_an_explicit_unknown_override(self):
        options = dict(guard_check='display', guard_ip='192.168.1.7', guard_port='9000',
                       guard_state='unreachable')
        self.save(**options)
        self.assertEqual(self.run_saved()['state'], 'done')
        self.probe.assert_called_once_with({'ip': '192.168.1.7', 'port': 9000})
        self.channel.reset_mock()
        self.probe.return_value = {'status': 'unknown'}
        self.assert_blocked(self.run_saved())
        self.save(**options, guard_ignore=True)
        self.assertEqual(self.run_saved(mqtt=True)['state'], 'done')

    def test_unresolved_legacy_check_never_allows_playback(self):
        self.save()
        service._macro_options_path('example').write_text(json.dumps({
            'guard_check': 'old-id', 'guard_ignore': True,
        }))
        self.assert_blocked(self.run_saved())
        self.probe.assert_not_called()

    def test_nested_choice_respects_child_guard(self):
        self.save()
        self.request('macros/parent', {'steps': [{
            'action': 'choose_check', 'check_ip': '192.168.1.8', 'wait': 0,
            'if_unreachable': 'example', 'if_reachable': '',
        }]})
        job = self.run_saved(name='parent')
        self.assertEqual(job['state'], 'failed', job)
        self.assertIn('Safety check', job['error'])

    def test_boot_flow_checks_before_wake(self):
        self.request('macros/boot', {
            'steps': [{'action': 'delay', 'wait': 0}],
            'options': {'guard_check': 'builtin:ps5', 'guard_state': 'reachable'},
        })
        with patch.object(service.macros, 'BOOT_FILE', service.MACROS / 'boot.json'), \
             patch.object(service.macros, 'run') as play, \
             patch.object(service.macros, 'supported', return_value=False):
            blocked = self.request('power/flow', {}, accepted=(400, 409))
            self.assertIn('Safety check', blocked['error'])
            self.wake.assert_not_called()
            play.assert_not_called()
