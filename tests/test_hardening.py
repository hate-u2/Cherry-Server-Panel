import os
import stat
import tempfile
import unittest
from unittest import mock

import panel


class HardeningTests(unittest.TestCase):
    def test_backup_skips_locked_session_lock_and_backup_folder_inside_server(self):
        with tempfile.TemporaryDirectory() as root:
            for path in ("world/region", "backups"):
                os.makedirs(os.path.join(root, path))
            for path in ("world/region/r.0.0.mca", "world/session.lock", "server.properties",
                         "backups/old-backup.zip"):
                with open(os.path.join(root, path), "w", encoding="utf-8") as f:
                    f.write("data")
            with mock.patch.object(panel, "server_dir", return_value=root), \
                 mock.patch.object(panel, "BACKUP_DIR", os.path.join(root, "backups")):
                full = {os.path.relpath(p, root).replace("\\", "/") for p in panel.backup_files(root, "full")}
        self.assertIn("world/region/r.0.0.mca", full)
        self.assertNotIn("world/session.lock", full)
        self.assertNotIn("backups/old-backup.zip", full)

    def test_remove_path_deletes_read_only_files_and_folders(self):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, "plugins", "Old")
            os.makedirs(folder)
            target = os.path.join(folder, "locked.yml")
            with open(target, "w", encoding="utf-8") as f:
                f.write("x")
            os.chmod(target, stat.S_IREAD)
            panel.remove_path(os.path.join(root, "plugins"))
            self.assertFalse(os.path.exists(os.path.join(root, "plugins")))

    def test_backup_list_route_has_a_permission(self):
        self.assertEqual(panel.required_permission("GET", "/api/backups"), "backups")
        self.assertEqual(panel.required_permission("POST", "/api/backups/create"), "backups")


if __name__ == "__main__":
    unittest.main()
