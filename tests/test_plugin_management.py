import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

import panel


class PluginManagementTests(unittest.TestCase):
    def test_categories_and_collections_are_persisted(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(panel, "queue_root", return_value=root):
                panel.mr_plugin_management(None, {}, {"action": "category", "key": "plugin-id", "category": "Admin"})
                panel.mr_plugin_management(None, {}, {"action": "ignore-update", "key": "plugin-id", "ignored": True})
                panel.mr_plugin_management(None, {}, {"action": "collection-create", "name": "Essentials"})
                panel.mr_plugin_management(None, {}, {"action": "collection-add", "collection": "Essentials",
                                                       "names": ["plugin-id"]})
                state = panel.mr_plugin_management_get(None, {}, {})
        self.assertEqual(state["categories"]["plugin-id"], "Admin")
        self.assertIn("plugin-id", state["ignored_updates"])
        self.assertEqual(state["collections"]["Essentials"], ["plugin-id"])

    def test_plugin_config_is_validated_backed_up_and_restorable(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            plugins = os.path.join(server, "plugins")
            plugin_folder = os.path.join(plugins, "TestPlugin")
            os.makedirs(plugin_folder)
            path = os.path.join(plugin_folder, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"enabled": True}, f)
            body = {"name": "TestPlugin", "file": "config.json", "content": '{"enabled": false}'}
            with mock.patch.object(panel, "type_dir", return_value=plugins), \
                 mock.patch.object(panel, "queue_root", return_value=os.path.join(server, panel.QUEUE_DIR)):
                with self.assertRaises(panel.ApiError):
                    panel.mr_plugin_config_write(None, {}, {**body, "content": "{ invalid json"})
                panel.mr_plugin_config_write(None, {}, body)
                history = panel.mr_plugin_config_history(None, {"name": "TestPlugin", "file": "config.json"}, {})
                self.assertEqual(len(history["items"]), 1)
                panel.mr_plugin_config_restore(None, {}, {"name": "TestPlugin", "file": "config.json",
                                                           "id": history["items"][0]["id"]})
                updated_history = panel.mr_plugin_config_history(None, {"name": "TestPlugin", "file": "config.json"}, {})
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"enabled": True})
            self.assertEqual(len(updated_history["items"]), 2)

    def test_yaml_configuration_validation_rejects_malformed_documents(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "config.yml")
            panel.validate_plugin_config(path, "settings:\n  enabled: true\n")
            with self.assertRaises(panel.ApiError):
                panel.validate_plugin_config(path, "settings: [unterminated\n")

    def test_plugin_config_paths_cannot_escape_the_plugin_directory(self):
        with tempfile.TemporaryDirectory() as root:
            plugins = os.path.join(root, "plugins")
            os.makedirs(os.path.join(plugins, "TestPlugin"))
            with mock.patch.object(panel, "type_dir", return_value=plugins):
                with self.assertRaises(panel.ApiError):
                    panel.plugin_config_path("TestPlugin", "..\\outside.json")

    def test_plugin_update_backup_contains_jar_and_config_folder(self):
        with tempfile.TemporaryDirectory() as root:
            plugins = os.path.join(root, "plugins")
            config_dir = os.path.join(plugins, "TestPlugin")
            os.makedirs(config_dir)
            jar = os.path.join(plugins, "TestPlugin.jar")
            config = os.path.join(config_dir, "config.yml")
            for path, content in ((jar, b"jar-data"), (config, b"value: true\n")):
                with open(path, "wb") as f:
                    f.write(content)
            with mock.patch.object(panel, "type_dir", return_value=plugins), \
                 mock.patch.object(panel, "queue_root", return_value=os.path.join(root, "queue")), \
                 mock.patch.object(panel, "server_dir", return_value=root), \
                 mock.patch.object(panel, "load_cfg", return_value={"plugin_backup_before_update": True}):
                backup = panel.backup_plugin_before_update(jar, "TestPlugin.jar", "TestPlugin")
            with zipfile.ZipFile(backup) as archive:
                self.assertEqual(set(archive.namelist()), {
                    "plugins/TestPlugin.jar",
                    "plugins/TestPlugin/config.yml",
                })

    def test_plugin_details_reports_missing_required_dependencies(self):
        plugin = {"name": "Main.jar", "title": "Main", "version": "1.0", "project_id": "main-id",
                  "dependencies": [{"dependency_type": "required", "project_id": "required-id"}],
                  "game_versions": ["1.21"], "loaders": ["paper"]}
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(panel, "mr_files", return_value=[plugin]), \
                 mock.patch.object(panel, "reg_load", return_value={"plugin": {"Main.jar": {"project_id": "main-id"}}}), \
                 mock.patch.object(panel, "http_json", side_effect=[{"team": "", "description": "Description"},
                                                                     [{"version_number": "1.0", "game_versions": ["1.21"], "loaders": ["paper"]}]]), \
                 mock.patch.object(panel.SERVER, "mc_version", "1.21"), \
                 mock.patch.object(panel, "server_dir", return_value=root), \
                 mock.patch.object(panel, "type_dir", return_value=root):
                details = panel.mr_plugin_details(None, {"name": "Main.jar"}, {})
        self.assertEqual(details["missing_dependencies"], [{"project_id": "required-id", "version_id": None}])
        self.assertTrue(details["compatible"])

    def test_update_check_marks_ignored_projects(self):
        current = {"hash": {"project_id": "plugin-id", "id": "old-version", "version_number": "1.0",
                            "date_published": "2025-01-01T00:00:00Z"}}
        latest = {"hash": {"project_id": "plugin-id", "id": "new-version", "version_number": "2.0",
                           "date_published": "2025-02-01T00:00:00Z"}}
        with tempfile.TemporaryDirectory() as root:
            jar = os.path.join(root, "Plugin.jar")
            with open(jar, "wb") as f:
                f.write(b"jar")
            with mock.patch.object(panel, "type_dir", return_value=root), \
                 mock.patch.object(panel, "mr_files", return_value=[{"name": "Plugin.jar", "enabled": True}]), \
                 mock.patch.object(panel, "sha512_file", return_value="hash"), \
                 mock.patch.object(panel, "plugin_state_load", return_value={"ignored_updates": ["plugin-id"]}), \
                 mock.patch.object(panel, "http_json", side_effect=[current, latest, [{"id": "plugin-id", "title": "Plugin"}]]):
                result = panel.mr_update_items("plugin", "paper", "1.21")
        self.assertTrue(result["items"][0]["update"])
        self.assertTrue(result["items"][0]["ignored"])


if __name__ == "__main__":
    unittest.main()
