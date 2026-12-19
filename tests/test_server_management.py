import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

import panel


class ServerManagementTests(unittest.TestCase):
    def test_reads_tps_and_median_tick_time_from_server_output(self):
        server = panel.Server()

        server._read_performance(
            "[Server thread/INFO]: TPS from last 1m, 5m, 15m: 19.8, 20.0, 20.0")
        server._read_performance(
            "[Server thread/INFO]: Tick durations (min/med/95%ile/max ms): 1.0/2.5/4.0/8.0")

        self.assertEqual(server.tps, [19.8, 20.0, 20.0])
        self.assertEqual(server.mspt, 2.5)

    def test_metrics_are_saved_atomically_as_per_server_history(self):
        with tempfile.TemporaryDirectory() as root:
            server = panel.Server()
            server.state = "online"
            server.stats = {"cpu": 12.5, "ram": 1024, "heap_used": 512,
                            "net_in": 4.0, "net_out": 2.0}
            server.tps = [20.0, 19.9, 19.8]
            server.mspt = 2.5
            with mock.patch.object(panel.server_lifecycle, "server_dir", return_value=root), \
                 mock.patch.object(server, "running", return_value=True), \
                 mock.patch.object(panel.time, "time", return_value=1_700_000_000):
                server.record_metrics()

            path = os.path.join(root, "update-queue", "server-metrics.json")
            with open(path, encoding="utf-8") as f:
                history = json.load(f)
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["tps"], [20.0, 19.9, 19.8])
            self.assertEqual(history[0]["heap"], 512)
            self.assertFalse(os.path.exists(path + ".tmp"))

    def test_crash_report_archives_latest_log(self):
        with tempfile.TemporaryDirectory() as root:
            logs = os.path.join(root, "logs")
            os.makedirs(logs)
            latest = os.path.join(logs, "latest.log")
            with open(latest, "w", encoding="utf-8") as f:
                f.write("server crashed")
            server = panel.Server()
            with mock.patch.object(panel.server_lifecycle, "server_dir", return_value=root):
                server.collect_crash_report()

            reports = [name for name in os.listdir(os.path.join(root, "crash-reports"))
                       if name.endswith(".zip")]
            self.assertEqual(len(reports), 1)
            with zipfile.ZipFile(os.path.join(root, "crash-reports", reports[0])) as archive:
                self.assertEqual(archive.read("logs/latest.log"), b"server crashed")

    def test_startup_profiles_are_saved_and_maintenance_is_announced(self):
        cfg = dict(panel.DEFAULTS)
        profile = {"name": "Low memory", "java_path": "java", "jar": "server.jar",
                   "xms": "1G", "xmx": "2G", "jvm_args": "", "server_args": "nogui"}
        with mock.patch.object(panel, "load_cfg", return_value=cfg), \
             mock.patch.object(panel, "save_cfg"), \
             mock.patch.object(panel.SERVER, "running", return_value=True), \
             mock.patch.object(panel.SERVER, "send") as send:
            result = panel.r_settings_save(None, {}, {
                "startup_profiles": [profile],
                "maintenance_mode": True,
                "maintenance_message": "Updates are in progress",
            })

        self.assertEqual(result["startup_profiles"], [profile])
        send.assert_called_once_with("say [Maintenance] Updates are in progress")

    def test_startup_profile_validation_rejects_duplicate_names(self):
        cfg = dict(panel.DEFAULTS)
        profile = {"name": "Default", "java_path": "java", "jar": "server.jar",
                   "xms": "1G", "xmx": "2G", "jvm_args": "", "server_args": "nogui"}
        with mock.patch.object(panel, "load_cfg", return_value=cfg), \
             mock.patch.object(panel, "save_cfg"):
            with self.assertRaises(panel.ApiError):
                panel.r_settings_save(None, {}, {"startup_profiles": [profile, dict(profile)]})


if __name__ == "__main__":
    unittest.main()
