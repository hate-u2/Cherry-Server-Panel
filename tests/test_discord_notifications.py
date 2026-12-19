import os
import tempfile
import unittest
from unittest import mock

import panel


class DiscordNotificationTests(unittest.TestCase):
    def test_notifications_are_persisted_and_deduplicated(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "discord-delivery.json")
            config = dict(panel.DEFAULTS, discord_webhook="https://discord.com/api/webhooks/123456/secret",
                          discord_events=["start"])
            with mock.patch.object(panel, "DISCORD_DELIVERY_PATH", path), \
                 mock.patch.object(panel, "load_cfg", return_value=config), \
                 mock.patch.object(panel, "schedule_discord_dispatch"):
                panel.notify("start", "Server started")
                panel.notify("start", "Server started")
                state = panel.discord_delivery_load()

        self.assertEqual(len(state["pending"]), 1)
        self.assertEqual(state["pending"][0]["text"], "Server started")

    def test_failed_delivery_can_be_manually_retried(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "discord-delivery.json")
            with mock.patch.object(panel, "DISCORD_DELIVERY_PATH", path):
                panel.discord_delivery_save({"pending": [{
                    "key": "delivery-key", "event": "start", "text": "Server started",
                    "created": 1, "attempts": 4, "next_attempt": 0,
                }], "sent": [], "failed": []})
                with mock.patch.object(panel, "discord_send", side_effect=panel.ApiError("Discord unavailable")):
                    panel.dispatch_discord_notifications()
                state = panel.discord_delivery_load()
                self.assertEqual(state["pending"], [])
                self.assertEqual(state["failed"][0]["key"], "delivery-key")
                with mock.patch.object(panel, "schedule_discord_dispatch"):
                    result = panel.discord_retry(None, {}, {"key": "delivery-key"})
                retried = panel.discord_delivery_load()

        self.assertTrue(result["ok"])
        self.assertEqual(retried["failed"], [])
        self.assertEqual(retried["pending"][0]["key"], "delivery-key")
        self.assertEqual(retried["pending"][0]["attempts"], 0)


if __name__ == "__main__":
    unittest.main()
