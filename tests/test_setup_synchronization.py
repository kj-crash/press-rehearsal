"""Exercise setup/keyboard coordination without a Bluetooth adapter."""
import http.client
import json
import tempfile
import threading
import unittest
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import keyboard_service as service


class SetupSynchronizationTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), service.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.auth = patch.object(service.Handler, '_authorized', return_value=True)
        self.auth.start()
        self.config = patch.object(service.setup_ui, 'read', return_value={'ip': '', 'delay': 20})
        self.config.start()
        self.addCleanup(self.finish)

    def finish(self):
        self.auth.stop()
        self.config.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def post(self, path, payload):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            connection.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json'})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_setup_and_pair_or_scan_start_reject_busy_keyboard(self):
        self.assertTrue(service.LOCK.acquire(blocking=False))
        try:
            for path, body in (('/api/v1/setup', {}), ('/api/v1/setup/check', {}),
                               ('/api/v1/setup/pair', {'action': 'start'}),
                               ('/api/v1/setup/controllers', {'action': 'start'})):
                with self.subTest(path=path):
                    self.assertEqual(self.post(path, body)[0], 409)
        finally:
            service.LOCK.release()

    def test_pair_and_scan_start_serialize_against_inputs(self):
        for kind in ('pair', 'scan'):
            with self.subTest(kind=kind):
                entered, finish = threading.Event(), threading.Event()
                active = {'value': False}
                def start(_):
                    entered.set()
                    self.assertTrue(finish.wait(3))
                    active['value'] = True
                    return {'phase': 'starting'} if kind == 'pair' else {'active': True, 'devices': []}
                target = service.PAIR if kind == 'pair' else service.controller_scan
                path = '/api/v1/setup/pair' if kind == 'pair' else '/api/v1/setup/controllers'
                with patch.object(service.PAIR, 'active', side_effect=lambda: active['value'] if kind == 'pair' else False), \
                     patch.object(service.controller_scan, 'active', side_effect=lambda: active['value'] if kind == 'scan' else False), \
                     patch.object(target, 'request', side_effect=start), \
                     patch.object(service.macros, 'close_tv_keyboard'):
                    result = []
                    worker = threading.Thread(target=lambda: result.append(self.post(path, {'action': 'start'})))
                    worker.start()
                    try:
                        self.assertTrue(entered.wait(3))
                        with self.assertRaisesRegex(RuntimeError, 'busy'):
                            service._begin_direct_action()
                        finish.set()
                        worker.join(3)
                        self.assertFalse(worker.is_alive())
                        self.assertEqual(result[0][0], 200)
                        with self.assertRaisesRegex(RuntimeError, 'scanning or pairing'):
                            service._begin_direct_action()
                        with self.assertRaisesRegex(RuntimeError, 'scanning or pairing'):
                            service._start_custom_job('test', 'example', {}, [])
                        self.assertFalse(service.LOCK.locked())
                    finally:
                        finish.set()
                        worker.join(3)

    def test_setup_save_holds_keyboard_lock_until_write_finishes(self):
        def save(_):
            self.assertTrue(service.LOCK.locked())
            with self.assertRaisesRegex(RuntimeError, 'busy'):
                service._begin_direct_action()
            return {'device_type': 'tv', 'console': '12:34:56:78:9A:BC'}
        with patch.object(service.PAIR, 'active', return_value=False), \
             patch.object(service.controller_scan, 'active', return_value=False), \
             patch.object(service.setup_ui, 'save', side_effect=save), \
             patch.object(service.macros, 'close_tv_keyboard'):
            self.assertEqual(self.post('/api/v1/setup', {})[0], 200)
            self.assertFalse(service.LOCK.locked())

    def test_input_uses_target_selected_after_request_started(self):
        old = {'console': '12:34:56:78:9A:BC'}
        new = {'console': '12:34:56:78:9A:BD'}
        active = {'config': old}
        entered, resume = threading.Event(), threading.Event()
        begin = service._begin_direct_action
        def delayed_begin():
            entered.set()
            if not resume.wait(3):
                raise RuntimeError('test synchronization timed out')
            begin()
        with patch.object(service.setup_ui, 'read', side_effect=lambda: active['config']), \
             patch.object(service.PAIR, 'active', return_value=False), \
             patch.object(service.controller_scan, 'active', return_value=False), \
             patch.object(service, '_begin_direct_action', side_effect=delayed_begin), \
             patch.object(service.macros, 'keyboard', return_value=nullcontext(object())) as keyboard, \
             patch.object(service.macros, 'send'), \
             patch.object(service, '_record_actions', return_value=False):
            result = []
            worker = threading.Thread(target=lambda: result.append(self.post('/api/v1/keys', {'keys': ['up']})))
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                active['config'] = new
                resume.set()
                worker.join(3)
                self.assertFalse(worker.is_alive())
                self.assertEqual(result[0][0], 200)
                keyboard.assert_called_once_with(new['console'])
            finally:
                resume.set()
                worker.join(3)

    def test_macro_reads_active_target_while_keyboard_is_locked(self):
        old = {'console': '12:34:56:78:9A:BC'}
        new = {'console': '12:34:56:78:9A:BD'}
        read_under_lock, finished = [], threading.Event()
        def read():
            read_under_lock.append(service.LOCK.locked())
            return new
        with patch.object(service, '_steps', return_value=[{'action': 'delay', 'wait': 0}]), \
             patch.object(service.setup_ui, 'read', side_effect=read), \
             patch.object(service.PAIR, 'active', return_value=False), \
             patch.object(service.controller_scan, 'active', return_value=False), \
             patch.object(service, '_MacroDeviceChannel', return_value=nullcontext(object())), \
             patch.object(service, '_play_held_steps', return_value=False) as play, \
             patch.object(service, '_finish_named_macro', side_effect=lambda *args, **kwargs: finished.set()):
            job = service._run_macro_job('example', old, options={'wake': False}, refresh_config=True)
            self.assertTrue(finished.wait(3), job)
            self.assertTrue(play.called, job)
            self.assertEqual(play.call_args.kwargs['config'], new)
            self.assertEqual(read_under_lock, [True])

    def test_macro_reads_wait_for_complete_steps_and_options_save(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(service, 'MACROS', Path(directory)), \
             patch.object(service, 'RECOVERY', Path(directory) / 'recovery'):
            old_steps = [{'action': 'tap', 'key': 'up', 'wait': 0}]
            new_steps = [{'action': 'tap', 'key': 'down', 'wait': 0}]
            old_options = {'device': '12:34:56:78:9A:BC'}
            new_options = {'device': '12:34:56:78:9A:BD'}
            service._write_macro_with_options('sample', old_steps, old_options)
            replaced, resume = threading.Event(), threading.Event()
            replace = service._replace_file
            def slow_replace(path, content):
                replace(path, content)
                if path.name == 'sample.json':
                    replaced.set()
                    if not resume.wait(3):
                        raise OSError('test synchronization timed out')
            reads, runs, started = [], [], threading.Event()
            def read_macro():
                connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
                try:
                    connection.request('GET', '/api/v1/macros/sample')
                    response = connection.getresponse()
                    reads.append((response.status, json.loads(response.read())))
                finally:
                    connection.close()
            def start_job(job_id, name, config, steps, hen_loaded, options, **kwargs):
                runs.append((steps, options))
                started.set()
            with patch.object(service, '_replace_file', side_effect=slow_replace), \
                 patch.object(service, '_start_custom_job', side_effect=start_job):
                writer = threading.Thread(target=lambda: service._write_macro_with_options('sample', new_steps, new_options))
                writer.start()
                getter = threading.Thread(target=read_macro)
                runner_result = []
                runner = threading.Thread(target=lambda: runner_result.append(self.post('/api/v1/macros/sample/run', {})))
                try:
                    self.assertTrue(replaced.wait(3))
                    getter.start()
                    runner.start()
                    self.assertFalse(started.wait(.1))
                finally:
                    resume.set()
                    writer.join(3)
                    getter.join(3)
                    runner.join(3)
                self.assertFalse(writer.is_alive() or getter.is_alive() or runner.is_alive())
                self.assertEqual(reads[0][0], 200)
                self.assertEqual(reads[0][1]['steps'], new_steps)
                self.assertEqual(reads[0][1]['options']['device'], new_options['device'])
                self.assertEqual(runner_result[0][0], 202)
                self.assertEqual(runs[0][0], new_steps)
                self.assertEqual(runs[0][1]['device'], new_options['device'])


if __name__ == '__main__':
    unittest.main()
