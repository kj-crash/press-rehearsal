"""TV badge preferences with a stateful, isolated mock host."""
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from web_panel import render_console

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


class PanelHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        data = render_console()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class TvBadgeBrowser(unittest.TestCase):
    def test_legacy_settings_tv_change_reload_and_ps_switch(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        ps = {'bluetooth': False, 'console': True, 'hen': True}
        state = {'config': {'health': ps.copy()}, 'revision': '1'}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(chromium_sandbox=True)
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            def api(route):
                path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                if path == 'remote-config':
                    if route.request.method == 'POST':
                        body = route.request.post_data_json
                        self.assertEqual(body.pop('_revision'), state['revision'])
                        state['config'] = body
                        state['revision'] = str(int(state['revision']) + 1)
                        return route.fulfill(json={**body, '_revision': state['revision']})
                    return route.fulfill(json={'configured': True, 'config': state['config'], 'revision': state['revision']})
                replies = {
                    'setup': {'device_type': 'tv', 'console': '12:34:56:78:9A:BC', 'delay': 20},
                    'devices': {'devices': [{'id': '12:34:56:78:9A:BC', 'name': 'TV', 'selected': True}]},
                    'health': {'keyboard': {'paired': True}, 'power': 'unknown', 'hen': {'status': 'disabled'}},
                    'macros': {'macros': []}, 'settings/reliability': {'keys': []}, 'payloads': {'payloads': []},
                }
                route.fulfill(json=replies.get(path, {}))
            page.route('**/api/v1/**', api)
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            page.wait_for_function("document.documentElement.dataset.deviceType === 'tv' && remoteConfigRevision !== null")
            expect(page.locator('#consoleStatus')).to_be_hidden()
            # The independently fetched setup and remote settings can arrive in either order.
            orders = page.evaluate('''() => {
              const config = {health:{bluetooth:false,console:true,hen:true},
                              tv_health:{bluetooth:true,console:false,hen:false}};
              document.documentElement.dataset.deviceType='tv';
              applyDeviceCheckDefaults('tv'); applyRemoteConfig(config);
              const setupFirst={...healthVisibility};
              document.documentElement.dataset.deviceType='ps5';
              applyDeviceCheckDefaults('ps5'); applyRemoteConfig(config);
              document.documentElement.dataset.deviceType='tv';
              applyDeviceCheckDefaults('tv');
              return [setupFirst,{...healthVisibility}];
            }''')
            self.assertEqual(orders, [{'bluetooth': True, 'console': False, 'hen': False}] * 2)
            page.locator('[data-view="setup"]').click()
            page.locator('#checkConsole').click()
            page.wait_for_function("remoteConfigRevision === '2'")
            self.assertEqual(state['config']['health'], ps)
            self.assertTrue(state['config']['tv_health']['console'])
            page.reload()
            page.wait_for_function("document.documentElement.dataset.deviceType === 'tv' && remoteConfigRevision !== null")
            expect(page.locator('#consoleStatus')).to_be_visible()
            page.evaluate("() => { document.documentElement.dataset.deviceType='ps5'; applyDeviceCheckDefaults('ps5'); }")
            self.assertEqual(page.evaluate('healthVisibility'), ps)
            page.evaluate("() => { document.documentElement.dataset.deviceType='tv'; applyDeviceCheckDefaults('tv'); }")
            expect(page.locator('#consoleStatus')).to_be_visible()
            browser.close()


if __name__ == '__main__':
    unittest.main()
