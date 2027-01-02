import io
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import ha_bridge
import keyboard_service as service


class MacroHistoryTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory)
        self.path = self.root / "macro-history.json"
        self.enterContext(patch.object(service, "DATA", self.root))
        self.enterContext(patch.object(service, "JOBS", {}))
        self.publish = self.enterContext(patch.object(ha_bridge, "set_macro_result"))

    def result(self, job_id):
        deadline = time.monotonic() + 3
        while service.JOBS[job_id]["state"] in ("queued", "running"):
            self.assertLess(time.monotonic(), deadline, "mock macro did not finish")
            time.sleep(.01)
        return service.JOBS[job_id]

    def test_results_persist_and_exclude_actions_and_errors(self):
        channel = Mock()
        job_id = "run-1"
        with patch.object(service.macros, "keyboard") as keyboard, \
             patch.object(service, "_play_held_steps") as play, \
             patch.object(service, "_event"):
            keyboard.return_value.__enter__.return_value = channel
            steps = [{"action": "text", "text": "private-example", "wait": 0}]
            service._start_custom_job(job_id, "sample", {"console": "mock"}, steps, options={"wake": False})
            self.assertEqual(self.result(job_id)["state"], "done")

            play.side_effect = ValueError("private-example")
            service._start_custom_job("run-2", "sample", {"console": "mock"}, steps, options={"wake": False})
            failure = self.result("run-2")
            self.assertEqual(failure["state"], "failed")
            self.assertNotIn("private-example", json.dumps(failure))

            play.side_effect = lambda channel, steps, stop, *args, **kwargs: stop.set()
            service._start_custom_job("run-3", "sample", {"console": "mock"}, steps, options={"wake": False})
            self.assertEqual(self.result("run-3")["state"], "stopped")

        expected = [{"macro": "sample", "outcome": outcome} for outcome in ("stopped", "failed", "completed")]
        saved = json.loads(self.path.read_text())
        self.assertEqual([{key: row[key] for key in ("macro", "outcome")} for row in saved], expected)
        self.assertTrue(all(isinstance(row.get("started_at"), str) and isinstance(row.get("duration_ms"), int)
                            for row in saved))
        self.assertEqual([{key: row[key] for key in ("macro", "outcome")} for row in service._read_macro_history(self.path)], expected)
        self.assertEqual([call.args for call in self.publish.call_args_list],
                         [("sample", row["outcome"]) for row in reversed(expected)])

    def test_legacy_failure_stays_failed_and_transport_does_not_log_keys(self):
        config = {"console": "mock", "delay": 0}
        steps = [{"key": "up", "wait": 0, "count": 1}]
        channel = Mock()
        channel.sendall.side_effect = OSError("private transport error")
        output = io.StringIO()
        with patch.object(service, "_steps", return_value=steps), \
             patch.object(service.setup_ui, "read", return_value=config), \
             patch.object(service.macros, "supported", return_value=True), \
             patch.object(service.macros, "recovery_socket", return_value=self.root / "missing.sock"), \
             patch.object(service.macros, "keyboard") as keyboard, \
             patch.object(service, "_event"), redirect_stdout(output):
            keyboard.return_value.__enter__.return_value = channel
            job_id = service._run_macro_job("legacy", config, options={})
            self.assertEqual(self.result(job_id)["state"], "failed")
        channel.sendall.assert_called_once()
        self.assertEqual(output.getvalue(), "")
        record, = service._read_macro_history(self.path)
        self.assertIsInstance(record.pop('started_at'), str)
        self.assertGreaterEqual(record.pop('duration_ms'), 0)
        self.assertEqual(record, {"macro": "legacy", "outcome": "failed"})

    def test_history_is_bounded_and_concurrent_writes_do_not_drop_runs(self):
        self.path.write_text("invalid")
        with ThreadPoolExecutor(max_workers=8) as workers:
            list(workers.map(lambda i: service._record_macro_result(f"sample-{i}", "done"), range(51)))
        records = service._read_macro_history(self.path)
        self.assertEqual(len(records), 50)
        self.assertEqual(len({row["macro"] for row in records}), 50)
        self.assertEqual(self.publish.call_count, 51)

    def test_halt_stops_mocked_macro_and_wake_handoff_is_not_a_result(self):
        entered = threading.Event()

        def wait_for_halt(channel, steps, stop, *args, **kwargs):
            entered.set()
            stop.wait(3)

        with patch.object(service.macros, "keyboard"), \
             patch.object(service, "_play_held_steps", side_effect=wait_for_halt), \
             patch.object(service, "_steps", return_value=[]), \
             patch.object(service.macros, "wake", return_value={"running": True}):
            service._start_custom_job("halt", "sample", {"console": "mock"}, [], options={"wake": False})
            self.assertTrue(entered.wait(3))
            with service.CUSTOM_JOB_LOCK:
                service.CUSTOM_STOPS["halt"].set()
            self.assertEqual(self.result("halt")["state"], "stopped")
        self.publish.assert_called_once_with("sample", "stopped")
