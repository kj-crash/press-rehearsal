"""Single-purpose Linux Bluetooth power worker, started by systemd."""
import ctypes
import json
import re
import socket
import struct
import subprocess
import sys
import time

SOL_HCI     = 0
HCI_FILTER  = 2
EVENT_CMD_COMPLETE = 0x0E
EVENT_CMD_STATUS   = 0x0F

OGF_LINK_CTRL  = 0x01
OCF_RESET      = 0x0003
OCF_READ_BDADDR = 0x0009
OCF_CREATE_CONN = 0x0005

OGF_VENDOR       = 0x3F
OCF_WRITE_BDADDR = 0x01          # Cypress vendor command

def mac_to_bytes(mac):
    return bytes(int(b, 16) for b in reversed(mac.split(":")))

def bytes_to_mac(b):
    return ":".join(f"{x:02X}" for x in reversed(b))

def hci_cmd(ogf, ocf, plen=0, params=b""):
    return struct.pack("<BHB", 0x01, (ogf << 10) | ocf, plen) + params


# ── Raw HCI socket ─────────────────────────────────────────────────────

def open_raw_socket(device=0):
    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW,
                         socket.BTPROTO_HCI)
    addr = struct.pack("<HHH", socket.AF_BLUETOOTH, device, 0)
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    libc.bind.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int)
    libc.bind.restype = ctypes.c_int
    rc = libc.bind(sock.fileno(), addr, len(addr))
    if rc != 0:
        raise OSError(f"bind failed: rc={rc}")
    sock.setsockopt(SOL_HCI, HCI_FILTER,
                    struct.pack("<IIIH2x",
                                0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0))
    return sock

def recv_event(sock, timeout):
    sock.settimeout(timeout)
    try:
        data = sock.recv(4096)
    except socket.timeout:
        return None
    if len(data) < 3 or data[0] != 4 or len(data) != 3 + data[2]:
        return None
    return data[1], data[3:]


def command(sock, group, code, params=b""):
    packet = hci_cmd(group, code, len(params), params)
    sock.send(packet)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        event = recv_event(sock, max(.01, deadline - time.monotonic()))
        if not event or event[0] != EVENT_CMD_COMPLETE:
            continue
        payload = event[1]
        if len(payload) >= 4 and payload[1:3] == packet[1:3]:
            if payload[3]:
                raise RuntimeError(f"HCI command {packet[1:3].hex()} failed ({payload[3]:#04x})")
            return payload[4:]
    raise RuntimeError("HCI command timed out")


def hci_reset(sock):
    command(sock, 0x03, OCF_RESET)


def read_bdaddr(sock):
    address = command(sock, 0x04, OCF_READ_BDADDR)
    if len(address) != 6:
        raise RuntimeError("Invalid adapter address response")
    return bytes_to_mac(address)


def set_address(sock, address):
    command(sock, OGF_VENDOR, OCF_WRITE_BDADDR, mac_to_bytes(address))
    time.sleep(.3)
    hci_reset(sock)
    time.sleep(.3)
    if read_bdaddr(sock) != address.upper():
        raise RuntimeError("Adapter address verification failed")


def create_connection(sock, mac, timeout=6.0):
    params = mac_to_bytes(mac) + b"\xCC\x18\x02\x00\x00\x00\x01"
    sock.send(hci_cmd(OGF_LINK_CTRL, OCF_CREATE_CONN,
                      plen=len(params), params=params))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        evt = recv_event(sock, max(0.1, deadline - time.monotonic()))
        if evt is None:
            continue
        ecode, payload = evt
        if ecode == EVENT_CMD_STATUS:
            if len(payload) >= 4 and payload[2:4] == b"\x05\x04" and payload[0]:
                return payload[0], None
        if (ecode == 0x03 and len(payload) >= 11
                and payload[3:9] == mac_to_bytes(mac) and payload[9] == 1):
            return payload[0], payload[3:9]
    return None, None


def validate_address(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", value):
        raise ValueError("Enter a Bluetooth address with six pairs of hex digits.")
    if value in ("00:00:00:00:00:00","FF:FF:FF:FF:FF:FF"):
        raise ValueError("Invalid Bluetooth address.")
    return value


def wake(console, controller):
    validate_address(console)
    validate_address(controller)
    if console == controller:
        raise ValueError("Console and controller addresses must differ.")
    links = subprocess.run(["btmgmt","--index","0","con"], input="\n", check=True,
                           capture_output=True, text=True, timeout=4)
    if links.stdout.strip():
        raise RuntimeError("Bluetooth is busy. Disconnect other devices first.")
    with open_raw_socket() as sock:
        version = command(sock, 0x04, 0x0001)
        if len(version) != 8 or int.from_bytes(version[4:6], "little") not in (15,305):
            raise RuntimeError("Unsupported Bluetooth chip. Use a compatible Broadcom or Cypress adapter.")
        original = read_bdaddr(sock)
        if original in (console, controller):
            raise RuntimeError("Check the adapter address and restart Bluetooth before retrying.")
        try:
            set_address(sock, controller)
            status, _ = create_connection(sock, console)
        finally:
            set_address(sock, original)
        if status is None:
            return "No Bluetooth reply. Check the TV before retrying."
        if status:
            return f"Bluetooth returned 0x{status:02X}. Check the TV before retrying."
        return "Wake request accepted."


def main():
    try:
        request = json.loads(sys.stdin.buffer.readline(512))
        message = wake(request["console"], request["controller"])
    except (KeyError, ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        message = f"Wake failed. {error}"
    print(json.dumps({"message":message}), flush=True)


if __name__ == "__main__":
    main()
