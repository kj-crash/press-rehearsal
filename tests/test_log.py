import base64
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import keyboard_service


class ActivityLogTest(unittest.TestCase):
    def test_job_events_are_structured_bounded_and_exclude_exception_data(self):
        job_id = 'test-job'
        with keyboard_service.EVENT_LOCK:
            keyboard_service.EVENT_LOG.clear()
        with patch.object(keyboard_service.macros, 'keyboard', side_effect=ValueError('typed text and token private-secret')), \
             patch.object(keyboard_service, '_macro_options', return_value={}), \
             patch.object(keyboard_service, '_record_macro_result'), \
             patch.object(keyboard_service.ha_bridge, 'set_activity'), \
             patch.object(keyboard_service.ha_bridge, 'set_error') as set_error:
            keyboard_service._start_custom_job(job_id, 'private-name', {'console': 'mock'}, [])
            deadline = time.monotonic() + 3
            while keyboard_service.JOBS[job_id]['state'] != 'failed' and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(keyboard_service.JOBS[job_id]['state'], 'failed')
            with keyboard_service.EVENT_LOCK:
                entries = list(keyboard_service.EVENT_LOG)
            failed = next(entry for entry in entries if entry['level'] == 'error')
            self.assertEqual((failed['phase'], failed['job_id']), ('failed', job_id))
            self.assertTrue(failed['at'])
            self.assertNotIn('private-secret', json.dumps(entries))
            self.assertNotIn('typed text', json.dumps(entries))
            self.assertNotIn('private-name', json.dumps(entries))
            self.assertNotIn('private-secret', str(set_error.call_args))
        with keyboard_service.EVENT_LOCK:
            keyboard_service.EVENT_LOG.clear()
        with patch.object(keyboard_service.ha_bridge, 'set_activity'):
            for _ in range(350):
                keyboard_service._event('Activity', phase='testing')
        with keyboard_service.EVENT_LOCK:
            self.assertEqual(len(keyboard_service.EVENT_LOG), 300)
            keyboard_service.EVENT_LOG.clear()

    def test_remote_actions_leave_no_activity_trace_even_on_failure(self):
        with patch.dict(os.environ, {'PRKEY_TOKEN': 'test-secret'}), \
             patch.object(keyboard_service.setup_ui, 'read', return_value={}), \
             patch.object(keyboard_service.PAIR, 'active', return_value=False), \
             patch.object(keyboard_service.controller_scan, 'active', return_value=False), \
             patch.object(keyboard_service, '_send_keys') as send_keys, \
             patch.object(keyboard_service, '_send_text'), \
             patch.object(keyboard_service, '_send_shortcut'), \
             patch.object(keyboard_service, '_record_actions', return_value=False), \
             patch.object(keyboard_service, '_recording_should_send', return_value=True), \
             patch.object(keyboard_service.setup_ui, 'wake', return_value={}), \
             patch.object(keyboard_service, '_hen_status', return_value='loaded'):
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def request(method, path, body=None):
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
                token = base64.b64encode(b'prkey:test-secret').decode()
                encoded = json.dumps(body).encode() if body is not None else None
                conn.request(method, path, encoded, {'Authorization': 'Basic ' + token})
                response = conn.getresponse()
                response.read()
                conn.close()
                return response.status
            try:
                with keyboard_service.EVENT_LOCK:
                    keyboard_service.EVENT_LOG.clear()
                self.assertEqual(request('POST', '/api/v1/keys', {'keys': ['a']}), 200)
                self.assertEqual(request('POST', '/api/v1/text', {'text': 'privatesecret'}), 200)
                self.assertEqual(request('POST', '/api/v1/shortcut/home', {}), 200)
                self.assertEqual(request('POST', '/api/v1/power/on', {}), 200)
                self.assertEqual(request('GET', '/api/v1/hen'), 200)
                with keyboard_service.EVENT_LOCK:
                    before_separator = list(keyboard_service.EVENT_LOG)
                self.assertEqual(request('POST', '/api/v1/keys', {'keys': ['f24'], 'reliability_separator': True}), 200)
                with keyboard_service.EVENT_LOCK:
                    self.assertEqual(before_separator, list(keyboard_service.EVENT_LOG))
                with patch.object(keyboard_service, '_recording_should_send', return_value=False):
                    self.assertEqual(request('POST', '/api/v1/keys', {'keys': ['c']}), 200)
                send_keys.side_effect = RuntimeError('private-error-secret')
                self.assertEqual(request('POST', '/api/v1/keys', {'keys': ['b']}), 400)
                with keyboard_service.EVENT_LOCK:
                    events = list(keyboard_service.EVENT_LOG)
                self.assertEqual([event['phase'] for event in events], ['waking', 'hen_check'])
                self.assertNotIn('privatesecret', json.dumps(events))
                self.assertNotIn('private-error-secret', json.dumps(events))
                self.assertNotIn('test-secret', json.dumps(events))
                self.assertNotIn('f24', json.dumps(events).lower())
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
                with keyboard_service.EVENT_LOCK:
                    keyboard_service.EVENT_LOG.clear()

    def test_startup_is_logged_after_server_binds(self):
        with patch.object(keyboard_service.threading, 'Thread'), \
             patch.object(keyboard_service, 'ThreadingHTTPServer') as server, \
             patch.object(keyboard_service, '_event') as event:
            keyboard_service.main()
            event.assert_called_once_with('Keyboard service started', phase='startup')
            server.return_value.serve_forever.assert_called_once_with()

    def test_log_clear_requires_auth_and_preserves_new_events(self):
        with patch.dict(os.environ, {'PRKEY_TOKEN': 'test-secret'}):
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def request(method, path, authorized=True):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
                headers = {}
                if authorized:
                    token = base64.b64encode(b'prkey:test-secret').decode()
                    headers['Authorization'] = 'Basic ' + token
                connection.request(method, path, '{}' if method == 'POST' else None, headers)
                response = connection.getresponse()
                status, data = response.status, json.loads(response.read())
                connection.close()
                return status, data

            try:
                with keyboard_service.EVENT_LOCK:
                    keyboard_service.EVENT_LOG.clear()
                    keyboard_service.EVENT_LOG.append({'at': 'now', 'level': 'info', 'message': 'first'})

                self.assertEqual(request('POST', '/api/v1/log/clear', False)[0], 401)
                self.assertEqual([event['message'] for event in request('GET', '/api/v1/log')[1]['events']],
                                 ['first', 'Authentication required (initial challenge)'])
                self.assertEqual(request('POST', '/api/v1/log/clear'), (200, {'cleared': True}))
                self.assertEqual(request('GET', '/api/v1/log')[1]['events'], [])
                with keyboard_service.EVENT_LOCK:
                    keyboard_service.EVENT_LOG.append({'at': 'later', 'level': 'error', 'message': 'second'})
                self.assertEqual(request('GET', '/api/v1/log')[1]['events'][0]['message'], 'second')
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
                with keyboard_service.EVENT_LOCK:
                    keyboard_service.EVENT_LOG.clear()

    def test_opt_in_keypress_trace_skips_text_and_stays_on_until_disabled(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(keyboard_service, 'DATA', Path(directory)), \
             patch.dict(os.environ, {'PRKEY_TOKEN': 'test-secret'}), \
             patch.object(keyboard_service, 'keypress_logging', False), \
             patch.object(keyboard_service.setup_ui, 'read', return_value={'console': 'mock'}), \
             patch.object(keyboard_service.PAIR, 'active', return_value=False), \
             patch.object(keyboard_service.controller_scan, 'active', return_value=False), \
             patch.object(keyboard_service.macros, 'keyboard'), \
             patch.object(keyboard_service.macros, 'send'), \
             patch.object(keyboard_service, '_send_code', return_value=True), \
             patch.object(keyboard_service.ha_bridge, 'set_activity') as activity:
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def request(path, data=None, *, authorized=True, origin=None):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
                headers = {'Authorization': 'Bearer test-secret'} if authorized else {}
                if origin:
                    headers['Origin'] = origin
                try:
                    connection.request('GET' if data is None else 'POST', '/api/v1/' + path,
                                       None if data is None else json.dumps(data), headers)
                    response = connection.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    connection.close()

            def trace():
                log = request('log')[1]
                return log['keypress_logging'], [event['message'] for event in log['events']
                                                 if event['phase'] == 'keypress']

            try:
                self.assertEqual(request('log/keypresses', {'enabled': True}, authorized=False)[0], 401)
                self.assertEqual(request('log/keypresses', {'enabled': True}, origin='http://other.invalid')[0], 403)
                activity.reset_mock()
                self.assertFalse(keyboard_service._load_keypress_logging())
                self.assertEqual(request('keys', {'keys': ['up']})[0], 200)
                self.assertEqual(trace(), (False, []))
                self.assertEqual(request('log/keypresses', {'enabled': True})[0], 200)
                self.assertTrue(keyboard_service._load_keypress_logging())
                self.assertEqual(request('keys', {'keys': ['up']})[0], 200)
                self.assertEqual(request('text', {'text': 'secret'})[0], 200)
                self.assertEqual(request('keys', {'keys': ['f24'], 'reliability_separator': True})[0], 200)
                self.assertEqual(trace(), (True, ['Tap up']))
                with patch.object(keyboard_service.time, 'monotonic', return_value=time.monotonic() + 601):
                    self.assertEqual(trace(), (True, ['Tap up']))
                activity.assert_not_called()
                self.assertEqual(request('log/keypresses', {'enabled': False})[0], 200)
                self.assertFalse(keyboard_service._load_keypress_logging())
                self.assertEqual(trace(), (False, []))
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
                with keyboard_service.EVENT_LOCK:
                    keyboard_service.EVENT_LOG.clear()
                    keyboard_service.KEYPRESS_LOG.clear()


if __name__ == '__main__':
    unittest.main()
