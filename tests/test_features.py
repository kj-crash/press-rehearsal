import json
import http.client
import tempfile
import threading
import unittest
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import ha_bridge
import keyboard_service
import payloads
import remote_config


class FeatureTests(unittest.TestCase):
    def setUp(self):
        keyboard_service.RECORDING = None
        with keyboard_service.EVENT_LOCK:
            keyboard_service.EVENT_LOG.clear()

    def test_backup_rejects_corrupt_metadata_and_recovery_marks_it_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(keyboard_service, 'MACROS', root / 'macros'), \
                 patch.object(keyboard_service, 'RECOVERY', root / 'recovery'), \
                 patch.object(keyboard_service.setup_ui, 'read', return_value={}), \
                 patch.object(payloads, 'list_saved', return_value=[]):
                steps = [{'action':'tap', 'key':'up', 'wait':0}]
                keyboard_service._write_macro('sample', steps)
                backup = keyboard_service._backup_payload()
                self.assertEqual(backup['macros'][0]['options']['timeout'], 90)
                self.assertIn('remote', backup['settings'])
                meta = keyboard_service.MACROS / 'sample.meta.json'
                for bad in ('{', json.dumps({'timeout': None}), json.dumps({'device': 'invalid'})):
                    meta.write_text(bad)
                    with self.subTest(metadata=bad), self.assertRaisesRegex(ValueError, 'Cannot back up macro sample'):
                        keyboard_service._backup_payload()
                keyboard_service._recovery_snapshot('sample', steps)
                snapshot = json.loads(next((root / 'recovery' / 'sample').glob('*.json')).read_text())
                self.assertTrue(snapshot['options_unavailable'])
                self.assertNotIn('options', snapshot)

    def test_remote_config_is_host_persisted_and_backed_up(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(remote_config, 'FILE', Path(directory) / 'remote-config.json'):
            saved = remote_config.save({'shortcuts': ['macro-cinema'], 'layout': 'stacked',
                                       'custom_checks': [{'id': 'lan', 'name': 'Console', 'ip': '10.0.0.5', 'port': '', 'show': True}]})
            self.assertEqual(remote_config.read()['layout'], 'stacked')
            self.assertEqual(remote_config.read()['custom_checks'][0]['ip'], '10.0.0.5')
            self.assertEqual(saved['controller_scale'], 1)

    def test_historical_held_text_round_trips_but_cannot_run_unsafely(self):
        steps = [{'action':'hold', 'key':'shift', 'wait':0},
                 {'action':'text', 'text':'x', 'wait':0}]
        with self.assertRaisesRegex(ValueError, 'Release held keys'):
            keyboard_service._validate_steps(steps)
        name, imported = keyboard_service._validate_import_macro({'name':'old', 'steps':steps})
        self.assertEqual((name, imported), ('old', steps))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(keyboard_service, 'MACROS', root / 'macros'), \
                 patch.object(keyboard_service, 'RECOVERY', root / 'recovery'), \
                 patch.object(keyboard_service.setup_ui, 'read', return_value={}), \
                 patch.object(payloads, 'list_saved', return_value=[]):
                backup = {'format':'prkey-backup', 'version':1,
                          'macros':[{'name':'old', 'steps':steps}]}
                keyboard_service._restore_backup(backup)
                self.assertEqual(keyboard_service._steps('old'), steps)
                name, imported = keyboard_service._validate_import_macro({'name':'copy', 'steps':steps})
                keyboard_service._write_macro_with_options(name, imported, None, allow_held_text=True)
                self.assertEqual(keyboard_service._steps('copy'), steps)
                channel = Mock()
                with self.assertRaisesRegex(ValueError, 'Release held keys'):
                    keyboard_service._play_held_steps(channel, steps, threading.Event())

    def test_recovery_restores_macro_options_after_edit_and_delete(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(keyboard_service, 'MACROS', Path(directory) / 'macros'), \
             patch.object(keyboard_service, 'RECOVERY', Path(directory) / 'recovery'), \
             patch.object(keyboard_service.Handler, '_authorized', return_value=True):
            old_steps = [{'action': 'tap', 'key': 'up', 'wait': 0}]
            old_options = {'wake': True, 'timeout': 120, 'fixed_delay': 12, 'device': '12:34:56:78:9A:BC',
                           'guard_check': 'tv', 'guard_state': 'reachable', 'guard_ignore': False,
                           'guard_ip': '192.168.1.50', 'guard_port': '9000'}
            new_steps = [{'action': 'tap', 'key': 'down', 'wait': 0}]
            new_options = {'wake': False, 'timeout': 50, 'fixed_delay': 1, 'device': ''}
            keyboard_service._write_macro_with_options('sample', old_steps, old_options)
            keyboard_service._write_macro_with_options('sample', new_steps, new_options)
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def request(method, path, data=None):
                    conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
                    conn.request(method, path, None if data is None else json.dumps(data), {'Content-Type': 'application/json'})
                    response = conn.getresponse()
                    result = json.loads(response.read())
                    status = response.status
                    conn.close()
                    return status, result

                _, versions = request('GET', '/api/v1/macros/recovery')
                version = next(item for item in versions['versions'] if item['steps'] == old_steps)
                status, restored = request('POST', '/api/v1/macros/sample/restore', {'id': version['id']})
                self.assertEqual(status, 200)
                self.assertEqual((restored['steps'], restored['options']), (old_steps, old_options))
                self.assertEqual(request('DELETE', '/api/v1/macros/sample')[0], 200)
                _, versions = request('GET', '/api/v1/macros/recovery')
                deleted = next(item for item in versions['versions'] if item['deleted'])
                status, restored = request('POST', '/api/v1/macros/sample/restore', {'id': deleted['id']})
                self.assertEqual(status, 200)
                self.assertEqual((restored['steps'], restored['options']), (old_steps, old_options))

                # Older recovery entries contain only steps; preserve current options.
                legacy = keyboard_service.RECOVERY / 'sample' / 'legacy.json'
                legacy.write_text(json.dumps({'name': 'sample', 'steps': new_steps}))
                status, restored = request('POST', '/api/v1/macros/sample/restore', {'id': 'sample/legacy.json'})
                self.assertEqual(status, 200)
                self.assertEqual((restored['steps'], restored['options']), (new_steps, old_options))
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_macro_target_does_not_change_when_keyboard_busy(self):
        original = {'console': '12:34:56:78:9A:BC'}
        requested = {'device': '12:34:56:78:9A:BD', 'wake': False}
        with patch.object(keyboard_service, '_steps', return_value=[{'action': 'tap', 'key': 'up', 'wait': 0}]), \
             patch.object(keyboard_service.setup_ui, 'select_device') as select:
            self.assertTrue(keyboard_service.LOCK.acquire(blocking=False))
            try:
                with self.assertRaisesRegex(RuntimeError, 'busy'):
                    keyboard_service._run_macro_job('sample', original, options=requested)
                select.assert_not_called()
            finally:
                keyboard_service.LOCK.release()

    def test_macro_target_is_selected_while_keyboard_lock_is_held(self):
        original = {'console': '12:34:56:78:9A:BC'}
        selected = {'console': '12:34:56:78:9A:BD'}
        completed = threading.Event()
        def select(address):
            self.assertEqual(address, selected['console'])
            self.assertFalse(keyboard_service.LOCK.acquire(blocking=False))
            return selected
        def play(channel, steps, stop, *args, **kwargs):
            self.assertEqual(kwargs['config'], selected)
            completed.set()
        with patch.object(keyboard_service, '_steps', return_value=[{'action': 'tap', 'key': 'up', 'wait': 0}]), \
             patch.object(keyboard_service.setup_ui, 'select_device', side_effect=select) as choose, \
             patch.object(keyboard_service, '_MacroDeviceChannel', return_value=nullcontext(Mock())), \
             patch.object(keyboard_service, '_play_held_steps', side_effect=play), \
             patch.object(keyboard_service, '_record_macro_result'):
            job = keyboard_service._run_macro_job('sample', original, options={'device': selected['console']})
            self.assertTrue(completed.wait(2))
            for _ in range(100):
                if keyboard_service.JOBS[job]['state'] in ('done', 'failed'):
                    break
                threading.Event().wait(.01)
            self.assertEqual(keyboard_service.JOBS[job]['state'], 'done')
            choose.assert_called_once()

    def test_text_requires_release_of_held_keys(self):
        held = {'action': 'hold', 'key': 'up', 'wait': 0}
        text = {'action': 'text', 'text': 'hello', 'wait': 0}
        release = {'action': 'release', 'key': 'up', 'wait': 0}
        with self.assertRaisesRegex(ValueError, 'Release held keys before a text action'):
            keyboard_service._validate_steps([held, text])
        self.assertEqual(keyboard_service._validate_steps([held, release, text]), [held, release, text])
        # Existing macros remain readable for editing but stop before unsafe text playback.
        with tempfile.TemporaryDirectory() as directory, patch.object(keyboard_service, 'MACROS', Path(directory)):
            (Path(directory) / 'old.json').write_text(json.dumps([held, text]))
            steps = keyboard_service._steps('old')
            channel = Mock()
            with patch.object(keyboard_service, '_send_text_channel') as send_text, \
                 self.assertRaisesRegex(ValueError, 'Release held keys before a text action'):
                keyboard_service._play_held_steps(channel, steps, threading.Event())
            send_text.assert_not_called()

    def test_backup_and_restore_fail_if_existing_macro_is_unreadable(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(keyboard_service, 'MACROS', Path(directory) / 'macros'), \
             patch.object(keyboard_service, 'RECOVERY', Path(directory) / 'recovery'), \
             patch.object(keyboard_service.Handler, '_authorized', return_value=True):
            keyboard_service.MACROS.mkdir()
            bad = keyboard_service.MACROS / 'broken.json'
            bad.write_text('{ invalid JSON')
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
                conn.request('GET', '/api/v1/backup')
                response = conn.getresponse()
                self.assertEqual(response.status, 500)
                self.assertIn('broken', json.loads(response.read())['error'])
                conn.close()
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
                body = {'backup': {'format': 'prkey-backup', 'version': 1, 'macros': []}, 'mode': 'replace'}
                conn.request('POST', '/api/v1/backup/restore', json.dumps(body), {'Content-Type': 'application/json'})
                response = conn.getresponse()
                self.assertEqual(response.status, 400)
                self.assertIn('broken', json.loads(response.read())['error'])
                conn.close()
                self.assertEqual(bad.read_text(), '{ invalid JSON')
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_recording_keeps_repeated_keys_and_inter_action_waits(self):
        keyboard_service.RECORDING = {"steps": [], "send_keys": True, "started_at": "now", "last_at": None}
        with patch.object(keyboard_service.time, "monotonic", side_effect=[10.0, 10.35, 10.35]):
            keyboard_service._record_actions([
                {"action": "tap", "key": "enter", "count": 1},
                {"action": "tap", "key": "enter", "count": 1},
            ], .35)
        self.assertEqual([step["key"] for step in keyboard_service.RECORDING["steps"]], ["enter", "enter"])
        self.assertEqual(keyboard_service.RECORDING["steps"][1]["wait"], .35)

    def test_capture_only_recording_does_not_send(self):
        keyboard_service.RECORDING = {"steps": [], "send_keys": False, "started_at": "now", "last_at": None}
        self.assertFalse(keyboard_service._recording_should_send())
        keyboard_service._record_actions([{"action": "tap", "key": "up", "count": 1}])
        self.assertEqual(keyboard_service.RECORDING["steps"][0]["key"], "up")

    def test_backup_restore_merge_and_replace_is_secret_free(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(keyboard_service, "MACROS", root / "macros"), \
                 patch.object(keyboard_service, "RECOVERY", root / "recovery"), \
                 patch.object(keyboard_service, "DATA", root), \
                 patch.object(keyboard_service.macros, "RELIABILITY_FILE", root / "reliability.json"), \
                 patch.object(keyboard_service.macros, "BOOT_FILE", root / "macros" / "boot.json"), \
                 patch.object(keyboard_service.setup_ui, "CONFIG", root / "setup.json"), \
                 patch.object(keyboard_service.setup_ui, "DATA", root), \
                 patch.object(payloads, "DATA", root), \
                 patch.object(payloads, "FILE", root / "payloads.json"):
                keyboard_service._write_macro("alpha", [{"action": "tap", "key": "up", "count": 1, "wait": 0}])
                backup = keyboard_service._backup_payload()
                self.assertNotIn("api-token", json.dumps(backup))
                self.assertNotIn("quick_starts", backup)
                legacy_file = root / "quick-starts.json"
                legacy_file.write_text('[{"name":"Old"}]')
                backup["quick_starts"] = [{"name": "Imported"}]
                payloads.save([{"id": "keep"}, {"id": "same", "name": "Old"}])
                backup["payloads"] = [{"id": "same", "name": "New"}, {"id": "extra"}]
                backup["macros"].append({"name": "beta", "steps": [], "options": {}})
                result = keyboard_service._restore_backup(backup, "merge")
                self.assertIn("beta", result["macros_imported"])
                self.assertEqual(result["payloads_imported"], 2)
                self.assertEqual(result["ignored_sections"], ["quick_starts"])
                self.assertEqual([(item["id"], item["name"]) for item in payloads.list_saved()],
                                 [("keep", "keep"), ("same", "New"), ("extra", "extra")])
                self.assertTrue((root / "macros" / "beta.json").exists())
                keyboard_service._restore_backup({**backup, "macros": backup["macros"][:1]}, "replace")
                self.assertFalse((root / "macros" / "beta.json").exists())
                self.assertEqual([item["id"] for item in payloads.list_saved()], ["same", "extra"])
                self.assertTrue((root / "recovery").exists())
                self.assertEqual(json.loads(legacy_file.read_text()), [{"name": "Old"}])

    def test_restore_rejects_invalid_settings_before_deleting_macros(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "keep.json").write_text("[]")
            with patch.object(keyboard_service, "MACROS", root), \
                 patch.object(keyboard_service, "RECOVERY", root / "recovery"):
                backup = {"format": "prkey-backup", "macros": [],
                          "settings": {"hen": {"enabled": True, "port": 99999}}}
                with self.assertRaisesRegex(ValueError, "Invalid HEN"):
                    keyboard_service._restore_backup(backup, "replace")
            self.assertTrue((root / "keep.json").exists())
            self.assertFalse((root / "recovery").exists())

    def test_restore_rolls_back_prior_writes_on_io_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first"
            second = Path(directory) / "second"
            first.write_bytes(b"original")
            replace = keyboard_service._replace_file

            def fail_second(path, content):
                if path == second:
                    raise OSError("mock failure")
                replace(path, content)

            with patch.object(keyboard_service, "_replace_file", side_effect=fail_second):
                with self.assertRaisesRegex(OSError, "Previous files were preserved"):
                    keyboard_service._apply_restore({first: b"new", second: b"new"})
            self.assertEqual(first.read_bytes(), b"original")
            self.assertFalse(second.exists())

    def test_wait_hen_reports_progress_and_timeout(self):
        class Stop:
            def is_set(self): return False
            def wait(self, _seconds): return False
        job = {}
        with patch.object(keyboard_service, "_hen_settings", return_value={"enabled": True, "port": 9021}), \
             patch.object(keyboard_service, "_hen_status", side_effect=["not_loaded", "loaded"]):
            self.assertTrue(keyboard_service._wait_for_hen({"ip": "mock"}, 5, Stop(), job))
        self.assertIn("activity", job)

    def test_hen_wait_is_rejected_when_detection_disabled(self):
        with patch.object(keyboard_service, "_hen_settings", return_value={"enabled": False, "port": 9028}):
            with self.assertRaises(ValueError):
                keyboard_service._wait_for_hen({"ip": "mock"}, 1, threading.Event())

    def test_hen_timeout_choice_continues_or_stops(self):
        class Channel:
            def __init__(self): self.reports = []
            def sendall(self, report): self.reports.append(report)
        wait = {'action': 'wait_hen', 'wait': 0, 'timeout': 1}
        tap = {'action': 'tap', 'key': 'up', 'count': 1, 'wait': 0}
        keyboard_service._validate_steps([wait, tap])
        with self.assertRaises(ValueError):
            keyboard_service._validate_steps([{**wait, 'on_timeout': 'invalid'}])
        with patch.object(keyboard_service, '_wait_for_hen', side_effect=TimeoutError('timed out')):
            with self.assertRaises(TimeoutError):
                keyboard_service._play_held_steps(Channel(), [wait, tap], threading.Event(), config={'ip': 'mock'})
            channel = Channel()
            keyboard_service._play_held_steps(channel, [{**wait, 'on_timeout': 'continue'}, tap], threading.Event(), config={'ip': 'mock'})
            self.assertTrue(any(report[3] != 0 for report in channel.reports))
        with patch.object(keyboard_service, '_wait_for_hen', side_effect=ValueError('HEN detection disabled')):
            with self.assertRaises(ValueError):
                keyboard_service._play_held_steps(Channel(), [{**wait, 'on_timeout': 'continue'}, tap], threading.Event(), config={'ip': 'mock'})

    def test_network_choice_halts_after_selected_or_skipped_branch(self):
        choice = {'action': 'choose_check', 'check_ip': '192.168.1.2',
                  'if_reachable': 'branch', 'if_unreachable': '', 'wait': 0, 'halt': True}
        tap = {'action': 'tap', 'key': 'up', 'wait': 0}
        stop, channel = Mock(), Mock()
        stop.wait.return_value = False
        stop.is_set.return_value = False
        with patch.object(keyboard_service, '_custom_health_check', return_value={'status': 'unreachable'}), \
             patch.object(keyboard_service, '_steps') as read:
            self.assertTrue(keyboard_service._play_held_steps(channel, [choice, tap], stop))
            read.assert_not_called()
            self.assertEqual(channel.sendall.call_count, 1)  # final release only
        channel.reset_mock()
        with patch.object(keyboard_service, '_custom_health_check', return_value={'status': 'reachable'}), \
             patch.object(keyboard_service, '_steps', return_value=[tap]):
            self.assertTrue(keyboard_service._play_held_steps(channel, [choice, tap], stop))
            # The branch runs, but the later parent tap does not.
            self.assertEqual(sum(call.args[0][3] != 0 for call in channel.sendall.call_args_list), 1)

    def test_network_choice_preserves_tap_reliability_and_rejects_unknown(self):
        choice = {'action': 'choose_check', 'check_ip': '192.168.1.2',
                  'if_reachable': 'branch', 'if_unreachable': 'offline', 'wait': 0}
        tap = {'action': 'tap', 'key': 'enter', 'wait': 0}
        stop, channel = Mock(), Mock()
        stop.wait.return_value = False
        stop.is_set.return_value = False
        with patch.object(keyboard_service, '_custom_health_check', return_value={'status': 'reachable'}), \
             patch.object(keyboard_service, '_steps', return_value=[tap]), \
             patch.object(keyboard_service.macros, 'reliability_keys', return_value=['enter']), \
             patch.object(keyboard_service.macros, 'send') as separator:
            keyboard_service._play_held_steps(channel, [tap, choice, tap], stop)
            self.assertEqual(separator.call_count, 2)
        with patch.object(keyboard_service, '_custom_health_check', return_value={'status': 'unknown'}), \
             patch.object(keyboard_service, '_steps') as read:
            with self.assertRaisesRegex(ValueError, 'Network check unavailable'):
                keyboard_service._play_held_steps(channel, [choice], stop)
            read.assert_not_called()

    def test_network_actions_reject_invalid_waits_ports_and_macro_names(self):
        choose = {'action': 'choose_check', 'check_ip': '10.0.0.1',
                  'if_reachable': 'branch', 'if_unreachable': '', 'wait': 0}
        wait = {'action': 'wait_check', 'check_ip': '10.0.0.1', 'timeout': 30, 'wait': 0}
        for step in ({**choose, 'check_port': '65536'}, {**choose, 'if_reachable': '../bad'},
                     {**choose, 'wait': -1}, {**wait, 'wait': -1}):
            with self.subTest(step=step), self.assertRaises(ValueError):
                keyboard_service._validate_steps([step])

    def test_invalid_macro_options_do_not_overwrite_existing_steps(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(keyboard_service, 'MACROS', Path(directory)), \
             patch.object(keyboard_service, 'RECOVERY', Path(directory) / 'recovery'):
            original = [{'action': 'tap', 'key': 'up', 'wait': 0}]
            replacement = [{'action': 'tap', 'key': 'down', 'wait': 0}]
            keyboard_service._write_macro_with_options('sample', original, {'timeout': 90})
            for invalid in ({'timeout': None}, {'fixed_delay': 'bad'}, {'device': 'bad'}):
                with self.subTest(options=invalid), self.assertRaises(ValueError):
                    keyboard_service._write_macro_with_options('sample', replacement, invalid)
                self.assertEqual(json.loads((Path(directory) / 'sample.json').read_text()), original)

    def test_macro_save_rolls_back_steps_if_options_write_fails(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(keyboard_service, 'MACROS', Path(directory)), \
             patch.object(keyboard_service, 'RECOVERY', Path(directory) / 'recovery'):
            original = [{'action': 'tap', 'key': 'up', 'wait': 0}]
            keyboard_service._write_macro_with_options('sample', original, {'timeout': 90})
            replace = keyboard_service._replace_file
            def fail_options(path, content):
                if path.name == 'sample.meta.json':
                    raise OSError('simulated options write failure')
                return replace(path, content)
            with patch.object(keyboard_service, '_replace_file', side_effect=fail_options), self.assertRaises(OSError):
                keyboard_service._write_macro_with_options('sample', [{'action': 'tap', 'key': 'down', 'wait': 0}], {'timeout': 120})
            self.assertEqual(json.loads((Path(directory) / 'sample.json').read_text()), original)
            self.assertEqual(keyboard_service._macro_options('sample')['timeout'], 90)

    def test_invalid_macro_options_return_http_error_before_writing(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(keyboard_service, 'MACROS', Path(directory)), \
             patch.object(keyboard_service, 'RECOVERY', Path(directory) / 'recovery'), \
             patch.object(keyboard_service.Handler, '_authorized', return_value=True):
            original = [{'action': 'tap', 'key': 'up', 'wait': 0}]
            keyboard_service._write_macro('sample', original)
            server = ThreadingHTTPServer(('127.0.0.1', 0), keyboard_service.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for path, body in (
                    ('/api/v1/macros/sample', {'steps': [], 'options': {'timeout': None}}),
                    ('/api/v1/macros/import', {'macro': {'name': 'sample', 'steps': [], 'options': {'fixed_delay': 'bad'}}}),
                ):
                    with self.subTest(path=path):
                        conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
                        conn.request('POST', path, json.dumps(body), {'Content-Type': 'application/json'})
                        response = conn.getresponse()
                        self.assertEqual(response.status, 400)
                        self.assertIn('must be numbers', json.loads(response.read())['error'])
                        conn.close()
                        self.assertEqual(json.loads((Path(directory) / 'sample.json').read_text()), original)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_mqtt_discovery_has_keys_and_activity(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ha_bridge.setup_ui, "DATA", Path(directory)):
            records = ha_bridge._discovery()
        self.assertIn(f"homeassistant/button/{ha_bridge.DISCOVERY_ID}_key_up/config", records)
        self.assertIn(f"homeassistant/button/{ha_bridge.DISCOVERY_ID}_key_home/config", records)
        self.assertIn(f"homeassistant/sensor/{ha_bridge.DISCOVERY_ID}_activity/config", records)
        self.assertTrue(all(record['device']['name'] == 'Press Rehearsal' for record in records.values()))

    def test_hid_lock_rejects_concurrent_direct_action(self):
        keyboard_service.LOCK.acquire()
        try:
            with self.assertRaises(RuntimeError):
                keyboard_service._send_keys({"console": "mock"}, ["up"], .1)
        finally:
            keyboard_service.LOCK.release()

if __name__ == "__main__":
    unittest.main()
