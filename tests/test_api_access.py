import base64
import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import keyboard_service


class ApiAccessTest(unittest.TestCase):
    def test_custom_health_check_requires_auth_and_same_origin(self):
        with patch.dict(os.environ, {'PRKEY_TOKEN': 'login-secret'}), \
             patch.object(keyboard_service, '_custom_health_check', return_value={'status': 'reachable', 'checked_at': 'now'}) as check:
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            token = base64.b64encode(b'prkey:login-secret').decode()
            def request(headers):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
                connection.request('POST', '/api/v1/health/check', json.dumps({'ip':'10.0.0.5','port':9028}), headers)
                response = connection.getresponse(); status = response.status; response.read(); connection.close()
                return status
            try:
                self.assertEqual(request({}), 401)
                self.assertEqual(request({'Authorization':'Basic '+token, 'Origin':'http://other.invalid'}), 403)
                self.assertEqual(request({'Authorization':'Basic '+token}), 200)
                check.assert_called_once_with({'ip':'10.0.0.5','port':9028})
            finally:
                server.shutdown(); server.server_close(); thread.join()

    def test_auth_challenges_are_logged_without_credentials(self):
        with patch.dict(os.environ, {'PRKEY_TOKEN': 'login-secret'}), \
             patch.object(keyboard_service.ha_bridge, 'set_activity'):
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            with keyboard_service.EVENT_LOCK:
                keyboard_service.EVENT_LOG.clear()
            try:
                for headers in ({}, {'Authorization': 'Basic private-credential'}):
                    connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
                    connection.request('GET', '/api/v1/status?secret=private-query', headers=headers)
                    response = connection.getresponse()
                    self.assertEqual(response.status, 401)
                    response.read()
                    connection.close()
                with keyboard_service.EVENT_LOCK:
                    events = list(keyboard_service.EVENT_LOG)
                self.assertEqual([e['message'] for e in events], [
                    'Authentication required (initial challenge)',
                    'Authentication credentials rejected'])
                self.assertNotIn('private-', json.dumps(events))
                self.assertNotIn('login-secret', json.dumps(events))
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_token_lifecycle_and_web_login(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(keyboard_service, 'DATA', Path(directory)), \
             patch.dict(os.environ, {'PRKEY_TOKEN': 'login-secret'}):
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            host = '127.0.0.1:%d' % server.server_port
            basic = 'Basic ' + base64.b64encode(b'prkey:login-secret').decode()

            def request(method, path, auth, data=None, origin=None):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
                headers = {'Authorization': auth}
                if origin:
                    headers['Origin'] = origin
                connection.request(method, path, json.dumps(data) if data is not None else None, headers)
                response = connection.getresponse()
                result = (response.status, json.loads(response.read()))
                connection.close()
                return result

            try:
                path = '/api/v1/api-token'
                origin = 'http://' + host
                self.assertEqual(request('POST', path, basic, {'action': 'generate'}, 'http://other.test')[0], 403)
                status, result = request('POST', path, basic, {'action': 'generate'}, origin)
                self.assertEqual(status, 200)
                token = result['token']
                self.assertEqual((Path(directory) / 'api-token').stat().st_mode & 0o777, 0o600)
                self.assertEqual(request('POST', path, basic, {'action': 'reveal'}, origin)[1]['token'], token)
                self.assertEqual(request('GET', '/api/v1/keycodes', 'Bearer ' + token)[0], 200)
                self.assertEqual(request('POST', path, 'Bearer ' + token, {'action': 'reveal'}, origin)[0], 403)
                replacement = request('POST', path, basic, {'action': 'generate'}, origin)[1]['token']
                self.assertNotEqual(token, replacement)
                self.assertEqual(request('GET', '/api/v1/keycodes', 'Bearer ' + token)[0], 401)
                self.assertEqual(request('GET', '/api/v1/keycodes', 'Bearer ' + replacement)[0], 200)
                self.assertEqual(request('GET', '/api/v1/keycodes', basic)[0], 200)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()


if __name__ == '__main__':
    unittest.main()
