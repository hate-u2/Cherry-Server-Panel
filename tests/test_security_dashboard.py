import io
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import panel


class SecurityDashboardTests(unittest.TestCase):
    def setUp(self):
        panel.SESSIONS.clear()
        panel.FAILS.clear()

    def tearDown(self):
        panel.SESSIONS.clear()
        panel.FAILS.clear()

    def test_role_permissions_reject_unknown_permissions(self):
        config = {
            "roles": {
                "viewer": {"permissions": ["overview", "files", "unknown"]},
                "backup_admin": {"permissions": ["backups", "unknown"]},
            },
            "users": {"alex": {"role": "backup_admin"}},
        }
        with mock.patch.object(panel, "load_cfg", return_value=config):
            self.assertTrue(panel.has_permission("alex", "backups"))
            self.assertFalse(panel.has_permission("alex", "files"))
            self.assertEqual(panel.normalize_roles(config["roles"])["viewer"]["permissions"],
                             ["overview", "files"])

    def test_config_ignores_invalid_accounts_and_downgrades_unknown_roles(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "panel_config.json")
            with open(path, "w", encoding="utf-8") as config_file:
                json.dump({"users": {
                    "alex": {"role": ["invalid"], "pw_hash": "hash"},
                    "bad name": {"role": "moderator"},
                    "owner": {"role": "moderator"},
                }}, config_file)
            with mock.patch.object(panel, "CFG_PATH", path):
                config = panel.load_cfg()

        self.assertEqual(config["users"]["alex"]["role"], "viewer")
        self.assertEqual(set(config["users"]), {"alex"})

    def test_owner_recovery_code_is_consumed_and_saved_at_login(self):
        recovery_code = "A1B2C3D4"
        salt = "11" * 16
        account = {
            "pw_salt": "22" * 16,
            "pw_hash": panel.hash_pw("correct horse battery", "22" * 16),
            "totp_secret": "JBSWY3DPEHPK3PXP",
            "recovery_codes": [{"salt": salt, "hash": panel.hash_pw(recovery_code, salt)}],
            "users": {},
        }

        class Request:
            client_address = ("127.0.0.1", 1234)
            headers = {"User-Agent": "test"}

        request = Request()
        with mock.patch.object(panel, "load_cfg", return_value=account), \
             mock.patch.object(panel, "save_cfg") as save, \
             mock.patch.object(panel, "new_session"), \
             mock.patch.object(panel, "record_audit"):
            result = panel.r_login(request, {}, {
                "username": "", "password": "correct horse battery", "totp": recovery_code,
            })

        self.assertTrue(result["ok"])
        self.assertEqual(account["recovery_codes"], [])
        save.assert_called_once_with(account)

    def test_password_change_returns_rotated_csrf_token(self):
        config = {
            "pw_salt": "33" * 16,
            "pw_hash": panel.hash_pw("old password value", "33" * 16),
            "users": {},
            "session_timeout_minutes": 120,
            "https_enabled": False,
        }

        class Request:
            client_address = ("127.0.0.1", 1234)
            headers = {"User-Agent": "test"}

        request = Request()
        with mock.patch.object(panel, "load_cfg", return_value=config), \
             mock.patch.object(panel, "save_cfg"):
            result = panel.r_password(request, {}, {
                "old": "old password value", "new": "new password value",
            })

        session = panel.SESSIONS[request.session_token]
        self.assertEqual(result["csrf"], session["csrf"])
        self.assertTrue(result["csrf"])

    def test_idle_timeout_applies_to_existing_sessions_after_settings_change(self):
        token = "existing-session"
        panel.SESSIONS[token] = {
            "id": "0123456789abcdef", "name": "owner", "created": 900,
            "last_seen": 1000, "expires": 3000, "csrf": "csrf",
        }
        request = type("Request", (), {"headers": {"Cookie": f"mcp_session={token}"}})()
        with mock.patch.object(panel, "load_cfg", return_value={
            "session_timeout_minutes": 5, "https_enabled": False,
        }), mock.patch.object(panel.time, "time", return_value=2000):
            user = panel.Handler._user(request)

        self.assertIsNone(user)
        self.assertNotIn(token, panel.SESSIONS)

    def test_post_routes_reject_missing_csrf_token(self):
        token = "csrf-session"
        now = time.time()
        panel.SESSIONS[token] = {
            "id": "0123456789abcdef", "name": "owner", "created": now,
            "last_seen": now, "expires": now + 3600, "csrf": "expected-token",
        }
        config = {
            "session_timeout_minutes": 120, "https_enabled": False,
            "owner_dashboard": {}, "users": {},
        }

        class Request:
            _dispatch = panel.Handler._dispatch
            _user = panel.Handler._user
            _json = panel.Handler._json
            _send = panel.Handler._send

            def __init__(self, csrf=""):
                self.path = "/api/preferences"
                self.client_address = ("127.0.0.1", 1234)
                self.headers = {
                    "Cookie": f"mcp_session={token}", "Content-Length": "2",
                    "X-CSRF-Token": csrf,
                }
                self.rfile = io.BytesIO(b"{}")
                self.wfile = io.BytesIO()

            def send_response(self, status):
                self.status = status

            def send_header(self, *_):
                pass

            def end_headers(self):
                pass

        with mock.patch.object(panel, "load_cfg", return_value=config), \
             mock.patch.object(panel, "save_cfg"), \
             mock.patch.object(panel, "record_audit"):
            request = Request()
            request._dispatch("POST")

        self.assertEqual(request.status, 403)

    def test_dashboard_preferences_round_trip(self):
        config = dict(panel.DEFAULTS)
        config.update({"owner_dashboard": {}, "users": {}})
        request = type("Request", (), {"user_name": "owner"})()
        with mock.patch.object(panel, "load_cfg", return_value=config), \
             mock.patch.object(panel, "save_cfg"):
            panel.preferences_save(request, {}, {"widgets": ["health", "activity"]})
            result = panel.preferences_get(request, {}, {})

        self.assertEqual(result["widgets"], ["health", "activity"])

    def test_public_settings_never_expose_credentials_or_totp_secrets(self):
        config = {
            "pw_hash": "hash", "pw_salt": "salt", "totp_secret": "secret",
            "totp_pending_secret": "pending", "recovery_codes": ["code"],
            "users": {"admin": {"pw_hash": "user-hash"}},
            "discord_webhook": "webhook", "discord_token": "token",
            "discord_changelog_webhook": "changelog",
        }
        with mock.patch.object(panel, "load_cfg", return_value=config), \
             mock.patch.object(panel, "build_cmd", return_value=["java"]), \
             mock.patch.object(panel, "server_dir", return_value="server"):
            result = panel.public_cfg()

        for key in ("pw_hash", "pw_salt", "totp_secret", "totp_pending_secret",
                    "recovery_codes", "users", "discord_webhook", "discord_token",
                    "discord_changelog_webhook"):
            self.assertNotIn(key, result)


if __name__ == "__main__":
    unittest.main()
