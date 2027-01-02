"""Two real browser clients against an isolated HTTP service; no devices."""
import tempfile
import unittest
from pathlib import Path

from tests.test_pilot_service_pilot import Service

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class ConflictBrowser(unittest.TestCase):
    def test_mobile_conflict_keeps_visible_unsaved_choice_and_alert(self):
        with tempfile.TemporaryDirectory(prefix='press-rehearsal-browser-') as tmp:
            service = Service(Path(tmp) / 'data')
            self.addCleanup(service.stop)
            service.start()
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(chromium_sandbox=True)
                first = browser.new_page(viewport={'width': 390, 'height': 844})
                second = browser.new_page(viewport={'width': 390, 'height': 844})
                for page in (first, second):
                    page.goto(f'http://127.0.0.1:{service.port}/')
                    page.evaluate('remoteConfigReady')
                first.evaluate('() => saveRemoteConfig({face_swap:true})')
                second.locator('[data-view="remote"]').click()
                second.locator('#customizeRemote').click()
                second.locator('#controllerLayout').select_option('stacked')
                second.evaluate('remoteConfigQueue')
                alert = second.locator('#remoteConfigError')
                expect(alert).to_be_visible()
                expect(alert).to_contain_text('Changes visible on this page are not saved')
                expect(second.locator('#controllerLayout')).to_have_value('stacked')
                self.assertEqual(service.request('/api/v1/remote-config')['config']['layout'], 'side')
                second.evaluate('window.scrollTo(0, document.body.scrollHeight)')
                rect = alert.bounding_box()
                self.assertIsNotNone(rect)
                self.assertGreaterEqual(rect['y'], 0)
                self.assertLessEqual(rect['y'] + rect['height'], 844)
                second.once('dialog', lambda dialog: dialog.dismiss())
                second.locator('#remoteConfigReload').click()
                expect(second.locator('#controllerLayout')).to_have_value('stacked')
                expect(alert).to_be_visible()
                browser.close()

    def test_two_browsers_conflict_and_rapid_saves(self):
        with tempfile.TemporaryDirectory(prefix='press-rehearsal-browser-') as tmp:
            service = Service(Path(tmp) / 'data')
            self.addCleanup(service.stop)
            service.start()
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(chromium_sandbox=True)
                first = browser.new_page()
                first.goto(f'http://127.0.0.1:{service.port}/')
                first.evaluate('remoteConfigReady')
                second = browser.new_page()
                second.goto(f'http://127.0.0.1:{service.port}/')
                second.evaluate('remoteConfigReady')
                first.evaluate("() => Promise.all([saveRemoteConfig({layout:'stacked'}),saveRemoteConfig({face_swap:true})])")
                stored = service.request('/api/v1/remote-config')['config']
                self.assertEqual(stored['layout'], 'stacked')
                self.assertTrue(stored['face_swap'])
                second.evaluate("() => saveRemoteConfig({layout:'side'})")
                expect(second.locator('#remoteConfigError')).to_be_visible()
                expect(second.locator('#remoteConfigError')).to_contain_text('changed elsewhere')
                second.evaluate("() => saveRemoteConfig({face_swap:false})")
                self.assertEqual(service.request('/api/v1/remote-config')['config'], stored)
                expect(second.locator('#feedback')).to_contain_text('not being saved')
                second.reload()
                second.evaluate('remoteConfigReady')
                second.evaluate("() => saveRemoteConfig({layout:'side'})")
                self.assertEqual(service.request('/api/v1/remote-config')['config']['layout'], 'side')
                second.route('**/api/v1/remote-config', lambda route: route.abort())
                second.evaluate("() => saveRemoteConfig({layout:'stacked'})")
                expect(second.locator('#remoteConfigError')).to_be_visible()
                expect(second.locator('#remoteConfigError')).to_contain_text('not confirm remote settings were saved')
                second.unroute('**/api/v1/remote-config')
                second.evaluate("() => saveRemoteConfig({layout:'stacked'})")
                self.assertEqual(service.request('/api/v1/remote-config')['config']['layout'], 'side')
                browser.close()
