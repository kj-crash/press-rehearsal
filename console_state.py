"""Read-only discovery for a single configured PS5."""
import ipaddress
import socket
import subprocess
import sys

CONSOLE = None
SEARCH = b'SRCH * HTTP/1.1\ndevice-discovery-protocol-version:00030010\n'


def parse(data):
    status = data.split(b'\n', 1)[0].split()
    if len(status) < 2 or status[0] != b'HTTP/1.1':
        return None
    return {b'200': 'on', b'620': 'standby'}.get(status[1])


def state(host=CONSOLE):
    if not host:
        from setup_ui import read
        host = read()['ip']
    if not host:
        return 'not configured'
    host = str(ipaddress.IPv4Address(host))
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.25)
            sock.connect((host, 9302))
            sock.send(SEARCH)
            result = parse(sock.recv(4096))
            if result:
                return result
    except OSError:
        pass
    try:
        if subprocess.run(['ping','-n','-c','1','-W','1',host],
                          capture_output=True, timeout=3).returncode == 0:
            return 'reachable'
    except (OSError, subprocess.TimeoutExpired):
        pass
    return 'off or unreachable'


if __name__ == '__main__':
    print(state(sys.argv[1] if len(sys.argv)>1 else CONSOLE))
