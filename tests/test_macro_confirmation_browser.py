"""Exercise remote macro gestures with disposable storage and no hardware."""
import threading
import unittest
from http.server import ThreadingHTTPServer

from test_macro_editor_browser import PanelHandler, sync_playwright

if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class MacroConfirmationTest(unittest.TestCase):
    def setUp(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.runs = []
        self.url = f'http://127.0.0.1:{server.server_port}/'
        self.power = 'on'

        def api(route):
            path = route.request.url.split('/api/v1/', 1)[1].split('?', 1)[0]
            if route.request.method == 'POST' and path.endswith('/run'):
                self.runs.append(path)
            replies = {
                'setup': {'device_type': 'ps5', 'console': 'AA:BB:CC:DD:EE:FF',
                          'controller': 'AA:BB:CC:DD:EE:01', 'ip': '192.168.1.5'},
                'devices': {'devices': [{'id':'AA:BB:CC:DD:EE:FF','name':'PS5','selected':True}]},
                'health': {'power':self.power, 'keyboard':{}, 'hen':{'status':'disabled'}},
                'macros': {'macros': ['demo','other']},
                'macros/demo/run': {'job_id': '1'}, 'macros/other/run': {'job_id': '1'},
                'jobs/1': {'state': 'done'},
            }
            route.fulfill(status=200, json=replies.get(path, {}))

        self.api = api

    def test_touch_hold_and_cancel(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width':390,'height':844}, has_touch=True, is_mobile=True)
            page.route('**/api/v1/**', self.api)
            page.add_init_script("""const choice={check:'builtin:ps5',
                reachable:{mode:'macro',macro:'demo'},unavailable:{mode:'macro',macro:'other'}};
                localStorage.setItem('prkey-remote-shortcuts-v1',JSON.stringify({
                  device_button:{mode:'conditional',...choice},
                  macro_buttons:[{macro:'demo',icon:'bolt',conditional:choice},{macro:'demo',icon:'bolt'}]
                }));""")
            page.goto(self.url)
            cdp = page.context.new_cdp_session(page)
            device = page.locator('#remoteDevices .selected')
            dialog = page.locator('#confirmAction')
            expect(device).to_have_attribute('data-state','good')
            device.tap()
            expect(dialog).to_be_visible()
            dialog.get_by_text('Cancel').click()
            def hold(control, cancel=False):
                box = control.bounding_box()
                point = {'x':box['x']+box['width']/2,'y':box['y']+box['height']/2}
                cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[point]})
                if cancel:
                    cdp.send('Input.dispatchTouchEvent',{'type':'touchCancel','touchPoints':[]})
                page.wait_for_timeout(750)
                if not cancel:
                    cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]})
                page.wait_for_timeout(400)
                expect(dialog).to_be_hidden()
            hold(device, cancel=True)
            self.assertEqual(self.runs, [])
            hold(device)
            self.assertEqual(self.runs, ['macros/demo/run'])
            self.power = 'standby'
            page.evaluate('refreshHealth()')
            hold(page.locator('#remoteMacroRow button').first)
            hold(page.locator('#remoteMacroRow button').last)
            self.assertEqual(self.runs, ['macros/demo/run','macros/other/run','macros/demo/run'])
            browser.close()

    def test_early_tap_keyboard_and_double_tap(self):
        runs = self.runs
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 390, 'height': 844},
                                    has_touch=True, is_mobile=True)
            page.route('**/api/v1/**', self.api)
            page.add_init_script("""localStorage.setItem('prkey-remote-shortcuts-v1',
                JSON.stringify({macro_buttons:[{macro:'demo', icon:'bolt'}],
                                shortcuts:['macro:demo']}));""")
            page.goto(self.url)
            button = page.locator('#remoteMacroRow button').first
            shortcut = page.locator('#remoteShortcuts button').first
            dialog = page.locator('#confirmAction')
            expect(button).to_be_enabled()
            # Reproduce the first 360 ms deterministically, even on slow CI.
            page.evaluate('performance.now = () => 100')
            for control in (button, shortcut):
                control.tap()
                expect(dialog).to_be_visible(timeout=2000)
                self.assertEqual(runs, [])
                dialog.get_by_text('Cancel').click()
                expect(dialog).to_be_hidden()

            # Enter must never count as a second physical tap.
            button.tap()
            button.press('Enter')
            expect(dialog).to_be_visible(timeout=2000)
            self.assertEqual(runs, [])
            dialog.get_by_text('Cancel').click()
            expect(dialog).to_be_hidden()

            button.tap()
            button.tap()
            expect(page.locator('#feedback')).to_have_text('Macro finished.')
            page.wait_for_timeout(400)  # A stray single-tap timer would reopen the dialog.
            expect(dialog).to_be_hidden()
            self.assertEqual(runs, ['macros/demo/run'])
            browser.close()

    def test_halt_cancels_pending_gestures_and_shared_check(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width':390,'height':844},has_touch=True,is_mobile=True)
            pending = []
            switched = False
            def api(route):
                nonlocal switched
                if route.request.url.endswith('/devices'):
                    if route.request.method=='POST':
                        switched = True
                    route.fulfill(json={'devices':[
                        {'id':'ps5','name':'PS5','selected':not switched},
                        {'id':'other','name':'Other','selected':switched}]})
                    return
                if route.request.url.endswith('/health/check'):
                    pending.append(route)
                else:
                    self.api(route)
            page.route('**/api/v1/**',api)
            page.add_init_script("""localStorage.setItem('prkey-custom-checks-v1',
                JSON.stringify([{id:'mine',name:'Test',ip:'192.168.1.3',port:''}]));
                localStorage.setItem('prkey-remote-shortcuts-v1',JSON.stringify({
                  device_button:{mode:'conditional',check:'mine',reachable:{mode:'macro',macro:'demo'}},
                  macro_buttons:[{macro:'demo',icon:'bolt'}]
                }));""")
            page.goto(self.url)
            device = page.locator('#remoteDevices .selected')
            button = page.locator('#remoteMacroRow button').first
            halt = page.locator('#stopMacro')
            expect(button).to_be_enabled()
            button.tap()
            halt.tap()
            page.wait_for_timeout(450)
            expect(page.locator('#confirmAction')).to_be_hidden()
            cdp = page.context.new_cdp_session(page)
            def hold(control, interrupt=False):
                box = control.bounding_box()
                point = {'x':box['x']+box['width']/2,'y':box['y']+box['height']/2}
                cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[point]})
                if interrupt:
                    halt.press('Enter')
                page.wait_for_timeout(720)
                cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]})
            hold(button,True)
            page.wait_for_timeout(400)
            expect(page.locator('#confirmAction')).to_be_hidden()
            hold(device)
            halt.tap()
            self.assertEqual(len(pending),1)
            pending.pop().fulfill(json={'status':'reachable'})
            page.wait_for_function("!customCheckPending.size")
            self.assertEqual(self.runs,[])
            hold(device)
            page.locator('#remoteDevices button').last.tap()
            expect(device).to_have_text('Other')
            pending.pop().fulfill(json={'status':'reachable'})
            page.wait_for_function("!customCheckPending.size")
            self.assertEqual(self.runs,[])
            hold(device)
            hold(device)
            self.assertEqual(len(pending),1)
            pending.pop().fulfill(json={'status':'reachable'})
            expect(page.locator('#feedback')).to_have_text('Macro finished.')
            self.assertEqual(self.runs,['macros/demo/run'])
            browser.close()

    def test_startup_joins_health_and_conditional_keys_use_supported_routes(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page()
            checks,posts = [],[]
            def api(route):
                path = route.request.url.split('/api/v1/')[1]
                if path=='health':
                    checks.append(route)
                    if len(checks)==2:
                        route.fulfill(status=503,json={'error':'Offline'})
                    elif len(checks)>2:
                        route.fulfill(json={'power':'unknown'})
                    return
                if route.request.method=='POST':
                    posts.append((path,route.request.post_data_json))
                self.api(route)
            page.route('**/api/v1/**',api)
            page.add_init_script("""localStorage.setItem('prkey-remote-shortcuts-v1',JSON.stringify({
                device_button:{mode:'conditional',check:'builtin:ps5',reachable:{mode:'key',key:'enter'}}
            }));""")
            page.goto(self.url)
            device = page.locator('#remoteDevices .selected')
            device.click()
            self.assertEqual(len(checks),1)
            self.assertEqual(posts,[])
            with page.expect_request('**/api/v1/keys'):
                checks[0].fulfill(json={'power':'on'})
            page.wait_for_function('!sendingKeys')
            self.assertEqual(posts,[('keys',{'keys':['enter']})])
            for key in ('escape','options','create','home','control-center'):
                page.evaluate('key=>deviceButtonConfig.reachable.key=key',key)
                path = 'shortcut/'+key if key in ('home','control-center') else 'keys'
                with page.expect_response('**/api/v1/'+path):
                    device.click()
                self.assertEqual(posts[-1],(path,{} if path!='keys' else {'keys':[key]}))
            self.assertEqual(len(checks),1)
            page.evaluate('refreshHealth()')
            self.assertTrue(page.evaluate('healthUnavailable'))
            device.click()
            expect(page.locator('#feedback')).to_contain_text('no action was run')
            self.assertEqual(len(posts),6)
            browser.close()
