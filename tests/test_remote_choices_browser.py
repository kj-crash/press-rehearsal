"""Remote preferences with a disposable browser profile and mocked devices."""
import threading
import unittest
from http.server import ThreadingHTTPServer
import remote_config

from test_macro_editor_browser import PanelHandler, sync_playwright

if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class RemoteChoiceTest(unittest.TestCase):
    def setUp(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f'http://127.0.0.1:{server.server_port}/'
        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = playwright.chromium.launch(args=['--no-sandbox'])
        self.addCleanup(browser.close)
        self.page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        self.page.route('**/api/v1/**', self.api)
        self.device = {'id': 'AA:BB:CC:DD:EE:FF', 'name': 'Console', 'selected': True}
        self.device_type = 'ps5'
        self.posts = []
        self.remote_config = None
        self.remote_revision = 0
        self.pickers = self.page.locator('#macroButtonSettings .conditional-action-settings select')

    def api(self, route):
        path = route.request.url.split('/api/v1/')[-1].split('?')[0]
        if path == 'remote-config':
            if route.request.method == 'POST':
                body = route.request.post_data_json
                if body.get('_revision') != str(self.remote_revision):
                    return route.fulfill(status=409, json={'error': 'Remote settings changed elsewhere.'})
                self.remote_config = remote_config.normalize(body)
                self.remote_revision += 1
                return route.fulfill(json={**self.remote_config, '_revision': str(self.remote_revision)})
            return route.fulfill(json={'configured': self.remote_config is not None,
                                       'config': self.remote_config or remote_config.normalize({}),
                                       'revision': str(self.remote_revision)})
        if route.request.method == 'POST':
            self.posts.append(path)
            if path == 'devices' and route.request.post_data_json.get('action') == 'rename':
                self.device['name'] = route.request.post_data_json['name']
        replies = {
            'devices': {'devices': [self.device]},
            'setup': {'device_type': self.device_type, 'console': self.device['id'],
                      'ip': '192.168.1.3', 'controller': 'AA:BB:CC:DD:EE:01'},
            'health': {'power': 'connected via Bluetooth' if self.device_type == 'tv' else 'on'},
            'macros': {'macros': ['demo']},
            'health/check': {'status': 'reachable'},
            'settings/reliability': {'keys': []},
        }
        route.fulfill(json=replies.get(path, {}))

    def open_remote(self):
        self.page.goto(self.url)
        self.page.wait_for_function('names.length && document.documentElement.dataset.deviceType')
        self.page.locator('#customizeRemote').click()

    def test_missing_choices_survive_sibling_edits_and_never_run_default(self):
        page = self.page
        page.goto(self.url)
        page.evaluate("""async () => {
          const choice={check:'lost',reachable:{mode:'macro',macro:'removed'},unavailable:{mode:'key',key:'home'}};
          await saveRemoteConfig({
            device_button:{mode:'conditional',macro:'old',...choice},
            macro_buttons:[{macro:'demo',icon:'bolt',conditional:choice}]
          });
        }""")
        self.open_remote()
        page.locator('#deviceButtonUnavailable').select_option('key:enter')
        self.pickers.last.select_option('key:enter')
        self.open_remote()
        for picker in (page.locator('#deviceButtonCheck'), self.pickers.first):
            expect(picker).to_have_value('lost')
            expect(picker.locator('option:checked')).to_contain_text('Missing check')
        for picker in (page.locator('#deviceButtonReachable'), self.pickers.nth(1)):
            expect(picker).to_have_value('macro:removed')
        expect(page.locator('#deviceButtonMacro')).to_have_value('old')
        expect(self.pickers.last).to_have_value('key:enter')
        button = page.locator('#remoteMacroRow button').first
        button.tap()
        expect(page.locator('#feedback')).to_contain_text('no action was run')
        self.pickers.first.select_option('builtin:ps5')
        button.tap()
        expect(page.locator('#feedback')).to_contain_text('Choose an available macro')
        expect(page.locator('#confirmAction')).to_be_hidden()
        self.assertEqual(self.posts, [])

    def test_check_edits_refresh_both_pickers_and_device_rename_survives_reload(self):
        page = self.page
        self.open_remote()
        page.locator('#addMacroButton').click()
        page.locator('[data-view="setup"]').click()
        page.locator('#addCustomCheck').click()
        inputs = page.locator('#customCheckSettings input')
        inputs.nth(0).fill('Media')
        inputs.nth(1).fill('192.168.1.7')
        page.locator('[data-view="remote"]').click()
        device_picker = page.locator('#deviceButtonCheck')
        device_picker.select_option(label='Media')
        self.pickers.first.select_option(label='Media')
        self.pickers.nth(1).select_option('macro:demo')
        check_id = device_picker.input_value()
        page.locator('[data-view="setup"]').click()
        inputs.first.fill('TV')
        page.locator('[data-view="remote"]').click()
        for picker in (device_picker, self.pickers.first):
            expect(picker.locator('option:checked')).to_have_text('TV')
        page.locator('[data-view="setup"]').click()
        page.locator('#customCheckSettings').get_by_text('Remove').click()
        page.locator('[data-view="remote"]').click()
        for picker in (device_picker, self.pickers.first):
            expect(picker).to_have_value(check_id)
            expect(picker.locator('option:checked')).to_contain_text('Missing check')
        page.once('dialog', lambda dialog: dialog.accept('Office'))
        page.locator('#renameDevice').click()
        expect(page.locator('#remoteDevices .selected')).to_have_text('Office')
        self.open_remote()
        expect(page.locator('#remoteDevices .selected')).to_have_text('Office')
        self.assertEqual(self.posts, ['devices'])

    def test_editing_a_pending_choice_cancels_the_old_press(self):
        page = self.page
        self.open_remote()
        page.locator('[data-view="setup"]').click()
        page.locator('#addCustomCheck').click()
        inputs = page.locator('#customCheckSettings input')
        inputs.nth(0).fill('Media')
        inputs.nth(1).fill('192.168.1.7')
        page.locator('[data-view="remote"]').click()
        page.locator('#deviceButtonCheck').select_option(label='Media')
        page.locator('#deviceButtonMode').select_option('conditional')
        page.locator('#deviceButtonReachable').select_option('key:home')
        pending = []
        page.route('**/api/v1/health/check', lambda route: pending.append(route))
        page.locator('#remoteDevices .selected').tap()
        page.locator('#deviceButtonReachable').select_option('key:enter')
        self.assertEqual(len(pending), 1)
        pending.pop().fulfill(json={'status': 'reachable'})
        page.wait_for_function('!pendingChoices.size')
        self.assertEqual(self.posts, [])
        page.unroute('**/api/v1/health/check')
        with page.expect_response('**/api/v1/keys'):
            page.locator('#remoteDevices .selected').tap()
        self.assertEqual(self.posts, ['health/check', 'keys'])

    def test_tv_bluetooth_cannot_drive_ps5_choice(self):
        self.device_type = 'tv'
        self.open_remote()
        page = self.page
        expect(page.locator('#deviceButtonCheck option[value="builtin:ps5"]')).to_have_count(0)
        page.evaluate("""async () => {
          const conditional={check:'builtin:ps5',reachable:{mode:'key',key:'home'}};
          await saveRemoteConfig({
            device_button:{mode:'conditional',...conditional},
            macro_buttons:[{macro:'demo',icon:'bolt',conditional}]
          });
        }""")
        self.open_remote()
        expect(self.pickers.first.locator('option:checked')).to_contain_text('unavailable')
        for selector in ('#remoteDevices .selected', '#remoteMacroRow button'):
            page.locator(selector).first.tap()
            expect(page.locator('#feedback')).to_contain_text('requires an active PS5')
        self.assertEqual(self.posts, [])
