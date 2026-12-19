import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

import panel


class PluginUpdateTests(unittest.TestCase):
    def test_explicit_queue_mode_queues_only_while_server_is_running(self):
        with mock.patch.object(panel.SERVER, "running", return_value=True), \
             mock.patch.object(panel, "load_cfg", return_value={"queue_mode": False}):
            self.assertTrue(panel.should_queue("queue"))
            self.assertFalse(panel.should_queue("now"))
        with mock.patch.object(panel.SERVER, "running", return_value=False), \
             mock.patch.object(panel, "load_cfg", return_value={"queue_mode": True}):
            self.assertTrue(panel.should_queue("queue"))
            self.assertFalse(panel.should_queue(""))

    def test_locked_plugin_falls_back_to_queue_when_queue_mode_is_enabled(self):
        with tempfile.TemporaryDirectory() as root:
            plugins = os.path.join(root, "plugins")
            queue = os.path.join(root, panel.QUEUE_DIR)
            os.makedirs(plugins)
            installed = os.path.join(plugins, "sample.jar")
            incoming = os.path.join(root, "incoming.jar")

            def make_jar(path, version):
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("plugin.yml", f"name: Sample\nversion: {version}\n")

            make_jar(installed, "1.0")
            make_jar(incoming, "2.0")
            with mock.patch.object(panel, "type_dir", return_value=plugins), \
                 mock.patch.object(panel, "queue_root", return_value=queue), \
                 mock.patch.object(panel.SERVER, "running", return_value=False), \
                 mock.patch.object(panel, "load_cfg", return_value={"queue_mode": True}), \
                 mock.patch.object(panel, "reg_load", return_value={"plugin": {}}), \
                 mock.patch.object(panel, "reg_save"), \
                 mock.patch.object(panel, "mr_files", return_value=[]), \
                 mock.patch.object(panel, "swap_jar", side_effect=panel.ApiError("file in use", 409)):
                queued = panel.commit_jar("plugin", incoming, "sample.jar", ["sample.jar"])
                self.assertEqual(len(panel.queue_load()), 1)
                queued_file = panel.queue_load()[0]["file"]
                self.assertTrue(os.path.isfile(os.path.join(queue, queued_file)))
            self.assertTrue(queued)
            self.assertFalse(os.path.exists(incoming))

    def test_explicit_now_does_not_fall_back_to_queue_on_locked_plugin(self):
        with tempfile.TemporaryDirectory() as root:
            plugins = os.path.join(root, "plugins")
            os.makedirs(plugins)
            installed = os.path.join(plugins, "sample.jar")
            incoming = os.path.join(root, "incoming.jar")

            def make_jar(path, version):
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("plugin.yml", f"name: Sample\nversion: {version}\n")

            make_jar(installed, "1.0")
            make_jar(incoming, "2.0")
            with mock.patch.object(panel, "type_dir", return_value=plugins), \
                 mock.patch.object(panel, "queue_root", return_value=os.path.join(root, panel.QUEUE_DIR)), \
                 mock.patch.object(panel.SERVER, "running", return_value=False), \
                 mock.patch.object(panel, "load_cfg", return_value={"queue_mode": True}), \
                 mock.patch.object(panel, "reg_load", return_value={"plugin": {}}), \
                 mock.patch.object(panel, "reg_save"), \
                 mock.patch.object(panel, "mr_files", return_value=[]), \
                 mock.patch.object(panel, "swap_jar", side_effect=panel.ApiError("file in use", 409)):
                with self.assertRaises(panel.ApiError):
                    panel.commit_jar("plugin", incoming, "sample.jar", ["sample.jar"], mode="now")
                self.assertEqual(panel.queue_load(), [])

    def test_swap_records_previous_jar_and_rollback_restores_it(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            plugins = os.path.join(server, "plugins")
            os.makedirs(plugins)
            installed = os.path.join(plugins, "sample.jar")
            with open(installed, "wb") as f:
                f.write(b"version one")
            incoming = os.path.join(root, "incoming.jar")
            with open(incoming, "wb") as f:
                f.write(b"version two")

            registry = {"plugin": {"sample.jar": {"title": "Sample", "version": "1.0"}}}

            def save_registry(value):
                registry.clear()
                registry.update(value)

            with mock.patch.object(panel, "type_dir", return_value=plugins), \
                 mock.patch.object(panel, "queue_root", return_value=os.path.join(server, panel.QUEUE_DIR)), \
                 mock.patch.object(panel, "reg_load", side_effect=lambda: {"plugin": dict(registry["plugin"])}), \
                 mock.patch.object(panel, "reg_save", side_effect=save_registry):
                panel.swap_jar("plugin", incoming, "sample.jar", ["sample.jar"],
                               {"title": "Sample", "version": "2.0"})
                entries = panel.update_history()
                self.assertEqual(entries[0]["old_version"], "1.0")
                self.assertEqual(entries[0]["new_version"], "2.0")
                self.assertEqual(entries[0]["title"], "Sample")

                result = panel.mr_rollback(panel.SERVER, {}, {"id": entries[0]["id"], "mode": ""})

                self.assertFalse(result["queued"])
                with open(installed, "rb") as f:
                    self.assertEqual(f.read(), b"version one")
                self.assertEqual(registry["plugin"]["sample.jar"]["version"], "1.0")
                self.assertEqual(panel.update_history()[0]["old_version"], "2.0")

    def test_server_process_lock_releases_for_later_start(self):
        with tempfile.TemporaryDirectory() as root:
            first = panel.acquire_server_lock(root)
            panel.release_server_lock(first)
            second = panel.acquire_server_lock(root)
            panel.release_server_lock(second)

    def test_server_process_lock_blocks_a_second_process(self):
        with tempfile.TemporaryDirectory() as root:
            handle = panel.acquire_server_lock(root)
            code = (
                "import panel,sys\n"
                "try:\n"
                " panel.acquire_server_lock(sys.argv[1])\n"
                " print('unexpectedly acquired')\n"
                "except panel.ApiError:\n"
                " print('blocked')\n"
            )
            try:
                result = subprocess.run([sys.executable, "-c", code, root], cwd=panel.BASE,
                                        capture_output=True, text=True, timeout=15)
            finally:
                panel.release_server_lock(handle)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("blocked", result.stdout)

    def test_automatic_check_respects_exclusions(self):
        settings = {"plugin_update_loader": "paper", "plugin_update_exclusions": ["skip-id"],
                    "plugin_auto_queue": False}
        results = {"items": [
            {"file": "keep.jar", "project_id": "keep-id", "title": "Keep", "update": True},
            {"file": "skip.jar", "project_id": "skip-id", "title": "Skip", "update": True},
        ]}
        panel._AUTO_UPDATE_LOCK.acquire()
        try:
            with mock.patch.object(panel, "load_cfg", return_value=dict(panel.DEFAULTS)), \
                 mock.patch.object(panel, "save_cfg"), \
                 mock.patch.object(panel, "mr_update_items", return_value=results), \
                 mock.patch.object(panel, "queue_load", return_value=[]), \
                 mock.patch.object(panel, "detect_version", return_value="1.21"):
                message = panel.auto_plugin_check({}, settings)
        finally:
            self.assertFalse(panel._AUTO_UPDATE_LOCK.locked())
        self.assertIn("1 update available", message)

    def test_plugin_changelog_template_includes_versions_and_timestamp(self):
        cfg = dict(panel.DEFAULTS)
        cfg["discord_plugin_update_template"] = "{plugin}: {old_version} to {new_version} at {timestamp}"
        with mock.patch.object(panel, "load_cfg", return_value=cfg), \
             mock.patch.object(panel, "notify") as notify:
            panel.notify_plugin_change(False, "Sample", "1.0", "2.0")
        event, text = notify.call_args.args
        self.assertEqual(event, "plugin_update")
        self.assertIn("Sample: 1.0 to 2.0 at ", text)

    def test_plugin_changelog_uses_its_configured_bot_channel(self):
        cfg = dict(panel.DEFAULTS, discord_token="t" * 40, discord_channel="123456789012345",
                   discord_changelog_channel="987654321098765")
        with mock.patch.object(panel, "load_cfg", return_value=cfg), \
             mock.patch("urllib.request.urlopen") as urlopen:
            panel.discord_send("Plugin updated", "plugin_update")
        request = urlopen.call_args.args[0]
        self.assertIn("/channels/987654321098765/messages", request.full_url)

    def test_started_bot_takes_precedence_over_saved_changelog_webhook(self):
        cfg = dict(panel.DEFAULTS, discord_token="t" * 40,
                   discord_channel="123456789012345",
                   discord_changelog_channel="987654321098765",
                   discord_changelog_webhook="https://discord.com/api/webhooks/111111/old-webhook")
        with mock.patch.object(panel, "load_cfg", return_value=cfg), \
             mock.patch.dict(panel.discord_integration._discord_bot, {"status": "online"}), \
             mock.patch("urllib.request.urlopen") as urlopen:
            panel.discord_send("Plugin updated", "plugin_update")
        request = urlopen.call_args.args[0]
        self.assertIn("/channels/987654321098765/messages", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bot " + cfg["discord_token"])

    def test_existing_discord_settings_enable_new_plugin_events_by_default(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "panel_config.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"discord_events":["start","stop"]}')
            with mock.patch.object(panel, "CFG_PATH", path):
                cfg = panel.load_cfg()
        self.assertIn("plugin_install", cfg["discord_events"])
        self.assertIn("plugin_update", cfg["discord_events"])

    def test_auto_queue_passes_queue_mode_for_available_updates(self):
        settings = {"plugin_update_loader": "paper", "plugin_update_exclusions": [],
                    "plugin_auto_queue": True}
        results = {"items": [{"file": "sample.jar", "project_id": "sample-id",
                              "title": "Sample", "version_id": "new-version", "update": True}]}
        panel._AUTO_UPDATE_LOCK.acquire()
        try:
            with mock.patch.object(panel, "load_cfg", return_value=dict(panel.DEFAULTS)), \
                 mock.patch.object(panel, "save_cfg"), \
                 mock.patch.object(panel, "mr_update_items", return_value=results), \
                 mock.patch.object(panel, "queue_load", return_value=[]), \
                 mock.patch.object(panel, "detect_version", return_value="1.21"), \
                 mock.patch.object(panel, "http_json", return_value={"id": "new-version"}), \
                 mock.patch.object(panel, "mr_install_version", return_value=("sample.jar", True)) as install:
                message = panel.auto_plugin_check({}, settings)
        finally:
            self.assertFalse(panel._AUTO_UPDATE_LOCK.locked())
        self.assertIn("processed 1 automatic update", message)
        self.assertEqual(install.call_args.kwargs["mode"], "queue")

    def test_uploaded_plugin_versions_are_announced(self):
        with tempfile.TemporaryDirectory() as root:
            plugins = os.path.join(root, "plugins")
            queue = os.path.join(root, panel.QUEUE_DIR)
            os.makedirs(plugins)
            registry = {"plugin": {}}

            def save_registry(value):
                registry.clear()
                registry.update(value)

            def make_jar(path, version):
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("plugin.yml", f"name: Sample\nversion: {version}\n")

            with mock.patch.object(panel, "type_dir", return_value=plugins), \
                 mock.patch.object(panel, "queue_root", return_value=queue), \
                 mock.patch.object(panel, "reg_load", side_effect=lambda: {"plugin": dict(registry["plugin"])}), \
                 mock.patch.object(panel, "reg_save", side_effect=save_registry), \
                 mock.patch.object(panel, "notify_plugin_change") as notify:
                first = os.path.join(root, "first.jar")
                make_jar(first, "1.0")
                panel.commit_jar("plugin", first, "sample.jar")
                self.assertEqual(notify.call_args.args, (True, "Sample", "", "1.0"))

                second = os.path.join(root, "second.jar")
                make_jar(second, "2.0")
                panel.commit_jar("plugin", second, "sample.jar")
                self.assertEqual(notify.call_args.args, (False, "Sample", "1.0", "2.0"))


if __name__ == "__main__":
    unittest.main()
