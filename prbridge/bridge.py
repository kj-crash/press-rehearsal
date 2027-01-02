"""Owned Home Assistant app for the Press Rehearsal server and PS5 controls."""

import http.client
import json
import re
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


SUPERVISOR_IP = "172.30.32.2"
INGRESS_PATH = re.compile(r"/api/hassio_ingress/[A-Za-z0-9_-]+/?")
API_PATH = re.compile(r"/api/v1/[A-Za-z0-9_./-]+")
MAX_REQUEST = 16 * 1024 * 1024
MAX_RESPONSE = 32 * 1024 * 1024
OPTIONS_PATH = Path("/data/options.json")


def read_options(path):
    options = json.loads(path.read_text())
    if not isinstance(options, dict):
        raise ValueError("Configure the Press Rehearsal URL and token in app settings.")
    url, token = options.get("server_url"), options.get("token")
    if not isinstance(url, str) or not isinstance(token, str) or not url:
        raise ValueError("Enter the Press Rehearsal URL in app settings, then restart the app.")
    server = urlsplit(url.strip())
    if (server.scheme not in ("http", "https") or not server.hostname
            or server.username is not None or server.path not in ("", "/")
            or server.query or server.fragment or server.port == 0
            or any(char.isspace() for char in server.netloc)):
        raise ValueError("Use the server origin, such as http://192.168.1.20:8765.")
    if len(token) > 1024 or any(not 33 <= ord(char) <= 126 for char in token):
        raise ValueError("Enter a valid Press Rehearsal token in app settings.")
    return server, token


def mount_panel(panel, ingress_path):
    # Mount the direct panel under Ingress, including during a server upgrade.
    panel = panel.replace(b"<title>PS Keyboard</title>", b"<title>Press Rehearsal</title>")
    panel = panel.replace(b"<h1>PS Keyboard</h1>", b"<h1>Press Rehearsal</h1>")
    panel = panel.replace(b"fetch('/api/v1", b"fetch('./api/v1")
    marker = b'<meta charset="utf-8">'
    if marker not in panel or b"<title>Press Rehearsal</title>" not in panel:
        raise ValueError("The configured host did not return the Press Rehearsal panel.")
    base = f'<base href="{ingress_path.rstrip("/")}/">'.encode("ascii")
    # The credential is configured by the HA administrator, outside the panel.
    style = b'<style>[data-view="api"], #api { display: none !important; }</style>'
    return panel.replace(marker, marker + base + style, 1)


def relay(server, token, method, path, body):
    connection_class = (http.client.HTTPSConnection if server.scheme == "https"
                        else http.client.HTTPConnection)
    connection = connection_class(server.hostname, server.port, timeout=60)
    origin = f"{server.scheme}://{server.netloc}"
    headers = {"Host": server.netloc}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if method != "GET":
        headers["Origin"] = origin
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        connection.request(method, path, body, headers)
        with connection.getresponse() as response:
            status = response.status
            content_type = response.headers.get_content_type()
            content = response.read(MAX_RESPONSE + 1)
    finally:
        connection.close()
    if len(content) > MAX_RESPONSE or 300 <= status < 400:
        raise ValueError("The Press Rehearsal server returned an unsupported response.")
    return status, content_type, content


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Request paths and headers can carry ingress and automation credentials.
        return

    def reply(self, status, content, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def error(self, status, message, *, panel=False):
        if panel:
            content = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Press Rehearsal</title>
<style>body{{font:1rem/1.5 system-ui;color-scheme:dark;background:#11111a;color:#f3f2fb;
padding:clamp(1rem,5vw,3rem);max-width:36rem}}a{{color:#b8a6ff}}</style>
<h1>Press Rehearsal</h1><p>{escape(message)}</p><p><a href="">Retry</a></p></html>"""
            return self.reply(status, content.encode(), "text/html")
        return self.reply(status, json.dumps({"error": message}).encode())

    def handle_request(self):
        if self.client_address[0] != SUPERVISOR_IP:
            return self.error(403, "Open Press Rehearsal through Home Assistant.")
        try:
            target = urlsplit(self.path)
        except ValueError:
            return self.error(400, "Invalid request path.")
        path = target.path
        panel = path == "/" and self.command == "GET"
        if (target.scheme or target.netloc or target.fragment
                or (not panel and (not API_PATH.fullmatch(path)
                                   or any(part in ("", ".", "..") for part in path.split("/")[1:])))):
            return self.error(404, "Page not found.")
        if path == "/api/v1/api-token":
            return self.error(403, "Manage the token from the Press Rehearsal server directly.")
        if panel:
            ingress_path = self.headers.get("X-Ingress-Path", "")
            if not INGRESS_PATH.fullmatch(ingress_path):
                return self.error(400, "Open Press Rehearsal from the Home Assistant sidebar.", panel=True)
        body = None
        if self.command != "GET":
            if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
                return self.error(403, "Use the Home Assistant panel to send commands.")
            if self.headers.get("Transfer-Encoding"):
                return self.error(400, "Send commands with a content length.")
            if self.command == "POST":
                # Requiring JSON makes browser cross-origin writes require
                # CORS preflight, which this server does not permit.
                if self.headers.get_content_type() != "application/json":
                    return self.error(415, "Commands must be JSON.")
                length = self.headers.get("Content-Length", "")
                if not re.fullmatch(r"[0-9]{1,8}", length):
                    return self.error(400, "Invalid content length.")
                if int(length) > MAX_REQUEST:
                    return self.error(413, "Request is too large.")
                body = self.rfile.read(int(length))
        if self.server.options_error:
            return self.error(503, self.server.options_error, panel=panel)
        try:
            status, content_type, content = relay(
                self.server.target, self.server.token, self.command, path, body
            )
            if status in (401, 403) and panel:
                return self.error(502, "The server rejected the token. Check the app settings.", panel=True)
            if panel and status == 200 and content_type == "text/html":
                return self.reply(status, mount_panel(content, ingress_path), content_type)
            if not panel and content_type == "application/json":
                return self.reply(status, content)
            return self.error(502, "The configured host did not return a Press Rehearsal response.", panel=panel)
        except (OSError, ValueError, http.client.HTTPException):
            return self.error(502, "Could not reach Press Rehearsal. Check the server URL and connection.", panel=panel)

    do_GET = do_POST = do_DELETE = handle_request


def make_server(address, options_path):
    server = ThreadingHTTPServer(address, Handler)
    server.options_error = None
    try:
        server.target, server.token = read_options(options_path)
    except (OSError, ValueError):
        server.options_error = "Check the Press Rehearsal URL and token in Configuration, then restart the app."
    return server


if __name__ == "__main__":
    with make_server(("0.0.0.0", 8099), OPTIONS_PATH) as bridge:
        print("Press Rehearsal is ready for Home Assistant Ingress.", flush=True)
        bridge.serve_forever()
