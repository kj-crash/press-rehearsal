"""Exercise real macro job polling with disposable storage and simulated network results."""
import json
import tempfile
import threading
import unittest
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import keyboard_service as service
from test_macro_editor_browser import sync_playwright

if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class PollBadgeTest(unittest.TestCase):
    def test_job_badge_updates_without_browser_reprobe(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(patch.multiple(service, DATA=root, MACROS=root/'macros',
                                               RECOVERY=root/'recovery', JOBS={}))
            stack.enter_context(patch.object(service.prkey, 'token', return_value=''))
            stack.enter_context(patch.object(service.setup_ui, 'read', return_value={'device_type': 'tv'}))
            stack.enter_context(patch.object(service, '_MacroDeviceChannel'))
            probe = stack.enter_context(patch.object(service, '_custom_health_check'))
            server = stack.enter_context(ThreadingHTTPServer(('127.0.0.1', 0), service.Handler))
            thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            step = {'action': 'poll_check', 'check_id': 'media', 'check_ip': '192.168.1.7',
                    'check_port': '8096', 'wait': 0, 'timeout': 4, 'poll_interval': 1}
            service._write_macro_with_options('test', [step], {})
            calls = []

            def api(route):
                path = route.request.url.split('/api/v1/')[-1].split('?')[0]
                if path.startswith(('macros', 'jobs/')):
                    return route.continue_()
                calls.append(path)
                route.fulfill(json={'health/check': {'status': 'reachable'},
                                    'setup': {'device_type': 'tv'}, 'devices': {'devices': []},
                                    'settings/reliability': {'keys': []}, 'macro-history': {'runs': []}
                                    }.get(path, {}))

            playwright = stack.enter_context(sync_playwright())
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            stack.callback(browser.close)
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            page.route('**/api/v1/**', api)
            page.add_init_script("""localStorage.setItem('prkey-custom-checks-v1', JSON.stringify([
                {id:'media', name:'Media', ip:'192.168.1.7', port:'8096', show:true},
                {id:'other', name:'Other', ip:'192.168.1.8', port:'', show:true}
            ]))""")
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            badge = page.locator('.custom-check-badge').first
            other = page.locator('.custom-check-badge').last
            expect(other).to_have_attribute('data-state', 'good')
            probe.side_effect = [{'status': 'unreachable'}, {'status': 'reachable'}]
            page.evaluate("runMacroDirect('test')")
            expect(badge).to_have_attribute('data-state', 'bad')
            self.assertTrue(page.evaluate("activeJob !== null"))
            page.wait_for_function("activeJob === null")
            expect(badge).to_have_attribute('data-state', 'good')
            self.assertEqual(probe.call_count, 2)

            probe.side_effect = None
            probe.return_value = {'status': 'unreachable'}
            service._write_macro_with_options('test', [dict(step, timeout=1)], {})
            page.evaluate("runMacroDirect('test')")
            page.wait_for_function("activeJob === null")
            expect(badge).to_have_attribute('data-state', 'bad')
            expect(other).to_have_attribute('data-state', 'good')
            self.assertEqual(calls.count('health/check'), 2)  # Initial page load only.
            job = list(service.JOBS.values())[-1]
            self.assertEqual(job['state'], 'failed')
            self.assertNotIn('poll_results', service._job_summary(job))
            self.assertNotIn('192.168.1.7', json.dumps(service._read_macro_history(root/'macro-history.json')))

            page.evaluate("""() => {
                const result={ip:'192.168.1.7', port:8096, status:'reachable',
                              checked_at:new Date(Date.now()+10000).toISOString()};
                customChecks[0].port='9000';
                applyPollResults({media:result});
            }""")
            expect(badge).to_have_attribute('data-state', 'bad')
            page.evaluate("""() => {
                customChecks[0].port='8096';
                applyPollResults({media:{ip:'192.168.1.7',port:8096,status:'reachable',
                                          checked_at:'2000-01-01T00:00:00Z'}});
            }""")
            expect(badge).to_have_attribute('data-state', 'bad')

    def test_manual_probe_preserves_newest_sample_and_never_returns_cached_success_on_error(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page()
            page.set_content('<div id="customHealthBadges"></div>')
            page.evaluate("""() => {
                window.$=id=>document.getElementById(id);
                window.renderActiveDeviceState=window.show=()=>{};
                window.checkTime=()=>'';
                window.privateIPv4=()=>true;
            }""")
            page.add_script_tag(path=str(Path(service.__file__).parent/'web/scripts/custom-checks.js'))
            result = page.evaluate("""async () => {
                const target={ip:'192.168.1.7',port:null};
                customChecks.push({...target,id:'media', name:'Media', port:'',show:true});
                let finish;
                window.call=()=>new Promise(resolve=>{finish=resolve});
                const pending=runCustomCheck('media',true,true);
                const second=runCustomCheck('media',true,true);
                const now=Date.now();
                const sample=(status,offset)=>({...target,status,checked_at:new Date(now+offset).toISOString()});
                applyPollResults({media:sample('unreachable',0)});
                applyPollResults({media:sample('reachable',-1000)});
                finish(sample('reachable',-500));
                const fresh=await Promise.all([pending,second]);
                const invalidated=runCustomCheck('media',true,true);
                invalidateCustomChecks();
                finish(sample('reachable',100));
                if(await invalidated) throw Error('Invalidated check returned a result');
                const renamed=runCustomCheck('media',true,true);
                customChecks[0].name='';
                finish(sample('reachable',200));
                if(await renamed) throw Error('Invalid check returned a result');
                customChecks[0].name='Media';
                window.call=async()=>{throw Error('connection lost')};
                const failed=await runCustomCheck('media',true,true);
                return [fresh.map(s=>s.status),failed??null,customCheckResults.get('media').status];
            }""")
            self.assertEqual(result, [['unreachable', 'unreachable'], None, 'unknown'])
            browser.close()


class PollJobSafetyTest(unittest.TestCase):
    def test_cancelled_queue_never_starts_custom_or_legacy_action(self):
        for step in ({'key':'up','wait':0,'count':1}, {'action':'wake_ps5','wait':0}):
            with self.subTest(step=step), ExitStack() as stack:
                stack.enter_context(patch.multiple(service, JOBS={}, CUSTOM_STOPS={}, LOCK=threading.Lock()))
                stack.enter_context(patch.object(service, '_steps', return_value=[step]))
                stack.enter_context(patch.object(service.setup_ui, 'read', return_value={}))
                thread = stack.enter_context(patch.object(service.threading, 'Thread'))
                prepare = stack.enter_context(patch.object(service, '_prepare_macro_target'))
                reply = stack.enter_context(patch.object(service, '_json'))
                history = stack.enter_context(patch.object(service, '_record_macro_result'))
                job = service._run_macro_job('test', {}, options={'wake': False})
                handler = Mock()
                handler._body.return_value = {}
                service.Handler._post(handler, f'/api/v1/jobs/{job}/cancel')
                self.assertEqual(reply.call_args.args[1], 200)
                thread.call_args.kwargs['target']()
                prepare.assert_not_called()
                history.assert_not_called()
                self.assertEqual(service.JOBS[job]['state'], 'cancelled')
                self.assertNotIn(job, service.CUSTOM_STOPS)
                self.assertFalse(service.LOCK.locked())

    def test_halt_during_successful_poll_prevents_next_wake(self):
        stop = threading.Event()
        def probe(_):
            stop.set()
            return {'status': 'reachable'}
        steps = [{'action':'poll_check','wait':0,'check_id':'media','check_ip':'192.168.1.7'},
                 {'action':'wake_ps5','wait':0}]
        with patch.object(service, '_custom_health_check', side_effect=probe), \
             patch.object(service.setup_ui, 'wake') as wake:
            service._play_held_steps(Mock(), steps, stop, config={}, job={})
            wake.assert_not_called()

    def test_nested_branch_guard_rechecks_after_prior_successful_poll(self):
        endpoint = {'check_id':'media','check_ip':'192.168.1.7','wait':0}
        steps = [dict(endpoint,action='poll_check'),
                 dict(endpoint,action='choose_check',if_reachable='branch')]
        options = {'guard_check':'media','guard_state':'reachable','guard_ip':endpoint['check_ip']}
        job = {}
        with patch.object(service, '_custom_health_check', side_effect=[
                {'status':'reachable'}, {'status':'reachable'}, {'status':'unreachable'}]) as probe, \
             patch.object(service, '_steps', return_value=[{'action':'wake_ps5','wait':0}]), \
             patch.object(service, '_macro_options', return_value=options), \
             patch.object(service.setup_ui, 'wake') as wake:
            with self.assertRaises(service.SafetyCheckBlocked):
                service._play_held_steps(Mock(), steps, threading.Event(), config={}, job=job)
            self.assertEqual(probe.call_count, 3)
            wake.assert_not_called()
