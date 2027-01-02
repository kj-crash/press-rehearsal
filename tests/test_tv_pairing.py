import contextlib
import socket
import threading
import unittest
from unittest.mock import patch, MagicMock

import keyboard_service
import macros
import pairing
import setup_ui


class TvPairingTests(unittest.TestCase):
    def test_tv_setup_needs_only_a_valid_bluetooth_address(self):
        result = setup_ui.validate({'device_type': 'tv', 'console': '12-34-56-78-9a-bc', 'delay': 20})
        self.assertEqual(result, {'device_type': 'tv', 'console': '12:34:56:78:9A:BC', 'delay': 20, 'ip': ''})
        with self.assertRaises(ValueError):
            setup_ui.validate({'device_type': 'tv', 'console': '', 'delay': 20})

    def test_code_free_pairing_requires_session_confirmation(self):
        session = pairing.Pairing()
        local, peer = socket.socketpair()
        self.addCleanup(local.close)
        self.addCleanup(peer.close)
        session.channel = local
        session.token = 'session-token'
        session.state = {'phase': 'confirm', 'address': '12:34:56:78:9A:BC'}
        with self.assertRaises(ValueError):
            session.request({'action': 'confirm', 'token': 'wrong'})
        self.assertEqual(session.request({'action': 'confirm', 'token': 'session-token'}), {'phase': 'verifying'})
        self.assertEqual(peer.recv(8), b'yes\n')
        with self.assertRaises(ValueError):
            session.request({'action': 'confirm', 'token': 'session-token'})

    def test_tv_pairing_requests_tv_keyboard_descriptor(self):
        channel = MagicMock()
        with patch.object(pairing.socket, 'socket', return_value=channel), \
             patch.object(pairing.threading, 'Thread'):
            session = pairing.Pairing(endpoint='/test/pair')
            session.start('', device_type='tv')
        channel.sendall.assert_called_once_with(b'TV:\n')

    @patch('setup_ui.output', return_value='Connected: yes')
    def test_tv_power_needs_no_console_ip(self, output):
        self.assertEqual(setup_ui.power({'device_type': 'tv', 'console': '12:34:56:78:9A:BC'}), 'connected via Bluetooth')

    def test_android_set_idle_is_acknowledged(self):
        control, host = socket.socketpair()
        interrupt, other = socket.socketpair()
        for sock in (control, host, interrupt, other):
            self.addCleanup(sock.close)
        done = threading.Event()
        worker = threading.Thread(target=macros.control_loop, args=(control, interrupt, done))
        worker.start()
        host.settimeout(2)
        host.sendall(b'\x90\x00')
        self.assertEqual(host.recv(1), b'\x00')
        done.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())

    def test_tv_select_uses_standard_enter(self):
        channel = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = channel
        with patch.object(macros, 'keyboard', return_value=context), patch.object(keyboard_service, '_send_code', return_value=True) as send:
            keyboard_service._send_keys({'device_type': 'tv', 'console': '12:34:56:78:9A:BC'}, ['enter'], 0)
        self.assertEqual(send.call_args.args[:3], (channel, 40, 0))

    def test_tv_home_shortcut_uses_standard_enter_with_gui_modifier(self):
        channel = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = channel
        with patch.object(macros, 'keyboard', return_value=context), patch.object(keyboard_service, '_send_code', return_value=True) as send:
            keyboard_service._send_keys({'device_type': 'tv', 'console': '12:34:56:78:9A:BC'}, ['gui+enter'], 0)
        self.assertEqual(send.call_args.args[:3], (channel, 40, 8))

    def test_macro_report_uses_device_specific_enter(self):
        self.assertEqual(keyboard_service._held_report(['enter'], tv=True)[3], 40)
        self.assertEqual(keyboard_service._held_report(['enter'])[3], 88)
        report = keyboard_service._held_report(['gui+enter'], tv=True)
        self.assertEqual((report[1], report[3]), (8, 40))

    def test_tv_connection_is_reused_and_old_idle_timer_cannot_close_it(self):
        channel = MagicMock()
        self.addCleanup(macros.close_tv_keyboard)
        with patch.object(macros.setup_ui, 'read', return_value={'device_type': 'tv'}), \
             patch.object(macros, '_open_keyboard', side_effect=lambda _: contextlib.nullcontext(channel)) as opened, \
             patch.object(macros.threading, 'Timer'):
            with macros.keyboard('tv') as first:
                self.assertIs(first, channel)
            old_generation = macros._tv_generation
            with macros.keyboard('tv') as second:
                self.assertIs(second, channel)
            macros.close_tv_keyboard(old_generation)
            with macros.keyboard('tv') as third:
                self.assertIs(third, channel)
            opened.assert_called_once_with('tv')

    def test_tv_direction_uses_shorter_press_and_gap(self):
        channel = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = channel
        with patch.object(macros, 'keyboard', return_value=context), patch.object(keyboard_service, '_send_code', return_value=True) as send:
            keyboard_service._send_keys({'device_type': 'tv', 'console': 'tv'}, ['right'], 0)
        self.assertEqual(send.call_args.args[:3], (channel, 79, 0))
        self.assertEqual((send.call_args.kwargs['hold'], send.call_args.kwargs['gap']), (.06, .08))


if __name__ == '__main__':
    unittest.main()
