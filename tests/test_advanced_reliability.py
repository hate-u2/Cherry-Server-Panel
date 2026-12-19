import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

import panel


class AdvancedReliabilityTests(unittest.TestCase):
    def test_atomic_json_write_keeps_previous_file_when_replace_fails(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "state.json")
            panel.atomic_write_json(path, {"state": "old"})
            with mock.patch.object(panel.os, "replace", side_effect=OSError("blocked")):
                with self.assertRaises(OSError):
                    panel.atomic_write_json(path, {"state": "new"})

            with open(path, encoding="utf-8") as stream:
                self.assertEqual(json.load(stream), {"state": "old"})
            self.assertEqual(os.listdir(root), ["state.json"])

    def test_persistent_running_jobs_are_recovered_as_errors(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "jobs.json")
            with open(path, "w", encoding="utf-8") as stream:
                json.dump([
                    {"id": 6, "title": "Finished task", "state": "done"},
                    {"id": 7, "title": "Interrupted task", "state": "running"},
                ], stream)
            jobs = {}
            with mock.patch.object(panel, "PANEL_JOBS_PATH", path), \
                 mock.patch.object(panel, "JOBS", jobs), \
                 mock.patch.object(panel, "_job_n", 0):
                panel.recover_panel_jobs()

            self.assertEqual(jobs[7]["state"], "error")
            self.assertTrue(jobs[7]["recovered"])
            with open(path, encoding="utf-8") as stream:
                persisted = json.load(stream)
            self.assertEqual(persisted[-1]["state"], "error")

    def test_profile_creation_uses_an_isolated_server_folder(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = dict(panel.DEFAULTS)
            request = type("Request", (), {"role": "owner"})()
            with mock.patch.object(panel, "BASE", root), \
                 mock.patch.object(panel, "SERVER_PROFILES_PATH", os.path.join(root, "profiles.json")), \
                 mock.patch.object(panel, "load_cfg", return_value=cfg):
                result = panel.server_profiles_post(request, {}, {"action": "create", "name": "Creative"})
                profiles = panel.server_profiles_load()

            created = next(item for item in profiles["profiles"] if item["id"] == result["id"])
            self.assertTrue(created["config"]["server_dir"].startswith(root))
            self.assertTrue(os.path.isdir(created["config"]["server_dir"]))
            self.assertNotEqual(created["config"]["server_dir"], cfg["server_dir"])

    def test_non_default_profile_scopes_registries_backups_and_tasks(self):
        with tempfile.TemporaryDirectory() as root:
            server_dir = os.path.join(root, "server-two")
            with mock.patch.object(panel, "load_cfg", return_value=dict(panel.DEFAULTS, server_dir=server_dir)), \
                 mock.patch.object(panel, "REG_PATH", panel.REG_PATH), \
                 mock.patch.object(panel, "BACKUP_DIR", panel.BACKUP_DIR), \
                 mock.patch.object(panel, "TASKS_PATH", panel.TASKS_PATH):
                panel.configure_server_profile_storage("a" * 12)
                self.assertEqual(panel.REG_PATH, os.path.join(server_dir, panel.QUEUE_DIR, "installed.json"))
                self.assertEqual(panel.BACKUP_DIR, os.path.join(server_dir, "backups"))
                self.assertEqual(panel.TASKS_PATH, os.path.join(server_dir, panel.QUEUE_DIR, "panel_tasks.json"))

    def test_api_tokens_are_hashed_and_bearer_auth_recovers_scopes(self):
        config = dict(panel.DEFAULTS, api_tokens=[])
        request = type("Request", (), {"role": "owner", "api_authenticated": False})()
        with mock.patch.object(panel, "load_cfg", return_value=config), mock.patch.object(panel, "save_cfg"):
            result = panel.api_tokens_post(request, {}, {
                "name": "monitor", "permissions": ["overview", "plugins"],
            })

        stored = config["api_tokens"][0]
        self.assertEqual(stored["hash"], hashlib.sha256(result["token"].encode("ascii")).hexdigest())
        self.assertNotEqual(stored["hash"], result["token"])
        bearer = type("Request", (), {
            "headers": {"Authorization": f"Bearer {result['token']}"},
            "api_authenticated": False, "api_permissions": set(),
        })()
        with mock.patch.object(panel, "load_cfg", return_value=config):
            self.assertEqual(panel.Handler._user(bearer), ("owner", "api"))
        self.assertEqual(bearer.api_permissions, {"overview", "plugins"})

    def test_invalid_api_token_state_is_reported_instead_of_silently_discarded(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "config.json")
            with open(path, "w", encoding="utf-8") as stream:
                json.dump({"api_tokens": [{
                    "id": "a" * 12, "name": "bad", "hash": "b" * 64,
                    "permissions": ["overview"], "created": "not-a-time",
                }]}, stream)
            with mock.patch.object(panel, "CFG_PATH", path):
                with self.assertRaises(panel.ApiError):
                    panel.load_cfg()

    def test_public_status_exposes_counts_not_player_names_or_private_settings(self):
        cfg = dict(panel.DEFAULTS, public_status_enabled=True, public_status_title="Public",
                   api_tokens=[{"hash": "private-token-hash"}])
        info = {
            "state": "online", "players": ["Alice"], "max_players": "20",
            "mc_version": "1.21", "uptime": 300, "maintenance_mode": True,
            "maintenance_message": "Private maintenance text",
        }
        with mock.patch.object(panel, "load_cfg", return_value=cfg), \
             mock.patch.object(panel.SERVER, "info", return_value=info), \
             mock.patch.object(panel, "build_cmd", return_value=["java"]), \
             mock.patch.object(panel, "server_dir", return_value="server"):
            result = panel.public_server_status(None, {}, {})
            settings = panel.public_cfg()

        self.assertEqual(result["players_online"], 1)
        self.assertEqual(result["name"], "Public")
        self.assertNotIn("players", result)
        self.assertNotIn("maintenance_message", result)
        self.assertNotIn("api_tokens", settings)

    def test_public_status_short_url_serves_the_status_page(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "status.html"), "w", encoding="utf-8") as stream:
                stream.write("public page")

            class Request:
                def _send(self, status, body, content_type):
                    self.result = (status, body, content_type)

            request = Request()
            with mock.patch.object(panel, "STATIC", root):
                panel.Handler._static(request, "/status")

            self.assertEqual(request.result[0], 200)
            self.assertEqual(request.result[1], b"public page")

    def test_failed_startup_restores_previous_plugin_jar(self):
        with tempfile.TemporaryDirectory() as root:
            queue = os.path.join(root, "update-queue")
            plugin_dir = os.path.join(root, "plugins")
            os.makedirs(plugin_dir)
            history_id = "c" * 12
            previous_rel = os.path.join("history", history_id, "previous", "sample.jar")
            previous_path = os.path.join(queue, previous_rel)
            os.makedirs(os.path.dirname(previous_path), exist_ok=True)
            installed = os.path.join(plugin_dir, "sample.jar")
            history_entry = {
                "id": history_id, "type": "plugin", "name": "sample.jar",
                "title": "Sample", "installed_name": "sample.jar", "ident": "sample",
                "project_id": "sample-project", "previous": [{
                    "name": "sample.jar", "path": previous_rel, "version": "1.0",
                    "metadata": {"title": "Sample", "version": "1.0", "project_id": "sample-project"},
                }],
            }

            def make_jar(path, version):
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("plugin.yml", f"name: Sample\nversion: {version}\n")

            make_jar(installed, "2.0")
            make_jar(previous_path, "1.0")
            os.makedirs(queue, exist_ok=True)
            with open(os.path.join(queue, "history.json"), "w", encoding="utf-8") as stream:
                json.dump([history_entry], stream)
            with open(os.path.join(queue, "startup-transaction.json"), "w", encoding="utf-8") as stream:
                json.dump({"ids": [history_id]}, stream)
            registry_path = os.path.join(root, "installed.json")
            with open(registry_path, "w", encoding="utf-8") as stream:
                json.dump({"plugin": {"sample.jar": {
                    "title": "Sample", "version": "2.0", "project_id": "sample-project",
                }}}, stream)

            with mock.patch.object(panel, "queue_root", return_value=queue), \
                 mock.patch.object(panel, "type_dir", return_value=plugin_dir), \
                 mock.patch.object(panel, "REG_PATH", registry_path), \
                 mock.patch.object(panel, "load_cfg", return_value=dict(panel.DEFAULTS)), \
                 mock.patch.object(panel, "backup_plugin_before_update"), \
                 mock.patch.object(panel, "mr_files", return_value=[]), \
                 mock.patch.object(panel, "notify_plugin_change"), \
                 mock.patch.object(panel, "plugin_history_add"):
                panel.recover_startup_updates()

            self.assertEqual(panel.plugin_jar_details(installed)[1], "1.0")
            self.assertFalse(os.path.exists(os.path.join(queue, "startup-transaction.json")))

    def test_incident_timeline_persists_and_correlates_repeated_crashes(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(panel, "queue_root", return_value=root), \
                 mock.patch.object(panel.time, "time", side_effect=[1000, 1001, 1200]):
                panel.record_incident("startup_failure", "Server failed", {
                    "error_signature": "java.lang.OutOfMemoryError",
                })
                panel.record_incident("server_crash", "Server exited", {
                    "error_signature": "java.lang.OutOfMemoryError",
                })
                panel.record_incident("server_crash", "Later exit", {
                    "error_signature": "unknown",
                })
                correlation = panel.correlate_server_crashes(window_seconds=600, now=1001)
                incidents = panel.incident_timeline_load()

            self.assertEqual(len(incidents), 3)
            self.assertEqual(correlation["count"], 2)
            self.assertEqual(correlation["same_signature_count"], 2)
            self.assertTrue(correlation["repeated"])
            self.assertEqual(correlation["error_signature"], "java.lang.OutOfMemoryError")

    def test_prometheus_metrics_use_the_scoped_overview_permission(self):
        info = {
            "state": "online", "players": ["private-name"], "uptime": 120,
            "plugin_update_available": 2, "queued": 1, "backup_running": False,
            "cpu": 12.5, "ram": 128, "heap_used": 64, "tps": [19.9, 20, 20],
            "mspt": 3.2, "disk_free": 512,
        }
        with mock.patch.object(panel.SERVER, "info", return_value=info), \
                 mock.patch.object(panel, "correlate_server_crashes", return_value={"count": 0}):
            response = panel.r_prometheus_metrics(None, {}, {})
            request = object.__new__(panel.Handler)
            request.path = "/api/metrics/prometheus"
            request.headers = {"Host": "localhost"}
            request._send = mock.Mock()
            with mock.patch.object(panel.Handler, "_user", return_value=("owner", "owner")):
                panel.Handler._dispatch(request, "GET")

        self.assertEqual(response.content_type, "text/plain; version=0.0.4; charset=utf-8")
        self.assertIn("cherry_server_up 1", response.body.decode("utf-8"))
        self.assertIn("cherry_server_tps 19.9", response.body.decode("utf-8"))
        self.assertNotIn("private-name", response.body.decode("utf-8"))
        self.assertEqual(request._send.call_args.args[0], 200)
        self.assertEqual(request._send.call_args.args[2], response.content_type)
        self.assertNotIn("/api/metrics/prometheus", panel.OPEN)
        self.assertEqual(panel.required_permission("GET", "/api/metrics/prometheus"), "overview")


if __name__ == "__main__":
    unittest.main()
