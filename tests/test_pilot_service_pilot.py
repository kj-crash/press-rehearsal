"""Isolated HTTP persistence smoke test; does not exercise hardware or a browser."""
import copy
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


class Service:
    def __init__(self, data):
        self.data = data
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.process = None

    def start(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PRKEY_")}
        env.update(PRKEY_DATA=str(self.data), PRKEY_HOST="127.0.0.1", PRKEY_PORT=str(self.port))
        self.process = subprocess.Popen([sys.executable, str(ROOT / "keyboard_service.py")],
                                        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.PIPE)
        for _ in range(100):
            if self.process.poll() is not None:
                raise RuntimeError("isolated service exited: " + self.process.stderr.read().decode())
            try:
                self.request("/api/v1/remote-config")
                return
            except URLError:
                time.sleep(.05)
        raise RuntimeError("isolated service did not become ready")

    def stop(self):
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.process.stderr.close()
            self.process = None

    def request(self, path, value=None):
        body = None if value is None else json.dumps(value).encode()
        req = Request(f"http://127.0.0.1:{self.port}{path}", data=body,
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=3) as response:
            return json.load(response)


class PilotServicePersistence(unittest.TestCase):
    def test_macro_remote_restart_and_clean_restore(self):
        with tempfile.TemporaryDirectory(prefix="press-rehearsal-pilot-") as tmp:
            source = Service(Path(tmp) / "source")
            target = Service(Path(tmp) / "target")
            self.addCleanup(source.stop)
            self.addCleanup(target.stop)
            source.start()
            steps = [{"action": "tap", "key": "up", "wait": 0}]
            source.request("/api/v1/macros/pilot", {"steps": steps})
            response = source.request("/api/v1/remote-config")
            config = response["config"]
            config["macro_buttons"] = [{"macro": "pilot", "icon": "bolt", "conditional": {
                "check": "pilot-check", "reachable": {"mode": "macro", "macro": "pilot"},
                "unavailable": {"mode": "none"}}}]
            config["custom_checks"] = [{"id": "pilot-check", "name": "Pilot", "ip": "10.0.0.1", "port": "80"}]
            saved = source.request("/api/v1/remote-config", {**config, "_revision": response["revision"]})
            saved.pop("_revision")
            source.stop()
            source.start()
            self.assertEqual(source.request("/api/v1/remote-config")["config"], saved)
            self.assertEqual(source.request("/api/v1/macros/pilot")["steps"], steps)
            backup = source.request("/api/v1/backup")
            target.start()
            target.request("/api/v1/backup/restore", {"backup": backup, "mode": "replace"})
            self.assertEqual(target.request("/api/v1/remote-config")["config"], saved)
            self.assertEqual(target.request("/api/v1/macros/pilot")["steps"], steps)
            before = target.request("/api/v1/backup")
            bad = copy.deepcopy(backup)
            bad["version"] = 999
            with self.assertRaises(HTTPError) as error:
                target.request("/api/v1/backup/restore", {"backup": bad, "mode": "replace"})
            self.assertEqual(error.exception.code, 400)
            after = target.request("/api/v1/backup")
            before.pop("created_at")
            after.pop("created_at")
            self.assertEqual(after, before)

    def test_stale_writer_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="press-rehearsal-conflict-") as tmp:
            service = Service(Path(tmp) / "data")
            self.addCleanup(service.stop)
            service.start()
            a = service.request("/api/v1/remote-config")
            b = service.request("/api/v1/remote-config")
            a["config"]["layout"] = "stacked"
            b["config"]["face_swap"] = True
            service.request("/api/v1/remote-config", {**a["config"], "_revision": a["revision"]})
            with self.assertRaises(HTTPError) as error:
                service.request("/api/v1/remote-config", {**b["config"], "_revision": b["revision"]})
            self.assertEqual(error.exception.code, 409)
            self.assertEqual(service.request("/api/v1/remote-config")["config"]["layout"], "stacked")
            with self.assertRaises(HTTPError) as error:
                service.request("/api/v1/remote-config", b["config"])
            self.assertEqual(error.exception.code, 428)

    def test_simultaneous_writes_and_restore_invalidate_revision(self):
        with tempfile.TemporaryDirectory(prefix="press-rehearsal-conflict-") as tmp:
            service = Service(Path(tmp) / "data")
            self.addCleanup(service.stop)
            service.start()
            initial = service.request("/api/v1/remote-config")
            backup = service.request("/api/v1/backup")
            barrier = threading.Barrier(2)

            def save(layout):
                body = {**initial["config"], "layout": layout, "_revision": initial["revision"]}
                barrier.wait(timeout=3)
                try:
                    service.request("/api/v1/remote-config", body)
                    return 200
                except HTTPError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as pool:
                codes = list(pool.map(save, ["stacked", "side"]))
            self.assertEqual(sorted(codes), [200, 409])
            before_restore = service.request("/api/v1/remote-config")
            backup["settings"]["remote"]["layout"] = (
                "side" if before_restore["config"]["layout"] == "stacked" else "stacked"
            )
            service.request("/api/v1/backup/restore", {"backup": backup, "mode": "replace"})
            with self.assertRaises(HTTPError) as error:
                service.request("/api/v1/remote-config", {**before_restore["config"], "_revision": before_restore["revision"]})
            self.assertEqual(error.exception.code, 409)


if __name__ == "__main__":
    unittest.main()
