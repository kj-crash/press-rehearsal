"""Browser coverage for macro editor timing presets and drag reordering.

Run with a Python environment containing Playwright and its Chromium browser.
The HTTP API is mocked; the test never contacts the console.
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from web_panel import render_console
import remote_config

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


class PanelHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            return self.send_error(404)
        body = render_console()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def install_remote_fixture(page):
    """Stateful host-owned settings, including first-load legacy import."""
    state = {'config': None, 'revision': 0}
    def api(route):
        if route.request.method == 'GET':
            return route.fulfill(json={'configured': state['config'] is not None,
                                       'config': state['config'] if state['config'] is not None else remote_config.normalize({}),
                                       'revision': str(state['revision'])})
        body = route.request.post_data_json
        if body.get('_revision') != str(state['revision']):
            return route.fulfill(status=409, json={'error': 'Remote settings changed elsewhere.'})
        state['config'] = remote_config.normalize(body)
        state['revision'] += 1
        return route.fulfill(json={**state['config'], '_revision': str(state['revision'])})
    page.route('**/api/v1/remote-config', api)
    return state


@unittest.skipUnless(sync_playwright, "Playwright is not installed")
class MacroEditorBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), PanelHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_host_custom_checks_are_probed_after_remote_config_loads(self):
        requests = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(chromium_sandbox=True)
            page = browser.new_page()
            def api(route):
                path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                if path == 'health/check':
                    requests.append(route.request.post_data_json)
                response = {
                    'remote-config': {'configured': True, 'revision': 'fixture', 'config': {'custom_checks': [
                        {'id': 'host-check', 'name': 'Tools', 'ip': '192.168.1.5',
                         'port': '8080', 'show': True}]}},
                    'health/check': {'status': 'reachable', 'checked_at': '2099-01-01T00:00:00Z'},
                    'health': {'keyboard': {'paired': True}, 'power': 'on', 'hen': {'status': 'disabled'}},
                    'setup': {'device_type': 'ps5'}, 'devices': {'devices': []},
                    'macros': {'macros': []}, 'settings/reliability': {'keys': []},
                    'payloads': {'payloads': []},
                }.get(path, {})
                route.fulfill(status=200, json=response)
            page.route('**/api/v1/**', api)
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            expect(page.locator('.custom-check-badge')).to_have_attribute('data-state', 'good')
            self.assertEqual(requests, [{'ip': '192.168.1.5', 'port': 8080}])
            browser.close()

    def test_tv_device_switcher_checks_and_macro_actions(self):
        first, second = '12:34:56:78:9A:BC', '12:34:56:78:9A:BD'
        state = {'selected': first}
        changes = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            def api(route):
                path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                config = {'device_type':'tv', 'console':state['selected'], 'ip':'', 'delay':20}
                if path == 'devices':
                    if route.request.method == 'POST':
                        action = route.request.post_data_json
                        changes.append(action)
                        state['selected'] = action['device']
                        config['console'] = state['selected']
                        response = {'setup':config}
                    else:
                        response = {'devices':[{'id':first,'name':'TCL','selected':state['selected']==first},
                                                {'id':second,'name':'SHIELD','selected':state['selected']==second}]}
                else:
                    response = {'setup':config, 'health':{'keyboard':{'paired':True},'power':'unknown','hen':{'status':'disabled'}},
                                'macros':{'macros':['sample']}, 'macros/sample':{'steps':[]},
                                'settings/reliability':{'keys':[]}, 'payloads':{'payloads':[]}}.get(path, {})
                route.fulfill(status=200, json=response)
            page.route('**/api/v1/**', api)
            install_remote_fixture(page)
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            expect(page.locator('#remoteDevice')).to_have_value(first)
            expect(page.locator('.device-badge.selected')).to_have_text('TCL')
            expect(page.locator('#consoleStatus')).to_be_hidden()
            expect(page.locator('#henStatusBadge')).to_be_hidden()
            expect(page.locator('#payloadSettings')).to_be_hidden()
            page.locator('#remoteDevice').select_option(second)
            expect(page.locator('#remoteDevice')).to_have_value(second)
            self.assertEqual(changes[-1], {'action':'select','device':second})
            page.locator('#customizeRemote').click()
            expect(page.locator('.tv-volume')).to_have_count(0)
            page.locator('#showTvNumberPad').check()
            expect(page.locator('#tvNumberPad')).to_be_visible()
            page.locator('#showTvNavigation').uncheck()
            expect(page.locator('.tv-actions')).to_be_hidden()
            page.locator('#showTvNavigation').check()
            page.locator('[data-view="setup"]').click()
            page.locator('#checkConsole').click()
            page.locator('[data-view="remote"]').click()
            expect(page.locator('#consoleStatus')).to_be_visible()
            page.reload()
            expect(page.locator('#consoleStatus')).to_be_visible()
            page.locator('[data-view="macros"]').click()
            page.locator('#openMacro').click()
            page.locator('#add').click()
            self.assertEqual(errors, [])
            expect(page.locator('#steps .step')).to_have_count(1, timeout=5000)
            page.locator('#steps .step .step-fields label').first.locator('select').select_option('connect_device')
            expect(page.locator('#steps .step .step-fields label').nth(1).locator('select')).to_have_value(second)
            page.locator('#steps .step .step-fields label').first.locator('select').select_option('disconnect_device')
            expect(page.locator('#steps .step .step-fields label').nth(1).locator('select')).to_have_value(second)
            self.assertEqual(errors, [])
            self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
            browser.close()

    def test_macro_history_and_last_result_at_common_sizes(self):
        responses = {
            'setup': {'ip': '192.0.2.4', 'console': '00:11:22:33:44:55', 'controller': '00:11:22:33:44:66'},
            'macros': {'macros': ['sample', 'another']},
            'macros/sample': {'steps': []}, 'macros/another': {'steps': []},
            'macros/sample/run': {'job_id': 'mock-job'}, 'jobs/mock-job': {'state': 'done'},
            'settings/reliability': {'keys': []}, 'payloads': {'payloads': []},
        }
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            for width, height in ((390, 844), (844, 390), (1440, 900)):
                with self.subTest(size=(width, height)):
                    page = browser.new_page(viewport={'width': width, 'height': height})
                    runs = [{'macro': 'sample', 'outcome': 'stopped'}]

                    def api(route):
                        path = route.request.url.split('/api/v1/', 1)[1]
                        if path == 'macros/sample/run':
                            runs.insert(0, {'macro': 'sample', 'outcome': 'completed'})
                        response = {'runs': runs} if path == 'macro-history' else responses.get(path, {})
                        route.fulfill(status=200, json=response)

                    page.route('**/api/v1/**', api)
                    install_remote_fixture(page)
                    page.goto(f'http://127.0.0.1:{self.server.server_port}/')
                    page.locator('[data-view="macros"]').click()
                    result = page.locator('#macroLastResult')
                    expect(result).to_have_text('Last run: Stopped')
                    page.locator('#macroSelect').select_option('another')
                    expect(result).to_have_text('No recent run')
                    page.locator('#macroSelect').select_option('sample')
                    page.locator('#runSelectedMacro').click()
                    page.locator('#confirmButton').click()
                    expect(result).to_have_text('Last run: Completed')
                    history = page.locator('#macroHistoryDetails')
                    self.assertFalse(history.get_attribute('open'))
                    expect(page.locator('#macroHistory li')).to_have_count(2)
                    history.locator('summary').click()
                    expect(history).to_have_attribute('open', '')
                    expect(page.locator('#macroHistory li').nth(0)).to_contain_text('sample · time unavailable · Completed')
                    expect(page.locator('#macroHistory li').nth(1)).to_contain_text('sample · time unavailable · Stopped')
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                    page.close()
            browser.close()

    def test_custom_health_check_settings_and_badge(self):
        responses = {
            'setup': {'ip': '192.0.2.4', 'console': '00:11:22:33:44:55', 'controller': '00:11:22:33:44:66'},
            'health': {'keyboard': {'paired': True}, 'power': 'on', 'hen': {'status': 'unknown'}},
            'health/check': {'status': 'reachable', 'checked_at': '2099-01-01T00:00:00+00:00'},
            'macros': {'macros': ['boot']}, 'settings/reliability': {'keys': []}, 'payloads': {'payloads': []},
        }
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 390, 'height': 844}, has_touch=True)
            errors, requests = [], []
            page.on('pageerror', lambda error: errors.append(str(error)))
            def api(route):
                path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                if path == 'health/check': requests.append(route.request.post_data_json)
                route.fulfill(status=200, content_type='application/json', body=json.dumps(responses.get(path, {})))
            page.route('**/api/v1/**', api)
            install_remote_fixture(page)
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            page.locator('[data-view="setup"]').click()
            page.get_by_role('button', name='+ Add check').click()
            entry = page.locator('.custom-check-entry').first
            entry.get_by_label('Badge name').fill('Tools')
            entry.get_by_label('Private IPv4').fill('10.0.0.5')
            entry.get_by_label('TCP port (optional)').fill('9028')
            entry.get_by_role('button', name='Check now').click()
            expect(page.get_by_role('button', name='Tools: reachable', exact=False)).to_be_visible()
            self.assertEqual(requests[-1], {'ip': '10.0.0.5', 'port': 9028})
            entry.get_by_label('Show badge').uncheck()
            expect(page.get_by_role('button', name='Tools: reachable', exact=False)).to_have_count(0)
            page.reload()
            page.locator('[data-view="setup"]').click()
            entry = page.locator('.custom-check-entry').first
            expect(entry.get_by_label('Private IPv4')).to_have_value('10.0.0.5')
            entry.get_by_role('button', name='Remove').click()
            expect(page.locator('.custom-check-entry')).to_have_count(0)
            self.assertEqual(errors, [])
            browser.close()

    def test_custom_checks_recheck_only_on_health_transitions_or_tap(self):
        health = {'keyboard': {'paired': True, 'connected': True}, 'power': 'on', 'hen': {'status': 'unknown'}}
        check = {'status': 'reachable', 'checked_at': '2099-01-01T00:00:00+00:00'}
        calls = []
        responses = {'setup': {'ip':'192.0.2.4','console':'00:11:22:33:44:55','controller':'00:11:22:33:44:66'},
                     'macros': {'macros':['boot']}, 'settings/reliability': {'keys':[]}, 'payloads': {'payloads':[],'quick_starts':[]}}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width':390,'height':844})
            page.add_init_script("localStorage.setItem('prkey-custom-checks-v1', JSON.stringify([{id:'one',name:'Tools',ip:'10.0.0.5',port:'8080',show:true}]))")
            def api(route):
                path=route.request.url.split('/api/v1/',1)[1].split('?',1)[0]
                if path == 'health/check': calls.append(route.request.post_data_json)
                result=health if path=='health' else check if path=='health/check' else responses.get(path,{})
                route.fulfill(status=200,content_type='application/json',body=json.dumps(result))
            page.route('**/api/v1/**',api)
            install_remote_fixture(page)
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            badge=page.locator('.custom-check-badge')
            expect(badge).to_have_attribute('data-state','good')
            self.assertEqual(len(calls),1)
            page.evaluate('refreshHealth()'); page.evaluate('refreshHealth()')
            self.assertEqual(len(calls),1, 'unchanged cached state must not re-probe')
            page.evaluate('''() => { customCheckResults.get('one').checked_at = new Date().toISOString(); const original = window.setTimeout; window.setTimeout = (fn, delay) => delay > 50000 ? (window.retryCheck = fn, 99999) : original(fn, delay); }''')
            health['power']='off'; health['keyboard']['connected']=False; check['status']='unreachable'
            page.evaluate('refreshHealth()')
            expect(badge).to_have_attribute('data-state','stale')
            self.assertEqual(len(calls),1, 'cooldown defers transition probes')
            page.evaluate('''() => { const now = Date.now(); Date.now = () => now + 61000; window.retryCheck(); }''')
            expect(badge).to_have_attribute('data-state','bad')
            self.assertEqual(len(calls),2, 'simultaneous changes require one recheck')
            page.evaluate('refreshHealth()')
            self.assertEqual(len(calls),2)
            check['status']='reachable'; badge.click()
            expect(badge).to_have_attribute('data-state','good')
            self.assertEqual(len(calls),3)
            health['power']='on'; health['keyboard']['connected']=True
            page.evaluate('refreshHealth()')
            expect(badge).to_have_attribute('data-state','stale')
            badge.click()
            expect(badge).to_have_attribute('data-state','good')
            self.assertEqual(len(calls),4)
            page.close(); browser.close()

    def test_hen_rechecks_on_open_and_health_transitions(self):
        stale = {'status': 'loaded', 'checked_at': '2000-01-01T00:00:00+00:00'}
        fresh = {'status': 'loaded', 'checked_at': '2099-01-01T00:00:00+00:00'}
        health = {'keyboard': {'paired': True, 'connected': True}, 'power': 'on', 'hen': stale}
        probes = []

        def api(route):
            path = route.request.url.split('/api/v1/', 1)[1]
            if path == 'health':
                result = health
            elif path == 'hen':
                probes.append(health['power'])
                health['hen'] = fresh
                result = fresh
            elif path == 'setup':
                result = {'ip': '192.0.2.4', 'console': '00:11:22:33:44:55', 'controller': '00:11:22:33:44:66'}
            else:
                result = {}
            route.fulfill(status=200, json=result)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            page.route('**/api/v1/**', api)
            install_remote_fixture(page)
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            badge = page.locator('#henStatusBadge')
            expect(badge).to_be_hidden()
            self.assertEqual(probes, [])

            health['keyboard']['connected'] = False
            page.evaluate('refreshHealth()')
            health['keyboard']['paired'] = False
            page.evaluate('refreshHealth()')
            health['power'] = 'off'
            page.evaluate('refreshHealth()')
            self.assertEqual(probes, [])

            health['hen'] = {'status': 'disabled'}
            page.reload()
            expect(badge).to_have_attribute('title', 'HEN disabled')
            health['power'] = 'on'
            page.evaluate('refreshHealth()')
            self.assertEqual(probes, [])
            browser.close()

    def test_payload_manager_fits_with_long_names(self):
        responses = {
            'setup': {'ip': '192.0.2.4', 'console': '00:11:22:33:44:55', 'controller': '00:11:22:33:44:66'},
            'health': {'keyboard': {'paired': True}, 'power': 'on', 'hen': {'status': 'unknown'}},
            'macros': {'macros': ['boot']}, 'settings/reliability': {'keys': []},
            'payloads': {'payloads': [{'id': 'local/' + 'long-payload-name-' * 8, 'name': 'Example payload with a deliberately very long name'}]},
        }
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            for width, height in ((360, 800), (390, 844), (768, 1024), (844, 390), (1024, 768), (1440, 900)):
                with self.subTest(width=width):
                    page = browser.new_page(viewport={'width': width, 'height': height})
                    def api(route):
                        path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                        route.fulfill(status=200, content_type='application/json', body=json.dumps(responses.get(path, {})))
                    page.route('**/api/v1/**', api)
                    install_remote_fixture(page)
                    page.goto(f'http://127.0.0.1:{self.server.server_port}/')
                    toggle = page.locator('#payloadSettings summary')
                    expect(toggle).to_be_visible()
                    expect(page.locator('#payloadSelect option')).to_have_count(1)
                    expect(page.locator('#refreshPayloads')).to_be_hidden()
                    toggle.press('Enter')
                    page.locator('#refreshPayloads').click()
                    expect(page.locator('#payloadSelect option')).to_have_count(1)
                    expect(page.get_by_role('button', name='Run quick start')).to_have_count(0)
                    card = page.locator('#payloadSettings').bounding_box()
                    for selector in ('#payloadSelect', '#startPayload'):
                        box = page.locator(selector).bounding_box()
                        self.assertGreaterEqual(box['x'], card['x'] - 1)
                        self.assertLessEqual(box['x'] + box['width'], card['x'] + card['width'] + 1)
                    self.assertFalse(page.evaluate('document.documentElement.scrollWidth > innerWidth'))
                    toggle.click()
                    page.evaluate('loadPayloads()')
                    expect(page.locator('#startPayload')).to_be_hidden()
                    toggle.press('Space')
                    expect(page.locator('#startPayload')).to_be_visible()
                    page.reload()
                    expect(toggle).to_be_visible()
                    expect(page.locator('#startPayload')).to_be_hidden()
                    page.close()
            browser.close()

    def test_remote_customization_on_phone_and_desktop(self):
        responses = {
            'setup': {'ip': '192.0.2.4', 'console': '00:11:22:33:44:55', 'controller': '00:11:22:33:44:66'},
            'health': {'keyboard': {'paired': True}, 'power': 'on', 'hen': {'status': 'unknown'}},
            'macros': {'macros': ['boot', 'example']}, 'settings/reliability': {'keys': []},
            'payloads': {'payloads': []},
        }
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            for width, height in ((390, 844), (844, 390), (1440, 900)):
                with self.subTest(width=width):
                    page = browser.new_page(viewport={'width': width, 'height': height})
                    # Seed legacy storage before the first unconfigured host
                    # initializes; later edits use host-owned configuration.
                    page.add_init_script("""if (!localStorage.getItem('prkey-remote-shortcuts-v1'))
                        localStorage.setItem('prkey-remote-shortcuts-v1', JSON.stringify({power_slots:['power_only',null,null,null,null]}));""")
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    def api(route):
                        path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                        route.fulfill(status=200, content_type='application/json', body=json.dumps(responses.get(path, {})))
                    page.route('**/api/v1/**', api)
                    install_remote_fixture(page)
                    page.goto(f'http://127.0.0.1:{self.server.server_port}/')
                    page.locator('#customizeRemote').click()
                    page.locator('#addMacroButton').click()
                    page.get_by_role('combobox', name='Macro for button 1').select_option('boot')
                    page.get_by_label('Choose icon for button 1: Lightning').click()
                    page.get_by_role('group', name='Icons for button 1').get_by_role('button', name='Power', exact=True).click()
                    expect(page.get_by_role('button', name='Run boot')).to_be_enabled()
                    page.reload()
                    page.locator('#customizeRemote').click()
                    expect(page.get_by_role('combobox', name='Macro for button 1')).to_have_value('boot')
                    expect(page.get_by_label('Choose icon for button 1: Power')).to_be_visible()
                    page.get_by_label('Choose icon for button 1: Power').click()
                    page.get_by_role('group', name='Icons for button 1').get_by_role('button', name='Rocket').click()
                    expect(page.get_by_label('Choose icon for button 1: Rocket')).to_be_visible()
                    page.reload()
                    page.locator('#customizeRemote').click()
                    expect(page.get_by_label('Choose icon for button 1: Rocket')).to_be_visible()
                    page.locator('#controllerLayout').select_option('stacked')
                    self.assertGreater(page.locator('#remoteSettings').bounding_box()['y'], page.locator('#controllerDeck').bounding_box()['y'])
                    page.reload()
                    page.locator('#customizeRemote').click()
                    page.locator('#controllerLayout').select_option('stacked')
                    self.assertTrue(page.locator('#remotePower').is_visible())
                    self.assertLess(page.locator('#remotePower').bounding_box()['y'], page.locator('#controllerDeck').bounding_box()['y'])
                    page.locator('#controllerScale').fill('120')
                    expect(page.locator('#controllerScaleValue')).to_have_text('120%')
                    page.reload()
                    page.locator('#customizeRemote').click()
                    expect(page.locator('#controllerScale')).to_have_value('120')
                    page.locator('#macroButtonSettings').get_by_role('button', name='Remove').click()
                    expect(page.get_by_role('button', name='Run boot')).to_have_count(0)
                    self.assertFalse(page.evaluate('document.documentElement.scrollWidth > innerWidth'))
                    self.assertEqual(errors, [])
                    page.close()
            browser.close()

    def test_presets_reorder_and_undo_on_desktop_and_touch(self):
        responses = {
            "setup": {"ip": "192.0.2.4", "console": "00:11:22:33:44:55", "controller": "00:11:22:33:44:66"},
            "connection": {"supported": True},
            "macros": {"macros": ["boot", "example"]},
            "macros/example": {"steps": [
                {"action": "tap", "key": "up", "wait": 0.7, "count": 1, "name": "first"},
                {"action": "hold", "key": "pause", "wait": 0, "duration": 0.75, "name": "second"},
            ], "options": {}},
            "settings/hen": {"enabled": False, "port": 9028},
            "settings/reliability": {"keys": ["enter"]},
            "payloads": {"payloads": []},
        }
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=["--no-sandbox"])
            for width in (1440, 390):
                with self.subTest(width=width):
                    page = browser.new_page(viewport={"width": width, "height": 2600}, has_touch=width == 390)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))

                    def api(route):
                        path = route.request.url.split("/api/v1/", 1)[1]
                        route.fulfill(status=200, content_type="application/json",
                                      body=json.dumps(responses.get(path, {})))

                    page.route("**/api/v1/**", api)
                    install_remote_fixture(page)
                    page.goto(f"http://127.0.0.1:{self.server.server_port}/")
                    page.locator('[data-view="macros"]').click()
                    expect(page.get_by_role('button', name='Start recording')).to_be_visible()
                    expect(page.get_by_role('button', name='Export')).to_be_visible()
                    steps = page.locator("#steps .step")
                    expect(steps).to_have_count(2)
                    expect(steps.nth(0).locator('.step-options')).not_to_have_attribute('open', '')
                    steps.nth(0).get_by_text('More options', exact=False).click()
                    wait = steps.nth(0).locator('label').filter(has_text='Wait (s)').locator('input')
                    wait.fill('0.25'); wait.dispatch_event('change')
                    hold = steps.nth(1).locator('input[placeholder="Until Release"]')
                    hold.fill(''); hold.dispatch_event('change')

                    handle = page.locator('.drag-handle').first
                    if width == 390:
                        expect(handle).to_be_hidden()
                        page.get_by_role('button', name='Move step 1 down').click()
                    else:
                        expect(handle).to_be_visible()
                        handle.drag_to(steps.nth(1).locator('strong'))
                    expect(steps.nth(0)).to_contain_text("second")
                    page.locator("#undo").click()
                    expect(steps.nth(0)).to_contain_text("first")
                    steps.nth(0).get_by_text('More options', exact=False).click()
                    page.get_by_label('Move step 1 to slot').select_option(label='2')
                    expect(steps.nth(0)).to_contain_text('second')
                    if not steps.nth(1).locator('.step-options').evaluate('(element) => element.open'):
                        steps.nth(1).get_by_text('More options', exact=False).click()
                    page.get_by_label('Move step 2 to slot').select_option(label='1')
                    expect(steps.nth(0)).to_contain_text('first')

                    page.locator("#advancedMode").click()
                    content = json.loads(page.locator("#json").input_value())
                    self.assertEqual(content[0]["wait"], 0.25)
                    self.assertNotIn("duration", content[1])
                    page.locator('#visualMode').click()
                    steps.nth(0).locator('.step-fields > label').nth(0).locator('select').select_option('delay')
                    steps.nth(0).locator('.step-fields > label').nth(1).locator('select').select_option('wait_hen')
                    steps.nth(0).locator('label').filter(has_text='Timeout (s)').locator('input').fill('30')
                    steps.nth(0).locator('label').filter(has_text='Timeout (s)').locator('input').dispatch_event('change')
                    steps.nth(0).locator('label').filter(has_text='On timeout').locator('select').select_option('continue')
                    key_select = steps.nth(1).locator('.step-fields > label').nth(1).locator('select')
                    self.assertEqual(key_select.locator('option').filter(has_text='PS / Pause').count(), 1)
                    key_select.select_option('ps_home')
                    self.assertEqual(steps.nth(1).locator('.step-fields > label').nth(1).locator('select').input_value(), 'ps_home')
                    page.locator('#advancedMode').click()
                    content = json.loads(page.locator('#json').input_value())
                    self.assertEqual((content[0]['action'], content[0]['timeout'], content[0]['on_timeout']), ('wait_hen', 30, 'continue'))
                    self.assertEqual((content[1]['action'], content[1]['key'], content[1]['duration']), ('hold', 'pause', 1.5))
                    self.assertEqual(errors, [])
                    page.close()
            browser.close()


    def test_legacy_step_flags_save_and_reserved_names_are_rejected(self):
        import keyboard_service as service
        state = {'steps':[{'key':'up','count':1,'wait':0}]}
        writes = []
        def api(route):
            path = route.request.url.split('/api/v1/')[1].split('?')[0]
            if route.request.method=='POST' and path.startswith('macros/'):
                writes.append(path)
                data = route.request.post_data_json
                service._validate_steps(data['steps'])
                state.update(data)
            route.fulfill(json={'macros':{'macros':['legacy']},'macros/legacy':state,
                                'devices':{'devices':[]},'settings/reliability':{'keys':[]}}.get(path,{}))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page()
            page.route('**/api/v1/**',api)
            install_remote_fixture(page)
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            page.locator('[data-view="macros"]').click()
            expect(page.locator('#filename')).to_have_text('legacy')
            page.locator('#newName').fill('legacy.meta')
            page.locator('#newName').press('Enter')
            expect(page.locator('#feedback')).to_contain_text('.meta')
            self.assertEqual(writes,[])
            options = page.locator('#steps .step-options')
            options.locator('summary').click()
            for label in ('Halt','Skip'):
                options.get_by_label(label,exact=True).check()
            expect(options.locator('summary')).to_contain_text('Halt, Skipped')
            page.locator('#saveTop').click()
            expect(page.locator('#feedback')).to_contain_text('Saved legacy')
            self.assertEqual(writes,['macros/legacy'])
            page.reload()
            page.locator('[data-view="macros"]').click()
            expect(options.locator('summary')).to_contain_text('Halt, Skipped')
            browser.close()

    def test_late_device_response_cannot_retarget_newer_macro(self):
        pending, writes = [], []
        targets = {'first':'AA:BB:CC:DD:EE:01','slow':'AA:BB:CC:DD:EE:02','last':'AA:BB:CC:DD:EE:03'}
        devices = {'devices':[{'name':name,'id':address} for name,address in targets.items()]}
        def api(route):
            path = route.request.url.split('/api/v1/')[1].split('?')[0]
            if path.startswith('macros/') and path[7:] in targets:
                if route.request.method=='POST':
                    writes.append((path,route.request.post_data_json))
                    route.fulfill(json=writes[-1][1])
                else:
                    route.fulfill(json={'steps':[], 'options':{'device':targets[path[7:]]}})
            else:
                route.fulfill(json={'devices':devices,'macros':{'macros':list(targets)},
                                    'settings/reliability':{'keys':[]}}.get(path,{}))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page()
            page.route('**/api/v1/**',api)
            install_remote_fixture(page)
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            page.locator('[data-view="macros"]').click()
            expect(page.locator('#filename')).to_have_text('first')
            page.route('**/api/v1/devices',lambda route:pending.append(route),times=1)
            with page.expect_request('**/api/v1/devices'):
                page.locator('#macroSelect').select_option('slow')
            page.locator('#macroSelect').select_option('last')
            expect(page.locator('#filename')).to_have_text('last')
            expect(page.locator('#macroDevice')).to_have_value(targets['last'])
            with page.expect_response('**/api/v1/devices'):
                pending.pop().fulfill(json=devices)
            page.locator('#add').click()
            page.locator('#saveTop').click()
            expect(page.locator('#feedback')).to_contain_text('Saved last')
            self.assertEqual([(path,body['options']['device']) for path,body in writes],
                             [('macros/last',targets['last'])])
            browser.close()

    def test_poll_saved_check_saves_and_reopens_with_its_endpoint(self):
        state = {'steps': [], 'options': {'wake': False, 'timeout': 90, 'fixed_delay': 0, 'device': ''}}
        writes = []

        def api(route):
            path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
            if path == 'macros/example' and route.request.method == 'POST':
                writes.append(route.request.post_data_json)
                state.update(writes[-1])
            responses = {'macros': {'macros': ['example']}, 'macros/example': state,
                         'devices': {'devices': []}, 'settings/reliability': {'keys': []}}
            route.fulfill(status=200, json=responses.get(path, {}))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            page.route('**/api/v1/**', api)
            install_remote_fixture(page)
            page.add_init_script("""localStorage.setItem('prkey-custom-checks-v1', JSON.stringify([
                {id:'media',name:'Media',ip:'192.168.1.4',port:'8096',state:'online',show:true}
            ]))""")
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            page.locator('[data-view="macros"]').click()
            page.locator('#add').click()
            step = page.locator('#steps .step').first
            step.locator('select[data-focus-key="action"]').select_option('poll_check')
            step.get_by_role('combobox', name='Saved check', exact=True).select_option('media', timeout=2000)
            expect(step.get_by_label('Private IPv4')).to_have_value('192.168.1.4')
            expect(step.get_by_label('TCP port (optional)')).to_have_value('8096')
            step.get_by_label('Timeout (s)').fill('12')
            step.get_by_label('Poll every (s)').fill('0.5')
            page.locator('#saveTop').click()
            expect(page.locator('#save')).to_be_disabled(timeout=2000)
            self.assertEqual(len(writes), 1)
            saved = state['steps'][0]
            self.assertEqual((saved['action'], saved['check_id'], saved['check_ip'], saved['check_port'],
                              saved['timeout'], saved['poll_interval']),
                             ('poll_check', 'media', '192.168.1.4', '8096', 12, .5))
            page.reload()
            page.locator('[data-view="macros"]').click()
            expect(step.get_by_role('combobox', name='Saved check', exact=True)).to_have_value('media')
            expect(step.get_by_label('Private IPv4')).to_have_value('192.168.1.4')
            expect(step.get_by_label('TCP port (optional)')).to_have_value('8096')
            expect(step.get_by_label('Poll every (s)')).to_have_value('0.5')
            step.get_by_label('Poll every (s)').fill('0.1')
            page.locator('#add').focus()
            page.locator('#save').click()
            expect(page.locator('#feedback')).to_contain_text('Poll')
            self.assertEqual(len(writes), 1)
            step.get_by_label('Poll every (s)').fill('1')
            step.get_by_label('Timeout (s)').fill('180')
            step.get_by_label('Wait (s)', exact=True).fill('1')
            page.locator('#add').focus()
            page.locator('#save').click()
            expect(page.locator('#feedback')).to_contain_text('180-second limit')
            self.assertEqual(len(writes), 1)
            browser.close()

    def test_macro_options_network_actions_and_detection_are_explicit(self):
        state = {'steps': [{'action': 'tap', 'key': 'up', 'count': 1, 'wait': 0}],
                 'options': {'wake': False, 'timeout': 90, 'fixed_delay': 0, 'device': ''},
                 'hen': {'enabled': False, 'port': 9028}}
        writes = []
        def api(route):
            path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
            if route.request.method == 'POST':
                writes.append((path, route.request.post_data_json))
                if path == 'macros/example': state.update(route.request.post_data_json)
                if path == 'settings/hen': state['hen'] = route.request.post_data_json
            responses = {'macros': {'macros': ['example']}, 'macros/example': state,
                         'settings/hen': state['hen'], 'devices': {'devices': []},
                         'settings/reliability': {'keys': []}, 'payloads': {'payloads': []}}
            route.fulfill(status=200, json=responses.get(path, {}))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            page.route('**/api/v1/**', api)
            install_remote_fixture(page)
            page.on('dialog', lambda dialog: dialog.accept())
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            page.locator('[data-view="macros"]').click()
            expect(page.locator('#editor')).to_be_visible()
            page.locator('#wakeBeforeMacro').check()
            expect(page.locator('#save')).to_be_enabled()
            page.locator('#discard').click()
            expect(page.locator('#wakeBeforeMacro')).not_to_be_checked()
            page.locator('#wakeBeforeMacro').check()
            page.locator('#save').click()
            expect(page.locator('#save')).to_be_disabled()
            self.assertTrue(state['options']['wake'])
            step = page.locator('#steps .step').first
            step.locator('.step-fields > label').first.locator('select').select_option('wait_check')
            expect(step.get_by_label('Key', exact=True)).to_have_count(0)
            step.get_by_label('Private IPv4').fill('10.0.0.5')
            step.get_by_label('Private IPv4').dispatch_event('change')
            page.locator('#save').click()
            expect(page.locator('#save')).to_be_disabled()
            self.assertEqual(state['steps'][0]['action'], 'wait_check')
            step.locator('.step-fields > label').first.locator('select').select_option('choose')
            self.assertFalse(any(path == 'settings/hen' for path, _ in writes))
            page.locator('[data-view="setup"]').click()
            page.locator('#henEnabled').check()
            page.locator('#henSave').click()
            expect(page.locator('#henEnabled')).to_be_checked()
            self.assertTrue(state['hen']['enabled'])
            page.locator('[data-view="macros"]').click()
            expect(page.get_by_role('button', name='Import', exact=True)).to_be_visible()
            expect(page.get_by_role('button', name='Restore', exact=True)).to_have_count(0)
            page.locator('[data-view="setup"]').click()
            for name in ('Backup', 'Choose backup to restore'):
                control = page.get_by_role('button', name=name, exact=True)
                control.focus()
                expect(control).to_be_focused()
            browser.close()


if __name__ == "__main__":
    unittest.main()
