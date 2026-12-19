import json
import os
import tempfile
import time
import unittest
from unittest import mock

import panel


class PlayerManagementTests(unittest.TestCase):
    def test_join_leave_and_uuid_rename_preserve_profile_and_playtime(self):
        with tempfile.TemporaryDirectory() as root:
            uuid_value = "12345678-1234-1234-1234-123456789abc"
            with mock.patch.object(panel, "server_dir", return_value=root):
                panel.record_player_join("FirstName", uuid_value, now=1000)
                panel.record_player_leave("FirstName", now=4600)
                panel.record_player_join("NewName", uuid_value, now=5000)
                with open(os.path.join(root, panel.PLAYER_STATE_NAME), encoding="utf-8") as f:
                    data = json.load(f)

            self.assertEqual(len(data["profiles"]), 1)
            profile = data["profiles"][uuid_value]
            self.assertEqual(profile["name"], "NewName")
            self.assertEqual(profile["username_history"], ["FirstName", "NewName"])
            self.assertEqual(profile["playtime_seconds"], 3600)
            self.assertEqual(profile["first_join"], 1000)

    def test_expired_temporary_ban_is_pardoned_and_recorded_once(self):
        with tempfile.TemporaryDirectory() as root:
            state_path = os.path.join(root, panel.PLAYER_STATE_NAME)
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump({"profiles": {}, "punishments": [{
                    "id": "p1", "player": "PlayerOne", "type": "tempban",
                    "status": "active", "expires": 1000,
                }]}, f)

            with mock.patch.object(panel, "server_dir", return_value=root), \
                 mock.patch.object(panel.SERVER, "running", return_value=True), \
                 mock.patch.object(panel.SERVER, "send") as send:
                panel.expire_player_punishments(now=1001)
                panel.expire_player_punishments(now=1002)

            send.assert_called_once_with("pardon PlayerOne")
            with open(state_path, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["punishments"][0]["status"], "expired")

    def test_player_search_includes_cached_uuid_and_filters_online(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "usercache.json"), "w", encoding="utf-8") as f:
                json.dump([{"name": "PlayerOne", "uuid": "uuid-123"}], f)
            handler = type("Handler", (), {})()
            with mock.patch.object(panel, "server_dir", return_value=root), \
                 mock.patch.object(panel.SERVER, "players", {"PlayerOne"}):
                result = panel.players_get(handler, {"search": "uuid-123", "filter": "online"}, {})

            self.assertEqual(len(result["profiles"]), 1)
            self.assertEqual(result["profiles"][0]["uuid"], "uuid-123")

    def test_temporary_ban_and_bulk_whitelist_are_recorded_and_sent(self):
        with tempfile.TemporaryDirectory() as root:
            handler = type("Handler", (), {"role": "moderator"})()
            with mock.patch.object(panel, "server_dir", return_value=root), \
                 mock.patch.object(panel.SERVER, "send") as send:
                result = panel.players_post(handler, {}, {
                    "action": "tempban", "name": "PlayerOne",
                    "duration_minutes": 10, "reason": "Repeated griefing",
                })
                bulk = panel.players_post(handler, {}, {
                    "action": "bulk_whitelist", "mode": "allow", "names": ["PlayerOne", "PlayerTwo", "PlayerOne"],
                })
                with open(os.path.join(root, panel.PLAYER_STATE_NAME), encoding="utf-8") as f:
                    data = json.load(f)

            self.assertTrue(result["ok"])
            self.assertEqual(bulk["count"], 2)
            self.assertEqual(send.call_args_list[0].args[0], "ban PlayerOne Repeated griefing")
            self.assertEqual(send.call_args_list[1].args[0], "whitelist add PlayerOne")
            punishment = data["punishments"][0]
            self.assertEqual(punishment["type"], "tempban")
            self.assertEqual(punishment["reason"], "Repeated griefing")
            self.assertGreater(punishment["expires"], int(time.time()))


if __name__ == "__main__":
    unittest.main()
