import http.client
import json
import os
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import keyboard_service


class RecordingSeparatorTest(unittest.TestCase):
    def test_separator_is_sent_but_not_recorded_and_other_clients_remain_recordable(self):
        with patch.dict(os.environ, {'PRKEY_TOKEN': ''}), \
             patch.object(keyboard_service.setup_ui, 'read', return_value={'console': 'mock'}), \
             patch.object(keyboard_service.macros, 'active', return_value=False), \
             patch.object(keyboard_service.PAIR, 'active', return_value=False), \
             patch.object(keyboard_service.controller_scan, 'active', return_value=False), \
             patch.object(keyboard_service, '_send_keys') as send_keys, \
             patch.object(keyboard_service.ha_bridge, 'set_activity'):
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def post(path, body):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
                connection.request('POST', path, json.dumps(body), {'Content-Type': 'application/json'})
                response = connection.getresponse()
                result = response.status, json.loads(response.read())
                connection.close()
                return result

            try:
                for send_to_console in (False, True):
                    send_keys.reset_mock()
                    post('/api/v1/recording', {'action': 'start', 'send_keys': send_to_console})
                    self.assertEqual(post('/api/v1/keys', {'keys': ['enter']})[0], 200)
                    self.assertEqual(post('/api/v1/keys', {'keys': ['f24'], 'reliability_separator': True})[0], 200)
                    self.assertEqual(post('/api/v1/keys', {'keys': ['enter']})[0], 200)
                    # A different client can deliberately record F24 without the marker.
                    self.assertEqual(post('/api/v1/keys', {'keys': ['f24']})[0], 200)
                    self.assertEqual(post('/api/v1/keys', {'keys': ['up'], 'reliability_separator': True})[0], 400)
                    result = post('/api/v1/recording', {'action': 'stop'})[1]
                    self.assertEqual([step['key'] for step in result['steps']], ['enter', 'enter', 'f24'])
                    self.assertEqual(send_keys.call_count, 4 if send_to_console else 0)
            finally:
                keyboard_service.RECORDING = None
                server.shutdown()
                server.server_close()
                thread.join()


if __name__ == '__main__':
    unittest.main()
