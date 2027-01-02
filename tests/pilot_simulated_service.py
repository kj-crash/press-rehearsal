"""Pilot-only service launcher with an observable fake HID and isolated probe.

This is not a production adapter or an OS network sandbox. The exercised TCP
probe calls socket.create_connection, which this adapter restricts to the
reserved fixture address and redirects to loopback. Power observation and
Bluetooth command output are simulated to prevent background UI polling from
reaching a real device. Other direct sockets, ping and network paths are not
confined by this hook. HID reports go to a separate Unix datagram observer.
"""
import contextlib
import os
from pathlib import Path
import socket
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import keyboard_service
import macros

real_connect = socket.create_connection
fixture_port = int(os.environ['PILOT_PROBE_PORT'])
observer = os.environ['PILOT_HID_OBSERVER']


def fixture_connect(address, *args, **kwargs):
    if address != ('10.254.254.254', fixture_port):
        raise OSError('Pilot blocked an unexpected network probe')
    return real_connect(('127.0.0.1', fixture_port), *args, **kwargs)


@contextlib.contextmanager
def simulated_keyboard(address, **kwargs):
    if address != '02:00:00:00:00:01':
        raise ValueError('Pilot blocked an unexpected keyboard target')
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
        channel.connect(observer)
        yield channel


socket.create_connection = fixture_connect
macros.keyboard = simulated_keyboard
keyboard_service.setup_ui.power = lambda config: 'on'
keyboard_service.setup_ui.output = lambda *args: ''
keyboard_service.main()
