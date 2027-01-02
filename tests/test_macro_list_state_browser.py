"""Sandboxed browser verifies macro list states with controlled HTTP responses."""
import threading
import json
import socket
import tempfile
import unittest
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path

from tests.test_macro_editor_browser import PanelHandler
from tests.test_pilot_conditional_pilot import SimulatedService

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class MacroListState(unittest.TestCase):
    def test_failed_initial_list_does_not_skip_other_startup_loads(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='pilot-startup-')))
            data = root / 'data'
            data.mkdir()
            (data / 'reliability.json').write_text(json.dumps(['right']))
            (data / 'payloads.json').write_text(json.dumps([{'id': 'fixture', 'name': 'Fixture'}]))
            observer = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            observer_path = root / 'observer.sock'
            observer.bind(str(observer_path))
            stack.callback(observer.close)
            probe = socket.socket()
            probe.bind(('127.0.0.1', 0))
            stack.callback(probe.close)
            service = SimulatedService(data, probe.getsockname()[1], observer_path)
            stack.callback(service.stop)
            service.start()
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(chromium_sandbox=True)
                page = browser.new_page(viewport={'width': 390, 'height': 844})
                url = f'http://127.0.0.1:{service.port}/'
                # The actual product has no reliability controls. Supply
                # hidden fixture elements to exercise its existing optional
                # loader without claiming a visible product interface.
                def fixture_document(route):
                    response = route.fetch()
                    html = response.body().replace(b'<script>', b'<div hidden><select id="reliabilityKey"></select><div id="reliabilityList"></div><span id="reliabilityState"></span><button id="saveReliability"></button></div><script>', 1)
                    route.fulfill(response=response, body=html)
                page.route(url, fixture_document, times=1)
                page.route('**/api/v1/macros', lambda route: route.fulfill(status=503, json={'error': 'offline'}), times=1)
                page.goto(url)
                page.locator('[data-view="macros"]').click()
                expect(page.locator('#macroListRetry')).to_be_visible()
                page.wait_for_function("JSON.stringify(reliabilitySaved) === JSON.stringify(['right'])")
                expect(page.locator('#payloadSelect option')).to_have_count(1)
                self.assertEqual(page.locator('#payloadSelect option').first.get_attribute('value'), 'fixture')
                page.locator('#macroListRetry').click()
                expect(page.locator('#macroEmpty')).to_be_visible()
                self.assertEqual(page.evaluate('reliabilitySaved'), ['right'])
                self.assertEqual(page.locator('#payloadSelect option').first.get_attribute('value'), 'fixture')
                browser.close()

    def test_loading_empty_failure_retry_and_out_of_order_responses(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(chromium_sandbox=True)
            page = browser.new_page(viewport={'width': 390, 'height': 844}, has_touch=True)
            page.set_default_timeout(5000)
            pending = []
            def api(route):
                path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                if path == 'macros' and route.request.method == 'GET':
                    pending.append(route)
                    return
                if path.startswith('macros/') and route.request.method == 'GET':
                    return route.fulfill(json={'name': path.split('/')[-1], 'steps': [], 'options': {}})
                replies = {
                    'remote-config': {'configured': True, 'config': {}, 'revision': 'fixture'},
                    'setup': {'ip': '', 'delay': 20}, 'devices': {'devices': []},
                    'settings/reliability': {'keys': []}, 'payloads': {'payloads': []},
                    'macro-history': {'runs': []}, 'health': {'power': 'unknown'},
                }
                route.fulfill(json=replies.get(path, {}))
            page.route('**/api/v1/**', api)
            def wait_pending(count):
                for _ in range(100):
                    if len(pending) >= count:
                        return
                    page.wait_for_timeout(20)
                self.fail('macro list request did not arrive')
            def loading():
                expect(page.locator('#macroListStatus')).to_have_text('Loading macros…')
                expect(page.locator('#macroListStatus')).to_have_attribute('role', 'status')
                expect(page.locator('#macroListControls')).to_have_attribute('aria-busy', 'true')
                expect(page.locator('#macroEmpty')).to_be_hidden()
                expect(page.locator('#macroSelect')).to_be_disabled()
                expect(page.locator('#openMacro')).to_be_disabled()
                expect(page.locator('#runSelectedMacro')).to_be_disabled()
                expect(page.locator('#newMacroSubmit')).to_be_disabled()
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            page.locator('[data-view="macros"]').click()
            wait_pending(1)
            loading()
            pending.pop(0).fulfill(json={'macros': []})
            expect(page.locator('#macroEmpty')).to_be_visible()
            expect(page.locator('#macroListControls')).to_have_attribute('aria-busy', 'false')
            expect(page.locator('#newMacroSubmit')).to_be_enabled()
            page.evaluate('void loadFiles().catch(()=>{})')
            wait_pending(1)
            loading()
            pending.pop(0).fulfill(status=503, json={'error': 'offline'})
            expect(page.locator('#macroListStatus')).to_contain_text('Could not load macros')
            expect(page.locator('#macroListRetry')).to_be_visible()
            expect(page.locator('#macroEmpty')).to_be_hidden()
            expect(page.locator('#newMacroSubmit')).to_be_disabled()
            page.locator('#macroListRetry').focus()
            expect(page.locator('#macroListRetry')).to_be_focused()
            page.locator('#macroListRetry').press('Enter')
            wait_pending(1)
            loading()
            pending.pop(0).fulfill(json={'macros': ['alpha']})
            expect(page.locator('#macroSelect')).to_have_value('alpha')
            expect(page.locator('#macroListRetry')).to_be_hidden()
            expect(page.locator('#runSelectedMacro')).to_be_enabled()
            # Complete the newer request first; an older failure must not
            # overwrite its successful list or turn the UI back into error.
            page.evaluate('void loadFiles().catch(()=>{}); void loadFiles().catch(()=>{})')
            wait_pending(2)
            older, newer = pending.pop(0), pending.pop(0)
            newer.fulfill(json={'macros': ['newest']})
            expect(page.locator('#macroSelect')).to_have_value('newest')
            older.fulfill(status=503, json={'error': 'old failure'})
            expect(page.locator('#macroSelect')).to_have_value('newest')
            expect(page.locator('#macroListRetry')).to_be_hidden()
            # A later failure must remain authoritative even if an older
            # successful request finishes afterward.
            page.evaluate('void loadFiles().catch(()=>{}); void loadFiles().catch(()=>{})')
            wait_pending(2)
            older, newer = pending.pop(0), pending.pop(0)
            newer.fulfill(status=503, json={'error': 'new failure'})
            expect(page.locator('#macroListRetry')).to_be_visible()
            older.fulfill(json={'macros': ['old']})
            expect(page.locator('#macroListStatus')).to_contain_text('Could not load macros')
            expect(page.locator('#macroSelect')).to_be_disabled()
            expect(page.locator('#macroEmpty')).to_be_hidden()
            page.locator('#macroListRetry').click()
            wait_pending(1)
            loading()
            pending.pop(0).fulfill(json={'macros': []})
            expect(page.locator('#macroEmpty')).to_be_visible()
            page.evaluate('void loadFiles().catch(()=>{})')
            wait_pending(1)
            pending.pop(0).fulfill(json={'macros': 'not-a-list'})
            expect(page.locator('#macroListStatus')).to_contain_text('Could not load macros')
            expect(page.locator('#macroListRetry')).to_be_visible()
            expect(page.locator('#newMacroSubmit')).to_be_disabled()
            browser.close()
