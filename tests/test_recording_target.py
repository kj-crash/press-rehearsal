"""Recording target survives page reload and mismatched stops are rejected."""
import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import keyboard_service


class RecordingTargetTest(unittest.TestCase):
    def test_recording_lifecycle_cannot_cross_an_inflight_input(self):
        keyboard_service.RECORDING = None
        entered, release = threading.Event(), threading.Event()
        def send(*args, **kwargs):
            entered.set(); release.wait(5)
        with patch.object(keyboard_service.Handler, '_authorized', return_value=True), \
             patch.object(keyboard_service.setup_ui, 'read', return_value={}), \
             patch.object(keyboard_service, '_send_keys', side_effect=send), \
             patch.object(keyboard_service.PAIR, 'active', return_value=False), \
             patch.object(keyboard_service.controller_scan, 'active', return_value=False):
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            def post(path, payload):
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                conn.request('POST', '/api/v1/'+path, json.dumps(payload), {'Content-Type':'application/json'})
                response = conn.getresponse(); result = json.loads(response.read()); conn.close()
                return response.status, result
            try:
                old_result=[]
                old = threading.Thread(target=lambda: old_result.append(post('keys', {'keys':['up']})))
                old.start(); self.assertTrue(entered.wait(3))
                self.assertEqual(post('recording', {'action':'start','send_keys':False,'target':'alpha'})[0], 409)
                release.set(); old.join(5)
                self.assertEqual(old_result[0][1]['sent_to_device'], True)
                self.assertEqual(old_result[0][1]['recorded'], False)
                self.assertEqual(post('recording', {'action':'start','send_keys':False,'target':'alpha'})[0], 200)
                status, captured = post('keys', {'keys':['down']})
                self.assertEqual((status, captured['sent_to_device'], captured['recorded']), (200, False, True))
                result = post('recording', {'action':'stop','target':'alpha'})[1]
                self.assertEqual([step['key'] for step in result['steps']], ['down'])
                entered.clear(); release.clear()
                self.assertEqual(post('recording', {'action':'start','send_keys':True,'target':'alpha'})[0], 200)
                recording = threading.Thread(target=lambda: post('keys', {'keys':['left']}))
                recording.start(); self.assertTrue(entered.wait(3))
                self.assertEqual(post('recording', {'action':'stop','target':'alpha'})[0], 409)
                release.set(); recording.join(5)
                result = post('recording', {'action':'stop','target':'alpha'})[1]
                self.assertEqual([step['key'] for step in result['steps']], ['left'])
            finally:
                release.set(); keyboard_service.RECORDING = None
                server.shutdown(); server.server_close(); thread.join()

    def test_target_round_trip_and_mismatched_stop(self):
        keyboard_service.RECORDING = None
        with patch.object(keyboard_service.Handler, '_authorized', return_value=True):
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def request(method, payload=None):
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
                conn.request(method, '/api/v1/recording', json.dumps(payload) if payload is not None else None,
                             {'Content-Type':'application/json'})
                response = conn.getresponse(); result = json.loads(response.read()); conn.close()
                return response.status, result
            try:
                status, started = request('POST', {'action':'start','send_keys':False,'target':'alpha'})
                self.assertEqual((status, started['target']), (200, 'alpha'))
                self.assertEqual(request('GET')[1]['target'], 'alpha')
                self.assertEqual(request('GET')[1]['id'], started['id'])
                status, _ = request('POST', {'action':'stop','target':'beta'})
                self.assertEqual(status, 409)
                self.assertTrue(request('GET')[1]['recording'])
                status, stopped = request('POST', {'action':'stop','target':'alpha'})
                self.assertEqual((status, stopped['target']), (200, 'alpha'))
                self.assertFalse(request('GET')[1]['recording'])
                replacement = request('POST', {'action':'start','target':'alpha'})[1]
                self.assertNotEqual(replacement['id'], started['id'])
                self.assertEqual(request('POST', {'action':'stop','target':'alpha','id':started['id']})[0], 409)
                self.assertTrue(request('GET')[1]['recording'])
                self.assertEqual(request('POST', {'action':'cancel','id':replacement['id']})[0], 200)
                self.assertEqual(request('POST', {'action':'start'})[1]['target'], '')
                self.assertEqual(request('POST', {'action':'cancel'})[0], 200)
            finally:
                keyboard_service.RECORDING = None
                server.shutdown(); server.server_close(); thread.join()
