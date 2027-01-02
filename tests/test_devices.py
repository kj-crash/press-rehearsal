import contextlib
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import keyboard_service as service
import setup_ui


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for name, value in [('DATA', root), ('CONFIG', root / 'setup.json')]:
            patcher = patch.object(setup_ui, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.output = patch.object(setup_ui, 'output', return_value='').start()
        self.addCleanup(patch.stopall)
        self.first = '12:34:56:78:9A:BC'
        self.second = '12:34:56:78:9A:BD'

    def save_tv(self, address):
        return setup_ui.save({'device_type':'tv', 'console':address, 'delay':20})

    def test_switch_preserves_both_profiles_and_previous_setup(self):
        self.save_tv(self.first)
        self.save_tv(self.second)
        self.assertEqual({item['id'] for item in setup_ui.devices()}, {self.first, self.second})
        self.assertEqual(setup_ui.select_device(self.first)['console'], self.first)
        self.assertEqual(setup_ui.read()['console'], self.first)
        self.assertEqual(setup_ui.select_device(self.second)['console'], self.second)

    def test_paired_tv_can_be_selected_without_overwriting_existing_profile(self):
        self.save_tv(self.first)
        self.output.return_value = f'Device {self.first} Living room TV\nDevice {self.second} SHIELD\n'
        self.assertEqual(setup_ui.select_device(self.second)['console'], self.second)
        self.assertEqual(setup_ui.select_device(self.first)['console'], self.first)

    def test_reject_unlisted_device(self):
        self.save_tv(self.first)
        with self.assertRaises(ValueError):
            setup_ui.select_device(self.second)
        self.assertEqual(setup_ui.read()['console'], self.first)

    def test_setup_write_failure_restores_active_target_and_profiles(self):
        self.save_tv(self.first)
        before_setup = setup_ui.CONFIG.read_bytes()
        profiles = setup_ui.DATA / 'devices.json'
        before_profiles = profiles.read_bytes()
        remember = setup_ui._remember_device
        calls = 0
        def fail_second(config, name=None):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError('simulated profile write failure')
            return remember(config, name)
        with patch.object(setup_ui, '_remember_device', side_effect=fail_second):
            with self.assertRaises(OSError):
                self.save_tv(self.second)
        self.assertEqual(setup_ui.CONFIG.read_bytes(), before_setup)
        self.assertEqual(profiles.read_bytes(), before_profiles)
        self.assertEqual(setup_ui.read()['console'], self.first)

    def test_switch_write_failure_restores_active_target_and_profiles(self):
        self.save_tv(self.first)
        self.save_tv(self.second)
        before_setup = setup_ui.CONFIG.read_bytes()
        profiles = setup_ui.DATA / 'devices.json'
        before_profiles = profiles.read_bytes()
        remember = setup_ui._remember_device
        calls = 0
        def fail_second(config, name=None):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError('simulated profile write failure')
            return remember(config, name)
        with patch.object(setup_ui, '_remember_device', side_effect=fail_second):
            with self.assertRaises(OSError):
                setup_ui.select_device(self.first)
        self.assertEqual(setup_ui.CONFIG.read_bytes(), before_setup)
        self.assertEqual(profiles.read_bytes(), before_profiles)
        self.assertEqual(setup_ui.read()['console'], self.second)

    def test_macro_switches_device_between_key_reports(self):
        self.save_tv(self.first)
        self.save_tv(self.second)
        config = setup_ui.select_device(self.first)
        first, second = MagicMock(), MagicMock()
        channels = {self.first:first, self.second:second}
        steps = [{'action':'tap','key':'up','wait':0},
                 {'action':'connect_device','device':self.second,'wait':0},
                 {'action':'tap','key':'enter','wait':0},
                 {'action':'disconnect_device','device':self.second,'wait':0}]
        service._validate_steps(steps)
        stop = MagicMock(spec=threading.Event)
        stop.wait.return_value = False
        stop.is_set.return_value = False
        with patch.object(service.macros, 'keyboard', side_effect=lambda address: contextlib.nullcontext(channels[address])), \
             patch.object(service.macros, 'close_tv_keyboard'), patch.object(setup_ui, 'disconnect_device') as disconnect:
            with service._MacroDeviceChannel(config) as channel:
                service._play_held_steps(channel, steps, stop, config=config)
        self.assertIn(bytes([0xA1,0,0,82,0,0,0,0,0]), [c.args[0] for c in first.sendall.call_args_list])
        self.assertIn(bytes([0xA1,0,0,40,0,0,0,0,0]), [c.args[0] for c in second.sendall.call_args_list])
        disconnect.assert_called_once_with(self.second)
        self.assertEqual(setup_ui.read()['console'], self.second)

    def test_macro_rejects_switch_with_held_key(self):
        steps = [{'action':'hold','key':'up','wait':0},
                 {'action':'connect_device','device':self.second,'wait':0}]
        with self.assertRaisesRegex(ValueError, 'Release held keys'):
            service._validate_steps(steps)


if __name__ == '__main__':
    unittest.main()
