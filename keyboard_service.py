"""Press Rehearsal HTTP remote for a paired Bluetooth keyboard.

This deliberately reuses ``macros.keyboard`` and ``setup_ui.wake``.  The
existing wake/macro path is therefore unchanged; this service adds direct key,
text and named-workflow endpoints around it.
"""
from __future__ import annotations

import json
import os
import base64
import hmac
import ipaddress
import secrets
import tempfile
import copy
import errno
from collections import deque
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import time
import re
from urllib.parse import urlsplit
import uuid
import socket
import subprocess

import macros
import prkey
import setup_ui
import ha_bridge
import pairing
import controller_scan
import controller_usb
import payloads
import remote_config
from web_panel import render_console


# USB HID keyboard usage IDs.  ``enter`` is intentionally the verified PS5 X
# code used by the current DietPi implementation, not the generic HID value.
KEYCODES = {
    "a": 4, "b": 5, "c": 6, "d": 7, "e": 8, "f": 9, "g": 10,
    "h": 11, "i": 12, "j": 13, "k": 14, "l": 15, "m": 16,
    "n": 17, "o": 18, "p": 19, "q": 20, "r": 21, "s": 22,
    "t": 23, "u": 24, "v": 25, "w": 26, "x": 27, "y": 28, "z": 29,
    "1": 30, "2": 31, "3": 32, "4": 33, "5": 34,
    "6": 35, "7": 36, "8": 37, "9": 38, "0": 39,
    "space": 44, "tab": 43, "backspace": 42, "delete": 76,
    "caps_lock": 57, "print_screen": 70, "scroll_lock": 71,
    "create": 70, "share": 70, "back": 42, "return": 88, "select": 88,
    "insert": 73, "home": 74, "page_up": 75, "end": 77, "page_down": 78,
    "num_lock": 83, "keypad_slash": 84, "keypad_asterisk": 85,
    "keypad_minus": 86, "keypad_plus": 87, "keypad_enter": 88,
    "keypad_1": 89, "keypad_2": 90, "keypad_3": 91, "keypad_4": 92,
    "keypad_5": 93, "keypad_6": 94, "keypad_7": 95, "keypad_8": 96,
    "keypad_9": 97, "keypad_0": 98, "keypad_decimal": 99,
    "application": 101, "f13": 104, "f14": 105, "f15": 106,
    "f16": 107, "f17": 108, "f18": 109, "f19": 110, "f20": 111,
    "f21": 112, "f22": 113, "f23": 114, "f24": 115,
    "mute": 127, "volume_up": 128, "volume_down": 129,
    "ctrl": 224, "shift": 225, "alt": 226, "gui": 227,
    "minus": 45, "equals": 46, "left_bracket": 47, "right_bracket": 48,
    "backslash": 49, "semicolon": 51, "apostrophe": 52, "grave": 53,
    "comma": 54, "period": 55, "slash": 56,
    "f1": 58, "f2": 59, "f3": 60, "f4": 61, "f5": 62, "f6": 63,
    "f7": 64, "f8": 65, "f9": 66, "f10": 67, "f11": 68, "f12": 69,
    "triangle": 58, "square": 59, "options": 60,
    "ps": 72,
    "right": 79, "left": 80, "down": 81, "up": 82,
    "enter": 88, "cross": 88, "circle": 42, "escape": 41, "pause": 72,
}

DATA = setup_ui.DATA
MACROS = DATA / "macros"
# Share the transport lock with the verified macro runner.  A direct key
# request must never interleave with the saved boot workflow.
LOCK = macros.lock
JOBS: dict[str, dict] = {}
CUSTOM_JOB_LOCK = threading.Lock()
CUSTOM_STOPS: dict[str, threading.Event] = {}
ACTION_STOP = threading.Event()
ACTION_STATE_LOCK = threading.Lock()
PAIR = pairing.Pairing()
RELEASE_REPORT = bytes([0xA1]) + bytes(8)
MODIFIERS = {"ctrl": 1, "shift": 2, "alt": 4, "gui": 8}
# The .meta suffix belongs to the companion options file, never a macro.
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,47}(?<!\.meta)$")
CONFIG_LOCK = threading.RLock()
RECOVERY = MACROS / ".recovery"
RECORDING_LOCK = threading.Lock()
RECORDING_OPERATION_LOCK = threading.Lock()
RECORDING = None
EVENT_LOG = deque(maxlen=300)
EVENT_LOCK = threading.Lock()
KEYPRESS_LOG = deque(maxlen=100)
HISTORY_LOCK = threading.Lock()
HISTORY_LIMIT = 50
MACRO_OUTCOMES = {"completed", "stopped", "failed"}
CUSTOM_CHECK_LOCK = threading.BoundedSemaphore(4)


def _load_keypress_logging():
    try:
        return json.loads((DATA / "keypress-logging.json").read_text()) is True
    except (OSError, ValueError):
        return False


keypress_logging = _load_keypress_logging()


