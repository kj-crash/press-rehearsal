"""Settings and read-only readiness checks for the Pi web service."""
import ipaddress
import json
import subprocess
import threading

import console_state
import prkey
import socket
from server_wake import validate_address

DATA = prkey.data_directory()
CONFIG = DATA/'setup.json'
DEVICE_LOCK = threading.RLock()


def read():
    if CONFIG.is_file():
        return json.loads(CONFIG.read_text())
    return {'ip':'','delay':20}


def validate_delay(delay):
    if type(delay) is not int or not 1 <= delay <= 180:
        raise ValueError('Use a boot delay of 1 to 180 seconds.')
    return delay


def validate(data):
    if data.get('device_type') == 'tv':
        address = validate_address(data.get('console', '').strip().replace('-', ':').upper())
        return {'device_type': 'tv', 'ip': '', 'delay': validate_delay(data.get('delay', 20)), 'console': address}
    if data.get('device_type', 'ps5') != 'ps5':
        raise ValueError('Choose a supported device type.')
    ip = ipaddress.IPv4Address(str(data['ip']).strip())
    if not any(ip in ipaddress.ip_network(net) for net in ('192.168.0.0/16','10.0.0.0/8','172.16.0.0/12')):
        raise ValueError('Enter the local IPv4 address shown in PS5 network settings.')
    result = {'ip':str(ip),'delay':validate_delay(data['delay'])}
    for key in ('console','controller'):
        address = data.get(key,'').strip().replace('-',':').upper()
        if address:
            result[key] = validate_address(address)
    if result.get('console') and result.get('console') == result.get('controller'):
        raise ValueError('Console and controller addresses must differ.')
    return result


def save(data):
    config = validate(data)
    with DEVICE_LOCK:
        return _commit_device_change(config, read())


def save_delay(delay):
    with DEVICE_LOCK:
        current = read()
        return _commit_device_change(dict(current, delay=validate_delay(delay)), current)


def _commit_device_change(config, current, name=None):
    """Restore both files if saving a profile fails partway through."""
    paths = (CONFIG, DATA / 'devices.json')
    previous = {}
    for path in paths:
        try:
            previous[path] = path.read_bytes()
        except FileNotFoundError:
            previous[path] = None
    try:
        _remember_device(current)
        _store(config)
        _remember_device(config, name)
    except (OSError, ValueError):
        failed = False
        for path, content in previous.items():
            try:
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    path.parent.mkdir(exist_ok=True, parents=True)
                    temp = path.with_suffix('.rollback')
                    try:
                        temp.write_bytes(content)
                        temp.replace(path)
                    finally:
                        temp.unlink(missing_ok=True)
            except OSError:
                failed = True
        if failed:
            raise OSError('Device setup failed and rollback was incomplete. Check saved device settings.') from None
        raise
    return config


def _store(config):
    DATA.mkdir(exist_ok=True, parents=True)
    tmp = CONFIG.with_suffix('.tmp')
    tmp.write_text(json.dumps(config))
    tmp.replace(CONFIG)
    return config


def output(*args):
    try:
        result = subprocess.run(args, input='\n', text=True, capture_output=True, timeout=4)
        if not result.returncode:
            return result.stdout.strip()
    except (OSError,subprocess.TimeoutExpired):
        pass
    return ''


def _device_records():
    path = DATA / 'devices.json'
    if not path.exists():
        return {}
    records = json.loads(path.read_text())
    if not isinstance(records, dict):
        raise ValueError('Saved device list is invalid.')
    return records


def _remember_device(config, name=None):
    address = config.get('console')
    if not address:
        return
    records = _device_records()
    existing = records.get(address, {})
    records[address] = {'name': name or existing.get('name') or ('Android TV' if config.get('device_type') == 'tv' else 'PS5'), 'config': config}
    DATA.mkdir(exist_ok=True, parents=True)
    path = DATA / 'devices.json'
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(records))
    tmp.replace(path)


def devices():
    """List saved profiles and paired TVs available to add to a TV setup."""
    with DEVICE_LOCK:
        current = read()
        records = _device_records()
        address = current.get('console')
        if address and address not in records:
            records[address] = {'name': 'Android TV' if current.get('device_type') == 'tv' else 'PS5', 'config': current}
        paired = {}
        for line in output('bluetoothctl', 'devices', 'Paired').splitlines():
            fields = line.split(' ', 2)
            if len(fields) == 3 and fields[0] == 'Device':
                paired[fields[1].upper()] = fields[2]
        if current.get('device_type') == 'tv':
            for mac, name in paired.items():
                if mac not in records and ('tv' in name.lower() or 'shield' in name.lower()):
                    records[mac] = {'name': name, 'config': {'device_type': 'tv', 'ip': '', 'delay': 20, 'console': mac}}
        return [{'id': mac, 'name': record.get('name') or paired.get(mac, 'Device'),
                 'type': record['config'].get('device_type', 'ps5'), 'selected': mac == address,
                 'paired': mac in paired} for mac, record in records.items()]


