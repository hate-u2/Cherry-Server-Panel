"""Discord Integration service extracted from the panel composition root."""
import asyncio
import hashlib
import os
import threading
import urllib.parse
import time
import json
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import TYPE_CHECKING

_OWN_EXPORTS = frozenset(('discord_bot_start', 'discord_bot_status', 'discord_bot_stop', 'discord_delivery_load', 'discord_delivery_save', 'discord_is_configured', 'discord_send', 'discord_target', 'dispatch_discord_notifications', 'notify', 'notify_plugin_change', 'schedule_discord_dispatch', 'start_backup_progress',))
__all__ = tuple(_OWN_EXPORTS)

if TYPE_CHECKING:
    from panel import *

def bind_runtime(namespace, preserve=None):
    """Refresh dependencies supplied by panel.py while keeping this module's implementation symbols local."""
    globals().update({name: value for name, value in namespace.items()
                     if not name.startswith("__") and name != preserve})


# ---------------------------------------------------------------- discord
EVENTS = ("start", "stop", "restart", "crash", "join", "leave", "backup", "backup_failure", "backup_progress",
          "plugin_install", "plugin_update", "plugin_remove", "task_failure", "performance_warning")
DISCORD_DELIVERY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "discord-delivery.json")
_discord_state_lock = threading.RLock()
_discord_worker_lock = threading.Lock()
_discord_bot_lock = threading.RLock()
_discord_bot_start_lock = threading.Lock()
_discord_bot = {
    "status": "stopped", "error": "", "thread": None, "client": None,
    "loop": None, "token_hash": "", "generation": 0,
}


def discord_bot_status():
    with _discord_bot_lock:
        return {"status": _discord_bot["status"], "error": _discord_bot["error"]}


def discord_bot_stop():
    with _discord_bot_start_lock:
        with _discord_bot_lock:
            thread = _discord_bot["thread"]
            client = _discord_bot["client"]
            loop = _discord_bot["loop"]
            running = bool(thread and thread.is_alive())
            if not running:
                _discord_bot["status"] = "stopped"
                _discord_bot["error"] = ""
                return discord_bot_status()
            if loop is None:
                raise ApiError("The Discord bot is still connecting; try again shortly", 409)
            _discord_bot["status"] = "stopping"
        try:
            asyncio.run_coroutine_threadsafe(client.close(), loop).result(timeout=10)
        except (OSError, RuntimeError, FutureTimeoutError) as e:
            raise ApiError(f"Could not stop the Discord bot connection: {e}", 500)
        thread.join(timeout=10)
        if thread.is_alive():
            raise ApiError("The Discord bot connection did not stop", 500)
        with _discord_bot_lock:
            _discord_bot["status"] = "stopped"
            _discord_bot["error"] = ""
        SERVER.add("[panel] Discord bot stopped")
        return discord_bot_status()


