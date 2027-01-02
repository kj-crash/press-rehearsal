"""MQTT discovery and controls for Press Rehearsal."""
from __future__ import annotations

import json
import tempfile
import os
import select
import re
import secrets
import socket
import struct
import threading
import time
from datetime import datetime, timezone
import urllib.error
import urllib.parse
import urllib.request

import macros
import prkey
import setup_ui

INSTANCE_ID = os.environ.get("PRKEY_INSTANCE_ID") or "default"
if not re.fullmatch(r"[a-z0-9_-]{1,48}", INSTANCE_ID):
    raise ValueError("PRKEY_INSTANCE_ID must use 1–48 lowercase letters, digits, underscores or hyphens.")
ROOT = f"prkey/{INSTANCE_ID}"
COMMAND = ROOT + "/cmd"
DISCOVERY_ID = f"prkey_{INSTANCE_ID}"
MACRO_DISCOVERY_PREFIX = f"homeassistant/button/{DISCOVERY_ID}_macro_"
BRIDGE_AVAILABILITY = ROOT + "/availability"
HEN_STATE = ROOT + "/state/hen"
ACTIVITY = ROOT + "/state/activity"
ERROR = ROOT + "/state/error"
MACRO_RESULT = ROOT + "/state/macro_result"
BOOT_DELAY = ROOT + "/state/boot_delay"
_hen_lock = threading.Lock()
_hen_revision = 0
_bridge_lock = threading.Lock()
_bridge_revision = 0
_activity = "Idle"
_error = ""
_macro_result_revision = 0
_macro_result = {"outcome": "none"}
try:
    _hen_config = json.loads((setup_ui.DATA / "hen-settings.json").read_text())
    _hen_initial = "unknown" if _hen_config.get("enabled") is True else "disabled"
except (OSError, ValueError, AttributeError):
    _hen_initial = "disabled"
_hen_value = {"status": _hen_initial, "checked_at": None}
def power_status():
    """Check the configured target directly; an unresponsive target is unknown."""
    try:
        return setup_ui.power(setup_ui.read())
    except (OSError, ValueError, KeyError):
        return 'unknown'


def set_hen_status(status: str) -> None:
    global _hen_revision, _hen_value
    with _hen_lock:
        _hen_value = {"status": status, "checked_at": datetime.now(timezone.utc).isoformat()}
        _hen_revision += 1


def hen_status() -> dict:
    """Return the last HEN probe without performing a new network check."""
    with _hen_lock:
        return dict(_hen_value)


def set_activity(message: str) -> None:
    global _bridge_revision, _activity
    with _bridge_lock:
        _activity = str(message)
        _bridge_revision += 1


def set_error(message: str) -> None:
    global _bridge_revision, _error
    with _bridge_lock:
        _error = str(message)
        _bridge_revision += 1


def set_macro_result(name: str, outcome: str) -> None:
    global _macro_result_revision, _macro_result
    with _bridge_lock:
        _macro_result = {"macro": name, "outcome": outcome}
        _macro_result_revision += 1


def _publish_macro_result(packet, published_revision=None):
    with _bridge_lock:
        revision, result = _macro_result_revision, _macro_result
    if revision != published_revision:
        _publish(packet, MACRO_RESULT, json.dumps(result, separators=(",", ":")))
    return revision


def _remaining(length: int) -> bytes:
    out = bytearray()
    while True:
        digit = length % 128
        length //= 128
        if length:
            digit |= 0x80
        out.append(digit)
        if not length:
            return bytes(out)


def _field(value: str) -> bytes:
    encoded = value.encode()
    return struct.pack(">H", len(encoded)) + encoded


def _publish(packet: socket.socket, topic: str, payload: str, retain: bool = True) -> None:
    body = _field(topic) + payload.encode()
    packet.sendall(bytes([0x31 if retain else 0x30]) + _remaining(len(body)) + body)


