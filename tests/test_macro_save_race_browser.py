"""Exercise macro save races with a delayed disposable HTTP endpoint."""
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler, sync_playwright
if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class MacroSaveRaceTest(unittest.TestCase):
    def test_create_blocked_while_recording_or_saving(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox']); page = browser.new_page()
                requests = []
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    if route.request.method == 'POST': requests.append(path)
                    response = {'setup': {'device_type':'tv','console':'12:34:56:78:9A:BC'},
                                'macros': {'macros':['alpha']}, 'macros/alpha': {'steps': [], 'options': {}},
                                'devices': {'devices': []}, 'recording': {'recording':False},
                                'macro-history': {'runs': []}, 'payloads': {'payloads': []}}.get(path, {})
                    route.fulfill(status=200, json=response)
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/'); page.locator('[data-view="macros"]').click()
                expect(page.locator('#filename')).to_have_text('alpha')
                for flag in ('recordingStarting', 'recordingActive', 'macroSavePending'):
                    with self.subTest(flag=flag):
                        page.evaluate(f'{flag} = true')
                        page.locator('#newName').fill('other')
                        page.locator('#newMacro').dispatch_event('submit')
                        expect(page.locator('#feedback')).to_contain_text('recording' if flag.startswith('recording') else 'save')
                        self.assertEqual(requests, [])
                        expect(page.locator('#filename')).to_have_text('alpha')
                        expect(page.locator('#newName')).to_have_value('other')
                        page.evaluate(f'{flag} = false')
                browser.close()
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_recording_start_keeps_original_target_while_request_pending(self):
        started, release = threading.Event(), threading.Event()
        class Handler(PanelHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                started.set(); release.wait(10)
                payload = b'{"recording":true,"send_keys":false}'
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
                    response = {'macros': {'macros':['alpha','beta']},
                                'macros/alpha': {'steps': [], 'options': {}},
                                'macros/beta': {'steps': [], 'options': {}},
                                'devices': {'devices': []}, 'recording': {'recording':False},
                                'macro-history': {'runs': []}, 'payloads': {'payloads': []}}.get(path, {})
                    route.fulfill(status=200, json=response)
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/'); page.locator('[data-view="macros"]').click()
                expect(page.locator('#filename')).to_have_text('alpha')
                expect(page.locator('#recordMacro')).to_be_enabled(); page.locator('#recordMacro').click()
                self.assertTrue(started.wait(3))
                page.locator('#macroSelect').select_option('beta')
                expect(page.locator('#filename')).to_have_text('alpha')
                expect(page.locator('#macroSelect')).to_have_value('alpha')
                release.set(); expect(page.locator('#remoteRecording')).to_be_visible()
                page.locator('[data-view="macros"]').click()
                page.locator('#delete').click()
                expect(page.locator('#feedback')).to_contain_text('Finish or cancel the recording')
                page.locator('#restoreMacros').set_input_files({'name':'backup.json','mimeType':'application/json','buffer':b'{}'})
                expect(page.locator('#feedback')).to_contain_text('Finish or cancel the recording')
                browser.close()
        finally:
            release.set(); server.shutdown(); server.server_close(); thread.join()

    def test_save_response_does_not_replace_newer_edits_or_other_macro(self):
        started, release = threading.Event(), threading.Event()
        class Handler(PanelHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                started.set()
                release.wait(10)
                payload = json.dumps({'steps': body['steps'], 'options': body['options']}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                for switch in (False, True):
                    with self.subTest(switch=switch):
                        started.clear(); release.clear()
                        page = browser.new_page()
                        def api(route):
                            path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                            if path == 'macros/alpha' and route.request.method == 'POST':
                                route.continue_(); return
                            response = {'setup': {'console': '11:22:33:44:55:66', 'ip': '10.0.0.1', 'controller': '11:22:33:44:55:77'},
                                        'devices': {'devices': []}, 'macros': {'macros': ['alpha', 'beta']},
                                        'macros/alpha': {'steps': [{'action':'tap','key':'up','count':1,'wait':0}], 'options': {}},
                                        'macros/beta': {'steps': [{'action':'tap','key':'down','count':1,'wait':0}], 'options': {}},
                                        'macro-history': {'runs': []}, 'recording': {'recording': False},
                                        'payloads': {'payloads': []}, 'settings/hen': {'enabled': False, 'port':9028}}.get(path, {})
                            route.fulfill(status=200, json=response)
                        page.route('**/api/v1/**', api)
                        page.goto(f'http://127.0.0.1:{server.server_port}/')
                        page.locator('[data-view="macros"]').click()
                        key = page.locator('#steps [data-focus-key=key]').first
                        expect(key).to_have_value('up')
                        key.select_option('left')
                        page.locator('#save').click()
                        self.assertTrue(started.wait(3))
                        if switch:
                            page.once('dialog', lambda dialog: dialog.accept())
                            page.locator('#macroSelect').select_option('beta')
                            expect(page.locator('#filename')).to_have_text('beta')
                            expect(key).to_have_value('down')
                            page.locator('#macroSelect').select_option('alpha')
                            expect(page.locator('#filename')).to_have_text('beta')
                            expect(page.locator('#macroSelect')).to_have_value('beta')
                            expect(page.locator('#delete')).to_be_disabled()
                            expect(page.locator('#restoreMacrosButton')).to_be_disabled()
                        else:
                            key.select_option('right')
                        release.set()
                        expect(page.locator('#feedback')).to_contain_text('Saved alpha')
                        if switch:
                            expect(page.locator('#filename')).to_have_text('beta')
                            expect(key).to_have_value('down')
                        else:
                            expect(key).to_have_value('right')
                            expect(page.locator('#save')).to_be_enabled()
                        page.close()
                browser.close()
        finally:
            release.set(); server.shutdown(); server.server_close(); thread.join()

    def test_json_mode_cannot_discard_json_by_visual_undo(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox']); page = browser.new_page()
                responses = {'macros': {'macros': ['alpha']}, 'macros/alpha': {'steps': [{'action':'tap','key':'up','count':1,'wait':0}], 'options': {}},
                             'devices': {'devices': []}, 'macro-history': {'runs': []}, 'payloads': {'payloads': []}}
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    route.fulfill(status=200, json=route.request.post_data_json if path=='macros/alpha' and route.request.method=='POST' else responses.get(path, {}))
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/'); page.locator('[data-view="macros"]').click()
                page.locator('#steps [data-focus-key=key]').first.select_option('left')
                page.locator('#advancedMode').click(); expect(page.locator('#undo')).to_be_disabled()
                data = json.loads(page.locator('#json').input_value()); data[0]['key'] = 'right'
                page.locator('#json').fill(json.dumps(data))
                page.locator('#visualMode').click(); expect(page.locator('#steps [data-focus-key=key]').first).to_have_value('right')
                page.locator('#undo').click(); expect(page.locator('#steps [data-focus-key=key]').first).to_have_value('left')
                page.locator('#advancedMode').click()
                data[0]['key'] = 'down'; page.locator('#json').fill(json.dumps(data, separators=(',', ':')))
                page.locator('#save').click(); expect(page.locator('#save')).to_be_disabled()
                expect(page.locator('#macroSummary')).to_contain_text('Saved')
                page.locator('#visualMode').click(); expect(page.locator('#steps [data-focus-key=key]').first).to_have_value('down')
                browser.close()
        finally:
            server.shutdown(); server.server_close(); thread.join()
