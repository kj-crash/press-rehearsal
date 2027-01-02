"""Small, explicit Payload Manager client and catalog.

The client is intentionally inert until an API endpoint is called. It never
starts a payload as a side effect of discovery or boot, which keeps the
existing autoload chain authoritative.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
import urllib.error
import urllib.parse
import urllib.request

import prkey


DATA = prkey.data_directory()
FILE = DATA / "payloads.json"
PORT = 8084


def _read(path, fallback):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, type(fallback)) else fallback
    except (OSError, ValueError, TypeError):
        return fallback


def list_saved():
    return _read(FILE, [])


def validate_catalog(entries):
    if not isinstance(entries, list) or len(entries) > 256:
        raise ValueError("Payload list must contain at most 256 entries.")
    clean = []
    for item in entries:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise ValueError("Each payload needs an id.")
        ref = item["id"][:127]
        clean.append({"id": ref, "name": str(item.get("name") or item["id"])[:80],
                      "show": bool(item.get("show", False)), "update": bool(item.get("update", False))})
    return clean


def save(entries):
    clean = validate_catalog(entries)
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, indent=2) + "\n")
    tmp.replace(FILE)
    return clean


def _request(config, method, path, timeout=10):
    ip = config.get("ip", "")
    if not ip:
        raise ValueError("Set the console IP address before using Payload Manager.")
    url = f"http://{ip}:{PORT}{path}"
    headers = {"X-PLDMGR-Request": "1"} if method == "POST" else {}
    request = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Payload Manager returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Payload Manager is not reachable on port {PORT}.") from exc


def refresh(config):
    payload = _request(config, "GET", "/list_payloads")
    items = payload.get("items", payload) if isinstance(payload, dict) else payload
    result = []
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                ref = item.get("id") or item.get("slot")
                if ref:
                    result.append({"id": str(ref), "name": str(item.get("name") or item.get("filename") or ref),
                                  "show": False, "update": False})
    old = {item["id"]: item for item in list_saved() if isinstance(item, dict) and "id" in item}
    for item in result:
        item.update({key: old.get(item["id"], {}).get(key, item[key]) for key in ("show", "update")})
    if not isinstance(items, list):
        raise ValueError("Payload Manager returned an invalid payload list.")
    saved = save(result)
    meta = FILE.with_suffix(".meta.json")
    temporary = meta.with_suffix(".tmp")
    temporary.write_text(json.dumps({"refreshed_at": datetime.now(timezone.utc).isoformat()}) + "\n")
    temporary.replace(meta)
    return saved


def last_refresh():
    return _read(FILE.with_suffix(".meta.json"), {}).get("refreshed_at")


def _ref_query(ref):
    key = "slot" if "/" in ref or "@" in ref else "id"
    return "?" + urllib.parse.urlencode({key: ref})


def start(config, ref, update=False):
    if not isinstance(ref, str) or not ref:
        raise ValueError("Choose a payload first.")
    if update:
        _request(config, "POST", "/api/v1/update" + _ref_query(ref), timeout=120)
    result = _request(config, "POST", "/api/v1/launch" + _ref_query(ref), timeout=60)
    if isinstance(result, dict) and result.get("ok") is False:
        raise RuntimeError(result.get("message") or result.get("error") or "Payload launch failed.")
    return result
