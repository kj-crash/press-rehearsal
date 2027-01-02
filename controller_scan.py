"""Short Bluetooth Classic inquiry. No device pairing or connection requests."""
import re
import threading
import time

ADAPTER = '/org/bluez/hci0'
DEVICE = 'org.bluez.Device1'


def candidates(objects, before):
    result = {}
    for path, interfaces in objects.items():
        info = interfaces.get(DEVICE, {})
        if not path.startswith(ADAPTER+'/dev_') or (path in before and 'RSSI' not in info):
            continue
        name = str(info.get('Name','')).strip()
        address = str(info.get('Address','')).upper()
        if not re.fullmatch(r'(?:[A-F0-9]{2}:){5}[A-F0-9]{2}',address):
            continue
        if name.casefold() not in ('dualsense wireless controller','dualsense edge wireless controller',
                                    'dualsense','dualsense edge','wireless controller'):
            continue
        result[address] = dict(address=address, model=name, source='Bluetooth')
    return result


class Scan:
    def __init__(self):
        self.stop = threading.Event()
        self.done = threading.Event()
        self.devices = {}
        self.error = ''

    def discover(self):
        try:
            import dbus
        except ImportError:
            self.error = 'Bluetooth scanning needs the Linux installer and python3-dbus. Try USB or enter the address.'
            return
        bus = dbus.SystemBus(private=True)
        try:
            adapter = dbus.Interface(bus.get_object('org.bluez',ADAPTER),'org.bluez.Adapter1')
            objects = dbus.Interface(bus.get_object('org.bluez','/'),'org.freedesktop.DBus.ObjectManager')
            before = set(objects.GetManagedObjects(timeout=3))
            adapter.SetDiscoveryFilter({'Transport':dbus.String('bredr')},timeout=3)
            adapter.StartDiscovery(timeout=4)
            try:
                deadline = time.monotonic()+18
                while time.monotonic()<deadline and not self.stop.wait(.5):
                    found = candidates(objects.GetManagedObjects(timeout=3),before)
                    self.devices = {**self.devices,**found}
            finally:
                adapter.StopDiscovery(timeout=3)
        finally:
            bus.close()

    def run(self):
        try:
            self.discover()
        except Exception:
            self.error = 'Could not scan. Check the server’s Bluetooth adapter or use USB.'
        finally:
            self.done.set()


current = None


def active():
    return current is not None and not current.done.is_set()


def request(action):
    global current
    if action not in ('start','status','stop'):
        raise ValueError
    if action == 'start' and not active():
        current = Scan()
        threading.Thread(target=current.run,daemon=True).start()
    if not current:
        return dict(devices=[],active=False)
    if action == 'stop':
        current.stop.set()
        current.done.wait(4)
    return dict(devices=list(current.devices.values()),active=active(),error=current.error)