def _check_target(data):
    try:
        address = ipaddress.IPv4Address(str(data.get('ip', '')).strip())
    except ipaddress.AddressValueError:
        raise ValueError('Enter a valid private IPv4 address.') from None
    if not any(address in ipaddress.ip_network(block) for block in
               ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
        raise ValueError('Use a private LAN IPv4 address.')
    port = data.get('port')
    if port is not None and (type(port) is not int or not 1 <= port <= 65535):
        raise ValueError('Enter a TCP port from 1 to 65535, or leave it blank for ping.')
    return address, port


def _custom_health_check(data):
    """Perform one bounded check of an explicitly supplied private IPv4 target."""
    address, port = _check_target(data)
    if not CUSTOM_CHECK_LOCK.acquire(blocking=False):
        raise ValueError('Too many checks in progress; try again shortly.')
    try:
        if port is None:
            try:
                result = subprocess.run(['ping', '-n', '-c', '1', '-W', '1', str(address)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
                status = 'reachable' if result.returncode == 0 else 'unreachable' if result.returncode == 1 else 'unknown'
            except (OSError, subprocess.TimeoutExpired):
                status = 'unknown'
        else:
            try:
                with socket.create_connection((str(address), port), timeout=2):
                    status = 'reachable'
            except (ConnectionRefusedError, socket.timeout):
                status = 'unreachable'
            except OSError as exc:
                status = 'unreachable' if exc.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.ECONNRESET) else 'unknown'
        return {'status': status, 'checked_at': datetime.now(timezone.utc).isoformat()}
    finally:
        CUSTOM_CHECK_LOCK.release()


def _event(message, level="info", *, phase="activity", job_id=None):
    # Callers supply fixed operational messages, never user input or exceptions.
    entry = {"at": datetime.now(timezone.utc).isoformat(), "level": level,
             "phase": phase, "job_id": job_id, "message": str(message)[:160]}
    with EVENT_LOCK:
        EVENT_LOG.append(entry)
    if level == "error":
        ha_bridge.set_error(str(message))
    ha_bridge.set_activity(str(message))
    return entry


def _trace_key(key, action="Tap"):
    with EVENT_LOCK:
        if keypress_logging:
            KEYPRESS_LOG.append({"at": datetime.now(timezone.utc).isoformat(),
                                 "level": "info", "phase": "keypress",
                                 "message": f"{action} {key}"})


def _recording_state():
    with RECORDING_LOCK:
        if RECORDING is None:
            return {"recording": False, "steps": [], "send_keys": True}
        return {"recording": True, "steps": copy.deepcopy(RECORDING["steps"]),
                "send_keys": RECORDING["send_keys"], "started_at": RECORDING["started_at"],
                "target": RECORDING.get("target", ""), "id": RECORDING.get("id", "")}


def _recording_should_send():
    with RECORDING_LOCK:
        return RECORDING is None or RECORDING["send_keys"]


class RecordingBusy(RuntimeError):
    pass


@contextmanager
def _recording_admission():
    # Keep lifecycle changes and each input's send/capture decision together.
    # A competing request fails promptly rather than blocking Halt or waiting
    # for an unknown hardware operation to finish.
    if not RECORDING_OPERATION_LOCK.acquire(blocking=False):
        raise RecordingBusy('An input or recording change is in progress. Try again.')
    try:
        yield
    finally:
        RECORDING_OPERATION_LOCK.release()


def _record_actions(actions, inter_delay=0):
    """Record already-sent direct actions; macro playback never calls this."""
    global RECORDING
    now = time.monotonic()
    with RECORDING_LOCK:
        if RECORDING is None:
            return False
        for index, action in enumerate(actions):
            wait = 0 if RECORDING["last_at"] is None else min(60, round(max(0, now - RECORDING["last_at"]), 3))
            if index and inter_delay:
                wait = min(60, max(0, float(inter_delay)))
            row = dict(action)
            if row.get("action") == "home":
                row = {"action": "hold", "key": "pause", "duration": 1.5}
            elif row.get("action") == "control_center":
                row = {"action": "tap", "key": "pause", "count": 1}
            row["wait"] = wait
            RECORDING["steps"].append(row)
            RECORDING["last_at"] = now
            now += max(.001, float(inter_delay or 0))
        return True


def _recovery_snapshot(name, steps, deleted=False):
    if not isinstance(steps, list):
        return
    directory = RECOVERY / name
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    path = directory / f"{stamp}.json"
    payload = {"name": name, "deleted": bool(deleted), "steps": steps}
    try:
        payload['options'] = _macro_options_for_backup(name)
    except (ValueError, OSError):
        # Preserve the steps, but never represent damaged metadata as defaults.
        payload['options_unavailable'] = True
    path.write_text(json.dumps(payload, indent=2) + "\n")


def _macro_options_path(name):
    return _macro_path(name).with_suffix('.meta.json')


def _macro_options(name):
    # A damaged metadata file must never silently remove a safety check.
    return _macro_options_for_backup(name)


def _guard_endpoint(options, *, allow_legacy=False):
    check = options.get('guard_check', '')
    if not isinstance(check, str) or check != check.strip():
        raise ValueError('Invalid safety check identifier.')
    if not check or check == 'builtin:ps5':
        return {}
    if allow_legacy and 'guard_ip' not in options:
        return {}
    port = options.get('guard_port', '')
    if port != '' and not re.fullmatch(r'[0-9]{1,5}', str(port)):
        raise ValueError('Invalid safety check port.')
    address, port = _check_target({'ip': options.get('guard_ip'), 'port': int(port) if port != '' else None})
    return {'guard_ip': str(address), 'guard_port': str(port or '')}


def _macro_options_for_backup(name):
    try:
        value = json.loads(_macro_options_path(name).read_text())
    except FileNotFoundError:
        return {"wake": False, "timeout": 90, "fixed_delay": 0, "device": "", "guard_check": "", "guard_state": "reachable", "guard_ignore": False}
    return _backup_options(value)


def _normalize_macro_options(options):
    if options is None:
        return None
    if not isinstance(options, dict):
        raise ValueError("Macro options must be an object.")
    if type(options.get("wake", False)) is not bool:
        raise ValueError("Wake must be true or false.")
    try:
        checked = {"wake": options.get("wake", False),
                   "timeout": max(5, min(900, int(options.get("timeout", 90)))),
                   "fixed_delay": max(0, min(180, int(options.get("fixed_delay", 0)))),
                   "device": str(options.get("device", "")).strip().upper(),
                   "guard_check": str(options.get("guard_check", "")).strip(),
                   "guard_state": options.get("guard_state", "reachable"),
                   "guard_ignore": options.get("guard_ignore", False)}
    except (TypeError, ValueError, OverflowError):
        raise ValueError('Macro timeout and fixed delay must be numbers.') from None
    if checked["device"]:
        checked["device"] = setup_ui.validate_address(checked["device"].replace('-', ':'))
    if checked["guard_state"] not in ("reachable", "unreachable") or type(checked["guard_ignore"]) is not bool:
        raise ValueError('Invalid macro safety check options.')
    checked.update(_guard_endpoint(options))
    return checked


def _save_macro_options(name, options):
    checked = _normalize_macro_options(options)
    if checked is None:
        return _macro_options(name)
    MACROS.mkdir(parents=True, exist_ok=True)
    path = _macro_options_path(name)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(checked, indent=2) + "\n")
    temporary.replace(path)
    return checked


def _backup_payload():
    macros_out = []
    for name in _macro_names():
        try:
            macros_out.append({"name": name, "steps": _steps(name), "options": _macro_options_for_backup(name)})
        except (KeyError, ValueError, OSError, json.JSONDecodeError) as exc:
            raise ValueError(f'Cannot back up macro {name}: the saved file is invalid or unreadable.') from exc
    setup = setup_ui.read()
    return {
        "format": "prkey-backup",
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "macros": macros_out,
        "payloads": payloads.list_saved(),
        # Deliberately excludes configured credentials and the generated API token.
        "settings": {"setup": {key: setup[key] for key in ("device_type", "ip", "delay", "console", "controller") if key in setup},
                     "reliability": macros.reliability_keys(), "hen": _hen_settings(),
                     "remote": remote_config.read()},
    }


def _validate_import_macro(value):
    if not isinstance(value, dict):
        raise ValueError("Macro import must be a JSON object.")
    if value.get('options_unavailable'):
        raise ValueError("This version has unreadable safety settings. Choose another version.")
    if "options" in value and not isinstance(value["options"], dict):
        raise ValueError("Macro options must be an object.")
    name = value.get("name")
    if not isinstance(name, str):
        raise ValueError("Import needs a valid macro name.")
    name = name.strip()
    if not NAME_RE.fullmatch(name):
        raise ValueError("Import needs a valid macro name.")
    return name, _validate_steps(value.get("steps"), allow_held_text=True)


def _backup_options(options):
    if not isinstance(options, dict):
        raise ValueError("Macro options must be an object.")
    wake = options.get("wake", False)
    timeout = options.get("timeout", 90)
    fixed_delay = options.get("fixed_delay", 0)
    device = options.get("device", "")
    guard_check = options.get("guard_check", "")
    guard_state = options.get("guard_state", "reachable")
    guard_ignore = options.get("guard_ignore", False)
    if (type(wake) is not bool or type(timeout) is not int or not 5 <= timeout <= 900
            or type(fixed_delay) is not int or not 0 <= fixed_delay <= 180
            or not isinstance(device, str) or (device and not re.fullmatch(r"[0-9A-F]{2}(?::[0-9A-F]{2}){5}", device.upper().replace('-', ':')))
            or not isinstance(guard_check, str) or guard_state not in ("reachable", "unreachable") or type(guard_ignore) is not bool):
        raise ValueError("Invalid macro wake options.")
    return {"wake": wake, "timeout": timeout, "fixed_delay": fixed_delay, "device": device.upper().replace('-', ':'), "guard_check": guard_check, "guard_state": guard_state, "guard_ignore": guard_ignore,
            **_guard_endpoint(options, allow_legacy=True)}


def _json_bytes(value):
    return (json.dumps(value, indent=2, allow_nan=False) + "\n").encode()


def _replace_file(path, content):
    if content is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def _read_macro_history(path):
    try:
        records = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    if not isinstance(records, list):
        return []
    return [{"macro": row["macro"], "outcome": row["outcome"],
             **({"started_at": row["started_at"]} if isinstance(row.get("started_at"), str) else {}),
             **({"duration_ms": row["duration_ms"]} if isinstance(row.get("duration_ms"), int) and row["duration_ms"] >= 0 else {})}
            for row in records[:HISTORY_LIMIT] if isinstance(row, dict)
            and isinstance(row.get("macro"), str) and NAME_RE.fullmatch(row["macro"])
            and isinstance(row.get("outcome"), str) and row["outcome"] in MACRO_OUTCOMES]


def _record_macro_result(name, state, started_at=None):
    outcome = "completed" if state == "done" else state
    record = {"macro": name, "outcome": outcome}
    if started_at:
        record["started_at"] = started_at.isoformat()
        record["duration_ms"] = max(0, round((datetime.now(timezone.utc) - started_at).total_seconds() * 1000))
    with HISTORY_LOCK:
        path = DATA / "macro-history.json"
        try:
            _replace_file(path, _json_bytes([record, *_read_macro_history(path)][:HISTORY_LIMIT]))
        except OSError:
            _event("Could not save macro run history", "warning", phase="history")
        ha_bridge.set_macro_result(name, outcome)


def _apply_restore(changes):
    previous = {}
    for path in changes:
        try:
            previous[path] = path.read_bytes()
        except FileNotFoundError:
            previous[path] = None
    applied = []
    try:
        for path, content in changes.items():
            _replace_file(path, content)
            applied.append(path)
    except OSError as exc:
        rollback_failed = False
        for path in reversed(applied):
            try:
                _replace_file(path, previous[path])
            except OSError:
                rollback_failed = True
        if rollback_failed:
            raise OSError("File update failed and rollback was incomplete. Check the saved data and recovery copies.") from exc
        raise OSError("File update failed. Previous files were preserved.") from exc


def _restore_backup(value, mode="merge"):
    if (not isinstance(value, dict) or value.get("format") != "prkey-backup"
            or type(value.get("version", 1)) is not int or value.get("version", 1) != 1):
        raise ValueError("Unsupported Press Rehearsal backup file.")
    if mode not in ("merge", "replace"):
        raise ValueError("Restore mode must be merge or replace.")
    entries = value.get("macros")
    if not isinstance(entries, list) or len(entries) > 256:
        raise ValueError("Backup contains an invalid macro list.")

    changes = {}
    incoming = {}
    for index, entry in enumerate(entries, 1):
        try:
            name, steps = _validate_import_macro(entry)
            _validate_boot_steps(name, steps)
            if name in incoming:
                raise ValueError(f"Duplicate macro name: {name}.")
            changes[_macro_path(name)] = _json_bytes(steps)
            if "options" in entry:
                options = _backup_options(entry["options"])
                changes[_macro_options_path(name)] = _json_bytes(options)
            incoming[name] = steps
        except ValueError as exc:
            raise ValueError(f"Macro entry {index}: {exc or 'invalid steps.'}") from exc

    current = set(_macro_names())
    removed = sorted(current - set(incoming)) if mode == "replace" else []
    for name in removed:
        changes[_macro_path(name)] = None
        changes[_macro_options_path(name)] = None

    imported_payloads = None
    if "payloads" in value:
        if isinstance(value["payloads"], list):
            for item in value["payloads"]:
                if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                        or not 1 <= len(item["id"]) <= 127
                        or ("name" in item and not isinstance(item["name"], str))
                        or any(key in item and type(item[key]) is not bool for key in ("show", "update"))):
                    raise ValueError("Invalid payload catalog entry in backup.")
        incoming_payloads = payloads.validate_catalog(value["payloads"])
        if len({item["id"] for item in incoming_payloads}) != len(incoming_payloads):
            raise ValueError("Backup contains duplicate payload IDs.")
        imported_payloads = len(incoming_payloads)
        if mode == "merge":
            by_id = {item["id"]: item for item in payloads.validate_catalog(payloads.list_saved())}
            by_id.update((item["id"], item) for item in incoming_payloads)
            incoming_payloads = payloads.validate_catalog(list(by_id.values()))
        if incoming_payloads != payloads.list_saved():
            changes[payloads.FILE] = _json_bytes(incoming_payloads)
            changes[payloads.FILE.with_suffix(".meta.json")] = None

    settings = value.get("settings", {})
    if not isinstance(settings, dict):
        raise ValueError("Backup settings must be an object.")
    applied_settings = []
    skipped_settings = sorted(set(settings) - {"reliability", "hen", "setup", "remote"})
    if "reliability" in settings:
        keys = settings["reliability"]
        if (not isinstance(keys, list) or any(not isinstance(key, str) or key not in KEYCODES
                or key == "f24" for key in keys) or len(set(keys)) != len(keys)):
            raise ValueError("Invalid reliability settings. Choose unique supported keys excluding F24.")
        changes[macros.RELIABILITY_FILE] = _json_bytes(keys)
        applied_settings.append("reliability")
    if "hen" in settings:
        hen = settings["hen"]
        if (not isinstance(hen, dict) or type(hen.get("enabled")) is not bool
                or type(hen.get("port")) is not int or not 1 <= hen["port"] <= 65535):
            raise ValueError("Invalid HEN settings.")
        changes[DATA / "hen-settings.json"] = _json_bytes({"enabled": hen["enabled"], "port": hen["port"]})
        applied_settings.append("hen")
    if "setup" in settings:
        setup = settings["setup"]
        try:
            if not isinstance(setup, dict) or not isinstance(setup.get("ip"), str):
                raise ValueError("Expected a setup object with a console address field.")
            setup_ui.validate_delay(setup.get("delay"))
            if not setup["ip"] and not any(setup.get(k) for k in ("console", "controller")):
                # An unconfigured backup has no console settings to transfer.
                skipped_settings.append("setup (no console configured)")
            else:
                changes[setup_ui.CONFIG] = _json_bytes(setup_ui.validate(setup))
                applied_settings.append("setup")
        except (AttributeError, KeyError, ValueError) as exc:
            raise ValueError(f"Invalid setup settings: {exc}") from exc
    if "remote" in settings:
        changes[remote_config.FILE] = _json_bytes(remote_config.normalize(settings["remote"]))
        applied_settings.append("remote")
    # Older backups stored the remote section at the top level.
    elif "remote" in value:
        changes[remote_config.FILE] = _json_bytes(remote_config.normalize(value["remote"]))
        applied_settings.append("remote")

    backup_dir = RECOVERY / "__backup__"
    backup_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    _replace_file(backup_dir / f"{backup_stamp}.json", _json_bytes(_backup_payload()))
    for name in sorted(current & (set(incoming) | set(removed))):
        try:
            old_steps = _steps(name)
        except (KeyError, ValueError):
            continue
        _recovery_snapshot(name, old_steps, deleted=name in removed)

    _apply_restore(changes)
    if "hen" in applied_settings:
        ha_bridge.set_hen_status("unknown" if settings["hen"]["enabled"] else "disabled")
    return {"mode": mode, "macros_imported": list(incoming), "macros_removed": removed,
            "payloads_imported": imported_payloads, "settings_applied": bool(applied_settings),
            "applied_settings": applied_settings, "skipped_settings": skipped_settings,
            "ignored_sections": sorted(set(value) - {"format", "version", "created_at", "macros", "settings", "payloads"})}