def _subscribe(packet: socket.socket, topic: str, packet_id: int = 1) -> None:
    body = struct.pack(">H", packet_id) + _field(topic) + b"\x00"
    packet.sendall(b"\x82" + _remaining(len(body)) + body)


def mqtt_host():
    return os.environ.get("PRKEY_MQTT_HOST", "").strip()


def _receive_exact(packet, length):
    data = bytearray()
    while len(data) < length:
        chunk = packet.recv(length - len(data))
        if not chunk:
            raise OSError("MQTT connection closed")
        data.extend(chunk)
    return bytes(data)


def _connect(client_id=None) -> socket.socket:
    bridge_session = client_id is None
    client_id = client_id or f"prkey-{INSTANCE_ID}"
    host = mqtt_host()
    if not host:
        raise OSError("No MQTT broker is configured.")
    port = int(os.environ.get("PRKEY_MQTT_PORT", "1883"))
    username = os.environ.get("PRKEY_MQTT_USERNAME", "")
    password = os.environ.get("PRKEY_MQTT_PASSWORD", "")
    flags = 0x02
    payload = _field(client_id)
    if bridge_session:
        # A retained will clears the online state even if the process or host
        # disappears before the normal shutdown publish can run.
        flags |= 0x04 | 0x20
        payload += _field(BRIDGE_AVAILABILITY) + _field("offline")
    if username:
        flags |= 0x80
        payload += _field(username)
    if password:
        flags |= 0x40
        payload += _field(password)
    variable = _field("MQTT") + bytes([4, flags]) + struct.pack(">H", 30)
    packet = socket.create_connection((host, port), timeout=8)
    packet.settimeout(8)
    try:
        packet.sendall(bytes([0x10]) + _remaining(len(variable) + len(payload)) + variable + payload)
        response = _receive_exact(packet, 4)
        if response[:2] != b'\x20\x02' or response[3] != 0:
            raise OSError("MQTT broker refused the Press Rehearsal connection")
    except (OSError, ValueError):
        packet.close()
        raise
    return packet


def notification_device_id():
    device_id = os.getenv("PRKEY_NOTIFY_DEVICE_ID", "").strip().lower()
    return device_id if re.fullmatch(r"[0-9a-f]{12}", device_id) else None


def notifications_configured():
    return bool(mqtt_host() and notification_device_id())


def _publish_notification(topic, payload):
    # Use a separate short-lived session so an HTTP request can't take over the bridge.
    with _connect("prkey-notify-" + secrets.token_hex(5)) as packet:
        _publish(packet, topic, payload, retain=False)


def send_notification(title, message):
    device_id = notification_device_id()
    if not device_id:
        raise ValueError("PS5 notifications are not configured.")
    fields = {}
    for name, value, limit in (("title", title, 64), ("message", message, 256)):
        if not isinstance(value, str):
            raise ValueError(f"Notification {name} must be text.")
        value = value.strip()
        try:
            valid = len(value.encode("utf-8")) <= limit
        except UnicodeEncodeError:
            valid = False
        if not valid or any((ord(c) < 32 and c != "\n") or ord(c) == 127 for c in value):
            raise ValueError(f"Notification {name} must be valid text up to {limit} UTF-8 bytes.")
        fields[name] = value
    if not fields["message"]:
        raise ValueError("Enter a notification message.")
    _publish_notification(f"ps5/{device_id}/command/notify", json.dumps(fields, ensure_ascii=False))


def _keyboard_device():
    identifier = DISCOVERY_ID
    return {"identifiers": [identifier], "name": "Press Rehearsal",
            "manufacturer": "Press Rehearsal", "model": "Linux bridge"}


