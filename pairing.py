"""Bridge a single temporary BlueZ pairing session to the initiating browser."""
import json
import re
import secrets
import socket
import threading

import prkey
from server_wake import validate_address

ACTIVE = {'starting', 'waiting', 'code', 'confirm', 'verifying', 'closing'}


class Pairing:
    def __init__(self, endpoint=None):
        self.endpoint = endpoint
        self.lock = threading.RLock()
        self.state = {'phase':'idle'}
        self.token = None
        self.channel = None

    def active(self):
        with self.lock:
            return self.state['phase'] in ACTIVE

    def start(self, address, device_type='ps5'):
        if device_type not in ('ps5', 'tv'):
            raise ValueError('Choose a supported device type.')
        if address:
            validate_address(address)
        with self.lock:
            if self.active():
                raise ValueError('Pairing is already open. Finish it in the original tab.')
            channel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                channel.settimeout(130)
                channel.connect(self.endpoint if self.endpoint is not None else str(prkey.helper_socket("pair")))
                channel.sendall((('TV:' if device_type == 'tv' else '')+address+'\n').encode('ascii'))
            except OSError:
                channel.close()
                raise ValueError('Keyboard setup is unavailable. See the keyboard installation step.')
            self.channel = channel
            self.token = secrets.token_urlsafe(24)
            self.state = {'phase':'starting'}
            threading.Thread(target=self._listen, args=(channel,), daemon=True).start()
            return {'token':self.token, **self.state}

    def _listen(self, channel):
        result = {'phase':'error','message':'Pairing stopped. Check Bluetooth and try again.'}
        try:
            with channel, channel.makefile('rb') as stream:
                while line := stream.readline(1024):
                    event = json.loads(line)
                    phase = event['phase']
                    if phase in ('paired','error','timeout','cancelled'):
                        result = event
                        break
                    with self.lock:
                        if self.state['phase'] != 'closing' and phase in ('waiting','code','confirm','verifying'):
                            self.state = event
        except (OSError, KeyError, ValueError):
            pass
        finally:
            with self.lock:
                self.channel = None
                self.state = result

    def request(self, data):
        action = data['action']
        with self.lock:
            if action == 'start':
                return self.start(data.get('console','').strip().upper().replace('-',':'), data.get('device_type', 'ps5'))
            if not self.token or not secrets.compare_digest(self.token, data.get('token','')):
                raise ValueError('Pairing session expired. Start again.')
            if action == 'code':
                code = data.get('code','')
                if self.state['phase'] != 'code' or not re.fullmatch('[0-9]{6}', code):
                    raise ValueError('Wait for the device prompt and enter all six digits.')
                self.channel.sendall((code+'\n').encode('ascii'))
                self.state = {'phase':'verifying'}
            elif action == 'confirm':
                if self.state['phase'] != 'confirm':
                    raise ValueError('Wait for a pairing confirmation request.')
                self.channel.sendall(b'yes\n')
                self.state = {'phase':'verifying'}
            elif action == 'cancel' and self.active():
                self.state = {'phase':'closing'}
                self.channel.shutdown(socket.SHUT_WR)
            elif action not in ('status','cancel'):
                raise ValueError('Invalid pairing action.')
            return dict(self.state)


def available():
    return prkey.helper_socket("pair").is_socket()