def discord_bot_start(token):
    token = str(token).strip()
    if not token:
        raise ApiError("Enter a Discord bot token")
    try:
        import discord
    except ImportError as e:
        raise ApiError("Discord bot support is not installed. Restart the panel using start.bat or start.sh.", 503) from e

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _discord_bot_start_lock:
        with _discord_bot_lock:
            old_thread = _discord_bot["thread"]
            old_client = _discord_bot["client"]
            old_loop = _discord_bot["loop"]
            old_generation = _discord_bot["generation"]
            running = bool(old_thread and old_thread.is_alive())
            if running and _discord_bot["token_hash"] == token_hash:
                return discord_bot_status()

        if running:
            if old_loop is None:
                raise ApiError("The Discord bot is still connecting; try again shortly", 409)
            with _discord_bot_lock:
                if _discord_bot["generation"] == old_generation:
                    _discord_bot["status"] = "stopping"
            try:
                asyncio.run_coroutine_threadsafe(old_client.close(), old_loop).result(timeout=10)
            except (OSError, RuntimeError, FutureTimeoutError) as e:
                raise ApiError(f"Could not stop the existing Discord bot connection: {e}", 500)
            old_thread.join(timeout=10)
            if old_thread.is_alive():
                raise ApiError("The existing Discord bot connection did not stop", 500)

        intents = discord.Intents.none()
        client = discord.Client(intents=intents)
        with _discord_bot_lock:
            _discord_bot["generation"] += 1
            generation = _discord_bot["generation"]
            _discord_bot.update({
                "status": "starting", "error": "", "thread": None, "client": client,
                "loop": None, "token_hash": token_hash,
            })

        @client.event
        async def on_ready():
            with _discord_bot_lock:
                if _discord_bot["generation"] == generation:
                    _discord_bot["status"] = "online"
                    _discord_bot["error"] = ""
            SERVER.add(f"[panel] Discord bot connected as {client.user}")

        def run():
            async def connect():
                with _discord_bot_lock:
                    if _discord_bot["generation"] == generation:
                        _discord_bot["loop"] = asyncio.get_running_loop()
                try:
                    await client.start(token)
                except Exception as e:
                    message = f"Discord bot connection failed: {e}"
                    stopping = False
                    with _discord_bot_lock:
                        if _discord_bot["generation"] == generation:
                            stopping = _discord_bot["status"] == "stopping"
                            _discord_bot["status"] = "stopped" if stopping else "error"
                            _discord_bot["error"] = "" if stopping else message[:500]
                    if not stopping:
                        SERVER.add(f"[panel] {message}")
                else:
                    with _discord_bot_lock:
                        if _discord_bot["generation"] == generation:
                            _discord_bot["status"] = "stopped"
                finally:
                    await client.close()

            try:
                asyncio.run(connect())
            except Exception as e:
                message = f"Discord bot connection failed: {e}"
                with _discord_bot_lock:
                    if _discord_bot["generation"] == generation:
                        _discord_bot["status"] = "error"
                        _discord_bot["error"] = message[:500]
                SERVER.add(f"[panel] {message}")

        thread = threading.Thread(target=run, name="discord-bot", daemon=True)
        with _discord_bot_lock:
            _discord_bot["thread"] = thread
        try:
            thread.start()
        except RuntimeError as e:
            with _discord_bot_lock:
                if _discord_bot["generation"] == generation:
                    _discord_bot["status"] = "error"
                    _discord_bot["error"] = f"Could not start Discord bot: {e}"
            raise ApiError(f"Could not start Discord bot: {e}", 500)
        SERVER.add("[panel] Starting Discord bot connection")
        return discord_bot_status()


def discord_delivery_load():
    try:
        with open(DISCORD_DELIVERY_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"pending": [], "sent": [], "failed": []}
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read Discord delivery state: {e}", 500)
    if (not isinstance(data, dict) or
            any(not isinstance(data.get(key, []), list) for key in ("pending", "sent", "failed"))):
        raise ApiError("Discord delivery state has an invalid format", 500)
    for key in ("pending", "sent", "failed"):
        data.setdefault(key, [])
        if any(not isinstance(entry, dict) for entry in data[key]):
            raise ApiError("Discord delivery state contains an invalid entry", 500)
    return data


def discord_delivery_save(data):
    atomic_write_json(DISCORD_DELIVERY_PATH, data)


def discord_target(c, event):
    changelog = event in ("plugin_install", "plugin_update")
    webhook = c.get("discord_changelog_webhook", "") if changelog else ""
    webhook = webhook or c.get("discord_webhook", "")
    if c.get("discord_token") and discord_bot_status()["status"] in ("starting", "online"):
        webhook = ""
    channels = c.get("discord_event_channels", {})
    channel = channels.get(event, "") if isinstance(channels, dict) else ""
    channel = channel or (c.get("discord_changelog_channel", "") if changelog else "")
    channel = channel or c.get("discord_channel", "")
    return webhook, channel


def discord_is_configured(event):
    c = load_cfg()
    webhook, channel = discord_target(c, event)
    return bool(webhook or (c.get("discord_token") and channel))


def discord_send(text, event="", delivery_id=""):
    c = load_cfg()
    webhook, channel = discord_target(c, event)
    headers = {"User-Agent": "DiscordBot (cherry-server-panel, 3.0)", "Content-Type": "application/json"}
    if webhook:
        url = webhook
    elif c.get("discord_token") and channel:
        url = f"https://discord.com/api/v10/channels/{channel}/messages"
        headers["Authorization"] = "Bot " + c["discord_token"]
    else:
        raise ApiError("Add a webhook URL, or a bot token and channel ID, then save")
    text = str(text)[:1900]
    payload = {"content": text, "allowed_mentions": {"parse": []}}
    if c.get("discord_embed_enabled"):
        color = str(c.get("discord_embed_color", "#eb87aa"))
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = "#eb87aa"
        payload["content"] = ""
        payload["embeds"] = [{
            "title": str(c.get("discord_embed_title") or "Cherry Server Panel")[:256],
            "description": text[:4000],
            "color": int(color[1:], 16),
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "footer": {"text": str(c.get("discord_embed_footer") or "")[:2048]},
        }]
    if delivery_id and not webhook:
        payload["nonce"] = delivery_id[:24]
        payload["enforce_nonce"] = True
    body = json.dumps(payload).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=10):
            pass
    except (OSError, ValueError) as e:
        raise ApiError(f"Discord refused the message: {e}", 502)