def _discovery() -> dict[str, dict[str, object]]:
    device = _keyboard_device()
    records = {
        f"homeassistant/sensor/{DISCOVERY_ID}_hen/config": {
            "name": "HEN status", "state_topic": HEN_STATE, "value_template": "{{ value_json.status }}",
            "json_attributes_topic": HEN_STATE, "icon": "mdi:shield-check",
            "unique_id": f"{DISCOVERY_ID}_hen_status", "device": device,
            "availability_topic": BRIDGE_AVAILABILITY, "entity_category": "diagnostic",
        },
        f"homeassistant/sensor/{DISCOVERY_ID}_activity/config": {
            "name": "Activity", "state_topic": ACTIVITY, "icon": "mdi:progress-clock",
            "unique_id": f"{DISCOVERY_ID}_activity", "device": device, "availability_topic": BRIDGE_AVAILABILITY,
            "entity_category": "diagnostic",
        },
        f"homeassistant/sensor/{DISCOVERY_ID}_error/config": {
            "name": "Last error", "state_topic": ERROR, "icon": "mdi:alert-circle-outline",
            "unique_id": f"{DISCOVERY_ID}_error", "device": device, "availability_topic": BRIDGE_AVAILABILITY,
            "entity_category": "diagnostic",
        },
        f"homeassistant/sensor/{DISCOVERY_ID}_macro_result/config": {
            "name": "Last macro result", "state_topic": MACRO_RESULT,
            "value_template": "{{ value_json.outcome }}", "json_attributes_topic": MACRO_RESULT,
            "icon": "mdi:playlist-check", "unique_id": f"{DISCOVERY_ID}_macro_result",
            "device": device, "availability_topic": BRIDGE_AVAILABILITY,
        },
        f"homeassistant/button/{DISCOVERY_ID}_hen_check/config": {
            "name": "Check HEN status", "command_topic": COMMAND + "/hen_check", "payload_press": "PRESS",
            "icon": "mdi:shield-search", "unique_id": f"{DISCOVERY_ID}_hen_check", "device": device,
            "availability_topic": BRIDGE_AVAILABILITY, "entity_category": "diagnostic",
        },
        f"homeassistant/button/{DISCOVERY_ID}_halt/config": {
            "name": "Stop keyboard actions", "command_topic": COMMAND + "/halt", "payload_press": "PRESS",
            "icon": "mdi:stop-circle-outline", "unique_id": f"{DISCOVERY_ID}_halt", "device": device,
            "availability_topic": BRIDGE_AVAILABILITY,
        },
        f"homeassistant/text/{DISCOVERY_ID}_text/config": {
            "name": "Send text", "command_topic": COMMAND + "/text",
            "min": 1, "max": 64, "mode": "text", "icon": "mdi:form-textbox",
            "unique_id": f"{DISCOVERY_ID}_text", "device": device,
            "availability_topic": BRIDGE_AVAILABILITY,
        },
        f"homeassistant/button/{DISCOVERY_ID}_power_only/config": {
            "name": "Power on only", "command_topic": COMMAND + "/power_only", "payload_press": "PRESS",
            "icon": "mdi:power", "unique_id": f"{DISCOVERY_ID}_power_only", "device": device,
            "availability_topic": BRIDGE_AVAILABILITY,
        },
        f"homeassistant/button/{DISCOVERY_ID}_power_flow/config": {
            "name": "Power on and run boot macro", "command_topic": COMMAND + "/power_flow", "payload_press": "PRESS",
            "icon": "mdi:play-circle", "unique_id": f"{DISCOVERY_ID}_power_flow", "device": device,
            "availability_topic": BRIDGE_AVAILABILITY,
        },
    }
    for key, label, icon in (("up", "D-pad Up", "mdi:arrow-up-bold"), ("down", "D-pad Down", "mdi:arrow-down-bold"),
                             ("left", "D-pad Left", "mdi:arrow-left-bold"), ("right", "D-pad Right", "mdi:arrow-right-bold"),
                             ("enter", "Enter", "mdi:keyboard-return"), ("escape", "Back (Esc)", "mdi:keyboard-esc"),
                             ("backspace", "Backspace", "mdi:backspace-outline"),
                             ("cross", "Cross", "mdi:close"), ("circle", "Circle", "mdi:circle-outline"),
                             ("triangle", "Triangle", "mdi:triangle-outline"), ("square", "Square", "mdi:square-outline"),
                             ("options", "Options", "mdi:dots-horizontal"), ("create", "Create", "mdi:pencil-outline"),
                             ("pause", "PS button (Pause key)", "mdi:pause-circle-outline"),
                             ("space", "Space", "mdi:keyboard-space"), ("tab", "Tab", "mdi:keyboard-tab"),
                             ("delete", "Delete", "mdi:backspace"),
                             ("home", "Home Screen (hold PS)", "mdi:home-outline"),
                             ("control-center", "Control Center (tap PS)", "mdi:controller")):
        records[f"homeassistant/button/{DISCOVERY_ID}_key_{key.replace('-', '_')}/config"] = {
            "name": label, "command_topic": COMMAND + "/key/" + key, "payload_press": "PRESS",
            "icon": icon, "unique_id": f"{DISCOVERY_ID}_key_" + key.replace('-', '_'), "device": device,
            "availability_topic": BRIDGE_AVAILABILITY,
        }
    records[f"homeassistant/number/{DISCOVERY_ID}_boot_delay/config"] = {
        "name": "Boot delay", "command_topic": COMMAND + "/boot_delay", "state_topic": BOOT_DELAY,
        "value_template": "{{ value }}", "min": 1, "max": 180, "step": 1, "mode": "box",
        "unit_of_measurement": "s", "icon": "mdi:timer-outline", "unique_id": f"{DISCOVERY_ID}_boot_delay",
        "device": device, "availability_topic": BRIDGE_AVAILABILITY, "entity_category": "config",
    }
    records.update(_macro_discovery(device))
    return _apply_entity_ids(records)


