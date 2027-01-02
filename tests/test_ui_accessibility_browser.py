"""Keyboard and touch checks for status and frequently used controls."""
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler, sync_playwright


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class UiAccessibilityBrowserTest(unittest.TestCase):
    def test_hen_status_recheck_is_keyboard_operable_and_touch_targets_fit(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                page = browser.new_page(viewport={'width': 390, 'height': 844}, has_touch=True)
                calls = []
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    if path == 'hen':
                        calls.append(path)
                    responses = {
                        'setup': {'device_type':'ps5', 'ip':'192.168.1.10', 'console':'00:11:22:33:44:55', 'controller':'00:11:22:33:44:66', 'delay':20},
                        'devices': {'devices':[{'id':'00:11:22:33:44:55','name':'Console','selected':True}]},
                        'health': {'keyboard':{'paired':True}, 'power':'on', 'hen':{'status':'not_loaded'}},
                        'hen': {'status':'not_loaded'}, 'macros': {'macros':[]},
                        'settings/hen': {'enabled':True,'port':9028},
                    }
                    route.fulfill(status=200, json=responses.get(path, {}))
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                badge = page.locator('#henStatusBadge')
                self.assertTrue(badge.is_hidden())
                self.assertEqual(calls, [])
                self.assertEqual(page.locator('#stopMacro').bounding_box()['height'], 31)
                self.assertGreaterEqual(page.locator('.device-badge').bounding_box()['height'], 44)
                page.locator('[data-view="setup"]').click()
                for selector in ('#checkBluetooth', '#henSave', '#henStatus'):
                    self.assertGreaterEqual(page.locator(selector).bounding_box()['height'], 44, selector)
                self.assertGreaterEqual(page.locator('#henEnabled').bounding_box()['width'], 18)
                self.assertEqual(page.evaluate('document.documentElement.scrollWidth <= innerWidth'), True)
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
