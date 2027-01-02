"""One short pairing window on the dedicated Linux keyboard adapter."""
import contextlib
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

HID = '00001124-0000-1000-8000-00805f9b34fb'
AGENT = 'org.bluez.Agent1'
PROPS = 'org.freedesktop.DBus.Properties'
ADAPTER = 'org.bluez.Adapter1'
PATH = '/org/bluez/hci0'
AGENT_PATH = '/prkey/KeyboardAgent'
KEYBOARD_NAME = 'Press Rehearsal Keyboard'


def emit(phase, **fields):
    print(json.dumps(dict(phase=phase, **fields)), flush=True)


def connectable(enabled):
    subprocess.run(['/usr/bin/btmgmt','--index','0','connectable','on' if enabled else 'off'],
                   input=b'', stdout=subprocess.DEVNULL, timeout=5, check=True)


def reject():
    raise dbus.DBusException('Cancelled',name='org.bluez.Error.Rejected')


def record(tv=False):
    descriptor = ('05010906a101050719e029e715002501750195088102'
                  '950175088101950575010508190129059102950175039101'
                  + ('950675081500268100050719002a81008100c0' if tv else
                     '95067508150025650507190029658100c0'))
    def seq(items):
        return '<sequence>' + items + '</sequence>'

    def num(n, tag='uint16'):
        return f'<{tag} value="0x{n:04x}"/>'

    def protocol(psm):
        return seq(seq(num(0x100,'uuid') + num(psm)) + seq(num(0x11,'uuid')))

    fields = {
        1: seq(num(0x1124,'uuid')), 4: protocol(17), 5: seq(num(0x1002,'uuid')),
        6: seq(num(0x656e)+num(106)+num(256)),
        9: seq(seq(num(0x1124,'uuid')+num(0x0101))), 13: seq(protocol(19)),
        0x100: f'<text value="{KEYBOARD_NAME}"/>',
        0x200: num(0x100), 0x201: num(0x111), 0x202: num(0x40,'uint8'),
        0x203: num(0,'uint8'), 0x204: '<boolean value="true"/>',
        0x205: '<boolean value="false"/>',
        0x206: seq(seq(num(0x22,'uint8')+f'<text encoding="hex" value="{descriptor}"/>')),
        0x207: seq(seq(num(0x409)+num(0x100))),
        0x209: '<boolean value="true"/>', 0x20b: num(0x101),
        0x20d: '<boolean value="true"/>', 0x20e: '<boolean value="true"/>',
    }
    return '<record>'+''.join(f'<attribute id="0x{i:04x}">{v}</attribute>'
                              for i,v in sorted(fields.items()))+'</record>'


class Agent(dbus.service.Object):
    def __init__(self, bus, expected, loop):
        super().__init__(bus, AGENT_PATH)
        self.expected = expected
        self.loop = loop
        self.peer = None
        self.submitted = False
        self.outcome = 'timeout'
        self.listeners = []
        self.channels = []

    def finish(self, outcome):
        self.outcome = outcome
        self.loop.quit()
        return False

    def check(self, peer):
        if not re.fullmatch(PATH + r'/dev_[0-9A-F]{2}(?:_[0-9A-F]{2}){5}', str(peer)):
            reject()
        address = str(peer).split('/dev_')[1].replace('_',':')
        if (self.expected and address != self.expected) or (self.peer and peer != self.peer):
            reject()
        return address

    @dbus.service.method(AGENT, in_signature='o', out_signature='u')
    def RequestPasskey(self, peer):
        address = self.check(peer)
        if self.submitted:
            reject()
        self.peer = str(peer)
        emit('code', address=address)
        if not select.select([sys.stdin],[],[],25)[0]:
            self.finish('timeout')
            reject()
        value = sys.stdin.buffer.readline(8)
        if not re.fullmatch(rb'[0-9]{6}\n', value):
            self.finish('cancelled')
            reject()
        self.submitted = True
        return dbus.UInt32(int(value))

    @dbus.service.method(AGENT, in_signature='os', out_signature='')
    def AuthorizeService(self, peer, service):
        self.check(peer)
        if service != HID or not self.submitted:
            reject()

    @dbus.service.method(AGENT, in_signature='o', out_signature='')
    def RequestAuthorization(self, peer):
        address = self.check(peer)
        if not self.expected:
            emit('confirm', address=address)
            if not select.select([sys.stdin], [], [], 25)[0] or sys.stdin.buffer.readline(8) != b'yes\n':
                self.finish('cancelled')
                reject()
        self.peer = str(peer)
        self.submitted = True

    @dbus.service.method(AGENT, in_signature='', out_signature='')
    def Cancel(self):
        self.finish('cancelled')

    @dbus.service.method(AGENT, in_signature='', out_signature='')
    def Release(self):
        self.finish('cancelled')

    def changed(self, interface, values, invalidated, path=None):
        if interface == 'org.bluez.Device1' and self.submitted and str(path) == self.peer:
            if values.get('Bonded') or values.get('Paired'):
                GLib.timeout_add(1500, self.finish, 'paired')

    def accept(self, listener, flags):
        channel, (address, _) = listener.accept()
        if self.submitted and self.peer == PATH+'/dev_'+address.replace(':','_'):
            self.channels.append(channel)
        else:
            channel.close()
        return True

    def advertise_keyboard(self, bus, address, tv=False):
        for port in (17,19):
            listener = socket.socket(socket.AF_BLUETOOTH,socket.SOCK_SEQPACKET,socket.BTPROTO_L2CAP)
            self.listeners.append(listener)
            listener.setsockopt(274,4,bytes([2,0]))
            listener.bind((address,port))
            listener.listen(2)
            GLib.io_add_watch(listener,GLib.IO_IN,self.accept)
        manager = dbus.Interface(bus.get_object('org.bluez','/org/bluez'),'org.bluez.ProfileManager1')
        manager.RegisterProfile('/prkey/Keyboard', HID, {'ServiceRecord':record(tv=tv),'RequireAuthentication':True})