def _macro_discovery(device=None):
    if device is None:
        device = _keyboard_device()
    macro_dir = setup_ui.DATA / "macros"
    names = {path.stem for path in macro_dir.glob("*.json")
             if not path.name.endswith(".meta.json") and path.is_file()}
    records = {}
    for name in sorted(names):
        safe = urllib.parse.quote(name, safe="")
        records[f"{MACRO_DISCOVERY_PREFIX}{name}/config"] = {
            "name": f"Run {name}", "command_topic": f"{COMMAND}/macro/{safe}",
            "payload_press": "PRESS", "icon": "mdi:play-circle",
            "unique_id": f"{DISCOVERY_ID}_macro_{name}",
            "device": device, "availability_topic": BRIDGE_AVAILABILITY,
        }
    return _apply_entity_ids(records)


def _apply_entity_ids(records):
    try:
        overrides = json.loads((setup_ui.DATA / "prkey-entity-ids.json").read_text())
    except (OSError, ValueError):
        return records
    if not isinstance(overrides, dict):
        return records
    prefix = DISCOVERY_ID + "_"
    for topic, config in records.items():
        if config["unique_id"].startswith(prefix):
            domain = topic.split("/")[1]
            entity_id = overrides.get(config["unique_id"].removeprefix(prefix))
            if isinstance(entity_id, str) and re.fullmatch(rf"{domain}\.[a-z0-9_]+", entity_id):
                config["default_entity_id"] = entity_id
    return records


def _discovery_manifest():
    return setup_ui.DATA / "mqtt-discovery-topics.json"


def _load_discovery_manifest():
    try:
        topics = json.loads(_discovery_manifest().read_text())
        if not isinstance(topics, list):
            return set()
        return {topic for topic in topics if isinstance(topic, str) and
                topic.startswith(MACRO_DISCOVERY_PREFIX)
                and topic.endswith("/config") and topic.count("/") == 3}
    except (OSError, ValueError):
        return set()


def _save_discovery_manifest(topics):
    path = _discovery_manifest()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".mqtt-discovery-", delete=False) as temp:
        try:
            json.dump(sorted(topics), temp)
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(temp.name, path)
        finally:
            if os.path.exists(temp.name):
                os.unlink(temp.name)


