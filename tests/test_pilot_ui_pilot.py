"""UI-to-simulated-HID pilot using the actual HTTP service and a disposable profile."""
import json
import os
import socket
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path

from tests.test_pilot_conditional_pilot import SimulatedService

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class UIPilot(unittest.TestCase):
    def test_create_assign_and_run_conditional_macro(self):
        with ExitStack() as stack:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix='pilot-ui-pilot-'))
            root = Path(tmp)
            data = root / 'data'
            data.mkdir()
            (data / 'setup.json').write_text(json.dumps({'console': '02:00:00:00:00:01', 'ip': '10.254.254.254', 'delay': 20}))
            observer_path = root / 'hid.sock'
            observer = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            observer.bind(str(observer_path))
            observer.settimeout(.1)
            stack.callback(observer.close)
            probe = socket.socket()
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
            probe.listen(8)
            stack.callback(probe.close)
            service = SimulatedService(data, port, observer_path)
            stack.callback(service.stop)
            service.start()
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(chromium_sandbox=True)
                page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
                page.set_default_timeout(8000)
                page.goto(f'http://127.0.0.1:{service.port}/')
                page.evaluate('remoteConfigReady')
                page.locator('[data-view="macros"]').click()
                def create(name):
                    page.locator('#newName').fill(name)
                    page.locator('#newMacro button').click()
                    expect(page.locator('#filename')).to_contain_text(name)
                create('branch')
                page.locator('#add').click()
                page.locator('#saveTop').click()
                expect(page.locator('#feedback')).to_contain_text('Saved branch')
                create('conditional')
                page.locator('#advancedMode').click()
                page.locator('#json').fill(json.dumps([{'action': 'choose_check',
                    'check_ip': '10.254.254.254', 'check_port': str(port),
                    'if_reachable': 'branch', 'if_unreachable': '', 'wait': 0}]))
                page.locator('#saveTop').click()
                expect(page.locator('#feedback')).to_contain_text('Saved conditional')
                page.locator('[data-view="remote"]').click()
                page.locator('#customizeRemote').click()
                page.locator('#addMacroButton').click()
                page.get_by_label('Macro for button 1').select_option('conditional')
                page.evaluate('remoteConfigQueue')
                self.assertEqual(service.request('/api/v1/remote-config')['config']['macro_buttons'][0]['macro'], 'conditional')
                button = page.locator('#remoteMacroRow button').first
                expect(button).to_be_enabled()
                evidence = os.environ.get('PILOT_UI_EVIDENCE_DIR')
                if evidence:
                    destination = Path(evidence)
                    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
                    page.screenshot(path=str(destination / 'conditional-remote-390.png'), full_page=True)
                release = b'\xa1' + bytes(8)
                press = b'\xa1\x00\x00\x52' + bytes(5)
                def run(page):
                    button = page.locator('#remoteMacroRow button').first
                    expect(button).to_be_enabled()
                    button.click()
                    expect(page.locator('#confirmAction')).to_be_visible()
                    with page.expect_response('**/api/v1/macros/conditional/run') as started:
                        page.locator('#confirmButton').click()
                    self.assertEqual(started.value.status, 202)
                    job = started.value.json()['job_id']
                    for _ in range(100):
                        result = service.request('/api/v1/jobs/' + job)
                        if result['state'] in ('done', 'failed', 'stopped'):
                            self.assertEqual(result['state'], 'done', result)
                            break
                        time.sleep(.05)
                    else:
                        self.fail('macro did not finish')
                    page.wait_for_function('activeJob === null', timeout=8000)
                    reports = []
                    while True:
                        try:
                            reports.append(observer.recv(32))
                        except socket.timeout:
                            break
                    return reports
                expected_press = [press, release, release, release, release]
                self.assertEqual(run(page), expected_press)
                probe.close()
                stopped_probe = socket.socket()
                stopped_probe.bind(('127.0.0.1', port))
                stack.callback(stopped_probe.close)
                self.assertEqual(run(page), [release])

                def reload_remote(target):
                    target.reload()
                    target.evaluate('remoteConfigReady')
                    target.locator('[data-view="remote"]').click()
                    expect(target.locator('#remoteMacroRow button').first).to_be_enabled()
                    self.assertEqual(service.request('/api/v1/remote-config')['config']['macro_buttons'][0]['macro'], 'conditional')
                    self.assertEqual(service.request('/api/v1/macros/conditional')['steps'][0]['action'], 'choose_check')

                def verify_both(target):
                    self.assertEqual(run(target), [release])
                    stopped_probe.listen(8)
                    self.assertEqual(run(target), expected_press)

                # Refresh retains the saved button and the false/true behavior.
                reload_remote(page)
                verify_both(page)
                stopped_probe.close()
                stopped_probe = socket.socket()
                stopped_probe.bind(('127.0.0.1', port))
                stack.callback(stopped_probe.close)

                # The real service process restarts against the same private data.
                service.stop()
                service.start()
                reload_remote(page)
                verify_both(page)
                stopped_probe.close()
                stopped_probe = socket.socket()
                stopped_probe.bind(('127.0.0.1', port))
                stack.callback(stopped_probe.close)

                # A separate browser context has no shared browser storage.
                second_context = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
                self.assertEqual(second_context.storage_state()['origins'], [])
                self.assertEqual(second_context.cookies(), [])
                second = second_context.new_page()
                second.set_default_timeout(8000)
                second.goto(f'http://127.0.0.1:{service.port}/')
                second.evaluate('remoteConfigReady')
                second.locator('[data-view="remote"]').click()
                verify_both(second)
                stopped_probe.close()
                stopped_probe = socket.socket()
                stopped_probe.bind(('127.0.0.1', port))
                stack.callback(stopped_probe.close)

                # Clear the second context's browser storage and reload.
                second_context.clear_cookies()
                second.evaluate('''async () => {
                    localStorage.clear(); sessionStorage.clear();
                    if (indexedDB.databases) for (const db of await indexedDB.databases()) if (db.name) await new Promise((resolve, reject) => {
                        const request = indexedDB.deleteDatabase(db.name);
                        request.onsuccess = resolve; request.onerror = () => reject(request.error);
                        request.onblocked = () => reject(Error('IndexedDB deletion blocked'));
                    });
                    if (window.caches) for (const key of await caches.keys()) await caches.delete(key);
                }''')
                self.assertEqual(second.evaluate('localStorage.length + sessionStorage.length'), 0)
                self.assertEqual(second_context.cookies(), [])
                reload_remote(second)
                verify_both(second)
                second_context.close()

                # Export through the visible UI, then import the downloaded
                # synthetic backup into an independently empty installation.
                page.locator('[data-view="setup"]').click()
                with page.expect_download() as exported:
                    page.locator('#backupMacrosSettings').click()
                backup_path = root / 'ui-backup.json'
                exported.value.save_as(str(backup_path))
                page.locator('[data-view="macros"]').click()
                with page.expect_download() as macro_export:
                    page.locator('#backupMacros').click()
                second_backup = root / 'macros-backup.json'
                macro_export.value.save_as(str(second_backup))
                settings_contents = json.loads(backup_path.read_text())
                macro_contents = json.loads(second_backup.read_text())
                settings_contents.pop('created_at')
                macro_contents.pop('created_at')
                self.assertEqual(settings_contents, macro_contents)
                target = SimulatedService(root / 'restored-data', port, observer_path)
                stack.callback(target.stop)
                target.start()
                self.assertEqual(target.request('/api/v1/macros')['macros'], [])
                service = target
                fresh_context = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
                fresh = fresh_context.new_page()
                fresh.set_default_timeout(8000)
                fresh.goto(f'http://127.0.0.1:{target.port}/')
                fresh.evaluate('remoteConfigReady')
                fresh.locator('[data-view="setup"]').click()
                fresh.once('dialog', lambda dialog: dialog.accept())
                with fresh.expect_response('**/api/v1/backup/restore') as restored:
                    fresh.locator('#restoreMacros').set_input_files(str(backup_path))
                self.assertEqual(restored.value.status, 200, restored.value.text())
                self.assertEqual(set(restored.value.json()['macros_imported']), {'branch', 'conditional'})
                stopped_probe.close()
                stopped_probe = socket.socket()
                stopped_probe.bind(('127.0.0.1', port))
                stack.callback(stopped_probe.close)
                reload_remote(fresh)
                verify_both(fresh)
                fresh_context.close()
                browser.close()
