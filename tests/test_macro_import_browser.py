"""Browser regression for preserving drafts and confirming macro replacement."""
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Playwright is not installed")
class MacroImportBrowserTest(unittest.TestCase):
    def test_import_guards_and_new_macro(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        macros = {"sample": {"steps": [{"action": "tap", "key": "up", "count": 1, "wait": 0}], "options": {}}}
        imports = []
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=["--no-sandbox"])
                page = browser.new_page(viewport={"width": 390, "height": 844})

                def api(route):
                    path = route.request.url.split("/api/v1/", 1)[1].split("?", 1)[0]
                    if path == "macros":
                        response = {"macros": list(macros)}
                    elif path == "macros/import":
                        macro = route.request.post_data_json["macro"]
                        imports.append(macro)
                        macros[macro["name"]] = {"steps": macro["steps"], "options": {}}
                        response = {"name": macro["name"]}
                    elif path.startswith("macros/"):
                        response = macros.get(path.split("/", 1)[1], {})
                    else:
                        response = {"devices": {"devices": []}, "recording": {"recording": False},
                                    "settings/hen": {"enabled": False, "port": 9028},
                                    "macro-history": {"runs": []}, "payloads": {"payloads": []}}.get(path, {})
                    route.fulfill(status=200, json=response)

                page.route("**/api/v1/**", api)
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                page.locator('[data-view="macros"]').click()
                expect(page.locator("#steps .step")).to_have_count(1)
                existing = {"name": "sample.json", "mimeType": "application/json",
                            "buffer": json.dumps({"name": "sample", "steps": []}).encode()}
                page.locator("#add").click()
                page.locator("#importMacro").set_input_files(existing)
                expect(page.locator("#steps .step")).to_have_count(2)
                expect(page.locator("#save")).to_be_enabled()
                self.assertEqual(imports, [])
                page.once("dialog", lambda dialog: dialog.accept())
                page.locator("#discard").click()
                page.once("dialog", lambda dialog: dialog.dismiss())
                page.locator("#importMacro").set_input_files(existing)
                self.assertEqual(imports, [])
                new = {"name": "new.json", "mimeType": "application/json",
                       "buffer": json.dumps({"name": "new", "steps": []}).encode()}
                page.locator("#importMacro").set_input_files(new)
                expect(page.locator("#filename")).to_have_text("new")
                expect(page.locator("#steps .step")).to_have_count(0)
                self.assertEqual([item["name"] for item in imports], ["new"])
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