def _sync_macro_discovery(packet, records, previous, republish=False):
    current = set(records)
    if current != previous:
        # Keep pending topics in case the connection drops mid-update.
        _save_discovery_manifest(previous | current)
    for topic in sorted(previous - current):
        _publish(packet, topic, "")
    for topic in sorted(current if republish else current - previous):
        _publish(packet, topic, json.dumps(records[topic], separators=(",", ":")))
    if current != previous:
        _save_discovery_manifest(current)
    return current


def _sync_discovery(packet):
    records = _discovery()
    previous = _load_discovery_manifest()
    macro_records = {topic: record for topic, record in records.items()
                     if topic.startswith(MACRO_DISCOVERY_PREFIX)}
    published = _sync_macro_discovery(packet, macro_records, previous, republish=True)
    for topic, value in records.items():
        if topic in macro_records:
            continue
        _publish(packet, topic, json.dumps(value, separators=(",", ":")))
    return published


def _local_request(path: str, body=None, method="POST") -> None:
    token = prkey.token()
    request = urllib.request.Request(
        f"http://127.0.0.1:{prkey.port()}/api/v1/{path}",
        data=json.dumps(body or {}).encode() if method == "POST" else None, method=method,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
    )
    try:
        # Wake can legitimately take up to 28 seconds; do not abandon the
        # HTTP response before the boot runner has completed its handoff.
        with urllib.request.urlopen(request, timeout=35):
            pass
    except (OSError, ValueError, urllib.error.HTTPError, urllib.error.URLError) as exc:
        print(f'HA_KEYBOARD_COMMAND failed path={path} error={type(exc).__name__}', flush=True)
        set_error(f"Home Assistant command failed: {path}")


def _post_local(path: str, body=None) -> None:
    _local_request(path, body)


def _run_macro(name: str) -> None:
    _post_local(f"macros/{urllib.parse.quote(name, safe='')}/run")


def _read_command(packet: socket.socket) -> None:
    header = _receive_exact(packet, 2)
    packet_type = header[0] >> 4
    retained = bool(header[0] & 1)
    remaining = header[1] & 0x7F
    multiplier = 128
    while header[1] & 0x80:
        byte = packet.recv(1)
        if not byte:
            raise OSError("MQTT connection closed")
        header = byte
        remaining += (byte[0] & 0x7F) * multiplier
        multiplier *= 128
    body = b""
    while len(body) < remaining:
        chunk = packet.recv(remaining - len(body))
        if not chunk:
            raise OSError("MQTT connection closed")
        body += chunk
    if packet_type != 3 or len(body) < 2:
        return
    topic_length = struct.unpack(">H", body[:2])[0]
    topic = body[2:2 + topic_length].decode(errors="ignore")
    payload = body[2 + topic_length:]
    if retained:
        return
    if topic == COMMAND + "/text" and payload:
        try:
            value = payload.decode()
            if 1 <= len(value) <= 64:
                threading.Thread(target=_post_local, args=("text", {"text": value}), daemon=True).start()
        except UnicodeDecodeError:
            pass
        return
    if topic == COMMAND + "/boot_delay" and payload:
        try:
            value = int(payload.decode())
            if 1 <= value <= 180:
                threading.Thread(target=_post_local, args=("settings/boot-delay", {"delay": value}), daemon=True).start()
        except (ValueError, UnicodeDecodeError):
            pass
        return
    prefix = COMMAND + "/macro/"
    if topic.startswith(prefix) and payload == b"PRESS":
        threading.Thread(target=_run_macro, args=(urllib.parse.unquote(topic[len(prefix):]),), daemon=True).start()
    elif topic.startswith(COMMAND + '/key/') and payload == b"PRESS":
        key = urllib.parse.unquote(topic[len(COMMAND + '/key/'):])
        if key in ('home', 'control-center'):
            threading.Thread(target=_post_local, args=("shortcut/" + key, {}), daemon=True).start()
        else:
            threading.Thread(target=_post_local, args=("keys", {"keys": [key]}), daemon=True).start()
    elif payload == b"PRESS" and topic == COMMAND + '/halt':
        threading.Thread(target=_post_local, args=('macros/stop',), daemon=True).start()
    elif payload == b"PRESS" and topic == COMMAND + '/hen_check':
        threading.Thread(target=_local_request, args=('hen', None, 'GET'), daemon=True).start()
    elif payload == b"PRESS" and topic == COMMAND + '/power_only':
        threading.Thread(target=_post_local, args=('power/on',), daemon=True).start()
    elif payload == b"PRESS" and topic == COMMAND + '/power_flow':
        threading.Thread(target=_post_local, args=('power/flow',), daemon=True).start()


