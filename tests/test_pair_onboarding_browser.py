"""Check first-run navigation without accessing Bluetooth hardware."""
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler, sync_playwright


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class PairOnboardingBrowserTest(unittest.TestCase):
    def test_incomplete_device_opens_pair(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                for config in ({'device_type': 'ps5', 'ip': '', 'delay': 20},
                               {'device_type': 'tv', 'console': '', 'delay': 20}):
                    with self.subTest(config=config):
                        page = browser.new_page()
                        def api(route):
                            path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                            response = {'setup': config, 'macros': {'macros': []},
                                        'devices': {'devices': []}}.get(path, {})
                            route.fulfill(status=200, content_type='application/json', body=json.dumps(response))
                        page.route('**/api/v1/**', api)
                        page.goto(f'http://127.0.0.1:{server.server_port}/')
                        page.locator('#pair').wait_for(state='visible')
                        self.assertTrue(page.locator('#setup').is_hidden())
                        page.close()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
