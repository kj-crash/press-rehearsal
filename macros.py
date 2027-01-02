"""Bounded navigation sequences for a paired Bluetooth Classic keyboard."""
import contextlib
import json
from pathlib import Path
import select
import socket
import threading
import time

import pairing
import prkey
import setup_ui

# Legacy boot macros use this compact schema. Include the verified
# PlayStation button aliases so the editor can round-trip known buttons.
KEYS = {
    'up':82, 'down':81, 'left':80, 'right':79,
    'enter':88, 'escape':41, 'backspace':42, 'pause':72,
    'triangle':58, 'square':59, 'options':60, 'create':70, 'f24':115,
}
MEDIA = [('enter',3,1), ('enter',3,1), ('up',6,1), ('right',1,1), ('enter',1,1),
         ('right',2,5), ('enter',1,1), ('down',3,1), ('right',1,5), ('enter',1,1), ('enter',2,1)]
PRESET = [dict(key=k, wait=w, count=n) for k,w,n in MEDIA]
RELIABILITY_FILE = setup_ui.DATA/'reliability.json'
BOOT_FILE = setup_ui.DATA/'macros'/'boot.json'
DEFAULT_RELIABILITY = ['enter']
lock = threading.Lock()
status = ''
active_stop = None


def reliability_keys():
    try:
        value = json.loads(RELIABILITY_FILE.read_text())
        if isinstance(value, list) and all(isinstance(key, str) and key != 'f24' for key in value):
            return value
    except (OSError, ValueError, TypeError):
        pass
    return DEFAULT_RELIABILITY.copy()


def save_reliability(keys):
    if (not isinstance(keys, list) or
            any(not isinstance(key, str) or key == 'f24' for key in keys) or
            len(set(keys)) != len(keys)):
        raise ValueError('Choose one or more supported keys, excluding F24.')
    setup_ui.DATA.mkdir(exist_ok=True, parents=True)
    tmp = RELIABILITY_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(keys) + '\n')
    tmp.replace(RELIABILITY_FILE)
    return keys


def validate(steps):
    if not isinstance(steps,list) or len(steps)>32:
        raise ValueError
    for row in steps:
        if (not isinstance(row,dict) or set(row) != {'key','count','wait'}
                or not isinstance(row['key'],str) or row['key'] not in KEYS
                or type(row['count']) != int or not 1 <= row['count'] <= 20
                or isinstance(row['wait'], bool) or not isinstance(row['wait'], (int, float))
                or not 0 <= row['wait'] <= 60):
            raise ValueError
    if sum(r['count'] for r in steps)>80 or sum(r['wait'] for r in steps)>180:
        raise ValueError
    return steps


def expand(steps):
    result, previous = [], None
    for row in validate(steps):
        for i in range(row['count']):
            key = row['key']
            if previous == key and key in reliability_keys():
                result.append((0, 'f24'))
            result.append((row['wait'] if i == 0 else 0, key))
            previous = key
    return result


def read():
    # Runtime compatibility: the wake runner still consumes legacy tap rows.
    # The editor/API use read_saved(), which has the same action schema as all
    # named macros.
    saved = read_saved()
    return [{key: row[key] for key in ('key','count','wait')}
            for row in saved if row.get('action', 'tap') == 'tap']


def _as_actions(steps):
    return [dict(row, action='tap') for row in steps]


def read_saved():
    if BOOT_FILE.exists():
        saved = json.loads(BOOT_FILE.read_text())
        return _as_actions(validate(saved)) if all('action' not in row for row in saved) else saved
    return []


def save(steps):
    # Keep the legacy save entry point on the same canonical boot file used by
    # the editor and read_saved(). Never recreate the stale macro.json path.
    validate(steps)
    BOOT_FILE.parent.mkdir(exist_ok=True, parents=True)
    path = BOOT_FILE
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(steps))
    tmp.replace(path)


def save_boot(steps):
    BOOT_FILE.parent.mkdir(exist_ok=True, parents=True)
    tmp = BOOT_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(steps, indent=2) + '\n')
    tmp.replace(BOOT_FILE)


def recovery_socket():
    return prkey.helper_socket("recover")


def supported():
    return pairing.available() and setup_ui.keyboard_status(True)['paired']


def active():
    return lock.locked()


def report():
    message = status
    return dict(steps=read(), preset=PRESET, supported=supported(), active=active(), status=message)


