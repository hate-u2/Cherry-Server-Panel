import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

import panel


class BackupManagementTests(unittest.TestCase):
    def test_backup_types_select_worlds_and_configuration_files(self):
        with tempfile.TemporaryDirectory() as root:
            for path in ("custom/region", "custom/advancements", "custom_nether/region", "custom_the_end/region",
                         "plugins/Test", "logs", "update-queue"):
                os.makedirs(os.path.join(root, path))
            for path in ("custom/region/r.0.0.mca", "custom_nether/region/r.0.0.mca",
                         "custom_the_end/region/r.0.0.mca", "plugins/Test/config.yml",
                         "plugins/Test/data.json", "server.properties", "plugins/Test/plugin.jar",
                         "eula.txt",
                         "custom/advancements/player.json", "logs/latest.log",
                         "update-queue/task.json"):
                with open(os.path.join(root, path), "w", encoding="utf-8") as f:
                    f.write("data")
            with mock.patch.object(panel, "server_dir", return_value=root), \
                 mock.patch.object(panel, "read_props", return_value=[("level-name", "custom")]):
                worlds = {os.path.relpath(path, root).replace("\\", "/")
                          for path in panel.backup_files(root, "world")}
                configs = {os.path.relpath(path, root).replace("\\", "/")
                           for path in panel.backup_files(root, "config")}
                full = {os.path.relpath(path, root).replace("\\", "/")
                        for path in panel.backup_files(root, "full")}

        self.assertIn("custom_nether/region/r.0.0.mca", worlds)
        self.assertNotIn("server.properties", worlds)
        self.assertIn("server.properties", configs)
        self.assertIn("eula.txt", configs)
        self.assertIn("plugins/Test/config.yml", configs)
        self.assertNotIn("custom/advancements/player.json", configs)
        self.assertIn("plugins/Test/plugin.jar", full)
        self.assertNotIn("logs/latest.log", full)
        self.assertNotIn("update-queue/task.json", full)

    def test_backup_creation_verifies_archive_and_records_type_and_size(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            backups = os.path.join(root, "backups")
            os.makedirs(server)
            with open(os.path.join(server, "server.properties"), "w", encoding="utf-8") as f:
                f.write("motd=test")
            cfg = dict(panel.DEFAULTS, backup_keep=2)
            with mock.patch.object(panel, "server_dir", return_value=server), \
                 mock.patch.object(panel, "BACKUP_DIR", backups), \
                 mock.patch.object(panel, "load_cfg", return_value=cfg), \
                 mock.patch.object(panel.SERVER, "running", return_value=False), \
                 mock.patch.object(panel, "notify"):
                message = panel.make_backup("manual", backup_type="config")
                items = panel.list_backups()

            self.assertIn("verified", message)
            self.assertEqual(items[0]["type"], "config")
            self.assertEqual(panel.verify_backup(os.path.join(backups, items[0]["name"])),
                             "Backup verified")
            with zipfile.ZipFile(os.path.join(backups, items[0]["name"])) as archive:
                self.assertIsNone(archive.testzip())
                metadata = json.loads(archive.comment)
            self.assertEqual(metadata["type"], "config")
            self.assertTrue(metadata["verified"])

    def test_backup_permission_error_identifies_the_inaccessible_server_file(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            backups = os.path.join(root, "backups")
            os.makedirs(server)
            source = os.path.join(server, "server.properties")
            with open(source, "w", encoding="utf-8") as f:
                f.write("motd=test")
            cfg = dict(panel.DEFAULTS)
            with mock.patch.object(panel, "server_dir", return_value=server), \
                 mock.patch.object(panel, "BACKUP_DIR", backups), \
                 mock.patch.object(panel, "load_cfg", return_value=cfg), \
                 mock.patch.object(panel.SERVER, "running", return_value=False), \
                 mock.patch.object(panel.zipfile.ZipFile, "write",
                                   side_effect=PermissionError(13, "Permission denied", source)), \
                 mock.patch.object(panel, "notify") as notify:
                with self.assertRaises(panel.ApiError) as error:
                    panel.make_backup("manual", backup_type="config")

        self.assertIn(source, str(error.exception))
        self.assertIn("Could not read server file", str(error.exception))
        self.assertIn(source, notify.call_args.args[1])

    def test_backup_archive_permission_error_identifies_destination(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            backups = os.path.join(root, "backups")
            os.makedirs(server)
            source = os.path.join(server, "server.properties")
            with open(source, "w", encoding="utf-8") as f:
                f.write("motd=test")
            cfg = dict(panel.DEFAULTS)
            with mock.patch.object(panel, "server_dir", return_value=server), \
                 mock.patch.object(panel, "BACKUP_DIR", backups), \
                 mock.patch.object(panel, "load_cfg", return_value=cfg), \
                 mock.patch.object(panel.SERVER, "running", return_value=False), \
                 mock.patch.object(panel.zipfile.ZipFile, "write",
                                   side_effect=PermissionError(13, "Permission denied")), \
                 mock.patch.object(panel, "notify"):
                with self.assertRaises(panel.ApiError) as error:
                    panel.make_backup("manual", backup_type="config")

        self.assertIn(source, str(error.exception))
        self.assertIn("backup archive", str(error.exception))
        self.assertIn(backups, str(error.exception))

    def test_backup_file_walker_reports_unreadable_directory(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            blocked = os.path.join(server, "plugins")
            os.makedirs(blocked)
            error = PermissionError(13, "Permission denied", blocked)
            with mock.patch.object(panel.os, "walk", side_effect=lambda *args, **kwargs: kwargs["onerror"](error)):
                with self.assertRaises(panel.ApiError) as raised:
                    panel.backup_files(server, "full")

        self.assertIn(blocked, str(raised.exception))
        self.assertIn("Could not access server folder", str(raised.exception))

    def test_backup_verification_detects_corrupt_file_data(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "corrupt.zip")
            with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
                archive.writestr("data.txt", "payload")
            with zipfile.ZipFile(path) as archive:
                info = archive.getinfo("data.txt")
            offset = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
            with open(path, "r+b") as f:
                f.seek(offset)
                value = f.read(1)
                f.seek(offset)
                f.write(bytes([value[0] ^ 0xFF]))

            with self.assertRaises(panel.ApiError):
                panel.verify_backup(path)

    def test_retention_removes_old_automatic_backups_but_keeps_manual_backups(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            backups = os.path.join(root, "backups")
            os.makedirs(server)
            os.makedirs(backups)
            with open(os.path.join(server, "data.txt"), "w", encoding="utf-8") as f:
                f.write("data")
            old_auto = os.path.join(backups, "backup-20250101-000000-auto-full-aaaaaa.zip")
            old_manual = os.path.join(backups, "backup-20250101-000000-manual-full-bbbbbb.zip")
            for path in (old_auto, old_manual):
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("data.txt", "old")
                os.utime(path, (1_700_000_000, 1_700_000_000))
            cfg = dict(panel.DEFAULTS, backup_keep=1)
            with mock.patch.object(panel, "server_dir", return_value=server), \
                 mock.patch.object(panel, "BACKUP_DIR", backups), \
                 mock.patch.object(panel, "load_cfg", return_value=cfg), \
                 mock.patch.object(panel.SERVER, "running", return_value=False), \
                 mock.patch.object(panel, "notify"):
                panel.make_backup("auto")
                names = {item["name"] for item in panel.list_backups()}

            self.assertIn(os.path.basename(old_manual), names)
            self.assertNotIn(os.path.basename(old_auto), names)
            self.assertEqual(len([name for name in names if "-auto-full-" in name]), 1)

    def test_retention_includes_backups_created_by_scheduled_tasks(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            backups = os.path.join(root, "backups")
            os.makedirs(server)
            os.makedirs(backups)
            with open(os.path.join(server, "data.txt"), "w", encoding="utf-8") as f:
                f.write("data")
            old_task = os.path.join(backups, "backup-20250101-000000-task-full-aaaaaa.zip")
            with zipfile.ZipFile(old_task, "w") as archive:
                archive.writestr("data.txt", "old")
            os.utime(old_task, (1_700_000_000, 1_700_000_000))
            cfg = dict(panel.DEFAULTS, backup_keep=1)
            with mock.patch.object(panel, "server_dir", return_value=server), \
                 mock.patch.object(panel, "BACKUP_DIR", backups), \
                 mock.patch.object(panel, "load_cfg", return_value=cfg), \
                 mock.patch.object(panel.SERVER, "running", return_value=False), \
                 mock.patch.object(panel, "notify"):
                panel.make_backup("task")
                names = {item["name"] for item in panel.list_backups()}

            self.assertNotIn(os.path.basename(old_task), names)
            self.assertEqual(len([name for name in names if "-task-full-" in name]), 1)

    def test_full_restore_preview_and_restore_remove_unbacked_files(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            backups = os.path.join(root, "backups")
            os.makedirs(server)
            os.makedirs(backups)
            with open(os.path.join(server, "keep.txt"), "w", encoding="utf-8") as f:
                f.write("old")
            with open(os.path.join(server, "remove.txt"), "w", encoding="utf-8") as f:
                f.write("remove me")
            backup = os.path.join(backups, "snapshot.zip")
            with zipfile.ZipFile(backup, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("keep.txt", "restored")
                archive.comment = json.dumps({"type": "full", "verified": True}).encode()

            with mock.patch.object(panel, "server_dir", return_value=server):
                preview = panel.backup_preview(backup)
                panel.restore_backup(backup)

            self.assertEqual((preview["new"], preview["replace"], preview["remove"]), (0, 1, 1))
            with open(os.path.join(server, "keep.txt"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "restored")
            self.assertFalse(os.path.exists(os.path.join(server, "remove.txt")))

    def test_individual_restore_rejects_paths_outside_the_server(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            os.makedirs(server)
            backup = os.path.join(root, "snapshot.zip")
            with zipfile.ZipFile(backup, "w") as archive:
                archive.writestr("../outside.txt", "unsafe")
            with mock.patch.object(panel, "server_dir", return_value=server):
                with self.assertRaises(panel.ApiError):
                    panel.backup_index(backup)

    def test_partial_restore_preserves_unrelated_server_files(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            os.makedirs(server)
            for name in ("world.dat", "keep.txt"):
                with open(os.path.join(server, name), "w", encoding="utf-8") as f:
                    f.write("old")
            backup = os.path.join(root, "world.zip")
            with zipfile.ZipFile(backup, "w") as archive:
                archive.writestr("world.dat", "restored")
                archive.comment = json.dumps({"type": "world"}).encode()

            with mock.patch.object(panel, "server_dir", return_value=server):
                panel.restore_backup(backup)

            with open(os.path.join(server, "world.dat"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "restored")
            self.assertTrue(os.path.isfile(os.path.join(server, "keep.txt")))

    def test_individual_restore_replaces_only_the_requested_file(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            os.makedirs(server)
            target = os.path.join(server, "config.yml")
            with open(target, "w", encoding="utf-8") as f:
                f.write("old")
            backup = os.path.join(root, "snapshot.zip")
            with zipfile.ZipFile(backup, "w") as archive:
                archive.writestr("config.yml", "new")
                archive.writestr("other.yml", "untouched")
                archive.comment = json.dumps({"type": "config"}).encode()

            with mock.patch.object(panel, "server_dir", return_value=server):
                panel.restore_backup_file(backup, "config.yml")

            with open(target, encoding="utf-8") as f:
                self.assertEqual(f.read(), "new")
            self.assertFalse(os.path.exists(os.path.join(server, "other.yml")))

    def test_running_server_only_pauses_saving_for_the_final_copy(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            backups = os.path.join(root, "backups")
            os.makedirs(os.path.join(server, "world"))
            with open(os.path.join(server, "world", "level.dat"), "wb") as f:
                f.write(b"data")
            events = []
            real_write = zipfile.ZipFile.write

            def write(archive, *args, **kwargs):
                events.append(("zip", panel.SNAPSHOT_READY.is_set()))
                return real_write(archive, *args, **kwargs)

            with mock.patch.object(panel, "server_dir", return_value=server), \
                 mock.patch.object(panel, "BACKUP_DIR", backups), \
                 mock.patch.object(panel, "load_cfg", return_value=dict(panel.DEFAULTS)), \
                 mock.patch.object(panel.SERVER, "running", return_value=True), \
                 mock.patch.object(panel.SERVER, "send", side_effect=lambda c, echo=True: events.append(c)), \
                 mock.patch.object(panel.SERVER, "lines_since", return_value=[(1, "Saved the game")]), \
                 mock.patch.object(panel.zipfile.ZipFile, "write", write), \
                 mock.patch.object(panel, "notify"):
                panel.make_backup("manual")
                name = panel.list_backups()[0]["name"]

            self.assertEqual(events, ["save-off", "save-all flush", "save-on", ("zip", True)])
            with zipfile.ZipFile(os.path.join(backups, name)) as archive:
                self.assertEqual(archive.read("world/level.dat"), b"data")

    def test_tracker_records_automatic_backup_results(self):
        with tempfile.TemporaryDirectory() as root:
            server = os.path.join(root, "server")
            backups = os.path.join(root, "backups")
            os.makedirs(server)
            with open(os.path.join(server, "server.properties"), "w", encoding="utf-8") as f:
                f.write("motd=test")
            cfg = dict(panel.DEFAULTS, backup_enabled=True)
            with mock.patch.object(panel, "server_dir", return_value=server), \
                 mock.patch.object(panel, "BACKUP_DIR", backups), \
                 mock.patch.object(panel, "load_cfg", return_value=cfg), \
                 mock.patch.object(panel.SERVER, "running", return_value=False), \
                 mock.patch.object(panel, "notify"):
                panel.make_backup("auto")
                done = panel.backup_status()
                with mock.patch.object(panel.zipfile.ZipFile, "write", side_effect=OSError("disk")):
                    with self.assertRaises(panel.ApiError):
                        panel.make_backup("auto")
                failed = panel.backup_status()

        self.assertEqual(done["last_automatic"]["state"], "success")
        self.assertIsNotNone(done["next_automatic"])
        self.assertEqual(failed["last_automatic"]["state"], "failed")
        self.assertFalse(panel.BACKUP_LOCK.locked())

    def test_backup_settings_validate_type_and_compression_level(self):
        cfg = dict(panel.DEFAULTS)
        with mock.patch.object(panel, "load_cfg", return_value=cfg), \
             mock.patch.object(panel, "save_cfg"), \
             mock.patch.object(panel.SERVER, "running", return_value=False):
            result = panel.r_settings_save(None, {}, {
                "backup_type": "world", "backup_compression": False,
                "backup_compression_level": 0,
            })
            self.assertEqual(result["backup_type"], "world")
            self.assertFalse(result["backup_compression"])
            self.assertEqual(result["backup_compression_level"], 0)
            with self.assertRaises(panel.ApiError):
                panel.r_settings_save(None, {}, {"backup_compression_level": 10})


if __name__ == "__main__":
    unittest.main()
