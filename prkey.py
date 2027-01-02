"""Press Rehearsal service settings."""

import os
from pathlib import Path


def data_directory():
    return Path(os.getenv("PRKEY_DATA") or Path(__file__).parent / "config")


def helper_socket(action):
    """Resolve a Press Rehearsal native helper."""
    configured = os.getenv(f"PRKEY_{action.upper()}_SOCKET")
    if configured:
        return Path(configured)
    return Path(f"/run/prkey-{action}.sock")


def radio_socket():
    return os.getenv("PRKEY_RADIO_SOCKET")


def token():
    return os.environ.get("PRKEY_TOKEN", "")


def host():
    return os.environ.get("PRKEY_HOST", "127.0.0.1")


def port():
    return int(os.environ.get("PRKEY_PORT", "8765"))
