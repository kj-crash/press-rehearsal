import tempfile
import unittest
import errno
from pathlib import Path
from unittest.mock import patch, Mock
import json
import threading

import macros


class MacroTest(unittest.TestCase):
    def test_keyboard_connection_refusal_reports_device_offline(self):
        channel = Mock()
        channel.connect.side_effect = ConnectionRefusedError(errno.ECONNREFUSED, 'Connection refused')
        with self.assertRaisesRegex(OSError, '^Device offline$'):
            macros._connect_keyboard_channel(channel, '00:11:22:33:44:55', 17)
        channel.connect.assert_called_once_with(('00:11:22:33:44:55', 17))

    def test_keyboard_connection_preserves_other_errors(self):
        channel = Mock()
        failure = OSError(errno.EACCES, 'Permission denied')
        channel.connect.side_effect = failure
        with self.assertRaises(OSError) as raised:
            macros._connect_keyboard_channel(channel, '00:11:22:33:44:55', 17)
        self.assertIs(raised.exception, failure)

    def test_keyboard_connection_succeeds(self):
        channel = Mock()
        macros._connect_keyboard_channel(channel, '00:11:22:33:44:55', 19)
        channel.connect.assert_called_once_with(('00:11:22:33:44:55', 19))

    def test_halt_during_wake_does_not_start_boot_actions(self):
        stop = threading.Event()
        def wake(_config):
            stop.set()
            return {'message':'Wake request accepted.'}
        with patch.object(macros, 'read_saved', return_value=[{'action':'delay','wait':0}]), \
             patch.object(macros.setup_ui, 'wake', side_effect=wake), \
             patch.object(macros.threading, 'Thread') as thread:
            result = macros.wake({}, stop=stop)
            self.assertIn('halted', result['message'])
            thread.assert_not_called()
            self.assertFalse(macros.lock.locked())

    def test_halt_interrupts_press_and_sends_release(self):
        stop = threading.Event()
        class Channel:
            def __init__(self): self.reports = []
            def sendall(self, report):
                self.reports.append(report)
                if report[3] == macros.KEYS['enter']:
                    stop.set()
        channel = Channel()
        macros.send(channel, 'enter', stop=stop)
        self.assertEqual([report[3] for report in channel.reports], [macros.KEYS['enter'], 0, 0])
    def test_media_route(self):
        steps = macros.expand(macros.PRESET)
        self.assertEqual(len(steps),21)
        self.assertEqual([k for w,k in steps], ['enter','f24','enter','up','right','enter'] +
                         ['right']*5 + ['enter','down'] + ['right']*5 + ['enter','f24','enter'])
        self.assertEqual(sum(w for w,k in steps),24)

    def test_edit(self):
        with tempfile.TemporaryDirectory() as root, patch('setup_ui.DATA', Path(root)), \
                patch.object(macros, 'BOOT_FILE', Path(root) / 'macros' / 'boot.json'):
            macros.save(macros.PRESET[:2])
            self.assertEqual(macros.read(), macros.PRESET[:2])
            macros.save([])
            self.assertEqual(macros.read(), [])

    def test_invalid(self):
        for rows in [[dict(key=k,count=n,wait=w)] for k,n,w in [
                ('shell',1,0), ('up',0,0), ('left',True,1), ('escape',1,61)]]:
            with self.assertRaises(ValueError):
                macros.validate(rows)
        with self.assertRaises(ValueError):
            macros.validate(macros.PRESET*8)

    def test_known_playstation_buttons_are_valid_legacy_steps(self):
        for key in ('backspace', 'triangle', 'square', 'options', 'create'):
            self.assertEqual(macros.validate([{'key': key, 'wait': 0, 'count': 1}])[0]['key'], key)

    def test_reliability_inserts_f24_between_consecutive_selected_keys(self):
        with patch.object(macros, 'reliability_keys', return_value=['enter']):
            self.assertEqual([key for _, key in macros.expand([
                {'key': 'enter', 'wait': 0, 'count': 2}])], ['enter', 'f24', 'enter'])

    @patch('macros.setup_ui.wake',return_value={'message':'Your PS5 is already on.'})
    @patch('macros.read',return_value=macros.PRESET)
    @patch('macros.threading.Thread')
    def test_skip_on(self, thread, read, wake):
        macros.wake({})
        thread.assert_not_called()

