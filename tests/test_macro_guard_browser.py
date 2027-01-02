"""Check safety settings in a disposable browser and mock every API request."""
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler, sync_playwright

if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class GuardEditorTest(unittest.TestCase):
    def test_private_guard_survives_check_changes_and_migrates(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        macro = {'steps': [{'action': 'delay', 'wait': 0}], 'options': {}}
        paths = []

        def api(route):
            path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
            paths.append(path)
            if path == 'macros/example' and route.request.method == 'POST':
                macro.update(route.request.post_data_json)
            responses = {'macros': {'macros': ['example']}, 'macros/example': macro,
                         'devices': {'devices': []}, 'macros/example/run': {'job_id': 'test'},
                         'jobs/test': {'state': 'failed', 'error': 'Safety check blocked this run.'},
                         'macro-history': {'runs': []}, 'settings/reliability': {'keys': []}}
            route.fulfill(status=200, json=responses.get(path, {}))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            page.route('**/api/v1/**', api)
            page.on('dialog', lambda dialog: dialog.accept())
            url = f'http://127.0.0.1:{server.server_port}/'
            page.goto(url)
            check = page.locator('#macroGuardCheck')
            save = page.locator('#saveTop')

            def reopen(items):
                page.evaluate("items => localStorage.setItem('prkey-custom-checks-v1', JSON.stringify(items))", items)
                page.goto(url)
                page.locator('[data-view="macros"]').click()
                expect(check).to_be_visible()

            original = {'id': 'ping', 'name': 'Media', 'ip': '10.0.0.5', 'port': '8080'}
            reopen([original])
            page.locator('#add').click()
            page.locator('#add').click()
            page.locator('#discard').click()
            expect(page.locator('#undo')).to_be_disabled()
            check.select_option('ping')
            paths.clear()
            page.locator('#runSelectedMacro').click()
            expect(page.locator('#confirmAction')).to_be_hidden()
            expect(page.locator('#feedback')).to_contain_text('Save or discard')
            page.evaluate("runMacroDirect('example')")
            self.assertNotIn('macros/example/run', paths)
            save.click()
            expect(save).to_be_disabled()
            self.assertEqual(macro['options']['guard_ip'], '10.0.0.5')
            self.assertEqual(macro['options']['guard_port'], '8080')

            reopen([])
            expect(page.locator('#macroGuardHint')).to_contain_text('10.0.0.5:8080')
            page.locator('#macroGuardState').select_option('unreachable')
            page.locator('#save').click()
            expect(save).to_be_disabled()
            self.assertEqual(macro['options']['guard_check'], 'ping')
            self.assertEqual(macro['options']['guard_ip'], '10.0.0.5')

            changed = dict(original, ip='10.0.0.7', port='')
            reopen([changed])
            expect(save).to_be_disabled()
            check.select_option('ping')
            expect(page.locator('#macroGuardHint')).to_contain_text('10.0.0.7 (ping)')
            page.locator('#discard').click()
            expect(page.locator('#macroGuardHint')).to_contain_text('10.0.0.5:8080')
            expect(save).to_be_disabled()

            del macro['options']['guard_ip'], macro['options']['guard_port']
            reopen([changed])
            expect(save).to_be_enabled()
            save.click()
            expect(save).to_be_disabled()
            self.assertEqual(macro['options']['guard_ip'], '10.0.0.7')
            self.assertEqual(macro['options']['guard_port'], '')

            paths.clear()
            page.locator('#runSelectedMacro').click()
            page.locator('#confirmButton').click()
            expect(page.locator('#feedback')).to_contain_text('Safety check blocked')
            self.assertEqual(paths.count('macros/example/run'), 1)
            self.assertNotIn('macros/example', paths)
            check.select_option('builtin:ps5')
            save.click()
            expect(save).to_be_disabled()
            self.assertNotIn('guard_ip', macro['options'])
            self.assertNotIn('guard_port', macro['options'])
            browser.close()
