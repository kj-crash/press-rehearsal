import json
import errno
import pathlib
import threading
import socket
import tempfile
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

import keyboard_service
import macros
import setup_ui


class ImmediateStop:
    def wait(self, _timeout):
        return False

    def is_set(self):
        return False


class CustomHealthCheckTest(unittest.TestCase):
    def test_single_private_ip_and_port_check(self):
        with patch.object(keyboard_service.socket, 'create_connection', return_value=nullcontext() ) as connect:
            result = keyboard_service._custom_health_check({'ip': '10.0.0.5', 'port': 9028})
            self.assertEqual(result['status'], 'reachable')
            self.assertTrue(result['checked_at'])
            connect.assert_called_once_with(('10.0.0.5', 9028), timeout=2)
        with patch.object(keyboard_service.socket, 'create_connection', side_effect=ConnectionRefusedError):
            self.assertEqual(keyboard_service._custom_health_check({'ip': '10.0.0.5', 'port': 9028})['status'], 'unreachable')
        with patch.object(keyboard_service.socket, 'create_connection', side_effect=OSError(errno.EHOSTUNREACH, 'unreachable')):
            self.assertEqual(keyboard_service._custom_health_check({'ip': '10.0.0.5', 'port': 9028})['status'], 'unreachable')
        with patch.object(keyboard_service.socket, 'create_connection', side_effect=OSError):
            self.assertEqual(keyboard_service._custom_health_check({'ip': '10.0.0.5', 'port': 9028})['status'], 'unknown')

    def test_ping_and_invalid_targets(self):
        with patch.object(keyboard_service.subprocess, 'run', return_value=Mock(returncode=0)) as ping:
            self.assertEqual(keyboard_service._custom_health_check({'ip': '192.168.1.7', 'port': None})['status'], 'reachable')
            self.assertEqual(ping.call_args.args[0], ['ping', '-n', '-c', '1', '-W', '1', '192.168.1.7'])
        for target in ({'ip': '8.8.8.8', 'port': 80}, {'ip': '10.0.0.0/24', 'port': 80},
                       {'ip': '10.0.0.2;whoami', 'port': None}, {'ip': '10.0.0.2', 'port': True},
                       {'ip': '10.0.0.2', 'port': 65536}):
            with self.subTest(target=target), self.assertRaises(ValueError):
                keyboard_service._custom_health_check(target)


class HaltQueuedMacroTest(unittest.TestCase):
    def test_legacy_job_releases_shared_lock_after_real_runner(self):
        config = {'console': 'mock', 'delay': 0}
        steps = [{'key':'up', 'count':1, 'wait':0}]
        with patch.object(keyboard_service, '_steps', return_value=steps), \
             patch.object(keyboard_service, '_macro_options', return_value={}), \
             patch.object(macros, 'recovery_socket') as recovery, \
             patch.object(macros.setup_ui, 'read', return_value=config), \
             patch.object(macros, 'supported', return_value=True), \
             patch.object(macros, 'keyboard', return_value=nullcontext(Mock())), \
             patch.object(macros, 'send'):
            recovery.return_value.is_socket.return_value = False
            job = keyboard_service._run_macro_job('example', config)
            for _ in range(100):
                if keyboard_service.JOBS[job]['state'] in ('done', 'failed', 'stopped'): break
                threading.Event().wait(.01)
            self.assertEqual(keyboard_service.JOBS[job]['state'], 'done')
            for _ in range(100):
                if not keyboard_service.LOCK.locked(): break
                threading.Event().wait(.01)
            self.assertFalse(keyboard_service.LOCK.locked())

    def test_halt_before_legacy_worker_starts_prevents_execution(self):
        threads = []
        class DeferredThread:
            def __init__(self, target, daemon): self.target = target; threads.append(self)
            def start(self): pass
        with patch.object(keyboard_service, '_steps', return_value=[{'key':'up','count':1,'wait':0}]), \
             patch.object(keyboard_service, '_macro_options', return_value={}), \
             patch.object(keyboard_service.threading, 'Thread', DeferredThread), \
             patch.object(keyboard_service.macros, 'run') as run:
            job = keyboard_service._run_macro_job('example', {'console':'mock'})
            with keyboard_service.CUSTOM_JOB_LOCK:
                keyboard_service.CUSTOM_STOPS[job].set()
            threads[0].target()
            run.assert_not_called()
            self.assertEqual(keyboard_service.JOBS[job]['state'], 'stopped')
            self.assertNotIn(job, keyboard_service.CUSTOM_STOPS)