def _json(handler: BaseHTTPRequestHandler, status: int, value: object) -> None:
    body = json.dumps(value, separators=(",", ":")).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _steps(name: str) -> list[dict]:
    if not NAME_RE.fullmatch(name):
        raise KeyError(name)
    path = MACROS / f"{name}.json"
    if not path.is_file():
        raise KeyError(name)
    return _validate_steps(json.loads(path.read_text()), allow_held_text=True)


def _macro_path(name: str) -> Path:
    if not NAME_RE.fullmatch(name):
        raise ValueError("invalid macro name")
    return MACROS / f"{name}.json"


def _macro_names() -> list[str]:
    MACROS.mkdir(parents=True, exist_ok=True)
    return sorted(path.stem for path in MACROS.glob("*.json")
                  if not path.name.endswith('.meta.json') and NAME_RE.fullmatch(path.stem))


def _validate_boot_steps(name, steps):
    pass


def _write_macro(name: str, steps: object) -> list[dict]:
    checked = _validate_steps(steps)
    _validate_boot_steps(name, checked)
    path = _macro_path(name)
    MACROS.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        try:
            _recovery_snapshot(name, _validate_steps(json.loads(path.read_text()), allow_held_text=True))
        except (ValueError, OSError, json.JSONDecodeError):
            pass
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(checked, indent=2) + "\n")
    temporary.replace(path)
    return checked


def _write_macro_with_options(name, steps, options, *, allow_held_text=False):
    checked_options = _normalize_macro_options(options)
    checked_steps = _validate_steps(steps, allow_held_text=allow_held_text)
    _validate_boot_steps(name, checked_steps)
    path = _macro_path(name)
    with CONFIG_LOCK:
        # A steps-only update keeps the saved guard. Validate it before writing.
        saved_options = checked_options if checked_options is not None else _macro_options(name)
        if path.is_file():
            try:
                _recovery_snapshot(name, _validate_steps(json.loads(path.read_text()), allow_held_text=True))
            except (ValueError, OSError, json.JSONDecodeError):
                pass
        changes = {path: _json_bytes(checked_steps)}
        if checked_options is not None:
            changes[_macro_options_path(name)] = _json_bytes(checked_options)
        _apply_restore(changes)
    return {'name': name, 'steps': checked_steps, 'options': saved_options}


def _key_report(key: str) -> tuple[int, int]:
    *mods, base = key.split("+")
    if base not in KEYCODES or any(mod not in MODIFIERS for mod in mods) or len(set(mods)) != len(mods):
        raise ValueError(f"unsupported key: {key}")
    mask = sum(MODIFIERS[mod] for mod in mods)
    return (0, mask | MODIFIERS[base]) if base in MODIFIERS else (KEYCODES[base], mask)


def _held_report(keys, *, tv=False) -> bytes:
    codes, mask = [], 0
    for key in keys:
        code, modifiers = _key_report(key)
        if tv and key.split('+')[-1] in ('enter', 'return', 'select', 'cross'):
            code = 40
        mask |= modifiers
        if code and code not in codes:
            codes.append(code)
    if len(codes) > 6:
        raise ValueError("At most six regular keys can be pressed together.")
    return bytes([0xA1, mask, 0, *codes]) + bytes(6 - len(codes))


