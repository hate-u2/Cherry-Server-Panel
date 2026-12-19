import asyncio
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

import panel


class DiscordNotificationTests(unittest.TestCase):
    def test_discord_settings_save_uses_existing_template_config_keys(self):
        config = dict(panel.DEFAULTS)
        with mock.patch.object(panel, "load_cfg", return_value=config), \
             mock.patch.object(panel, "save_cfg") as save:
            result = panel.discord_save(None, {}, {
                "events": [],
                "plugin_install_template": "Added {plugin}",
                "plugin_update_template": "Updated {plugin}",
            })

        self.assertTrue(result["ok"])
        saved = save.call_args.args[0]
        self.assertEqual(saved["discord_plugin_install_template"], "Added {plugin}")
        self.assertEqual(saved["discord_plugin_update_template"], "Updated {plugin}")

    def test_save_and_start_persists_token_without_channel_or_server(self):
        config = {}
        token = "t" * 50

        def save_config(value):
            config.update(value)

        def start_bot(value):
            self.assertEqual(config["discord_token"], value)
            return {"status": "starting", "error": ""}

        with mock.patch.object(panel, "load_cfg", return_value=config), \
             mock.patch.object(panel, "save_cfg", side_effect=save_config), \
             mock.patch.object(panel, "discord_bot_start", side_effect=start_bot):
            result = panel.discord_start(None, {}, {"token": token})

        self.assertEqual(config["discord_token"], token)
        self.assertEqual(result["bot"]["status"], "starting")

    def test_save_and_start_uses_saved_token_when_input_is_blank(self):
        config = dict(panel.DEFAULTS, discord_token="t" * 50)
        with mock.patch.object(panel, "load_cfg", return_value=config), \
             mock.patch.object(panel, "discord_bot_start", return_value={"status": "online", "error": ""}) as start:
            result = panel.discord_start(None, {}, {"token": ""})
        start.assert_called_once_with(config["discord_token"])
        self.assertEqual(result["bot"]["status"], "online")

    def test_hosted_bot_connects_and_reports_online_status(self):
        clients = []

        class FakeClient:
            def __init__(self, intents):
                self.user = "test bot"
                self.intents = intents
                self.stopped = None
                clients.append(self)

            def event(self, callback):
                setattr(self, callback.__name__, callback)
                return callback

            async def start(self, token):
                self.stopped = asyncio.Event()
                await self.on_ready()
                await self.stopped.wait()

            async def close(self):
                if self.stopped:
                    self.stopped.set()

        fake_discord = types.SimpleNamespace(
            Client=FakeClient, Intents=types.SimpleNamespace(none=lambda: object()),
        )
        with mock.patch.dict(sys.modules, {"discord": fake_discord}):
            try:
                status = panel.discord_bot_start("t" * 50)
                deadline = time.time() + 2
                while time.time() < deadline and panel.discord_bot_status()["status"] != "online":
                    time.sleep(0.01)
                self.assertIn(status["status"], ("starting", "online"))
                self.assertEqual(panel.discord_bot_status()["status"], "online")
                self.assertEqual(len(clients), 1)
                self.assertIsNotNone(clients[0].intents)
            finally:
                bot = panel.discord_integration._discord_bot
                if bot["thread"] and bot["thread"].is_alive() and bot["loop"]:
                    self.assertEqual(panel.discord_bot_stop()["status"], "stopped")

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
