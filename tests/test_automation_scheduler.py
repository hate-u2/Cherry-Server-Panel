import datetime
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import panel


class AutomationSchedulerTests(unittest.TestCase):
    def test_auto_plugin_lock_is_released_when_state_save_or_job_start_fails(self):
        settings = dict(panel.DEFAULTS)
        for failing_call in ("save_cfg", "run_job"):
            with self.subTest(failing_call=failing_call):
                self.assertFalse(panel._AUTO_UPDATE_LOCK.locked())
                patches = [
                    mock.patch.object(panel, "load_cfg", return_value=dict(panel.DEFAULTS)),
                    mock.patch.object(panel, "save_cfg"),
                    mock.patch.object(panel, "run_job"),
                ]
                with patches[0], patches[1] as save_cfg, patches[2] as run_job:
                    if failing_call == "save_cfg":
                        save_cfg.side_effect = OSError("state file is read-only")
                    else:
                        run_job.side_effect = panel.ApiError("job state could not be saved", 500)
                    with self.assertRaises((OSError, panel.ApiError)):
                        panel.launch_auto_plugin_check(settings)
                self.assertFalse(panel._AUTO_UPDATE_LOCK.locked())

    def test_auto_plugin_lock_remains_owned_by_a_successfully_started_job(self):
        settings = dict(panel.DEFAULTS)
        with mock.patch.object(panel, "load_cfg", return_value=dict(panel.DEFAULTS)), \
             mock.patch.object(panel, "save_cfg"), \
             mock.patch.object(panel, "run_job"):
            self.assertTrue(panel.launch_auto_plugin_check(settings))
        self.assertTrue(panel._AUTO_UPDATE_LOCK.locked())
        panel._AUTO_UPDATE_LOCK.release()

    def test_due_task_runs_and_persists_execution_history(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "tasks.json")
            now = int(datetime.datetime.now().replace(second=0, microsecond=0).timestamp())
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"tasks": [{
                    "id": "a" * 12, "name": "Hourly notice", "type": "command",
                    "command": "say Hello", "enabled": True, "interval_minutes": 60,
                    "retry_count": 0, "retries": 0, "retry_delay": 5,
                    "next_run": now - 1, "rule": "always",
                }], "history": []}, f)

            def synchronous_job(title, fn, on_finish=None):
                job = {"title": title, "state": "running", "started": now, "progress": 0}
                try:
                    job["message"] = fn(job)
                    job["state"] = "done"
                except Exception as error:
                    job["message"], job["state"] = str(error), "error"
                if on_finish:
                    on_finish(job)
                return job

            with mock.patch.object(panel, "TASKS_PATH", path), \
                 mock.patch.object(panel, "run_job", side_effect=synchronous_job), \
                 mock.patch.object(panel.SERVER, "running", return_value=True), \
                 mock.patch.object(panel.SERVER, "send") as send:
                panel.run_scheduled_tasks(datetime.datetime.fromtimestamp(now))

            send.assert_called_once_with("say Hello")
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["history"][-1]["status"], "completed")
            self.assertGreater(data["tasks"][0]["next_run"], now)

    def test_failure_schedules_retry_and_records_failure_state(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "tasks.json")
            now = int(datetime.datetime.now().replace(second=0, microsecond=0).timestamp())
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"tasks": [{
                    "id": "b" * 12, "name": "Restart", "type": "restart",
                    "enabled": True, "interval_minutes": 60, "retry_count": 0,
                    "retries": 2, "retry_delay": 5, "next_run": now - 1,
                    "rule": "always",
                }], "history": []}, f)

            def synchronous_job(title, fn, on_finish=None):
                job = {"title": title, "state": "running", "started": now, "progress": 0}
                try:
                    job["message"] = fn(job)
                    job["state"] = "done"
                except Exception as error:
                    job["message"], job["state"] = str(error), "error"
                if on_finish:
                    on_finish(job)
                return job

            with mock.patch.object(panel, "TASKS_PATH", path), \
                 mock.patch.object(panel, "run_job", side_effect=synchronous_job), \
                 mock.patch.object(panel.SERVER, "running", return_value=False):
                panel.run_scheduled_tasks(datetime.datetime.fromtimestamp(now))

            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["tasks"][0]["retry_count"], 1)
            self.assertGreater(data["tasks"][0]["next_run"], now)
            self.assertEqual(data["history"][-1]["status"], "retrying")

    def test_task_waits_until_overnight_maintenance_window(self):
        task = {"window_start": "23:00", "window_end": "01:00"}
        now = datetime.datetime(2025, 1, 1, 12, 0)
        self.assertEqual(panel.task_next_window(task, now), datetime.datetime(2025, 1, 1, 23, 0))
        self.assertIsNone(panel.task_next_window(task, datetime.datetime(2025, 1, 2, 0, 30)))

    def test_task_api_saves_recurring_command_and_job_remains_json_serializable(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "tasks.json")
            with mock.patch.object(panel, "TASKS_PATH", path), \
                 mock.patch.object(panel, "PANEL_JOBS_PATH", os.path.join(root, "jobs.json")):
                result = panel.tasks_post(None, {}, {
                    "action": "save", "name": "Hourly notice", "type": "command",
                    "command": "/say Hello", "interval_minutes": 60,
                    "enabled": True, "rule": "always",
                })
                with open(path, encoding="utf-8") as f:
                    stored = json.load(f)
                done = threading.Event()
                job = panel.run_job("serialization check", lambda _: "Done", lambda _: done.set())
                json.dumps(job)
                self.assertTrue(done.wait(2))
                deadline = time.time() + 2
                while time.time() < deadline:
                    try:
                        with open(os.path.join(root, "jobs.json"), encoding="utf-8") as f:
                            if json.load(f)[-1]["state"] == "done":
                                break
                    except (FileNotFoundError, IndexError):
                        pass
                    time.sleep(0.01)
                else:
                    self.fail("Background job completion was not persisted")

            self.assertTrue(result["ok"])
            self.assertEqual(stored["tasks"][0]["command"], "say Hello")


if __name__ == "__main__":
    unittest.main()