def _validate_steps(steps, *, allow_held_text=False):
    if not isinstance(steps, list) or len(steps) > 32 or any(not isinstance(step, dict) for step in steps):
        raise ValueError("Use up to 32 macro steps.")
    if all("action" not in step for step in steps):
        return macros.validate(steps)
    held = {}
    presses, seconds = 0, 0
    for step in steps:
        action, key, wait = step.get("action", "tap"), step.get("key"), step.get("wait")
        if "halt" in step and type(step["halt"]) is not bool:
            raise ValueError("Halt must be true or false.")
        if "skip" in step and type(step["skip"]) is not bool:
            raise ValueError("Skip must be true or false.")
        if "name" in step and (not isinstance(step["name"], str) or len(step["name"]) > 48):
            raise ValueError("Action names must be 48 characters or fewer.")
        if "hen_aware" in step and type(step["hen_aware"]) is not bool:
            raise ValueError("HEN-aware must be true or false.")
        if "hen_adjustment" in step and (type(step["hen_adjustment"]) is not int
                                          or not -20 <= step["hen_adjustment"] <= 20):
            raise ValueError("HEN adjustment must be an integer from -20 to 20.")
        if action == "choose":
            if (type(wait) not in (int, float) or not 0 <= wait <= 60 or
                any(not isinstance(step.get(k), str) or (step[k] and not NAME_RE.fullmatch(step[k]))
                    for k in ('if_hen', 'if_no_hen'))):
                raise ValueError("Choose requires two regular macro names and a valid wait.")
            seconds += wait
            continue
        if action == "delay":
            if type(wait) not in (int, float) or not 0 <= wait <= 60:
                raise ValueError("Delay steps need a delay from 0-60 seconds.")
            seconds += wait
            continue
        if action == "wake_ps5":
            if held or type(wait) not in (int, float) or not 0 <= wait <= 60:
                raise ValueError("Release held keys and use a valid wait before waking PS5.")
            seconds += wait
            continue
        if action == "wait_hen":
            timeout = step.get("timeout", 15)
            if (type(timeout) not in (int, float) or not 1 <= timeout <= 900 or
                    type(wait) not in (int, float) or not 0 <= wait <= 60 or
                    step.get("on_timeout", "stop") not in ("stop", "continue")):
                raise ValueError("Wait for HEN needs a timeout from 1-900 seconds.")
            seconds += wait + timeout
            continue
        if action in ("wait_check", "poll_check"):
            try:
                address = ipaddress.IPv4Address(str(step.get('check_ip', '')).strip())
            except ipaddress.AddressValueError:
                raise ValueError('Wait for network check needs a valid private IPv4 address.') from None
            if not any(address in ipaddress.ip_network(block) for block in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
                raise ValueError('Wait for network check requires a private LAN address.')
            port = step.get('check_port', '')
            if port and (not str(port).isdigit() or not 1 <= int(port) <= 65535):
                raise ValueError('Wait for network check needs a TCP port from 1-65535.')
            timeout = step.get('timeout', 30)
            if type(timeout) not in (int, float) or not 1 <= timeout <= 180:
                raise ValueError('Wait for network check needs a timeout from 1-180 seconds.')
            interval = step.get('poll_interval', 1)
            if type(interval) not in (int, float) or not .2 <= interval <= 60:
                raise ValueError('Poll interval must be between 0.2 and 60 seconds.')
            if type(wait) not in (int, float) or not 0 <= wait <= 60:
                raise ValueError('Wait for network check needs a wait from 0-60 seconds.')
            seconds += wait + timeout
            continue
        if action == "choose_check":
            for field in ('check_ip', 'if_reachable', 'if_unreachable'):
                if not isinstance(step.get(field, ''), str):
                    raise ValueError('Choose by network check has invalid fields.')
            try: address = ipaddress.IPv4Address(step.get('check_ip', '').strip())
            except ipaddress.AddressValueError: raise ValueError('Choose by network check needs a valid private IPv4 address.') from None
            if not any(address in ipaddress.ip_network(block) for block in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
                raise ValueError('Choose by network check requires a private LAN address.')
            port = step.get('check_port', '')
            if port and (not str(port).isdigit() or not 1 <= int(port) <= 65535):
                raise ValueError('Choose by network check needs a TCP port from 1-65535.')
            if (type(wait) not in (int, float) or not 0 <= wait <= 60 or
                any(step.get(field, '') and not NAME_RE.fullmatch(step[field])
                    for field in ('if_reachable', 'if_unreachable'))):
                raise ValueError('Choose by network check needs valid macro names and a wait from 0-60 seconds.')
            seconds += wait
            continue
        if action == "text":
            if held and not allow_held_text:
                raise ValueError('Release held keys before a text action.')
            if (not isinstance(step.get("text"), str) or not 1 <= len(step["text"]) <= 64
                    or type(wait) not in (int, float) or not 0 <= wait <= 60):
                raise ValueError("Text steps need 1-64 supported characters and a wait from 0-60 seconds.")
            _text_keys(step["text"])
            presses += len(step["text"])
            seconds += wait
            continue
        if action in ('connect_device', 'disconnect_device'):
            if held:
                raise ValueError('Release held keys before changing devices.')
            setup_ui.validate_address(str(step.get('device', '')).strip().upper().replace('-', ':'))
            if type(wait) not in (int, float) or not 0 <= wait <= 60:
                raise ValueError('Device actions need a wait from 0-60 seconds.')
            seconds += wait
            continue
        count = step.get("count", 1)
        duration = step.get("duration")
        if (action not in ("tap", "hold", "release") or not isinstance(key, str)
                or type(wait) not in (int, float) or not 0 <= wait <= 60
                or type(count) is not int or not 1 <= count <= (20 if action == "tap" else 1)):
            raise ValueError("Check the action, key, wait and press count.")
        hen_count = step.get("hen_count")
        if step.get("hen_aware"):
            if (action != "tap" or type(hen_count) is not int
                    or not (hen_count == -1 or 1 <= hen_count <= 20)):
                raise ValueError("HEN-aware tap steps need a HEN press count from 1-20, or -1 for one fewer.")
            if 'hen_base' in step or 'no_hen_adjustment' in step:
                if (type(step.get('hen_base')) is not int or not 0 <= step['hen_base'] <= 20 or
                    type(step.get('no_hen_adjustment')) is not int or not -20 <= step['no_hen_adjustment'] <= 20):
                    raise ValueError('Set HEN presses from 0–20 and the no-HEN adjustment from -20 to 20.')
        if ("duration" in step and (action != "hold" or type(duration) not in (int, float)
                                    or not 0 < duration <= 60)):
            raise ValueError("Hold duration must be greater than 0 and at most 60 seconds.")
        _key_report(key)
        if action == "hold":
            if duration is not None and key in held:
                raise ValueError(f"Release {key} before starting a timed hold.")
            held[key] = None
            _held_report(held)
            if duration is not None:
                held.pop(key)
        elif action == "release":
            held.pop(key, None)
        else:
            code, mask = _key_report(key)
            baseline = _held_report(held)
            if (code and code in baseline[3:]) or (not code and baseline[1] & mask == mask):
                raise ValueError(f"Release {key} before tapping it.")
            _held_report((*held, key))
        hen_presses = count
        if step.get('hen_aware'):
            if 'hen_base' in step:
                count = max(0, min(20, step['hen_base'] + step['no_hen_adjustment']))
                hen_presses = step['hen_base']
            else:
                hen_presses = (max(0, min(20, count + step['hen_adjustment'])) if 'hen_adjustment' in step
                               else max(1, count - 1) if hen_count == -1 else hen_count)
        presses += max(count, hen_presses)
        seconds += wait + (duration or 0)
    if presses > 80 or seconds > 180:
        raise ValueError("Use at most 80 inputs and 180 seconds of waits and timed holds combined.")
    return steps


def _hen_settings():
    path = DATA / 'hen-settings.json'
    if not path.exists():
        return {'enabled': False, 'port': 9028}
    try:
        value = json.loads(path.read_text())
        if type(value.get('enabled')) is not bool or type(value.get('port')) is not int or not 1 <= value['port'] <= 65535:
            raise ValueError('Invalid HEN settings')
        return {'enabled': value['enabled'], 'port': value['port']}
    except (OSError, ValueError, AttributeError):
        return {'enabled': False, 'port': 9028}


def _hen_status(config):
    settings = _hen_settings()
    if not settings['enabled']:
        ha_bridge.set_hen_status('disabled')
        return 'disabled'
    try:
        with socket.create_connection((config['ip'], settings['port']), timeout=2):
            status = 'loaded'
    except ConnectionRefusedError:
        status = 'not_loaded'
    except (OSError, KeyError):
        status = 'unknown'
    ha_bridge.set_hen_status(status)
    return status


def _wait_for_hen(config, timeout, stop, job=None):
    settings = _hen_settings()
    if not settings["enabled"]:
        raise ValueError("HEN detection is disabled; enable it in HEN settings first.")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if stop.is_set():
            return False
        state = _hen_status(config)
        if state == "loaded":
            message = "HEN port is available"
            if job is not None:
                job.update(progress=message, activity=message)
            return True
        remaining = max(0, int(deadline - time.monotonic()))
        message = f"Waiting for HEN TCP port {settings['port']} · {remaining}s left"
        if job is not None:
            job.update(progress=message, activity=message)
        if stop.wait(1):
            return False
    ha_bridge.set_hen_status("not_loaded")
    raise TimeoutError(
        f"HEN was not detected on TCP port {settings['port']} within {timeout:g} seconds. "
        "The check only establishes that the configured service port accepts TCP connections."
    )


_observed_power_lock = threading.Lock()
_observed_power = None


def _current_power():
    global _observed_power
    power = ha_bridge.power_status()
    with _observed_power_lock:
        changed = power != _observed_power
        _observed_power = power
    if changed:
        threading.Thread(target=_hen_power_changed, args=(power,), daemon=True).start()
    return power


def _hen_power_changed(power):
    try:
        if not _hen_settings()['enabled']:
            return
        if power == 'unknown':
            ha_bridge.set_hen_status('unknown')
            return
        _hen_status(setup_ui.read())
    except (ValueError, OSError, KeyError):
        ha_bridge.set_hen_status('unknown')


class _MacroDeviceChannel:
    """Switch the keyboard transport without sending held keys to another device."""
    def __init__(self, config, *, defer=False):
        self.config = config
        self.defer = defer
        self.context = None
        self.channel = None
        self.disconnected = False

    def __enter__(self):
        if not self.defer:
            self._connect()
        return self

    def __exit__(self, *exc):
        self._close(exc)

    def _close(self, exc=(None, None, None)):
        if self.context is not None:
            context, self.context, self.channel = self.context, None, None
            context.__exit__(*exc)

    def _connect(self):
        if self.channel is None:
            if self.disconnected:
                raise ValueError('Connect a device before sending more keys.')
            self.context = macros.keyboard(self.config['console'])
            try:
                self.channel = self.context.__enter__()
            except BaseException:
                self.context = None
                raise

    def sendall(self, report):
        if self.channel is None and report == RELEASE_REPORT:
            return
        self._connect()
        self.channel.sendall(report)

    def device_action(self, action, address):
        address = setup_ui.validate_address(str(address).strip().upper().replace('-', ':'))
        if action == 'disconnect_device' and address != self.config.get('console'):
            raise ValueError('Connect the selected device before disconnecting it.')
        self._close()
        macros.close_tv_keyboard()
        if action == 'disconnect_device':
            setup_ui.disconnect_device(address)
            self.disconnected = True
        else:
            updated = setup_ui.select_device(address)
            self.config.clear()
            self.config.update(updated)
            self.disconnected = False
            self._connect()


def _job_summary(job):
    """Keep browser check endpoints out of service-wide status and cancellation."""
    summary = job.copy()
    summary.pop('poll_results', None)
    return summary


def _play_held_steps(channel, steps, stop, hen_loaded=False, *, config=None, stack=(), tap_state=None, job=None):
    held = {}
    tap_state = tap_state if tap_state is not None else [None]
    previous_tap = tap_state[0]
    try:
        for step in steps:
            if step.get('skip'):
                continue
            action, key = step.get("action", "tap"), step.get("key")
            if action == 'wake_ps5':
                # Wake waits after sending, unlike actions with an interruptible pre-delay.
                if stop.is_set():
                    return False
                if held or config is None:
                    raise ValueError('PS5 wake requires a configured device and released keys.')
                result = setup_ui.wake(config)
                if result.get('message') not in ('Wake request accepted.', 'Your PS5 is already on.'):
                    raise ValueError('PS5 wake was not accepted.')
                if job is not None:
                    job['wake'] = result
                if not _wait_console_online(config, 90, step.get('wait', 0), stop, job):
                    return False
                previous_tap = None
                if step.get('halt'):
                    return True
                continue
            if stop.wait(step["wait"]):
                break
            tv = bool(config and config.get('device_type') == 'tv')
            if action in ('connect_device', 'disconnect_device'):
                if held:
                    raise ValueError('Release held keys before changing devices.')
                if not isinstance(channel, _MacroDeviceChannel):
                    raise ValueError('Device actions are unavailable in this macro.')
                channel.device_action(action, step['device'])
                previous_tap = None
                if step.get('halt'):
                    return True
                continue
            if action == 'choose':
                state = _hen_status(config)
                if state not in ('loaded', 'not_loaded'):
                    raise ValueError('HEN detection is disabled; enable it in HEN settings.' if state == 'disabled' else 'HEN status unavailable; Choose stopped.')
                target = step['if_hen' if state == 'loaded' else 'if_no_hen']
                if not target:
                    if step.get('halt'):
                        return True
                    continue
                if target in stack or len(stack) >= 8:
                    raise ValueError('Choose contains a circular or excessively nested macro.')
                if held:
                    raise ValueError('Release held keys before a Choose step.')
                tap_state[0] = previous_tap
                halted = _play_held_steps(channel, _guarded_branch(target, config), stop, config=config, stack=(*stack, target), tap_state=tap_state, job=job)
                previous_tap = tap_state[0]
                if halted or step.get('halt') or stop.is_set():
                    return True
                continue
            if action == 'choose_check':
                result = _custom_health_check({'ip': step.get('check_ip', ''), 'port': int(step['check_port']) if step.get('check_port') else None})
                status = result.get('status')
                if status not in ('reachable', 'unreachable'):
                    raise ValueError('Network check unavailable; Choose stopped.')
                target = step.get('if_reachable') if status == 'reachable' else step.get('if_unreachable')
                if target:
                    if target in stack or len(stack) >= 8: raise ValueError('Choose contains a circular or excessively nested macro.')
                    if held: raise ValueError('Release held keys before a Choose step.')
                    tap_state[0] = previous_tap
                    halted = _play_held_steps(channel, _guarded_branch(target, config), stop, config=config, stack=(*stack, target), tap_state=tap_state, job=job)
                    previous_tap = tap_state[0]
                    if halted or stop.is_set(): return True
                if step.get('halt'): return True
                continue
            if action == "delay":
                previous_tap = None
                if step.get("halt"):
                    return True
                continue
            if action == "wait_hen":
                try:
                    if _wait_for_hen(config, step.get("timeout", 15), stop, job):
                        previous_tap = None
                except TimeoutError:
                    if step.get("on_timeout", "stop") != "continue":
                        raise
                    previous_tap = None
                if step.get("halt"):
                    return True
                continue
            if action in ("wait_check", "poll_check"):
                deadline = time.monotonic() + step.get('timeout', 30)
                target = {'ip': step.get('check_ip', ''), 'port': int(step['check_port']) if step.get('check_port') else None}
                interval = step.get('poll_interval', 1) if action == 'poll_check' else 1
                check_id = step.get('check_id') if action == 'poll_check' else None
                while time.monotonic() < deadline:
                    try:
                        result = _custom_health_check(target)
                    except (ValueError, OSError):
                        result = {'status': 'unknown'}
                    if job is not None and isinstance(check_id, str) and check_id:
                        # Replace the snapshot atomically while HTTP clients read the job.
                        # Keep only the latest result for each saved check.
                        sample = {**target, 'status': result.get('status', 'unknown'),
                                  'checked_at': result.get('checked_at') or datetime.now(timezone.utc).isoformat()}
                        job['poll_results'] = {**job.get('poll_results', {}), check_id: sample}
                    if result.get('status') == 'reachable':
                        break
                    remaining = max(0, deadline - time.monotonic())
                    if stop.wait(min(interval, remaining)):
                        return False
                else:
                    raise TimeoutError('Network check did not become reachable before timeout.')
                if step.get('halt'): return True
                continue
            if action == "text":
                if held:
                    raise ValueError('Release held keys before a text action.')
                _send_text_channel(channel, step["text"], stop)
                held.clear()
                previous_tap = None
                if step.get("halt"):
                    return True
                continue
            if action == "hold":
                held[key] = None
                channel.sendall(_held_report(held, tv=tv))
                _trace_key(key, "Hold")
                if "duration" in step:
                    if stop.wait(step["duration"]):
                        break
                    held.pop(key)
                    channel.sendall(_held_report(held, tv=tv))
                    _trace_key(key, "Release")
                previous_tap = None
            elif action == "release":
                held.pop(key, None)
                channel.sendall(_held_report(held, tv=tv))
                _trace_key(key, "Release")
                previous_tap = None
            else:
                baseline = _held_report(held, tv=tv)
                press_count = step.get("count", 1)
                if step.get('hen_aware') and config is not None:
                    state = _hen_status(config)
                    if state not in ('loaded', 'not_loaded'):
                        raise ValueError('HEN detection is disabled; enable it in HEN settings.' if state == 'disabled' else 'HEN status unavailable; HEN-aware action stopped.')
                    hen_loaded = state == 'loaded'
                if step.get('hen_aware') and 'hen_base' in step:
                    press_count = (step['hen_base'] if hen_loaded else
                                   max(0, min(20, step['hen_base'] + step['no_hen_adjustment'])))
                elif step.get("hen_aware") and hen_loaded:
                    hen_count = step["hen_count"]
                    press_count = max(1, press_count - 1) if hen_count == -1 else hen_count
                    if "hen_adjustment" in step:
                        press_count = max(0, min(20, step.get("count", 1) + step["hen_adjustment"]))
                for _ in range(press_count):
                    if stop.is_set():
                        return
                    if previous_tap == key and key in macros.reliability_keys():
                        macros.send(channel, "f24")
                    channel.sendall(_held_report((*held, key), tv=tv))
                    _trace_key(key)
                    if stop.wait(.05):
                        return
                    channel.sendall(baseline)
                    channel.sendall(baseline)
                    if stop.wait(.25):
                        return
                    previous_tap = key
            if step.get("halt"):
                return True
    finally:
        tap_state[0] = previous_tap
        channel.sendall(RELEASE_REPORT)


def _wait_console_online(config, timeout, fixed_delay, stop, job):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if stop.is_set():
            return False
        try:
            state = setup_ui.power(config)
        except (OSError, ValueError, KeyError):
            state = "unknown"
        if state in ("on", "connected via Bluetooth"):
            if job is not None:
                job.update(progress="Console is online", activity="Console online")
            if fixed_delay:
                if job is not None:
                    job.update(progress=f"Waiting {fixed_delay}s after the console came online", activity="Waiting after console online")
                if stop.wait(fixed_delay):
                    return False
            return True
        remaining = max(0, int(deadline - time.monotonic()))
        message = f"Waiting for console to become available · {remaining}s left"
        if job is not None:
            job.update(progress=message, activity=message)
        if stop.wait(1):
            return False
    raise TimeoutError(f"Console did not become available within {timeout:g} seconds.")


class SafetyCheckBlocked(ValueError):
    pass


def _require_macro_guard(options, config):
    check = options.get('guard_check')
    if not check:
        return
    status = 'unknown'
    if check == 'builtin:ps5':
        if config.get('device_type') == 'tv' or not config.get('ip'):
            raise SafetyCheckBlocked('Safety check needs a configured PS5 target.')
        try:
            power = setup_ui.power(config)
        except (OSError, ValueError, KeyError):
            power = 'unknown'
        if power in ('on', 'connected via Bluetooth', 'reachable'):
            status = 'reachable'
        elif power in ('off', 'standby', 'off or unreachable'):
            status = 'unreachable'
    else:
        if not options.get('guard_ip'):
            raise SafetyCheckBlocked('Safety check needs an address. Re-select the check and save the macro.')
        target = {'ip': options['guard_ip'], 'port': int(options.get('guard_port') or 0) or None}
        try:
            status = _custom_health_check(target)['status']
        except (OSError, ValueError):
            status = 'unknown'
    if status == 'unknown' and options.get('guard_ignore') is True:
        return
    if status != options['guard_state']:
        expected = 'available' if options['guard_state'] == 'reachable' else 'unavailable'
        raise SafetyCheckBlocked(f'Safety check blocked the macro. Required {expected}, got {status}.')


def _prepare_macro_target(options, config, stop):
    target = options.get('device')
    if target and target != config.get('console') and options.get('guard_check') == 'builtin:ps5':
        config = setup_ui.saved_device_config(target)
    _require_macro_guard(options, config)
    if stop.is_set():
        return config
    return setup_ui.select_device(target) if target else config


def _guarded_branch(name, config):
    with CONFIG_LOCK:
        steps, options = _steps(name), _macro_options(name)
    _require_macro_guard(options, config)
    return steps


def _claim_macro_job(job_id):
    # Serialize the transition with /cancel so an acknowledged cancellation
    # cannot race a worker into sending its first action.
    with CUSTOM_JOB_LOCK:
        if JOBS[job_id]["state"] == "cancelled":
            CUSTOM_STOPS.pop(job_id, None)
            return False
        JOBS[job_id]["state"] = "running"
        return True


def _start_custom_job(job_id, name, config, steps, hen_loaded=False, options=None, *, refresh_config=False):
    stop = threading.Event()
    with CUSTOM_JOB_LOCK:
        if not LOCK.acquire(blocking=False):
            raise RuntimeError("keyboard is busy")
        if PAIR.active() or controller_scan.active():
            LOCK.release()
            raise RuntimeError('Finish Bluetooth scanning or pairing first.')
        CUSTOM_STOPS[job_id] = stop
        JOBS[job_id] = {"id": job_id, "name": name, "state": "queued"}

    def run():
        nonlocal config
        started_at = datetime.now(timezone.utc)
        if not _claim_macro_job(job_id):
            LOCK.release()
            return
        state, error = "done", None
        try:
            if not stop.is_set():
                job_options = options or _macro_options(name)
                if refresh_config:
                    config = setup_ui.read()
                config = _prepare_macro_target(job_options, config, stop)
                if stop.is_set():
                    return
                if job_options.get("wake"):
                    JOBS[job_id].update(progress="Sending wake request", activity="Waking console")
                    result = setup_ui.wake(config)
                    JOBS[job_id].update(wake=result)
                    _wait_console_online(config, job_options.get("timeout", 90), job_options.get("fixed_delay", 0), stop, JOBS[job_id])
                if not stop.is_set():
                    defer = bool(steps and steps[0].get('action') in ('connect_device', 'disconnect_device', 'wake_ps5', 'delay', 'wait_check', 'poll_check'))
                    with _MacroDeviceChannel(config, defer=defer) as channel:
                        halted = _play_held_steps(channel, steps, stop, hen_loaded, config=config, stack=(name,), job=JOBS[job_id])
                        if halted and not stop.is_set():
                            JOBS[job_id]["halted"] = True
        except SafetyCheckBlocked as exc:
            state, error = "failed", str(exc)
        except Exception:
            state, error = "failed", "Macro failed. Check the console before retrying."
        finally:
            with CUSTOM_JOB_LOCK:
                CUSTOM_STOPS.pop(job_id, None)
                LOCK.release()
            state = "stopped" if stop.is_set() and not error else state
            _finish_named_macro(job_id, name, state, error=error, started_at=started_at)
    try:
        threading.Thread(target=run, daemon=True).start()
    except RuntimeError:
        with CUSTOM_JOB_LOCK:
            CUSTOM_STOPS.pop(job_id, None)
            JOBS.pop(job_id, None)
            LOCK.release()
        raise


def _finish_named_macro(job_id, name, state, **details):
    started_at = details.pop("started_at", None)
    _record_macro_result(name, state, started_at)
    if state == "failed":
        _event("Macro failed", "error", phase="failed", job_id=job_id)
    JOBS[job_id].update(state=state, **details)


def _run_macro_job(name, config, hen_loaded=False, options=None, *, refresh_config=False):
    with CONFIG_LOCK:
        steps = _steps(name)
        options = _macro_options(name) if options is None else options
    job_id = uuid.uuid4().hex
    if any("action" in step for step in steps) or options.get("wake"):
        _start_custom_job(job_id, name, config, steps, hen_loaded, options, refresh_config=refresh_config)
        return job_id
    stop = threading.Event()
    with CUSTOM_JOB_LOCK:
        CUSTOM_STOPS[job_id] = stop
        JOBS[job_id] = {"id": job_id, "name": name, "state": "queued"}
    def run():
        nonlocal config
        if not _claim_macro_job(job_id):
            return
        started_at = datetime.now(timezone.utc)
        acquired = False
        state, details = "stopped", {}
        try:
            if stop.is_set():
                return
            acquired = LOCK.acquire(blocking=False)
            if not acquired:
                raise RuntimeError("keyboard is busy")
            if PAIR.active() or controller_scan.active():
                raise RuntimeError('Finish Bluetooth scanning or pairing first.')
            if refresh_config:
                config = setup_ui.read()
            config = _prepare_macro_target(options, config, stop)
            if stop.is_set():
                return
            outcome = macros.run(config, steps, hen_loaded, stop=stop, release_lock=False, on_key=_trace_key)
            state = "stopped" if stop.is_set() else outcome
            details = {"result": {"message": macros.status}}
        except SafetyCheckBlocked as exc:
            state, details = "failed", {"error": str(exc)}
        except Exception:
            state, details = "failed", {"error": "Macro failed. Check the console before retrying."}
        finally:
            if acquired:
                LOCK.release()
            with CUSTOM_JOB_LOCK:
                CUSTOM_STOPS.pop(job_id, None)
            _finish_named_macro(job_id, name, state, started_at=started_at, **details)
    try:
        threading.Thread(target=run, daemon=True).start()
    except RuntimeError:
        with CUSTOM_JOB_LOCK:
            CUSTOM_STOPS.pop(job_id, None)
            JOBS.pop(job_id, None)
        raise
    return job_id


def _send_code(channel, code: int, mask: int = 0, hold: float = .10, gap: float = .35, stop=None) -> bool:
    report = bytes([0xA1, mask, 0, code, 0, 0, 0, 0, 0])
    channel.sendall(report)
    try:
        if stop is not None:
            stop.wait(hold)
        else:
            time.sleep(hold)
    finally:
        channel.sendall(bytes([0xA1]) + bytes(8))
    if stop is not None:
        if stop.wait(gap):
            return False
    else:
        time.sleep(gap)
    return stop is None or not stop.is_set()


def _begin_direct_action():
    with ACTION_STATE_LOCK:
        if not LOCK.acquire(blocking=False):
            raise RuntimeError("keyboard is busy")
        if PAIR.active() or controller_scan.active():
            LOCK.release()
            raise RuntimeError('Finish Bluetooth scanning or pairing first.')
        ACTION_STOP.clear()


def _send_keys(config: dict, keys: list[str], delay: float, *, trace=True, refresh_config=False) -> None:
    if not keys or len(keys) > 128:
        raise ValueError("keys must contain between 1 and 128 items")
    normalized = [str(key).lower() for key in keys]
    reports = [_key_report(key) for key in normalized]
    if not 0 <= delay <= 10:
        raise ValueError("delay must be between 0 and 10 seconds")
    _begin_direct_action()
    try:
        if refresh_config:
            config = setup_ui.read()
        with macros.keyboard(config["console"]) as channel:
            previous = None
            for index, key in enumerate(normalized):
                if index:
                    if ACTION_STOP.wait(delay):
                        return
                if ACTION_STOP.is_set():
                    return
                if previous == key and key in macros.reliability_keys():
                    macros.send(channel, "f24", stop=ACTION_STOP)
                # Reuse the exact DietPi timing for navigation and the PS5 X
                # mapping.  Other HID keys use the same report channel with a
                # conservative full-keyboard hold/release.
                transport_key = "enter" if key == "cross" else key
                if trace:
                    _trace_key(key)
                if config.get('device_type') == 'tv' and key.split('+')[-1] in ('enter', 'return', 'select', 'cross'):
                    if not _send_code(channel, 40, reports[index][1], stop=ACTION_STOP):
                        return
                elif config.get('device_type') == 'tv' and transport_key in ('up', 'down', 'left', 'right'):
                    if not _send_code(channel, *reports[index], hold=.06, gap=.08, stop=ACTION_STOP):
                        return
                elif transport_key in macros.KEYS:
                    macros.send(channel, transport_key, stop=ACTION_STOP)
                else:
                    if not _send_code(channel, *reports[index], stop=ACTION_STOP):
                        return
                previous = key
    finally:
        LOCK.release()


def _send_shortcut(config, kind, *, refresh_config=False):
    if kind not in ("home", "control_center"):
        raise ValueError("Unknown PS5 shortcut.")
    _begin_direct_action()
    try:
        if refresh_config:
            config = setup_ui.read()
        with macros.keyboard(config["console"]) as channel:
            _trace_key("pause", "Hold" if kind == "home" else "Tap")
            if kind == "home":
                _send_code(channel, KEYCODES["pause"], hold=1.5, gap=.35, stop=ACTION_STOP)
            else:
                macros.send(channel, "pause", stop=ACTION_STOP)
    finally:
        LOCK.release()


def _send_text(config: dict, value: str, delay: float, *, refresh_config=False) -> None:
    if not isinstance(value, str) or not value or len(value) > 64:
        raise ValueError("text must contain between 1 and 64 characters")
    keys = []
    for char in value:
        if char == " ":
            keys.append("space")
        elif char.isalpha() and char.lower() in KEYCODES:
            if char.isupper():
                keys.append("shift+" + char.lower())
            else:
                keys.append(char.lower())
        elif char in KEYCODES:
            keys.append(char)
        else:
            raise ValueError(f"unsupported text character: {char!r}")
    _begin_direct_action()
    try:
        if refresh_config:
            config = setup_ui.read()
        with macros.keyboard(config["console"]) as channel:
            _send_text_channel(channel, value, ACTION_STOP)
    finally:
        LOCK.release()


def _text_keys(value: str) -> list[str]:
    keys = []
    for char in value:
        if char == " ":
            keys.append("space")
        elif char.isalpha() and char.lower() in KEYCODES:
            keys.append(("shift+" if char.isupper() else "") + char.lower())
        elif char in KEYCODES:
            keys.append(char)
        else:
            raise ValueError(f"unsupported text character: {char!r}")
    return keys


def _send_key_sequence(channel, keys: list[str], delay: float, stop=None) -> None:
    previous = None
    for index, key in enumerate(keys):
        if stop and stop.is_set():
            return
        if index:
            if stop is not None:
                if stop.wait(delay):
                    return
            else:
                time.sleep(delay)
        base = key.rsplit("+", 1)[-1]
        if previous == base and base in macros.reliability_keys():
            macros.send(channel, "f24", stop=stop)
        code, mask = _key_report(key)
        if base in macros.KEYS and not mask:
            macros.send(channel, base, stop=stop)
        else:
            if not _send_code(channel, code, mask, stop=stop):
                return
        previous = base


def _send_text_channel(channel, value: str, stop=None) -> None:
    # F24 is deliberately sent before every macro text step: it prevents the
    # first characters from being lost by the console's text-field focus.
    macros.send(channel, "f24", stop=stop)
    _send_key_sequence(channel, _text_keys(value), .1, stop)


def stop_active() -> bool:
    with ACTION_STATE_LOCK:
        ACTION_STOP.set()
        macros.stop_active()
    return True


class Handler(BaseHTTPRequestHandler):
    server_version = "PRKey/0.1"

    def log_message(self, fmt, *args):
        return

    def _web_login(self) -> bool:
        token = prkey.token()
        if not token:
            return False
        header = self.headers.get("Authorization", "")
        return any(hmac.compare_digest(header, "Basic " + base64.b64encode(f"{name}:{token}".encode()).decode())
                   for name in ("prkey",))

    def _authorized(self) -> bool:
        # Keep the existing DietPi web password usable during cutover while
        # allowing a separately named token for fresh deployments.
        token = prkey.token()
        if not token:
            return True
        header = self.headers.get("Authorization", "")
        if hmac.compare_digest(header, f"Bearer {token}"):
            return True
        try:
            generated = (DATA / 'api-token').read_text().strip()
        except OSError:
            generated = ''
        return bool(generated and hmac.compare_digest(header, f"Bearer {generated}")) or self._web_login()

    def _reject_auth(self):
        if self.headers.get("Authorization"):
            _event("Authentication credentials rejected", "warning", phase="authentication")
        else:
            _event("Authentication required (initial challenge)", phase="authentication")
        body = b'{"error":"unauthorized"}'
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Press Rehearsal"')
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        limit = 16 * 1024 * 1024 if urlsplit(self.path).path == "/api/v1/backup/restore" else 8192
        if not 0 <= length <= limit:
            raise ValueError("request body too large")
        value = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(value, dict):
            raise ValueError("JSON object required")
        return value

    def do_GET(self):
        if not self._authorized():
            return self._reject_auth()
        path = urlsplit(self.path).path
        if path == "/api/v1/notifications":
            return _json(self, 200, {"enabled": ha_bridge.notifications_configured()})
        if path == "/":
            try:
                body = render_console()
            except FileNotFoundError:
                return _json(self, 404, {"error": "web panel unavailable"})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/v1/status":
            with EVENT_LOCK:
                last_event = EVENT_LOG[-1] if EVENT_LOG else None
                last_error = next((item["message"] for item in reversed(EVENT_LOG) if item["level"] == "error"), "")
            return _json(self, 200, {"supported": macros.supported(),
                                     "active": macros.active(),
                                     "macro": macros.report(),
                                     "jobs": [_job_summary(job) for job in list(JOBS.values())],
                                     "activity": last_event["message"] if last_event else "Idle",
                                     "last_error": last_error})
        if path == "/api/v1/connection":
            return _json(self, 200, {"supported": macros.supported(), "active": macros.active()})
        if path == '/api/v1/boot/status':
            return _json(self, 200, {'active': macros.active(), 'status': macros.status})
        if path == '/api/v1/setup':
            return _json(self, 200, setup_ui.read())
        if path == '/api/v1/remote-config':
            with CONFIG_LOCK:
                return _json(self, 200, {'configured': remote_config.FILE.is_file(), 'config': remote_config.read(),
                                         'revision': remote_config.revision()})
        if path == '/api/v1/devices':
            return _json(self, 200, {'devices': setup_ui.devices()})
        if path == '/api/v1/setup/keyboard':
            return _json(self, 200, setup_ui.keyboard_status(pairing.available()))
        if path == '/api/v1/health':
            config = setup_ui.read()
            keyboard = setup_ui.keyboard_status(pairing.available())
            try:
                power = _current_power()
            except Exception:
                power = 'unknown'
            return _json(self, 200, {'keyboard': keyboard, 'power': power,
                                     'hen': ha_bridge.hen_status()})
        if path == '/api/v1/setup/controllers':
            return _json(self, 200, {'devices': controller_usb.controllers()})
        if path == '/api/v1/power/status':
            return _json(self, 200, {'power': _current_power()})
        if path == '/api/v1/hen':
            status = _hen_status(setup_ui.read())
            _event('HEN check: ' + status.replace('_', ' '), phase='hen_check')
            return _json(self, 200, {'status': status, 'checked_at': ha_bridge.hen_status()['checked_at'],
                                     **_hen_settings()})
        if path == '/api/v1/settings/hen':
            return _json(self, 200, _hen_settings())
        if path == '/api/v1/recording':
            return _json(self, 200, _recording_state())
        if path == '/api/v1/macro-history':
            with HISTORY_LOCK:
                runs = _read_macro_history(DATA / "macro-history.json")
            return _json(self, 200, {"runs": runs})
        if path == '/api/v1/log':
            with EVENT_LOCK:
                events = list(EVENT_LOG)
                tracing = keypress_logging
                visible = sorted([*events, *KEYPRESS_LOG], key=lambda entry: entry["at"]) if KEYPRESS_LOG else events
            return _json(self, 200, {"events": visible, "keypress_logging": tracing,
                                     "current_phase": events[-1].get("phase", "activity") if events else "idle",
                                     "last_error": next((item["message"] for item in reversed(events) if item["level"] == "error"), "")})
        if path == '/api/v1/backup':
            try:
                with CONFIG_LOCK:
                    backup = _backup_payload()
            except (ValueError, OSError) as exc:
                return _json(self, 500, {'error': str(exc)})
            return _json(self, 200, backup)
        if path == '/api/v1/macros/recovery':
            records = []
            if RECOVERY.is_dir():
                for path_item in sorted(RECOVERY.glob("*/*.json"), reverse=True):
                    if path_item.parent.name == "__backup__":
                        continue
                    try:
                        item = json.loads(path_item.read_text())
                        records.append({"id": str(path_item.relative_to(RECOVERY)), "name": item.get("name"),
                                        "deleted": bool(item.get("deleted")), "steps": item.get("steps", []),
                                        "options_unavailable": bool(item.get("options_unavailable"))})
                    except (OSError, ValueError):
                        continue
            return _json(self, 200, {"versions": records[:100]})
        if path == '/api/v1/payloads':
            return _json(self, 200, {"payloads": payloads.list_saved(),
                                     "refreshed_at": payloads.last_refresh()})
        if path.startswith("/api/v1/jobs/"):
            job = JOBS.get(path.rsplit("/", 1)[-1])
            return _json(self, 200, dict(job)) if job else _json(self, 404, {"error": "unknown job"})
        if path == "/api/v1/keycodes":
            return _json(self, 200, {"keys": sorted(KEYCODES), "verified": {"enter": 88, "cross": 88}})
        if path == "/api/v1/settings/reliability":
            return _json(self, 200, {"keys": macros.reliability_keys(), "separator": "f24"})
        if path == "/api/v1/settings/timing":
            return _json(self, 200, {"boot_delay": setup_ui.read().get("delay", 20)})
        if path == "/api/v1/macros":
            return _json(self, 200, {"macros": _macro_names()})
        if path.startswith("/api/v1/macros/"):
            name = path[len("/api/v1/macros/"):]
            try:
                exporting = name.endswith('/export')
                macro_name = name[:-7].rstrip('/') if exporting else name
                with CONFIG_LOCK:
                    value = {"name": macro_name, "steps": _steps(macro_name), "options": _macro_options(macro_name)}
                if exporting:
                    value.update(format="prkey-macro", version=1)
                return _json(self, 200, value)
            except (KeyError, ValueError, json.JSONDecodeError):
                return _json(self, 404, {"error": "unknown macro"})
        return _json(self, 404, {"error": "not found"})

    def do_POST(self):
        if not self._authorized():
            return self._reject_auth()
        path = urlsplit(self.path).path
        writes_config = (path.startswith('/api/v1/settings/') or
                         path in ('/api/v1/backup/restore', '/api/v1/setup', '/api/v1/payloads/refresh', '/api/v1/remote-config') or
                         (path.startswith('/api/v1/macros/') and not path.endswith(('/run', '/stop'))))
        with CONFIG_LOCK if writes_config else nullcontext():
            return self._post(path)

    def _post(self, path):
        global keypress_logging
        data = {}
        try:
            data = self._body()
            if path == "/api/v1/notifications":
                origin = self.headers.get("Origin")
                if origin and origin not in ("http://" + self.headers.get("Host", ""), "https://" + self.headers.get("Host", "")):
                    return _json(self, 403, {"error": "Notifications must come from this page."})
                if not ha_bridge.notifications_configured():
                    return _json(self, 503, {"error": "PS5 notifications are not configured."})
                try:
                    ha_bridge.send_notification(data.get("title", ""), data.get("message"))
                except OSError:
                    return _json(self, 503, {"error": "Could not send the notification to the MQTT broker."})
                _event("PS5 notification published", phase="notification")
                return _json(self, 202, {"published": True})
            if path == '/api/v1/health/check':
                origin = self.headers.get('Origin')
                if origin and origin not in ('http://' + self.headers.get('Host', ''), 'https://' + self.headers.get('Host', '')):
                    return _json(self, 403, {'error': 'Checks must come from this page.'})
                return _json(self, 200, _custom_health_check(data))
            if path == '/api/v1/log/clear':
                with EVENT_LOCK:
                    EVENT_LOG.clear()
                    KEYPRESS_LOG.clear()
                return _json(self, 200, {'cleared': True})
            if path == '/api/v1/log/keypresses':
                origin = self.headers.get('Origin')
                if origin and origin not in ('http://' + self.headers.get('Host', ''), 'https://' + self.headers.get('Host', '')):
                    return _json(self, 403, {'error': 'Change keypress logging from this page.'})
                enabled = data.get("enabled")
                if type(enabled) is not bool:
                    raise ValueError("Choose whether to log keypresses.")
                with EVENT_LOCK:
                    try:
                        _replace_file(DATA / "keypress-logging.json", _json_bytes(enabled))
                    except OSError:
                        return _json(self, 503, {"error": "Could not save the keypress logging setting."})
                    keypress_logging = enabled
                    if not enabled:
                        KEYPRESS_LOG.clear()
                return _json(self, 200, {"keypress_logging": enabled})
            if path == '/api/v1/api-token':
                origin = self.headers.get('Origin', '')
                if not self._web_login() or origin not in ('http://' + self.headers.get('Host', ''), 'https://' + self.headers.get('Host', '')):
                    return _json(self, 403, {'error': 'Sign in through the web panel to manage the API token.'})
                action = data.get('action')
                token_path = DATA / 'api-token'
                if action == 'generate':
                    DATA.mkdir(parents=True, exist_ok=True)
                    token = secrets.token_urlsafe(32)
                    with tempfile.NamedTemporaryFile(mode='w', dir=DATA, delete=False) as temp:
                        try:
                            temp.write(token)
                            temp.flush()
                            os.fsync(temp.fileno())
                            os.replace(temp.name, token_path)
                        finally:
                            if os.path.exists(temp.name):
                                os.unlink(temp.name)
                    return _json(self, 200, {'token': token})
                if action == 'reveal':
                    try:
                        return _json(self, 200, {'token': token_path.read_text().strip()})
                    except FileNotFoundError:
                        return _json(self, 404, {'error': 'Generate a token first.'})
                raise ValueError('Choose generate or reveal.')
            config = setup_ui.read()
            if path == '/api/v1/devices':
                origin = self.headers.get('Origin')
                if origin and origin not in ('http://' + self.headers.get('Host', ''), 'https://' + self.headers.get('Host', '')):
                    return _json(self, 403, {'error': 'Device requests must come from this page.'})
                action = data.get('action')
                if action not in ('select', 'connect', 'disconnect', 'rename'):
                    raise ValueError('Choose select, connect, disconnect, or rename.')
                if PAIR.active() or controller_scan.active():
                    return _json(self, 409, {'error': 'Finish Bluetooth scanning or pairing first.'})
                _begin_direct_action()
                try:
                    config = setup_ui.read()
                    address = setup_ui.validate_address(str(data.get('device', '')).strip().upper().replace('-', ':'))
                    if action == 'rename':
                        return _json(self, 200, {'devices': setup_ui.rename_device(address, data.get('name', ''))})
                    if action == 'disconnect':
                        if address != config.get('console'):
                            raise ValueError('Select the device before disconnecting it.')
                        macros.close_tv_keyboard()
                        setup_ui.disconnect_device(address)
                    else:
                        macros.close_tv_keyboard()
                        config = setup_ui.select_device(address)
                        if action == 'connect':
                            with macros.keyboard(address, keep=True):
                                pass
                    return _json(self, 200, {'device': address, 'action': action, 'setup': config})
                finally:
                    LOCK.release()
            if path.startswith('/api/v1/setup'):
                origin = self.headers.get('Origin')
                if origin and origin not in ('http://' + self.headers.get('Host', ''), 'https://' + self.headers.get('Host', '')):
                    return _json(self, 403, {'error': 'Setup requests must come from this page.'})
                if path == '/api/v1/setup/controllers':
                    action = data.get('action')
                    if action == 'start':
                        if not LOCK.acquire(blocking=False):
                            return _json(self, 409, {'error': 'Finish the active macro or input first.'})
                        try:
                            if PAIR.active():
                                return _json(self, 409, {'error': 'Finish pairing first.'})
                            return _json(self, 200, controller_scan.request(action))
                        finally:
                            LOCK.release()
                    return _json(self, 200, controller_scan.request(action))
                if path == '/api/v1/setup/pair':
                    if data.get('action') == 'start':
                        if not LOCK.acquire(blocking=False):
                            return _json(self, 409, {'error': 'Finish the active macro or input first.'})
                        try:
                            if controller_scan.active():
                                return _json(self, 409, {'error': 'Finish scanning first.'})
                            macros.close_tv_keyboard()
                            return _json(self, 200, PAIR.request(data))
                        finally:
                            LOCK.release()
                    return _json(self, 200, PAIR.request(data))
                if path in ('/api/v1/setup', '/api/v1/setup/check'):
                    if not LOCK.acquire(blocking=False):
                        return _json(self, 409, {'error': 'Finish the active macro or input first.'})
                    try:
                        if PAIR.active() or controller_scan.active():
                            return _json(self, 409, {'error': 'Finish scanning or pairing first.'})
                        if path == '/api/v1/setup':
                            macros.close_tv_keyboard()
                        return _json(self, 200, (setup_ui.save if path == '/api/v1/setup' else setup_ui.check)(data))
                    finally:
                        LOCK.release()
            if path == '/api/v1/remote-config':
                revision = data.pop('_revision', None)
                if not isinstance(revision, str):
                    return _json(self, 428, {'error': 'Remote settings need a current revision.'})
                if revision != remote_config.revision():
                    return _json(self, 409, {'error': 'Remote settings changed elsewhere.'})
                saved = remote_config.save(data)
                return _json(self, 200, {**saved, '_revision': remote_config.revision()})
            if path == '/api/v1/recording':
                global RECORDING
                action = data.get('action')
                with _recording_admission(), RECORDING_LOCK:
                    if action == 'start':
                        if RECORDING is not None:
                            raise RecordingBusy('Recording is already active.')
                        target = data.get('target', '')
                        if not isinstance(target, str) or (target and not NAME_RE.fullmatch(target)):
                            raise ValueError('Choose a valid macro for the recording.')
                        RECORDING = {'steps': [], 'send_keys': bool(data.get('send_keys', True)),
                                     'started_at': datetime.now(timezone.utc).isoformat(), 'last_at': None,
                                     'target': target, 'id': uuid.uuid4().hex}
                        _event('Recording started' + ('; remote presses will be sent to the console.' if RECORDING['send_keys'] else '; capture-only mode, no keys will be sent.'), phase='recording')
                        result = {"recording": True, "steps": [], "send_keys": RECORDING["send_keys"],
                                  "started_at": RECORDING["started_at"], "target": target, "id": RECORDING['id']}
                    elif action in ('stop', 'cancel'):
                        expected_id = data.get('id', '')
                        if expected_id and RECORDING and RECORDING.get('id') and expected_id != RECORDING['id']:
                            raise RecordingBusy('The active recording has changed. Refresh before stopping it.')
                        expected = data.get('target', '')
                        if expected and RECORDING and RECORDING.get('target') and expected != RECORDING['target']:
                            raise RecordingBusy('The active recording belongs to a different macro.')
                        result = {"recording": False,
                                  "steps": copy.deepcopy(RECORDING["steps"]) if RECORDING else [],
                                  "send_keys": RECORDING["send_keys"] if RECORDING else True,
                                  "target": RECORDING.get('target', '') if RECORDING else '',
                                  "started_at": RECORDING["started_at"] if RECORDING else None}
                        RECORDING = None
                        _event('Recording cancelled.' if action == 'cancel' else 'Recording stopped.', phase='recording_stopped')
                    else:
                        raise ValueError('Recording action must be start, stop, or cancel.')
                return _json(self, 200, result)
            if path == '/api/v1/backup/restore':
                return _json(self, 200, _restore_backup(data.get('backup', data), data.get('mode', 'merge')))
            if path == '/api/v1/macros/import':
                value = data.get('macro', data)
                name, steps = _validate_import_macro(value)
                return _json(self, 201, _write_macro_with_options(name, steps, value.get('options'), allow_held_text=True))
            if path.startswith('/api/v1/macros/') and path.endswith('/restore'):
                name = path[len('/api/v1/macros/'):-len('/restore')]
                recovery_id = str(data.get('id', '')).strip()
                candidate = RECOVERY / recovery_id
                if (not NAME_RE.fullmatch(name) or candidate.parent != RECOVERY / name
                        or candidate.suffix != '.json' or not candidate.is_file()):
                    raise ValueError('Choose a valid recovery version for this macro.')
                restored = json.loads(candidate.read_text())
                restored_name, steps = _validate_import_macro(restored)
                if restored_name != name:
                    raise ValueError('Choose a valid recovery version for this macro.')
                result = _write_macro_with_options(name, steps, restored.get('options'), allow_held_text=True)
                return _json(self, 200, result)
            if path == '/api/v1/payloads/refresh':
                return _json(self, 200, {'payloads': payloads.refresh(config)})
            if path == '/api/v1/payloads/start':
                return _json(self, 202, {'payload': data.get('id'), 'result': payloads.start(config, data.get('id'), bool(data.get('update', False)))})
            if (PAIR.active() or controller_scan.active()) and (path in ('/api/v1/keys', '/api/v1/text', '/api/v1/shortcut/home', '/api/v1/shortcut/control-center', '/api/v1/power/on', '/api/v1/power/flow') or path.endswith('/run')):
                return _json(self, 409, {'error': 'Finish Bluetooth scanning or pairing first.'})
            if path == "/api/v1/keys":
                keys = data.get("keys", [])
                normalized = [str(key).lower() for key in keys]
                if not normalized or len(normalized) > 128:
                    raise ValueError("keys must contain between 1 and 128 items")
                separator = data.get("reliability_separator", False)
                if type(separator) is not bool or (separator and normalized != ['f24']):
                    raise ValueError("A reliability separator must be a single F24 key.")
                for key in normalized:
                    _key_report(key)
                with _recording_admission():
                    send = _recording_should_send()
                    if send:
                        _send_keys(config, normalized, float(data.get("inter_key_delay", .1)), trace=not separator, refresh_config=True)
                    recorded = False if separator else _record_actions([{"action": "tap", "key": key, "count": 1} for key in normalized], float(data.get("inter_key_delay", .1)))
                return _json(self, 200, {"sent": data["keys"], "sent_to_device": send, "recorded": recorded})
            if path == "/api/v1/text":
                value = data.get("text", "")
                _text_keys(value)
                with _recording_admission():
                    send = _recording_should_send()
                    if send:
                        _send_text(config, value, float(data.get("key_delay", .1)), refresh_config=True)
                    recorded = _record_actions([{"action": "text", "text": value}])
                return _json(self, 200, {"sent": data["text"], "sent_to_device": send, "recorded": recorded})
            if path in ('/api/v1/shortcut/home', '/api/v1/shortcut/control-center'):
                kind = 'home' if path.endswith('/home') else 'control_center'
                with _recording_admission():
                    send = _recording_should_send()
                    if send:
                        _send_shortcut(config, kind, refresh_config=True)
                    recorded = _record_actions([{"action": 'home' if kind == 'home' else 'control_center'}])
                return _json(self, 200, {"sent": kind, "sent_to_device": send, "recorded": recorded})
            if path == "/api/v1/settings/reliability":
                keys = data.get("keys")
                if (not isinstance(keys, list) or any(key not in KEYCODES or key == "f24" for key in keys)):
                    raise ValueError("Choose supported keys, excluding F24.")
                return _json(self, 200, {"keys": macros.save_reliability(keys), "separator": "f24"})
            if path == "/api/v1/settings/boot-delay":
                delay = data.get('delay')
                return _json(self, 200, {"boot_delay": setup_ui.save_delay(delay).get("delay", delay)})
            if path == '/api/v1/settings/hen':
                enabled, port = data.get('enabled'), data.get('port')
                if type(enabled) is not bool or type(port) is not int or not 1 <= port <= 65535:
                    raise ValueError('Choose whether HEN detection is enabled and a port from 1-65535.')
                DATA.mkdir(parents=True, exist_ok=True)
                path_settings = DATA / 'hen-settings.json'
                temporary = path_settings.with_suffix('.tmp')
                temporary.write_text(json.dumps({'enabled': enabled, 'port': port}))
                temporary.replace(path_settings)
                ha_bridge.set_hen_status('unknown' if enabled else 'disabled')
                return _json(self, 200, _hen_settings())
            if path == "/api/v1/power/on":
                _begin_direct_action()
                try:
                    result = setup_ui.wake(setup_ui.read())
                finally:
                    LOCK.release()
                _event("Wake request processed", phase="waking")
                return _json(self, 200, result)
            if path == "/api/v1/power/flow":
                result = macros.wake(config, False)
                _event("Wake request processed", phase="waking")
                return _json(self, 200, result)
            if path == "/api/v1/macros/stop":
                with CUSTOM_JOB_LOCK:
                    for stop in CUSTOM_STOPS.values():
                        stop.set()
                    stopped = len(CUSTOM_STOPS)
                action_stopped = stop_active()
                return _json(self, 200, {"stopping": stopped, "boot_stopping": action_stopped,
                                         "actions_stopping": action_stopped})
            if path.startswith("/api/v1/macros/") and path.endswith("/run"):
                name = path[len("/api/v1/macros/"):-len("/run")]
                hen_loaded = data.get("hen_loaded", False)
                if type(hen_loaded) is not bool:
                    raise ValueError("hen_loaded must be true or false.")
                with CONFIG_LOCK:
                    options = dict(_macro_options(name))
                    if isinstance(data.get('wake'), bool):
                        options['wake'] = data['wake']
                    for field in ('timeout', 'fixed_delay'):
                        if field in data:
                            options[field] = data[field]
                    job_id = _run_macro_job(name, config, hen_loaded, options, refresh_config=True)
                return _json(self, 202, {"job_id": job_id})
            if path.startswith("/api/v1/macros/") and path.endswith("/duplicate"):
                source = path[len("/api/v1/macros/"):-len("/duplicate")]
                target = str(data.get("name", "")).strip()
                return _json(self, 201, _write_macro_with_options(target, _steps(source), _macro_options(source)))
            if path.startswith("/api/v1/macros/") and path.count("/") == 4:
                name = path[len("/api/v1/macros/"):]
                if "options" in data and data["options"] is None:
                    raise ValueError("Macro options must be an object.")
                return _json(self, 200, _write_macro_with_options(name, data.get("steps"), data.get('options')))
            if path.startswith("/api/v1/jobs/") and path.endswith("/cancel"):
                job_id = path[len("/api/v1/jobs/"):-len("/cancel")]
                job = JOBS.get(job_id)
                if not job:
                    return _json(self, 404, {"error": "unknown job"})
                with CUSTOM_JOB_LOCK:
                    cancelled = job.get("state") == "queued"
                    if cancelled:
                        job["state"] = "cancelled"
                if cancelled:
                    return _json(self, 200, _job_summary(job))
                return _json(self, 409, {"error": "job is already running or finished", "job": _job_summary(job)})
            if path == "/api/v1/power/off":
                return _json(self, 501, {"error": "define and test a power-off macro first"})
            return _json(self, 404, {"error": "not found"})
        except RecordingBusy as exc:
            return _json(self, 409, {"error": str(exc)})
        except (ValueError, KeyError, RuntimeError, OSError) as exc:
            if path in ("/api/v1/power/on", "/api/v1/power/flow"):
                _event("Wake request failed", "error", phase="failed")
            return _json(self, 400, {"error": str(exc)})

    def do_DELETE(self):
        if not self._authorized():
            return self._reject_auth()
        path = urlsplit(self.path).path
        if not path.startswith("/api/v1/macros/"):
            return _json(self, 404, {"error": "not found"})
        with CONFIG_LOCK:
            return self._delete_macro(path)

    def _delete_macro(self, path):
        try:
            macro = _macro_path(path[len("/api/v1/macros/"):])
            if not macro.is_file():
                return _json(self, 404, {"error": "unknown macro"})
            try:
                _recovery_snapshot(macro.stem, _validate_steps(json.loads(macro.read_text()), allow_held_text=True), deleted=True)
            except (ValueError, OSError, json.JSONDecodeError):
                pass
            macro.unlink()
            meta = _macro_options_path(macro.stem)
            if meta.exists():
                meta.unlink()
            return _json(self, 200, {"deleted": macro.stem})
        except (ValueError, OSError) as exc:
            return _json(self, 400, {"error": str(exc)})


def main() -> None:
    host = prkey.host()
    port = prkey.port()
    history = _read_macro_history(DATA / "macro-history.json")
    if history:
        ha_bridge.set_macro_result(history[0]["macro"], history[0]["outcome"])
    threading.Thread(target=ha_bridge.run, name="ha-bridge", daemon=True).start()
    server = ThreadingHTTPServer((host, port), Handler)
    _event("Keyboard service started", phase="startup")
    server.serve_forever()


if __name__ == "__main__":
    # The boot runner imports this module lazily. Share the live service locks.
    import sys
    sys.modules.setdefault("keyboard_service", sys.modules[__name__])
    main()
