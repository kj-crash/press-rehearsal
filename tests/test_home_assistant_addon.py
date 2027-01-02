import http.client
import json
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from prbridge import bridge
from web_panel import render_console


PANEL = render_console()
INGRESS = "/api/hassio_ingress/fixture-panel"


@contextmanager
def running(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


class BridgeTest(unittest.TestCase):
    def server(self, options):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(directory) / "options.json"
        path.write_text(json.dumps(options))
        return bridge.make_server(("127.0.0.1", 0), path)

    def request(self, port, path="/", method="GET", body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, response.getheaders(), response.read()
        finally:
            connection.close()

    def test_proxy_mounts_real_panel_and_forwards_macro_workflow_without_client_credentials(self):
        seen = []

        class FakeKeyboard(BaseHTTPRequestHandler):
            def handle_request(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                seen.append((self.command, self.path, dict(self.headers), body))
                if self.path == "/":
                    status, content, mime = 200, PANEL, "text/html"
                elif self.path == "/api/v1/macros/Example/run":
                    status, content, mime = 202, b'{"job_id":"fixture-job"}', "application/json"
                elif self.command == "DELETE":
                    status, content, mime = 200, b'{"deleted":"Example"}', "application/json"
                else:
                    status, content, mime = 200, b'{"macros":["Example"]}', "application/json"
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Set-Cookie", "upstream_session=private")
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_POST = do_DELETE = handle_request

            def log_message(self, fmt, *args):
                pass

        with running(ThreadingHTTPServer(("127.0.0.1", 0), FakeKeyboard)) as upstream:
            origin = f"http://127.0.0.1:{upstream}"
            options = {"server_url": origin, "token": "pi-test-token"}
            with running(self.server(options)) as port:
                status, _, _ = self.request(port, headers={"X-Ingress-Path": INGRESS})
                self.assertEqual(status, 403)
                self.assertEqual(seen, [])
                with patch.object(bridge, "SUPERVISOR_IP", "127.0.0.1"):
                    status, headers, body = self.request(port, headers={
                        "X-Ingress-Path": INGRESS, "Cookie": "ha=private", "Authorization": "Bearer ha-token",
                    })
                    self.assertEqual(status, 200)
                    self.assertIn(f'<base href="{INGRESS}/">'.encode(), body)
                    self.assertIn(b"fetch('./api/v1/macros/", body)
                    self.assertNotIn(b"fetch('/api/v1", body)
                    self.assertNotIn(b"pi-test-token", body)
                    self.assertNotIn("Set-Cookie", dict(headers))
                    self.assertEqual(json.loads(self.request(port, "/api/v1/macros")[2]), {"macros": ["Example"]})
                    status, _, body = self.request(
                        port, "/api/v1/macros/Example/run", "POST", "{}",
                        {"Content-Type": "application/json", "Origin": "http://ha.invalid",
                         "Cookie": "ha=private", "Authorization": "Bearer ha-token"},
                    )
                    self.assertEqual((status, json.loads(body)), (202, {"job_id": "fixture-job"}))
                    self.assertEqual(self.request(port, "/api/v1/macros/Example", "DELETE")[0], 200)

                    for path, headers in [
                        ("/api/v1/api-token", {"Content-Type": "application/json"}),
                        ("/api/v1/%61pi-token", {"Content-Type": "application/json"}),
                        ("/api/v1/macros/Example/run", {"Content-Type": "text/plain"}),
                        ("/api/v1/macros/Example/run", {"Content-Type": "application/json",
                                                      "Sec-Fetch-Site": "cross-site"}),
                    ]:
                        self.assertGreaterEqual(self.request(port, path, "POST", "{}", headers)[0], 400)
                    self.assertEqual(self.request(port, headers={"X-Ingress-Path": "//other.invalid"})[0], 400)

            self.assertEqual([(cmd, path) for cmd, path, _, _ in seen], [
                ("GET", "/"), ("GET", "/api/v1/macros"),
                ("POST", "/api/v1/macros/Example/run"), ("DELETE", "/api/v1/macros/Example"),
            ])
            for method, _, headers, _ in seen:
                self.assertEqual(headers["Authorization"], "Bearer pi-test-token")
                self.assertNotIn("Cookie", headers)
                if method != "GET":
                    self.assertEqual(headers["Origin"], origin)

    def test_unconfigured_panel_has_setup_guidance(self):
        with patch.object(bridge, "SUPERVISOR_IP", "127.0.0.1"), running(self.server({})) as port:
            status, _, body = self.request(port, headers={"X-Ingress-Path": INGRESS})
            self.assertEqual(status, 503)
            self.assertIn(b"Configuration", body)

    def test_only_origin_urls_and_header_safe_tokens_are_accepted(self):
        for url, token in [
            ("http://user:secret@pi.invalid", "token"),
            ("http://pi.invalid/path", "token"),
            ("ftp://pi.invalid", "token"),
            ("http://pi.invalid", "bad\r\ntoken"),
        ]:
            with self.subTest(url=url), self.server({"server_url": url, "token": token}) as server:
                self.assertIsNotNone(server.options_error)

    def test_open_press_rehearsal_server_does_not_require_a_placeholder_token(self):
        with self.server({"server_url": "http://pi.invalid", "token": ""}) as server:
            self.assertIsNone(server.options_error)
