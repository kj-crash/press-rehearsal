"""Recorded drafts exceeding macro limits remain intact and explain the fix."""
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler, sync_playwright

if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class RecordingLimitsBrowserTest(unittest.TestCase):
    def test_delayed_recording_status_reconciles_without_discarding_draft(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                for dirty in (False, True):
                    with self.subTest(dirty=dirty):
                        page = browser.new_page()
                        page.add_init_script("""const originalFetch=window.fetch;
                          window.fetch=(url,options)=>String(url)==='/api/v1/recording' && !options?.method
                            ? new Promise(resolve=>{window.releaseRecording=()=>resolve(new Response(JSON.stringify({recording:true,send_keys:false,target:'beta',id:'session'}),{status:200,headers:{'Content-Type':'application/json'}}));})
                            : originalFetch(url,options);""")
                        def api(route):
                            path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                            response = {'setup': {'console':'11:22:33:44:55:66', 'ip':'10.0.0.1', 'controller':'11:22:33:44:55:77'},
                                        'macros': {'macros':['alpha','beta']},
                                        'macros/alpha': {'steps':[{'action':'tap','key':'up','count':1,'wait':0}], 'options':{}},
                                        'macros/beta': {'steps':[], 'options':{}}, 'devices': {'devices':[]},
                                        'macro-history': {'runs':[]}, 'payloads': {'payloads':[]}}.get(path, {})
                            route.fulfill(status=200, json=response)
                        page.route('**/api/v1/**', api)
                        page.goto(f'http://127.0.0.1:{server.server_port}/', wait_until='domcontentloaded')
                        page.wait_for_function("typeof window.releaseRecording === 'function'")
                        page.locator('[data-view="macros"]').click(); expect(page.locator('#filename')).to_have_text('alpha')
                        if dirty:
                            page.locator('#steps .step').first.locator('.step-fields > label').nth(1).locator('select').select_option('down')
                            expect(page.locator('#macroSummary')).to_contain_text('Unsaved')
                        page.evaluate('window.releaseRecording()'); expect(page.locator('#remoteRecording')).not_to_have_attribute('hidden', '')
                        if dirty:
                            expect(page.locator('#filename')).to_have_text('alpha')
                            expect(page.locator('#steps .step').first.locator('.step-fields > label').nth(1).locator('select')).to_have_value('down')
                            expect(page.locator('#feedback')).to_contain_text('Save or discard')
                        else:
                            expect(page.locator('#filename')).to_have_text('beta')
                        page.close()
                browser.close()
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_stale_tab_reports_server_capture_only_result(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox']); page = browser.new_page()
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    response = {'setup': {'console':'11:22:33:44:55:66', 'ip':'10.0.0.1', 'controller':'11:22:33:44:55:77'},
                                'macros': {'macros':[]}, 'devices': {'devices':[]},
                                'recording': {'recording':False}, 'macro-history': {'runs':[]},
                                'payloads': {'payloads':[]}, 'keys': {'recorded':True,'sent_to_device':False},
                                'text': {'recorded':True,'sent_to_device':False},
                                'shortcut/home': {'recorded':True,'sent_to_device':False}}.get(path, {})
                    route.fulfill(status=200, json=response)
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.evaluate("sendKey('up')")
                expect(page.locator('#feedback')).to_contain_text('Recorded')
                page.locator('#toggleKeyboard').click()
                page.locator('#typed').fill('hello')
                page.locator('#remoteTextForm').evaluate('(form) => form.requestSubmit()')
                expect(page.locator('#feedback')).to_have_text('Text recorded')
                page.evaluate("sendRemoteShortcut('home')")
                expect(page.locator('#feedback')).to_have_text('Recorded Go Home')
                browser.close()
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_editor_is_temporarily_unavailable_while_stop_is_pending(self):
        started, release = threading.Event(), threading.Event()
        class Handler(PanelHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                started.set(); release.wait(10)
                payload = json.dumps({'recording':False, 'send_keys':False,
                                      'steps':[{'action':'tap','key':'down','count':1,'wait':0}]}).encode()
                self.send_response(200); self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload))); self.end_headers(); self.wfile.write(payload)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox']); page = browser.new_page()
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    if path == 'recording' and route.request.method == 'POST':
                        route.continue_(); return
                    response = {'setup': {'console':'11:22:33:44:55:66', 'ip':'10.0.0.1', 'controller':'11:22:33:44:55:77'},
                                'macros': {'macros':['alpha']}, 'macros/alpha': {'steps':[], 'options':{}},
                                'devices': {'devices':[]}, 'recording': {'recording':True,'send_keys':False,'target':'alpha'},
                                'macro-history': {'runs':[]}, 'payloads': {'payloads':[]}}.get(path, {})
                    route.fulfill(status=200, json=response)
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/'); page.locator('[data-view="macros"]').click()
                expect(page.locator('#filename')).to_have_text('alpha')
                expect(page.locator('#stopRecording')).to_be_enabled(); page.locator('#stopRecording').click()
                self.assertTrue(started.wait(3))
                expect(page.locator('#editor')).to_have_attribute('inert', '')
                page.locator('#add').evaluate('(button) => button.focus()')
                self.assertFalse(page.locator('#add').evaluate('(button) => document.activeElement === button'))
                release.set()
                expect(page.locator('#editor')).not_to_have_attribute('inert', '')
                expect(page.locator('#steps .step')).to_have_count(1)
                expect(page.locator('#macroSummary')).to_contain_text('Unsaved changes')
                browser.close()
        finally:
            release.set(); server.shutdown(); server.server_close(); thread.join()

    def test_reloaded_recording_uses_saved_target_and_legacy_requires_confirmation(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                for target in ('beta', ''):
                    with self.subTest(target=target):
                        page = browser.new_page(); requests = []
                        def api(route):
                            path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                            if path == 'recording' and route.request.method == 'POST':
                                requests.append(route.request.post_data_json)
                                response = {'recording':False, 'steps':[], 'target':target}
                            else:
                                response = {'setup': {'console':'11:22:33:44:55:66', 'ip':'10.0.0.1', 'controller':'11:22:33:44:55:77'},
                                            'macros': {'macros':['alpha','beta']}, 'macros/alpha': {'steps':[], 'options':{}},
                                            'macros/beta': {'steps':[], 'options':{}}, 'devices': {'devices':[]},
                                            'recording': {'recording':True,'send_keys':False,'target':target},
                                            'macro-history': {'runs':[]}, 'payloads': {'payloads':[]}}.get(path, {})
                            route.fulfill(status=200, json=response)
                        page.route('**/api/v1/**', api)
                        page.goto(f'http://127.0.0.1:{server.server_port}/')
                        expect(page.locator('#remoteRecording')).to_be_visible()
                        page.locator('[data-view="macros"]').click()
                        if target:
                            expect(page.locator('#filename')).to_have_text('beta')
                            page.locator('#macroSelect').select_option('alpha')
                            expect(page.locator('#filename')).to_have_text('beta')
                            self.assertEqual(requests, [])
                            page.locator('#stopRecording').click()
                            expect(page.locator('#feedback')).to_contain_text('no steps')
                            self.assertEqual(requests[-1]['target'], 'beta')
                        else:
                            expect(page.locator('#filename')).to_have_text('alpha')
                            page.once('dialog', lambda dialog: dialog.dismiss())
                            page.locator('#stopRecording').click()
                            self.assertEqual(requests, [])
                        page.close()
                browser.close()
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_long_recordings_remain_editable_with_actionable_limits(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                cases = [
                    ([{'action':'tap','key':'up','count':1,'wait':0} for _ in range(33)], '32-action limit'),
                    ([{'action':'text','text':'a'*65,'wait':0}], '64 characters'),
                    ([{'action':'text','text':'a'*41,'wait':0}, {'action':'text','text':'b'*40,'wait':0}], '80-input limit'),
                ]
                for steps, message in cases:
                    with self.subTest(message=message):
                        page = browser.new_page()
                        def api(route):
                            path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                            if path == 'recording' and route.request.method == 'POST':
                                response = {'recording':False, 'steps':steps, 'send_keys':False}
                            else:
                                response = {'setup': {'console':'11:22:33:44:55:66', 'ip':'10.0.0.1', 'controller':'11:22:33:44:55:77'},
                                            'macros': {'macros':['alpha']}, 'macros/alpha': {'steps':[], 'options':{}},
                                            'devices': {'devices':[]}, 'recording': {'recording':False},
                                            'macro-history': {'runs':[]}, 'payloads': {'payloads':[]}}.get(path, {})
                            route.fulfill(status=200, json=response)
                        page.route('**/api/v1/**', api)
                        page.goto(f'http://127.0.0.1:{server.server_port}/')
                        page.locator('[data-view="macros"]').click()
                        expect(page.locator('#filename')).to_have_text('alpha')
                        page.evaluate("recordingTarget='alpha'; updateRecordingControls({recording:true,send_keys:false})")
                        page.locator('#stopRecording').click()
                        expect(page.locator('#steps .step')).to_have_count(len(steps))
                        expect(page.locator('#macroSummary')).to_contain_text(message)
                        expect(page.locator('#feedback')).to_contain_text(message)
                        page.locator('#save').click()
                        expect(page.locator('#feedback')).to_contain_text(message)
                        if len(steps)==33:
                            page.once('dialog', lambda dialog: dialog.accept())
                            page.locator('#steps .remove-step').last.click()
                            expect(page.locator('#steps .step')).to_have_count(32)
                            expect(page.locator('#macroSummary')).not_to_contain_text('32-action limit')
                        page.close()
                browser.close()
        finally:
            server.shutdown(); server.server_close(); thread.join()