class HeldKeyTest(unittest.TestCase):
    def test_power_change_checks_only_when_enabled(self):
        with patch.object(keyboard_service, '_hen_settings', return_value={'enabled':False, 'port':9028}), \
             patch.object(keyboard_service, '_hen_status') as check:
            keyboard_service._hen_power_changed('off or unreachable')
            check.assert_not_called()
        with patch.object(keyboard_service, '_hen_settings', return_value={'enabled':True, 'port':9028}), \
             patch.object(setup_ui, 'read', return_value={'ip':'10.0.0.2'}), \
             patch.object(keyboard_service, '_hen_status') as check:
            keyboard_service._hen_power_changed('off or unreachable')
            check.assert_called_once_with({'ip':'10.0.0.2'})

    def test_hen_is_checked_before_each_aware_step(self):
        step={'action':'tap','key':'right','wait':0,'count':1,'hen_aware':True,'hen_count':1}
        with patch.object(keyboard_service, '_hen_status', side_effect=['loaded','not_loaded']) as check:
            keyboard_service._play_held_steps(Mock(), [step,step], ImmediateStop(), config={'ip':'10.0.0.2'})
            self.assertEqual(check.call_count,2)

    def test_hen_probe_disabled_by_default_makes_no_connection(self):
        with patch.object(keyboard_service, '_hen_settings', return_value={'enabled': False, 'port': 9028}), \
             patch.object(keyboard_service.socket, 'create_connection') as connect:
            self.assertEqual(keyboard_service._hen_status({'ip': '127.0.0.1'}), 'disabled')
            connect.assert_not_called()

    def test_hen_probe_uses_configured_port(self):
        with patch.object(keyboard_service, '_hen_settings', return_value={'enabled': True, 'port': 9876}), \
             patch.object(keyboard_service.socket, 'create_connection') as connect:
            self.assertEqual(keyboard_service._hen_status({'ip': '127.0.0.1'}), 'loaded')
            connect.assert_called_once_with(('127.0.0.1', 9876), timeout=2)

    def test_hen_aware_counts_follow_live_probe(self):
        step = {'action': 'tap', 'key': 'right', 'wait': 0, 'count': 3,
                'hen_aware': True, 'hen_count': 2, 'hen_adjustment': -1}
        for state, expected in [('loaded', 2), ('not_loaded', 3)]:
            channel = Mock()
            with self.subTest(state=state), patch.object(keyboard_service, '_hen_status', return_value=state):
                keyboard_service._play_held_steps(channel, [step], ImmediateStop(), config={'ip':'127.0.0.1'})
            self.assertEqual(sum(c.args[0][3] == keyboard_service.KEYCODES['right'] for c in channel.sendall.call_args_list), expected)

    def test_signed_hen_adjustments_include_zero_presses(self):
        for adjustment, expected in [(-1, 0), (0, 1), (1, 2)]:
            channel = Mock()
            step = {'action':'tap', 'key':'right', 'wait':0, 'count':1,
                    'hen_aware':True, 'hen_count':1, 'hen_adjustment':adjustment}
            with self.subTest(adjustment=adjustment), patch.object(keyboard_service, '_hen_status', return_value='loaded'):
                keyboard_service._play_held_steps(channel, [step], ImmediateStop(), config={'ip':'127.0.0.1'})
            self.assertEqual(sum(c.args[0][3] == keyboard_service.KEYCODES['right'] for c in channel.sendall.call_args_list), expected)

    def test_no_hen_adjustment_uses_hen_base(self):
        step = {'action':'tap', 'key':'right', 'wait':0, 'count':3, 'hen_aware':True,
                'hen_count':2, 'hen_base':2, 'no_hen_adjustment':1}
        keyboard_service._validate_steps([step])
        for state, expected in [('loaded',2), ('not_loaded',3)]:
            channel=Mock()
            with self.subTest(state=state), patch.object(keyboard_service, '_hen_status', return_value=state):
                keyboard_service._play_held_steps(channel, [step], ImmediateStop(), config={'ip':'127.0.0.1'})
            self.assertEqual(sum(c.args[0][3] == keyboard_service.KEYCODES['right'] for c in channel.sendall.call_args_list), expected)

    def test_no_hen_adjustment_can_skip_only_no_hen(self):
        step = {'action':'tap', 'key':'right', 'wait':0, 'count':1, 'hen_aware':True,
                'hen_count':1, 'hen_base':1, 'no_hen_adjustment':-1}
        for state, expected in [('loaded',1), ('not_loaded',0)]:
            channel=Mock()
            with self.subTest(state=state), patch.object(keyboard_service, '_hen_status', return_value=state):
                keyboard_service._play_held_steps(channel, [step], ImmediateStop(), config={'ip':'127.0.0.1'})
            self.assertEqual(sum(c.args[0][3] == keyboard_service.KEYCODES['right'] for c in channel.sendall.call_args_list), expected)

    def test_choose_executes_selected_macro_and_halts_parent(self):
        channel = Mock()
        choose = [{"action": "choose", "wait": 0, "if_hen": "a", "if_no_hen": "b"},
                  {"action": "tap", "key": "right", "count": 1, "wait": 0}]
        for state, expected in [('loaded', 'a'), ('not_loaded', 'b')]:
            with self.subTest(state=state), patch.object(keyboard_service, '_hen_status', return_value=state), \
                 patch.object(keyboard_service, '_steps', return_value=[{'action': 'delay', 'wait': 0, 'halt': True}]) as load:
                self.assertTrue(keyboard_service._play_held_steps(channel, choose, ImmediateStop(), config={'ip': '127.0.0.1'}))
                load.assert_called_once_with(expected)

    def test_choose_unknown_and_cycle_fail(self):
        choose = [{'action': 'choose', 'wait': 0, 'if_hen': 'a', 'if_no_hen': ''}]
        with patch.object(keyboard_service, '_hen_status', return_value='unknown'):
            with self.assertRaisesRegex(ValueError, 'unavailable'):
                keyboard_service._play_held_steps(Mock(), choose, ImmediateStop(), config={})
        with patch.object(keyboard_service, '_hen_status', return_value='loaded'):
            with self.assertRaisesRegex(ValueError, 'circular'):
                keyboard_service._play_held_steps(Mock(), choose, ImmediateStop(), config={}, stack=('a',))

    def test_power_entities_are_distinct(self):
        import ha_bridge
        records = ha_bridge._discovery()
        self.assertNotEqual(records[f'homeassistant/button/{ha_bridge.DISCOVERY_ID}_power_only/config']['command_topic'],
                            records[f'homeassistant/button/{ha_bridge.DISCOVERY_ID}_power_flow/config']['command_topic'])

    def test_hen_probe_publishes_same_status_to_ha(self):
        with patch.object(keyboard_service, '_hen_settings', return_value={'enabled': True, 'port': 9028}), \
             patch.object(keyboard_service.socket, 'create_connection', side_effect=ConnectionRefusedError()), \
             patch.object(keyboard_service.ha_bridge, 'set_hen_status') as publish:
            self.assertEqual(keyboard_service._hen_status({'ip': '127.0.0.1'}), 'not_loaded')
            publish.assert_called_once_with('not_loaded')

    def test_reliability_separator_is_inserted_between_consecutive_taps(self):
        reports = []
        channel = type("Channel", (), {"sendall": staticmethod(reports.append)})()
        with patch.object(keyboard_service.macros, "reliability_keys", return_value=["enter"]):
            keyboard_service._play_held_steps(channel, [
                {"action": "tap", "key": "enter", "wait": 0, "count": 2}], ImmediateStop())
        # Two X taps plus the F24 separator, with redundant empty reports and
        # the final release report.
        self.assertEqual(len(reports), 10)

    def test_text_macro_step_is_valid(self):
        self.assertEqual(keyboard_service._validate_steps([
            {"action": "text", "text": "Hello 5", "wait": 0}])[0]["text"], "Hello 5")

    def test_timed_hold_releases_only_the_timed_key(self):
        steps = [
            {"action": "hold", "key": "w", "wait": 0},
            {"action": "hold", "key": "space", "wait": .2, "duration": .3},
        ]
        channel, stop = Mock(), Mock()
        stop.wait.return_value = False
        keyboard_service._play_held_steps(channel, keyboard_service._validate_steps(steps), stop)
        self.assertEqual([call.args[0] for call in stop.wait.call_args_list], [0, .2, .3])
        self.assertEqual([call.args[0][3:5] for call in channel.sendall.call_args_list],
                         [bytes((26, 0)), bytes((26, 44)), bytes((26, 0)), bytes(2)])

    def test_tap_keeps_movement_held(self):
        reports = []
        channel = type("Channel", (), {"sendall": staticmethod(reports.append)})()
        steps = [{"action": action, "key": key, "wait": 0}
                 for action, key in [("hold", "w"), ("tap", "space"), ("release", "w")]]
        keyboard_service._play_held_steps(channel, keyboard_service._validate_steps(steps), ImmediateStop())
        self.assertEqual([report[3:5] for report in reports],
                         [bytes((26, 0)), bytes((26, 44)), bytes((26, 0)),
                          bytes((26, 0)), bytes(2), bytes(2)])

    def test_stop_releases_and_skips_remaining_inputs(self):
        reports, stop = [], threading.Event()
        def send(report):
            reports.append(report)
            stop.set()
        channel = type("Channel", (), {"sendall": staticmethod(send)})()
        keyboard_service._play_held_steps(channel, [
            {"action": "hold", "key": "w", "wait": 0},
            {"action": "tap", "key": "space", "wait": 60},
        ], stop)
        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[-1], keyboard_service.RELEASE_REPORT)


