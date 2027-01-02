"""Persistent remote layout and shortcut configuration owned by the host."""
import ipaddress
import hashlib
import json
import re

import prkey


FILE = prkey.data_directory() / "remote-config.json"
DEFAULTS = {
    "shortcuts": ["escape", "options", "create"],
    "power_slots": [None, None, None, None, None],
    "health": {"bluetooth": True, "console": True, "hen": False},
    "tv_health": {"bluetooth": True, "console": False, "hen": False},
    "macro_buttons": [],
    "device_button": {
        "check": "", "mode": "none", "macro": "", "key": "home",
        "reachable": {"mode": "none", "macro": "", "key": "home"},
        "unavailable": {"mode": "none", "macro": "", "key": "home"},
    },
    "controller_scale": 1,
    "layout": "side",
    "face_swap": False,
    "tv_controls": {"navigation": True, "extra_controls": True, "number_pad": False},
    "custom_checks": [],
}
POWER = {"power_off", "power_only", "power_flow", "power_toggle", "power_toggle_boot"}
MODES = {"none", "macro", "key", "conditional"}
KEYS = re.compile(r"^[A-Za-z0-9_+.-]{1,64}$")


def _action(value):
    if not isinstance(value, dict):
        return dict(DEFAULTS["device_button"]["reachable"])
    mode = value.get("mode", "none")
    return {"mode": mode if mode in {"none", "macro", "key"} else "none",
            "macro": str(value.get("macro", ""))[:48],
            "key": str(value.get("key", "home"))[:64]}


def _check(value):
    if not isinstance(value, dict):
        return None
    name = str(value.get("name", "")).strip()[:24]
    address = str(value.get("ip", "")).strip()
    port = str(value.get("port", "")).strip()[:5]
    try:
        ip = ipaddress.ip_address(address)
        valid_ip = ip.version == 4 and ip.is_private
    except ValueError:
        valid_ip = False
    if not name or not valid_ip or (port and (not port.isdigit() or not 1 <= int(port) <= 65535)):
        return None
    return {"id": str(value.get("id", ""))[:64], "name": name, "ip": address,
            "port": port, "state": "offline" if value.get("state") == "offline" else "online",
            "show": value.get("show") is not False}


def normalize(value):
    if not isinstance(value, dict):
        raise ValueError("Remote configuration must be an object.")
    out = {key: value.get(key, default) for key, default in DEFAULTS.items()}
    shortcuts = out["shortcuts"] if isinstance(out["shortcuts"], list) else []
    out["shortcuts"] = [str(item)[:64] for item in shortcuts[:64] if isinstance(item, str)]
    slots = out["power_slots"] if isinstance(out["power_slots"], list) else []
    out["power_slots"] = [item if item in POWER else None for item in slots[:5]]
    out["power_slots"] += [None] * (5 - len(out["power_slots"]))
    health = out["health"] if isinstance(out["health"], dict) else {}
    out["health"] = {key: health.get(key) is True for key in ("bluetooth", "console", "hen")}
    tv_health = out["tv_health"] if isinstance(out["tv_health"], dict) else DEFAULTS["tv_health"]
    out["tv_health"] = {key: tv_health.get(key, default) is True
                        for key, default in DEFAULTS["tv_health"].items()}
    out["macro_buttons"] = [item for item in out["macro_buttons"][:64]
                            if isinstance(item, dict) and isinstance(item.get("macro", ""), str)] \
        if isinstance(out["macro_buttons"], list) else []
    for item in out["macro_buttons"]:
        item["macro"] = item.get("macro", "")[:48]
        item["icon"] = str(item.get("icon", "bolt"))[:32]
        if isinstance(item.get("conditional"), dict):
            conditional = item["conditional"]
            item["conditional"] = {"check": str(conditional.get("check", ""))[:64],
                                   "reachable": _action(conditional.get("reachable")),
                                   "unavailable": _action(conditional.get("unavailable"))}
    button = out["device_button"] if isinstance(out["device_button"], dict) else {}
    mode = button.get("mode", "none")
    out["device_button"] = {"check": str(button.get("check", ""))[:64],
                            "mode": mode if mode in MODES else "none",
                            "macro": str(button.get("macro", ""))[:48],
                            "key": str(button.get("key", "home"))[:64],
                            "reachable": _action(button.get("reachable")),
                            "unavailable": _action(button.get("unavailable"))}
    try:
        scale = float(out["controller_scale"])
    except (TypeError, ValueError):
        scale = 1
    out["controller_scale"] = max(.8, min(1.2, scale))
    out["layout"] = out["layout"] if out["layout"] in ("side", "stacked") else "side"
    out["face_swap"] = out["face_swap"] is True
    tv = out["tv_controls"] if isinstance(out["tv_controls"], dict) else {}
    out["tv_controls"] = {key: tv.get(key) is True for key in ("navigation", "extra_controls", "number_pad")}
    out["custom_checks"] = [item for item in (out["custom_checks"] if isinstance(out["custom_checks"], list) else [])
                            if _check(item)]
    out["custom_checks"] = [_check(item) for item in out["custom_checks"]]
    return out


def read():
    try:
        return normalize(json.loads(FILE.read_text()))
    except FileNotFoundError:
        return normalize(DEFAULTS)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("Saved remote configuration is invalid.") from exc


def revision():
    """Token for the exact persisted file, including the unconfigured state."""
    try:
        content = b"present\0" + FILE.read_bytes()
    except FileNotFoundError:
        content = b"absent\0"
    return hashlib.sha256(content).hexdigest()


def save(value):
    checked = normalize(value)
    FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(checked, indent=2) + "\n")
    temporary.replace(FILE)
    return checked