def dispatch_discord_notifications():
    if not _discord_worker_lock.acquire(blocking=False):
        return
    try:
        for _ in range(50):
            now = int(time.time())
            with _discord_state_lock:
                data = discord_delivery_load()
                item = next((entry for entry in data["pending"]
                             if int(entry.get("next_attempt", 0)) <= now), None)
            if not item:
                return
            try:
                discord_send(item["text"], item["event"], item["key"])
            except (ApiError, OSError, ValueError, KeyError) as e:
                message = str(e)
                SERVER.add(f"[panel] Discord delivery failed for {item['event']}: {message}")
                with _discord_state_lock:
                    data = discord_delivery_load()
                    current = next((entry for entry in data["pending"] if entry.get("key") == item["key"]), None)
                    if not current:
                        continue
                    current["attempts"] = int(current.get("attempts", 0)) + 1
                    current["last_error"] = message[:500]
                    if current["attempts"] >= 5:
                        data["pending"].remove(current)
                        data["failed"].insert(0, {
                            "key": current["key"], "event": current["event"], "text": current["text"],
                            "failed": now, "error": current["last_error"],
                        })
                        data["failed"] = data["failed"][:100]
                    else:
                        current["next_attempt"] = now + min(5 * (2 ** (current["attempts"] - 1)), 300)
                    discord_delivery_save(data)
                continue
            with _discord_state_lock:
                data = discord_delivery_load()
                data["pending"] = [entry for entry in data["pending"] if entry.get("key") != item["key"]]
                data["sent"].insert(0, {"key": item["key"], "sent": now})
                data["sent"] = [entry for entry in data["sent"] if now - int(entry.get("sent", 0)) < 86400][:1000]
                discord_delivery_save(data)
    finally:
        _discord_worker_lock.release()


def schedule_discord_dispatch():
    if _discord_worker_lock.locked():
        return
    try:
        with _discord_state_lock:
            data = discord_delivery_load()
            due = any(int(item.get("next_attempt", 0)) <= int(time.time()) for item in data["pending"])
        if due:
            threading.Thread(target=dispatch_discord_notifications, daemon=True).start()
    except (ApiError, OSError) as e:
        SERVER.add(f"[panel] Could not start Discord delivery: {e}")


# Share of the whole backup that each step covers: (start, size). Rough, since disks differ.
_SNAPSHOT_WEIGHTS = ((0, 35), (35, 5), (40, 40), (80, 20))
_DIRECT_WEIGHTS = (None, None, (0, 65), (65, 35))
_STEP_NAMES = ("Copying changes", "Final copy", "Compressing", "Verifying")


def backup_progress_text(state, snapshot):
    """The message for one backup. `snapshot` says whether it includes the two copy steps."""
    step, outcome = state.get("step"), state.get("state")
    weights = _SNAPSHOT_WEIGHTS if snapshot else _DIRECT_WEIGHTS
    percent = 0
    if step is not None and weights[step]:
        start, size = weights[step]
        percent = int(start + size * min(max(state.get("progress") or 0, 0), 1))
    if outcome == "success":
        percent = 100
    filled = percent // 10
    block = ":red_square:" if outcome == "failed" else ":green_square:"
    title = {"success": "\u2705 **Backup complete**", "failed": "\u274c **Backup failed**"}.get(
        outcome, "\U0001F4BE **Backup running**")
    lines = [f"{title} ({state.get('type')}, {state.get('label')})",
             f"{block * filled}{':black_large_square:' * (10 - filled)} **{percent}%**"]
    if outcome == "running":
        for index, name in enumerate(_STEP_NAMES):
            if weights[index]:
                done = step is not None and index < step
                mark = "\u2705" if done else "\u23f3" if index == step else "\u25ab\ufe0f"
                lines.append(f"{mark} {name}")
        lines.append(f"Started <t:{state.get('started')}:R>")
    else:
        lines.append(f"Finished <t:{state.get('finished')}:f>")
        if outcome == "failed":  # the error can contain file paths, so it stays in the panel
            lines.append("Open the panel to see what went wrong.")
    return "\n".join(lines)