def main():
    if not select.select([sys.stdin],[],[],4)[0]:
        return
    expected = sys.stdin.buffer.readline(24).decode('ascii').strip()
    tv = expected.startswith('TV:')
    if tv:
        expected = expected[3:]
    if expected and not re.fullmatch(r'[0-9A-F]{2}(?::[0-9A-F]{2}){5}', expected):
        raise ValueError('Invalid PS5 address.')
    DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    adapter = dbus.Interface(bus.get_object('org.bluez',PATH),PROPS)
    info = adapter.GetAll(ADAPTER)
    if not info['Powered'] or info['Pairable'] or info['Discoverable']:
        raise ValueError('Power on Bluetooth and close any other pairing window first.')
    if info['Alias'] not in (KEYBOARD_NAME, 'Press Rehearsal Keyboard', 'Pi Navigation Keys'):
        raise ValueError('Enable the dedicated keyboard profile first.')
    loop = GLib.MainLoop()
    agent = Agent(bus,expected,loop)
    if not os.getenv('PRKEY_EXISTING_KEYBOARD'):
        agent.advertise_keyboard(bus,str(info['Address']),tv=tv)
    manager = dbus.Interface(bus.get_object('org.bluez','/org/bluez'),'org.bluez.AgentManager1')
    manager.RegisterAgent(AGENT_PATH,'KeyboardOnly')
    manager.RequestDefaultAgent(AGENT_PATH)
    bus.add_signal_receiver(agent.changed, signal_name='PropertiesChanged',
                            dbus_interface=PROPS, path_keyword='path')
    GLib.timeout_add_seconds(110,agent.finish,'timeout')
    GLib.io_add_watch(0, GLib.IO_IN | GLib.IO_HUP,lambda *_:agent.finish('cancelled'))
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT,signal.SIGTERM,agent.finish,'cancelled')
    try:
        connectable(True)
        for key in ('Pairable','Discoverable'):
            adapter.Set(ADAPTER,key,dbus.Boolean(True))
        emit('waiting',name=str(info['Alias']))
        loop.run()
    finally:
        for key in ('Discoverable','Pairable'):
            with contextlib.suppress(dbus.DBusException):
                adapter.Set(ADAPTER,key,dbus.Boolean(False))
        with contextlib.suppress(dbus.DBusException):
            manager.UnregisterAgent(AGENT_PATH)
        connectable(False)
    if agent.outcome == 'paired':
        emit('paired',address=agent.check(agent.peer))
    else:
        emit(agent.outcome)


if __name__ == '__main__':
    try:
        main()
    except ValueError as exc:
        emit('error',message=str(exc))
    except (dbus.DBusException, OSError, subprocess.SubprocessError) as err:
        print("Pairing setup:",type(err).__name__,getattr(err,'errno',None),file=sys.stderr)
        emit('error',message='Could not open the Bluetooth keyboard. Check the dedicated adapter and service.')