class RecoveryTest(unittest.TestCase):
    def test_boot_action_runner_receives_console_config(self):
        from contextlib import nullcontext
        config = {'delay': 0, 'console': 'mock', 'ip': '192.0.2.1'}
        stop = Mock()
        stop.wait.return_value = False
        steps = [{'action': 'wait_hen', 'wait': 0, 'timeout': 5}]
        with patch.object(macros, 'recovery_socket') as recovery, \
             patch.object(macros.setup_ui, 'read', return_value=config), \
             patch.object(macros, 'supported', return_value=True), \
             patch.object(macros, 'keyboard', return_value=nullcontext('mock-channel')), \
             patch('keyboard_service._play_held_steps', return_value=False) as play:
            recovery.return_value.is_socket.return_value = False
            macros.lock.acquire()
            macros.run(config, steps, stop=stop)
            self.assertEqual(play.call_args.kwargs['config'], config)
            self.assertFalse(macros.lock.locked())

    @patch('macros.time.sleep')
    @patch('macros.setup_ui.read',return_value={'delay':20,'console':'test'})
    @patch('macros.supported',return_value=True)
    @patch('macros.keyboard')
    @patch('macros.send')
    def test_recover_before_input(self, send, keyboard, supported, read, sleep):
        from contextlib import nullcontext
        stop = Mock()
        stop.wait.return_value = False
        keyboard.side_effect=[TimeoutError, nullcontext('keyboard')]
        macros.lock.acquire()
        macros.run(read(),macros.PRESET,stop=stop)
        self.assertEqual(keyboard.call_count,2)
        self.assertEqual(send.call_count,21)
        self.assertFalse(macros.lock.locked())

    @patch('macros.time.sleep')
    @patch('macros.setup_ui.read',return_value={'delay':20,'console':'test'})
    @patch('macros.supported',return_value=True)
    @patch('macros.keyboard')
    @patch('macros.send',side_effect=[None,OSError])
    def test_no_replay(self, send, keyboard, supported, read, sleep):
        stop = Mock()
        stop.wait.return_value = False
        macros.lock.acquire()
        macros.run(read(),macros.PRESET,stop=stop)
        self.assertEqual(keyboard.call_count,1)
        self.assertEqual(send.call_count,2)
        self.assertIn('interrupted',macros.status)
        self.assertFalse(macros.lock.locked())


class BootDelayTest(unittest.TestCase):
    def test_delay_changes_keep_console_settings(self):
        import setup_ui
        with tempfile.TemporaryDirectory() as root, patch('setup_ui.DATA', Path(root)), \
                patch('setup_ui.CONFIG', Path(root)/'setup.json'):
            self.assertEqual(setup_ui.read()['delay'],20)
            settings = setup_ui.save(dict(ip='192.168.1.7',delay=20,
                console='02:00:00:00:00:01',controller='02:00:00:00:00:02'))
            for seconds in (1,180,28,20):
                setup_ui.save_delay(seconds)
                self.assertEqual(setup_ui.read(),dict(settings, delay=seconds))
            for invalid in (0,181,True,2.5,'20',None):
                with self.assertRaises(ValueError):
                    setup_ui.save_delay(invalid)
                self.assertEqual(setup_ui.read(),settings)


class RadioRecovery(unittest.TestCase):
    @patch('macros.recovery_socket')
    @patch('macros.recover',return_value=False)
    @patch('macros.keyboard')
    def test_failed_recovery_stops_before_input(self, keyboard, recover, endpoint):
        endpoint.return_value.is_socket.return_value=True
        macros.lock.acquire()
        macros.run({'delay':20},macros.PRESET)
        recover.assert_called_once()
        keyboard.assert_not_called()
        self.assertFalse(macros.active())

    def test_keyboard_control(self):
        import socket, threading
        a,b=socket.socketpair()
        c,d=socket.socketpair()
        with a,b,c,d:
            b.settimeout(2)
            done=threading.Event()
            worker=threading.Thread(target=macros.control_loop,args=(a,c,done),daemon=True)
            worker.start()
            for request,reply in [(b'\x70',b'\0'),(b'\x60',b'\xa0\0'),(b'\x41',b'\xa1'+bytes(8))]:
                b.sendall(request)
                self.assertEqual(b.recv(12),reply)
            b.sendall(b'\x15')
            self.assertTrue(done.wait(2))
            worker.join(1)