class _BackupProgress:
    """One Discord message, edited as the backup moves along. Never slows or fails the backup."""

    def __init__(self, state, webhook, channel, token):
        self.state, self.final, self.done = state, None, threading.Event()
        self.message_id, self.sent, self.snapshot = None, None, False
        self.headers = {"User-Agent": "DiscordBot (cherry-server-panel, 3.0)", "Content-Type": "application/json"}
        if webhook:
            parts = urllib.parse.urlsplit(webhook)
            self.base = urllib.parse.urlunsplit(parts._replace(path=parts.path.rstrip("/") + "/messages", query=""))
            query = dict(urllib.parse.parse_qsl(parts.query))
            self.post_url = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(dict(query, wait="true"))))
            self.query = "?" + parts.query if parts.query else ""
        else:
            self.base = self.post_url = f"https://discord.com/api/v10/channels/{channel}/messages"
            self.query = ""
            self.headers["Authorization"] = "Bot " + token
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def finish(self, state):
        self.final = dict(state)
        self.done.set()

    def _update(self, state):
        step = state.get("step")
        self.snapshot = self.snapshot or (step is not None and step < 2)
        text = backup_progress_text(state, self.snapshot)
        if text == self.sent:
            return True
        body = json.dumps({"content": text, "allowed_mentions": {"parse": []}}).encode()
        url = f"{self.base}/{self.message_id}{self.query}" if self.message_id else self.post_url
        request = urllib.request.Request(url, body, self.headers, method="PATCH" if self.message_id else "POST")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                if not self.message_id:
                    self.message_id = json.load(response)["id"]
        except (OSError, ValueError, KeyError) as e:
            SERVER.add(f"[panel] Could not update the Discord backup tracker: {e}")
            return False
        self.sent = text
        return True

    def _run(self):
        wait = 0
        while not self.done.wait(wait):
            wait = 5 if self._update(dict(self.state)) else 30  # back off if Discord refuses
        for _ in range(3):
            if self._update(self.final):
                return
            time.sleep(10)


def start_backup_progress(state):
    """Post a live progress message for a backup, or return None if that is not set up."""
    c = load_cfg()
    if "backup_progress" not in c.get("discord_events", []) or not discord_is_configured("backup_progress"):
        return None
    webhook, channel = discord_target(c, "backup_progress")
    return _BackupProgress(state, webhook, channel, c.get("discord_token", ""))


def notify(event, text, dedupe_key=""):
    c = load_cfg()
    if event not in c.get("discord_events", []):
        return
    if not discord_is_configured(event):
        return
    bucket = int(time.time() // 60)
    identity = f"{event}\0{dedupe_key}" if dedupe_key else f"{event}\0{text}\0{bucket}"
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    try:
        with _discord_state_lock:
            data = discord_delivery_load()
            now = int(time.time())
            data["sent"] = [entry for entry in data["sent"] if now - int(entry.get("sent", 0)) < 86400]
            if any(entry.get("key") == key for entry in data["sent"]) or any(
                    entry.get("key") == key for entry in data["pending"] + data["failed"]):
                return
            if len(data["pending"]) >= 500:
                SERVER.add("[panel] Discord notification queue is full; notification was not queued")
                return
            data["pending"].append({
                "key": key, "event": event, "text": str(text)[:4000],
                "created": now, "attempts": 0, "next_attempt": now,
            })
            discord_delivery_save(data)
        schedule_discord_dispatch()
    except (ApiError, OSError) as e:
        SERVER.add(f"[panel] Could not queue Discord notification: {e}")


def notify_plugin_change(installed, title, old_version, new_version):
    event = "plugin_install" if installed else "plugin_update"
    c = load_cfg()
    template = c["discord_plugin_install_template"] if installed else c["discord_plugin_update_template"]
    values = {
        "plugin": title, "old_version": old_version or "unknown",
        "new_version": new_version or "unknown",
        "timestamp": datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
    }
    text = re.sub(r"\{([a-z_]+)\}", lambda m: values.get(m.group(1), m.group(0)), template)[:1900]
    notify(event, text)


