import os
import tempfile
import unittest
import zipfile
from unittest import mock

import panel


class FileManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.temp.name, "server")
        self.queue = os.path.join(self.root, panel.QUEUE_DIR)
        os.makedirs(self.root)
        self.server_patch = mock.patch.object(panel, "server_dir", return_value=self.root)
        self.queue_patch = mock.patch.object(panel, "queue_root", return_value=self.queue)
        self.server_patch.start()
        self.queue_patch.start()

    def tearDown(self):
        self.queue_patch.stop()
        self.server_patch.stop()
        self.temp.cleanup()

    def test_text_saves_are_validated_snapshotted_and_comparable(self):
        path = os.path.join(self.root, "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"enabled": true}')

        opened = panel.f_read(None, {"path": "settings.json"}, {})
        self.assertIsInstance(opened["mtime"], str)
        result = panel.f_write(None, {}, {
            "path": "settings.json", "content": '{"enabled": false}',
            "encoding": opened["encoding"], "crlf": opened["crlf"], "mtime": opened["mtime"],
        })

        comparison = panel.f_compare(None, {"path": "settings.json", "id": result["history_id"]}, {})
        self.assertEqual(comparison["before"], '{"enabled": true}')
        self.assertEqual(comparison["current"], '{"enabled": false}')
        self.assertNotEqual(opened["mtime"], result["mtime"])

    def test_stale_editor_cannot_overwrite_external_changes(self):
        path = os.path.join(self.root, "notes.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("first")
        opened = panel.f_read(None, {"path": "notes.txt"}, {})
        with open(path, "w", encoding="utf-8") as f:
            f.write("external")
        stat = os.stat(path)
        os.utime(path, ns=(stat.st_atime_ns, int(opened["mtime"]) + 1_000_000_000))

        with self.assertRaises(panel.ApiError) as error:
            panel.f_write(None, {}, {"path": "notes.txt", "content": "stale", "mtime": opened["mtime"]})
        self.assertEqual(error.exception.code, 409)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "external")

    def test_search_returns_nested_relative_paths_and_respects_root(self):
        os.makedirs(os.path.join(self.root, "plugins"))
        with open(os.path.join(self.root, "plugins", "Example.jar"), "wb") as f:
            f.write(b"jar")
        with open(os.path.join(self.root, ".cherry-server.lock"), "wb") as f:
            f.write(b"")

        result = panel.f_search(None, {"q": "example", "path": ""}, {})
        self.assertEqual([item["path"] for item in result["items"]], ["plugins/Example.jar"])
        self.assertFalse(result["more"])

    def test_zip_extraction_reports_conflicts_before_replacing(self):
        archive_path = os.path.join(self.root, "bundle.zip")
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("config/settings.json", '{"new": true}')
        target = os.path.join(self.root, "config")
        os.makedirs(target)
        with open(os.path.join(target, "settings.json"), "w", encoding="utf-8") as f:
            f.write('{"old": true}')

        result = panel.f_unzip(None, {}, {"path": "bundle.zip"})
        self.assertTrue(result["confirm_overwrite"])
        self.assertEqual(result["conflicts"], ["config/settings.json"])

        with mock.patch.object(panel, "run_job") as run_job:
            confirmed = panel.f_unzip(None, {}, {"path": "bundle.zip", "overwrite": True})
        self.assertTrue(confirmed["ok"])
        run_job.assert_called_once()

    def test_invalid_configuration_is_rejected(self):
        with self.assertRaises(panel.ApiError):
            panel.f_validate(None, {}, {"path": "settings.json", "content": "{ invalid"})
        with self.assertRaises(panel.ApiError):
            panel.f_validate(None, {}, {"path": "server.properties", "content": "bad\x00value"})


if __name__ == "__main__":
    unittest.main()
