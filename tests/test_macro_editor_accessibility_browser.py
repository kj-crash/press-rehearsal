"""Keyboard focus and undo behavior against a disposable mocked API."""
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler, sync_playwright
if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class MacroEditorAccessibilityTest(unittest.TestCase):
    def test_focus_and_undo_after_editing_steps(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                page = browser.new_page(viewport={'width': 390, 'height': 844})
                responses = {
                    'setup': {'console': '00:11:22:33:44:55'},
                    'devices': {'devices': [{'id': '00:11:22:33:44:55', 'name': 'PS5', 'selected': True}]},
                    'macros': {'macros': ['sample']},
                    'macros/sample': {'steps': [{'action': 'tap', 'key': 'up', 'count': 1, 'wait': 0},
                                                {'action': 'tap', 'key': 'down', 'count': 1, 'wait': 0}]},
                    'settings/reliability': {'keys': []}, 'payloads': {'payloads': []},
                }
                page.route('**/api/v1/**', lambda route: route.fulfill(status=200, json=responses.get(
                    route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0], {})))
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.locator('[data-view="macros"]').click()
                step = page.locator('#steps .step').first
                expect(step).to_be_visible()
                key = step.locator('[data-focus-key=key]')
                key.select_option('left')
                expect(page.locator('#undo')).to_be_enabled()
                page.locator('#undo').click()
                expect(page.locator('#add')).to_be_focused()
                expect(page.locator('#steps .step').first.locator('[data-focus-key=key]')).to_have_value('up')
                action = page.locator('#steps .step').first.locator('[data-focus-key=action]')
                action.focus()
                action.select_option('delay')
                expect(page.locator('#steps .step').first.locator('[data-focus-key=action]')).to_be_focused()
                delay = page.locator('#steps .step').first.locator('[data-focus-key=delay]')
                delay.focus()
                delay.select_option('wait_hen')
                expect(page.locator('#steps .step').first.locator('[data-focus-key=delay]')).to_be_focused()
                down = page.get_by_role('button', name='Move step 1 down')
                down.focus()
                page.keyboard.press('Enter')
                expect(page.get_by_role('button', name='Move step 2 up')).to_be_focused()
                duplicate = page.locator('#steps .step').last.get_by_role('button', name='Duplicate')
                duplicate.focus()
                page.keyboard.press('Enter')
                expect(page.locator('#steps .step').last.get_by_role('button', name='Duplicate')).to_be_focused()
                page.on('dialog', lambda dialog: dialog.accept())
                remove = page.locator('#steps .step').last.get_by_role('button', name='Remove')
                remove.focus()
                page.keyboard.press('Enter')
                expect(page.locator('#steps .step').last.get_by_role('button', name='Remove')).to_be_focused()
                page.locator('#save').focus()
                page.keyboard.press('Enter')
                expect(page.locator('#add')).to_be_focused()
                first = page.locator('#steps .step').first
                first.locator('summary').click()
                hen = first.locator('[data-focus-key=hen]')
                hen.focus()
                page.keyboard.press('Space')
                expect(first.locator('[data-focus-key=hen]')).to_be_focused()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
