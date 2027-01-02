"""Missing branch targets stay visible until the user replaces them."""
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler, sync_playwright

if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class MissingMacroTargetsBrowserTest(unittest.TestCase):
    def test_detection_and_network_branches_show_missing_targets(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox']); page = browser.new_page()
                writes=[]
                steps=[{'action':'choose','if_hen':'removed1','if_no_hen':'','wait':0},
                       {'action':'choose_check','check_ip':'10.0.0.1','if_reachable':'removed2','if_unreachable':'','wait':0}]
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    if path == 'macros/alpha' and route.request.method == 'POST':
                        writes.append(route.request.post_data_json)
                        route.fulfill(status=200, json=route.request.post_data_json); return
                    response = {'setup': {'console':'11:22:33:44:55:66', 'ip':'10.0.0.1', 'controller':'11:22:33:44:55:77'},
                                'macros': {'macros':['alpha']}, 'macros/alpha': {'steps':steps, 'options':{}},
                                'devices': {'devices':[]}, 'recording': {'recording':False},
                                'macro-history': {'runs':[]}, 'payloads': {'payloads':[]}}.get(path, {})
                    route.fulfill(status=200, json=response)
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/'); page.locator('[data-view="macros"]').click()
                expect(page.locator('#filename')).to_have_text('alpha')
                first=page.get_by_label('Detection active: run'); second=page.get_by_label('If reachable, run')
                expect(first).to_have_value('removed1'); expect(second).to_have_value('removed2')
                expect(first.locator('option:checked')).to_have_text('Missing or unavailable: removed1')
                expect(second.locator('option:checked')).to_have_text('Missing or unavailable: removed2')
                first.select_option(''); second.select_option(''); page.locator('#save').click()
                expect(page.locator('#feedback')).to_contain_text('Saved alpha')
                self.assertEqual(writes[-1]['steps'][0]['if_hen'], '')
                self.assertEqual(writes[-1]['steps'][1]['if_reachable'], '')
                browser.close()
        finally:
            server.shutdown(); server.server_close(); thread.join()
