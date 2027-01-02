"""Device status and saved-target checks with isolated mocked API responses."""
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler, sync_playwright


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class ControlStatusBrowserTest(unittest.TestCase):
    def test_device_action_mode_only_shows_relevant_editor(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                page = browser.new_page()
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    responses = {'setup': {'device_type': 'ps5'},
                                 'devices': {'devices': [{'id': 'ps5', 'name': 'PS5', 'selected': True}]},
                                 'macros': {'macros': ['power-on']},
                                 'health': {'power': 'off', 'keyboard': {}, 'hen': {'status': 'disabled'}}}
                    route.fulfill(status=200, json=responses.get(path, {}))
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.locator('[data-view="remote"]').click()
                page.locator('#customizeRemote').click()
                page.locator('#deviceButtonMode').wait_for(state='visible')

                def choose(mode):
                    page.locator('#deviceButtonMode').select_option(mode)
                    page.wait_for_timeout(50)

                choose('conditional')
                self.assertFalse(page.locator('#deviceButtonConditional').is_hidden())
                self.assertTrue(page.locator('#deviceButtonMacroWrap').is_hidden())
                self.assertTrue(page.locator('#deviceButtonKeyWrap').is_hidden())
                choose('macro')
                self.assertFalse(page.locator('#deviceButtonMacroWrap').is_hidden())
                self.assertTrue(page.locator('#deviceButtonConditional').is_hidden())
                self.assertTrue(page.locator('#deviceButtonKeyWrap').is_hidden())
                choose('key')
                self.assertFalse(page.locator('#deviceButtonKeyWrap').is_hidden())
                self.assertTrue(page.locator('#deviceButtonMacroWrap').is_hidden())
                choose('none')
                self.assertTrue(page.locator('#deviceButtonConditional').is_hidden())
                self.assertTrue(page.locator('#deviceButtonMacroWrap').is_hidden())
                self.assertTrue(page.locator('#deviceButtonKeyWrap').is_hidden())
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_linked_check_controls_device_button_across_refresh_and_reload(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                page = browser.new_page()
                check = {'status': 'unreachable'}
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    responses = {'setup': {'device_type':'ps5', 'ip':'192.168.1.5', 'console':'00:11:22:33:44:55', 'controller':'00:11:22:33:44:66'},
                                 'devices': {'devices':[{'id':'00:11:22:33:44:55','name':'PS5','selected':True}]},
                                 'macros': {'macros': []}, 'health': {'power':'on','keyboard':{},'hen':{'status':'disabled'}},
                                 'health/check': {'status':check['status']}}
                    route.fulfill(status=200, json=responses.get(path, {}))
                page.route('**/api/v1/**', api)
                page.add_init_script("""(() => {
                    localStorage.setItem('prkey-custom-checks-v1', JSON.stringify([{id:'ping',name:'PS5 ping',ip:'192.168.1.5',port:'',state:'online',show:true}]));
                    localStorage.setItem('prkey-remote-shortcuts-v1', JSON.stringify({device_button:{check:'ping',mode:'none'}}));
                })()""")
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                badge = page.locator('#remoteDevices .device-badge.selected')
                page.wait_for_function("document.querySelector('.custom-check-badge')?.dataset.state === 'bad'")
                self.assertEqual(badge.get_attribute('data-state'), 'bad')
                page.evaluate('refreshHealth()')
                self.assertEqual(badge.get_attribute('data-state'), 'bad')
                check['status'] = 'reachable'
                page.evaluate("runCustomCheck('ping', true)")
                self.assertEqual(badge.get_attribute('data-state'), 'good')
                page.evaluate('loadDevices()')
                self.assertEqual(badge.get_attribute('data-state'), 'good')
                check['status'] = 'unknown'
                page.evaluate("runCustomCheck('ping', true)")
                self.assertEqual(badge.get_attribute('data-state'), 'bad')
                self.assertIn('unavailable', badge.get_attribute('title'))
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_unavailable_custom_check_has_unknown_state(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                page = browser.new_page()
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    response = {'setup': {'device_type':'tv','console':'12:34:56:78:9A:BC'},
                                'macros': {'macros': []}, 'devices': {'devices': []}}
                    route.fulfill(status=200, json=response.get(path, {}))
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.evaluate('''() => {
                    customChecks.push({id:'test', name:'Test', ip:'192.168.1.2', port:'', state:'online', show:true});
                    customCheckResults.set('test', {status:'unknown', checked_at:new Date().toISOString()});
                    renderCustomBadges();
                }''')
                self.assertEqual(page.locator('.custom-check-badge').get_attribute('data-state'), 'unknown')
                self.assertIn('check unavailable', page.locator('.custom-check-badge').get_attribute('aria-label'))
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_inflight_sends_do_not_erase_new_text_or_submit_twice(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                page = browser.new_page()
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    responses = {'setup': {'device_type':'tv', 'console':'12:34:56:78:9A:BC'},
                                 'macros': {'macros': []}, 'devices': {'devices': []},
                                 'notifications': {'enabled': True}}
                    route.fulfill(status=200, json=responses.get(path, {}))
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.wait_for_function("!document.querySelector('#notifyPS5').disabled")
                page.evaluate('''() => {
                    const previous = call; window.sentBodies = [];
                    call = (path, data) => {
                        if ((path !== '/text' && path !== '/notifications') || data === undefined) return previous(path, data);
                        sentBodies.push({path, data});
                        return new Promise(resolve => window.finishSend = resolve);
                    };
                }''')
                page.locator('#toggleKeyboard').click()
                page.locator('#typed').fill('first')
                page.locator('#remoteTextForm button').click()
                page.locator('#typed').fill('new draft')
                page.locator('#remoteTextForm').dispatch_event('submit')
                self.assertEqual(page.evaluate('sentBodies.length'), 1)
                page.evaluate('finishSend({})')
                page.wait_for_function("!document.querySelector('#remoteTextForm button').disabled")
                self.assertEqual(page.locator('#typed').input_value(), 'new draft')
                page.locator('#notifyOpen').click()
                page.locator('#notifyMessage').fill('first notice')
                page.locator('#notifyPS5').click()
                page.locator('#notifyMessage').fill('new notice')
                page.locator('#remoteNotifyForm').dispatch_event('submit')
                self.assertEqual(page.evaluate('sentBodies.length'), 2)
                page.evaluate('finishSend({})')
                page.wait_for_function("!document.querySelector('#notifyPS5').disabled")
                self.assertEqual(page.locator('#notifyMessage').input_value(), 'new notice')
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_health_describes_uncertainty_and_known_targets_match_device(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                page = browser.new_page()
                state = {'power': 'on'}
                config = {'device_type': 'ps5', 'ip': '192.168.1.5', 'delay': 20,
                          'console': '12:34:56:78:9A:BC', 'controller': '12:34:56:78:9A:BD'}
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    response = {'setup': config, 'macros': {'macros': []}, 'devices': {'devices': []},
                                'health': {'power': state['power'], 'keyboard': {}, 'hen': {'status': 'disabled'}},
                                'setup/keyboard': {'available': True, 'powered': True, 'consoles': [config['console']]}}
                    route.fulfill(status=200, content_type='application/json', body=json.dumps(response.get(path, {})))
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.wait_for_function("document.querySelector('#consoleStatus').getAttribute('aria-label') === 'PS5 on'")
                for power, label, badge_state in [('standby', 'PS5 in standby', 'unknown'),
                                                  ('reachable', 'PS5 reachable; power state unknown', 'unknown'),
                                                  ('off or unreachable', 'PS5 off or unreachable', 'unknown')]:
                    state['power'] = power
                    page.evaluate('refreshHealth()')
                    self.assertEqual(page.locator('#consoleStatus').get_attribute('aria-label'), label)
                    self.assertEqual(page.locator('#consoleStatus').get_attribute('data-state'), badge_state)
                page.locator('[data-view="pair"]').click()
                page.locator('[data-setup-step="2"]').click()
                page.get_by_role('button', name='Use saved PS5 · '+config['console']).wait_for(state='visible')
                page.locator('[data-setup-step="0"]').click()
                page.locator('#setupDeviceType').select_option('tv')
                page.locator('[data-setup-step="2"]').click()
                self.assertEqual(page.locator('#setupKnown button').count(), 0)
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_pair_input_and_cancel_wait_for_inflight_status(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=['--no-sandbox'])
                page = browser.new_page()
                def api(route):
                    path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
                    responses = {'setup': {'device_type': 'tv', 'delay': 20},
                                 'macros': {'macros': []}, 'devices': {'devices': []}}
                    route.fulfill(status=200, json=responses.get(path, {}))
                page.route('**/api/v1/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.locator('#pair').wait_for(state='visible')
                page.locator('[data-setup-step="2"]').click()
                page.evaluate('''() => {
                    const previous = call; window.pairActions = [];
                    call = (path, data) => {
                        if (path !== '/setup/pair') return previous(path, data);
                        pairActions.push(data.action);
                        if (data.action === 'status') return new Promise(resolve => window.finishPoll = resolve);
                        if (data.action === 'code') return Promise.resolve({phase:'verifying', token:'test'});
                        if (data.action === 'cancel') return Promise.resolve({phase:'cancelled'});
                        return Promise.resolve({phase:'code', token:'test'});
                    };
                }''')
                page.evaluate("setupPairRequest('start')")
                page.evaluate("() => { window.pendingPoll = setupPairRequest('status'); }")
                page.locator('#setupPin').fill('123456')
                page.locator('#setupSendPin').click()
                self.assertEqual(page.locator('#setupPin').input_value(), '123456')
                self.assertEqual(page.evaluate('pairActions'), ['start', 'status'])
                page.evaluate("finishPoll({phase:'code', token:'test'})")
                page.wait_for_function("pairActions.includes('code')")
                self.assertEqual(page.locator('#setupPin').input_value(), '')
                page.evaluate("() => { window.pendingPoll = setupPairRequest('status'); }")
                page.locator('#setupPairCancel').click()
                self.assertEqual(page.evaluate('pairActions.filter(x => x === "cancel").length'), 0)
                page.evaluate("finishPoll({phase:'waiting', token:'test'})")
                page.wait_for_function("pairActions.includes('cancel')")
                self.assertIn('Pairing cancelled', page.locator('#setupPairState').inner_text())
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
