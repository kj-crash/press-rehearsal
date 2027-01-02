"""Macro submission and status races with all device requests intercepted."""
import unittest

import test_macro_confirmation_browser as gestures

if gestures.sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(gestures.sync_playwright, 'Playwright is not installed')
class MacroJobBrowserTest(unittest.TestCase):
    def setUp(self):
        fixture = gestures.MacroConfirmationTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        playwright = gestures.sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = playwright.chromium.launch(args=['--no-sandbox'])
        self.addCleanup(browser.close)
        self.page = page = browser.new_page(viewport={'width':390, 'height':844}, has_touch=True, is_mobile=True)
        self.replies = {}
        self.calls = []

        def api(route):
            path = route.request.url.split('/api/v1/')[-1].split('?')[0]
            self.calls.append(path)
            if path in self.replies:
                self.replies[path](route)
            else:
                fixture.api(route)

        page.route('**/api/v1/**', api)
        page.add_init_script("""localStorage.setItem('prkey-remote-shortcuts-v1',JSON.stringify({
            macro_buttons:[{macro:'demo',icon:'bolt'},{macro:'other',icon:'power'}]}))""")
        page.goto(fixture.url)
        self.buttons = page.locator('#remoteMacroRow button')
        expect(self.buttons.first).to_be_enabled()
        self.feedback = page.locator('#feedback')
        self.state = page.locator('#runState')

    def launch(self, index=0):
        self.buttons.nth(index).tap()
        self.page.locator('#confirmButton').tap()

    def test_slow_submission_and_running_job_keep_the_original_tracking(self):
        launches, polls = [], []
        self.replies['macros/demo/run'] = launches.append
        self.replies['jobs/1'] = polls.append
        self.launch()
        self.launch(1)
        expect(self.feedback).to_contain_text('already in progress')
        self.assertEqual(len(launches), 1)
        launches.pop().fulfill(json={'job_id':'1'})
        expect(self.state).to_have_text('Running demo')
        self.launch(1)
        expect(self.feedback).to_contain_text('already in progress')
        self.assertNotIn('macros/other/run', self.calls)
        polls.pop().fulfill(json={'state':'failed', 'result':{'message':'Input interrupted.'}})
        expect(self.feedback).to_have_text('Input interrupted.')
        expect(self.state).to_have_text('')
        del self.replies['jobs/1']
        self.launch(1)
        expect(self.feedback).to_have_text('Macro finished.')
        self.assertEqual(self.calls.count('macros/other/run'), 1)

    def test_missing_and_unknown_job_are_never_reported_as_success(self):
        for response in (dict(status=404, json={'error':'unknown job'}), dict(json={'state':'lost'})):
            with self.subTest(response=response):
                self.replies['jobs/1'] = lambda route: route.fulfill(**response)
                count = self.calls.count('jobs/1')
                with self.page.expect_response('**/api/v1/jobs/1'):
                    self.launch()
                expect(self.feedback).to_contain_text('outcome unknown')
                expect(self.state).to_have_text('')
                self.assertEqual(self.calls.count('jobs/1'), count+1)
                self.assertTrue(self.page.evaluate('activeJob===null'))

    def test_transient_failure_recovers_and_persistent_failure_releases_tracking(self):
        def respond(route):
            if self.calls.count('jobs/1')==2:
                route.fulfill(json={'state':'done'})
            else:
                route.fulfill(status=503, json={'error':'unavailable'})

        self.replies['jobs/1'] = respond
        self.launch()
        expect(self.feedback).to_contain_text('Retrying')
        expect(self.feedback).to_have_text('Macro finished.')
        self.launch()
        expect(self.feedback).to_contain_text('outcome unknown', timeout=7000)
        expect(self.state).to_have_text('')
        self.assertEqual(self.calls.count('jobs/1'), 5)
        self.assertEqual(self.calls.count('macros/demo/run'), 2)

    def test_completion_does_not_overwrite_pair_draft(self):
        pending = []
        expect(self.page.locator('#setupIp')).to_have_value('192.168.1.5')
        self.replies['setup'] = pending.append
        self.launch()
        expect(self.feedback).to_have_text('Macro finished.')
        self.page.locator('[data-view="pair"]').tap()
        self.page.locator('#setupIp').fill('192.168.1.220')
        with self.page.expect_response('**/api/v1/devices'):
            pending.pop().fulfill(json={'console':'AA:BB:CC:DD:EE:FF', 'ip':'192.168.1.5'})
        expect(self.page.locator('#setupIp')).to_have_value('192.168.1.220')

    def test_long_run_status_leaves_halt_on_first_row(self):
        self.page.evaluate("""() => {
            $('henStatusBadge').hidden=false;
            $('runState').textContent='Running '+'W'.repeat(64);
            for(let i=0;i<10;i++){
                const badge=document.createElement('button');
                badge.className='health-badge';
                badge.textContent='Check '+i;
                $('customHealthBadges').append(badge);
            }
        }""")
        for width in (360,390,768,1024,1440):
            with self.subTest(width=width):
                self.page.set_viewport_size({'width':width,'height':844})
                halt = self.page.locator('#stopMacro').bounding_box()
                ps = self.page.locator('#consoleStatus').bounding_box()
                bar = self.page.locator('.remote-health').bounding_box()
                self.assertAlmostEqual(halt['y'], ps['y'], delta=1)
                self.assertEqual(halt['height'], ps['height'])
                self.assertAlmostEqual(halt['x']+halt['width'], bar['x']+bar['width'], delta=1)
                self.assertTrue(self.state.evaluate('el=>el.scrollWidth<=el.clientWidth'))
                self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth<=innerWidth'))

    def test_custom_badges_fill_space_before_halt_then_wrap_below_it(self):
        page = self.page
        page.evaluate("""() => {
            $('henStatusBadge').hidden=false;
            for (const name of ['TV','Receiver','Media server','Lights', ...Array(60).fill('F')]){
                const badge=document.createElement('button');
                badge.className='health-badge custom-check-badge';
                badge.textContent=name;
                $('customHealthBadges').append(badge);
            }
        }""")
        for width in (360,390,768,1024,1440):
            with self.subTest(width=width):
                page.set_viewport_size({'width':width,'height':844})
                bar,halt,*badges = page.evaluate("""() => [
                    document.querySelector('.remote-health'),$('stopMacro'),$('connection'),
                    $('consoleStatus'),$('henStatusBadge'),...$('customHealthBadges').children
                ].map(el=>el.getBoundingClientRect().toJSON())""")
                self.assertAlmostEqual(halt['right'],bar['right'],delta=1)
                self.assertAlmostEqual(halt['top'],bar['top'],delta=1)
                self.assertEqual(badges[3]['top'],halt['top'])
                self.assertGreater(badges[-1]['top'],halt['top'])
                for previous,badge in zip(badges,badges[1:]):
                    limit = halt['left'] if previous['top']==halt['top'] else bar['right']
                    if badge['top']==previous['top']:
                        self.assertAlmostEqual(badge['left']-previous['right'],6,delta=1)
                        self.assertLessEqual(badge['right'],limit)
                    else:
                        self.assertGreater(previous['right']+6+badge['width']+6,limit-1)
                        self.assertAlmostEqual(badge['left'],bar['left'],delta=1)
                        self.assertAlmostEqual(badge['top']-previous['bottom'],6,delta=1)
                self.assertTrue(any(b['right']>halt['left'] for b in badges[4:]))
