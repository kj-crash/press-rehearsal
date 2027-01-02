import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import ha_bridge


class ImmediateThread:
    def __init__(self, target, args=(), daemon=None):
        self.target = target
        self.args = args

    def start(self):
        self.target(*self.args)


class HomeAssistantControlsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.patches = [
            patch.object(ha_bridge.setup_ui, 'DATA', self.root),
        ]
        for item in self.patches:
            item.start()
        self.addCleanup(self.directory.cleanup)
        for item in self.patches:
            self.addCleanup(item.stop)

    def test_discovery_preserves_manifest_on_failed_publish(self):
        macro_dir = self.root / 'macros'
        macro_dir.mkdir()
        (macro_dir / 'cinema.json').write_text('[]')
        obsolete = ha_bridge.MACRO_DISCOVERY_PREFIX + 'obsolete/config'
        current = ha_bridge.MACRO_DISCOVERY_PREFIX + 'cinema/config'
        ha_bridge._save_discovery_manifest({obsolete})
        with patch.object(ha_bridge, '_publish', side_effect=OSError('offline')):
            with self.assertRaises(OSError):
                ha_bridge._sync_discovery(None)
        self.assertEqual(ha_bridge._load_discovery_manifest(), {obsolete, current})
        with patch.object(ha_bridge, '_publish') as publish:
            ha_bridge._sync_discovery(None)
        self.assertIn((None, obsolete, ''), [call.args for call in publish.call_args_list])
        self.assertEqual(ha_bridge._load_discovery_manifest(), {current})

    def test_discovery_uses_owned_identity_without_mapping(self):
        macro_dir = self.root / 'macros'
        macro_dir.mkdir()
        (macro_dir / 'cinema.json').write_text('[]')
        topic = ha_bridge.MACRO_DISCOVERY_PREFIX + 'cinema/config'
        with patch.object(ha_bridge, '_publish') as publish:
            self.assertEqual(ha_bridge._sync_discovery(None), {topic})
        records = {call.args[1]: call.args[2] for call in publish.call_args_list}
        config = json.loads(records[topic])
        self.assertEqual(config['unique_id'], ha_bridge.DISCOVERY_ID + '_macro_cinema')
        self.assertEqual(config['command_topic'], ha_bridge.COMMAND + '/macro/cinema')

    def test_boot_macro_is_discovered_as_a_regular_macro(self):
        macro_dir = self.root / 'macros'
        macro_dir.mkdir()
        (macro_dir / 'boot.json').write_text('[]')
        topic = ha_bridge.MACRO_DISCOVERY_PREFIX + 'boot/config'
        records = ha_bridge._macro_discovery()
        self.assertEqual(records[topic]['command_topic'], ha_bridge.COMMAND + '/macro/boot')

    def test_macro_discovery_refresh_and_reconnect_clear_deleted_topics(self):
        directory = self.root / 'macros'
        directory.mkdir()
        macro = directory / 'cinema.json'
        topic = ha_bridge.MACRO_DISCOVERY_PREFIX + 'cinema/config'
        with patch.object(ha_bridge, '_publish') as publish:
            previous = ha_bridge._sync_discovery(None)
            macro.write_text('[]')
            publish.reset_mock()
            previous = ha_bridge._sync_macro_discovery(None, ha_bridge._macro_discovery(), previous)
            self.assertEqual(previous, {topic})
            publish.assert_called_once()
            self.assertEqual(json.loads(publish.call_args.args[2])['unique_id'], f'{ha_bridge.DISCOVERY_ID}_macro_cinema')
            macro.unlink()
            publish.reset_mock()
            previous = ha_bridge._sync_macro_discovery(None, ha_bridge._macro_discovery(), previous)
            publish.assert_called_once_with(None, topic, '')
            self.assertEqual(previous, set())
            macro.write_text('[]')
            ha_bridge._sync_discovery(None)
            macro.unlink()
            publish.reset_mock()
            ha_bridge._sync_discovery(None)
            self.assertIn((None, topic, ''), [call.args for call in publish.call_args_list])

    def test_hen_check_and_boot_delay_use_explicit_commands(self):
        reader, writer = socket.socketpair()
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        with patch.object(ha_bridge.threading, 'Thread', ImmediateThread), \
             patch.object(ha_bridge, '_post_local') as post, \
             patch.object(ha_bridge, '_local_request') as request:
            ha_bridge._publish(writer, ha_bridge.COMMAND + '/hen_check', 'PRESS', retain=False)
            ha_bridge._read_command(reader)
            request.assert_called_once_with('hen', None, 'GET')
            ha_bridge._publish(writer, ha_bridge.COMMAND + '/boot_delay', '35', retain=False)
            ha_bridge._read_command(reader)
            post.assert_called_once_with('settings/boot-delay', {'delay': 35})
            ha_bridge._publish(writer, ha_bridge.COMMAND + '/boot_delay', '181', retain=False)
            ha_bridge._read_command(reader)
            post.assert_called_once()

    def test_macro_result_discovery_and_state_publish_only_outcome_and_name(self):
        record = ha_bridge._discovery()[f'homeassistant/sensor/{ha_bridge.DISCOVERY_ID}_macro_result/config']
        self.assertEqual(record['state_topic'], ha_bridge.MACRO_RESULT)
        self.assertEqual(record['availability_topic'], ha_bridge.BRIDGE_AVAILABILITY)
        self.assertEqual(record['value_template'], '{{ value_json.outcome }}')
        with patch.object(ha_bridge, '_macro_result', {'outcome': 'none'}), \
             patch.object(ha_bridge, '_macro_result_revision', 0), \
             patch.object(ha_bridge, '_publish') as publish:
            revision = ha_bridge._publish_macro_result(None)
            self.assertEqual(json.loads(publish.call_args.args[2]), {'outcome': 'none'})
            publish.reset_mock()
            ha_bridge.set_macro_result('sample', 'completed')
            revision = ha_bridge._publish_macro_result(None, revision)
            self.assertEqual(publish.call_args.args[1], ha_bridge.MACRO_RESULT)
            self.assertEqual(json.loads(publish.call_args.args[2]),
                             {'macro': 'sample', 'outcome': 'completed'})
            publish.reset_mock()
            self.assertEqual(ha_bridge._publish_macro_result(None, revision), revision)
            publish.assert_not_called()

    def test_discovery_includes_text_input_and_common_remote_buttons(self):
        records = ha_bridge._discovery()
        text = records[f'homeassistant/text/{ha_bridge.DISCOVERY_ID}_text/config']
        self.assertEqual(text['command_topic'], ha_bridge.COMMAND + '/text')
        self.assertEqual(text['max'], 64)
        for key in ('cross', 'circle', 'triangle', 'square', 'options', 'create', 'pause', 'space'):
            self.assertIn(f'homeassistant/button/{ha_bridge.DISCOVERY_ID}_key_' + key + '/config', records)

    def test_discovery_groups_keyboard_controls_separately_from_the_console(self):
        macro_dir = self.root / 'macros'
        macro_dir.mkdir()
        (macro_dir / 'cinema.json').write_text('[]')
        records = ha_bridge._discovery()
        self.assertEqual(ha_bridge._macro_discovery()[ha_bridge.MACRO_DISCOVERY_PREFIX + 'cinema/config'],
                         records[ha_bridge.MACRO_DISCOVERY_PREFIX + 'cinema/config'])
        groups = {}
        for config in records.values():
            groups.setdefault(config['device']['name'], {})[config['unique_id']] = config

        self.assertEqual(set(groups), {'Press Rehearsal'})

        keyboard = groups['Press Rehearsal']
        macro = keyboard[f'{ha_bridge.DISCOVERY_ID}_macro_cinema']
        self.assertEqual(macro['command_topic'], ha_bridge.COMMAND + '/macro/cinema')
        self.assertEqual(keyboard[f'{ha_bridge.DISCOVERY_ID}_boot_delay']['entity_category'], 'config')
        for entry in ('hen_status', 'hen_check', 'activity', 'error'):
            self.assertEqual(keyboard[f'{ha_bridge.DISCOVERY_ID}_' + entry]['entity_category'], 'diagnostic')

        keys = [config for identifier, config in keyboard.items() if identifier.startswith(f'{ha_bridge.DISCOVERY_ID}_key_')]
        self.assertEqual(len(keys), 19)
        self.assertTrue(all(key['device']['identifiers'] == macro['device']['identifiers'] for key in keys))
        home = keyboard[f'{ha_bridge.DISCOVERY_ID}_key_home']
        center = keyboard[f'{ha_bridge.DISCOVERY_ID}_key_control_center']
        self.assertEqual(home['name'], 'Home Screen (hold PS)')
        self.assertEqual(center['name'], 'Control Center (tap PS)')
        self.assertEqual(center['command_topic'], ha_bridge.COMMAND + '/key/control-center')

    def test_fresh_discovery_registers_only_press_rehearsal(self):
        devices = {record['device']['identifiers'][0]: record['device']['name']
                   for record in ha_bridge._discovery().values()}
        self.assertEqual(devices, {ha_bridge.DISCOVERY_ID: 'Press Rehearsal'})

    def test_no_configured_broker_leaves_mqtt_off(self):
        with patch.dict(os.environ, {'PRKEY_NOTIFY_DEVICE_ID': '112233445566'}, clear=True), \
             patch.object(ha_bridge.socket, 'create_connection') as connect:
            ha_bridge.run()
            self.assertFalse(ha_bridge.notifications_configured())
            with self.assertRaisesRegex(OSError, 'No MQTT broker'):
                ha_bridge._connect()
            connect.assert_not_called()

    def test_bridge_connect_registers_retained_offline_will_and_accepts_fragmented_connack(self):
        class Socket:
            def __init__(self):
                self.response = iter([b'\x20', b'\x02', b'\x00', b'\x00'])
                self.sent = b''
            def settimeout(self, timeout): pass
            def sendall(self, data): self.sent += data
            def recv(self, size): return next(self.response, b'')
            def close(self): pass
        with patch.dict(os.environ, {'PRKEY_MQTT_HOST': 'broker.example'}, clear=True):
            bridge = Socket()
            with patch.object(ha_bridge.socket, 'create_connection', return_value=bridge):
                self.assertIs(ha_bridge._connect(), bridge)
            variable = bridge.sent[2:]
            self.assertEqual(variable[:8], b'\x00\x04MQTT\x04\x26')
            self.assertIn(ha_bridge._field(ha_bridge.BRIDGE_AVAILABILITY) + ha_bridge._field('offline'), variable)
            notify = Socket()
            with patch.object(ha_bridge.socket, 'create_connection', return_value=notify):
                ha_bridge._connect('notification-session')
            self.assertEqual(notify.sent[2:10], b'\x00\x04MQTT\x04\x02')
            self.assertNotIn(ha_bridge._field(ha_bridge.BRIDGE_AVAILABILITY), notify.sent)

    def test_fragmented_mqtt_header_does_not_drop_command(self):
        reader, writer = socket.socketpair()
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        class FragmentedReader:
            def recv(self, length): return reader.recv(min(1, length))
        with patch.object(ha_bridge.threading, 'Thread', ImmediateThread), \
             patch.object(ha_bridge, '_post_local') as post:
            ha_bridge._publish(writer, ha_bridge.COMMAND + '/halt', 'PRESS', retain=False)
            ha_bridge._read_command(FragmentedReader())
            post.assert_called_once_with('macros/stop')

    def test_bridge_sends_keepalive_even_under_continuous_incoming_traffic(self):
        class Packet:
            def __init__(self): self.sent = []
            def sendall(self, data): self.sent.append(data)
            def close(self): pass
        packet, stop = Packet(), threading.Event()
        clock = iter(range(1000))
        reads = []
        def incoming(_):
            reads.append(True)
            if len(reads) == 30: stop.set()
        with patch.dict(os.environ, {'PRKEY_MQTT_HOST': 'broker.example'}, clear=True), \
             patch.object(ha_bridge, '_connect', return_value=packet), \
             patch.object(ha_bridge, '_subscribe'), patch.object(ha_bridge, '_sync_discovery', return_value=set()), \
             patch.object(ha_bridge, '_publish'), patch.object(ha_bridge, '_macro_discovery', return_value={}), \
             patch.object(ha_bridge, '_read_command', side_effect=incoming), \
             patch.object(ha_bridge.select, 'select', return_value=([packet], [], [])), \
             patch.object(ha_bridge.time, 'monotonic', side_effect=lambda: next(clock)):
            ha_bridge.run(stop)
        self.assertIn(b'\xc0\x00', packet.sent)

    def test_bridge_closes_socket_if_publishing_offline_fails(self):
        class Packet:
            closed = False
            def close(self): self.closed = True
        packet = Packet()
        stop = threading.Event()
        def stop_retry(_):
            stop.set()
            return True
        with patch.dict(os.environ, {'PRKEY_MQTT_HOST': 'broker.example'}, clear=True), \
             patch.object(ha_bridge, '_connect', return_value=packet), \
             patch.object(ha_bridge, '_subscribe'), \
             patch.object(ha_bridge, '_sync_discovery', side_effect=OSError('disconnected')), \
             patch.object(ha_bridge, '_publish', side_effect=OSError('disconnected')), \
             patch.object(stop, 'wait', side_effect=stop_retry):
            ha_bridge.run(stop)
        self.assertTrue(packet.closed)

    def test_notification_needs_broker_and_valid_payload_device_id(self):
        with patch.dict(os.environ, {'PRKEY_MQTT_HOST': 'broker.example', 'PRKEY_NOTIFY_DEVICE_ID': '112233445566'},
                        clear=True):
            self.assertTrue(ha_bridge.notifications_configured())
            os.environ['PRKEY_MQTT_HOST'] = ' '
            self.assertFalse(ha_bridge.notifications_configured())
            os.environ['PRKEY_MQTT_HOST'] = 'new-broker.example'
            self.assertEqual(ha_bridge.mqtt_host(), 'new-broker.example')

    def test_entity_id_migration_preserves_custom_macro_id_with_new_mqtt_identifiers(self):
        macro_dir = self.root / 'macros'
        macro_dir.mkdir()
        (macro_dir / 'cinema.json').write_text('[]')
        (self.root / 'prkey-entity-ids.json').write_text(json.dumps({
            'macro_cinema': 'button.favorite_movie_macro', 'activity': 'button.wrong_domain',
        }))
        records = ha_bridge._discovery()
        macro = records[ha_bridge.MACRO_DISCOVERY_PREFIX + 'cinema/config']
        self.assertEqual(macro['default_entity_id'], 'button.favorite_movie_macro')
        self.assertEqual(macro['unique_id'], f'{ha_bridge.DISCOVERY_ID}_macro_cinema')
        self.assertTrue(macro['command_topic'].startswith('prkey/'))
        self.assertNotIn('default_entity_id',
                         records[f'homeassistant/sensor/{ha_bridge.DISCOVERY_ID}_activity/config'])

    def test_macro_command_runs_and_retained_commands_are_ignored(self):
        reader, writer = socket.socketpair()
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        with patch.object(ha_bridge.threading, 'Thread', ImmediateThread), \
             patch.object(ha_bridge, '_run_macro') as run:
            topic = ha_bridge.COMMAND + '/macro/cinema'
            ha_bridge._publish(writer, topic, 'PRESS', retain=True)
            ha_bridge._read_command(reader)
            run.assert_not_called()
            ha_bridge._publish(writer, topic, 'PRESS', retain=False)
            ha_bridge._read_command(reader)
            run.assert_called_once_with('cinema')

    def test_unrelated_mqtt_topics_do_not_trigger_commands(self):
        reader, writer = socket.socketpair()
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        with patch.object(ha_bridge.threading, 'Thread', ImmediateThread), \
             patch.object(ha_bridge, '_run_macro') as run:
            ha_bridge._publish(writer, 'unrelated/device/macro/cinema', 'PRESS', retain=False)
            ha_bridge._read_command(reader)
            run.assert_not_called()

    def test_text_input_dispatches_plain_payload_and_ignores_retained(self):
        reader, writer = socket.socketpair()
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        with patch.object(ha_bridge.threading, 'Thread', ImmediateThread), \
             patch.object(ha_bridge, '_post_local') as post:
            ha_bridge._publish(writer, ha_bridge.COMMAND + '/text', 'Hello PS5', retain=False)
            ha_bridge._read_command(reader)
            post.assert_called_once_with('text', {'text': 'Hello PS5'})
            post.reset_mock()
            ha_bridge._publish(writer, ha_bridge.COMMAND + '/text', 'Ignored', retain=True)
            ha_bridge._read_command(reader)
            post.assert_not_called()

    def test_optional_ps5_notification_publishes_nonretained_utf8(self):
        with patch.dict(os.environ, {"PRKEY_NOTIFY_DEVICE_ID": ""}), \
             patch.object(ha_bridge, '_connect') as connect:
            with self.assertRaisesRegex(ValueError, 'not configured'):
                ha_bridge.send_notification('', 'Hello')
            connect.assert_not_called()
        with patch.dict(os.environ, {"PRKEY_NOTIFY_DEVICE_ID": "aabbccddeeff"}), \
             patch.object(ha_bridge, '_connect') as connect, \
             patch.object(ha_bridge, '_publish') as publish:
            for message in ('', '🍿' * 65, 'x\tmessage'):
                with self.subTest(message=message), self.assertRaises(ValueError):
                    ha_bridge.send_notification('', message)
            connect.assert_not_called()
            ha_bridge.send_notification('Movie', 'Ready 🍿')
            packet, topic, payload = publish.call_args.args
            self.assertEqual(packet, connect.return_value.__enter__.return_value)
            self.assertEqual(topic, 'ps5/aabbccddeeff/command/notify')
            self.assertEqual(json.loads(payload), {'title': 'Movie', 'message': 'Ready 🍿'})
            self.assertIn('🍿', payload)
            self.assertEqual(publish.call_args.kwargs, {'retain': False})

    def test_macro_and_halt_dispatch_ignore_retired_quick_commands(self):
        reader, writer = socket.socketpair()
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        with patch.object(ha_bridge.threading, 'Thread', ImmediateThread), \
             patch.object(ha_bridge, '_post_local') as post:
            for suffix, retain in [('quick/old', False), ('macro/cinema', True),
                                   ('macro/cinema', False), ('halt', False)]:
                ha_bridge._publish(writer, ha_bridge.COMMAND + '/' + suffix, 'PRESS', retain=retain)
                ha_bridge._read_command(reader)
        self.assertEqual([call.args for call in post.call_args_list],
                         [('macros/cinema/run',), ('macros/stop',)])


if __name__ == '__main__':
    unittest.main()