def run(stop: threading.Event | None = None) -> None:
    if not mqtt_host():
        return
    stop = stop or threading.Event()
    while not stop.is_set():
        packet = None
        try:
            packet = _connect()
            suffixes = ("/macro/#", "/key/#", "/text", "/halt", "/hen_check",
                        "/boot_delay", "/power_only", "/power_flow")
            subscriptions = [COMMAND + suffix for suffix in suffixes]
            for packet_id, topic in enumerate(subscriptions, 1):
                _subscribe(packet, topic, packet_id)
            published_macros = _sync_discovery(packet)
            last_discovery_check = time.monotonic()
            _publish(packet, BRIDGE_AVAILABILITY, "online")
            with _hen_lock:
                published_revision = _hen_revision
                current_hen = dict(_hen_value)
            _publish(packet, HEN_STATE, json.dumps(current_hen, separators=(",", ":")))
            with _bridge_lock:
                published_bridge_revision = _bridge_revision
                current_activity, current_error = _activity, _error
            _publish(packet, ACTIVITY, current_activity)
            _publish(packet, ERROR, current_error)
            published_macro_result = _publish_macro_result(packet)
            try:
                published_delay = setup_ui.read().get("delay", 20)
                _publish(packet, BOOT_DELAY, str(published_delay))
            except (OSError, ValueError, KeyError):
                published_delay = None
            last_ping = time.monotonic()
            while not stop.is_set():
                if time.monotonic() - last_discovery_check >= 3:
                    macro_records = _macro_discovery()
                    if set(macro_records) != published_macros:
                        published_macros = _sync_macro_discovery(packet, macro_records, published_macros)
                    try:
                        delay = setup_ui.read().get("delay", 20)
                        if delay != published_delay:
                            _publish(packet, BOOT_DELAY, str(delay))
                            published_delay = delay
                    except (OSError, ValueError, KeyError):
                        pass
                    last_discovery_check = time.monotonic()
                with _hen_lock:
                    revision = _hen_revision
                    current_hen = dict(_hen_value)
                if revision != published_revision:
                    _publish(packet, HEN_STATE, json.dumps(current_hen, separators=(",", ":")))
                    published_revision = revision
                with _bridge_lock:
                    bridge_revision = _bridge_revision
                    current_activity, current_error = _activity, _error
                if bridge_revision != published_bridge_revision:
                    _publish(packet, ACTIVITY, current_activity)
                    _publish(packet, ERROR, current_error)
                    published_bridge_revision = bridge_revision
                published_macro_result = _publish_macro_result(packet, published_macro_result)
                ready, _, _ = select.select([packet], [], [], 1)
                if ready:
                    _read_command(packet)
                if stop.is_set():
                    break
                if time.monotonic() - last_ping >= 20:
                    packet.sendall(b"\xC0\x00")
                    last_ping = time.monotonic()
        except (OSError, ValueError, struct.error):
            if not stop.wait(15):
                continue
        finally:
            if packet is not None:
                try:
                    _publish(packet, BRIDGE_AVAILABILITY, "offline")
                except OSError:
                    pass
                finally:
                    packet.close()