def saved_device_config(address):
    """Inspect a saved target without changing the active keyboard connection."""
    with DEVICE_LOCK:
        record = _device_records().get(address)
        if not record:
            raise ValueError('Choose a saved device.')
        return validate(record['config'])


def select_device(address):
    address = validate_address(str(address).strip().replace('-', ':').upper())
    with DEVICE_LOCK:
        current = read()
        available = {item['id']: item for item in devices()}
        if address not in available:
            raise ValueError('Choose a saved or paired device.')
        records = _device_records()
        if address == current.get('console'):
            config = current
        elif address in records:
            config = validate(records[address]['config'])
        else:
            config = validate({'device_type':'tv', 'console':address, 'delay':20})
        return _commit_device_change(config, current, available[address]['name'])


def rename_device(address, name):
    address = validate_address(str(address).strip().replace('-', ':').upper())
    name = str(name).strip()
    if not name or len(name) > 32:
        raise ValueError('Use a device name from 1 to 32 characters.')
    with DEVICE_LOCK:
        records = _device_records()
        record = records.get(address)
        if not record:
            raise ValueError('Choose a saved device before renaming it.')
        record['name'] = name
        path = DATA / 'devices.json'
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(records))
        tmp.replace(path)
        return devices()


def disconnect_device(address):
    address = validate_address(str(address).strip().upper().replace('-', ':'))
    if 'Connected: yes' not in output('bluetoothctl', 'info', address):
        return
    try:
        result = subprocess.run(['bluetoothctl', 'disconnect', address], input='\n', text=True,
                                capture_output=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError('Could not disconnect the device.') from exc
    if result.returncode or 'Failed to disconnect' in result.stdout:
        raise ValueError('Could not disconnect the device.')


def radio_status():
    endpoint = prkey.radio_socket()
    if not endpoint:
        return {'available':False,'message':'The Bluetooth service is unavailable. Check the radio container logs.'}
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
            sock.settimeout(6)
            sock.connect(endpoint)
            sock.sendall(b'status\n')
            with sock.makefile('rb') as stream:
                return json.loads(stream.readline(1024))
    except (OSError,ValueError):
        return {'available':False,'message':'The Bluetooth service is unavailable. Check the radio container logs.'}


def check(data):
    config = validate(data)
    if prkey.radio_socket():
        return dict(power=console_state.state(config['ip']),adapter=radio_status()['message'])
    adapter = output('bluetoothctl','show')
    paired = output('bluetoothctl','devices','Paired')
    return dict(power=console_state.state(config['ip']),
                adapter=adapter.splitlines()[0] if 'Powered: yes' in adapter else 'No powered Bluetooth adapter detected',
                keyboard='Pairing helper available' if prkey.helper_socket('pair').is_socket() else 'Pairing helper unavailable',
                paired=[line.split(' ',2)[-1] for line in paired.splitlines() if line.startswith('Device ')])

def power(config):
    if config.get('device_type') == 'tv':
        return 'connected via Bluetooth' if config.get('console') and 'Connected: yes' in output('bluetoothctl','info',config['console']) else 'unknown'
    result = console_state.state(config['ip'])
    if result in ('on', 'standby') or prkey.radio_socket():
        return result
    address = config.get('console')
    if address and 'Connected: yes' in output('bluetoothctl','info',address):
        return 'connected via Bluetooth'
    return result


def wake(data):
    config = validate(data)
    if config != read():
        raise ValueError("Save your settings first.")
    if not config.get("console") or not config.get("controller"):
        raise ValueError("Enter both Bluetooth addresses first.")
    if power(config) in ("on", "connected via Bluetooth"):
        return {"message":"Your PS5 is already on."}
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
        sock.settimeout(28)
        sock.connect(prkey.radio_socket() or str(prkey.helper_socket("wake")))
        sock.sendall(json.dumps(config).encode()+b'\n')
        with sock.makefile('rb') as stream:
            return json.loads(stream.readline(1024))


def keyboard_status(available):
    config = read()
    address = config.get('console')
    adapter = output('bluetoothctl','show')
    name = next((line.split('Alias:',1)[1].strip() for line in adapter.splitlines()
                 if line.strip().startswith('Alias:')), '')
    devices = output('bluetoothctl','devices','Paired')
    consoles = []
    for line in devices.splitlines():
        fields = line.split(' ',2)
        if len(fields) == 3 and fields[0]=='Device' and fields[2].lower().startswith(('playstation 5','ps5')):
            consoles.append(fields[1])
    return dict(available=available, name=name, powered='Powered: yes' in adapter,
                paired=bool(address and f'Device {address} ' in devices),
                connected=bool(address and 'Connected: yes' in output('bluetoothctl','info',address)),
                consoles=consoles)