class MacroLockTest(unittest.TestCase):
    def test_named_macros_release_keyboard_lock_for_back_to_back_runs(self):
        keyboard_service.JOBS.clear()
        with patch.object(keyboard_service, '_steps', return_value=[{'key': 'up', 'count': 1, 'wait': 0}]), \
             patch.object(keyboard_service, '_macro_options', return_value={}), \
             patch.object(keyboard_service.macros, 'run', return_value='done'), \
             patch.object(keyboard_service, '_record_macro_result'), \
             patch.object(keyboard_service, '_event'):
            first = keyboard_service._run_macro_job('one', {'console': 'mock'})
            deadline = threading.Event()
            for _ in range(100):
                if keyboard_service.JOBS[first].get('state') == 'done':
                    break
                deadline.wait(.01)
            self.assertEqual(keyboard_service.JOBS[first]['state'], 'done')
            second = keyboard_service._run_macro_job('two', {'console': 'mock'})
            for _ in range(100):
                if keyboard_service.JOBS[second].get('state') == 'done':
                    break
                deadline.wait(.01)
            self.assertEqual(keyboard_service.JOBS[second]['state'], 'done')


class CompatibilityTest(unittest.TestCase):
    def test_remote_reports_refused_keyboard_connection_as_device_offline(self):
        handler = object.__new__(keyboard_service.Handler)
        handler.path = '/api/v1/keys'
        handler.headers = {}
        channel = Mock()
        channel.connect.side_effect = ConnectionRefusedError(111, 'Connection refused')

        def keyboard(address):
            macros._connect_keyboard_channel(channel, address, 17)
            return nullcontext(channel)

        with patch.object(keyboard_service.Handler, '_authorized', return_value=True), \
             patch.object(keyboard_service.Handler, '_body', return_value={'keys': ['up']}), \
             patch.object(setup_ui, 'read', return_value={'console': 'test'}), \
             patch.object(keyboard_service.PAIR, 'active', return_value=False), \
             patch.object(keyboard_service.controller_scan, 'active', return_value=False), \
             patch.object(macros, 'keyboard', side_effect=keyboard), \
             patch.object(keyboard_service, '_json') as reply:
            handler.do_POST()
        self.assertEqual(reply.call_args.args[1:], (400, {'error': 'Device offline'}))

    def test_wake_waits_for_console_before_extra_delay(self):
        stop = Mock(is_set=Mock(return_value=False), wait=Mock(return_value=False))
        job = Mock()
        with patch.object(setup_ui, 'power', side_effect=['off', 'on']) as power:
            self.assertTrue(keyboard_service._wait_console_online({}, 5, 3, stop, job))
        self.assertEqual(power.call_count, 2)
        self.assertEqual(stop.wait.call_args_list[-1].args, (3,))
        self.assertIn('after the console came online', job.update.call_args_list[-1].kwargs['progress'])

    def test_home_assistant_wake_timeout_covers_wake_helper(self):
        import ha_bridge
        with patch.object(ha_bridge.urllib.request,'urlopen',return_value=nullcontext(Mock())) as request:
            ha_bridge._post_local('power/flow')
            self.assertEqual(request.call_args.kwargs['timeout'],35)

    def test_power_actions_select_distinct_wake_paths(self):
        handler=object.__new__(keyboard_service.Handler); handler.headers={}
        for path in ('/api/v1/power/on','/api/v1/power/flow'):
            handler.path=path
            with self.subTest(path=path), patch.object(keyboard_service.Handler,'_authorized',return_value=True), \
                 patch.object(keyboard_service.Handler,'_body',return_value={}), \
                 patch.object(setup_ui,'read',return_value={}), patch.object(setup_ui,'wake',return_value={'message':'ok'}) as plain, \
                 patch.object(macros,'wake',return_value={'message':'ok'}) as flow, \
                 patch.object(keyboard_service.PAIR,'active',return_value=False), \
                 patch.object(keyboard_service.controller_scan,'active',return_value=False), \
                 patch.object(keyboard_service,'_json'):
                handler.do_POST()
                self.assertEqual(plain.call_count, int(path.endswith('/on')))
                self.assertEqual(flow.call_count, int(path.endswith('/flow')))

    def test_boot_flow_starts_runner_after_accepted_wake(self):
        step={'action':'tap','key':'right','count':1,'wait':0}
        config={'delay':15,'console':'test'}
        with patch.object(macros,'read_saved',return_value=[step]), \
             patch.object(macros,'recovery_socket',return_value=Mock(is_socket=Mock(return_value=True))), \
             patch.object(macros.setup_ui,'wake',return_value={'message':'Wake request accepted.'}), \
             patch.object(macros.threading,'Thread') as worker:
            try:
                result=macros.wake(config)
                self.assertTrue(result['running'])
                worker.assert_called_once()
                self.assertEqual(worker.call_args.kwargs['args'][:3],(config,[step],False))
                worker.return_value.start.assert_called_once()
            finally:
                if macros.lock.locked(): macros.lock.release()

    def test_action_boot_failure_is_not_replayed(self):
        config={'delay':0,'console':'test'}
        step={'action':'tap','key':'right','count':1,'wait':0}
        with patch.object(macros,'recovery_socket',return_value=Mock(is_socket=Mock(return_value=False))), \
             patch.object(macros.setup_ui,'read',return_value=config), patch.object(macros,'supported',return_value=True), \
             patch.object(macros,'keyboard',return_value=nullcontext(Mock())) as keyboard, \
             patch.object(keyboard_service,'_play_held_steps',side_effect=OSError('interrupted')) as play:
            macros.lock.acquire()
            macros.run(config,[step])
            self.assertEqual(keyboard.call_count,1)
            self.assertEqual(play.call_count,1)
            self.assertIn('interrupted',macros.status)

    def test_setup_rejects_cross_origin_pairing(self):
        handler=object.__new__(keyboard_service.Handler)
        handler.path='/api/v1/setup/pair'; handler.headers={'Origin':'https://other.example','Host':'keyboard.local'}
        with patch.object(keyboard_service.Handler, '_authorized', return_value=True), \
             patch.object(keyboard_service.Handler, '_body', return_value={'action':'start'}), \
             patch.object(setup_ui, 'read', return_value={}), patch.object(keyboard_service.PAIR, 'request') as pair, \
             patch.object(keyboard_service, '_json') as reply:
            handler.do_POST()
            pair.assert_not_called()
            self.assertEqual(reply.call_args.args[1],403)

    def test_setup_pair_start_is_explicit_and_blocked_during_macro(self):
        handler=object.__new__(keyboard_service.Handler)
        handler.path='/api/v1/setup/pair'; handler.headers={}
        data={'action':'start','console':''}
        with patch.object(keyboard_service.Handler, '_authorized', return_value=True), \
             patch.object(keyboard_service.Handler, '_body', return_value=data), \
             patch.object(setup_ui, 'read', return_value={}), \
             patch.object(keyboard_service.PAIR, 'request') as pair, \
             patch.object(keyboard_service, '_json') as reply:
            self.assertTrue(keyboard_service.LOCK.acquire(blocking=False))
            try:
                handler.do_POST()
            finally:
                keyboard_service.LOCK.release()
            pair.assert_not_called()
            self.assertEqual(reply.call_args.args[1],409)

    def test_setup_save_is_explicit(self):
        handler=object.__new__(keyboard_service.Handler)
        handler.path='/api/v1/setup'; handler.headers={}
        data={'ip':'10.0.0.2','delay':20,'controller':'11:22:33:44:55:66','console':'22:33:44:55:66:77'}
        with patch.object(keyboard_service.Handler, '_authorized', return_value=True), \
             patch.object(keyboard_service.Handler, '_body', return_value=data), \
             patch.object(setup_ui, 'read', return_value={}), patch.object(setup_ui, 'save', return_value=data) as save, \
             patch.object(macros, 'active', return_value=False), patch.object(keyboard_service.PAIR, 'active', return_value=False), \
             patch.object(keyboard_service.controller_scan, 'active', return_value=False), patch.object(keyboard_service, '_json'):
            handler.do_POST()
            save.assert_called_once_with(data)

    def test_power_status_checks_configured_device(self):
        import ha_bridge
        config = {'ip': '192.0.2.1'}
        with patch.object(setup_ui, 'read', return_value=config), \
             patch.object(setup_ui, 'power', return_value='on') as power:
            self.assertEqual(ha_bridge.power_status(), 'on')
            power.assert_called_once_with(config)
        with patch.object(setup_ui, 'read', side_effect=OSError('offline')):
            self.assertEqual(ha_bridge.power_status(), 'unknown')

    def test_power_change_triggers_detection_once_per_transition(self):
        with patch.object(keyboard_service, '_observed_power', None), \
             patch.object(keyboard_service.ha_bridge, 'power_status', side_effect=['on', 'on', 'standby']), \
             patch.object(keyboard_service.threading, 'Thread') as worker:
            self.assertEqual(keyboard_service._current_power(), 'on')
            self.assertEqual(keyboard_service._current_power(), 'on')
            self.assertEqual(keyboard_service._current_power(), 'standby')
            self.assertEqual(worker.call_count, 2)
            self.assertEqual(worker.call_args_list[0].kwargs['args'], ('on',))
            self.assertEqual(worker.call_args_list[1].kwargs['args'], ('standby',))

    def test_boot_macro_matches_saved_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            config_dir = pathlib.Path(directory)
            fixture = config_dir / "macros" / "boot.json"
            fixture.parent.mkdir()
            fixture.write_text("[]\n")
            with patch.object(setup_ui, "DATA", config_dir), \
                    patch.object(macros, "BOOT_FILE", fixture):
                self.assertEqual(macros.read(), [])

    def test_verified_ps5_key_mapping(self):
        self.assertEqual(keyboard_service.KEYCODES["enter"], 88)
        self.assertEqual(keyboard_service.KEYCODES["cross"], 88)
        self.assertEqual(keyboard_service.KEYCODES["up"], 82)
        self.assertEqual(keyboard_service.KEYCODES["keypad_0"], 98)
        self.assertEqual(keyboard_service.KEYCODES["volume_up"], 128)
        self.assertEqual(keyboard_service.KEYCODES["ps"], 72)
        self.assertEqual(keyboard_service.KEYCODES["triangle"], 58)
        self.assertEqual(keyboard_service.KEYCODES["square"], 59)
        self.assertEqual(keyboard_service.KEYCODES["options"], 60)
        self.assertEqual(keyboard_service.KEYCODES["create"], 70)
        self.assertEqual(keyboard_service.KEYCODES["back"], 42)
        self.assertIn("7", keyboard_service.KEYCODES)

    def test_status_is_read_only(self):
        handler = object.__new__(keyboard_service.Handler)
        handler.path = "/api/v1/status"
        handler.headers = {}
        with patch.object(keyboard_service, "_json") as response, \
             patch.object(macros, "supported", return_value=False), \
             patch.object(macros, "active", return_value=False), \
             patch.object(macros, "report", return_value={"active": False}):
            handler.do_GET()
        response.assert_called_once()
        self.assertEqual(response.call_args.args[1], 200)

    def test_boot_is_optional_and_a_normal_macro(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(keyboard_service, "MACROS", pathlib.Path(directory)):
            self.assertEqual(keyboard_service._macro_names(), [])
            steps = [{"action": "wake_ps5", "wait": 0}]
            keyboard_service._write_macro("boot", steps)
            self.assertEqual(keyboard_service._steps("boot"), steps)
            self.assertEqual(keyboard_service._macro_names(), ["boot"])
            keyboard_service._macro_path("boot").unlink()
            self.assertEqual(keyboard_service._macro_names(), [])
            with self.assertRaises(ValueError):
                keyboard_service._macro_path("../escape")

    def test_wake_action_runs_and_rejects_failed_wake(self):
        channel = Mock()
        steps = [{"action": "wake_ps5", "wait": 0}]
        keyboard_service._validate_steps(steps)
        with patch.object(setup_ui, "wake", return_value={"message": "Wake request accepted."}) as wake, \
             patch.object(setup_ui, "power", return_value="on") as power:
            keyboard_service._play_held_steps(channel, steps, threading.Event(), config={"console": "mock"})
            wake.assert_called_once()
            power.assert_called_once()
        with patch.object(setup_ui, "wake", return_value={"message": "Wake failed."}):
            with self.assertRaises(ValueError):
                keyboard_service._play_held_steps(channel, steps, threading.Event(), config={"console": "mock"})

    def test_skipped_action_is_not_executed(self):
        channel = Mock()
        steps = [{"action": "wake_ps5", "wait": 0, "skip": True}]
        keyboard_service._validate_steps(steps)
        with patch.object(setup_ui, "wake") as wake:
            keyboard_service._play_held_steps(channel, steps, threading.Event(), config={"console": "mock"})
        wake.assert_not_called()


if __name__ == "__main__":
    unittest.main()