def recover():
    """Only installed on the dedicated Raspberry Pi UART."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(95)
        client.connect(str(recovery_socket()))
        client.sendall(b'recover\n')
        with client.makefile('rb') as reply:
            return reply.readline(32) == b'ready\n'


def control_loop(control, interrupt, done):
    # Respond to the console's keyboard protocol and report queries during waits.
    protocol = 1
    try:
        while not done.is_set():
            readers, _, _ = select.select([control,interrupt],[],[],.2)
            for channel in readers:
                data = channel.recv(1024)
                if not data or (channel is control and data == b'\x15'):
                    return
                if channel is interrupt:
                    continue
                if data == b'\x60':
                    reply = bytes([0xa0,protocol])
                elif data in (b'\x70', b'\x71'):
                    protocol = data[0] & 1
                    reply = b'\0'
                elif data[0] == 0x90 and len(data) == 2:
                    # Android HID hosts may set the keyboard idle rate when connecting.
                    reply = b'\0'
                elif data[0] in (0x41,0x49):
                    reply = bytes([0xa1])+bytes(8)
                    if data[0]==0x49 and len(data)>=3:
                        reply = reply[:1+int.from_bytes(data[-2:],'little')]
                elif data[0] == 0x52:
                    reply = b'\0'
                elif data[0] >> 4 == 1:
                    continue
                else:
                    reply = b'\x03'
                control.sendall(reply)
    except OSError:
        pass
    finally:
        done.set()
        with contextlib.suppress(OSError):
            interrupt.shutdown(socket.SHUT_RDWR)


def _connect_keyboard_channel(channel, address, port):
    try:
        channel.connect((address, port))
    except ConnectionRefusedError as exc:
        raise OSError('Device offline') from exc


@contextlib.contextmanager
def _open_keyboard(address):
    import dbus
    from keyboard_setup import HID, PATH, PROPS, ADAPTER, record, connectable
    with contextlib.ExitStack() as stack:
        try:
            bus = dbus.SystemBus(private=True)
            stack.callback(bus.close)
            adapter = dbus.Interface(bus.get_object('org.bluez',PATH),PROPS)
            local = str(adapter.Get(ADAPTER,'Address'))
            peer = bus.get_object('org.bluez',PATH+'/dev_'+address.replace(':','_'))
            if not dbus.Interface(peer,PROPS).Get('org.bluez.Device1','Bonded'):
                raise OSError('Keyboard is not paired')
            manager = dbus.Interface(bus.get_object('org.bluez','/org/bluez'),'org.bluez.ProfileManager1')
            connectable(True)
            stack.callback(lambda: connectable(False))
            manager.RegisterProfile('/prkey/Input', HID, {'ServiceRecord':record(tv=setup_ui.read().get('device_type') == 'tv'),'RequireAuthentication':True})
        except dbus.DBusException as exc:
            raise OSError('Bluetooth profile unavailable') from exc
        channels = []
        for port in (17,19):
            channel = stack.enter_context(socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET,
                                                        socket.BTPROTO_L2CAP))
            channel.settimeout(8)
            channel.setsockopt(274,4,bytes([2,0]))
            channel.bind((local,0))
            _connect_keyboard_channel(channel, address, port)
            channels.append(channel)
        done = threading.Event()
        worker = threading.Thread(target=control_loop,args=(*channels,done),daemon=True)
        worker.start()
        try:
            channel.sendall(bytes([0xa1])+bytes(8))
            if setup_ui.read().get('device_type') == 'tv':
                # Give Android's HID host time to initialize before the first key.
                if done.wait(1.0):
                    raise OSError('TV closed the keyboard connection')
            yield channel
        finally:
            done.set()
            worker.join(timeout=1)


_tv_connection_lock = threading.RLock()
_tv_connection = None
_tv_generation = 0
_tv_idle_timer = None


def close_tv_keyboard(generation=None):
    """Close the cached TV connection, unless an old idle timer fired."""
    global _tv_connection, _tv_generation, _tv_idle_timer
    with _tv_connection_lock:
        if generation is not None and generation != _tv_generation:
            return
        _tv_generation += 1
        if _tv_idle_timer is not None:
            _tv_idle_timer.cancel()
            _tv_idle_timer = None
        if _tv_connection is not None:
            context = _tv_connection[1]
            _tv_connection = None
            context.__exit__(None, None, None)


@contextlib.contextmanager
def keyboard(address, *, keep=False):
    """Keep an Android TV keyboard connected briefly between button presses."""
    global _tv_connection, _tv_generation, _tv_idle_timer
    with _tv_connection_lock:
        reuse = bool(_tv_connection and _tv_connection[0] == address)
    if setup_ui.read().get('device_type') != 'tv' and not keep and not reuse:
        with _open_keyboard(address) as channel:
            yield channel
        return
    with _tv_connection_lock:
        if _tv_idle_timer is not None:
            _tv_idle_timer.cancel()
            _tv_idle_timer = None
        _tv_generation += 1
        if _tv_connection and _tv_connection[0] != address:
            close_tv_keyboard()
        if _tv_connection is None:
            context = _open_keyboard(address)
            channel = context.__enter__()
            _tv_connection = (address, context, channel)
        try:
            yield _tv_connection[2]
        except BaseException:
            close_tv_keyboard()
            raise
        else:
            generation = _tv_generation
            _tv_idle_timer = threading.Timer(12, close_tv_keyboard, args=(generation,))
            _tv_idle_timer.daemon = True
            _tv_idle_timer.start()


def send(channel, key, fast=False, stop=None):
    def report(code):
        channel.sendall(bytes([0xa1,0,0,code,0,0,0,0,0]))
    if stop is not None and stop.is_set():
        return
    report(KEYS[key])
    try:
        hold = .20 if fast and key == 'enter' else (.50 if key == 'enter' else .05)
        if stop is None: time.sleep(hold)
        else: stop.wait(hold)
    finally:
        report(0)
        # Repeat the empty report so a missed Bluetooth packet cannot leave a
        # navigation key logically held on the PS5.
        report(0)
    if stop is None: time.sleep(.20 if fast else .25)
    else: stop.wait(.20 if fast else .25)


def stop_active():
    if active_stop is None:
        return False
    active_stop.set()
    return True


def run(config, steps, hen_loaded=False, stop=None, *, release_lock=True, on_key=None):
    global status, active_stop
    stop = stop or threading.Event()
    active_stop = stop
    attempted = False
    try:
        started = time.monotonic()
        if recovery_socket().is_socket():
            status = 'Restoring the Bluetooth keyboard…'
            if not recover():
                status = 'Bluetooth did not recover. No keys sent. Check the adapter.'
                return 'failed'
        if not steps:
            status = 'Wake sent. Keyboard ready.'
            return 'done'
        status = 'Waiting for the console to boot…'
        if stop.wait(max(0,config['delay'] - (time.monotonic() - started))):
            status = 'Macro halted.'
            return 'stopped'
        for attempt in range(1,4):
            if setup_ui.read() != config or not supported():
                status = 'Settings or pairing changed. Macro stopped.'
                return 'stopped'
            status = f'Connecting the keyboard · attempt {attempt} of 3'
            try:
                with keyboard(config['console']) as channel:
                    if any('action' in step for step in steps):
                        # Use the same action runner as named macros while
                        # keeping boot's wake/delay/connection prelude here.
                        from keyboard_service import _play_held_steps
                        # Once execution starts, never retry a failed action
                        # sequence: some inputs may already have been sent.
                        attempted = bool(steps)
                        halted = _play_held_steps(channel, steps, stop, hen_loaded, config=config)
                        if stop.is_set() or halted:
                            status = 'Boot flow halted.' if stop.is_set() else 'Boot flow stopped after the selected action.'
                            return 'stopped' if stop.is_set() else 'done'
                    else:
                        status = 'Sending macro inputs…'
                        for index,(wait,key) in enumerate(expand(steps),1):
                            if stop.wait(wait):
                                status = 'Macro halted.'
                                return 'stopped'
                            attempted = True
                            if on_key is not None:
                                on_key(key)
                            send(channel,key,fast=index >= 11,stop=stop)
                status = 'Inputs sent. Check the console screen.'
                return 'stopped' if stop.is_set() else 'done'
            except OSError:
                if attempted or attempt == 3:
                    raise
                status = 'Keyboard unavailable. Retrying in 3 seconds…'
                if stop.wait(3):
                    status = 'Macro halted.'
                    return 'stopped'
    except (ValueError, OSError):
        status = ('Input interrupted. Check the TV. No keys were repeated.' if attempted else
                  'Keyboard unavailable. No keys sent. Check pairing and Bluetooth range.')
        return 'failed'
    finally:
        active_stop = None
        if release_lock:
            lock.release()


def wake(data, hen_loaded=False, stop=None):
    global status, active_stop
    if active() or not lock.acquire(blocking=False):
        return {'message':'A boot sequence is already running.'}
    started = False
    stop = stop or threading.Event()
    active_stop = stop
    try:
        if stop.is_set():
            return {'message':'Wake stopped.'}
        from keyboard_service import CONFIG_LOCK, _macro_options, _require_macro_guard
        with CONFIG_LOCK:
            steps = read_saved()
            options = _macro_options('boot')
        _require_macro_guard(options, data)
        if stop.is_set():
            return {'message':'Wake stopped.'}
        result = setup_ui.wake(data)
        if stop.is_set():
            status = 'Boot flow halted.'
            return {'message': 'Wake request completed; boot flow halted.'}
        if result['message'] != 'Wake request accepted.':
            return result
        recovery_available = recovery_socket().is_socket()
        if not steps and not recovery_available:
            return result
        if steps and not recovery_available and not supported():
            return {'message':'Wake sent. Pair the server as a keyboard to run your macro.'}
        threading.Thread(target=run,args=(data,steps,hen_loaded,stop),daemon=True).start()
        started = True
        return {'message':'Wake sent. Preparing the keyboard.', 'running':True}
    finally:
        if not started:
            active_stop = None
            lock.release()
